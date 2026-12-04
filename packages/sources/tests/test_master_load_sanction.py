"""A commercial upload at sanction level (owner 2026-12-04, #119): customer data only, no LMS, no account numbers.
The sanction-level views are stand-ins here (SQLite); the T-SQL ones are checked by the Database job."""

from datetime import date

from sqlalchemy import func, select, text

from canonical.master.tables import dm_sanction, dm_sanction_account, dm_sanction_address, dm_sanction_guarantor
from sources.master_load import load_upload, master_inputs

REF, OTHER = "301/2024-25", "F012/2025-26"
VIEWS = {
    "party": f"SELECT 7 AS load_id, '{REF}' AS party_key, 'SRI TRADERS' AS full_name, '11' AS legal_constitution "
    f"UNION ALL SELECT 7, '{OTHER}', 'NEW LINE', '12'",
    "account_holder": "SELECT load_id, party_key AS account_key, party_key FROM automn.vw_commercial_sanction_party",
    "party_address": f"SELECT 7 AS load_id, '{REF}' AS party_key, '1 MAIN RD' AS address_line_1, '33' AS state_code, "
    "'600001' AS pin_code, 2 AS priority",
    "party_email": f"SELECT 7 AS load_id, '{REF}' AS party_key, 'accounts@sri.example.in' AS email, 2 AS priority",
    "guarantor": f"SELECT 7 AS load_id, '{REF}' AS account_key, 'GS-{REF}-2' AS related_key, 'RAVI' AS full_name",
    "terms": f"SELECT 7 AS load_id, '{REF}' AS sanction_reference_number, '51' AS account_type, "
    "'03' AS payment_frequency, '01' AS branch_code, NULL AS previous_branch_code, '01' AS suit_filed_status, "
    "'S/9' AS suit_reference, '1500.50' AS suit_amount, '2025-04-01' AS suit_date",
}


def install(engine):
    with engine.begin() as conn:
        for name, sql in VIEWS.items():
            conn.execute(text(f"CREATE VIEW automn.vw_commercial_sanction_{name} AS {sql}"))


def test_the_upload_gives_sanctions_with_their_terms_and_no_accounts(engine):
    install(engine)
    sanctions, accounts = master_inputs(engine, "COMMERCIAL", 7)
    assert accounts == []  # the LMS gives them at request time
    by_ref = {s.sanction_reference_number: s for s in sanctions}
    assert set(by_ref) == {REF, OTHER}
    b = by_ref[REF].borrower
    assert (b.party_kind, b.values["full_name"], b.values["account_type"], b.values["suit_date"]) == (
        "ENTITY", "SRI TRADERS", "51", date(2025, 4, 1),
    )  # fmt: skip
    assert [a["address_line_1"] for a in b.addresses] == ["1 MAIN RD"]
    assert [m["email"] for m in b.emails] == ["accounts@sri.example.in"]  # AS Email ID (2026-12-04)
    assert [g["full_name"] for g in by_ref[REF].guarantors] == ["RAVI"]
    assert "account_type" not in by_ref[OTHER].borrower.values  # no Sanction-sheet terms: nothing to keep


def test_saving_fills_the_sanctions_without_the_lms(engine):
    install(engine)  # no automn.lms_cr_commercial rows, no account views: not needed
    res = load_upload(engine, engine, "nbfc_001", "COMMERCIAL", None, 7)
    assert (res.sanctions_added, res.accounts_added) == (2, 0)
    with engine.connect() as conn:
        row = conn.execute(select(dm_sanction).where(dm_sanction.c.sanction_reference_number == REF)).one()
        assert (row.full_name, row.account_type, row.payment_frequency, row.branch_code, row.suit_reference) == (
            "SRI TRADERS", "51", "03", "01", "S/9",
        )  # fmt: skip
        assert float(row.suit_amount) == 1500.5
        assert conn.execute(select(func.count()).select_from(dm_sanction_account)).scalar() == 0
        assert conn.execute(select(func.count()).select_from(dm_sanction_address)).scalar() == 1
        assert conn.execute(select(func.count()).select_from(dm_sanction_guarantor)).scalar() == 1
