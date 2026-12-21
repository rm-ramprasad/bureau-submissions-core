"""Field map (owner 2026-12-21, linkage step 3): where every column of a type's input workbook is kept in the customer
tables, and how its value changes on the way (types/<type>/fieldmap.yaml; the format is described there).

It is checked on load, so it cannot drift from the rest of the type:
- every column of every sheet of inputs.yaml is in it exactly once (kept, the key, or skipped with a reason);
- every target is a column of the customer tables (dm_sanction, dm_sanction_holder, dm_sanction_account, the lists);
- every code list is one of the type's (codes.yaml), and a `phone_with` / `or` partner is a column of the same sheet.

The input check (linkage step 4) reads the workbook rows of an upload through it and compares them with what the
customer tables hold for the same sanction.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from typing import Any

import yaml

from bureau_core.types import type_definitions
from canonical.master.tables import (
    HOLDER_LISTS,
    SANCTION_LISTS,
    dm_sanction,
    dm_sanction_account,
    dm_sanction_holder,
)
from canonical.staging.spec import SpecError, load_spec, type_file

ROWS = {"one", "each", "holder"}  # one per sanction / one list item per row / one holder per row (Consumer)
SIMPLE = {"date", "amount", "int", "percent", "clean_text"}
WITH_ARG = {"label", "code", "phone_with", "or"}
_TARGET = re.compile(r"^(?P<table>[a-z_]+)(?:\[(?P<pick>[A-Z0-9_]+)\])?\.(?P<column>[a-z0-9_]+)$")
PERSON = set(dm_sanction.c.keys()) & set(dm_sanction_holder.c.keys())  # a holder's fields, borrower or not


@dataclass(frozen=True)
class Target:
    table: str  # sanction, person, account, or a list (addresses, phones, identifiers, guarantors, ...)
    column: str
    pick: str | None = None  # identifiers[PAN] -> PAN (the row's type); emails[1] -> 1 (the sheet's slot)

    def __str__(self) -> str:
        return f"{self.table}{f'[{self.pick}]' if self.pick else ''}.{self.column}"


@dataclass(frozen=True)
class MappedColumn:
    sheet: str
    column: str  # the staging column
    header: str  # the workbook header
    key: bool = False
    target: Target | None = None  # None: the key, or skipped
    how: str | None = None  # label / code / date / amount / int / percent / phone_with / or / clean_text
    arg: str | None = None  # the code list, or the partner column
    skip: str | None = None  # why the column is not kept


@dataclass(frozen=True)
class SheetMap:
    sheet: str
    rows: str
    columns: tuple[MappedColumn, ...]

    @property
    def key(self) -> MappedColumn:
        return next(c for c in self.columns if c.key)

    @property
    def kept(self) -> tuple[MappedColumn, ...]:
        return tuple(c for c in self.columns if c.target is not None)


@dataclass(frozen=True)
class FieldMap:
    submission_type: str
    sheets: tuple[SheetMap, ...]

    def sheet(self, name: str) -> SheetMap:
        return next(s for s in self.sheets if s.sheet == name)

    @property
    def skipped(self) -> tuple[MappedColumn, ...]:
        return tuple(c for s in self.sheets for c in s.columns if c.skip)


def _columns_of(table: str) -> set[str] | None:
    lists = {**HOLDER_LISTS, **SANCTION_LISTS}
    if table == "sanction":
        return set(dm_sanction.c.keys())
    if table == "person":
        return PERSON
    if table == "account":
        return set(dm_sanction_account.c.keys())
    return set(lists[table].c.keys()) if table in lists else None


def _target(text: str, where: str) -> Target:
    m = _TARGET.match(text)
    if not m:
        raise SpecError(f"{where}: {text!r} is not a target (table.column or list[type].column)")
    t = Target(m["table"], m["column"], m["pick"])
    cols = _columns_of(t.table)
    if cols is None:
        raise SpecError(f"{where}: {t.table!r} is not a customer table or list")
    if t.column not in cols:
        raise SpecError(f"{where}: {t.table} has no column {t.column!r}")
    return t


def _how(text: Any, where: str, code_lists: set[str], sheet_columns: set[str]) -> tuple[str, str | None]:
    kind, _, arg = str(text).partition(":")
    if kind in SIMPLE and not arg:
        return kind, None
    if kind in WITH_ARG and arg:
        if kind in ("label", "code") and arg not in code_lists:
            raise SpecError(f"{where}: {arg!r} is not a code list of the type")
        if kind in ("phone_with", "or") and arg not in sheet_columns:
            raise SpecError(f"{where}: {arg!r} is not a column of the sheet")
        return kind, arg
    raise SpecError(f"{where}: as {text!r}: use one of {sorted(SIMPLE)} or {sorted(WITH_ARG)}:<name>")


def parse(data: Any, submission_type: str) -> FieldMap:
    where = f"{submission_type} fieldmap.yaml"
    spec = {s.sheet: s for s in load_spec(submission_type).sheets}
    definition = next((d for st, d in type_definitions().items() if str(st) == submission_type), None)
    code_lists = set(definition.translations) if definition else set()
    if not isinstance(data, dict) or set(data) != {"sheets"} or not isinstance(data["sheets"], dict):
        raise SpecError(f"{where}: needs a 'sheets' mapping, nothing else")
    if set(data["sheets"]) != set(spec):
        raise SpecError(f"{where}: sheets {sorted(data['sheets'])} must be the workbook's {sorted(spec)}")
    sheets = []
    for name, raw in data["sheets"].items():
        at = f"{where}: {name}"
        if not isinstance(raw, dict) or set(raw) != {"rows", "columns"} or raw["rows"] not in ROWS:
            raise SpecError(f"{at}: needs rows (one of {sorted(ROWS)}) and columns")
        s = spec[name]
        given = raw["columns"] or {}
        if set(given) != set(s.columns):
            missing, extra = sorted(set(s.columns) - set(given)), sorted(set(given) - set(s.columns))
            raise SpecError(f"{at}: every workbook column once: missing {missing}, not in the workbook {extra}")
        columns = []
        for col, v in given.items():
            here = f"{at}: {col}"
            header = s.columns[col]
            if v == "key":
                if col != s.key:
                    raise SpecError(f"{here}: the key of the sheet is {s.key}")
                columns.append(MappedColumn(name, col, header, key=True))
            elif isinstance(v, str):
                columns.append(MappedColumn(name, col, header, target=_target(v, here)))
            elif isinstance(v, dict) and set(v) == {"skip"} and str(v["skip"]).strip():
                columns.append(MappedColumn(name, col, header, skip=str(v["skip"])))
            elif isinstance(v, dict) and set(v) == {"to", "as"}:
                how, arg = _how(v["as"], here, code_lists, set(s.columns))
                columns.append(MappedColumn(name, col, header, target=_target(str(v["to"]), here), how=how, arg=arg))
            else:
                raise SpecError(f"{here}: give key, a target, {{to, as}} or {{skip: why}}")
        if sum(c.key for c in columns) != 1:
            raise SpecError(f"{at}: the key ({s.key}) must be marked key")
        targets = [str(c.target) for c in columns if c.target]
        twice = sorted({t for t in targets if targets.count(t) > 1})
        if twice:
            raise SpecError(f"{at}: two columns kept in the same place: {twice}")
        sheets.append(SheetMap(name, str(raw["rows"]), tuple(columns)))
    return FieldMap(submission_type, tuple(sheets))


@cache
def load_fieldmap(submission_type: str) -> FieldMap | None:
    """The type's field map, or None for a type without one."""
    path = type_file(submission_type, "fieldmap.yaml")
    if not path.is_file():
        return None
    return parse(yaml.safe_load(path.read_text(encoding="utf-8")), submission_type.upper())


