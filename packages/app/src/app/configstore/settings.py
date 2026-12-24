"""The client's own settings that have no table of their own (step 6, admin page): one row per NBFC and name in
automn.client_setting (migration 009), the value as JSON. Changed on the Admin page; each change is audited and makes
a configuration version (app.configstore.store). A missing row means the product default.

- reporting_cycles: the cycles offered for new requests (default: all). Hiding one affects new requests only; past
  requests and files are untouched.
- data_source: retired (ADR 0005, owner 2026-12-23). Every type with a customer-table model builds its snapshot from
  the customer tables + account position; there is no choice. A stored row is ignored; an old configuration export
  that still has the setting imports without it.
- modules (ADR 0005): the optional modules the NBFC switched on, e.g. ["LOS"] (default: none). A module also has
  to be in the release package (installed) before it can be switched on.
- nesl_creditor (owner 2026-12-06, NeSL step 3b): the NBFC as creditor in the NeSL Commercial file's header row:
  {"name", "pan", "gstin", "billing_address", "email"}. The PAN also names the file (<PAN>_<MMDDYYYY>_<nnn>.csv).
"""

from __future__ import annotations

import json
import re
from typing import Any

from sqlalchemy import Column, DateTime, Engine, String, Table, Text, delete, select, update

from app.enums import ReportingCycle
from canonical.db import metadata, utcnow

client_setting = Table(
    "client_setting",
    metadata,
    Column("tenant_id", String(30), primary_key=True),
    Column("name", String(50), primary_key=True),
    Column("value", Text, nullable=False),
    Column("updated_by", String(100), nullable=False),
    Column("updated_at", DateTime, nullable=False),
)

NAMES = ("reporting_cycles", "nesl_creditor", "modules")
RETIRED = ("data_source",)  # accepted in old configuration exports, ignored


def get_all(engine: Engine, tenant_id: str) -> dict[str, Any]:
    t = client_setting
    with engine.connect() as conn:
        rows = conn.execute(select(t.c.name, t.c.value).where(t.c.tenant_id == tenant_id)).all()
    return {r.name: json.loads(r.value) for r in rows if r.name in NAMES}


def put(engine: Engine, tenant_id: str, name: str, value: Any, user: str) -> None:
    """Store a setting; None removes it (back to the default)."""
    if name not in NAMES:
        raise ValueError(f"Unknown setting {name!r}")
    t = client_setting
    key = (t.c.tenant_id == tenant_id, t.c.name == name)
    with engine.begin() as conn:
        if value is None:
            conn.execute(delete(t).where(*key))
            return
        values = dict(value=json.dumps(value), updated_by=user[:100], updated_at=utcnow())
        if conn.execute(update(t).where(*key).values(**values)).rowcount == 0:
            conn.execute(t.insert().values(tenant_id=tenant_id, name=name, **values))


def enabled_cycles(engine: Engine, tenant_id: str | None) -> list[ReportingCycle]:
    """The cycles offered for new requests, in the product's order (all when not set, or with no NBFC chosen)."""
    chosen = get_all(engine, tenant_id).get("reporting_cycles") if tenant_id else None
    return [c for c in ReportingCycle if chosen is None or c.value in chosen]


def check_cycles(values: object) -> list[str]:
    """The codes, checked: known cycles, at least one. Raises ValueError with a message for the user."""
    if not isinstance(values, list) or not values:
        raise ValueError("Choose at least one reporting cycle.")
    known = {c.value for c in ReportingCycle}
    unknown = [v for v in values if v not in known]
    if unknown:
        raise ValueError(f"Unknown reporting cycle {', '.join(map(str, unknown))}")
    return [c.value for c in ReportingCycle if c.value in values]


# types built only from the customer tables (no views path): NeSL Commercial (owner 2026-12-06, step 4b)
ALWAYS_MASTER = frozenset({"NESL_COMMERCIAL"})


