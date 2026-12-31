"""Admin: bureau profiles; the audit trail. Routes on the API blueprint (/api/...)."""

from __future__ import annotations

import re

from flask import jsonify, request

from app import audit
from app.api.auth import admin_only, current_user
from app.api.common import (
    _tenant_required,
    body,
    bp,
    fail,
    last_month_end,
    message,
    selected_tenant,
    svc,
)
from app.api.config import versioned
from app.api.modules import enabled_for_request
from app.enums import (
    ReportingCycle,
)
from app.users import CREDIT_ROLES, SUBMISSIONS_ROLES, UserError, UserRepository
from bureau_core.enums import BureauCode
from bureau_core.types import descriptor
from canonical.db import utcnow

# ---------------------------------------------------------------- audit
# ---------------------------------------------------------------- bureau profiles (admin)
CREDITOR_FIELDS = ("creditor_name", "gstin", "billing_address", "contact_email")  # NeSL profile (migration 033)
PLACEHOLDER_MEMBER = re.compile(r"^(EXP|CIB|CRF|EQF)C?\d{6,7}$|^NESL\d{6}$")  # the seed's dummy member IDs
FILE_NAME_FORBIDDEN = re.compile(r'[\\/:*?"<>|]')  # outside the {placeholders}


def _profile_json(p) -> dict:
    from bureau_core.bureau import InvalidFileNamePatternError

    try:
        example = p.file_name(utcnow(), last_month_end(), ReportingCycle.MONTH_END)
    except InvalidFileNamePatternError:
        example = None
    return {
        "bureau_code": p.bureau_code,
        "submission_type": p.submission_type,
        "display_name": p.display_name,
        "member_id": p.member_id,
        "member_short_name": p.member_short_name,
        "header_segment_tag": p.header_segment_tag,
        "file_name_pattern": p.file_name_pattern,
        "is_active": p.is_active,
        "example_file_name": example,
        "placeholder": bool(PLACEHOLDER_MEMBER.match(p.member_id or "")),
        **{f: getattr(p, f) for f in CREDITOR_FIELDS},
        "creditor_ready": p.creditor() is not None if p.bureau_code == BureauCode.NESL else None,
    }


@bp.get("/bureaus")
def bureau_profiles():
    """The bureau values used in file names and headers, per bureau and submission type (everyone may read them)."""
    from bureau_core.bureau import PATTERN_FIELDS

    tenant_id = _tenant_required("bureau profiles")
    profiles = svc().bureaus.list(tenant_id, active_only=False)
    return jsonify(tenant_id=tenant_id, pattern_fields=PATTERN_FIELDS, profiles=[_profile_json(p) for p in profiles])


