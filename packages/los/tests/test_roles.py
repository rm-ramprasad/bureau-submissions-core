"""L1-2 (#198): credit maker and credit checker roles, given on the Admin page; one user may hold both."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.audit import audit_event
from app.users import CREDIT_CHECKER, CREDIT_MAKER, UserError, UserRepository


@pytest.fixture
def api(make_api, engine):
    repo = UserRepository(engine)
    repo.add("priya", "Priya", "priya@nbfc.in")
    repo.add("ravi", "Ravi", "ravi@nbfc.in")
    a = make_api()
    a.post("/admin/modules/LOS", enabled=True, reason="pilot")
    return a


def _held(api):
    return {u["username"]: u["roles"] for u in api.get("/los/roles")[1]["users"]}


def test_roles_are_listed_given_and_taken_with_a_reason(api, engine):
    status, data = api.get("/los/roles")
    assert status == 200 and [r["role"] for r in data["roles"]] == [CREDIT_MAKER, CREDIT_CHECKER]
    assert _held(api) == {"priya": [], "ravi": []}

    path = "/los/roles/priya/credit_maker"
    status, err = api.post(path, held=True)
    assert status == 400 and "reason" in err["error"]
    assert api.post(path, held=True, reason="joins credit")[1]["message"] == "Credit maker: given to priya."
    assert api.post("/los/roles/priya/CREDIT_CHECKER", held=True, reason="small team")[0] == 200
    assert _held(api)["priya"] == [CREDIT_CHECKER, CREDIT_MAKER]  # one person, both roles
    assert api.post(path, held=True, reason="again")[1]["message"] == "Nothing changed."
    assert api.post(path, held=False, reason="moved")[1]["message"] == "Credit maker: taken from priya."
    assert _held(api)["priya"] == [CREDIT_CHECKER]

    with engine.connect() as conn:
        actions = list(conn.execute(select(audit_event.c.action)).scalars())
    assert actions.count("ROLE_GIVEN") == 2 and actions.count("ROLE_TAKEN") == 1


def test_unknown_users_roles_and_bad_input(api):
    assert api.post("/los/roles/nobody/CREDIT_MAKER", held=True, reason="r")[0] == 404
    assert api.post("/los/roles/priya/BOSS", held=True, reason="r")[0] == 404
    assert api.post("/los/roles/priya/CREDIT_MAKER", held="yes", reason="r")[0] == 400


def test_roles_need_the_module_on(api):
    api.post("/admin/modules/LOS", enabled=False, reason="pause")
    assert api.get("/los/roles")[0] == 404
    assert api.post("/los/roles/priya/CREDIT_MAKER", held=True, reason="r")[0] == 404


def test_the_repository(engine):
    repo = UserRepository(engine)
    repo.add("asha", "Asha", "asha@nbfc.in")
    assert repo.set_role("ASHA", CREDIT_MAKER, True, "admin") and repo.roles("asha") == {CREDIT_MAKER}
    assert not repo.set_role("asha", CREDIT_MAKER, True, "admin")
    assert repo.all_roles() == {"asha": {CREDIT_MAKER}}
    with pytest.raises(UserError, match="Unknown role"):
        repo.set_role("asha", "X", True, "admin")
    with pytest.raises(UserError, match="No user"):
        repo.set_role("ghost", CREDIT_MAKER, True, "admin")


def test_the_admin_team_roles_offer_credit_roles_while_the_module_is_on(api):
    roles = [r["role"] for r in api.get("/admin/roles")[1]["roles"]]
    assert roles == ["SUBMISSIONS_MAKER", "SUBMISSIONS_CHECKER", CREDIT_MAKER, CREDIT_CHECKER]
    assert api.post("/admin/roles/priya/CREDIT_MAKER", held=True, reason="joins credit")[1]["message"] == (
        "Credit maker: given to priya."
    )
    api.post("/admin/modules/LOS", enabled=False, reason="pause")
    assert [r["role"] for r in api.get("/admin/roles")[1]["roles"]] == ["SUBMISSIONS_MAKER", "SUBMISSIONS_CHECKER"]


def test_team_access_in_the_los(api, engine, monkeypatch):
    """#250 with the module on: Submissions reads sanctions and the Admin page, but not the LOS changes."""
    from app.api import auth

    UserRepository(engine).set_role("ravi", "SUBMISSIONS_MAKER", True, "test")
    monkeypatch.setattr(
        auth, "identify", lambda config, groups=None: auth.Identity("ravi", "Ravi", None, is_admin=False)
    )
    assert api.get("/los/templates")[0] == 200 and api.get("/los/roles")[0] == 200  # the Admin page
    assert api.get("/los/sanctions/999/documents")[0] != 403  # shared read (999 does not exist)
    status, err = api.get("/los/changes")
    assert status == 403 and "Credit role" in err["error"]
    assert api.post("/los/changes", sanction_id=1)[0] == 403
