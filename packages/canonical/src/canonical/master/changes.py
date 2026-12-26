"""The core write service for LOS changes (ADR 0005, points 7 to 9 and 12): a maker proposes a new sanction, a
change or a cancellation; it waits in automn.los_change_request; a checker (never the maker) approves or rejects it.
Only an approved request is written to the customer tables, in one transaction, with the change log. The customer
tables therefore hold approved data only.

A change names the new values only; the service records the current ones beside them, so the checker sees both:

    {"sanction": {"full_name": "Acme Traders Pvt"},             # dm_sanction fields
     "lists": {"dm_sanction_address": [{"holder_seq": 0, "seq": 1, "address_line_1": "..."}]}}  # whole lists

A list is replaced as a whole (as an upload does). Values are JSON: dates as YYYY-MM-DD, amounts as text or numbers.

Rules: one open request per sanction; a change or cancellation only of an APPROVED sanction; approval is refused
("reload") when the sanction moved on since the maker saw it (dm_sanction.row_version) or, for a new sanction, when
its reference number was saved meanwhile. Rows written here carry load_id 0 (LOS_LOAD_ID: not an upload); the change
log links each value to its request (change_request_id, migration 036).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    Connection,
    Date,
    DateTime,
    Engine,
    Integer,
    Numeric,
    delete,
    insert,
    select,
    update,
)
from sqlalchemy.exc import IntegrityError

from canonical.db import utcnow
from canonical.master.apply import _fields, ref_key
from canonical.master.tables import (
    CHANGE_CANCEL,
    CHANGE_EDIT,
    CHANGE_KINDS,
    CHANGE_NEW,
    DEFAULT_CURRENCY,
    HOLDER_LISTS,
    LOS_LISTS,
    REQUEST_APPROVED,
    REQUEST_PENDING,
    REQUEST_REJECTED,
    REQUEST_WITHDRAWN,
    SANCTION_APPROVED,
    SANCTION_CANCELLED,
    SANCTION_LISTS,
    SECURITY_SOURCE_LOS,
    dm_change_log,
    dm_sanction,
    dm_sanction_holder,
    dm_sanction_security,
    los_change_request,
)

LOS_LOAD_ID = 0  # load_id / first_load_id / last_load_id of rows the LOS writes: not an upload
LOG_VALUE_LENGTH = 1000
PARTY_KINDS = ("INDIVIDUAL", "ENTITY")

# The fields the LOS may write: every data field, including those only the LOS keeps (ADR 0006)
PERSON_FIELDS = _fields(dm_sanction, "sanction_id", "tenant_id", "sanction_reference_number", "party_kind", los=True)
# list table -> the fields a row may have (its key columns first)
LISTS: dict[str, tuple[str, ...]] = {
    dm_sanction_holder.name: ("holder_seq", "role", "party_kind",
                              *_fields(dm_sanction_holder, "sanction_id", "role", "party_kind", los=True)),
    **{t.name: ("holder_seq", "seq", *_fields(t, "sanction_id", los=True)) for t in HOLDER_LISTS.values()},
    **{t.name: ("seq", *_fields(t, "sanction_id", los=True)) for t in (*SANCTION_LISTS.values(), *LOS_LISTS.values())},
}  # fmt: skip
LIST_TABLES = {dm_sanction_holder.name: dm_sanction_holder} | {
    t.name: t for t in (*HOLDER_LISTS.values(), *SANCTION_LISTS.values(), *LOS_LISTS.values())}  # fmt: skip


class ChangeError(ValueError):
    """Refused, with a message for the user."""


class ChangeConflict(ChangeError):
    """The sanction changed since the request was made: reload, then approve or send it back."""


# ---------------------------------------------------------------------------------------------------- values
def _json(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def _typed(column: Column[Any], value: Any) -> Any:
    """A JSON value in its column's type; a blank text is empty (as an upload treats it)."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    kind = column.type
    try:
        if isinstance(kind, Boolean):  # a tick: yes / no (as typed on the page)
            if isinstance(value, bool):
                return value
            flag = {
                "yes": True,
                "y": True,
                "true": True,
                "1": True,
                "no": False,
                "n": False,
                "false": False,
                "0": False,
            }
            return flag[str(value).strip().lower()]
        if isinstance(kind, DateTime):
            return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        if isinstance(kind, Date):
            return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
        if isinstance(kind, Numeric):
            return Decimal(str(value))
        if isinstance(kind, Integer):
            return int(value)
    except (ValueError, ArithmeticError, KeyError) as exc:
        raise ChangeError(f"{column.table.name}.{column.name}: {value!r} is not a valid value") from exc
    text = str(value).strip()
    length = getattr(kind, "length", None)
    if length and len(text) > length:
        raise ChangeError(f"{column.table.name}.{column.name}: longer than {length} characters")
    return text


