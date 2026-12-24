"""The LOS module's routes (/api/los/...). Every route answers 404 unless the client switched the module on."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from flask import Blueprint, jsonify

from app import audit
from app.api.auth import admin_only, current_user
from app.api.common import body, fail, message, svc
from app.api.modules import enabled_for_request
from app.users import CREDIT_ROLES, UserError, UserRepository
from los import MODULE

bp = Blueprint("los", __name__)


def module_on[F: Callable[..., Any]](view: F) -> F:
    """404 unless the module is switched on for the caller's NBFC (Admin page, Modules)."""

    @wraps(view)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if MODULE not in enabled_for_request(svc().engine):
            fail("Not found", 404)
        return view(*args, **kwargs)

    return wrapper  # type: ignore[return-value]


@bp.get("/status")
@module_on
def status() -> Any:
    """The module is on (the pages use it to check before showing LOS actions)."""
    return jsonify(module=MODULE, enabled=True)


# ---------------------------------------------------------------- credit roles (L1-2, Admin page)
@bp.get("/roles")
@module_on
def roles() -> Any:
    """Every app user with the credit roles they hold (everyone may read; administrators change)."""
    repo = UserRepository(svc().engine)
    held = repo.all_roles()
    return jsonify(
        roles=[{"role": r, "label": label} for r, label in CREDIT_ROLES.items()],
        users=[
            {"username": u.username, "display_name": u.display_name, "email": u.email, "is_active": u.is_active,
             "roles": sorted(held.get(u.username, set()))}
            for u in repo.list()
        ],
    )  # fmt: skip


@bp.post("/roles/<username>/<role>")
@module_on
@admin_only
def set_role(username: str, role: str) -> Any:
    """Give or take a credit role: {held: true | false, reason}. One user may hold both roles."""
    b = body()
    role = role.upper()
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
    return message(f"{CREDIT_ROLES[role]}: {'given to' if b['held'] else 'taken from'} {username.lower()}.")
