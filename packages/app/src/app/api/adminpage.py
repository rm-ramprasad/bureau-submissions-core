"""Admin page, part 1 (step 6): which bureaus are on per submission type, which reporting cycles new requests may
use. Routes on the API blueprint (/api/...). Every change needs a reason, is audited and makes a configuration
version. Switching something off affects new requests only: past requests and files are untouched.

Configuration versions, export and import are app.api.config; bureau profile details stay on the Bureaus page.
"""

from __future__ import annotations

from flask import jsonify

from app import audit
from app.api.auth import admin_only, current_user
from app.api.common import CYCLE_LABELS, _tenant_required, body, bp, fail, message, svc
from app.api.config import versioned
from app.configstore import settings as client_settings
from app.enums import ReportingCycle, SubmissionType

CYCLE_HELP = {
    ReportingCycle.WEEKLY_1: "as-of date the 9th",
    ReportingCycle.WEEKLY_2: "as-of date the 16th",
    ReportingCycle.WEEKLY_3: "as-of date the 23rd",
    ReportingCycle.MONTH_END: "as-of date the last day of the month",
    ReportingCycle.DAILY: "chosen by the user, any date",
    ReportingCycle.DATA_CORRECTION: "chosen by the user, any date",
    ReportingCycle.AD_HOC: "chosen by the user, any date",
    ReportingCycle.REJECTION_RESUBMISSION: "chosen by the user, any date",
}


def _reason() -> str:
    reason = (body().get("reason") or "").strip()
    if not reason:
        fail("Give a reason for the change (it is kept in the audit trail).")
    return reason[:500]


@bp.get("/admin/settings")
def admin_settings():
    """The bureau switches per type and the reporting cycles, for the Admin page (everyone may read them)."""
    from bureau_core.types import descriptor

    s = svc()
    tenant_id = _tenant_required("settings")
    profiles = s.bureaus.list(tenant_id, active_only=False)
    on = set(client_settings.enabled_cycles(s.engine, tenant_id))
    return jsonify(
        tenant_id=tenant_id,
        types=[{"value": str(t), "label": descriptor(t).label} for t in SubmissionType],
        bureaus=sorted({str(p.bureau_code) for p in profiles}),
        switches=[
            {
                "submission_type": str(p.submission_type),
                "bureau_code": str(p.bureau_code),
                "display_name": p.display_name,
                "is_active": p.is_active,
            }
            for p in profiles
        ],
        cycles=[
            {"value": c.value, "label": CYCLE_LABELS.get(c, c.value), "help": CYCLE_HELP[c], "enabled": c in on}
            for c in ReportingCycle
        ],
        data_sources=[
            {
                "submission_type": str(t),
                "label": descriptor(t).label,
                "source": client_settings.data_source(s.engine, tenant_id, str(t)),
            }
            for t in SubmissionType
        ],
        nesl_creditor=client_settings.nesl_creditor(s.engine, tenant_id),
        nesl_creditor_fields=[
            {"name": k, "label": label, "max": longest}
            for k, (label, longest) in client_settings.NESL_CREDITOR_FIELDS.items()
        ],
    )


@bp.post("/admin/bureaus/<submission_type>/<bureau_code>/active")
@admin_only
def switch_bureau(submission_type: str, bureau_code: str):
    """Switch one bureau on or off for one type: {active, reason}. Off: not offered when generating new files."""
    from dataclasses import replace

    from app.bureaus import BureauProfileNotFoundError

    s, b = svc(), body()
    tenant_id = _tenant_required("bureau switches")
    try:
        current = s.bureaus.get(tenant_id, bureau_code, submission_type)
    except BureauProfileNotFoundError, ValueError:
        fail(f"No bureau profile {bureau_code} / {submission_type}", 404)
    active = bool(b.get("active"))
    if active == current.is_active:
        return message("Nothing changed.")
    reason = _reason()
    s.bureaus.upsert(replace(current, is_active=active))
    target = f"{bureau_code}/{submission_type}"
    audit.record(
        s.engine, current_user(), "BUREAU_SWITCHED", tenant_id=tenant_id, target=target, reason=reason,
        before=current.is_active, after=active,
    )  # fmt: skip
    versioned(tenant_id, "BUREAU_SWITCHED", target, reason)
    state = "on" if active else "off (past files are kept)"
    return message(f"{current.display_name} for {submission_type.title()} is {state}. Applies to new files.")


