"""Team access (#250): which team role an API call needs, checked on the server for every /api call.

Administrators may call everything. Everyone else needs a team role (Admin settings, Team roles):
- bureau reporting (every /api route not listed below): a Submissions role;
- the LOS (/api/los/...): a Credit role (maker or checker; the routes themselves still check which one);
- the Customers pages and the sanction reads they make in the LOS (read only): a Credit or a Submissions role;
- open to every signed-in user: who am I, the menus, sign-out, health, and reading the Admin and Audit pages.
With the LOS module off, /api/los/... is left to the module's own 404.
A refused call is answered 403 with the role to ask for. A refused change (not a read) is audited as ROLE_DENIED:
pages ask for things in the background (the bell, pending counts), and those reads would flood the audit trail.
"""

from __future__ import annotations

from flask import abort, current_app, g, request

from app import audit
from app.api.modules import enabled_for_request
from app.users import CREDIT as CREDIT_TEAM
from app.users import CREDIT_ROLES, SUBMISSIONS_ROLES, UserRepository
from app.users import SUBMISSIONS as SUBMISSIONS_TEAM

CREDIT, SUBMISSIONS = frozenset(CREDIT_ROLES), frozenset(SUBMISSIONS_ROLES)

# Read by everyone signed in (GET only, unless said otherwise). Prefixes match whole path segments.
OPEN_ANY_METHOD = ("/api/me", "/api/meta", "/api/session", "/api/health", "/api/status")
OPEN_READ = (  # the Admin and Audit pages
    "/api/admin", "/api/config/versions", "/api/config/schema", "/api/config/export", "/api/audit",
    "/api/los/roles", "/api/los/templates", "/api/los/placeholders",
)  # fmt: skip
SHARED_READ = ("/api/customers", "/api/los/sanctions")  # Credit or Submissions, read only
LOS = "/api/los"
LOS_MODULE = "LOS"


def _under(path: str, prefixes: tuple[str, ...]) -> bool:
    return any(path == p or path.startswith(p + "/") for p in prefixes)


def needed(path: str, method: str) -> frozenset[str] | None:
    """The roles of which the caller needs one; None = any signed-in user."""
    read = method in ("GET", "HEAD", "OPTIONS")
    if _under(path, OPEN_ANY_METHOD) or (read and _under(path, OPEN_READ)):
        return None
    if read and _under(path, ("/api/customers",)) and path.endswith("/submissions"):
        return SUBMISSIONS  # a sanction's Submission entries tab (#253): bureau reporting
    if read and _under(path, SHARED_READ):
        return CREDIT | SUBMISSIONS
    if _under(path, ("/api/fix-requests",)):  # Ask Credit to fix (#253): Credit's list; either team closes one
        return CREDIT | SUBMISSIONS
    if _under(path, (LOS,)):
        return CREDIT
    return SUBMISSIONS


def sync_teams() -> None:
    """Team roles from Entra groups (#268), on every call so that leaving a group takes effect at once: the caller's
    team groups give both roles of each team. The Credit team is left alone while the LOS module is off (its roles
    are not offered on the Admin page then)."""
    i = g.identity
    if i.teams is None or not i.email:
        return
    engine = current_app.extensions["bureau_submissions"].engine
    managed = {SUBMISSIONS_TEAM} | ({CREDIT_TEAM} if LOS_MODULE in enabled_for_request(engine) else set())
    given, taken = UserRepository(engine).sync_team_roles(i.username, i.teams, managed)
    for action, roles in (("ROLE_GIVEN", given), ("ROLE_TAKEN", taken)):
        for role in roles:
            audit.record(engine, "sign-in", action, target=i.username, after=role,
                         reason="from group" if action == "ROLE_GIVEN" else "left the group")  # fmt: skip


def check() -> None:
    """Abort 403 unless the signed-in caller may make this call (run after the identity is known)."""
    identity = g.identity
    if identity.is_admin:
        return
    roles = needed(request.path, request.method)
    if roles is None:
        return
    engine = current_app.extensions["bureau_submissions"].engine
    if _under(request.path, (LOS,)) and LOS_MODULE not in enabled_for_request(engine):
        return  # the module's own 404, as before
    if UserRepository(engine).roles(identity.username) & roles:
        return
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        audit.record(engine, identity.username, "ROLE_DENIED", target=request.path[:200], ip=request.remote_addr)
    team = (
        "a Credit or a Submissions"
        if roles == CREDIT | SUBMISSIONS
        else ("a Credit" if roles == CREDIT else "a Submissions")
    )
    abort(403, f"You need {team} role for this page. Ask an administrator (Admin settings, Team roles).")
