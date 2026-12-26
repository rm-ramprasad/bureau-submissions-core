"""Customer page layout per submission type (owner 2026-12-06): tabs that follow the input workbook's sheets, with each
customer-table field labelled by the workbook header it came from. One file per type,
canonical/types/<type>/customer_page.yaml:

  tabs:
  - title: Borrower (BS)
    sheet: BS                       # the workbook sheet the tab follows (a sheet of the type's inputs.yaml)
    fields:                         # dm_sanction fields shown as label / value pairs
      full_name: Borrower‟s Name    # a plain string is a header of that sheet (checked)
      legal_constitution: {header: Borrowers Legal Constitution (Name), code_list: legal_constitution}
    tables:                         # lists shown as tables, a row per item
    - list: identifiers             # holder lists (borrower rows) / sanction lists / holders
      title: IDs
      columns:
        id_type: {label: ID, values: {PAN: PAN}}   # label = a caption that is not a header; values = code -> header
        id_number: {label: Number}

code_list shows a stored code as "Label (output code)" from automn.ref_code_translation. Nothing is stored: the page
reads the customer tables as they are.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from typing import Any

import yaml
from sqlalchemy import Boolean, Date, DateTime, Integer, Numeric

from bureau_core.text import normalise_header
from canonical.master.tables import HOLDER_LISTS, LOS_LISTS, SANCTION_LISTS, dm_sanction, dm_sanction_holder
from canonical.staging.spec import SpecError, load_spec, type_file

LISTS = {**{name: t for name, t in HOLDER_LISTS.items()}, **SANCTION_LISTS, **LOS_LISTS, "holders": dm_sanction_holder}


def clean_label(header: str) -> str:
    """A workbook header as a form label (owner 2026-12-26): the header itself is kept (tooltip, `header`)."""
    text = header.replace("\u201f", "'").replace("\u2019", "'").replace("\u2018", "'")
    text = re.sub(r"\s*\((Name|Code)\)\s*$", "", text)
    return re.sub(r"\s+", " ", text).strip()


def field_kind(column: Any, code_list: str | None) -> tuple[str, int | None]:
    """How the form enters a field (owner 2026-12-26): code, date, amount, number, boolean, long or text; and the
    longest text it takes."""
    if code_list:
        return "code", None
    t = column.type
    if isinstance(t, Boolean):
        return "boolean", None
    if isinstance(t, (Date, DateTime)):
        return "date", None
    if isinstance(t, Numeric) and not isinstance(t, Integer):
        return ("amount" if (t.scale or 0) == 2 else "number"), None
    if isinstance(t, Integer):
        return "number", None
    length = getattr(t, "length", None)
    return ("long" if length and length >= 500 else "text"), length


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    from_sheet: bool  # the label is a header of the tab's sheet
    code_list: str | None = None
    values: tuple[tuple[str, str], ...] = ()
    header: str | None = None  # the workbook header, kept to compare with the sheet (owner 2026-12-26)
    kind: str = "text"
    length: int | None = None

    def as_json(self) -> dict[str, Any]:
        return {"name": self.name, "label": self.label, "from_sheet": self.from_sheet, "code_list": self.code_list,
                "values": dict(self.values), "header": self.header, "kind": self.kind, "length": self.length}  # fmt: skip


@dataclass(frozen=True)
class TableLayout:
    list: str
    title: str
    columns: tuple[Field, ...]
    readonly: bool = False  # shown, never edited in the LOS (old NeSL_Security rows, owner 2026-12-25 #238)
    cards: bool = False  # a card per row, its fields in groups (wide lists, owner 2026-12-26)
    summary: tuple[str, ...] = ()  # the columns a card's header shows
    groups: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (title, columns): how the form groups the fields


@dataclass(frozen=True)
class Tab:
    title: str
    sheet: str
    fields: tuple[Field, ...]
    tables: tuple[TableLayout, ...]
    panel: str | None = None  # a part of the page shown on the tab too (documents)
    groups: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (title, fields): how the form groups the tab's fields


@dataclass(frozen=True)
class PageLayout:
    submission_type: str
    tabs: tuple[Tab, ...]

    def code_lists(self) -> set[str]:
        fields = [f for t in self.tabs for f in (*t.fields, *(c for tb in t.tables for c in tb.columns))]
        return {f.code_list for f in fields if f.code_list}

    def as_json(self) -> dict[str, Any]:
        def groups(g: tuple[tuple[str, tuple[str, ...]], ...]) -> list[dict[str, Any]]:
            return [{"title": title, "names": list(names)} for title, names in g]

        return {"tabs": [{"title": t.title, "sheet": t.sheet, "panel": t.panel, "fields": [f.as_json() for f in t.fields],
                          "groups": groups(t.groups),
                          "tables": [{"list": tb.list, "title": tb.title, "readonly": tb.readonly, "cards": tb.cards,
                                      "summary": list(tb.summary), "groups": groups(tb.groups),
                                      "columns": [c.as_json() for c in tb.columns]}
                                     for tb in t.tables]} for t in self.tabs]}  # fmt: skip


def _field(name: str, raw: Any, headers: set[str], where: str, column: Any) -> Field:
    """A header (a plain string, or {header}) is labelled with its cleaned text unless a label is given too; a
    {label} alone is a caption with no workbook header."""

    def header(text: Any) -> str:
        if normalise_header(str(text)) not in headers:
            raise SpecError(f"{where}: {name}: {text!r} is not a header of the sheet")
        return str(text)

    if isinstance(raw, str):
        raw = {"header": raw}
    if not isinstance(raw, dict) or set(raw) - {"header", "label", "code_list", "values"} or not set(raw) & {
        "header", "label"}:  # fmt: skip
        raise SpecError(f"{where}: {name}: give a header or {{header, label, code_list, values}} (header or label)")
    values = raw.get("values") or {}
    if not isinstance(values, dict):
        raise SpecError(f"{where}: {name}: values must map a code to a header")
    head = header(raw["header"]) if "header" in raw else None
    code_list = str(raw["code_list"]) if raw.get("code_list") else None
    kind, length = field_kind(column, code_list) if column is not None else ("text", None)
    return Field(
        name,
        str(raw["label"]) if "label" in raw else clean_label(head or ""),
        head is not None,
        code_list,
        tuple((str(k), header(v)) for k, v in values.items()),
        head,
        kind,
        length,
    )


def _groups(raw: Any, names: list[str], where: str) -> tuple[tuple[str, tuple[str, ...]], ...]:
    """{title: [field, ...]}: each a field shown here, once."""
    if raw is None:
        return ()
    if not isinstance(raw, dict) or not all(isinstance(v, list) for v in raw.values()):
        raise SpecError(f"{where}: groups must map a title to a list of fields")
    seen: set[str] = set()
    for title, fields in raw.items():
        bad = [f for f in fields if f not in names or f in seen]
        if bad:
            raise SpecError(f"{where}: group {title}: {bad} not a field shown here, or in two groups")
        seen.update(fields)
    return tuple((str(t), tuple(str(f) for f in fs)) for t, fs in raw.items())


def parse(data: Any, submission_type: str) -> PageLayout:
    where = f"{submission_type} customer_page.yaml"
    sheets = {s.sheet: {normalise_header(h) for h in s.columns.values()} for s in load_spec(submission_type).sheets}
    if not isinstance(data, dict) or set(data) != {"tabs"} or not isinstance(data["tabs"], list):
        raise SpecError(f"{where}: needs a 'tabs' list, nothing else")
    sanction_cols = set(dm_sanction.c.keys())
    tabs = []
    for i, raw in enumerate(data["tabs"]):
        if not isinstance(raw, dict) or not {"title", "sheet"} <= set(raw) <= {"title", "sheet", "fields", "tables",
                                                                               "panel", "groups"}:  # fmt: skip
            raise SpecError(f"{where}: tab #{i + 1} needs title and sheet, and may have fields, tables and panel")
        title, sheet = str(raw["title"]), str(raw["sheet"])
        if sheet and sheet not in sheets:  # "" = a tab of LOS fields with no workbook sheet: labels only
            raise SpecError(f"{where}: {title}: {sheet!r} is not a sheet of the workbook layout")
        at = f"{where}: {title}"
        fields = []
        for name, f in (raw.get("fields") or {}).items():
            if name not in sanction_cols:
                raise SpecError(f"{at}: {name!r} is not a field of dm_sanction")
            fields.append(_field(name, f, sheets.get(sheet, set()), at, dm_sanction.c[name]))
        tables = []
        for t in raw.get("tables") or []:
            if (not isinstance(t, dict) or not {"list", "title", "columns"} <= set(t)
                    <= {"list", "title", "columns", "readonly", "cards", "summary", "groups"}
                    or t["list"] not in LISTS):  # fmt: skip
                raise SpecError(f"{at}: each table needs list (one of {sorted(LISTS)}), title and columns (readonly)")
            cols = set(LISTS[t["list"]].c.keys())
            bad = [c for c in t["columns"] if c not in cols]
            if bad:
                raise SpecError(f"{at}: {t['list']} has no fields {bad}")
            columns = tuple(
                _field(c, v, sheets.get(sheet, set()), f"{at}: {t['list']}", LISTS[t["list"]].c[c])
                for c, v in t["columns"].items()
            )
            names = [c.name for c in columns]
            summary = tuple(str(x) for x in t.get("summary") or [])
            if any(x not in names for x in summary):
                raise SpecError(f"{at}: {t['list']}: summary names a field not shown")
            tables.append(TableLayout(str(t["list"]), str(t["title"]), columns, bool(t.get("readonly")),
                                      bool(t.get("cards")), summary,
                                      _groups(t.get("groups"), names, f"{at}: {t['list']}")))  # fmt: skip
        panel = raw.get("panel")
        if panel not in (None, "documents"):
            raise SpecError(f"{at}: panel must be documents")
        tabs.append(Tab(title, sheet, tuple(fields), tuple(tables), panel,
                        _groups(raw.get("groups"), [f.name for f in fields], at)))  # fmt: skip
    return PageLayout(submission_type, tuple(tabs))


@cache
def load_layout(submission_type: str) -> PageLayout | None:
    """The type's layout, or None for a type without one (the page then lists the stored fields)."""
    path = type_file(submission_type, "customer_page.yaml")
    if not path.is_file():
        return None
    return parse(yaml.safe_load(path.read_text(encoding="utf-8")), submission_type.upper())
