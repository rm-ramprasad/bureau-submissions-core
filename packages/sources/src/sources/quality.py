"""Data quality of the upload (owner 2026-12-14): findings the operations team works on and fixes in the workbook.
Warnings only: they never stop an upload or a request. Read live from the customer tables, so a finding goes away when
the corrected workbook is uploaded.

Same borrower, different details: the PAN identifies the borrower. When one PAN is the borrower of several active
sanctions, its BS-sheet details and other IDs must agree across them, and so must its addresses of the same address
type (an address type on only one sanction is no difference). Member branch codes are the sanction's, not the
borrower's, and are left out. Its RS people and SS rows are compared too, as whole lists per sanction (U3,
owner 2026-12-14: RS and SS swapped between two sanctions of one borrower): a sanction can rightly differ, so ops
checks the sanction letters.

Per sanction (owner 2026-12-14, Commercial-upload-issues.md): a guarantor listed twice on the GS sheet (same PAN, or
same name when there is no PAN); never dropped, only flagged. An RS relationship type that Annexure D part A does not
allow for the borrower's legal constitution (U1: a proprietorship with an "Other Director"): the bureau rejects it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Connection, Engine, and_, select, true

from bureau_core.types import type_definitions
from canonical.customer_page import Field, PageLayout, load_layout
from canonical.master.apply import AccountIn, SanctionIn, apply_on, ref_key
from canonical.master.tables import (
    dm_sanction,
    dm_sanction_address,
    dm_sanction_guarantor,
    dm_sanction_identifier,
    dm_sanction_relationship,
    dm_sanction_security,
)
from canonical.staging.tables import input_load
from sources.master import SELECTION

NOT_THE_BORROWERS = {"branch_code", "previous_branch_code"}  # the sanction's (BS sheet), not the borrower's


@dataclass(frozen=True)
class SanctionRef:
    sanction_id: int
    reference: str
    name: str
    upload: str  # the file that last wrote the sanction
    uploaded_at: datetime | None


@dataclass
class Difference:
    sheet: str  # the workbook sheet to fix
    area: str  # "Borrower", "ID: CIN", "Address: 04"
    field: str  # the workbook header
    column: str  # the customer table column
    code_list: str | None
    values: dict[int, str]  # sanction_id -> the value ("" when blank)


@dataclass
class SameBorrower:
    pan: str
    name: str
    sanctions: list[SanctionRef]
    differences: list[Difference] = field(default_factory=list)


@contextmanager
def _connect(bind: Engine | Connection) -> Iterator[Connection]:
    """A connection: the one given (e.g. inside an upload's trial save), or a new one from the engine."""
    if isinstance(bind, Connection):
        yield bind
    else:
        with bind.connect() as conn:
            yield conn


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime | date):
        return value.isoformat()[:10]
    if isinstance(value, Decimal | float):
        return format(Decimal(str(value)).normalize(), "f")
    return " ".join(str(value).split())


def _pan(value: Any) -> str:
    return "".join(ch for ch in str(value or "").upper() if ch.isalnum())


def _tab(page: PageLayout, sheet: str):
    return next((t for t in page.tabs if t.sheet == sheet), None)


def _differs(values: dict[int, str]) -> bool:
    return len(set(values.values())) > 1


RELATED_LISTS = (
    ("RS", "Related parties", "Name · PAN · relationship"),
    ("SS", "Securities", "Type · value · asset ID"),
)


