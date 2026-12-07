"""NeSL Commercial step 4e-1 (owner 2026-12-06): the NeSL file from a validated snapshot, so validation, exclusions
and overrides reach it: only accepted loans, dropped fields and rows left out, figures from the snapshot."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app import render
from bureau_core.canonical import canonical_model
from bureau_core.contract import CanonicalBatch
from bureau_core.enums import SubmissionType
from bureau_core.formats.nesl import Creditor
from bureau_core.types import TypeDefinition, check_files, descriptors
from bureau_core.validation.engine import run_validation
from bureau_core.validation.rules import load_pack_file
from bureau_core.validation.validate import SNAPSHOT_ID, load_database, packaged_reference

AS_OF = date(2026, 11, 30)
TYPE = "NESL_COMMERCIAL"
CREDITOR = Creditor("RAR FINCARE", "AAJCR6982L", "33AAJCR6982L1Z5", "1 Anna Salai Chennai", "ops@example.com")
LABELS = {("nesl_debt_subtype", "TLON"): "Term loans", ("nesl_security_type", "ACRL"): "Accounts Receivable"}


@pytest.fixture(scope="module")
def pack_and_reference():
    folder = descriptors()[TYPE][1]
    _name, translations, groups, required = check_files(folder)
    pack = load_pack_file(
        folder / "rules.yaml", TypeDefinition(SubmissionType.COMMERCIAL, folder, translations, groups, required)
    )
    reference = packaged_reference()
    rows = [{"label": None, **r} for r in reference["ref_code_translation"] if r["submission_type"] != TYPE]
    for code_list, values in translations.items():
        for code, t in values.items():
            rows.append(
                dict(
                    submission_type=TYPE,
                    code_list=code_list,
                    code=code,
                    output_code=t.output_code,
                    is_active=True,
                    label=LABELS.get((code_list, t.output_code)),
                )
            )
    reference["ref_code_translation"] = rows
    return pack, reference


def entities() -> dict:
    loan = dict(
        account_number="L1",
        sanction_reference="234/2024-25",
        sanctioned_amount=Decimal("5000000"),
        current_balance=Decimal("4100000.50"),
        amount_overdue=Decimal("1000"),
        days_past_due=95,
        principal_outstanding=Decimal("4000000"),
        interest_due=Decimal("100000.50"),
        date_opened=date(2024, 12, 1),
        product_name="Term Loan",
        nesl_debt_subtype="Term loans",
        account_closed="No",
        contact_person_name="J Ram",
    )
    return {
        "party": [dict(row_id=1, party_key="S1", full_name="Orange Retail", legal_constitution="PRIVATE_LIMITED"),
                  dict(row_id=2, party_key="S2", full_name="No Pan Ltd")],
        "party_identifier": [dict(row_id=1, party_key="S1", id_type="PAN", id_number="AADCA1219K")],
        "party_address": [dict(row_id=1, party_key="S1", address_category="REGISTERED_OFFICE",
                               address_line_1="1, Mount Road", pin_code="600002", priority=1)],
        "account": [dict(row_id=1, account_key="L1", **loan),
                    dict(row_id=2, account_key="L2", **(loan | {"account_number": "L2"}))],
        "account_holder": [dict(row_id=1, account_key="L1", party_key="S1"),
                           dict(row_id=2, account_key="L2", party_key="S2")],
        "guarantor": [dict(row_id=1, account_key="L1", full_name="Ravi", birth_date=date(1964, 5, 8), pan="ABCPR1234F")],
        "security": [
            dict(row_id=1, account_key="L1", security_source="NESL_SECURITY", security_type_text="Accounts Receivable",
                 security_value=Decimal("25000000.00"), cersai_id="400/9"),
            dict(row_id=2, account_key="L1", security_source=None, security_value=Decimal("700")),  # an SS row
        ],
    }  # fmt: skip


def nesl_csv(pack_and_reference) -> tuple[list[list[str]], object, list]:
    pack, reference = pack_and_reference
    model = canonical_model()
    full = {
        e: [{"row_id": r["row_id"], **{c.name: r.get(c.name) for c in model.entities[e].columns}} for r in rows]
        for e, rows in entities().items()
    }
    engine = load_database(CanonicalBatch("COMMERCIAL", AS_OF, "1.2", full), reference)
    try:
        with engine.begin() as conn:
            run_validation(conn, SNAPSHOT_ID, AS_OF, list(pack.rules), {}, pack.cascade, TYPE)
        content, stats, warnings = render.nesl_file(engine, SNAPSHOT_ID, AS_OF, CREDITOR)
    finally:
        engine.dispose()
    lines = content.decode().split("\r\n")
    header = lines[0].split(",")
    return [dict(zip(header, line.split(","), strict=True)) for line in lines[1:] if line], stats, warnings


def test_the_file_has_the_accepted_loan_with_its_snapshot_figures(pack_and_reference):
    rows, stats, _warnings = nesl_csv(pack_and_reference)
    assert [r["RELTOCNTRCT"] for r in rows] == ["creditor", "Debtor", "Guarantor", "loandtls", "scrtydtls", "dflt"]
    assert {r["LOANNO"] for r in rows[1:]} == {"L1"}  # L2's debtor has no PAN: rejected
    assert (stats.written, stats.rejected) == (1, 1)
    debtor, guarantor, loan, security, default = rows[1:]
    assert (debtor["PANNO"], debtor["COMADDR"], debtor["LGLCNSTN"]) == ("AADCA1219K", "1 Mount Road", "PVTL")
    assert (guarantor["FULNM"], guarantor["LGLCNSTN"]) == ("Ravi", "RESI")
    assert (loan["TOUTSTNDAMT"], loan["PRIAMT"], loan["INTAMT"], loan["DPD"]) == (
        "4100000.5",
        "4000000",
        "100000.5",
        "95",
    )
    assert (loan["CRDTSUBTYP"], loan["DTOFDBRS"], loan["SANCREFNO"]) == ("TLON", "01122024", "234/2024-25")
    assert (security["SECTYP"], security["VLOFSCRTY"], security["SCRTYIDCERSAI"]) == ("ACRL", "25000000", "400")
    assert default["TOUTSTNDAMT"] == "4100000.5"
