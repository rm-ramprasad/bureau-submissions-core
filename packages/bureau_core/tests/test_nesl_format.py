"""NeSL Commercial file (owner 2026-12-06, step 4a): rows, order, codes and CSV, as the owner's generator wrote
AAJCR6982L_11302026_003.csv. Synthetic data only."""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

import pytest

from bureau_core.formats.nesl import (
    COLUMNS,
    Account,
    Codes,
    Creditor,
    Party,
    Sanction,
    Security,
    amount,
    build,
    clean,
    ddmmyyyy,
)

AS_OF = date(2026, 11, 30)
CREDITOR = Creditor("Example Finance", "AAJCR6982L", "33AAJCR6982L1ZQ", "No 1 Example Street Chennai", "ops@example.in")
CODES = Codes(
    codes={
        "legal_constitution": {"PRIVATE_LIMITED": "PVTL", "LLP": "LLP"},
        "business_category": {"SMALL": "SMAL", "MSME": "MEDM"},
    },
    labels={"nesl_debt_subtype": {"TERM LOANS": "TLON"}, "nesl_security_type": {"ACCOUNTS RECEIVABLE": "ACRL"}},
)


def lms(account: str, dpd: int = 0, **extra: object) -> dict[str, object]:
    return {
        "AccountNumber": account,
        "sanctionrefno": "234/2024-25",
        "Email": "cfo@borrower.in",
        "PhoneNo": "7667199898",
        "SanctionLimit": Decimal("20000000.00"),
        "IndustryType": "K",
        "SanctionDateFormatted": "28092024",
        "DisbursementDateFormatted": "30092024",
        "NatureOfCredit": "Financial",
        "ProductName": "Onward Lending Secured",
        "LendingArrangement": "MBA",
        "NetPayoffAmount": Decimal("6545791.13"),
        "TotalOverDue": Decimal("0.00"),
        "RBIODDays": dpd,
        "IsAccountClosed": "No",
        "tenure": 36,
        "EMI": Decimal("703141.00"),
        "bu": "Financial Insti",
        "FundType": "Funded",
        "AUM": Decimal("6542923.00"),
        "TotalInterestDue": Decimal("0.00"),
        "BookedDelayedPaymentCharges": Decimal("0.00"),
        "security": "Secured",
        "MaturityDateFormatted": "30092027",
        "assetclass": "STND",
        "SMACategory": "0",
        "RepaymentFrequency": "Monthly",
        "InterestRate": Decimal("16.00"),
        "NPAMarkingDateFormatted": "12102025",
        "LastRepaidAmount": Decimal("100000.00"),
        "LastPaymentDateFormatted": "13102025",
        **extra,
    }


SANCTION = Sanction(
    reference="234/2024-25",
    borrower=Party(
        full_name="ORANGE RETAIL FINANCE INDIA PRIVATE LIMITED",
        legal_constitution="PRIVATE_LIMITED",
        business_category="SMALL",
        incorporation_date=date(1989, 9, 11),
        pan="AADCA1219K",
        cin="U65191TN1989PTC018026",
        address_line_1="NO 4/363, SECOND FLOOR",
        pin_code="600096",
    ),
    contact_person_name="Jeyavishnu Ram",
    creditor_rm_email="rm@example.in",
    debt_subtype="Term loans",
    suit_date=date(2025, 12, 23),
    last_acknowledgement_date=date(2024, 11, 15),
    guarantors=[
        Party(
            full_name="ANIL KUMAR JAIN",
            birth_date=date(1964, 5, 8),
            pan="ABMPJ8641D",
            address_line_1="102, ADARSH",
            pin_code="313001",
        ),
        Party(full_name="HOLDING PVT LTD", incorporation_date=date(2001, 1, 2), business_category="MSME"),
    ],
    securities=[
        Security(
            charge_created_date=date(2024, 9, 30),
            charge_type="Hypothecation",
            asset_type="Movable",
            security_type="Accounts Receivable",
            security_category="Primary",
            asset_id="200085787685",
            description="Receivables, 1.25 times\r\ncover",
            security_value=Decimal("25000000.00"),
            valuation_date=date(2024, 9, 30),
            roc_charge_id="100986581",
            cersai_id="400083923824/2",
        )
    ],
)


def by_type(rows: list[dict[str, str]], loan: str) -> list[str]:
    return [r["RELTOCNTRCT"] for r in rows if r.get("LOANNO") == loan]


