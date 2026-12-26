"""Checks on a sanction entered in the LOS (L2-3): the type's upload rules (types/<type>/input_checks.yaml), run on the
sanction as it would be once a change is approved.

The upload rules name workbook columns; the field map (types/<type>/fieldmap.yaml) says which customer-table field
each column is kept in, so the same rule is run on that field. A rule on a label column (a workbook label) checks
that the field holds a code of its code list. Rules about the workbook's own shape (a row in another sheet, one row
per reference, rows that agree, the loan system for a date) have no meaning for one sanction on a form and are not
run; dates and numbers are typed by the write service already, so `date` rules need nothing more.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from sqlalchemy import Connection, select, true

from canonical.fieldmap import MappedColumn, Target, load_fieldmap
from canonical.master.tables import HOLDER_LISTS, LOS_LISTS, SANCTION_LISTS, dm_sanction
from canonical.schema import ref_code_translation
from canonical.staging.checks import Check, load_checks

RUN = {"required", "any_of", "pattern", "label", "code", "min_age", "not_before", "not_after_as_of"}
NOT_RUN = {"duplicate", "unique_where", "consistent", "in_source", "in_sheet", "label_matches_code", "date",
           "pin_state"}  # fmt: skip
BORROWER = 0  # holder_seq of the borrower in the holder lists
PICK_COLUMN = {"identifiers": "id_type", "phones": "phone_type"}  # identifiers[PAN]; other picks are a seq
ALL_LISTS = {**HOLDER_LISTS, **SANCTION_LISTS, **LOS_LISTS}  # list name -> table
SEVERITY = {"block": "ERROR", "warn": "WARN"}


@dataclass(frozen=True)
class Issue:
    severity: str  # ERROR: cannot be sent or approved; WARN: shown only
    code: str
    sheet: str  # the upload sheet, which is also the tab of the Sanctions page
    row: int | None  # 1-based row of the tab's table; None for a field of the sanction
    field: str  # the field's name (column header as in the workbook)
    message: str
    list: str | None = None  # where the form shows it (owner 2026-12-26): "sanction" or a list of the page layout
    columns: tuple[str, ...] = ()  # the field(s) of that list

    def as_json(self) -> dict[str, Any]:
        return {**asdict(self), "columns": list(self.columns)}


def sanction_after(conn: Connection, tenant_id: str, sanction_ref_key: str, fields: dict[str, Any],
                   lists: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:  # fmt: skip
    """The sanction as it would be with a change: the saved values (none for a new one) with the change's fields and
    lists on top. Lists are keyed by table name, as the write service keeps them."""
    saved = conn.execute(select(dm_sanction).where(dm_sanction.c.tenant_id == tenant_id,
                                                   dm_sanction.c.sanction_ref_key == sanction_ref_key)).mappings().first()  # fmt: skip
    values = dict(saved) if saved is not None else {}
    out_lists: dict[str, list[dict[str, Any]]] = {}
    for table in ALL_LISTS.values():
        if table.name in lists:
            out_lists[table.name] = [dict(r) for r in lists[table.name]]
        elif saved is not None:
            q = select(table).where(table.c.sanction_id == saved["sanction_id"])
            out_lists[table.name] = [dict(r) for r in conn.execute(q).mappings()]
        else:
            out_lists[table.name] = []
    return {"sanction": {**values, **fields}, "lists": out_lists}


def request_after(conn: Connection, tenant_id: str, sanction_ref_key: str, changes_json: str) -> dict[str, Any]:
    """sanction_after for a stored request (its changes column)."""
    body = json.loads(changes_json)
    fields = {k: v["new"] for k, v in (body.get("sanction") or {}).items()}
    lists = {k: v["new"] for k, v in (body.get("lists") or {}).items()}
    return sanction_after(conn, tenant_id, sanction_ref_key, fields, lists)


class _Codes:
    """The active codes of each code list (ref_code_translation.code), read once per code list."""

    def __init__(self, conn: Connection, submission_type: str) -> None:
        self.conn, self.type = conn, submission_type
        self.cache: dict[str, set[str]] = {}

    def of(self, code_list: str) -> set[str]:
        if code_list not in self.cache:
            t = ref_code_translation.c
            rows = self.conn.execute(select(t.code).where(t.submission_type == self.type, t.code_list == code_list,
                                                          t.is_active == true())).scalars()  # fmt: skip
            self.cache[code_list] = {str(r).strip() for r in rows if r is not None}
        return self.cache[code_list]


def _rows(after: dict[str, Any], target: Target, sheet_rows: str) -> list[tuple[int | None, dict[str, Any]]]:
    """The records a target's column is read from: (row number on the tab, record)."""
    if target.table == "sanction":
        return [(None, after["sanction"])]
    table = ALL_LISTS.get(target.table)
    if table is None:
        return []
    rows = after["lists"].get(table.name) or []
    if target.table in HOLDER_LISTS:
        rows = [r for r in rows if r.get("holder_seq") in (BORROWER, None)]
    if target.pick is not None:
        column = PICK_COLUMN.get(target.table, "seq")
        rows = [r for r in rows if str(r.get(column)) == target.pick]
    rows = sorted(rows, key=lambda r: (r.get("seq") is None, r.get("seq") or 0))
    if sheet_rows == "one":  # a field of the sanction kept in a list row (PAN in identifiers)
        return [(None, rows[0] if rows else {})]
    return [(i + 1, r) for i, r in enumerate(rows)]