# ---------------------------------------------------------------------------------------------------- the values
# What the upload views do to a workbook value, in Python: the input check (step 4) computes the value the customer
# tables must hold from the staging row. Each matches its T-SQL twin (views/00_functions.sql, 01_reference.sql); the
# Database job proves it on SQL Server (sources/tests/test_db_fieldmap.py).


@dataclass(frozen=True)
class Codes:
    """A type's code lists as the views read them: workbook label -> code (vw_ref_label), bureau code -> code
    (vw_ref_code); keys upper case, trimmed."""

    labels: dict[tuple[str, str], str]
    codes: dict[tuple[str, str], str]

    @classmethod
    def load(cls, conn: Any, submission_type: str) -> Codes:
        from sqlalchemy import select

        from canonical.schema import ref_code_translation as t

        rows = conn.execute(select(t.c.code_list, t.c.code, t.c.output_code, t.c.label, t.c.is_active)
                            .where(t.c.submission_type == submission_type)).all()  # fmt: skip
        labels: dict[tuple[str, str], str] = {}
        for r in sorted(rows, key=lambda r: str(r.code)):  # vw_ref_label: active, labelled; ORDER BY code
            if r.is_active and _trim(r.label):
                labels.setdefault((r.code_list, str(_trim(r.label)).upper()), r.code)
        codes: dict[tuple[str, str], str] = {}
        for r in sorted(rows, key=lambda r: (not r.is_active, str(r.code))):  # vw_ref_code: active first, by code
            if _trim(r.output_code):
                codes.setdefault((r.code_list, str(_trim(r.output_code)).upper()), r.code)
        return cls(labels, codes)


