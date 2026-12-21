"""Field map (owner 2026-12-21, linkage step 3): every workbook column is kept somewhere, the key, or skipped with a
reason; targets are customer-table columns; values change on the way as the T-SQL views change them."""

from datetime import date
from decimal import Decimal

import pytest
import yaml

from canonical.fieldmap import Codes, MappedColumn, Target, load_fieldmap, parse, value
from canonical.staging.spec import SpecError, type_file

CODES = Codes(labels={("gender", "FEMALE"): "FEMALE"}, codes={("account_type", "02"): "HOUSING_LOAN"})


def _raw(kind: str) -> dict:
    return yaml.safe_load(type_file(kind, "fieldmap.yaml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("kind", ["COMMERCIAL", "CONSUMER"])
def test_the_types_maps_load_and_cover_every_workbook_column(kind):
    fmap = load_fieldmap(kind)
    assert fmap is not None and fmap.submission_type == kind
    for s in fmap.sheets:
        assert s.key.column in ("sanction_reference_number", "curr_new_account_no")
        assert all(c.target or c.key or c.skip for c in s.columns)


def test_commercial_keeps_the_borrower_and_lists_where_the_views_put_them():
    fmap = load_fieldmap("COMMERCIAL")
    assert fmap is not None
    bs = {c.column: c for c in fmap.sheet("BS").columns}
    assert str(bs["pan"].target) == "identifiers[PAN].id_number"
    assert (str(bs["borrowers_legal_constitution_label"].target), bs["borrowers_legal_constitution_label"].how) == (
        "sanction.legal_constitution", "label",
    )  # fmt: skip
    gs = {c.column: c for c in fmap.sheet("GS").columns}
    assert (gs["full_name"].how, gs["full_name"].arg) == ("or", "guarantor_entity_name")
    assert "owner to decide" in str(gs["fax_number_s"].skip)  # a column not kept today: stated, not hidden


def test_a_missing_column_is_refused():
    raw = _raw("COMMERCIAL")
    del raw["sheets"]["SS"]["columns"]["currency_type"]
    with pytest.raises(SpecError, match=r"SS: every workbook column once: missing \['currency_type'\]"):
        parse(raw, "COMMERCIAL")


@pytest.mark.parametrize(("entry", "message"), [
    ("securities.no_such_column", "securities has no column 'no_such_column'"),
    ("nowhere.currency", "'nowhere' is not a customer table or list"),
    ("not a target", "is not a target"),
    ({"to": "securities.currency", "as": "label:no_such_list"}, "'no_such_list' is not a code list of the type"),
    ({"to": "securities.currency", "as": "phone_with:nope"}, "'nope' is not a column of the sheet"),
    ({"to": "securities.currency", "as": "shout"}, "use one of"),
    ({"skip": ""}, "give key, a target"),
    ("key", "the key of the sheet is sanction_reference_number"),
    ("securities.security_value", "two columns kept in the same place"),
])  # fmt: skip
def test_a_wrong_entry_is_refused(entry, message):
    raw = _raw("COMMERCIAL")
    raw["sheets"]["SS"]["columns"]["currency_type"] = entry
    with pytest.raises(SpecError, match=message.replace("[", r"\[")):
        parse(raw, "COMMERCIAL")


@pytest.mark.parametrize(("raw", "message"), [
    ({"tabs": []}, "needs a 'sheets' mapping"),
    ({"sheets": {"BS": {}}}, "must be the workbook's"),
])  # fmt: skip
def test_a_wrong_file_is_refused(raw, message):
    with pytest.raises(SpecError, match=message):
        parse(raw, "COMMERCIAL")


def test_a_sheet_needs_rows_and_its_key():
    raw = _raw("COMMERCIAL")
    raw["sheets"]["SS"]["rows"] = "many"
    with pytest.raises(SpecError, match="needs rows"):
        parse(raw, "COMMERCIAL")
    raw = _raw("COMMERCIAL")
    raw["sheets"]["SS"]["columns"]["sanction_reference_number"] = "securities.currency"
    raw["sheets"]["SS"]["columns"]["currency_type"] = {"skip": "test"}
    with pytest.raises(SpecError, match="must be marked key"):
        parse(raw, "COMMERCIAL")


def test_a_type_without_a_map_has_none():
    assert load_fieldmap("NO_SUCH_TYPE") is None


def _col(how=None, arg=None, column="x") -> MappedColumn:
    return MappedColumn("S", column, "X", target=Target("sanction", "full_name"), how=how, arg=arg)


@pytest.mark.parametrize(("how", "arg", "raw", "want"), [
    (None, None, "  ASHA  ", "ASHA"),
    (None, None, "   ", None),
    ("label", "gender", " female ", "FEMALE"),
    ("label", "gender", "Unknown", "Unknown"),  # an unknown label is kept as written (checks report it)
    ("code", "account_type", "02", "HOUSING_LOAN"),
    ("date", None, "15032021", date(2021, 3, 15)),       # DDMMYYYY (the workbooks)
    ("date", None, "2021-03-15", date(2021, 3, 15)),     # a real Excel date
    ("date", None, "15.03.2021", date(2021, 3, 15)),     # NeSL sheets
    ("date", None, "2404199", None),                     # never a wrong date
    ("date", None, "31022021", None),
    ("amount", None, "1234.565", Decimal("1234.57")),
    ("amount", None, "1,234.50", None),                  # TRY_CAST fails on commas, as in T-SQL
    ("amount", None, "NaN", None),
    ("percent", None, "12.5", Decimal("12.5000")),
    ("int", None, "7", 7),
    ("int", None, "7.0", None),                          # TRY_CAST('7.0' AS INT) is NULL
    ("clean_text", None, "Land,\r\nat Guindy", "Land at Guindy"),
    ("clean_text", None, None, None),
])  # fmt: skip
def test_values_change_as_in_the_views(how, arg, raw, want):
    assert value(_col(how, arg), {"x": raw}, CODES) == want


def test_a_phone_takes_its_area_code_and_a_name_its_fallback():
    phone = _col("phone_with", "area")
    assert value(phone, {"x": "2345678", "area": "044"}, CODES) == "044-2345678"
    assert value(phone, {"x": "2345678", "area": None}, CODES) == "2345678"
    assert value(phone, {"x": None, "area": "044"}, CODES) is None
    name = _col("or", "entity")
    assert value(name, {"x": " ", "entity": "ACME LLP"}, CODES) == "ACME LLP"
    assert value(name, {"x": "RAVI", "entity": "ACME LLP"}, CODES) == "RAVI"


def test_codes_are_read_as_the_reference_views_read_them(engine):
    with engine.connect() as conn:
        codes = Codes.load(conn, "COMMERCIAL")
    assert codes.labels and codes.codes
    (_lst, label), code = next(iter(codes.labels.items()))
    assert label == label.upper() and code


@pytest.mark.parametrize(("want", "stored", "equal"), [
    (Decimal("12.5000"), Decimal("12.50"), True),    # read with 4 places, kept with 2 (Percentage of Control)
    (Decimal("12.3450"), Decimal("12.35"), True),    # rounded as the column rounds
    (Decimal("12.3450"), Decimal("12.34"), False),
    (7, Decimal("7"), True),
    (date(2021, 3, 15), date(2021, 3, 15), True),
    ("ASHA", "ASHA", True),
    ("ASHA", "RAVI", False),
    (None, None, True),
    ("ASHA", None, False),
])  # fmt: skip
def test_kept_and_stored_values_compare_as_the_column_keeps_them(want, stored, equal):
    from canonical.fieldmap import same

    assert same(want, stored) is equal