def data_source(engine: Engine, tenant_id: str | None, submission_type: str) -> str:
    """Where a validation of this type builds its snapshot: "master" (the customer tables + account position) for
    every type with a customer-table model (ADR 0005); "views" only for a type without one (MFI, AWS later)."""
    if str(submission_type).upper() in ALWAYS_MASTER:
        return "master"
    return "master" if on_customer_tables_possible(submission_type) else "views"


def on_customer_tables_possible(submission_type: str) -> bool:
    """True if the type has a customer-table model (sources.master.SELECTION; MFI: not yet, owner 2026-11-11)."""
    from sources.master import SELECTION

    return str(submission_type).upper() in SELECTION


# ---------------------------------------------------------------- NeSL creditor (owner 2026-12-06)
NESL_CREDITOR_FIELDS = {  # field -> (label, longest)
    "name": ("Creditor name", 200),
    "pan": ("PAN", 10),
    "gstin": ("GSTIN", 15),
    "billing_address": ("Billing address", 500),
    "email": ("E-mail", 100),
}
_PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
_GSTIN = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def check_nesl_creditor(value: object) -> dict[str, str]:
    """The creditor's details, checked and trimmed (PAN and GSTIN in capitals). Every field is needed. The NeSL file
    is comma-separated, so no field may hold a comma or a line break. Raises ValueError with a message for the user."""
    if not isinstance(value, dict):
        raise ValueError("nesl_creditor must hold name, pan, gstin, billing_address and email")
    unknown = set(value) - set(NESL_CREDITOR_FIELDS)
    if unknown:
        raise ValueError(f"Unknown NeSL creditor field(s): {', '.join(sorted(map(str, unknown)))}")
    out: dict[str, str] = {}
    for field, (label, longest) in NESL_CREDITOR_FIELDS.items():
        text = str(value.get(field) or "").strip()
        if field in ("pan", "gstin"):
            text = text.upper()
        if not text:
            raise ValueError(f"{label} is needed.")
        if len(text) > longest:
            raise ValueError(f"{label} is longer than {longest} characters.")
        if any(c in text for c in ",\r\n"):
            raise ValueError(f"{label} may not hold a comma or a line break (the NeSL file is comma-separated).")
        out[field] = text
    if not _PAN.match(out["pan"]):
        raise ValueError("PAN must be 10 characters: 5 letters, 4 digits, 1 letter (e.g. AAJCR6982L).")
    if not _GSTIN.match(out["gstin"]):
        raise ValueError("GSTIN must be 15 characters: state code, PAN, entity number, Z, check character.")
    if out["gstin"][2:12] != out["pan"]:
        raise ValueError("The GSTIN does not hold the PAN (its characters 3 to 12 are the PAN).")
    if not _EMAIL.match(out["email"]):
        raise ValueError("E-mail is not an e-mail address.")
    return out


def nesl_creditor(engine: Engine, tenant_id: str | None) -> dict[str, str] | None:
    """The NBFC's NeSL creditor details, or None when not set yet (a NeSL file cannot be made without them)."""
    value = get_all(engine, tenant_id).get("nesl_creditor") if tenant_id else None
    return value if isinstance(value, dict) else None


# ---------------------------------------------------------------- optional modules (ADR 0005)
def enabled_modules(engine: Engine, tenant_id: str) -> list[str]:
    """The modules this NBFC switched on (names, upper case); none when not set."""
    return list(get_all(engine, tenant_id).get("modules") or [])


def check_modules(values: object, known: set[str] | None = None) -> list[str]:
    """Module names, checked (upper case, no repeats; `known` = the installed ones when given)."""
    if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
        raise ValueError("modules must be a list of module names")
    names = sorted({v.strip().upper() for v in values})
    unknown = [n for n in names if known is not None and n not in known]
    if unknown:
        raise ValueError(f"Module(s) not in this release: {', '.join(unknown)}")
    return names