def _sanction_fields(fields: dict[str, Any], *, new: bool) -> dict[str, Any]:
    """The borrower's fields; party_kind (individual or entity) is set once, by a new sanction."""
    unknown = sorted(set(fields) - set(PERSON_FIELDS) - ({"party_kind"} if new else set()))
    if unknown:
        raise ChangeError(f"Unknown sanction field(s): {', '.join(unknown)}")
    return {k: _typed(dm_sanction.c[k], v) for k, v in fields.items()}


def _list_rows(name: str, rows: Any) -> list[dict[str, Any]]:
    if name not in LISTS:
        raise ChangeError(f"Unknown list {name}")
    if name == "dm_sanction_nesl_security":  # owner 2026-12-25 (#238): one Security list in the LOS
        raise ChangeError("NeSL fields are entered in the Security list: the NeSL_Security rows are read only")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ChangeError(f"{name}: a list of rows is expected")
    allowed, table = LISTS[name], LIST_TABLES[name]
    keys = [k for k in ("holder_seq", "seq") if k in allowed]
    out, seen = [], set()
    for row in rows:
        unknown = sorted(set(row) - set(allowed))
        if unknown:
            raise ChangeError(f"{name}: unknown field(s) {', '.join(unknown)}")
        if any(row.get(k) is None for k in keys):
            raise ChangeError(f"{name}: every row needs {' and '.join(keys)}")
        typed = {k: _typed(table.c[k], row.get(k)) for k in allowed}
        if name == dm_sanction_security.name:  # one row = the SS and the NeSL fields of one security (#237)
            typed["security_source"] = SECURITY_SOURCE_LOS
            typed["currency"] = typed.get("currency") or DEFAULT_CURRENCY
        key = tuple(typed[k] for k in keys)
        if key in seen:
            raise ChangeError(f"{name}: {', '.join(keys)} {key} appears twice")
        seen.add(key)
        out.append(typed)
    return sorted(out, key=lambda r: tuple(r[k] for k in keys))


def _current_list(conn: Connection, name: str, sanction_id: int) -> list[dict[str, Any]]:
    table, allowed = LIST_TABLES[name], LISTS[name]
    keys = [table.c[k] for k in ("holder_seq", "seq") if k in allowed]
    q = select(*(table.c[k] for k in allowed)).where(table.c.sanction_id == sanction_id).order_by(*keys)
    return [dict(r) for r in conn.execute(q).mappings()]


def _dumps(value: Any) -> str:
    return json.dumps(value, default=_json, ensure_ascii=False, sort_keys=True)