def test_the_creditor_row_comes_first_and_counts_the_loans():
    f = build(CREDITOR, AS_OF, [Account(lms("A2"), SANCTION), Account(lms("A1"), SANCTION)], CODES)
    head = f.rows[0]
    assert head == {
        "UIN": "AAJCR6982L", "FULNM": "Example Finance", "RELTOCNTRCT": "creditor", "EMLID": "ops@example.in",
        "VERSION": "v2.5", "TYP": "loan", "NOOFREC": "2", "BUSSDT": "30112026", "GSTIN": "33AAJCR6982L1ZQ",
        "BILLADD": "No 1 Example Street Chennai",
    }  # fmt: skip
    assert [r.get("LOANNO") for r in f.rows[1:3]] == ["A1", "A1"] and f.loan_count == 2


def test_each_account_has_debtor_guarantors_loan_and_securities_in_order_and_dflt_over_90_days():
    f = build(CREDITOR, AS_OF, [Account(lms("A1", dpd=90), SANCTION), Account(lms("A2", dpd=91), SANCTION)], CODES)
    assert by_type(f.rows, "A1") == ["Debtor", "Guarantor", "Guarantor", "loandtls", "scrtydtls"]
    assert by_type(f.rows, "A2") == ["Debtor", "Guarantor", "Guarantor", "loandtls", "scrtydtls", "dflt"]


def test_the_debtor_row():
    f = build(CREDITOR, AS_OF, [Account(lms("A1"), SANCTION)], CODES)
    debtor = next(r for r in f.rows if r["RELTOCNTRCT"] == "Debtor")
    assert debtor == {
        "LOANNO": "A1", "FULNM": "ORANGE RETAIL FINANCE INDIA PRIVATE LIMITED", "CNTRPRTYCNTNM": "Jeyavishnu Ram",
        "CNTRPRTYCNTMOBNO": "7667199898", "RELTOCNTRCT": "Debtor", "DOI": "11091989", "CIN": "U65191TN1989PTC018026",
        "PANNO": "AADCA1219K", "COMADDR": "NO 4/363 SECOND FLOOR", "CNTRPRTYADDR": "NO 4/363 SECOND FLOOR",
        "LGLCNSTN": "PVTL", "PIN": "600096", "REGOFFPIN": "600096", "EMLID": "cfo@borrower.in",
        "ALTEMLID": "cfo@borrower.in", "MSMEFLAG": "Y", "MSMESTYP": "SMAL", "INDUSTRY": "K", "PRTYSNCTCCY": "INR",
        "PRTYSNCTAMT": "20000000",
    }  # fmt: skip


def test_guarantors_resident_by_birth_date_company_by_incorporation_and_msme_from_the_nesl_list():
    f = build(CREDITOR, AS_OF, [Account(lms("A1"), SANCTION)], CODES)
    person, company = [r for r in f.rows if r["RELTOCNTRCT"] == "Guarantor"]
    assert (person["LGLCNSTN"], person["DOI"], person["MSMEFLAG"], person["MSMESTYP"]) == ("RESI", "08051964", "N", "")
    assert person["COMADDR"] == "102 ADARSH" and person["PIN"] == "313001"
    assert (company["LGLCNSTN"], company["DOI"], company["MSMEFLAG"], company["MSMESTYP"]) == ("PVTL", "02012001", "Y",
                                                                                                "MEDM")  # fmt: skip


def test_the_loan_row_takes_the_lms_and_the_sanction():
    f = build(CREDITOR, AS_OF, [Account(lms("A1"), SANCTION)], CODES)
    loan = next(r for r in f.rows if r["RELTOCNTRCT"] == "loandtls")
    assert loan["SNCTNAMT"] == "20000000" and loan["TOUTSTNDAMT"] == "6545791.13" and loan["RTOFINT"] == "16"
    assert (loan["CRDTSUBTYP"], loan["RMEMAIL"], loan["LOC"], loan["CURROFSANC"]) == ("TLON", "rm@example.in",
                                                                                      "Chennai", "INR")  # fmt: skip
    assert (loan["DTOFSNCTN"], loan["DTOFEXP"], loan["SANCREFNO"], loan["AMTOVRDUE"]) == ("28092024", "30092027",
                                                                                          "234/2024-25", "0")  # fmt: skip


