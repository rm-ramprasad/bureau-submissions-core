"""L1-3 (#199): the change-request API. A credit maker proposes, a credit checker (never the maker) approves or
rejects; only an approved change reaches the customer tables. Commercial sanctions only for now."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select, update

from app.users import CREDIT_CHECKER, CREDIT_MAKER, UserRepository
from canonical.master.apply import PersonIn, SanctionIn, apply_upload
from canonical.master.tables import dm_sanction

T = "nbfc_001"


def _sanction(ref: str, kind: str = "ENTITY") -> SanctionIn:
    return SanctionIn(ref, PersonIn(kind, {"full_name": "Acme Traders", "legal_constitution": "HUF"},
                                    addresses=[ADDRESS]))  # fmt: skip


ADDRESS = {"address_line_1": "1 Main Rd", "state_code": "TAMIL_NADU", "pin_code": "600001"}


def _id(engine, key):
    with engine.connect() as conn:
        return conn.execute(select(dm_sanction.c.sanction_id).where(dm_sanction.c.sanction_ref_key == key)).scalar_one()


def _name(engine, key="SR1"):
    with engine.connect() as conn:
        return conn.execute(select(dm_sanction.c.full_name).where(dm_sanction.c.sanction_ref_key == key)).scalar_one()


@pytest.fixture
def setup(make_api, engine):
    apply_upload(engine, T, 1, [_sanction("SR/1"), _sanction("SR/2", "INDIVIDUAL")], [], now=datetime(2026, 12, 1))
    users = UserRepository(engine)
    for name in ("priya", "ravi", "asha"):
        users.add(name, name.title(), f"{name}@nbfc.in")
    users.set_role("priya", CREDIT_MAKER, True, "admin")
    users.set_role("ravi", CREDIT_CHECKER, True, "admin")
    admin = make_api()
    admin.post("/admin/modules/LOS", enabled=True, reason="pilot")
    return make_api, _id(engine, "SR1")


def test_maker_proposes_and_checker_approves(setup, engine):
    make_api, sid = setup
    maker, checker = make_api().as_user("priya"), make_api().as_user("ravi")

    status, form = maker.get(f"/los/sanctions/{sid}/edit")
    assert status == 200 and form["editable"] and form["roles"] == [CREDIT_MAKER] and form["row_version"] == 1
    assert all({"seq", "apr", "reason"} <= set(a) for a in form["apr"])  # the calculated APR of each terms row
    assert "full_name" in form["fields"]["sanction"] and "dm_sanction_address" in form["fields"]["lists"]
    assert form["fields"]["list_names"]["addresses"] == "dm_sanction_address"  # the page's list name -> table
    assert form["fields"]["list_names"]["guarantors"] == "dm_sanction_guarantor"

    status, out = maker.post("/los/changes", sanction_id=sid, changes={"sanction": {"full_name": "Acme Traders Pvt"}})
    assert status == 201
    rid = out["change_request_id"]
    assert _name(engine) == "Acme Traders"  # nothing written before approval
    status, form = maker.get(f"/los/sanctions/{sid}/edit")
    assert not form["editable"] and "waiting for approval" in form["reason"] and form["pending"]["maker"] == "priya"

    queue = checker.get("/los/changes", state="PENDING")[1]["requests"]
    assert [r["change_request_id"] for r in queue] == [rid] and "changes" not in queue[0]
    assert queue[0]["sanction_reference_number"] == "SR/1"
    detail = checker.get(f"/los/changes/{rid}")[1]
    assert detail["changes"]["sanction"]["full_name"] == {"old": "Acme Traders", "new": "Acme Traders Pvt"}

    assert maker.post(f"/los/changes/{rid}/approve")[0] == 403  # a maker without the checker role
    assert checker.post(f"/los/changes/{rid}/approve", comment="ok")[0] == 200
    assert _name(engine) == "Acme Traders Pvt"
    assert checker.get(f"/los/changes/{rid}")[1]["state"] == "APPROVED"


def test_nobody_approves_their_own_change(setup, engine):
    make_api, sid = setup
    UserRepository(engine).set_role("priya", CREDIT_CHECKER, True, "admin")  # both roles
    priya = make_api().as_user("priya")
    rid = priya.post("/los/changes", sanction_id=sid, changes={"sanction": {"full_name": "X"}})[1]["change_request_id"]
    status, err = priya.post(f"/los/changes/{rid}/approve")
    assert status == 400 and "cannot approve" in err["error"]


def test_reject_needs_a_reason_and_the_maker_sees_it(setup, engine):
    make_api, sid = setup
    maker, checker = make_api().as_user("priya"), make_api().as_user("ravi")
    rid = maker.post("/los/changes", sanction_id=sid, changes={"sanction": {"full_name": "X"}})[1]["change_request_id"]
    assert checker.post(f"/los/changes/{rid}/reject")[0] == 400
    assert checker.post(f"/los/changes/{rid}/reject", reason="spelling")[0] == 200
    mine = maker.get("/los/changes", mine=1)[1]["requests"]
    assert mine[0]["state"] == "REJECTED" and mine[0]["checker_comment"] == "spelling"
    assert _name(engine) == "Acme Traders"


def test_the_maker_withdraws_only_their_own(setup):
    make_api, sid = setup
    maker, other = make_api().as_user("priya"), make_api().as_user("asha")
    rid = maker.post("/los/changes", sanction_id=sid, kind="CANCEL")[1]["change_request_id"]
    assert other.post(f"/los/changes/{rid}/withdraw")[0] == 400
    assert maker.post(f"/los/changes/{rid}/withdraw")[0] == 200
    assert maker.get(f"/los/sanctions/{sid}/edit")[1]["editable"]


def test_a_stale_request_asks_to_reload(setup, engine):
    make_api, sid = setup
    maker, checker = make_api().as_user("priya"), make_api().as_user("ravi")
    rid = maker.post("/los/changes", sanction_id=sid, changes={"sanction": {"full_name": "X"}})[1]["change_request_id"]
    with engine.begin() as conn:  # e.g. the history load changed it meanwhile
        conn.execute(update(dm_sanction).where(dm_sanction.c.sanction_id == sid).values(row_version=2))
    assert checker.post(f"/los/changes/{rid}/approve")[0] == 409


def test_refusals(setup, engine):
    make_api, sid = setup
    maker, nobody = make_api().as_user("priya"), make_api().as_user("asha")
    consumer = _id(engine, "SR2")
    assert nobody.post("/los/changes", sanction_id=sid, changes={})[0] == 403  # no maker role
    status, err = maker.post("/los/changes", sanction_id=consumer, changes={"sanction": {"full_name": "Y"}})
    assert status == 400 and "commercial" in err["error"]
    assert not maker.get(f"/los/sanctions/{consumer}/edit")[1]["editable"]
    assert maker.post("/los/changes", sanction_id=sid, kind="NEW")[0] == 400
    assert maker.post("/los/changes", changes={})[0] == 400
    assert maker.post("/los/changes", sanction_id=sid, changes=["x"])[0] == 400
    assert maker.post("/los/changes", sanction_id=sid, changes={"sanction": {"nope": 1}})[0] == 400
    assert maker.post("/los/changes", sanction_id=999, changes={})[0] == 404
    assert maker.get("/los/sanctions/999/edit")[0] == 404
    assert maker.get("/los/changes/999")[0] == 404 and maker.post("/los/changes/999/approve")[0] == 404
    assert maker.get("/los/changes", state="LOST")[0] == 400
    assert maker.get("/los/changes", sanction_id=str(sid))[1]["requests"] == []


def test_the_history_names_the_maker_and_the_checker(setup, engine):
    make_api, sid = setup
    maker, checker = make_api().as_user("priya"), make_api().as_user("ravi")
    rid = maker.post("/los/changes", sanction_id=sid, changes={"sanction": {"full_name": "Acme Pvt"}})[1][
        "change_request_id"
    ]
    checker.post(f"/los/changes/{rid}/approve")
    status, hist = maker.get(f"/customers/{sid}/history", tenant_id=T)
    assert status == 200
    los_rows = [c for c in hist["changes"] if c["change_request_id"] == rid]
    assert [(c["field"], c["old_value"], c["new_value"]) for c in los_rows] == [
        ("full_name", "Acme Traders", "Acme Pvt")
    ]
    request = hist["requests"][str(rid)]
    assert (request["maker"], request["checker"], request["kind"]) == ("priya", "ravi", "CHANGE")
    assert hist["uploads"] == {} or all(int(k) != 0 for k in hist["uploads"])  # an LOS change is not an upload


def test_a_maker_creates_a_sanction_and_a_checker_approves_it(setup, engine):
    make_api, _ = setup
    maker, checker = make_api().as_user("priya"), make_api().as_user("ravi")
    status, form = maker.get("/los/new-sanction")
    assert status == 200 and form["editable"] and form["submission_type"] == "COMMERCIAL"
    assert form["layout"]["tabs"][-1]["title"] == "Documents"
    assert "full_name" in form["required"]["sanction"] and len(form["required"]["securities"]) == 16

    new = {"sanction": {"full_name": "Zenith Foods Pvt Ltd", "sanction_reference_number": "ignored",
                        "legal_constitution": "HUF"},
           "lists": {"dm_sanction_address": [{"holder_seq": 0, "seq": 1, **ADDRESS, "address_line_1": "2 Park St"}],
                     "dm_sanction_terms": [{"seq": 1, "sanctioned_amount": "1500000"}]}}  # fmt: skip
    status, out = maker.post("/los/changes", kind="NEW", sanction_reference_number="ZF/2026/01", changes=new)
    assert status == 201 and "ZF/2026/01" in out["message"]
    rid = out["change_request_id"]
    with engine.connect() as conn:  # nothing saved before approval
        assert conn.execute(select(dm_sanction).where(dm_sanction.c.sanction_ref_key == "ZF202601")).first() is None
    assert checker.get(f"/los/changes/{rid}")[1]["kind"] == "NEW"
    assert checker.post(f"/los/changes/{rid}/approve")[0] == 200
    sid = _id(engine, "ZF202601")
    assert checker.get(f"/los/changes/{rid}")[1]["sanction_id"] == sid  # the request points at the new sanction
    detail = checker.get(f"/customers/{sid}", tenant_id=T)[1]
    assert detail["sanction"]["full_name"] == "Zenith Foods Pvt Ltd" and detail["sanction"]["party_kind"] == "ENTITY"
    assert (
        detail["sanction"]["status"] == "APPROVED" and detail["lists"]["terms"][0]["sanctioned_amount"] == "1500000.00"
    )
    assert detail["holder_lists"]["addresses"][0]["address_line_1"] == "2 Park St"


def test_a_new_sanction_needs_a_reference_a_name_and_a_free_number(setup):
    make_api, _ = setup
    maker = make_api().as_user("priya")
    assert maker.post("/los/changes", kind="NEW", changes={"sanction": {"full_name": "X"}})[0] == 400
    status, err = maker.post("/los/changes", kind="NEW", sanction_reference_number="N/1", changes={})
    assert status == 400 and "borrower" in err["error"]
    status, err = maker.post("/los/changes", kind="NEW", sanction_reference_number="SR/1",
                             changes={"sanction": {"full_name": "X"}})  # fmt: skip
    assert status == 400 and "saved already" in err["error"]
    assert maker.post("/los/changes", kind="NEW", sanction_reference_number="N/1", changes=["x"])[0] == 400
    assert make_api().as_user("asha").get("/los/new-sanction")[1]["editable"] is False  # no maker role


def test_the_upload_checks_run_on_an_entered_sanction(setup, engine):
    """L2-3 (#215): the same rules as an upload; errors stop sending and approval, warnings are shown only."""
    make_api, sid = setup
    maker, checker = make_api().as_user("priya"), make_api().as_user("ravi")
    bad = {"sanction": {"full_name": "Delta Ltd", "legal_constitution": "NOT_A_CODE"},
           "lists": {"dm_sanction_address": [{"holder_seq": 0, "seq": 1, "address_line_1": "3 Hill Rd",
                                              "state_code": "TAMIL_NADU", "pin_code": "60001"}],
                     "dm_sanction_identifier": [{"holder_seq": 0, "seq": 1, "id_type": "PAN", "id_number": "ABC"}]}}  # fmt: skip
    status, out = maker.post("/los/check", sanction_reference_number="DL/1", changes=bad)
    assert status == 200 and out["errors"] == 2 and out["warnings"] == 3
    codes = {i["code"]: i for i in out["issues"]}
    assert set(codes) == {"DQ.BS_CONSTITUTION_LABEL", "DQ.AS_PIN_FORMAT", "DQ.BS_PAN_FORMAT", "DQ.SANCTION_REQUIRED"}
    assert codes["DQ.AS_PIN_FORMAT"]["row"] == 1 and codes["DQ.AS_PIN_FORMAT"]["severity"] == "ERROR"
    assert codes["DQ.BS_PAN_FORMAT"]["severity"] == "WARN" and codes["DQ.BS_PAN_FORMAT"]["row"] is None
    assert out["issues"][0]["severity"] == "ERROR"  # errors first

    status, err = maker.post("/los/changes", kind="NEW", sanction_reference_number="DL/1", changes=bad)
    assert status == 400 and "2 problem(s)" in err["error"] and "Pin Code" in err["error"]

    # a change is checked on the sanction as it would be: the saved values with the change on top
    status, out = maker.post("/los/check", sanction_id=sid, changes={"sanction": {"legal_constitution": None}})
    assert [i["code"] for i in out["issues"] if i["severity"] == "ERROR"] == ["DQ.BS_REQUIRED"]
    assert maker.post("/los/check", sanction_id=sid, changes={"sanction": {"full_name": "Acme"}})[1]["errors"] == 0
    assert maker.post("/los/changes", sanction_id=sid, changes={"sanction": {"legal_constitution": None}})[0] == 400

    # warnings only: it is sent; and checked again at approval, on the data as it is then
    ok = {"sanction": {"full_name": "Delta Ltd", "legal_constitution": "HUF"},
          "lists": {"dm_sanction_address": [{"holder_seq": 0, "seq": 1, **ADDRESS}],
                    "dm_sanction_identifier": [{"holder_seq": 0, "seq": 1, "id_type": "PAN", "id_number": "ABC"}]}}  # fmt: skip
    status, out = maker.post("/los/changes", kind="NEW", sanction_reference_number="DL/1", changes=ok)
    assert status == 201
    rid = out["change_request_id"]
    with engine.begin() as conn:  # the code list changed meanwhile
        from canonical.schema import ref_code_translation as t

        conn.execute(update(t).where(t.c.code_list == "legal_constitution", t.c.code == "HUF").values(is_active=False))
    status, err = checker.post(f"/los/changes/{rid}/approve")
    assert status == 400 and "send it back" in err["error"] and "Constitution" in err["error"]


def test_a_cancellation_is_not_checked(setup, engine):
    make_api, sid = setup
    maker, checker = make_api().as_user("priya"), make_api().as_user("ravi")
    with engine.begin() as conn:  # saved data that no longer passes (an old upload)
        conn.execute(update(dm_sanction).where(dm_sanction.c.sanction_id == sid).values(legal_constitution=None))
    rid = maker.post("/los/changes", sanction_id=sid, kind="CANCEL")[1]["change_request_id"]
    assert checker.post(f"/los/changes/{rid}/approve")[0] == 200


def test_sanctioned_not_disbursed_lists_what_the_lms_has_no_account_for(setup, engine):
    """L2-4 (#216): approved commercial sanctions whose reference is in no LMS fetch so far."""
    from datetime import date

    from canonical.lms_cr import lms_cr_commercial as lms

    make_api, _ = setup
    maker, checker = make_api().as_user("priya"), make_api().as_user("ravi")
    out = maker.get("/los/not-disbursed")[1]
    assert [s["sanction_reference_number"] for s in out["sanctions"]] == ["SR/1"]  # SR/2 is a consumer sanction
    assert out["last_lms_date"] is None and out["sanctions"][0]["entered_in"] == "Upload"

    new = {"sanction": {"full_name": "Zen Ltd", "legal_constitution": "HUF"},
           "lists": {"dm_sanction_address": [{"holder_seq": 0, "seq": 1, **ADDRESS}],
                     "dm_sanction_terms": [{"seq": 1, "sanction_date": "2026-12-20", "sanctioned_amount": "500000"}]}}  # fmt: skip
    rid = maker.post("/los/changes", kind="NEW", sanction_reference_number="ZN/1", changes=new)[1]["change_request_id"]
    assert [s["sanction_reference_number"] for s in maker.get("/los/not-disbursed")[1]["sanctions"]] == ["SR/1"]
    checker.post(f"/los/changes/{rid}/approve")
    with engine.begin() as conn:  # the LMS has an account for SR/1 (spelled differently)
        conn.execute(lms.insert().values(AccountNumber="A1", SanctionRefNo="SR-1", transactiondate=date(2026, 12, 23)))
    out = maker.get("/los/not-disbursed")[1]
    assert [(s["sanction_reference_number"], s["entered_in"]) for s in out["sanctions"]] == [("ZN/1", "LOS")]
    assert out["sanctions"][0]["sanctioned_amount"] == "500000.00" and out["last_lms_date"] == "2026-12-23"

    rid = maker.post("/los/changes", sanction_id=_id(engine, "ZN1"), kind="CANCEL")[1]["change_request_id"]
    checker.post(f"/los/changes/{rid}/approve")
    assert maker.get("/los/not-disbursed")[1]["sanctions"] == []  # a cancelled sanction is not waiting


def test_an_approved_change_closes_the_fix_requests_of_its_sanction(setup, engine):
    """#253 Ask Credit to fix: Submissions asks, Credit changes it, the checker's approval closes the request."""
    make_api, sid = setup
    asker, maker, checker = make_api().as_user("asha"), make_api().as_user("priya"), make_api().as_user("ravi")
    status, _ = asker.post(f"/customers/{sid}/fix-requests", tenant_id=T, note="Name spelt wrong", field="full_name")
    assert status == 201
    assert [r["note"] for r in checker.get("/fix-requests", tenant_id=T)[1]["requests"]] == ["Name spelt wrong"]
    rid = maker.post("/los/changes", sanction_id=sid, changes={"sanction": {"full_name": "Acme Trading"}})[1][
        "change_request_id"
    ]
    status, done = checker.post(f"/los/changes/{rid}/approve")
    assert status == 200 and "closes 1 fix request" in done["message"]
    fix = asker.get(f"/customers/{sid}/fix-requests", tenant_id=T)[1]["requests"][0]
    assert fix["state"] == "CLOSED" and fix["change_request_id"] == rid and fix["closed_by"] == "ravi"
    assert checker.get("/fix-requests", tenant_id=T)[1]["requests"] == []
