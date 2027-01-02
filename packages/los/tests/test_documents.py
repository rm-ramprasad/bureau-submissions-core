"""L3-1 (#223): the placeholders and their values for an approved sanction."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from los import documents as doc
from sqlalchemy import insert, select, update

import app.configstore.settings  # noqa: F401  (its tables, before the engine fixture creates them)
from app.users import CREDIT_MAKER, UserRepository
from canonical.master.apply import PersonIn, SanctionIn, apply_upload
from canonical.master.tables import (
    dm_sanction,
    dm_sanction_fee,
    dm_sanction_guarantor,
    dm_sanction_identifier,
    dm_sanction_nesl_security,
    dm_sanction_security,
    dm_sanction_terms,
)


def put(conn, table, rows):
    for row in rows:  # one by one: the rows fill different columns
        conn.execute(insert(table).values(**row))


def test_amounts_in_figures_lakhs_and_words():
    assert doc.indian(1500000) == "15,00,000" and doc.indian("123.456") == "123.46" and doc.indian(None) == ""
    assert doc.indian(Decimal("125000000")) == "12,50,00,000" and doc.indian(-999) == "-999"
    assert doc.lakhs(1500000) == "15.00" and doc.lakhs(None) == ""
    assert doc.amount_words(1500000) == "Fifteen Lakh Only"
    assert doc.amount_words(Decimal("15000000.50")) == "One Crore Fifty Lakh and Paise Fifty Only"
    assert doc.amount_words(1234567) == "Twelve Lakh Thirty Four Thousand Five Hundred Sixty Seven Only"
    assert doc.number_words(0) == "Zero" and doc.amount_words("") == ""
    assert doc.number_words(1_00_00_00_000) == "One Hundred Crore"


def test_labels_keep_acronyms():
    assert doc._title("PRIVATE LIMITED") == "Private Limited" and doc._title("LLP") == "LLP"


def test_dates_and_age():
    assert doc.day(date(2026, 12, 5)) == "05-12-2026" and doc.day(None) == ""
    assert doc.age(date(1980, 12, 26), date(2026, 12, 25)) == "45" and doc.age(None, date(2026, 1, 1)) == ""


def test_apr():
    # 10 lakh over 12 monthly EMIs of 88,849 is about 12% a year nominal: 12.68% effective
    assert doc.apr(1000000, Decimal(0), 12, 88849, "MONTHLY") == Decimal("12.68")
    with_fee = doc.apr(1000000, Decimal(20000), 12, 88849, "MONTHLY")
    assert with_fee is not None and with_fee > Decimal("16")  # upfront fees raise it
    assert doc.apr(1000000, Decimal(0), 12, 88849, "BULLET") is None
    assert doc.apr(None, Decimal(0), 12, 1, "MONTHLY") is None and doc.apr(100, Decimal(0), 1, 50, "MONTHLY") is None


def test_apr_missing():
    assert doc.apr_missing(1000000, 12, 88849, "MONTHLY") is None
    assert doc.apr_missing(1000000, None, 88849, "") == "Needs the number of EMIs, repayment frequency."


def test_the_data_of_a_sanction(engine):
    apply_upload(engine, "nbfc_001", 1, [SanctionIn("ZN/1", PersonIn("ENTITY", {
        "full_name": "Zen Ltd", "legal_constitution": "PRIVATE_LIMITED", "payment_frequency": "MONTHLY"},
        addresses=[{"address_line_1": "9 Works Rd", "city": "Hosur", "state_code": "TAMIL_NADU", "pin_code": "635109"},
                   {"address_line_1": "1 Mount Rd", "city": "Chennai", "address_category": "REGISTERED_OFFICE"}]))],
        [], now=datetime(2026, 12, 1))  # fmt: skip
    with engine.begin() as conn:
        sid = conn.execute(select(dm_sanction.c.sanction_id)).scalar_one()
        key = {"sanction_id": sid, "sanction_ref_key": "ZN1", "load_id": 0}
        put(conn, (dm_sanction_identifier), [{**key, "holder_seq": 0, "seq": 1, "id_type": "PAN",
                                                       "id_number": "AAAAA9999A"}])  # fmt: skip
        put(conn, (dm_sanction_terms), [{**key, "seq": 1, "sanction_date": date(2026, 12, 20),
                                                  "sanctioned_amount": 1000000, "emi_count": 12, "emi_amount": 88849,
                                                  "execution_date": date(2026, 12, 28)}])  # fmt: skip
        put(conn, (dm_sanction_fee), [
            {**key, "seq": 1, "fee_code": "Processing fee", "fee_percent": 2, "include_in_apr": True, "gst_extra": False},
            {**key, "seq": 2, "fee_code": "CERSAI", "amount": 500, "gst_extra": True}])  # fmt: skip
        put(conn, (dm_sanction_guarantor), [
            {**key, "seq": 1, "full_name": "R Kumar", "related_type": "INDIAN_INDIVIDUAL", "birth_date": date(1970, 1, 1)},
            {**key, "seq": 2, "full_name": "Kumar Holdings", "related_type": "INDIAN_ENTITY", "guarantee_amount": 500000}])  # fmt: skip
        put(conn, (dm_sanction_security), [
            {**key, "seq": 1, "security_classification": "PRIMARY_FIRST_CHARGE", "document_description": "Stock",
             "security_value": 300000},
            {**key, "seq": 2, "security_classification": "COLLATERAL_FIRST_CHARGE", "description": "Land"}])  # fmt: skip
        put(conn, (dm_sanction_nesl_security), [{**key, "seq": 1, "description": "CNC lathe",
                                                          "asset_id": "SN-42", "location": "Hosur"}])  # fmt: skip
    with engine.connect() as conn:
        d = doc.document_data(conn, sid, today=date(2026, 12, 25))
    assert set(d) == {p.name for p in doc.PLACEHOLDERS} | set(doc.LISTS) | set(doc.OBJECTS)  # all, nothing else
    assert set(d["guarantor"]) == {p.name for p in doc.GUARANTOR} and d["guarantor"]["name"] == "R Kumar"
    assert d["fee_processing"] == "Rs. 20,000 (2.00%)" and d["fee_cersai"] == "Rs. 500 plus GST"
    assert d["fee_valuation"] == "NA" and d["corporate_guarantors"] == "Kumar Holdings"
    assert (d["fee_processing_percent"], d["fee_processing_amount"], d["fee_cersai_percent"]) == (
        "2.00",
        "20,000",
        "NA",
    )
    assert d["personal_guarantors"] == "R Kumar" and d["fee_valuation_amount"] == "NA"
    assert (d["primary_security"], d["collateral_security"], d["hypothecated_assets"]) == ("Stock", "Land", "CNC lathe")
    with engine.connect() as conn:
        assert doc.document_data(conn, sid, guarantor_number=2)["guarantor"]["name"] == "Kumar Holdings"
    with engine.connect() as conn:  # the Sanctions page shows the same APR as the documents (terms row 1)
        assert doc.sanction_apr(conn, sid) == [{"seq": 1, "apr": d["apr"], "reason": None}]
    for name, items in doc.LISTS.items():
        assert all(set(row) == {p.name for p in items} for row in d[name]), name
    assert d["borrower_name"] == "Zen Ltd" and d["borrower_constitution"] == "Private Limited"
    assert d["registered_address"] == "1 Mount Rd, Chennai" and d["borrower_pan"] == "AAAAA9999A"
    assert d["business_address"] == "9 Works Rd, Hosur, Tamil Nadu, 635109"
    assert d["sanctioned_amount"] == "10,00,000" and d["sanctioned_amount_words"] == "Ten Lakh Only"
    assert d["sanction_date"] == "20-12-2026" and d["repayment_frequency"] == "Monthly" and d["today"] == "25-12-2026"
    assert d["total_fees"] == "20,500" and d["apr"] == str(doc.apr(1000000, Decimal(20000), 12, 88849, "MONTHLY"))
    assert [f["gst"] for f in d["fees"]] == ["", "plus GST"] and d["fees"][0]["amount"] == "20,000"
    g1, g2 = d["guarantors"]
    assert (g1["kind"], g1["age"], g1["guarantee_amount"]) == ("Personal", "56", "10,00,000")  # age at execution
    assert g1["presently"] == "Presently Personal Guarantor of Zen Ltd"
    assert (g2["kind"], g2["guarantee_amount_words"]) == ("Corporate", "Five Lakh Only")
    assert [s["description"] for s in d["primary_securities"]] == ["Stock"]
    assert [s["description"] for s in d["collateral_securities"]] == ["Land"]
    assert d["assets"] == [{"number": "1", "description": "CNC lathe", "type": "", "identification": "SN-42",
                            "location": "Hosur", "value": ""}]  # fmt: skip
    assert d["contact_person_name"] == "" and d["conditions"] == []  # empty, never "None"
    # owner 2026-12-25 (#239): once the LOS keeps the one security list, its rows are the assets too
    with engine.begin() as conn:
        conn.execute(update(dm_sanction_security).where(dm_sanction_security.c.seq == 1).values(
            security_source="LOS", description="Stock in godown", asset_id="GD-1", location="Chennai"))  # fmt: skip
        d = doc.document_data(conn, sid, today=date(2026, 12, 25))
    assert [(a["description"], a["identification"], a["location"], a["value"]) for a in d["assets"]] == [
        ("Stock in godown", "GD-1", "Chennai", "3,00,000")]  # fmt: skip
    assert [s["description"] for s in d["primary_securities"]] == ["Stock"]  # the documents' own description


def test_the_routes(make_api, engine):
    apply_upload(engine, "nbfc_001", 1, [SanctionIn("ZN/1", PersonIn("ENTITY", {"full_name": "Zen Ltd"}))], [],
                 now=datetime(2026, 12, 1))  # fmt: skip
    UserRepository(engine).add("priya", "Priya", "p@nbfc.in")
    UserRepository(engine).set_role("priya", CREDIT_MAKER, True, "admin")
    api = make_api()
    assert api.get("/los/placeholders")[0] == 404  # module off
    api.post("/admin/modules/LOS", enabled=True, reason="pilot")
    status, cat = api.get("/los/placeholders")
    assert status == 200 and {"name": "borrower_name", "label": "Borrower's name"} in cat["values"]
    assert "guarantors" in cat["lists"]
    with engine.connect() as conn:
        sid = conn.execute(select(dm_sanction.c.sanction_id)).scalar_one()
    status, data = api.get(f"/los/sanctions/{sid}/document-data")
    assert status == 200 and data["borrower_name"] == "Zen Ltd"
    with engine.begin() as conn:
        conn.execute(dm_sanction.update().values(status="CANCELLED"))
    status, err = api.get(f"/los/sanctions/{sid}/document-data")
    assert status == 400 and "approved sanctions only" in err["error"]
