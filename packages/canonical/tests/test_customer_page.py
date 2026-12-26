"""Customer page layouts (owner 2026-12-06): every type's file loads, and every header it names is a header of the
sheet its tab follows, so a renamed workbook column cannot leave the page labelled wrongly."""

import pytest

from canonical.customer_page import load_layout, parse
from canonical.staging.spec import SpecError


@pytest.mark.parametrize("submission_type", ["COMMERCIAL", "CONSUMER"])
def test_each_type_layout_loads_with_checked_headers(submission_type):
    layout = load_layout(submission_type)
    assert layout is not None and layout.tabs
    assert all(f.label for t in layout.tabs for f in t.fields)


def test_commercial_tabs_follow_the_workbook_sheets():
    layout = load_layout("COMMERCIAL")
    assert [t.sheet for t in layout.tabs] == ["Sanction", "BS", "AS", "RS", "GS", "SS", "CD", ""]
    los = layout.tabs[-1]  # ADR 0006: the LOS fields, no workbook sheet, labels only
    assert los.title == "Terms & documents (LOS)" and not any(f.from_sheet for f in los.fields)
    assert [t.list for t in los.tables] == ["terms", "fees", "conditions", "existing_facilities"]
    assert "Loan accounts" not in [t.title for t in layout.tabs]  # owner 2026-12-06: not shown
    security = next(t for t in layout.tabs if t.title == "Security")  # owner 2026-12-25 (#238): one section
    one, old = security.tables
    assert (one.list, one.readonly, old.list, old.readonly) == ("securities", False, "nesl_securities", True)
    names = [c.name for c in one.columns]
    assert {
        "currency",
        "security_type",
        "security_classification",
        "security_type_text",
        "asset_id",
        "location",
    } <= set(names)
    assert "security_category" not in names  # the NeSL category comes from the classification


def test_a_type_without_a_layout_gets_none():
    assert load_layout("NO_SUCH_TYPE") is None


@pytest.mark.parametrize(
    ("tab", "message"),
    [
        ({"title": "X", "sheet": "BS", "fields": {"full_name": "Borrower Name Typo"}}, "not a header"),
        ({"title": "X", "sheet": "Nope"}, "not a sheet"),
        ({"title": "X", "sheet": "", "fields": {"full_name": "Borrower Name"}}, "not a header"),  # no sheet: labels
        ({"title": "X", "sheet": "BS", "fields": {"no_field": "PAN"}}, "not a field of dm_sanction"),
        ({"title": "X", "sheet": "BS", "tables": [{"list": "phones", "title": "P", "columns": {"x": "PAN"}}]},
         "has no fields"),
        ({"title": "X", "sheet": "BS", "tables": [{"list": "nope", "title": "P", "columns": {}}]}, "each table"),
        ({"title": "X", "sheet": "BS", "fields": {"full_name": {"header": "PAN", "label": "x"}}}, "one of header"),
        ({"title": "X", "sheet": "BS", "tables": [{"list": "identifiers", "title": "I",
                                                   "columns": {"id_type": {"label": "ID", "values": {"PAN": "Pan No"}}}}]},
         "not a header"),
    ],
)  # fmt: skip
def test_a_wrong_layout_is_refused_with_the_reason(tab, message):
    with pytest.raises(SpecError, match=message):
        parse({"tabs": [tab]}, "COMMERCIAL")


def test_the_file_needs_a_tabs_list():
    with pytest.raises(SpecError, match="tabs"):
        parse({"tabs": [], "extra": 1}, "COMMERCIAL")
