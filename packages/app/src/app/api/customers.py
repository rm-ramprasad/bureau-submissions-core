"""The customer tables, read-only (Customers page, owner 2026-12-03): search sanctions, open one with its holders,
lists and loan accounts, and its change history. Corrections are made by uploading a workbook (owner 2026-12-01 and
2026-12-03: no on-screen editing), so nothing here writes.

GET /api/customers?tenant_id=&q=&kind=&page=, GET /api/customers/<sanction_id>, GET /api/customers/<sanction_id>/history
"""

from __future__ import annotations

from typing import Any

from flask import jsonify, request
from sqlalchemy import ColumnElement, Engine, Table, func, or_, select

from app import audit, fixes
from app.api.auth import current_user
from app.api.common import body, bp, fail, message, svc
from app.api.uploads import _tenant
from canonical.customer_page import load_layout
from canonical.master.apply import ref_key
from canonical.master.tables import (
    HOLDER_LISTS,
    LOS_LISTS,
    SANCTION_LISTS,
    dm_change_log,
    dm_sanction,
    dm_sanction_account,
    dm_sanction_holder,
    dm_sanction_identifier,
    los_change_request,
)
from canonical.schema import ref_code_translation
from canonical.staging.tables import input_load

PAGE = 50
HISTORY_ROWS = 2000
KINDS = {"INDIVIDUAL", "ENTITY"}  # consumer borrowers are people, commercial ones businesses
KIND_TYPES = {"INDIVIDUAL": "CONSUMER", "ENTITY": "COMMERCIAL"}  # whose workbook the page follows
_HIDDEN = {"sanction_id", "sanction_ref_key", "tenant_id"}


def _search(q: str):
    """Sanctions matching q: its reference (punctuation and case ignored), an account number, the borrower's name
    (part of it) or a PAN."""
    s, a, i = dm_sanction.c, dm_sanction_account.c, dm_sanction_identifier.c
    text = q.strip()
    by_account = select(a.sanction_id).where(func.upper(a.account_number) == text.upper())
    by_pan = select(i.sanction_id).where(i.id_type == "PAN", func.upper(i.id_number) == text.upper())
    conditions: list[ColumnElement[bool]] = [s.sanction_id.in_(by_account), s.sanction_id.in_(by_pan),
                  func.upper(s.full_name).like(f"%{_escape(text.upper())}%", escape="\\")]  # fmt: skip
    if key := ref_key(text):
        conditions.append(s.sanction_ref_key == key)
    return or_(*conditions)


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@bp.get("/customers")
def customers_list():
    """One page of the NBFC's sanctions, newest change first, with each one's loan account count."""
    s = svc()
    tenant_id = _tenant(request.args.get("tenant_id"))
    q = (request.args.get("q") or "").strip()
    kind = (request.args.get("kind") or "").upper()
    try:
        page = max(1, int(request.args.get("page") or 1))
    except ValueError:
        fail("page must be a number")
    t, a = dm_sanction.c, dm_sanction_account.c
    accounts = (select(func.count()).where(a.sanction_id == t.sanction_id).correlate(dm_sanction)
                .scalar_subquery().label("accounts"))  # fmt: skip
    where = [t.tenant_id == tenant_id]
    if q:
        where.append(_search(q))
    if kind in KINDS:
        where.append(t.party_kind == kind)
    query = select(t.sanction_id, t.sanction_reference_number, t.full_name, t.party_kind, t.is_active,
                   t.updated_at, t.last_load_id, accounts).where(*where)  # fmt: skip
    with s.engine.connect() as conn:
        total = conn.execute(select(func.count()).select_from(dm_sanction).where(*where)).scalar_one()
        rows = conn.execute(query.order_by(t.updated_at.desc(), t.sanction_id.desc())
                            .limit(PAGE).offset((page - 1) * PAGE)).mappings().all()  # fmt: skip
    return jsonify(tenant_id=tenant_id, q=q, kind=kind if kind in KINDS else "", page=page, page_size=PAGE,
                   total=total, customers=[dict(r) for r in rows])  # fmt: skip


def _sanction(engine: Engine, tenant_id: str, sanction_id: int) -> dict[str, Any]:
    t = dm_sanction.c
    with engine.connect() as conn:
        row = conn.execute(select(dm_sanction).where(t.sanction_id == sanction_id, t.tenant_id == tenant_id)
                           ).mappings().one_or_none()  # fmt: skip
    if row is None:
        fail(f"No customer record {sanction_id}", 404)
    return dict(row)