def _trim(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def _date(v: str | None) -> Any:
    from datetime import date, datetime

    t = _trim(v)
    if t is None:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t):
            return datetime.strptime(t, "%Y-%m-%d").date()
        if re.fullmatch(r"\d{8}", t):
            return date(int(t[4:]), int(t[2:4]), int(t[:2]))
        if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", t):
            return datetime.strptime(t, "%d.%m.%Y").date()
    except ValueError:
        return None
    return None


def _number(v: str | None, places: int | None) -> Any:
    from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

    t = _trim(v)
    if t is None:
        return None
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    if not d.is_finite():
        return None
    if places is None:  # TRY_CAST AS INT: whole numbers only
        return int(d) if d == d.to_integral_value() and "." not in t and "e" not in t.lower() else None
    return d.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def value(c: MappedColumn, row: dict[str, Any], codes: Codes) -> Any:
    """The value the customer tables keep for column c of a staging row (None: blank)."""
    raw = row.get(c.column)
    if c.how is None:
        return _trim(raw)
    if c.how in ("label", "code"):
        t = _trim(raw)
        if t is None:
            return None
        table = codes.labels if c.how == "label" else codes.codes
        return table.get((str(c.arg), t.upper()), t)
    if c.how == "date":
        return _date(raw)
    if c.how == "amount":
        return _number(raw, 2)
    if c.how == "percent":
        return _number(raw, 4)
    if c.how == "int":
        return _number(raw, None)
    if c.how == "phone_with":  # CONCAT_WS('-', area, number) when the number is filled
        number = _trim(raw)
        if number is None:
            return None
        area = _trim(row.get(str(c.arg)))
        return f"{area}-{raw}" if area else raw
    if c.how == "or":
        return _trim(raw) or row.get(str(c.arg))
    if c.how == "clean_text":
        return _trim(str(raw).replace("\r", "").replace("\n", " ").replace(",", "")) if raw is not None else None
    raise ValueError(c.how)


def same(want: Any, stored: Any) -> bool:
    """The kept value equals the stored one. Numbers compare as numbers at the stored column's precision (a
    percentage read with 4 places is kept in a 2-place column: 12.5000 = 12.50); everything else as text."""
    from decimal import ROUND_HALF_UP, Decimal

    if isinstance(want, Decimal) and isinstance(stored, Decimal):
        return want.quantize(stored, rounding=ROUND_HALF_UP) == stored
    if isinstance(want, int | Decimal) and isinstance(stored, int | Decimal):
        return Decimal(want) == Decimal(stored)
    return (None if want is None else str(want)) == (None if stored is None else str(stored))