@bp.post("/admin/cycles")
@admin_only
def save_cycles():
    """The reporting cycles new requests may use: {cycles: [codes], reason}. All of them = the default."""
    s, b = svc(), body()
    tenant_id = _tenant_required("reporting cycles")
    try:
        chosen = client_settings.check_cycles(b.get("cycles"))
    except ValueError as exc:
        fail(str(exc))
    before = [c.value for c in client_settings.enabled_cycles(s.engine, tenant_id)]
    if chosen == before:
        return message("Nothing changed.")
    reason = _reason()
    every = len(chosen) == len(ReportingCycle)
    client_settings.put(s.engine, tenant_id, "reporting_cycles", None if every else chosen, current_user())
    audit.record(
        s.engine, current_user(), "CYCLES_CHANGED", tenant_id=tenant_id, target="reporting_cycles", reason=reason,
        before=before, after=chosen,
    )  # fmt: skip
    versioned(tenant_id, "CYCLES_CHANGED", "reporting_cycles", reason)
    return message(f"Reporting cycles for new requests: {', '.join(chosen)}. Past requests are untouched.")


@bp.post("/admin/data-source/<submission_type>")
@admin_only
def save_data_source(submission_type: str):
    """Where validations of one type build their snapshot: {source: views | master, reason}. New validations only."""
    s, b = svc(), body()
    tenant_id = _tenant_required("data source")
    try:
        kind = str(SubmissionType(submission_type.upper()))
    except ValueError:
        fail(f"Unknown submission type {submission_type}", 404)
    source = b.get("source")
    if source not in client_settings.SOURCES:
        fail("source must be views or master")
    if source == "master" and not client_settings.on_customer_tables_possible(kind):
        fail(f"{kind.title()} cannot use the customer tables yet; it runs from the source views.")
    before = client_settings.data_source(s.engine, tenant_id, kind)
    if source == before:
        return message("Nothing changed.")
    reason = _reason()
    current = client_settings.get_all(s.engine, tenant_id).get("data_source") or {}
    chosen = client_settings.check_data_source({**current, kind: source})
    client_settings.put(s.engine, tenant_id, "data_source", chosen or None, current_user())
    audit.record(
        s.engine, current_user(), "DATA_SOURCE_CHANGED", tenant_id=tenant_id, target=kind, reason=reason,
        before=before, after=source,
    )  # fmt: skip
    versioned(tenant_id, "DATA_SOURCE_CHANGED", f"data_source/{kind}", reason)
    label = "customer tables + account position (new)" if source == "master" else "source views (as before)"
    return message(f"{kind.title()}: new validations build their snapshot from the {label}.")


@bp.post("/admin/nesl-creditor")
@admin_only
def save_nesl_creditor():
    """The NBFC as creditor in the NeSL Commercial file (owner 2026-12-06): {name, pan, gstin, billing_address, email,
    reason}. Applies to NeSL files made after the change."""
    s, b = svc(), body()
    tenant_id = _tenant_required("NeSL creditor")
    try:
        chosen = client_settings.check_nesl_creditor({k: b.get(k) for k in client_settings.NESL_CREDITOR_FIELDS})
    except ValueError as exc:
        fail(str(exc))
    before = client_settings.nesl_creditor(s.engine, tenant_id)
    if chosen == before:
        return message("Nothing changed.")
    reason = _reason()
    client_settings.put(s.engine, tenant_id, "nesl_creditor", chosen, current_user())
    audit.record(
        s.engine, current_user(), "NESL_CREDITOR_CHANGED", tenant_id=tenant_id, target="nesl_creditor", reason=reason,
        before=before, after=chosen,
    )  # fmt: skip
    versioned(tenant_id, "NESL_CREDITOR_CHANGED", "nesl_creditor", reason)
    return message("NeSL creditor details saved. They apply to NeSL files made from now on.")
