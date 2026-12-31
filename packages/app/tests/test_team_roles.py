"""#249: Submissions maker and checker roles, given per user on the Admin page (credit roles join while LOS is on)."""

from __future__ import annotations

from sqlalchemy import select

from app.audit import audit_event
from app.users import CREDIT_MAKER, SUBMISSIONS_CHECKER, SUBMISSIONS_MAKER, UserRepository
from canonical.migrate import AZURE_MIGRATIONS


def _held(api) -> dict[str, list[str]]:
    return {u["username"]: u["roles"] for u in api.get("/admin/roles")[1]["users"]}


def test_submissions_roles_are_listed_given_and_taken_with_a_reason(make_api, engine):
    UserRepository(engine).add("ravi", "Ravi", "ravi@nbfc.in")
    api = make_api(tenant="nbfc_001")
    status, data = api.get("/admin/roles")
    assert status == 200 and [r["role"] for r in data["roles"]] == [SUBMISSIONS_MAKER, SUBMISSIONS_CHECKER]
    assert _held(api) == {"ravi": []}

    path = "/admin/roles/ravi/submissions_maker"
    status, err = api.post(path, held=True)
    assert status == 400 and "reason" in err["error"]
    assert api.post(path, held="yes", reason="r")[0] == 400
    assert api.post(path, held=True, reason="joins submissions")[1]["message"] == "Submissions maker: given to ravi."
    assert api.post(path, held=True, reason="again")[1]["message"] == "Nothing changed."
    assert api.post("/admin/roles/ravi/SUBMISSIONS_CHECKER", held=True, reason="small team")[0] == 200
    assert _held(api)["ravi"] == [SUBMISSIONS_CHECKER, SUBMISSIONS_MAKER]
    assert api.post(path, held=False, reason="moved")[1]["message"] == "Submissions maker: taken from ravi."
    with engine.connect() as conn:
        acts = list(conn.execute(select(audit_event.c.action)).scalars())
    assert acts.count("ROLE_GIVEN") == 2 and acts.count("ROLE_TAKEN") == 1


def test_credit_roles_are_not_offered_without_the_los_module(make_api, engine):
    repo = UserRepository(engine)
    repo.add("priya", "Priya", "priya@nbfc.in")
    repo.set_role("priya", CREDIT_MAKER, True, "admin")  # held from when LOS was on: kept, not shown here
    api = make_api(tenant="nbfc_001")
    assert api.post("/admin/roles/priya/CREDIT_MAKER", held=False, reason="r")[0] == 404
    assert api.post("/admin/roles/priya/BOSS", held=True, reason="r")[0] == 404
    assert api.post("/admin/roles/nobody/SUBMISSIONS_MAKER", held=True, reason="r")[0] == 404
    assert _held(api) == {"priya": []} and repo.roles("priya") == {CREDIT_MAKER}


def test_migration_041_gives_both_submissions_roles_to_non_administrators_only():
    sql = (AZURE_MIGRATIONS / "041_submissions_roles.sql").read_text()
    assert "INSERT INTO automn.los_user_role" in sql and "WHERE u.is_admin = 0" in sql
    assert "('SUBMISSIONS_MAKER'), ('SUBMISSIONS_CHECKER')" in sql and "NOT EXISTS" in sql