# ---------------------------------------------------------------------------------------------------- the maker
def propose(engine: Engine, tenant_id: str, sanction_reference_number: str, kind: str, changes: dict[str, Any],
            maker: str, *, now: datetime | None = None) -> int:  # fmt: skip
    """Record a maker's request (PENDING); nothing in the customer tables changes. Returns its id."""
    if kind not in CHANGE_KINDS:
        raise ChangeError(f"Unknown kind {kind}: use {', '.join(CHANGE_KINDS)}")
    key = ref_key(sanction_reference_number)
    if not key:
        raise ChangeError("A sanction reference number is needed")
    if not isinstance(changes, dict) or set(changes) - {"sanction", "lists"}:
        raise ChangeError('A change has "sanction" fields and "lists" only')
    fields = _sanction_fields(dict(changes.get("sanction") or {}), new=kind == CHANGE_NEW)
    if kind == CHANGE_NEW and fields.get("party_kind") not in PARTY_KINDS:
        raise ChangeError(f"A new sanction needs party_kind ({' or '.join(PARTY_KINDS)})")
    lists = {name: _list_rows(name, rows) for name, rows in dict(changes.get("lists") or {}).items()}
    now = now or utcnow()
    with engine.begin() as conn:
        saved = conn.execute(
            select(dm_sanction).where(dm_sanction.c.tenant_id == tenant_id, dm_sanction.c.sanction_ref_key == key)
        ).mappings().first()  # fmt: skip
        pending = conn.execute(select(los_change_request.c.maker, los_change_request.c.made_at).where(
            los_change_request.c.tenant_id == tenant_id, los_change_request.c.sanction_ref_key == key,
            los_change_request.c.state == REQUEST_PENDING)).first()  # fmt: skip
        if pending is not None:
            raise ChangeError(f"{sanction_reference_number} already has a change waiting for approval (made by "
                              f"{pending.maker} on {pending.made_at:%d-%m-%Y}). Approve, reject or withdraw it first.")  # fmt: skip
        if kind == CHANGE_NEW:
            if saved is not None:
                raise ChangeError(f"{sanction_reference_number} is saved already: change it instead")
            body: dict[str, Any] = {"sanction_reference_number": sanction_reference_number.strip(),
                                    "sanction": {k: {"old": None, "new": v} for k, v in fields.items()},
                                    "lists": {n: {"old": [], "new": rows} for n, rows in lists.items()}}  # fmt: skip
            sanction_id, base = None, None
        else:
            if saved is None:
                raise ChangeError(f"{sanction_reference_number} is not in the customer tables")
            if saved["status"] != SANCTION_APPROVED:
                raise ChangeError(f"{sanction_reference_number} is {saved['status'].lower()}: it cannot be changed")
            if kind == CHANGE_CANCEL and (fields or lists):
                raise ChangeError("A cancellation changes nothing else")
            if kind == CHANGE_EDIT and not (fields or lists):
                raise ChangeError("Nothing to change")
            body = {"sanction_reference_number": saved["sanction_reference_number"],
                    "sanction": {k: {"old": saved[k], "new": v} for k, v in fields.items() if saved[k] != v},
                    "lists": {n: {"old": old, "new": rows} for n, rows in lists.items()
                              if (old := _current_list(conn, n, saved["sanction_id"])) != rows}}  # fmt: skip
            if kind == CHANGE_CANCEL:
                body["status"] = {"old": SANCTION_APPROVED, "new": SANCTION_CANCELLED}
            elif not (body["sanction"] or body["lists"]):
                raise ChangeError("Nothing to change: the values are the saved ones")
            sanction_id, base = saved["sanction_id"], saved["row_version"]
        try:
            inserted = conn.execute(insert(los_change_request).values(
                tenant_id=tenant_id, sanction_ref_key=key, sanction_id=sanction_id, kind=kind, state=REQUEST_PENDING,
                base_row_version=base, changes=_dumps(body), maker=maker[:100], made_at=now)).inserted_primary_key  # fmt: skip
        except IntegrityError as exc:  # a request made at the same moment (the filtered unique index)
            raise ChangeError(f"{sanction_reference_number} already has a change waiting for approval") from exc
    assert inserted is not None
    return int(inserted[0])


def _open(conn: Connection, change_request_id: int) -> dict[str, Any]:
    row = conn.execute(
        select(los_change_request).where(los_change_request.c.change_request_id == change_request_id)
    ).mappings().first()  # fmt: skip
    if row is None:
        raise ChangeError(f"No change request {change_request_id}")
    if row["state"] != REQUEST_PENDING:
        raise ChangeError(f"Change request {change_request_id} is {row['state'].lower()} already")
    return dict(row)