@bp.post("/bureaus/<submission_type>/<bureau_code>")
@admin_only
def save_bureau_profile(submission_type: str, bureau_code: str):
    """Change one bureau profile: member ID, short name, header tag, file-name pattern, active. Needs a reason."""
    from dataclasses import replace

    from app.bureaus import BureauProfileNotFoundError
    from bureau_core.bureau import InvalidFileNamePatternError

    s, b = svc(), body()
    tenant_id = _tenant_required("bureau profiles")
    try:
        current = s.bureaus.get(tenant_id, bureau_code, submission_type)
    except BureauProfileNotFoundError, ValueError:
        fail(f"No bureau profile {bureau_code} / {submission_type}", 404)
    member_id = (b.get("member_id") or "").strip()
    short_name = (b.get("member_short_name") or "").strip() or None
    tag = (b.get("header_segment_tag") or "").strip()
    pattern = (b.get("file_name_pattern") or "").strip()
    reason = (b.get("reason") or "").strip()
    if not member_id or len(member_id) > 30 or not re.fullmatch(r"[A-Za-z0-9]+", member_id):
        fail("Member ID: letters and digits only, up to 30 characters.")
    if short_name and len(short_name) > 16:
        fail("Member short name: up to 16 characters (the file header has room for 16).")
    if len(tag) > 4 or (tag and not re.fullmatch(r"[A-Za-z0-9]+", tag)):
        fail("Header tag: up to 4 letters or digits.")
    if descriptor(current.submission_type).header_tag_required and not tag:
        fail(f"Header tag: required for {descriptor(current.submission_type).label.lower()} files.")
    if not pattern or len(pattern) > 200 or FILE_NAME_FORBIDDEN.search(re.sub(r"\{[^}]*\}", "", pattern)):
        fail(r'File name pattern: up to 200 characters, without \ / : * ? " < > |.')
    creditor: dict[str, str | None] = {f: getattr(current, f) for f in CREDITOR_FIELDS}
    if current.bureau_code == BureauCode.NESL:  # the creditor row: PAN = member ID (owner 2026-12-06)
        from app.configstore.settings import check_nesl_creditor

        given = {"name": b.get("creditor_name"), "pan": member_id, "gstin": b.get("gstin"),
                 "billing_address": b.get("billing_address"), "email": b.get("contact_email")}  # fmt: skip
        try:
            checked = check_nesl_creditor(given)
        except ValueError as exc:
            fail(str(exc).replace("PAN", "Member ID (PAN)", 1) if str(exc).startswith("PAN") else str(exc))
        member_id = checked["pan"]
        creditor = {"creditor_name": checked["name"], "gstin": checked["gstin"],
                    "billing_address": checked["billing_address"], "contact_email": checked["email"]}  # fmt: skip
    updated = replace(
        current,
        creditor_name=creditor["creditor_name"],
        gstin=creditor["gstin"],
        billing_address=creditor["billing_address"],
        contact_email=creditor["contact_email"],
        member_id=member_id,
        member_short_name=short_name,
        header_segment_tag=tag,
        file_name_pattern=pattern,
        is_active=bool(b.get("is_active", current.is_active)),
    )
    if updated == current:
        return message("Nothing changed.", profile=_profile_json(current))
    if not reason:
        fail("Give a reason for the change (it is kept in the audit trail).")
    try:
        s.bureaus.upsert(updated)
    except InvalidFileNamePatternError as exc:
        fail(str(exc))
    fields = (
        "member_id",
        "member_short_name",
        "header_segment_tag",
        "file_name_pattern",
        "is_active",
        *CREDITOR_FIELDS,
    )
    audit.record(
        s.engine,
        current_user(),
        "BUREAU_PROFILE_CHANGED",
        tenant_id=tenant_id,
        target=f"{bureau_code}/{submission_type}",
        reason=reason[:500],
        before={f: getattr(current, f) for f in fields if getattr(current, f) != getattr(updated, f)},
        after={f: getattr(updated, f) for f in fields if getattr(current, f) != getattr(updated, f)},
    )
    versioned(tenant_id, "BUREAU_PROFILE_CHANGED", f"{bureau_code}/{submission_type}", reason[:500])
    return message(
        f"{updated.display_name} ({submission_type.title()}) saved. Applies to files generated from now on.",
        profile=_profile_json(updated),
    )


# ---------------------------------------------------------------- team roles (#249)
LOS_MODULE = "LOS"  # the LOS module's name (app may not import los): its credit roles show only while it is on


def _offered_roles() -> dict[str, str]:
    """Submissions roles always; credit roles while the LOS module is on for the caller's NBFC."""
    los_on = LOS_MODULE in enabled_for_request(svc().engine)
    return {**SUBMISSIONS_ROLES, **(CREDIT_ROLES if los_on else {})}


@bp.get("/admin/roles")
def team_roles():
    """Every app user with the team roles they hold (everyone may read; administrators change)."""
    offered = _offered_roles()
    repo = UserRepository(svc().engine)
    held = repo.all_roles()
    return jsonify(
        roles=[{"role": r, "label": label} for r, label in offered.items()],
        users=[
            {"username": u.username, "display_name": u.display_name, "email": u.email, "is_active": u.is_active,
             "is_admin": u.is_admin, "roles": sorted(held.get(u.username, set()) & offered.keys())}
            for u in repo.list()
        ],
    )  # fmt: skip


@bp.post("/admin/roles/<username>/<role>")
@admin_only
def set_team_role(username: str, role: str):
    """Give or take a team role: {held: true | false, reason}."""
    b = body()
    role = role.upper()
    offered = _offered_roles()
    if role not in offered:
        fail(f"Unknown role {role}", 404)
    if not isinstance(b.get("held"), bool):
        fail("held must be true or false")
    reason = (b.get("reason") or "").strip()
    if not reason:
        fail("Give a reason for the change (it is kept in the audit trail).")
    try:
        changed = UserRepository(svc().engine).set_role(username, role, b["held"], current_user())
    except UserError as exc:
        fail(str(exc), 404)
    if not changed:
        return message("Nothing changed.")
    audit.record(svc().engine, current_user(), "ROLE_GIVEN" if b["held"] else "ROLE_TAKEN", target=username.lower(),
                 reason=reason[:500], after=role)  # fmt: skip
    return message(f"{offered[role]}: {'given to' if b['held'] else 'taken from'} {username.lower()}.")


@bp.get("/audit")
def audit_log():
    s = svc()
    tenant_id = selected_tenant()
    flt = {k: request.args.get(k) or None for k in ("action", "actor", "target")}
    actions, actors = audit.choices(s.engine, tenant_id)
    return jsonify(
        events=audit.recent(s.engine, 200, tenant_id, flt["action"], flt["actor"], flt["target"]),
        actions=actions,
        actors=actors,
    )