def _rows(conn, table: Table, sanction_id: int, *order: str) -> list[dict[str, Any]]:
    query = select(table).where(table.c.sanction_id == sanction_id).order_by(*(table.c[o] for o in order))
    return [{k: v for k, v in r.items() if k not in _HIDDEN} for r in conn.execute(query).mappings()]


def _upload_names(engine: Engine, load_ids: set[int]) -> dict[int, dict[str, Any]]:
    """load_id -> the upload's file name, type, uploader and time (an upload cleared since is simply missing)."""
    if not load_ids:
        return {}
    c = input_load.c
    with engine.connect() as conn:
        rows = conn.execute(select(c.load_id, c.file_name, c.submission_type, c.loaded_by, c.loaded_at)
                            .where(c.load_id.in_(sorted(load_ids)))).mappings().all()  # fmt: skip
    return {r["load_id"]: dict(r) for r in rows}


def _code_labels(engine: Engine, submission_type: str, code_lists: set[str]) -> dict[str, dict[str, str]]:
    """code_list -> code -> "Label (output code)", for showing stored codes as the workbook names them."""
    if not code_lists:
        return {}
    t = ref_code_translation.c
    with engine.connect() as conn:
        rows = conn.execute(select(t.code_list, t.code, t.output_code, t.label)
                            .where(t.submission_type == submission_type, t.code_list.in_(sorted(code_lists)))
                            .order_by(t.code_list, t.code)).all()  # fmt: skip
    out: dict[str, dict[str, str]] = {}
    for code_list, code, output_code, label in rows:
        text = str(label).strip() if label and str(label).strip() else str(code)
        out.setdefault(code_list, {})[code] = f"{text} ({output_code})" if output_code else text
    return out


@bp.get("/customers/<int:sanction_id>")
def customer_detail(sanction_id: int):
    """One sanction as the customer tables hold it: the borrower, co-borrowers/guarantors with their IDs, phones,
    emails and addresses (holder 0 = the borrower), the sanction's lists and its loan accounts."""
    s = svc()
    tenant_id = _tenant(request.args.get("tenant_id"))
    sanction = _sanction(s.engine, tenant_id, sanction_id)
    with s.engine.connect() as conn:
        holders = _rows(conn, dm_sanction_holder, sanction_id, "holder_seq")
        holder_lists = {
            name: _rows(conn, table, sanction_id, "holder_seq", "seq") for name, table in HOLDER_LISTS.items()
        }
        lists = {
            name: _rows(conn, table, sanction_id, "seq") for name, table in {**SANCTION_LISTS, **LOS_LISTS}.items()
        }
        accounts = _rows(conn, dm_sanction_account, sanction_id, "account_number")
    loads = {sanction["first_load_id"], sanction["last_load_id"]} | {a["last_load_id"] for a in accounts}
    submission_type = KIND_TYPES.get(str(sanction["party_kind"]).upper())
    layout = load_layout(submission_type) if submission_type else None
    codes = _code_labels(s.engine, submission_type, layout.code_lists()) if layout and submission_type else {}
    return jsonify(sanction={k: v for k, v in sanction.items() if k not in ("tenant_id",)}, holders=holders,
                   holder_lists=holder_lists, lists=lists, accounts=accounts,
                   uploads={str(k): v for k, v in _upload_names(s.engine, loads).items()},
                   submission_type=submission_type, layout=layout.as_json() if layout else None,
                   codes=codes)  # fmt: skip


