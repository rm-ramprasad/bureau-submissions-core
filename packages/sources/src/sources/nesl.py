"""NeSL Commercial inputs from the canonical layer (owner 2026-12-06, step 4a): what bureau_core.formats.nesl arranges.

  - the month-end's loan accounts: automn.lms_cr_nesl_commercial (dbo.usp_GetNeSLSubmissionCR, fetched by
    canonical.lms_cr for the date; it includes the accounts closed in the month);
  - each account's sanction in the customer tables (by the Sanction Reference Number, letters and digits only), kept
    only when its Nesl Indicator is "Yes" (any case; blank or anything else = not reported, owner 2026-12-06);
  - the sanction's borrower (holder 0: PAN, Company Registration Number / CIN, the Registered Office address),
    guarantors (GS) and NeSL securities (NeSL_Security), in sheet order;
  - the NeSL Commercial translations (ref_code_translation, NESL_COMMERCIAL).
The creditor's details are the NBFC's Admin setting: the app passes them to the builder.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Engine, select, true

from bureau_core.formats.nesl import Account, Codes, NeslWarning, Party, Sanction, Security
from canonical.lms_cr import lms_cr_nesl_commercial
from canonical.master.apply import ref_key
from canonical.master.tables import (
    dm_sanction,
    dm_sanction_address,
    dm_sanction_guarantor,
    dm_sanction_identifier,
)
from canonical.schema import ref_code_translation
from sources.master import nesl_security_rows

SUBMISSION_TYPE = "NESL_COMMERCIAL"
REGISTERED_OFFICE = "REGISTERED_OFFICE"


@dataclass(frozen=True)
class NeslInputs:
    accounts: list[Account]
    codes: Codes
    warnings: list[NeslWarning]
    lms_rows: int  # the procedure's rows for the date (all sanctions)


def is_nesl(indicator: str | None) -> bool:
    return (indicator or "").strip().lower() == "yes"


def load_codes(engine: Engine) -> Codes:
    t = ref_code_translation.c
    codes: dict[str, dict[str, str]] = defaultdict(dict)
    labels: dict[str, dict[str, str]] = defaultdict(dict)
    with engine.connect() as conn:
        rows = conn.execute(
            select(t.code_list, t.code, t.output_code, t.label).where(
                t.submission_type == SUBMISSION_TYPE, t.is_active == true()
            )
        ).all()
    for r in rows:
        codes[r.code_list][r.code] = r.output_code
        if r.label and str(r.label).strip():
            labels[r.code_list][str(r.label).strip().upper()] = r.output_code
    return Codes(dict(codes), dict(labels))


def _by_sanction(engine: Engine, table: Any, ids: list[int], *where: Any) -> dict[int, list[Any]]:
    out: dict[int, list[Any]] = defaultdict(list)
    if not ids:
        return out
    order = [table.c.sanction_id, *([table.c.holder_seq] if "holder_seq" in table.c else []), table.c.seq]
    with engine.connect() as conn:
        for chunk in (ids[i : i + 1000] for i in range(0, len(ids), 1000)):
            q = select(table).where(table.c.sanction_id.in_(chunk), *where).order_by(*order)
            for r in conn.execute(q):
                out[r.sanction_id].append(r)
    return out


def _first(rows: Iterable[Any], *id_types: str) -> str | None:
    for wanted in id_types:
        for r in rows:
            if r.id_type == wanted and r.id_number and str(r.id_number).strip():
                return str(r.id_number).strip()
    return None


def _registered_office(rows: Iterable[Any]) -> Any | None:
    offices = [r for r in rows if r.address_category == REGISTERED_OFFICE]
    return min(offices, key=lambda r: (r.priority is None, r.priority or 0, r.seq)) if offices else None


def _sanctions(engine: Engine, tenant_id: str, keys: set[str]) -> dict[str, Sanction]:
    """The NeSL sanctions among `keys` (ref keys), by key."""
    s = dm_sanction.c
    found: dict[int, Any] = {}
    with engine.connect() as conn:
        for chunk in (sorted(keys)[i : i + 1000] for i in range(0, len(keys), 1000)):
            q = select(dm_sanction).where(
                s.tenant_id == tenant_id, s.sanction_ref_key.in_(chunk), s.is_active == true()
            )
            for r in conn.execute(q):
                if is_nesl(r.nesl_indicator):
                    found[r.sanction_id] = r
    ids = sorted(found)
    holder0 = (dm_sanction_identifier.c.holder_seq == 0,)
    identifiers = _by_sanction(engine, dm_sanction_identifier, ids, *holder0)
    addresses = _by_sanction(engine, dm_sanction_address, ids, dm_sanction_address.c.holder_seq == 0)
    guarantors = _by_sanction(engine, dm_sanction_guarantor, ids)
    securities = _by_sanction(engine, nesl_security_rows(), ids)  # LOS rows first (#237)
    out: dict[str, Sanction] = {}
    for sid, r in found.items():
        office = _registered_office(addresses[sid])
        borrower = Party(
            full_name=r.full_name,
            legal_constitution=r.legal_constitution,
            business_category=r.business_category,
            incorporation_date=r.incorporation_date,
            birth_date=r.birth_date,
            pan=_first(identifiers[sid], "PAN"),
            cin=_first(identifiers[sid], "COMPANY_REGISTRATION", "CIN"),
            address_line_1=office.address_line_1 if office is not None else None,
            pin_code=office.pin_code if office is not None else None,
        )
        out[r.sanction_ref_key] = Sanction(
            reference=r.sanction_reference_number,
            borrower=borrower,
            contact_person_name=r.contact_person_name,
            creditor_rm_email=r.creditor_rm_email,
            debt_subtype=r.nesl_debt_subtype,
            suit_date=r.suit_date,
            last_acknowledgement_date=r.last_acknowledgement_date,
            guarantors=[
                Party(
                    full_name=g.full_name,
                    business_category=g.business_category,
                    incorporation_date=g.incorporation_date,
                    birth_date=g.birth_date,
                    pan=g.pan,
                    cin=g.company_registration or g.cin,
                    address_line_1=g.address_line_1,
                    pin_code=g.pin_code,
                )
                for g in guarantors[sid]
            ],
            securities=[
                Security(
                    charge_created_date=x.charge_created_date,
                    charge_type=x.charge_type,
                    asset_type=x.asset_type,
                    security_type=x.security_type,
                    security_category=x.security_category,
                    asset_id=x.asset_id,
                    description=x.description,
                    security_value=x.security_value,
                    valuation_date=x.valuation_date,
                    roc_charge_id=x.roc_charge_id,
                    cersai_id=x.cersai_id,
                    remarks=x.remarks,
                )
                for x in securities[sid]
            ],
            has_registered_office=office is not None,
        )
    return out


def lms_rows(engine: Engine, as_of: date) -> list[Mapping[str, Any]]:
    t = lms_cr_nesl_commercial
    with engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(select(t).where(t.c.TransactionDate == as_of))]


def load_inputs(source_engine: Engine, app_engine: Engine, tenant_id: str, as_of: date) -> NeslInputs:
    """The month-end's NeSL accounts with their sanctions, and the NeSL codes. Accounts whose sanction is not in the
    customer tables are left out with a warning; sanctions not marked NeSL are left out silently."""
    rows = lms_rows(source_engine, as_of)
    keys = {ref_key(str(r.get("sanctionrefno") or "")) for r in rows} - {""}
    sanctions = _sanctions(app_engine, tenant_id, keys)
    known = _known_keys(app_engine, tenant_id, keys)
    warnings: list[NeslWarning] = []
    accounts: list[Account] = []
    for r in rows:
        key = ref_key(str(r.get("sanctionrefno") or ""))
        if key in sanctions:
            accounts.append(Account(r, sanctions[key]))
        elif key not in known:
            account = str(r.get("AccountNumber") or "").strip() or None
            warnings.append(
                NeslWarning(
                    account,
                    f"Sanction {r.get('sanctionrefno') or '(none)'} is not in the customer tables "
                    "(not uploaded): left out.",
                )
            )
    return NeslInputs(accounts, load_codes(app_engine), warnings, len(rows))


def _known_keys(engine: Engine, tenant_id: str, keys: set[str]) -> set[str]:
    s = dm_sanction.c
    out: set[str] = set()
    with engine.connect() as conn:
        for chunk in (sorted(keys)[i : i + 1000] for i in range(0, len(keys), 1000)):
            q = select(s.sanction_ref_key).where(s.tenant_id == tenant_id, s.sanction_ref_key.in_(chunk))
            out.update(conn.execute(q).scalars())
    return out
