"""NeSL Commercial inputs (owner 2026-12-06, step 4a): read from the canonical layer only: the month-end's NeSL loan
details (lms_cr_nesl_commercial), the customer tables of the sanctions marked NeSL, and the NESL_COMMERCIAL codes."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import insert, update

from canonical.lms_cr import lms_cr_nesl_commercial
from canonical.master.tables import (
    dm_sanction,
    dm_sanction_address,
    dm_sanction_guarantor,
    dm_sanction_identifier,
    dm_sanction_nesl_security,
    dm_sanction_security,
)
from canonical.schema import ref_code_translation
from canonical.testing import TENANT, engine  # noqa: F401  (fixture)
from sources.nesl import is_nesl, load_inputs

AS_OF = date(2026, 11, 30)
NOW = datetime(2026, 12, 6)


def sanction(conn, ref: str, key: str, indicator: str | None, **extra) -> int:
    values = dict(
        tenant_id=TENANT.tenant_id, sanction_reference_number=ref, sanction_ref_key=key, party_kind="ENTITY",
        nesl_indicator=indicator, is_active=True, first_load_id=1, last_load_id=1, updated_at=NOW, **extra,
    )  # fmt: skip
    return conn.execute(insert(dm_sanction).values(**values)).inserted_primary_key[0]


def lms(conn, account: str, ref: str, on: date = AS_OF) -> None:
    conn.execute(insert(lms_cr_nesl_commercial).values(AccountNumber=account, sanctionrefno=ref, TransactionDate=on))


def seed(engine):  # noqa: F811
    with engine.begin() as conn:
        sid = sanction(
            conn, "234/2024-25", "234202425", " yes ", full_name="ORANGE RETAIL", legal_constitution="PRIVATE_LIMITED",
            business_category="SMALL", contact_person_name="Jeyavishnu Ram", nesl_debt_subtype="Term loans",
            last_acknowledgement_date=date(2024, 11, 15),
        )  # fmt: skip
        sanction(conn, "999/2024-25", "999202425", None)  # not marked NeSL
        key = dict(sanction_id=sid, sanction_ref_key="234202425", load_id=1)
        for seq, (holder, id_type, number) in enumerate(
            [(0, "CIN", "L-CIN"), (0, "PAN", "AADCA1219K"), (0, "COMPANY_REGISTRATION", "U65191"), (1, "PAN", "XX")], 1
        ):
            conn.execute(insert(dm_sanction_identifier).values(**key, holder_seq=holder, seq=seq, id_type=id_type,
                                                               id_number=number))  # fmt: skip
        for seq, (category, line, pin, priority) in enumerate(
            [("OFFICE", "Branch", "1", 1), ("REGISTERED_OFFICE", "Regd later", "3", 5),
             ("REGISTERED_OFFICE", "Regd first", "2", 2)], 1
        ):  # fmt: skip
            conn.execute(insert(dm_sanction_address).values(**key, holder_seq=0, seq=seq, address_category=category,
                                                            address_line_1=line, pin_code=pin, priority=priority))  # fmt: skip
        conn.execute(insert(dm_sanction_guarantor).values(**key, seq=2, full_name="SECOND", cin="C2"))
        conn.execute(insert(dm_sanction_guarantor).values(**key, seq=1, full_name="FIRST", birth_date=date(1964, 5, 8),
                                                          company_registration="R1", cin="C1"))  # fmt: skip
        conn.execute(insert(dm_sanction_nesl_security).values(**key, seq=1, security_type="Accounts Receivable",
                                                              security_value=Decimal("25000000")))  # fmt: skip
        lms(conn, "A1", "234/2024-25")
        lms(conn, "A2", "234-2024-25")  # same reference, other punctuation
        lms(conn, "B1", "999/2024-25")  # sanction not NeSL: silently out
        lms(conn, "C1", "777/2024-25")  # not uploaded: out with a warning
        lms(conn, "OLD", "234/2024-25", on=date(2026, 10, 31))  # another month


def test_only_the_month_ends_accounts_of_sanctions_marked_nesl(engine):  # noqa: F811
    seed(engine)
    got = load_inputs(engine, engine, TENANT.tenant_id, AS_OF)
    assert got.lms_rows == 4
    assert sorted(a.lms["AccountNumber"] for a in got.accounts) == ["A1", "A2"]
    assert [(w.account, w.message) for w in got.warnings] == [
        ("C1", "Sanction 777/2024-25 is not in the customer tables (not uploaded): left out.")
    ]


def test_the_sanction_its_borrower_guarantors_and_securities(engine):  # noqa: F811
    seed(engine)
    s = load_inputs(engine, engine, TENANT.tenant_id, AS_OF).accounts[0].sanction
    b = s.borrower
    assert (s.reference, s.contact_person_name, s.debt_subtype) == ("234/2024-25", "Jeyavishnu Ram", "Term loans")
    assert (b.full_name, b.legal_constitution, b.business_category) == ("ORANGE RETAIL", "PRIVATE_LIMITED", "SMALL")
    assert (b.pan, b.cin) == ("AADCA1219K", "U65191")  # Company Registration Number before CIN; holder 0 only
    assert (b.address_line_1, b.pin_code, s.has_registered_office) == ("Regd first", "2", True)  # first by priority
    assert [(g.full_name, g.cin) for g in s.guarantors] == [("FIRST", "R1"), ("SECOND", "C2")]  # sheet order
    assert [x.security_type for x in s.securities] == ["Accounts Receivable"]


def test_no_registered_office_is_flagged_for_the_builder(engine):  # noqa: F811
    seed(engine)
    with engine.begin() as conn:
        conn.execute(update(dm_sanction_address).values(address_category="OFFICE"))
    s = load_inputs(engine, engine, TENANT.tenant_id, AS_OF).accounts[0].sanction
    assert (s.has_registered_office, s.borrower.address_line_1) == (False, None)


def test_the_nesl_codes_and_labels(engine):  # noqa: F811
    with engine.begin() as conn:
        conn.execute(
            update(ref_code_translation)
            .where(ref_code_translation.c.submission_type == "NESL_COMMERCIAL", ref_code_translation.c.code == "TLON")
            .values(label="Term loans")
        )
    codes = load_inputs(engine, engine, TENANT.tenant_id, AS_OF).codes
    assert codes.code("legal_constitution", "LLP") == "LLP" and codes.code("business_category", "MSME") == "MEDM"
    assert codes.label("nesl_debt_subtype", " term LOANS ") == "TLON"
    assert codes.code("legal_constitution", None) is None and codes.label("nesl_debt_subtype", "") is None


def test_the_indicator_is_yes_in_any_case():
    assert is_nesl("Yes") and is_nesl(" yes") and is_nesl("YES")
    assert not is_nesl("No") and not is_nesl(None) and not is_nesl("") and not is_nesl("Y")


def test_the_los_security_rows_replace_the_nesl_sheet_rows(engine):  # noqa: F811
    """Owner 2026-12-25 (#237): the LOS keeps one security list; its rows with NeSL fields are the NeSL securities."""
    seed(engine)
    with engine.begin() as conn:
        sid = (
            conn.execute(dm_sanction.select().where(dm_sanction.c.sanction_ref_key == "234202425")).first().sanction_id
        )
        key = dict(sanction_id=sid, sanction_ref_key="234202425", load_id=0, security_source="LOS")
        conn.execute(insert(dm_sanction_security).values(**key, seq=1, security_type="PROPERTY"))  # no NeSL fields
    s = load_inputs(engine, engine, TENANT.tenant_id, AS_OF).accounts[0].sanction
    assert [x.security_type for x in s.securities] == ["Accounts Receivable"]  # not paired yet: the sheet rows stay
    with engine.begin() as conn:
        conn.execute(insert(dm_sanction_security).values(**key, seq=2, security_type="PROPERTY",
                                                         security_type_text="Immovable Property", asset_id="SY-12",
                                                         security_value=Decimal("900"), charge_type="Mortgage",
                                                         security_classification="COLLATERAL_FIRST_CHARGE"))  # fmt: skip
    s = load_inputs(engine, engine, TENANT.tenant_id, AS_OF).accounts[0].sanction
    assert [(x.security_type, x.asset_id, x.security_value, x.charge_type, x.security_category)
            for x in s.securities] == [("Immovable Property", "SY-12", Decimal("900"), "Mortgage", "Collateral")]  # fmt: skip
