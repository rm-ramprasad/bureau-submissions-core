"""#250: the server refuses calls by team role; administrators pass; refusals are audited."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.api.access import CREDIT, SUBMISSIONS, needed
from app.audit import audit_event
from app.users import CREDIT_MAKER, SUBMISSIONS_CHECKER, UserRepository


@pytest.fixture
def as_user(make_api, engine, monkeypatch):
    """as_user(*roles) -> Api signed in as non-administrator 'ravi' holding those team roles."""
    from app.api import auth

    repo = UserRepository(engine)
    repo.add("ravi", "Ravi", "ravi@nbfc.in")
    monkeypatch.setattr(
        auth, "identify", lambda config, groups=None: auth.Identity("ravi", "Ravi", None, is_admin=False)
    )

    def make(*roles):
        for r in roles:
            repo.set_role("ravi", r, True, "test")
        return make_api(tenant="nbfc_001")

    return make


@pytest.mark.parametrize(
    ("path", "method", "roles"),
    [
        ("/api/me", "GET", None),
        ("/api/session/end", "POST", None),
        ("/api/admin/settings", "GET", None),
        ("/api/admin/roles/ravi/CREDIT_MAKER", "POST", SUBMISSIONS),  # admin-only below that anyway
        ("/api/audit", "GET", None),
        ("/api/administrator", "GET", SUBMISSIONS),  # whole path segments only
        ("/api/dashboard", "GET", SUBMISSIONS),
        ("/api/uploads/COMMERCIAL", "POST", SUBMISSIONS),
        ("/api/requests", "GET", SUBMISSIONS),
        ("/api/customers/5", "GET", CREDIT | SUBMISSIONS),
        ("/api/los/changes", "GET", CREDIT),
        ("/api/los/roles", "GET", None),
        ("/api/los/roles/ravi/CREDIT_MAKER", "POST", CREDIT),
        ("/api/los/templates", "GET", None),
        ("/api/config/export", "GET", None),
        ("/api/los/sanctions/5/documents", "GET", CREDIT | SUBMISSIONS),
        ("/api/los/sanctions/5/documents", "POST", CREDIT),
    ],
)
def test_what_each_call_needs(path, method, roles):
    assert needed(path, method) == roles


def test_no_role_sees_only_the_open_pages_and_refused_changes_are_audited(as_user, engine):
    api = as_user()
    assert api.get("/me")[0] == 200 and api.get("/admin/settings")[0] == 200
    status, err = api.get("/dashboard")
    assert status == 403 and "Submissions role" in err["error"]
    assert api.get("/customers")[0] == 403
    assert api.post("/uploads/COMMERCIAL")[0] == 403
    with engine.connect() as conn:
        rows = [tuple(r) for r in conn.execute(select(audit_event.c.action, audit_event.c.target))]
    assert rows == [("ROLE_DENIED", "/api/uploads/COMMERCIAL")]  # refused reads are not audited (background calls)


def test_with_the_los_module_off_its_routes_stay_404(as_user):
    api = as_user(SUBMISSIONS_CHECKER)  # this test app has no LOS module installed
    assert api.get("/los/changes")[0] == 404


def test_credit_only_is_kept_out_of_bureau_reporting(as_user):
    api = as_user(CREDIT_MAKER)
    for path in ("/dashboard", "/requests", "/rules", "/bureaus", "/data-quality", "/not-disbursed", "/files"):
        status, err = api.get(path)
        assert status == 403 and "Submissions role" in err["error"], path
    assert api.post("/uploads/COMMERCIAL")[0] == 403
    assert api.get("/customers")[0] != 403  # read only, shared


def test_submissions_gets_bureau_reporting(as_user):
    api = as_user(SUBMISSIONS_CHECKER)
    assert api.get("/dashboard")[0] == 200 and api.get("/rules")[0] == 200


def test_administrators_pass_everywhere(make_api):
    api = make_api(tenant="nbfc_001")  # sign-in mode none: the internal user is an administrator
    assert api.get("/dashboard")[0] == 200 and api.get("/customers")[0] != 403


def test_me_returns_the_team_roles_for_the_menu(as_user):
    """#251: the sidebar shows the items of the user's teams, from /me."""
    api = as_user(CREDIT_MAKER, SUBMISSIONS_CHECKER)
    status, me = api.get("/me")
    assert status == 200 and me["roles"] == [CREDIT_MAKER, SUBMISSIONS_CHECKER] and me["is_admin"] is False


def test_the_submission_entries_tab_is_for_submissions_only():
    assert needed("/api/customers/5/submissions", "GET") == SUBMISSIONS
    assert needed("/api/customers/5/history", "GET") == CREDIT | SUBMISSIONS


def test_ask_credit_to_fix_access():
    assert needed("/api/customers/5/fix-requests", "POST") == SUBMISSIONS  # Submissions asks
    assert needed("/api/customers/5/fix-requests", "GET") == CREDIT | SUBMISSIONS
    assert needed("/api/fix-requests", "GET") == CREDIT | SUBMISSIONS
    assert needed("/api/fix-requests/3/close", "POST") == CREDIT | SUBMISSIONS