def _close(conn: Connection, change_request_id: int, state: str, by: str, now: datetime, comment: str | None) -> None:
    conn.execute(update(los_change_request).where(los_change_request.c.change_request_id == change_request_id)
                 .values(state=state, checker=by[:100], checked_at=now, checker_comment=(comment or None)))  # fmt: skip


def withdraw(engine: Engine, change_request_id: int, user: str, *, now: datetime | None = None) -> None:
    """The maker takes back an open request."""
    with engine.begin() as conn:
        row = _open(conn, change_request_id)
        if row["maker"] != user:
            raise ChangeError("Only its maker can withdraw a change request")
        _close(conn, change_request_id, REQUEST_WITHDRAWN, user, now or utcnow(), None)


# ---------------------------------------------------------------------------------------------------- the checker
def _checker(row: dict[str, Any], checker: str) -> None:
    if row["maker"].strip().lower() == checker.strip().lower():
        raise ChangeError("The maker of a change cannot approve or reject it: another user checks it")


def reject(engine: Engine, change_request_id: int, checker: str, comment: str, *, now: datetime | None = None) -> None:
    """Send a request back to its maker, with the reason; nothing is written to the customer tables."""
    if not (comment or "").strip():
        raise ChangeError("Say why the change is sent back")
    with engine.begin() as conn:
        row = _open(conn, change_request_id)
        _checker(row, checker)
        _close(conn, change_request_id, REQUEST_REJECTED, checker, now or utcnow(), comment.strip()[:1000])


def approve(engine: Engine, change_request_id: int, checker: str, *, comment: str | None = None,
            now: datetime | None = None) -> int:  # fmt: skip
    """Write an approved request to the customer tables, in one transaction with its change log; returns the
    sanction_id. Raises ChangeConflict when the sanction moved on since the request was made."""
    now = now or utcnow()
    with engine.begin() as conn:
        row = _open(conn, change_request_id)
        _checker(row, checker)
        body = json.loads(row["changes"])
        tenant, key = row["tenant_id"], row["sanction_ref_key"]
        saved = conn.execute(select(dm_sanction).where(dm_sanction.c.tenant_id == tenant,
                                                       dm_sanction.c.sanction_ref_key == key)).mappings().first()  # fmt: skip
        log: list[dict[str, Any]] = []

        def note(entity: str, field_: str, old: Any, new: Any) -> None:
            log.append(dict(tenant_id=tenant, entity=entity, entity_key=key, field=field_,
                            old_value=_text(old), new_value=_text(new), load_id=LOS_LOAD_ID, changed_at=now,
                            change_request_id=change_request_id))  # fmt: skip

        fields = {k: _typed(dm_sanction.c[k], v["new"]) for k, v in body["sanction"].items()}
        if row["kind"] == CHANGE_NEW:
            if saved is not None:
                raise ChangeConflict(f"{body['sanction_reference_number']} was saved meanwhile: reload, then send "
                                     "this request back")  # fmt: skip
            inserted = conn.execute(insert(dm_sanction).values(
                tenant_id=tenant, sanction_reference_number=body["sanction_reference_number"], sanction_ref_key=key,
                **fields, is_active=True, first_load_id=LOS_LOAD_ID, last_load_id=LOS_LOAD_ID, updated_at=now,
                status=SANCTION_APPROVED, row_version=1)).inserted_primary_key  # fmt: skip
            assert inserted is not None
            sanction_id = int(inserted[0])
            note(dm_sanction.name, "*new*", None, body["sanction_reference_number"])
        else:
            if saved is None or saved["row_version"] != row["base_row_version"] or saved["status"] != SANCTION_APPROVED:
                raise ChangeConflict(f"{body['sanction_reference_number']} has changed since this request was made: "
                                     "reload to see the current data, then approve or send it back")  # fmt: skip
            sanction_id = saved["sanction_id"]
            values: dict[str, Any] = dict(fields)
            if row["kind"] == CHANGE_CANCEL:
                values["status"] = SANCTION_CANCELLED
                note(dm_sanction.name, "status", SANCTION_APPROVED, SANCTION_CANCELLED)
            for k, v in fields.items():
                note(dm_sanction.name, k, saved[k], v)
            conn.execute(update(dm_sanction).where(dm_sanction.c.sanction_id == sanction_id).values(
                **values, last_load_id=LOS_LOAD_ID, updated_at=now, row_version=dm_sanction.c.row_version + 1))  # fmt: skip
        for name, change in body["lists"].items():
            table = LIST_TABLES[name]
            rows = [{k: _typed(table.c[k], v) for k, v in r.items()} for r in change["new"]]
            conn.execute(delete(table).where(table.c.sanction_id == sanction_id))
            if rows:
                conn.execute(insert(table), [{"sanction_id": sanction_id, "sanction_ref_key": key, **r,
                                              "load_id": LOS_LOAD_ID} for r in rows])  # fmt: skip
            note(name, "*list*", _dumps(change["old"]), _dumps(change["new"]))
        conn.execute(insert(dm_change_log), log)
        _close(conn, change_request_id, REQUEST_APPROVED, checker, now, comment)
        if row["kind"] == CHANGE_NEW:  # the request now points at the sanction it created
            conn.execute(update(los_change_request).where(los_change_request.c.change_request_id == change_request_id)
                         .values(sanction_id=sanction_id))  # fmt: skip
    return sanction_id


