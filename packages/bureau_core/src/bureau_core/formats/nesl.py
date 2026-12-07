"""NeSL Commercial file, Form C v2.5 (owner 2026-12-06, step 4a): the rows and the CSV, from plain inputs.

The inputs are read from the canonical layer by sources.nesl (never from the workbook): the customer tables (the
sanction marked NeSL, its borrower, guarantors and NeSL securities), the LMS's NeSL loan details for the month-end
(automn.lms_cr_nesl_commercial) and the NBFC's creditor details (Admin, client setting nesl_creditor). This module only
arranges them, so the rules are tested without a database.

The file (as the owner's generator wrote AAJCR6982L_11302026_003.csv):
  - CSV, the 90 columns of COLUMNS, a first line with the column names, CRLF line ends.
  - One creditor row (RELTOCNTRCT creditor): version, type "loan", NOOFREC = the number of loan accounts, BUSSDT =
    the month-end, the creditor's PAN (UIN), name, GSTIN, billing address and e-mail.
  - Then per loan account, in LOANNO order: Debtor, Guarantor (one per GS row of the sanction), loandtls, scrtydtls
    (one per NeSL_Security row of the sanction, repeated for each of its accounts), dflt (only when DPD > 90).
  - Dates DDMMYYYY; amounts as plain numbers (20000000, 6545791.13); text with commas or line breaks is cleaned.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

COLUMNS: tuple[str, ...] = (
    "LOANNO",
    "UIN",
    "FULNM",
    "CNTRPRTYCNTNM",
    "CNTRPRTYCNTMOBNO",
    "ALTMOBNO",
    "RELTOCNTRCT",
    "DTOFCRTN",
    "TYPOFCHRG",
    "ASSTYP",
    "DSCOFSCRTY",
    "VLOFSCRTY",
    "DTOFVLTN",
    "SCRTYIDROC",
    "SCRTYIDCERSAI",
    "CURROFSEC",
    "ASSETID",
    "OLDACCNO",
    "DOI",
    "DTOFSNCTN",
    "DTOFDBRS",
    "CURROFLOAN",
    "SNCTNAMT",
    "NTROFCRDT",
    "FCLTYNM",
    "LNDNGARRG",
    "TOUTSTNDAMT",
    "AMTOVRDUE",
    "DPD",
    "ISACCTCLOSED",
    "TENURE",
    "EMIAMT",
    "CIN",
    "PANNO",
    "COMADDR",
    "CNTRPRTYADDR",
    "LGLCNSTN",
    "PIN",
    "REGOFFPIN",
    "TELNO",
    "MOBNO",
    "EMLID",
    "ALTEMLID",
    "VERSION",
    "TYP",
    "NOOFREC",
    "BUSSDT",
    "DEFLTDT",
    "DEFLTAMT",
    "LASTPAYAMT",
    "LASTPAYDT",
    "SUITFILEDT",
    "REMARKPARTC",
    "EMLID2",
    "EMLID3",
    "KIN",
    "LOC",
    "BU",
    "RMEMAIL",
    "CURROFSANC",
    "DP",
    "CRDTSUBTYP",
    "FUNDTYP",
    "PRIAMT",
    "INTAMT",
    "CHGAMT",
    "REMARKPARTB",
    "REMARKPARTA",
    "GSTIN",
    "BILLADD",
    "OTHID",
    "OTHIDTYPE",
    "CUSTID",
    "MSMEFLAG",
    "MSMESTYP",
    "INDUSTRY",
    "PRTYSNCTCCY",
    "PRTYSNCTAMT",
    "SANCREFNO",
    "SECURITY",
    "DTOFEXP",
    "ASSETCLASS",
    "SMACAT",
    "SECTYP",
    "SECCATGRY",
    "RPYFRQ",
    "RTOFINT",
    "lastaoddt",
    "fraud",
    "willdflt",
)

VERSION = "v2.5"
CURRENCY = "INR"
LOCATION = "Chennai"  # the owner's generator: every loan's LOC
DEFAULT_DPD = 90  # a dflt row when DPD is above this


@dataclass(frozen=True)
class Creditor:
    """The NBFC (Admin, NeSL creditor)."""

    name: str
    pan: str
    gstin: str
    billing_address: str
    email: str


@dataclass(frozen=True)
class Party:
    """The borrower (holder 0 of the sanction) or a guarantor (GS row), as the customer tables keep them: codes are
    canonical values (translated here with the NeSL lists)."""

    full_name: str | None = None
    legal_constitution: str | None = None  # canonical (borrower only)
    business_category: str | None = None  # canonical
    incorporation_date: date | None = None
    birth_date: date | None = None
    pan: str | None = None
    cin: str | None = None  # Company Registration Number (else CIN)
    address_line_1: str | None = None  # borrower: the Registered Office address
    pin_code: str | None = None


@dataclass(frozen=True)
class Security:
    """A NeSL_Security row of the sanction (dm_sanction_nesl_security): security type as written in the workbook."""

    charge_created_date: date | None = None
    charge_type: str | None = None
    asset_type: str | None = None
    security_type: str | None = None
    security_category: str | None = None
    asset_id: str | None = None
    description: str | None = None
    security_value: Decimal | None = None
    valuation_date: date | None = None
    roc_charge_id: str | None = None
    cersai_id: str | None = None
    remarks: str | None = None


@dataclass(frozen=True)
class Sanction:
    """A sanction marked NeSL, with what its accounts take from the customer tables."""

    reference: str
    borrower: Party
    contact_person_name: str | None = None
    creditor_rm_email: str | None = None
    debt_subtype: str | None = None  # as written in the workbook ("Term loans")
    suit_date: date | None = None
    last_acknowledgement_date: date | None = None
    guarantors: Sequence[Party] = ()
    securities: Sequence[Security] = ()
    has_registered_office: bool = True


@dataclass(frozen=True)
class Account:
    """A loan account of the month: the LMS procedure's row (column name -> value) and its sanction."""

    lms: Mapping[str, Any]
    sanction: Sanction


