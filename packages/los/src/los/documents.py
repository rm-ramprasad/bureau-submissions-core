"""Document data (LOS L3-1): the placeholders a Word template may use, and their values for one approved sanction.

Templates use `{{ name }}` for a value and, for a repeating table row, `{%tr for g in guarantors %} ... {{ g.name }}
... {%tr endfor %}` (owner 2026-12-25). PLACEHOLDERS and LISTS are the whole list: a template naming anything else is
refused when it is uploaded (L3-3). Values are text, ready to print: amounts in Indian digit grouping, dates as
dd-mm-yyyy, code values as their labels; empty fields are empty text, never "None".

Worked out here, not stored (ADR 0006): amounts in lakhs and in words, the fee total, each guarantor's age at the
execution date, "Presently <role> of <borrower>", and the APR (provisional method, ADR 0006; the value used is kept
with each generated document).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import Connection, select, true

from canonical.master.tables import (
    SECURITY_SOURCE_LOS,
    dm_sanction,
    dm_sanction_address,
    dm_sanction_condition,
    dm_sanction_existing_facility,
    dm_sanction_fee,
    dm_sanction_guarantor,
    dm_sanction_identifier,
    dm_sanction_nesl_security,
    dm_sanction_security,
    dm_sanction_terms,
)
from canonical.schema import ref_code_translation

SUBMISSION_TYPE = "COMMERCIAL"
GST_RATE = Decimal("0.18")  # added to a fee marked gst_extra when it counts towards the APR
PERIODS_PER_YEAR = {"MONTHLY": 12, "QUARTERLY": 4, "HALF_YEARLY": 2, "YEARLY": 1, "WEEKLY": 52, "FORTNIGHTLY": 26,
                    "DAILY": 365}  # fmt: skip
REGISTERED = "REGISTERED_OFFICE"
# fee_<key>: the fee whose name holds one of the words (rarfincare's Key Fact Statement rows), until fee codes exist
FEES = {
    "processing": ("Processing", ("PROCESSING",)),
    "insurance": ("Insurance", ("INSURANCE",)),
    "valuation": ("Valuation", ("VALUATION",)),
    "legal": ("Legal verification", ("LEGAL",)),
    "cersai": ("CERSAI", ("CERSAI",)),
    "credit_bureau": ("Credit bureau", ("BUREAU", "CIBIL")),
    "account_monitoring": ("Account monitoring", ("MONITORING",)),
    "travel": ("Travelling and client visit", ("TRAVEL",)),
    "stamp_duty": ("Stamp duty", ("STAMP",)),
}
NOT_APPLICABLE = "NA"


@dataclass(frozen=True)
class Placeholder:
    name: str
    label: str  # what it holds, for the placeholder list on the Admin page


def _p(*pairs: tuple[str, str]) -> tuple[Placeholder, ...]:
    return tuple(Placeholder(n, label) for n, label in pairs)


PLACEHOLDERS = _p(
    ("sanction_reference_number", "Sanction letter / reference number"),
    ("borrower_name", "Borrower's name"),
    ("borrower_constitution", "Borrower's legal constitution"),
    ("borrower_pan", "Borrower's PAN"),
    ("borrower_cin", "Borrower's CIN"),
    ("registered_address", "Registered office address (one line)"),
    ("business_address", "Business / administrative office address: the first address that is not the registered one"),
    ("contact_person_name", "Kind attention: name"),
    ("contact_person_designation", "Kind attention: designation"),
    ("authorised_signatory_name", "Borrower's authorised signatory"),
    ("authorised_signatory_designation", "Authorised signatory's designation"),
    ("sanction_date", "Sanction date"),
    ("loan_type", "Loan type"),
    ("facility_name", "Facility"),
    ("loan_purpose", "Purpose of the loan"),
    ("sanctioned_amount", "Sanctioned amount in rupees (15,00,000)"),
    ("sanctioned_amount_lakhs", "Sanctioned amount in lakhs (15.00)"),
    ("sanctioned_amount_words", "Sanctioned amount in words (Fifteen Lakh Only)"),
    ("interest_rate", "Interest rate, % a year"),
    ("interest_type", "Interest type"),
    ("tenor_months", "Tenor in months"),
    ("repayment_frequency", "Repayment frequency"),
    ("repayment_terms", "Repayment terms"),
    ("emi_count", "Number of EMIs"),
    ("emi_amount", "EMI amount in rupees"),
    ("emi_amount_words", "EMI amount in words"),
    ("repayment_commencement", "Commencement of repayment"),
    ("apr", "Annual percentage rate (APR), % (calculated)"),
    ("disbursal_schedule", "Disbursal schedule"),
    ("prepayment_charges", "Prepayment charges"),
    ("delayed_payment_charges", "Delayed payment and additional finance charges"),
    ("travel_visit_charges", "Travelling and client visit charges"),
    ("overdue_interest", "Overdue interest"),
    ("place_of_execution", "Place of execution"),
    ("jurisdiction", "Jurisdiction (court city)"),
    ("agreement_date", "Loan agreement date"),
    ("execution_date", "Execution date"),
    ("total_fees", "Total of the fees in rupees"),
    *((f"fee_{key}", f"{name} fee: amount (percent) plus GST, or NA") for key, (name, _) in FEES.items()),
    *((f"fee_{key}_amount", f"{name} fee: amount in rupees, or NA") for key, (name, _) in FEES.items()),
    *((f"fee_{key}_percent", f"{name} fee: percent (2.00), or NA") for key, (name, _) in FEES.items()),
    ("primary_security", "Primary security: the descriptions, one after another"),
    ("collateral_security", "Collateral security: the descriptions, one after another"),
    ("hypothecated_assets", "Hypothecated assets: the descriptions, one after another"),
    ("corporate_guarantors", "Corporate guarantors' names, one after another (NA when none)"),
    ("personal_guarantors", "Personal guarantors' names, one after another (NA when none)"),
    ("total_fees_words", "Total of the fees in words"),
    ("today", "Date the document is made"),
)

GUARANTOR = _p(
    ("number", "1, 2, 3 ..."),
    ("name", "Name"),
    ("kind", "Personal or Corporate"),
    ("presently", "Presently <Personal Guarantor> of <borrower>"),
    ("address", "Address (one line)"),
    ("pan", "PAN"),
    ("cin", "CIN"),
    ("phone", "Mobile or telephone"),
    ("email", "Email"),
    ("relative_type", "S/o, D/o, W/o or C/o"),
    ("relative_name", "Relative's name"),
    ("age", "Age in years at execution"),
    ("designation", "Designation"),
    ("constitution", "Legal constitution (corporate guarantor)"),
    ("relationship", "Relationship with the borrower"),
    ("guarantee_amount", "Guarantee amount (empty: the loan amount)"),
    ("guarantee_amount_words", "Guarantee amount in words"),
    ("board_resolution_date", "Board resolution date"),
    ("fax", "Fax"),
)
# One guarantor, for a document made per guarantor (a guarantee deed): {{ guarantor.name }}. Chosen when the
# document is made; the first guarantor otherwise.
OBJECTS: dict[str, tuple[Placeholder, ...]] = {"guarantor": GUARANTOR}
LISTS: dict[str, tuple[Placeholder, ...]] = {
    "guarantors": GUARANTOR,
    "fees": _p(
        ("number", "1, 2, 3 ..."),
        ("name", "Fee"),
        ("amount", "Amount in rupees"),
        ("percent", "Percent"),
        ("basis", "Basis"),
        ("frequency", "Frequency"),
        ("payable_to", "Payable to"),
        ("gst", "'plus GST' or empty"),
    ),
    "existing_facilities": _p(
        ("number", "1, 2, 3 ..."),
        ("name", "Facility"),
        ("limit", "Limit in rupees"),
        ("outstanding", "Outstanding in rupees"),
        ("as_of_date", "Outstanding as on"),
        ("limit_lakhs", "Limit in lakhs"),
        ("outstanding_lakhs", "Outstanding in lakhs"),
    ),
    "conditions": _p(("number", "1, 2, 3 ..."), ("kind", "Kind"), ("text", "Condition"), ("due_date", "Due date")),
    "primary_securities": _p(("number", "1, 2, 3 ..."), ("description", "Description"), ("value", "Value in rupees")),
    "collateral_securities": _p(
        ("number", "1, 2, 3 ..."), ("description", "Description"), ("value", "Value in rupees")
    ),
    "assets": _p(
        ("number", "1, 2, 3 ..."),
        ("description", "Description"),
        ("type", "Asset type"),
        ("identification", "Serial / registration number"),
        ("location", "Location"),
        ("value", "Value in rupees"),
    ),
}


# ------------------------------------------------------------------------------------------------ formatting
def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def indian(amount: Any) -> str:
    """15,00,000 (Indian digit grouping; paise only when there are some: 15,00,000.50); empty for no value."""
    if amount is None or amount == "":
        return ""
    d = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign, whole, frac = ("-" if d < 0 else ""), *f"{abs(d):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups: list[str] = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return f"{sign}{','.join([*groups, tail])}{'' if frac == '00' else '.' + frac}"


def lakhs(amount: Any) -> str:
    if amount is None or amount == "":
        return ""
    return f"{(Decimal(str(amount)) / Decimal(100000)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"


_ONES = ("", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
         "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen")  # fmt: skip
_TENS = ("", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety")


def _below_100(n: int) -> str:
    return _ONES[n] if n < 20 else f"{_TENS[n // 10]} {_ONES[n % 10]}".strip()


def _below_1000(n: int) -> str:
    hundreds, rest = divmod(n, 100)
    return " ".join(p for p in (f"{_ONES[hundreds]} Hundred" if hundreds else "", _below_100(rest)) if p)


def number_words(n: int) -> str:
    """Indian numbering: 1,50,00,000 -> One Crore Fifty Lakh."""
    if n == 0:
        return "Zero"
    parts = []
    crore, n = divmod(n, 10_000_000)
    if crore:
        parts.append(f"{number_words(crore)} Crore")
    for size, name in ((100_000, "Lakh"), (1000, "Thousand")):
        count, n = divmod(n, size)
        if count:
            parts.append(f"{_below_100(count)} {name}")
    if n:
        parts.append(_below_1000(n))
    return " ".join(parts)


def amount_words(amount: Any) -> str:
    """Fifteen Lakh Five Hundred and Paise Fifty Only (the templates write "Rupees" before it); empty for no value."""
    if amount is None or amount == "":
        return ""
    d = Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    rupees, paise = int(d), int((d - int(d)) * 100)
    return f"{number_words(rupees)}{f' and Paise {number_words(paise)}' if paise else ''} Only"


def percent(v: Any) -> str:
    """2.0000 -> 2.00."""
    if v is None or v == "":
        return ""
    return f"{Decimal(str(v)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)}"


def day(v: Any) -> str:
    return v.strftime("%d-%m-%Y") if isinstance(v, date) else _text(v)


def age(birth: Any, on: date) -> str:
    if not isinstance(birth, date):
        return ""
    return str(on.year - birth.year - ((on.month, on.day) < (birth.month, birth.day)))


def apr(amount: Any, upfront: Decimal, emi_count: Any, emi_amount: Any, frequency: Any) -> Decimal | None:
    """ADR 0006 (provisional): the annualised rate at which the EMIs repay the net amount (amount less the upfront
    fees counted towards the APR): (1 + periodic rate) ** periods a year - 1, in %, 2 places. None when the terms do
    not allow it (no amount, EMIs or frequency, or EMIs that do not repay the net amount)."""
    periods = PERIODS_PER_YEAR.get(_text(frequency).upper())
    if not periods or amount is None or not emi_count or emi_amount is None:
        return None
    net, n, emi = float(Decimal(str(amount)) - upfront), int(emi_count), float(emi_amount)
    if net <= 0 or emi * n <= net:
        return None

    def present(rate: float) -> float:
        return emi * (1 - (1 + rate) ** -n) / rate

    low, high = 1e-9, 1.0
    for _ in range(200):  # the present value falls as the rate rises: bisect
        mid = (low + high) / 2
        low, high = (mid, high) if present(mid) > net else (low, mid)
    yearly = ((1 + (low + high) / 2) ** periods - 1) * 100
    return Decimal(str(yearly)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _fee_amount(f: dict[str, Any], amount: Any) -> Decimal | None:
    """A fee in rupees: its amount, or its percent of the sanctioned amount."""
    if f.get("amount") is not None:
        return Decimal(str(f["amount"]))
    if f.get("fee_percent") is not None and amount is not None:
        return (Decimal(str(amount)) * Decimal(str(f["fee_percent"])) / 100).quantize(Decimal("0.01"))
    return None


def _upfront(fees: list[dict[str, Any]], amount: Any) -> Decimal:
    """The fees counted towards the APR, with GST where it is extra."""
    return sum((a * (1 + GST_RATE if f.get("gst_extra") else 1) for f in fees
                if f.get("include_in_apr") and (a := _fee_amount(f, amount)) is not None), Decimal(0))  # fmt: skip


def apr_missing(amount: Any, emi_count: Any, emi_amount: Any, frequency: Any) -> str | None:
    """Why the APR cannot be worked out, in plain words; None when it can be tried."""
    gaps = [name for name, v in (("sanctioned amount", amount), ("number of EMIs", emi_count),
                                 ("EMI amount", emi_amount)) if v in (None, "", 0)]  # fmt: skip
    if not PERIODS_PER_YEAR.get(_text(frequency).upper()):
        gaps.append("repayment frequency")
    return f"Needs the {', '.join(gaps)}." if gaps else None


def sanction_apr(conn: Connection, sanction_id: int) -> list[dict[str, Any]]:
    """The APR of each terms row, as documents work it out (the first row is the one documents use), for the
    Sanctions page: [{seq, apr, reason}], reason saying what is missing when apr is None."""
    s = conn.execute(select(dm_sanction.c.payment_frequency).where(dm_sanction.c.sanction_id == sanction_id)).first()
    frequency = s.payment_frequency if s else None
    fees = _rows(conn, dm_sanction_fee, sanction_id)
    out = []
    for t in _rows(conn, dm_sanction_terms, sanction_id):
        amount, count, emi = t.get("sanctioned_amount"), t.get("emi_count"), t.get("emi_amount")
        reason = apr_missing(amount, count, emi, frequency)
        rate = None if reason else apr(amount, _upfront(fees, amount), count, emi, frequency)
        if rate is None and not reason:
            reason = "The EMIs do not repay more than the amount paid out."
        out.append({"seq": t.get("seq"), "apr": None if rate is None else str(rate), "reason": reason})
    return out


# ------------------------------------------------------------------------------------------------ the data
ACRONYMS = {"LLP", "HUF", "SHG", "AOP", "NA"}


def _title(label: str) -> str:
    """PRIVATE LIMITED -> Private Limited; acronyms stay (LLP, HUF)."""
    return " ".join(w if w in ACRONYMS else w.capitalize() for w in label.split())


class _Labels:
    def __init__(self, conn: Connection) -> None:
        t = ref_code_translation.c
        rows = conn.execute(select(t.code_list, t.code, t.label).where(t.submission_type == SUBMISSION_TYPE,
                                                                        t.is_active == true()))  # fmt: skip
        self.labels = {(r.code_list, str(r.code)): str(r.label) for r in rows if r.label}

    def __call__(self, code_list: str, code: Any) -> str:
        """The code's label in title case (PRIVATE LIMITED -> Private Limited); the value as written otherwise."""
        if code is None or code == "":
            return ""
        label = self.labels.get((code_list, str(code)))
        return _title(label) if label else _text(code)


