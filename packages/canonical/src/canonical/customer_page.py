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

from dataclasses import dataclass
from functools import cache
from typing import Any

import yaml

from bureau_core.text import normalise_header
from canonical.master.tables import HOLDER_LISTS, LOS_LISTS, SANCTION_LISTS, dm_sanction, dm_sanction_holder
from canonical.staging.spec import SpecError, load_spec, type_file

LISTS = {**{name: t for name, t in HOLDER_LISTS.items()}, **SANCTION_LISTS, **LOS_LISTS, "holders": dm_sanction_holder}


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    from_sheet: bool  # the label is a header of the tab's sheet
    code_list: str | None = None
    values: tuple[tuple[str, str], ...] = ()

    def as_json(self) -> dict[str, Any]:
        return {"name": self.name, "label": self.label, "from_sheet": self.from_sheet, "code_list": self.code_list,
                "values": dict(self.values)}  # fmt: skip


@dataclass(frozen=True)
class TableLayout:
    list: str
    title: str
    columns: tuple[Field, ...]
    readonly: bool = False  # shown, never edited in the LOS (old NeSL_Security rows, owner 2026-12-25 #238)


@dataclass(frozen=True)
class Tab:
    title: str
    sheet: str
    fields: tuple[Field, ...]
    tables: tuple[TableLayout, ...]


@dataclass(frozen=True)
class PageLayout:
    submission_type: str
    tabs: tuple[Tab, ...]

    def code_lists(self) -> set[str]:
        fields = [f for t in self.tabs for f in (*t.fields, *(c for tb in t.tables for c in tb.columns))]
        return {f.code_list for f in fields if f.code_list}

    def as_json(self) -> dict[str, Any]:
        return {"tabs": [{"title": t.title, "sheet": t.sheet, "fields": [f.as_json() for f in t.fields],
                          "tables": [{"list": tb.list, "title": tb.title, "readonly": tb.readonly,
                                      "columns": [c.as_json() for c in tb.columns]}
                                     for tb in t.tables]} for t in self.tabs]}  # fmt: skip


def _field(name: str, raw: Any, headers: set[str], where: str) -> Field:
    def header(text: Any) -> str:
        if normalise_header(str(text)) not in headers:
            raise SpecError(f"{where}: {name}: {text!r} is not a header of the sheet")
        return str(text)

    if isinstance(raw, str):
        return Field(name, header(raw), True)
    if (
        not isinstance(raw, dict)
        or set(raw) - {"header", "label", "code_list", "values"}
        or (("header" in raw) == ("label" in raw))
    ):
        raise SpecError(f"{where}: {name}: give a header or {{header|label, code_list, values}} (one of header, label)")
    values = raw.get("values") or {}
    if not isinstance(values, dict):
        raise SpecError(f"{where}: {name}: values must map a code to a header")
    return Field(
        name,
        header(raw["header"]) if "header" in raw else str(raw["label"]),
        "header" in raw,
        str(raw["code_list"]) if raw.get("code_list") else None,
        tuple((str(k), header(v)) for k, v in values.items()),
    )


def parse(data: Any, submission_type: str) -> PageLayout:
    where = f"{submission_type} customer_page.yaml"
    sheets = {s.sheet: {normalise_header(h) for h in s.columns.values()} for s in load_spec(submission_type).sheets}
    if not isinstance(data, dict) or set(data) != {"tabs"} or not isinstance(data["tabs"], list):
        raise SpecError(f"{where}: needs a 'tabs' list, nothing else")
    sanction_cols = set(dm_sanction.c.keys())
    tabs = []
    for i, raw in enumerate(data["tabs"]):
        if not isinstance(raw, dict) or not {"title", "sheet"} <= set(raw) <= {"title", "sheet", "fields", "tables"}:
            raise SpecError(f"{where}: tab #{i + 1} needs title and sheet, and may have fields and tables")
        title, sheet = str(raw["title"]), str(raw["sheet"])
        if sheet and sheet not in sheets:  # "" = a tab of LOS fields with no workbook sheet: labels only
            raise SpecError(f"{where}: {title}: {sheet!r} is not a sheet of the workbook layout")
        at = f"{where}: {title}"
        fields = []
        for name, f in (raw.get("fields") or {}).items():
            if name not in sanction_cols:
                raise SpecError(f"{at}: {name!r} is not a field of dm_sanction")
            fields.append(_field(name, f, sheets.get(sheet, set()), at))
        tables = []
        for t in raw.get("tables") or []:
            if (not isinstance(t, dict) or not {"list", "title", "columns"} <= set(t) <= {"list", "title", "columns", "readonly"}
                    or t["list"] not in LISTS):  # fmt: skip
                raise SpecError(f"{at}: each table needs list (one of {sorted(LISTS)}), title and columns (readonly)")
            cols = set(LISTS[t["list"]].c.keys())
            bad = [c for c in t["columns"] if c not in cols]
            if bad:
                raise SpecError(f"{at}: {t['list']} has no fields {bad}")
            columns = tuple(
                _field(c, v, sheets.get(sheet, set()), f"{at}: {t['list']}") for c, v in t["columns"].items()
            )
            tables.append(TableLayout(str(t["list"]), str(t["title"]), columns, bool(t.get("readonly"))))
        tabs.append(Tab(title, sheet, tuple(fields), tuple(tables)))
    return PageLayout(submission_type, tuple(tabs))


@cache
def load_layout(submission_type: str) -> PageLayout | None:
    """The type's layout, or None for a type without one (the page then lists the stored fields)."""
    path = type_file(submission_type, "customer_page.yaml")
    if not path.is_file():
        return None
    return parse(yaml.safe_load(path.read_text(encoding="utf-8")), submission_type.upper())