@dataclass(frozen=True)
class Codes:
    """The NeSL Commercial translations (ref_code_translation, submission type NESL_COMMERCIAL): per code list,
    canonical value -> NeSL code; and for the lists the workbook writes in words, label (upper case) -> NeSL code."""

    codes: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    labels: Mapping[str, Mapping[str, str]] = field(default_factory=dict)

    def code(self, code_list: str, value: str | None) -> str | None:
        return self.codes.get(code_list, {}).get(value) if value else None

    def label(self, code_list: str, text: str | None) -> str | None:
        return self.labels.get(code_list, {}).get(text.strip().upper()) if text and text.strip() else None


@dataclass(frozen=True)
class NeslWarning:
    account: str | None
    message: str


@dataclass(frozen=True)
class NeslFile:
    rows: list[dict[str, str]]
    warnings: list[NeslWarning]
    loan_count: int

    def to_csv(self) -> bytes:
        """The file: the column names, then the rows; CRLF line ends, fields quoted only when needed."""
        out = io.StringIO(newline="")
        w = csv.writer(out, lineterminator="\r\n")
        w.writerow(COLUMNS)
        for r in self.rows:
            w.writerow([r.get(c, "") for c in COLUMNS])
        return out.getvalue().encode("utf-8")


# ---------------------------------------------------------------- values as the file writes them
def ddmmyyyy(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.strftime("%d%m%Y")
    return clean(value)  # the LMS's ...Formatted columns are written DDMMYYYY already


def amount(value: Any) -> str:
    """A plain number: no exponent, no trailing zeros (20000000.00 -> 20000000, 6545791.130 -> 6545791.13)."""
    if value is None or value == "":
        return ""
    try:
        d = Decimal(str(value).strip())
    except InvalidOperation:
        return clean(value)
    text = f"{d:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def clean(value: Any) -> str:
    """Text for a comma-separated file: line breaks become spaces, commas go, spaces are trimmed."""
    if value is None:
        return ""
    text = str(value).replace("\r", "").replace("\n", " ").replace(",", "")
    return " ".join(text.split()) if "  " in text else text.strip()


def _lms(row: Mapping[str, Any], name: str) -> Any:
    """A procedure column by name, ignoring case (the LMS writes some in lower case)."""
    if name in row:
        return row[name]
    lower = name.lower()
    return next((v for k, v in row.items() if k.lower() == lower), None)


# ---------------------------------------------------------------- rows
def _creditor_row(creditor: Creditor, as_of: date, loans: int) -> dict[str, str]:
    return {
        "UIN": clean(creditor.pan),
        "FULNM": clean(creditor.name),
        "RELTOCNTRCT": "creditor",
        "EMLID": clean(creditor.email),
        "VERSION": VERSION,
        "TYP": "loan",
        "NOOFREC": str(loans),
        "BUSSDT": ddmmyyyy(as_of),
        "GSTIN": clean(creditor.gstin),
        "BILLADD": clean(creditor.billing_address),
    }


def _msme(codes: Codes, category: str | None) -> tuple[str, str]:
    """(MSME flag, sub-type): Y with the NeSL sub-type for MSME, SME, micro, small and medium; else N."""
    subtype = codes.code("business_category", category)
    return ("Y", subtype) if subtype else ("N", "")


def _debtor_row(loan: str, acc: Account, codes: Codes) -> dict[str, str]:
    s, b, lms = acc.sanction, acc.sanction.borrower, acc.lms
    flag, subtype = _msme(codes, b.business_category)
    email = clean(_lms(lms, "Email"))
    return {
        "LOANNO": loan,
        "FULNM": clean(b.full_name),
        "CNTRPRTYCNTNM": clean(s.contact_person_name),
        "CNTRPRTYCNTMOBNO": clean(_lms(lms, "PhoneNo")),
        "RELTOCNTRCT": "Debtor",
        "DOI": ddmmyyyy(b.incorporation_date),
        "CIN": clean(b.cin),
        "PANNO": clean(b.pan),
        "COMADDR": clean(b.address_line_1),
        "CNTRPRTYADDR": clean(b.address_line_1),
        "LGLCNSTN": codes.code("legal_constitution", b.legal_constitution) or "",
        "PIN": clean(b.pin_code),
        "REGOFFPIN": clean(b.pin_code),
        "EMLID": email,
        "ALTEMLID": email,
        "MSMEFLAG": flag,
        "MSMESTYP": subtype,
        "INDUSTRY": clean(_lms(lms, "IndustryType")),
        "PRTYSNCTCCY": CURRENCY,
        "PRTYSNCTAMT": amount(_lms(lms, "SanctionLimit")),
    }


def _guarantor_row(loan: str, g: Party, codes: Codes) -> dict[str, str]:
    flag, subtype = _msme(codes, g.business_category)
    # owner 2026-12-06: a date of incorporation means a company (PVTL), else a date of birth a resident (RESI)
    constitution = "PVTL" if g.incorporation_date else ("RESI" if g.birth_date else "")
    address = clean(g.address_line_1)
    return {
        "LOANNO": loan,
        "FULNM": clean(g.full_name),
        "RELTOCNTRCT": "Guarantor",
        "DOI": ddmmyyyy(g.incorporation_date or g.birth_date),
        "CIN": clean(g.cin),
        "PANNO": clean(g.pan),
        "COMADDR": address,
        "CNTRPRTYADDR": address,
        "LGLCNSTN": constitution,
        "PIN": clean(g.pin_code),
        "REGOFFPIN": clean(g.pin_code),
        "MSMEFLAG": flag,
        "MSMESTYP": subtype,
    }


def _loan_row(loan: str, acc: Account, debt_subtype: str) -> dict[str, str]:
    lms = acc.lms
    return {
        "LOANNO": loan,
        "RELTOCNTRCT": "loandtls",
        "DTOFSNCTN": ddmmyyyy(_lms(lms, "SanctionDateFormatted")),
        "DTOFDBRS": ddmmyyyy(_lms(lms, "DisbursementDateFormatted")),
        "CURROFLOAN": CURRENCY,
        "SNCTNAMT": amount(_lms(lms, "SanctionLimit")),
        "NTROFCRDT": clean(_lms(lms, "NatureOfCredit")),
        "FCLTYNM": clean(_lms(lms, "ProductName")),
        "LNDNGARRG": clean(_lms(lms, "LendingArrangement")),
        "TOUTSTNDAMT": amount(_lms(lms, "NetPayoffAmount")),
        "AMTOVRDUE": amount(_lms(lms, "TotalOverDue")),
        "DPD": amount(_lms(lms, "RBIODDays")),
        "ISACCTCLOSED": clean(_lms(lms, "IsAccountClosed")),
        "TENURE": amount(_lms(lms, "tenure")),
        "EMIAMT": amount(_lms(lms, "EMI")),
        "LOC": LOCATION,
        "BU": clean(_lms(lms, "bu")),
        "RMEMAIL": clean(acc.sanction.creditor_rm_email),
        "CURROFSANC": CURRENCY,
        "CRDTSUBTYP": debt_subtype,
        "FUNDTYP": clean(_lms(lms, "FundType")),
        "PRIAMT": amount(_lms(lms, "AUM")),
        "INTAMT": amount(_lms(lms, "TotalInterestDue")),
        "CHGAMT": amount(_lms(lms, "BookedDelayedPaymentCharges")),
        "SANCREFNO": clean(_lms(lms, "sanctionrefno")),
        "SECURITY": clean(_lms(lms, "security")),
        "DTOFEXP": ddmmyyyy(_lms(lms, "MaturityDateFormatted")),
        "ASSETCLASS": clean(_lms(lms, "assetclass")),
        "SMACAT": clean(_lms(lms, "SMACategory")),
        "RPYFRQ": clean(_lms(lms, "RepaymentFrequency")),
        "RTOFINT": amount(_lms(lms, "InterestRate")),
    }


def _security_row(loan: str, sec: Security, security_type: str) -> dict[str, str]:
    return {
        "LOANNO": loan,
        "RELTOCNTRCT": "scrtydtls",
        "DTOFCRTN": ddmmyyyy(sec.charge_created_date),
        "TYPOFCHRG": clean(sec.charge_type),
        "ASSTYP": clean(sec.asset_type),
        "DSCOFSCRTY": clean(sec.description),
        "VLOFSCRTY": amount(sec.security_value),
        "DTOFVLTN": ddmmyyyy(sec.valuation_date),
        "SCRTYIDROC": clean(sec.roc_charge_id),
        "SCRTYIDCERSAI": clean(sec.cersai_id.split("/")[0] if sec.cersai_id else None),  # generator: up to the "/"
        "CURROFSEC": CURRENCY,
        "ASSETID": clean(sec.asset_id),  # owner 2026-12-06: kept in full
        "REMARKPARTB": clean(sec.remarks),
        "SECTYP": security_type,
        "SECCATGRY": clean(sec.security_category),
    }


def _default_row(loan: str, acc: Account) -> dict[str, str]:
    lms, s = acc.lms, acc.sanction
    return {
        "LOANNO": loan,
        "RELTOCNTRCT": "dflt",
        "TOUTSTNDAMT": amount(_lms(lms, "NetPayoffAmount")),
        "DPD": amount(_lms(lms, "RBIODDays")),
        "DEFLTDT": ddmmyyyy(_lms(lms, "NPAMarkingDateFormatted")),
        "DEFLTAMT": amount(_lms(lms, "TotalOverDue")),
        "LASTPAYAMT": amount(_lms(lms, "LastRepaidAmount")),
        "LASTPAYDT": ddmmyyyy(_lms(lms, "LastPaymentDateFormatted")),
        "SUITFILEDT": ddmmyyyy(s.suit_date),
        "lastaoddt": ddmmyyyy(s.last_acknowledgement_date),
    }


def _dpd(acc: Account) -> int:
    try:
        return int(Decimal(str(_lms(acc.lms, "RBIODDays"))))
    except InvalidOperation, ValueError, TypeError:
        return 0


def build(creditor: Creditor, as_of: date, accounts: Sequence[Account], codes: Codes) -> NeslFile:
    """The NeSL file's rows for the month-end `as_of`: the creditor row, then each account's rows in LOANNO order.
    An account number met twice is reported once (its first row)."""
    warnings: list[NeslWarning] = []
    seen: dict[str, Account] = {}
    for acc in accounts:
        loan = clean(_lms(acc.lms, "AccountNumber"))
        if not loan:
            warnings.append(
                NeslWarning(None, f"An LMS row of sanction {acc.sanction.reference} has no account number: left out.")
            )
        elif loan in seen:
            warnings.append(NeslWarning(loan, "The LMS gives this account twice: reported once."))
        else:
            seen[loan] = acc
    rows = [_creditor_row(creditor, as_of, len(seen))]
    warned: set[str] = set()
    for loan in sorted(seen):
        acc = seen[loan]
        s = acc.sanction
        first = s.reference not in warned  # sanction-level warnings once per sanction, not per account
        warned.add(s.reference)
        if first and not s.has_registered_office:
            warnings.append(NeslWarning(loan, f"Sanction {s.reference}: no Registered Office address (AS sheet): the "
                                          "debtor's address and PIN are left blank."))  # fmt: skip
        debt = s.debt_subtype
        debt_code = codes.label("nesl_debt_subtype", debt)
        if debt and not debt_code and first:
            warnings.append(NeslWarning(loan, f"Sanction {s.reference}: NeSL Debt subtype {debt!r} is not a NeSL code: "
                                          "written as it is."))  # fmt: skip
        if (
            first
            and s.borrower.legal_constitution
            and not codes.code("legal_constitution", s.borrower.legal_constitution)
        ):
            warnings.append(NeslWarning(loan, f"Sanction {s.reference}: legal constitution {s.borrower.legal_constitution} "
                                          "has no NeSL code: left blank."))  # fmt: skip
        rows.append(_debtor_row(loan, acc, codes))
        rows.extend(_guarantor_row(loan, g, codes) for g in s.guarantors)
        rows.append(_loan_row(loan, acc, debt_code or clean(debt)))
        for sec in s.securities:
            sec_code = codes.label("nesl_security_type", sec.security_type)
            if sec.security_type and not sec_code and first:
                warnings.append(NeslWarning(loan, f"Sanction {s.reference}: NeSL Security type {sec.security_type!r} is "
                                              "not a NeSL code: written as it is."))  # fmt: skip
            rows.append(_security_row(loan, sec, sec_code or clean(sec.security_type)))
        if _dpd(acc) > DEFAULT_DPD:
            rows.append(_default_row(loan, acc))
    return NeslFile(rows, warnings, len(seen))


# ---------------------------------------------------------------- from a validated snapshot (step 4e-1)
# The NeSL procedure's column -> the snapshot's account column (sources.master SELECTION NESL_COMMERCIAL and
# views/position.sql). The outstanding is current_balance (the net payoff amount), so an override of it reaches the file.
SNAPSHOT_COLUMNS: dict[str, str] = {
    "AccountNumber": "account_number", "sanctionrefno": "sanction_reference", "SanctionLimit": "sanctioned_amount",
    "NetPayoffAmount": "current_balance", "TotalOverDue": "amount_overdue", "RBIODDays": "days_past_due",
    "IsAccountClosed": "account_closed", "tenure": "repayment_tenure", "EMI": "emi_amount", "bu": "business_unit",
    "FundType": "fund_type", "AUM": "principal_outstanding", "TotalInterestDue": "interest_due",
    "BookedDelayedPaymentCharges": "charges_due", "security": "secured_status", "MaturityDateFormatted": "maturity_date",
    "assetclass": "nesl_asset_class", "SMACategory": "sma_category", "RepaymentFrequency": "repayment_frequency_text",
    "InterestRate": "rate_of_interest", "SanctionDateFormatted": "sanctioned_date",
    "DisbursementDateFormatted": "date_opened", "NatureOfCredit": "nature_of_credit", "ProductName": "product_name",
    "LendingArrangement": "lending_arrangement", "PhoneNo": "contact_phone", "Email": "contact_email",
    "IndustryType": "industry_category", "NPAMarkingDateFormatted": "npa_date",
    "LastRepaidAmount": "actual_payment_amount", "LastPaymentDateFormatted": "date_last_payment",
}  # fmt: skip
SECURITY_SOURCE = "NESL_SECURITY"


def _value(row: Any, entity: str, column: str, data: Any, account_key: str | None) -> Any:
    """A column of a snapshot row, unless validation dropped that field (REJECT_FIELD)."""
    if data.drops.field_dropped(entity, row.row_id, column, account_key):
        return None
    return getattr(row, column, None)


def from_snapshot(data: Any) -> list[Account]:
    """The accounts of a validated NeSL snapshot (bureau_core.data.SnapshotData) as the builder takes them: only
    ACCEPTED records, without the fields and rows validation dropped (REJECT_FIELD / REJECT_SEGMENT)."""
    out: list[Account] = []
    ids = data.children.get("party_identifier", {})
    addresses = data.children.get("party_address", {})
    guarantors = data.children.get("guarantor", {})
    securities = data.children.get("security", {})
    for account_key, party_key in data.accepted:
        a, p = data.accounts[account_key], data.parties[party_key]

        def acc(column: str, a: Any = a, k: str = account_key) -> Any:
            return _value(a, "account", column, data, k)

        def kept(entity: str, rows: Any, k: str = account_key) -> list[Any]:
            return [r for r in rows if not data.drops.segment_dropped(entity, r.row_id, k)]

        def first_id(*types: str, k: str = account_key, pk: str = party_key) -> str | None:
            rows = kept("party_identifier", ids.get(pk, []), k)
            for wanted in types:
                for r in rows:
                    number = _value(r, "party_identifier", "id_number", data, k)
                    if r.id_type == wanted and number and str(number).strip():
                        return str(number).strip()
            return None

        offices = [
            r for r in kept("party_address", addresses.get(party_key, [])) if r.address_category == "REGISTERED_OFFICE"
        ]
        office = min(offices, key=lambda r: (r.priority is None, r.priority or 0, r.row_id)) if offices else None
        borrower = Party(
            full_name=_value(p, "party", "full_name", data, account_key),
            legal_constitution=_value(p, "party", "legal_constitution", data, account_key),
            business_category=_value(p, "party", "business_category", data, account_key),
            incorporation_date=_value(p, "party", "incorporation_date", data, account_key),
            birth_date=_value(p, "party", "birth_date", data, account_key),
            pan=first_id("PAN"),
            cin=first_id("COMPANY_REGISTRATION", "CIN"),
            address_line_1=_value(office, "party_address", "address_line_1", data, account_key) if office else None,
            pin_code=_value(office, "party_address", "pin_code", data, account_key) if office else None,
        )

        def g_party(g: Any, k: str = account_key) -> Party:
            def v(c: str) -> Any:
                return _value(g, "guarantor", c, data, k)

            return Party(full_name=v("full_name"), business_category=v("business_category"),
                         incorporation_date=v("incorporation_date"), birth_date=v("birth_date"), pan=v("pan"),
                         cin=v("company_registration") or v("cin"), address_line_1=v("address_line_1"),
                         pin_code=v("pin_code"))  # fmt: skip

        def security(x: Any, k: str = account_key) -> Security:
            def v(c: str) -> Any:
                return _value(x, "security", c, data, k)

            return Security(charge_created_date=v("charge_created_date"), charge_type=v("charge_type"),
                            asset_type=v("asset_type"), security_type=v("security_type_text"),
                            security_category=v("security_category"), asset_id=v("asset_id"),
                            description=v("description"), security_value=v("security_value"),
                            valuation_date=v("valuation_date"), roc_charge_id=v("roc_charge_id"),
                            cersai_id=v("cersai_id"), remarks=v("remarks"))  # fmt: skip

        sanction = Sanction(
            reference=str(acc("sanction_reference") or ""),
            borrower=borrower,
            contact_person_name=acc("contact_person_name"),
            creditor_rm_email=acc("creditor_rm_email"),
            debt_subtype=acc("nesl_debt_subtype"),
            suit_date=acc("suit_date"),
            last_acknowledgement_date=acc("last_acknowledgement_date"),
            guarantors=[g_party(g) for g in kept("guarantor", guarantors.get(account_key, []))],
            securities=[
                security(x) for x in kept("security", securities.get(account_key, []))
                if x.security_source == SECURITY_SOURCE
            ],
            has_registered_office=office is not None,
        )  # fmt: skip
        out.append(Account({name: acc(column) for name, column in SNAPSHOT_COLUMNS.items()}, sanction))
    return out