def _rows(conn: Connection, table: Any, sanction_id: int, *where: Any) -> list[dict[str, Any]]:
    q = select(table).where(table.c.sanction_id == sanction_id, *where).order_by(table.c.seq)
    return [dict(r) for r in conn.execute(q).mappings()]


def _address(r: dict[str, Any] | None, label: _Labels) -> str:
    if not r:
        return ""
    parts = [r.get(f"address_line_{i}") for i in range(1, 6)]
    parts += [r.get("city"), r.get("district"), label("state_code", r.get("state_code")), r.get("pin_code")]
    seen: list[str] = []
    for p in (_text(x) for x in parts):
        if p and p not in seen:
            seen.append(p)
    return ", ".join(seen)


def document_data(conn: Connection, sanction_id: int, *, today: date | None = None,
                  guarantor_number: int | None = None) -> dict[str, Any]:  # fmt: skip
    """Every placeholder's value for one sanction (the caller checks it is approved). guarantor_number: which
    guarantor `guarantor` is (1, 2 ...); the first when not given."""
    today = today or date.today()
    s = dict(conn.execute(select(dm_sanction).where(dm_sanction.c.sanction_id == sanction_id)).mappings().one())
    label = _Labels(conn)
    terms = (_rows(conn, dm_sanction_terms, sanction_id) or [{}])[0]
    borrower = dm_sanction_address.c.holder_seq == 0
    addresses = _rows(conn, dm_sanction_address, sanction_id, borrower)
    registered = next((a for a in addresses if a.get("address_category") == REGISTERED), None)
    business = next((a for a in addresses if a is not registered), None)
    ids = {r["id_type"]: r["id_number"] for r in reversed(_rows(conn, dm_sanction_identifier, sanction_id,
                                                                dm_sanction_identifier.c.holder_seq == 0))}  # fmt: skip
    fees = _rows(conn, dm_sanction_fee, sanction_id)
    amount = terms.get("sanctioned_amount")

    def fee_amount(f: dict[str, Any]) -> Decimal | None:
        return _fee_amount(f, amount)

    total = sum((a for f in fees if (a := fee_amount(f)) is not None), Decimal(0))
    rate = apr(
        amount, _upfront(fees, amount), terms.get("emi_count"), terms.get("emi_amount"), s.get("payment_frequency")
    )
    signed = terms.get("execution_date")
    execution: date = signed if isinstance(signed, date) else today
    borrower_name = _text(s.get("full_name"))

    def guarantor(n: int, g: dict[str, Any]) -> dict[str, str]:
        entity = "ENTITY" in _text(g.get("related_type")).upper()
        kind = "Corporate" if entity else "Personal"
        return {
            "number": str(n), "name": _text(g.get("full_name")), "kind": kind,
            "presently": f"Presently {kind} Guarantor of {borrower_name}", "address": _address(g, label),
            "pan": _text(g.get("pan")), "cin": _text(g.get("cin")), "phone": _text(g.get("mobile") or g.get("telephone")),
            "email": _text(g.get("email")), "relative_type": _text(g.get("relative_type")),
            "relative_name": _text(g.get("relative_name")), "age": age(g.get("birth_date"), execution),
            "designation": _text(g.get("designation")),
            "constitution": label("legal_constitution", g.get("legal_constitution")),
            "relationship": _text(g.get("relationship_to_borrower")),
            "guarantee_amount": indian(g.get("guarantee_amount") if g.get("guarantee_amount") is not None else amount),
            "guarantee_amount_words": amount_words(g.get("guarantee_amount") if g.get("guarantee_amount") is not None
                                                   else amount),
            "board_resolution_date": day(g.get("board_resolution_date")),
            "fax": _text(g.get("fax")),
        }  # fmt: skip

    securities = _rows(conn, dm_sanction_security, sanction_id)
    # Owner 2026-12-25 (#239): the LOS keeps one security list; its rows are also the assets. A sanction only uploads
    # wrote keeps its assets in the NeSL_Security rows until the maker copies them into the list.
    los_rows = [r for r in securities if r.get("security_source") == SECURITY_SOURCE_LOS]
    asset_rows = los_rows or _rows(conn, dm_sanction_nesl_security, sanction_id)

    def security(n: int, r: dict[str, Any]) -> dict[str, str]:
        text = r.get("document_description") or r.get("description") or r.get("security_type_text")
        return {"number": str(n), "description": _text(text), "value": indian(r.get("security_value"))}

    def fee_of(key: str) -> dict[str, Any] | None:
        words = FEES[key][1]
        return next((f for f in fees if any(w in _text(f.get("fee_code")).upper() for w in words)), None)

    def fee_part(key: str, part: str) -> str:
        f = fee_of(key)
        value = (indian(fee_amount(f)) if part == "amount" else percent(f.get("fee_percent"))) if f else ""
        return value or NOT_APPLICABLE

    def fee_text(key: str) -> str:
        f = fee_of(key)
        if f is None:
            return NOT_APPLICABLE
        a, pct = fee_amount(f), f.get("fee_percent")
        parts = [f"Rs. {indian(a)}" if a is not None else "", f"({percent(pct)}%)" if pct is not None else "",
                 "plus GST" if f.get("gst_extra") else ""]  # fmt: skip
        return " ".join(p for p in parts if p) or NOT_APPLICABLE

    def joined(rows: list[dict[str, str]]) -> str:
        return "; ".join(r["description"] for r in rows if r["description"])

    primary = [r for r in securities if _text(r.get("security_classification")).startswith("PRIMARY")]
    collateral = [r for r in securities if _text(r.get("security_classification")).startswith("COLLATERAL")]
    guarantors = [guarantor(n, g) for n, g in enumerate(_rows(conn, dm_sanction_guarantor, sanction_id), 1)]
    assets = [{"number": str(n), "description": _text(r.get("description")),
               "type": label("asset_type", r.get("asset_type")), "identification": _text(r.get("asset_id")),
               "location": _text(r.get("location")), "value": indian(r.get("security_value"))}
              for n, r in enumerate(asset_rows, 1)]  # fmt: skip
    primary_rows = [security(n, r) for n, r in enumerate(primary, 1)]
    collateral_rows = [security(n, r) for n, r in enumerate(collateral, 1)]
    chosen = next(
        (g for g in guarantors if g["number"] == str(guarantor_number)), guarantors[0] if guarantors else None
    )
    return {
        "sanction_reference_number": _text(s.get("sanction_reference_number")),
        "borrower_name": borrower_name,
        "borrower_constitution": label("legal_constitution", s.get("legal_constitution")),
        "borrower_pan": _text(ids.get("PAN")),
        "borrower_cin": _text(ids.get("CIN")),
        "registered_address": _address(registered, label),
        "business_address": _address(business, label),
        "contact_person_name": _text(s.get("contact_person_name")),
        "contact_person_designation": _text(s.get("contact_person_designation")),
        "authorised_signatory_name": _text(s.get("authorised_signatory_name")),
        "authorised_signatory_designation": _text(s.get("authorised_signatory_designation")),
        "sanction_date": day(terms.get("sanction_date")),
        "loan_type": _text(terms.get("loan_type")),
        "facility_name": _text(terms.get("facility_name")),
        "loan_purpose": _text(terms.get("loan_purpose")),
        "sanctioned_amount": indian(amount),
        "sanctioned_amount_lakhs": lakhs(amount),
        "sanctioned_amount_words": amount_words(amount),
        "interest_rate": percent(terms.get("interest_rate")),
        "interest_type": _text(terms.get("interest_type")),
        "tenor_months": _text(terms.get("tenor_months")),
        "repayment_frequency": label("payment_frequency", s.get("payment_frequency")),
        "repayment_terms": _text(terms.get("repayment_terms")),
        "emi_count": _text(terms.get("emi_count")),
        "emi_amount": indian(terms.get("emi_amount")),
        "emi_amount_words": amount_words(terms.get("emi_amount")),
        "repayment_commencement": _text(terms.get("repayment_commencement")),
        "apr": "" if rate is None else str(rate),
        "disbursal_schedule": _text(terms.get("disbursal_schedule")),
        "prepayment_charges": _text(terms.get("prepayment_charges")),
        "delayed_payment_charges": _text(terms.get("delayed_payment_charges")),
        "travel_visit_charges": _text(terms.get("travel_visit_charges")),
        "overdue_interest": _text(terms.get("overdue_interest")),
        "place_of_execution": _text(terms.get("place_of_execution")),
        "jurisdiction": _text(terms.get("jurisdiction")),
        "agreement_date": day(terms.get("agreement_date")),
        "execution_date": day(terms.get("execution_date")),
        "total_fees": indian(total) if fees else "",
        "total_fees_words": amount_words(total) if fees else "",
        "today": day(today),
        **{f"fee_{key}": fee_text(key) for key in FEES},
        **{f"fee_{key}_{part}": fee_part(key, part) for key in FEES for part in ("amount", "percent")},
        "personal_guarantors": "; ".join(g["name"] for g in guarantors if g["kind"] == "Personal") or NOT_APPLICABLE,
        "primary_security": joined(primary_rows),
        "collateral_security": joined(collateral_rows),
        "hypothecated_assets": joined(assets),
        "corporate_guarantors": "; ".join(g["name"] for g in guarantors if g["kind"] == "Corporate") or NOT_APPLICABLE,
        "guarantor": chosen or {p.name: "" for p in GUARANTOR},
        "guarantors": guarantors,
        "fees": [{"number": str(n), "name": _text(f.get("fee_code")), "amount": indian(fee_amount(f)),
                  "percent": percent(f.get("fee_percent")), "basis": _text(f.get("basis")),
                  "frequency": _text(f.get("frequency")), "payable_to": _text(f.get("payable_to")),
                  "gst": "plus GST" if f.get("gst_extra") else ""} for n, f in enumerate(fees, 1)],
        "existing_facilities": [{"number": str(n), "name": _text(r.get("facility_name")),
                                 "limit": indian(r.get("limit_amount")), "outstanding": indian(r.get("outstanding_amount")),
                                 "as_of_date": day(r.get("as_of_date")), "limit_lakhs": lakhs(r.get("limit_amount")),
                                 "outstanding_lakhs": lakhs(r.get("outstanding_amount"))}
                                for n, r in enumerate(_rows(conn, dm_sanction_existing_facility, sanction_id), 1)],
        "conditions": [{"number": str(n), "kind": _text(r.get("kind")), "text": _text(r.get("condition_text")),
                        "due_date": day(r.get("due_date"))}
                       for n, r in enumerate(_rows(conn, dm_sanction_condition, sanction_id), 1)],
        "primary_securities": primary_rows,
        "collateral_securities": collateral_rows,
        "assets": assets,
    }  # fmt: skip


def catalogue() -> dict[str, Any]:
    """The placeholder list as the Admin page shows it."""
    return {"values": [p.__dict__ for p in PLACEHOLDERS],
            "objects": {name: [p.__dict__ for p in items] for name, items in OBJECTS.items()},
            "lists": {name: [p.__dict__ for p in items] for name, items in LISTS.items()}}  # fmt: skip