@bp.get("/customers/<int:sanction_id>/history")
def customer_history(sanction_id: int):
    """Every recorded change to the sanction, its lists and its loan accounts, newest first: field, old and new value,
    and the upload that made it, or the approved LOS change request (its maker and checker)."""
    s = svc()
    tenant_id = _tenant(request.args.get("tenant_id"))
    sanction = _sanction(s.engine, tenant_id, sanction_id)
    a, c = dm_sanction_account.c, dm_change_log.c
    with s.engine.connect() as conn:
        numbers = list(conn.execute(select(a.account_number).where(a.sanction_id == sanction_id)).scalars())
        account_changes = (c.entity == dm_sanction_account.name) & c.entity_key.in_(numbers or [""])
        sanction_changes = (c.entity != dm_sanction_account.name) & (c.entity_key == sanction["sanction_ref_key"])
        rows = conn.execute(select(c.change_id, c.entity, c.entity_key, c.field, c.old_value, c.new_value, c.load_id,
                                   c.changed_at, c.change_request_id)
                            .where(c.tenant_id == tenant_id, or_(sanction_changes, account_changes))
                            .order_by(c.changed_at.desc(), c.change_id.desc()).limit(HISTORY_ROWS + 1)
                            ).mappings().all()  # fmt: skip
    changes = [dict(r) for r in rows[:HISTORY_ROWS]]
    uploads = _upload_names(s.engine, {r["load_id"] for r in changes if not r["change_request_id"]})
    requests = _change_requests(s.engine, {r["change_request_id"] for r in changes if r["change_request_id"]})
    return jsonify(changes=changes, truncated=len(rows) > HISTORY_ROWS, limit=HISTORY_ROWS,
                   uploads={str(k): v for k, v in uploads.items()},
                   requests={str(k): v for k, v in requests.items()})  # fmt: skip


def _change_requests(engine: Engine, ids: set[int]) -> dict[int, dict[str, Any]]:
    """The LOS change requests behind changes (who made and who approved them, when)."""
    if not ids:
        return {}
    r = los_change_request.c
    with engine.connect() as conn:
        rows = conn.execute(select(r.change_request_id, r.kind, r.maker, r.made_at, r.checker, r.checked_at)
                            .where(r.change_request_id.in_(sorted(ids)))).mappings().all()  # fmt: skip
    return {row["change_request_id"]: dict(row) for row in rows}


SUBMISSION_ROWS = 24  # requests shown on the Submission entries tab, newest first


@bp.get("/customers/<int:sanction_id>/submissions")
def customer_submissions(sanction_id: int):
    """Submission entries (#253, Submissions only): each request whose snapshot held the sanction's loan accounts,
    newest first, with each account's result there: accepted, rejected (the rule's message) or excluded by a user."""
    from app.adjustments.tables import snapshot_adjustment_effect
    from app.requests.tables import submission_request
    from app.validation.tables import record_outcome, validation_finding

    s = svc()
    tenant_id = _tenant(request.args.get("tenant_id"))
    _sanction(s.engine, tenant_id, sanction_id)
    a, o, r = dm_sanction_account.c, record_outcome.c, submission_request.c
    f, e = validation_finding.c, snapshot_adjustment_effect.c
    with s.engine.connect() as conn:
        numbers = list(conn.execute(select(a.account_number).where(a.sanction_id == sanction_id)).scalars())
        if not numbers:
            return jsonify(requests=[], accounts=[])
        reqs = conn.execute(
            select(r.request_id, r.batch_id, r.as_of_date, r.submission_type, r.bureau_code, r.status, r.snapshot_id)
            .where(r.tenant_id == tenant_id, r.snapshot_id.in_(
                select(o.snapshot_id).where(o.account_key.in_(numbers)).distinct()))
            .order_by(r.request_id.desc())
        ).mappings().all()  # fmt: skip
        snaps = list(dict.fromkeys(x["snapshot_id"] for x in reqs))[:SUBMISSION_ROWS]
        outcomes = conn.execute(select(o.snapshot_id, o.account_key, o.outcome, o.reason_rule_id).where(
            o.snapshot_id.in_(snaps or [-1]), o.account_key.in_(numbers))).mappings().all()  # fmt: skip
        messages = {
            (m["snapshot_id"], m["account_key"], m["rule_id"]): m["message"]
            for m in conn.execute(
                select(f.snapshot_id, f.account_key, f.rule_id, f.message).where(
                    f.snapshot_id.in_(snaps or [-1]), f.account_key.in_(numbers)
                )
            ).mappings()
        }
        excluded = {
            (x.snapshot_id, x.account_key)
            for x in conn.execute(
                select(e.snapshot_id, e.account_key).where(
                    e.snapshot_id.in_(snaps or [-1]), e.account_key.in_(numbers), e.action.like("EXCLUDE%")
                )
            )
        }
    per: dict[tuple[int, str], dict[str, Any]] = {}
    for x in outcomes:  # one row per party of an account: the account is rejected when any party is
        key = (x["snapshot_id"], x["account_key"])
        got = per.setdefault(key, {"account_number": x["account_key"], "result": "ACCEPTED", "message": None})
        if x["outcome"] != "ACCEPTED" and got["result"] == "ACCEPTED":
            got["result"] = "REJECTED"
            got["message"] = messages.get((*key, x["reason_rule_id"])) or x["reason_rule_id"]
    for key in excluded:
        per[key] = {"account_number": key[1], "result": "EXCLUDED", "message": "Left out by a user (exclusion)"}
    out = []
    for snap in snaps:
        rows = [v for (sid, _), v in sorted(per.items()) if sid == snap]
        first = next(x for x in reqs if x["snapshot_id"] == snap)
        out.append({
            "batch_id": first["batch_id"], "as_of_date": first["as_of_date"].isoformat(),
            "submission_type": first["submission_type"],
            "bureaus": sorted({x["bureau_code"] for x in reqs if x["snapshot_id"] == snap and x["bureau_code"]}),
            "status": first["status"], "accounts": rows,
        })  # fmt: skip
    return jsonify(requests=out, accounts=numbers)


