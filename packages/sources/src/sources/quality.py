"""Data quality of the upload (owner 2026-12-14): findings the operations team works on and fixes in the workbook.
Warnings only: they never stop an upload or a request. Read live from the customer tables, so a finding goes away when
the corrected workbook is uploaded.

Same borrower, different details: the PAN identifies the borrower. When one PAN is the borrower of several active
sanctions, its BS-sheet details and other IDs must agree across them, and so must its addresses of the same address
type (an address type on only one sanction is no difference). Member branch codes are the sanction's, not the
borrower's, and are left out.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Engine, and_, select, true

from canonical.customer_page import Field, PageLayout, load_layout
from canonical.master.tables import dm_sanction, dm_sanction_address, dm_sanction_identifier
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


def same_borrower(engine: Engine, tenant_id: str, submission_type: str) -> list[SameBorrower]:
    """Every PAN that is the borrower of two or more active sanctions with details that do not agree."""
    selection = SELECTION.get(str(submission_type).upper())
    page = load_layout(str(submission_type).upper())
    if selection is None or page is None:
        return []
    s, i, a, load = dm_sanction, dm_sanction_identifier, dm_sanction_address, input_load
    bs, as_ = _tab(page, "BS"), _tab(page, "AS")
    fields: tuple[Field, ...] = tuple(f for f in (bs.fields if bs else ()) if f.name not in NOT_THE_BORROWERS)
    with engine.connect() as conn:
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

    out: list[SameBorrower] = []
    address_columns = next((t.columns for t in (as_.tables if as_ else ()) if t.list == "addresses"), ())
    for pan, rs in sorted(groups.items()):
        refs = [SanctionRef(r["sanction_id"], r["sanction_reference_number"], r["full_name"] or "", r["file_name"] or "",
                            r["loaded_at"]) for r in rs]  # fmt: skip
        group = SameBorrower(pan, refs[0].name, refs)
        for f in fields:
            values = {r["sanction_id"]: _text(r[f.name]) for r in rs}
            if _differs(values):
                group.differences.append(Difference("BS", "Borrower", f.label, f.name, f.code_list, values))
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
                            "AS", f"Address: {category or '(no type)'}", col.label, col.name, col.code_list, values
                        )
                    )
        if group.differences:
            out.append(group)
    return out