def _text(value: Any) -> str | None:
    return None if value is None else str(_json(value))[:LOG_VALUE_LENGTH]


# ---------------------------------------------------------------------------------------------------- reading
def _request_json(row: dict[str, Any], *, with_changes: bool) -> dict[str, Any]:
    out = {k: _json(v) for k, v in row.items() if k != "changes"}
    body = json.loads(row["changes"])
    out["sanction_reference_number"] = body.get("sanction_reference_number")  # as written (the key is upper case)
    if with_changes:
        out["changes"] = body
    return out


def get_request(engine: Engine, tenant_id: str, change_request_id: int) -> dict[str, Any] | None:
    """One request with its changes (old and new values), or None."""
    r = los_change_request.c
    with engine.connect() as conn:
        row = conn.execute(select(los_change_request).where(
            r.change_request_id == change_request_id, r.tenant_id == tenant_id)).mappings().one_or_none()  # fmt: skip
    return None if row is None else _request_json(dict(row), with_changes=True)


def list_requests(engine: Engine, tenant_id: str, *, state: str | None = None, maker: str | None = None,
                  sanction_id: int | None = None, limit: int = 200) -> list[dict[str, Any]]:  # fmt: skip
    """Requests, newest first, without their changes (filters: state, maker, sanction)."""
    r = los_change_request.c
    q = select(los_change_request).where(r.tenant_id == tenant_id)
    if state:
        q = q.where(r.state == state)
    if maker:
        q = q.where(r.maker == maker)
    if sanction_id is not None:
        q = q.where(r.sanction_id == sanction_id)
    q = q.order_by(r.change_request_id.desc()).limit(limit)
    with engine.connect() as conn:
        return [_request_json(dict(row), with_changes=False) for row in conn.execute(q).mappings()]


def editable_fields() -> dict[str, Any]:
    """What a change may name: the borrower's fields and, per list, its fields (key columns first)."""
    names = {t.name: n for n, t in (*HOLDER_LISTS.items(), *SANCTION_LISTS.items(), *LOS_LISTS.items())} | {
        dm_sanction_holder.name: "holders"
    }
    return {
        "sanction": list(PERSON_FIELDS),
        "lists": {name: list(fields) for name, fields in LISTS.items()},
        "list_names": {short: table for table, short in names.items()},
    }  # the Sanctions page's list name -> table