def _related_lists(conn, ids: list[int]) -> dict[str, dict[int, str]]:
    """Per sanction, its RS people and SS rows as one sorted text each (order on the sheet does not matter)."""
    r, ss = dm_sanction_relationship, dm_sanction_security
    lists: dict[str, dict[int, list[str]]] = {"RS": defaultdict(list), "SS": defaultdict(list)}
    for row in conn.execute(select(r.c.sanction_id, r.c.full_name, r.c.pan, r.c.relationship_type)
                            .where(r.c.sanction_id.in_(ids))):  # fmt: skip
        lists["RS"][row.sanction_id].append(
            " · ".join((_text(row.full_name), _pan(row.pan), _text(row.relationship_type)))
        )
    for row in conn.execute(select(ss.c.sanction_id, ss.c.security_type, ss.c.security_value, ss.c.asset_id)
                            .where(ss.c.sanction_id.in_(ids))):  # fmt: skip
        lists["SS"][row.sanction_id].append(
            " · ".join((_text(row.security_type), _text(row.security_value), _text(row.asset_id)))
        )
    return {sheet: {sid: "; ".join(sorted(v)) for sid, v in by.items()} for sheet, by in lists.items()}


def same_borrower(bind: Engine | Connection, tenant_id: str, submission_type: str) -> list[SameBorrower]:
    """Every PAN that is the borrower of two or more active sanctions with details that do not agree."""
    selection = SELECTION.get(str(submission_type).upper())
    page = load_layout(str(submission_type).upper())
    if selection is None or page is None:
        return []
    s, i, a, load = dm_sanction, dm_sanction_identifier, dm_sanction_address, input_load
    bs, as_ = _tab(page, "BS"), _tab(page, "AS")
    fields: tuple[Field, ...] = tuple(f for f in (bs.fields if bs else ()) if f.name not in NOT_THE_BORROWERS)
    with _connect(bind) as conn:
        rows = conn.execute(
            select(s, i.c.id_number.label("pan"), load.c.file_name, load.c.loaded_at)
            .select_from(
                s.join(i, and_(i.c.sanction_id == s.c.sanction_id, i.c.holder_seq == 0, i.c.id_type == "PAN"))
                .outerjoin(load, load.c.load_id == s.c.last_load_id)
            )
            .where(s.c.tenant_id == tenant_id, s.c.is_active == true(), s.c.party_kind == selection.borrower_kind)
            .order_by(s.c.sanction_reference_number)
        ).mappings().all()  # fmt: skip
        by_pan: dict[str, list] = defaultdict(list)
        for row in rows:
            if _pan(row["pan"]):
                by_pan[_pan(row["pan"])].append(row)
        groups = {pan: rs for pan, rs in by_pan.items() if len({r["sanction_id"] for r in rs}) > 1}
        ids = [r["sanction_id"] for rs in groups.values() for r in rs]
        other_ids: dict[int, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        addresses: dict[int, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        if ids:
            for sid, kind, number in conn.execute(
                select(i.c.sanction_id, i.c.id_type, i.c.id_number).where(
                    i.c.sanction_id.in_(ids), i.c.holder_seq == 0, i.c.id_type != "PAN"
                )
            ):
                other_ids[sid][str(kind)].add(_text(number).upper())
            for adr in conn.execute(
                select(a).where(a.c.sanction_id.in_(ids), a.c.holder_seq == 0).order_by(a.c.seq)
            ).mappings():  # fmt: skip
                addresses[adr["sanction_id"]][_text(adr["address_category"])].append(adr)
            related = _related_lists(conn, ids)

    out: list[SameBorrower] = []
    address_columns = next((t.columns for t in (as_.tables if as_ else ()) if t.list == "addresses"), ())
    for pan, rs in sorted(groups.items()):
        refs = [SanctionRef(r["sanction_id"], r["sanction_reference_number"], r["full_name"] or "", r["file_name"] or "",
                            r["loaded_at"]) for r in rs]  # fmt: skip
        group = SameBorrower(pan, refs[0].name, refs)
        for f in fields:
            values = {r["sanction_id"]: _text(r[f.name]) for r in rs}
            if _differs(values):
                group.differences.append(Difference("BS", "Borrower", f.header or f.label, f.name, f.code_list, values))
        for kind in sorted({k for r in rs for k in other_ids[r["sanction_id"]]}):
            values = {r["sanction_id"]: ", ".join(sorted(other_ids[r["sanction_id"]].get(kind, ()))) for r in rs}
            if _differs(values):
                group.differences.append(Difference("BS", f"ID: {kind}", kind, "id_number", None, values))
        for category in sorted({c for r in rs for c in addresses[r["sanction_id"]]}):
            having = [r["sanction_id"] for r in rs if addresses[r["sanction_id"]].get(category)]
            if len(having) < 2:  # the address type is on one sanction only: nothing to compare
                continue
            for col in address_columns:
                if col.name == "address_category":
                    continue
                values = {
                    sid: " / ".join(dict.fromkeys(_text(x[col.name]) for x in addresses[sid][category]))
                    for sid in having
                }
                if _differs(values):
                    group.differences.append(
                        Difference(
                            "AS",
                            f"Address: {category or '(no type)'}",
                            col.header or col.label,
                            col.name,
                            col.code_list,
                            values,
                        )
                    )
        for sheet, area, label in RELATED_LISTS:
            values = {r["sanction_id"]: related[sheet].get(r["sanction_id"], "") for r in rs}
            if _differs(values):
                group.differences.append(Difference(sheet, area, label, sheet.lower(), None, values))
        if group.differences:
            out.append(group)
    return out


@dataclass
class SanctionFinding:
    sanction: SanctionRef
    sheet: str
    field: str  # what is wrong, in workbook words
    value: str  # the value as written
    detail: str


def _sanctions(conn, tenant_id: str, kind: str, ids: set[int]) -> dict[int, tuple[SanctionRef, Any]]:
    s, load = dm_sanction, input_load
    if not ids:
        return {}
    rows = conn.execute(
        select(s.c.sanction_id, s.c.sanction_reference_number, s.c.full_name, s.c.legal_constitution,
               load.c.file_name, load.c.loaded_at)
        .select_from(s.outerjoin(load, load.c.load_id == s.c.last_load_id))
        .where(s.c.tenant_id == tenant_id, s.c.is_active == true(), s.c.party_kind == kind, s.c.sanction_id.in_(ids))
    ).all()  # fmt: skip
    return {
        r.sanction_id: (
            SanctionRef(r.sanction_id, r.sanction_reference_number, r.full_name or "", r.file_name or "", r.loaded_at),
            r.legal_constitution,
        )
        for r in rows
    }


def _active_ids(conn, tenant_id: str, kind: str):
    s = dm_sanction
    return select(s.c.sanction_id).where(s.c.tenant_id == tenant_id, s.c.is_active == true(), s.c.party_kind == kind)


def _order(findings: list[SanctionFinding]) -> list[SanctionFinding]:
    return sorted(findings, key=lambda f: (f.sanction.reference, f.field, f.value))


def duplicate_guarantors(bind: Engine | Connection, tenant_id: str, submission_type: str) -> list[SanctionFinding]:
    """GS rows of one sanction for the same guarantor: same PAN, or same name when neither has a PAN."""
    selection = SELECTION.get(str(submission_type).upper())
    if selection is None:
        return []
    g = dm_sanction_guarantor
    with _connect(bind) as conn:
        rows = conn.execute(
            select(g.c.sanction_id, g.c.seq, g.c.full_name, g.c.pan)
            .where(g.c.sanction_id.in_(_active_ids(conn, tenant_id, selection.borrower_kind)))
            .order_by(g.c.sanction_id, g.c.seq)
        ).all()  # fmt: skip
        seen: dict[tuple[int, str], list] = defaultdict(list)
        for r in rows:
            key = f"PAN {_pan(r.pan)}" if _pan(r.pan) else f"NAME {_text(r.full_name).upper()}"
            if key != "NAME ":
                seen[(r.sanction_id, key)].append(r)
        dups = {k: v for k, v in seen.items() if len(v) > 1}
        refs = _sanctions(conn, tenant_id, selection.borrower_kind, {sid for sid, _ in dups})
    out = []
    for (sid, key), rs in dups.items():
        if sid not in refs:
            continue
        names = " / ".join(dict.fromkeys(_text(r.full_name) for r in rs))
        how = "the same PAN" if key.startswith("PAN") else "the same name (no PAN)"
        out.append(SanctionFinding(refs[sid][0], "GS", "Guarantor listed more than once",
                                   f"{names} {_pan(rs[0].pan)}".strip(),
                                   f"{len(rs)} GS rows with {how}; every copy goes to the bureau. Keep one row."))  # fmt: skip
    return _order(out)


def relationship_not_allowed(bind: Engine | Connection, tenant_id: str, submission_type: str) -> list[SanctionFinding]:
    """RS relationship types Annexure D part A does not allow for the borrower's legal constitution."""
    name = str(submission_type).upper()
    selection = SELECTION.get(name)
    definition = next((d for st, d in type_definitions().items() if str(st) == name), None)
    if selection is None or definition is None:
        return []
    r = dm_sanction_relationship
    with _connect(bind) as conn:
        rows = conn.execute(
            select(r.c.sanction_id, r.c.full_name, r.c.relationship_type)
            .where(r.c.sanction_id.in_(_active_ids(conn, tenant_id, selection.borrower_kind)),
                   r.c.relationship_type.is_not(None))
            .order_by(r.c.sanction_id, r.c.seq)
        ).all()  # fmt: skip
        refs = _sanctions(conn, tenant_id, selection.borrower_kind, {x.sanction_id for x in rows})
    out = []
    for x in rows:
        if x.sanction_id not in refs:
            continue
        ref, constitution = refs[x.sanction_id]
        allowed = definition.groups.get(f"relationship_for_{constitution}")
        if allowed is None or str(x.relationship_type) in allowed:  # no list for the constitution: not checked
            continue
        out.append(SanctionFinding(ref, "RS", "Relationship not allowed for the borrower's constitution",
                                   f"{_text(x.full_name)}: {x.relationship_type}",
                                   f"{constitution}: allowed {', '.join(allowed)} (Annexure D part A); "
                                   "the bureau rejects the borrower's record"))  # fmt: skip
    return _order(out)


@dataclass
class UploadFindings:
    """The data quality findings that involve one upload's sanctions, as they would be once it is saved."""

    same_borrower: list[SameBorrower] = field(default_factory=list)
    duplicate_guarantors: list[SanctionFinding] = field(default_factory=list)
    relationship_not_allowed: list[SanctionFinding] = field(default_factory=list)


def upload_findings(
    engine: Engine,
    tenant_id: str,
    submission_type: str,
    load_id: int,
    sanctions: Sequence[SanctionIn],
    accounts: Sequence[AccountIn] = (),
) -> UploadFindings:
    """Save the upload on trial, run the data quality page's own checks, and roll back: nothing is kept. Only findings
    that touch a sanction of this upload are returned (a same-borrower group when any of its sanctions is in it)."""
    keys = {ref_key(x.sanction_reference_number) for x in sanctions}
    if not keys or SELECTION.get(str(submission_type).upper()) is None:
        return UploadFindings()
    s = dm_sanction
    with engine.connect() as conn:
        trial = conn.begin()
        try:
            apply_on(conn, tenant_id, load_id, sanctions, accounts)
            ids: set[int] = set()
            part = sorted(keys)
            for i in range(0, len(part), 500):
                ids.update(conn.execute(select(s.c.sanction_id).where(
                    s.c.tenant_id == tenant_id, s.c.sanction_ref_key.in_(part[i : i + 500]))).scalars())  # fmt: skip
            out = UploadFindings(
                [g for g in same_borrower(conn, tenant_id, submission_type)
                 if any(x.sanction_id in ids for x in g.sanctions)],
                [f for f in duplicate_guarantors(conn, tenant_id, submission_type) if f.sanction.sanction_id in ids],
                [f for f in relationship_not_allowed(conn, tenant_id, submission_type)
                 if f.sanction.sanction_id in ids],
            )  # fmt: skip
        finally:
            trial.rollback()
    return out