def _blank(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else str(v)


def _as_date(v: Any) -> date | None:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def check_sanction(conn: Connection, submission_type: str, after: dict[str, Any], *,
                   today: date | None = None) -> list[Issue]:  # fmt: skip
    """The type's upload rules run on one sanction (sanction_after); errors first."""
    checks, fmap = load_checks(submission_type), load_fieldmap(submission_type)
    if checks is None or fmap is None:
        return []
    today = today or date.today()
    codes = _Codes(conn, submission_type)
    out: list[Issue] = []
    for block in checks.sheets:
        try:
            sheet = fmap.sheet(block.sheet)
        except StopIteration:
            continue
        mapped = {c.column: c for c in sheet.columns}
        for c in block.checks:
            if c.check in RUN:
                out.extend(_run(c, block.sheet, sheet.rows, mapped, after, codes, today))
    out.extend(_security_complete(submission_type, after))
    return sorted(out, key=lambda i: (i.severity != "ERROR", i.sheet, i.row or 0))


def _run(c: Check, sheet: str, sheet_rows: str, mapped: dict[str, MappedColumn], after: dict[str, Any],
         codes: _Codes, today: date) -> list[Issue]:  # fmt: skip
    cols = [mapped[x] for x in c.columns if x in mapped and mapped[x].target is not None]
    out: list[Issue] = []

    def issue(row: int | None, col: MappedColumn, detail: str) -> None:
        where = f"{sheet} row {row}: " if row else f"{sheet}: "
        assert col.target is not None
        out.append(Issue(SEVERITY[c.severity], f"DQ.{c.id}", sheet, row, col.header,
                         f"{where}{c.message} ({col.header}{': ' + detail if detail else ''})",
                         col.target.table, (col.target.column,)))  # fmt: skip

    if c.check == "any_of":  # one of the columns is filled; they may be kept in one field (or: name / entity name)
        targets = {str(x.target): x for x in cols}
        if len(targets) == 1:
            col = next(iter(targets.values()))
            assert col.target is not None
            for n, r in _rows(after, col.target, sheet_rows):
                if _blank(r.get(col.target.column)):
                    out.append(Issue(SEVERITY[c.severity], f"DQ.{c.id}", sheet, n, col.header,
                                     f"{sheet}{f' row {n}' if n else ''}: {c.message} ({col.header} is empty)",
                                     col.target.table, (col.target.column,)))  # fmt: skip
        return out
    for col in cols:
        assert col.target is not None
        for n, r in _rows(after, col.target, sheet_rows):
            v = r.get(col.target.column)
            if c.check == "required":
                if _blank(v):
                    issue(n, col, "empty")
            elif _blank(v):
                continue
            elif c.check == "pattern":
                if not re.search(c.options["pattern"], _text(v)):
                    issue(n, col, _text(v))
            elif c.check in ("label", "code"):
                allowed = codes.of(str(c.options["code_list"]))
                if allowed and _text(v) not in allowed:
                    issue(n, col, f"{_text(v)} is not a code of {c.options['code_list']}")
            elif c.check == "min_age":
                d = _as_date(v)
                years = int(c.options["years"])
                if d is not None and (today.year - d.year - ((today.month, today.day) < (d.month, d.day))) < years:
                    issue(n, col, f"{d:%d-%m-%Y}: under {years}")
            elif c.check == "not_after_as_of":
                d = _as_date(v)
                if d is not None and d > today:
                    issue(n, col, f"{d:%d-%m-%Y} is after today")
            elif c.check == "not_before":
                other = mapped.get(c.options["other"])
                d = _as_date(v)
                o = _as_date(r.get(other.target.column)) if other is not None and other.target is not None else None
                if d is not None and o is not None and d < o:
                    issue(n, col, f"{d:%d-%m-%Y} is before {other.header if other else ''} {o:%d-%m-%Y}")
    return out


SECURITY_SHEET = "Security"  # the LOS tab


def _security_complete(submission_type: str, after: dict[str, Any]) -> list[Issue]:
    """Owner 2026-12-25 (#238): a security has one set of fields, and the credit team fills every one of them (the
    Commercial file reads some, the NeSL file others, the documents others). The fields are the Security list's
    columns on the Sanctions page (customer_page.yaml); an upload is not checked here."""
    from canonical.customer_page import load_layout

    layout = load_layout(submission_type)
    table = SANCTION_LISTS["securities"]
    columns = [c for t in (layout.tabs if layout else ()) for tb in t.tables
               if tb.list == "securities" and not tb.readonly for c in tb.columns]  # fmt: skip
    out: list[Issue] = []
    for n, r in enumerate(sorted(after["lists"].get(table.name) or [], key=lambda r: r.get("seq") or 0), 1):
        empty = [c for c in columns if _blank(r.get(c.name))]
        if empty:
            labels = ", ".join(c.label for c in empty)
            out.append(Issue("ERROR", "LOS.SECURITY_INCOMPLETE", SECURITY_SHEET, n, labels,
                             f"{SECURITY_SHEET} row {n}: fill every field ({labels} empty)", "securities",
                             tuple(c.name for c in empty)))  # fmt: skip
    return out


def required_fields(submission_type: str) -> dict[str, list[str]]:
    """The fields the form marks as required (owner 2026-12-26): those a blocking `required` upload rule names, and
    every field of a security. Keyed like Issue.list: "sanction" or a list of the page layout."""
    from canonical.customer_page import load_layout

    out: dict[str, set[str]] = {}
    checks, fmap = load_checks(submission_type), load_fieldmap(submission_type)
    if checks is not None and fmap is not None:
        for block in checks.sheets:
            try:
                mapped = {c.column: c for c in fmap.sheet(block.sheet).columns}
            except StopIteration:
                continue
            for c in block.checks:
                if c.check != "required" or c.severity != "block":
                    continue
                for name in c.columns:
                    col = mapped.get(name)
                    if col is not None and col.target is not None and col.target.pick is None:
                        out.setdefault(col.target.table, set()).add(col.target.column)
    layout = load_layout(submission_type)
    for t in layout.tabs if layout else ():
        for tb in t.tables:
            if tb.list == "securities" and not tb.readonly:
                out.setdefault("securities", set()).update(c.name for c in tb.columns)
    return {k: sorted(v) for k, v in out.items()}
