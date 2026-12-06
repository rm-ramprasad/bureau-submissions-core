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


NESL_TERMS = (f"SELECT 7 AS load_id, '{REF}' AS sanction_reference_number, '51' AS account_type, "
              "'Yes' AS nesl_indicator, 'Jeyavishnu Ram' AS contact_person_name, 'rm@nbfc.example.in' AS creditor_rm_email, "
              "'Term loans' AS nesl_debt_subtype, '2026-03-31' AS last_acknowledgement_date")  # fmt: skip
NESL_SECURITY = (
    f"SELECT 7 AS load_id, '{REF}' AS sanction_reference_number, '2025-10-16' AS charge_created_date, "
    "'Hypothecation' AS charge_type, 'Movable' AS asset_type, 'ACRL' AS security_type, 'Primary' AS security_category, "
    "'AST/1/2025' AS asset_id, 'Book debts' AS description, '2500000.00' AS security_value, "
    "'2025-10-01' AS valuation_date, 'ROC9' AS roc_charge_id, '4000' AS cersai_id, NULL AS remarks, 3 AS source_row "
    f"UNION ALL SELECT 7, '{REF}', NULL, 'Mortgage', 'Immovable', 'LNDB', 'Collateral', NULL, 'Land at Guindy', "
    "'9000000', NULL, NULL, NULL, 'Second charge', 2"
)


def test_nesl_fields_and_securities_are_saved_and_a_new_upload_replaces_them(engine):
    """NeSL step 1 (owner 2026-12-06): the Sanction sheet's NeSL fields and the NeSL_Security rows reach the customer
    tables; the next upload's list replaces the old one, and the change log keeps what was there."""
    from canonical.master.tables import dm_change_log, dm_sanction_nesl_security

    VIEWS_NESL = {**VIEWS, "terms": NESL_TERMS, "nesl_security": NESL_SECURITY}
    with engine.begin() as conn:
        for name, sql in VIEWS_NESL.items():
            conn.execute(text(f"CREATE VIEW automn.vw_commercial_sanction_{name} AS {sql}"))
    sanctions, _ = master_inputs(engine, "COMMERCIAL", 7)
    s = next(x for x in sanctions if x.sanction_reference_number == REF)
    assert s.borrower.values["last_acknowledgement_date"] == date(2026, 3, 31)
    assert [r["charge_type"] for r in s.nesl_securities] == ["Mortgage", "Hypothecation"]  # sheet order
    load_upload(engine, engine, "nbfc_001", "COMMERCIAL", None, 7)
    with engine.connect() as conn:
        row = conn.execute(select(dm_sanction).where(dm_sanction.c.sanction_reference_number == REF)).one()
        assert (row.nesl_indicator, row.contact_person_name, row.creditor_rm_email, row.nesl_debt_subtype) == (
            "Yes", "Jeyavishnu Ram", "rm@nbfc.example.in", "Term loans")  # fmt: skip
        sec = conn.execute(select(dm_sanction_nesl_security).order_by(dm_sanction_nesl_security.c.seq)).all()
        assert [(r.seq, r.security_type, r.asset_id) for r in sec] == [(1, "LNDB", None), (2, "ACRL", "AST/1/2025")]
        assert float(sec[1].security_value) == 2500000 and sec[1].valuation_date == date(2025, 10, 1)

        conn.execute(text("DROP VIEW automn.vw_commercial_sanction_nesl_security"))
        conn.execute(text("CREATE VIEW automn.vw_commercial_sanction_nesl_security AS "
                          + NESL_SECURITY.split(" UNION ALL ")[0].replace("SELECT 7", "SELECT 8")))  # fmt: skip
        conn.execute(text("DROP VIEW automn.vw_commercial_sanction_party"))
        conn.execute(text(f"CREATE VIEW automn.vw_commercial_sanction_party AS SELECT 8 AS load_id, '{REF}' AS "
                          "party_key, 'SRI TRADERS' AS full_name, '11' AS legal_constitution"))  # fmt: skip
        conn.execute(text("DROP VIEW automn.vw_commercial_sanction_terms"))
        conn.execute(
            text("CREATE VIEW automn.vw_commercial_sanction_terms AS " + NESL_TERMS.replace("SELECT 7", "SELECT 8"))
        )
        conn.commit()
    load_upload(engine, engine, "nbfc_001", "COMMERCIAL", None, 8)
    with engine.connect() as conn:
        sec = conn.execute(select(dm_sanction_nesl_security)).all()
        assert [(r.security_type, r.load_id) for r in sec] == [("ACRL", 8)]
        logged = conn.execute(select(dm_change_log.c.entity).where(dm_change_log.c.load_id == 8)).scalars().all()
        assert "dm_sanction_nesl_security" in logged


def test_without_the_nesl_security_view_the_upload_still_saves(engine):
    """views/commercial.sql not rerun yet after migration 030: the securities are simply empty."""
    install(engine)
    sanctions, _ = master_inputs(engine, "COMMERCIAL", 7)
    assert all(s.nesl_securities == [] for s in sanctions)
