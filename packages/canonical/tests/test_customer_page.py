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
    sanction, docs = layout.tabs[0], layout.tabs[-1]  # owner 2026-12-26: sanction + terms; documents apart
    assert sanction.title == "Sanction & terms"
    assert [t.list for t in sanction.tables] == ["terms", "fees", "conditions", "existing_facilities"]
    assert (docs.title, docs.panel) == ("Documents", "documents") and not any(f.from_sheet for f in docs.fields)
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
        ({"title": "X", "sheet": "BS", "fields": {"full_name": {"code_list": "x"}}}, "header or label"),
        ({"title": "X", "sheet": "", "panel": "nope"}, "panel must be documents"),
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


def test_labels_are_cleaned_and_the_workbook_header_is_kept():
    """Owner 2026-12-26: clean labels on the form; the workbook header stays (tooltip) to check against the sheet."""
    fields = {f.name: f for t in load_layout("COMMERCIAL").tabs for f in t.fields}
    name, constitution = fields["full_name"], fields["legal_constitution"]
    assert (name.label, name.header) == ("Borrower's Name", "Borrower\u201fs Name")
    assert (constitution.label, constitution.header) == (
        "Borrowers Legal Constitution",
        "Borrowers Legal Constitution (Name)",
    )
    assert fields["contact_person_designation"].header is None  # an LOS caption: no workbook header


def test_each_field_has_its_input_kind():
    tabs = load_layout("COMMERCIAL").tabs
    fields = {f.name: f for t in tabs for f in t.fields}
    terms = {c.name: c for t in tabs for tb in t.tables if tb.list == "terms" for c in tb.columns}
    fees = {c.name: c for t in tabs for tb in t.tables if tb.list == "fees" for c in tb.columns}
    assert fields["incorporation_date"].kind == "date" and fields["legal_constitution"].kind == "code"
    assert fields["suit_amount"].kind == "amount" and terms["tenor_months"].kind == "number"
    assert terms["interest_rate"].kind == "number" and fees["gst_extra"].kind == "boolean"
    assert (fields["branch_code"].kind, fields["branch_code"].length) == ("text", 20)
    assert terms["repayment_terms"].kind == "long"


def test_fields_in_groups_and_wide_lists_as_cards():
    """Owner 2026-12-26 (form 3/4): grouped fields; Security, Guarantors, Related parties and Terms as cards."""
    layout = load_layout("COMMERCIAL")
    borrower = next(t for t in layout.tabs if t.title.startswith("Borrower"))
    assert [g[0] for g in borrower.groups] == ["Identity", "Business", "Branch", "Credit rating"]
    tables = {tb.list: tb for t in layout.tabs for tb in t.tables}
    assert {n for n, tb in tables.items() if tb.cards} == {"securities", "guarantors", "relationships", "terms"}
    assert tables["securities"].summary == ("description", "security_classification", "security_value")
    grouped = [c for _, cs in tables["securities"].groups for c in cs]
    assert sorted(grouped) == sorted(c.name for c in tables["securities"].columns)  # every field in a group
    assert layout.as_json()["tabs"][0]["groups"][0] == {"title": "Sanction", "names": [
        "sanction_reference_number", "account_type", "payment_frequency"]}  # fmt: skip


@pytest.mark.parametrize(
    ("groups", "message"),
    [({"A": ["no_field"]}, "not a field shown here"), ({"A": ["full_name"], "B": ["full_name"]}, "in two groups"),
     (["full_name"], "groups must map")],
)  # fmt: skip
def test_wrong_groups_are_refused(groups, message):
    tab = {"title": "X", "sheet": "BS", "fields": {"full_name": "Borrower‟s Name"}, "groups": groups}
    with pytest.raises(SpecError, match=message):
        parse({"tabs": [tab]}, "COMMERCIAL")