# ---------------------------------------------------------------- Ask Credit to fix (#253)
def _fix_json(r: dict[str, Any]) -> dict[str, Any]:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}


@bp.get("/customers/<int:sanction_id>/fix-requests")
def sanction_fix_requests(sanction_id: int):
    """The sanction's fix requests, newest first (Credit and Submissions)."""
    s = svc()
    tenant_id = _tenant(request.args.get("tenant_id"))
    _sanction(s.engine, tenant_id, sanction_id)
    return jsonify(requests=[_fix_json(r) for r in fixes.listed(s.engine, tenant_id, sanction_id)])


@bp.post("/customers/<int:sanction_id>/fix-requests")
def ask_credit_to_fix(sanction_id: int):
    """A Submissions user asks Credit to fix the sanction: {note, field}."""
    s = svc()
    b = body()
    tenant_id = _tenant(b.get("tenant_id") or request.args.get("tenant_id"))
    sanction = _sanction(s.engine, tenant_id, sanction_id)
    try:
        fix_id = fixes.raise_request(s.engine, tenant_id, sanction_id, b.get("note"), b.get("field"), current_user())
    except fixes.FixError as exc:
        fail(str(exc))
    audit.record(s.engine, current_user(), "FIX_REQUESTED", tenant_id=tenant_id,
                 target=sanction["sanction_reference_number"], after={"fix_request_id": fix_id})  # fmt: skip
    return message(f"Sent to the Credit team (fix request {fix_id}).", 201, fix_request_id=fix_id)


@bp.get("/fix-requests")
def open_fix_requests():
    """Open fix requests of every sanction, newest first, with the sanction's number and name (Credit's list)."""
    s = svc()
    tenant_id = _tenant(request.args.get("tenant_id"))
    rows = fixes.listed(s.engine, tenant_id, state=fixes.OPEN)
    t = dm_sanction.c
    with s.engine.connect() as conn:
        names = {r.sanction_id: (r.sanction_reference_number, r.full_name) for r in conn.execute(
            select(t.sanction_id, t.sanction_reference_number, t.full_name).where(
                t.sanction_id.in_([r["sanction_id"] for r in rows] or [-1])))}  # fmt: skip
    return jsonify(requests=[
        {**_fix_json(r), "sanction_reference_number": names.get(r["sanction_id"], ("", ""))[0],
         "full_name": names.get(r["sanction_id"], ("", ""))[1]} for r in rows])  # fmt: skip


@bp.post("/fix-requests/<int:fix_request_id>/close")
def close_fix_request(fix_request_id: int):
    """Close an open fix request by hand: {note} (Credit or Submissions)."""
    s = svc()
    b = body()
    tenant_id = _tenant(b.get("tenant_id") or request.args.get("tenant_id"))
    try:
        row = fixes.close(s.engine, tenant_id, fix_request_id, current_user(), b.get("note"))
    except fixes.FixError as exc:
        fail(str(exc))
    audit.record(s.engine, current_user(), "FIX_CLOSED", tenant_id=tenant_id, target=str(row["sanction_id"]),
                 reason=(b.get("note") or "")[:500], after={"fix_request_id": fix_request_id})  # fmt: skip
    return message(f"Fix request {fix_request_id} closed.")