def test_the_security_row_codes_the_type_cuts_the_cersai_id_and_cleans_the_description():
    f = build(CREDITOR, AS_OF, [Account(lms("A1"), SANCTION)], CODES)
    sec = next(r for r in f.rows if r["RELTOCNTRCT"] == "scrtydtls")
    assert (sec["SECTYP"], sec["SCRTYIDCERSAI"], sec["ASSETID"]) == ("ACRL", "400083923824", "200085787685")
    assert sec["DSCOFSCRTY"] == "Receivables 1.25 times cover" and sec["VLOFSCRTY"] == "25000000"
    assert (sec["DTOFCRTN"], sec["TYPOFCHRG"], sec["SECCATGRY"], sec["CURROFSEC"]) == ("30092024", "Hypothecation",
                                                                                       "Primary", "INR")  # fmt: skip


def test_the_default_row():
    f = build(CREDITOR, AS_OF, [Account(lms("A1", dpd=504), SANCTION)], CODES)
    dflt = next(r for r in f.rows if r["RELTOCNTRCT"] == "dflt")
    assert dflt == {
        "LOANNO": "A1", "RELTOCNTRCT": "dflt", "TOUTSTNDAMT": "6545791.13", "DPD": "504", "DEFLTDT": "12102025",
        "DEFLTAMT": "0", "LASTPAYAMT": "100000", "LASTPAYDT": "13102025", "SUITFILEDT": "23122025",
        "lastaoddt": "15112024",
    }  # fmt: skip


def test_warnings_for_a_missing_registered_office_and_unknown_codes_once_per_sanction():
    from dataclasses import replace

    odd = replace(
        SANCTION,
        has_registered_office=False,
        borrower=replace(SANCTION.borrower, address_line_1=None, pin_code=None, legal_constitution="TRUST"),
        debt_subtype="Overdraft please",
        securities=[replace(SANCTION.securities[0], security_type="Gold")],
    )
    f = build(CREDITOR, AS_OF, [Account(lms("A1"), odd), Account(lms("A2"), odd)], CODES)
    messages = [w.message for w in f.warnings]
    assert len(messages) == 4 and all(w.account == "A1" for w in f.warnings)
    assert any("no Registered Office address" in m for m in messages)
    assert any("'Overdraft please' is not a NeSL code" in m for m in messages)
    assert any("'Gold' is not a NeSL code" in m for m in messages)
    assert any("TRUST has no NeSL code" in m for m in messages)
    debtor = next(r for r in f.rows if r["RELTOCNTRCT"] == "Debtor")
    assert (debtor["COMADDR"], debtor["PIN"], debtor["LGLCNSTN"]) == ("", "", "")
    loan = next(r for r in f.rows if r["RELTOCNTRCT"] == "loandtls")
    assert loan["CRDTSUBTYP"] == "Overdraft please"


def test_an_account_given_twice_is_reported_once():
    f = build(CREDITOR, AS_OF, [Account(lms("A1"), SANCTION), Account(lms("A1"), SANCTION)], CODES)
    assert f.loan_count == 1 and by_type(f.rows, "A1").count("Debtor") == 1
    assert [w.message for w in f.warnings] == ["The LMS gives this account twice: reported once."]


def test_the_csv_has_the_90_columns_a_name_line_and_crlf():
    f = build(CREDITOR, AS_OF, [Account(lms("A1"), SANCTION)], CODES)
    data = f.to_csv()
    assert data.count(b"\r\n") == len(f.rows) + 1 and b"\n" not in data.replace(b"\r\n", b"")
    rows = list(csv.reader(io.StringIO(data.decode("utf-8"), newline="")))
    assert rows[0] == list(COLUMNS) and len(COLUMNS) == 90 and {len(r) for r in rows} == {90}
    assert rows[1][COLUMNS.index("RELTOCNTRCT")] == "creditor"


@pytest.mark.parametrize(
    ("value", "text"),
    [(Decimal("20000000.00"), "20000000"), (Decimal("6545791.130"), "6545791.13"), (0, "0"), (Decimal("-0.00"), "0"),
     (None, ""), ("1E+3", "1000"), ("n/a", "n/a")],
)  # fmt: skip
def test_amounts_are_plain_numbers(value, text):
    assert amount(value) == text


def test_dates_and_text():
    assert ddmmyyyy(date(2026, 1, 5)) == "05012026" and ddmmyyyy("28092024") == "28092024" and ddmmyyyy(None) == ""
    assert clean(" a,  b\r\nc ") == "a b c" and clean(None) == ""
