"""Customers page API (owner 2026-12-03): the customer tables, read-only: search, one record, its history."""

from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import delete, insert

import canonical.master.tables  # noqa: F401  (the customer tables exist in the test database)
from canonical.master.apply import AccountIn, PersonIn, SanctionIn, apply_upload
from canonical.staging.tables import input_load

T = "nbfc_001"


@pytest.fixture
def api(make_api):
    return make_api()


def _upload(engine, load_id, tenant=T, name="consumer.xlsx"):
    with engine.begin() as conn:
        conn.execute(insert(input_load).values(load_id=load_id, tenant_id=tenant, submission_type="CONSUMER",
                                               file_name=name, sha256="0" * 64, status="LOADED", loaded_by="asha",
                                               loaded_at=datetime(2026, 12, 3, 10)))  # fmt: skip


def _sanction(ref="SR/1", name="Asha Kumari", pan="ABCPK1234F", phone="9000000001", **values):
    return SanctionIn(ref, PersonIn("INDIVIDUAL", {"full_name": name, "gender": "FEMALE", **values},
                                    identifiers=[{"id_type": "PAN", "id_number": pan}],
                                    phones=[{"phone_number": phone, "phone_type": "MOBILE"}],
                                    addresses=[{"address_line_1": "12 Main Rd", "state_code": "TAMIL_NADU",
                                                "pin_code": "600001", "address_category": "PERMANENT"}]))  # fmt: skip


def _account(number="ACC-1", ref="SR/1", amount="100000.00"):
    return AccountIn(number, ref, {"account_type": "BUSINESS_LOAN_UNSECURED", "sanctioned_amount": Decimal(amount)})


@pytest.fixture
def saved(engine):
    """Two consumer sanctions saved by upload 1; upload 2 changes the first one's name, phone and amount."""
    _upload(engine, 1, name="first.xlsx")
    apply_upload(engine, T, 1, [_sanction(), _sanction("SR/2", "Ravi Shankar", "XYZPS9876K", "9000000002")],
                 [_account(), _account("ACC-2", "SR/2")])  # fmt: skip
    _upload(engine, 2, name="second.xlsx")
    apply_upload(engine, T, 2, [_sanction(name="Asha K", phone="9000000009")], [_account(amount="150000.00")])
    return engine


def _ids(body):
    return [c["sanction_reference_number"] for c in body["customers"]]


def test_the_list_shows_the_tenants_sanctions_newest_change_first(api, saved):
    status, body = api.get("/customers", tenant_id=T)
    assert status == 200 and body["total"] == 2 and _ids(body) == ["SR/1", "SR/2"]
    first = body["customers"][0]
    assert first["full_name"] == "Asha K" and first["accounts"] == 1 and first["last_load_id"] == 2
    assert first["party_kind"] == "INDIVIDUAL" and first["is_active"] is True


@pytest.mark.parametrize(
    ("q", "found"),
    [("sr-2", ["SR/2"]), ("SR 1", ["SR/1"]), ("acc-2", ["SR/2"]), ("xyzps9876k", ["SR/2"]), ("shank", ["SR/2"]),
     ("asha", ["SR/1"]), ("nobody", []), ("%", [])],
)  # fmt: skip
def test_search_by_reference_account_pan_or_name(api, saved, q, found):
    assert _ids(api.get("/customers", tenant_id=T, q=q)[1]) == found


def test_the_kind_filter_and_pages(api, saved, monkeypatch):
    assert api.get("/customers", tenant_id=T, kind="ENTITY")[1]["total"] == 0
    assert api.get("/customers", tenant_id=T, kind="individual")[1]["total"] == 2
    monkeypatch.setattr("app.api.customers.PAGE", 1)
    assert _ids(api.get("/customers", tenant_id=T, page=2)[1]) == ["SR/2"]
    assert api.get("/customers", tenant_id=T, page="x")[0] == 400


def test_another_tenants_records_are_not_shown(api, saved):
    assert api.get("/customers", tenant_id="nbfc_002")[1]["total"] == 0
    sid = api.get("/customers", tenant_id=T)[1]["customers"][0]["sanction_id"]
    assert api.get(f"/customers/{sid}", tenant_id="nbfc_002")[0] == 404
    assert api.get(f"/customers/{sid}/history", tenant_id="nbfc_002")[0] == 404
    assert api.get("/customers")[0] == 400  # an NBFC must be chosen


def test_one_record_with_its_lists_accounts_and_uploads(api, saved):
    sid = api.get("/customers", tenant_id=T, q="SR/1")[1]["customers"][0]["sanction_id"]
    status, body = api.get(f"/customers/{sid}", tenant_id=T)
    assert status == 200 and body["sanction"]["full_name"] == "Asha K" and body["sanction"]["gender"] == "FEMALE"
    assert body["holders"] == []  # the borrower is the sanction row itself (holder 0)
    assert [p["phone_number"] for p in body["holder_lists"]["phones"]] == ["9000000009"]
    assert body["holder_lists"]["addresses"][0]["address_category"] == "PERMANENT"
    assert body["holder_lists"]["identifiers"][0]["id_number"] == "ABCPK1234F"
    assert [a["account_number"] for a in body["accounts"]] == ["ACC-1"]
    assert body["accounts"][0]["sanctioned_amount"] == "150000.00"
    assert body["uploads"]["1"]["file_name"] == "first.xlsx" and body["uploads"]["2"]["loaded_by"] == "asha"
    assert "sanction_id" not in body["accounts"][0] and "tenant_id" not in body["sanction"]
    assert api.get("/customers/9999", tenant_id=T)[0] == 404


def test_history_lists_what_each_upload_changed(api, saved):
    sid = api.get("/customers", tenant_id=T, q="SR/1")[1]["customers"][0]["sanction_id"]
    status, body = api.get(f"/customers/{sid}/history", tenant_id=T)
    assert status == 200 and not body["truncated"]
    changes = {(c["entity"], c["field"]): c for c in body["changes"]}
    assert changes[("dm_sanction", "full_name")]["old_value"] == "Asha Kumari"
    assert changes[("dm_sanction", "full_name")]["new_value"] == "Asha K"
    assert changes[("dm_sanction_account", "sanctioned_amount")]["entity_key"] == "ACC-1"
    assert "9000000009" in changes[("dm_sanction_phone", "*list*")]["new_value"]
    assert {c["load_id"] for c in body["changes"]} == {2} and body["uploads"]["2"]["file_name"] == "second.xlsx"
    other = api.get("/customers", tenant_id=T, q="SR/2")[1]["customers"][0]["sanction_id"]
    assert api.get(f"/customers/{other}/history", tenant_id=T)[1]["changes"] == []  # SR/2 never changed


def test_the_record_comes_with_its_workbook_layout_and_code_labels(api, saved):
    """Owner 2026-12-06: tabs follow the workbook, fields carry its headers, codes show as "Label (output code)"."""
    from canonical.schema import ref_code_translation

    t = ref_code_translation.c
    with saved.begin() as conn:
        conn.execute(delete(ref_code_translation).where(t.code_list.in_(["gender", "state_code"])))
        conn.execute(insert(ref_code_translation), [
            {"submission_type": "CONSUMER", "code_list": "gender", "code": "FEMALE", "output_code": "1",
             "is_active": True, "label": "Female"},
            {"submission_type": "CONSUMER", "code_list": "state_code", "code": "TAMIL_NADU", "output_code": "33",
             "is_active": True, "label": None},
            {"submission_type": "COMMERCIAL", "code_list": "gender", "code": "FEMALE", "output_code": "F",
             "is_active": True, "label": "Woman"},
        ])  # fmt: skip
    sanction_id = api.get("/customers", tenant_id=T, q="SR/2")[1]["customers"][0]["sanction_id"]
    status, body = api.get(f"/customers/{sanction_id}", tenant_id=T)
    assert status == 200 and body["submission_type"] == "CONSUMER"
    assert [t["title"] for t in body["layout"]["tabs"]] == ["Borrower", "Co-borrowers & guarantors"]
    borrower = body["layout"]["tabs"][0]
    gender = next(f for f in borrower["fields"] if f["name"] == "gender")
    assert gender == {"name": "gender", "label": "Gender", "from_sheet": True, "code_list": "gender", "values": {},
                      "header": "Gender (Name)", "kind": "code", "length": None}  # fmt: skip
    ids = next(t for t in borrower["tables"] if t["list"] == "identifiers")
    assert ids["columns"][0]["values"]["PAN"] == "Income Tax ID Number"
    assert body["codes"]["gender"] == {"FEMALE": "Female (1)"}  # this type's label, not commercial's
    assert body["codes"]["state_code"] == {"TAMIL_NADU": "TAMIL_NADU (33)"}  # no label: the code itself


def test_submission_entries_show_each_request_and_the_accounts_result(api, saved):
    """#253: the Submission entries tab: accepted, rejected (the rule's message) or excluded, newest request first."""
    from datetime import date

    from app.adjustments.tables import snapshot_adjustment_effect
    from app.requests.tables import submission_request
    from app.validation.tables import record_outcome, validation_finding
    from canonical.schema import extract_snapshot

    now = datetime(2026, 12, 31, 10)
    with saved.begin() as conn:
        for sid, day in ((1, 30), (2, 31)):
            conn.execute(insert(extract_snapshot).values(snapshot_id=sid, tenant_id=T, submission_type="CONSUMER",
                         as_of_date=date(2026, 11, day % 30 + 1), canonical_version="1", status="DONE",
                         created_at=now, updated_at=now))  # fmt: skip
            for bureau in ("CIBIL", "EQUIFAX"):
                conn.execute(insert(submission_request).values(batch_id=f"B{sid}", tenant_id=T, run_mode="LIVE",
                             as_of_date=date(2026, 11, 30), submission_type="CONSUMER", bureau_code=bureau,
                             snapshot_id=sid, requested_at=now, status="DONE"))  # fmt: skip
        conn.execute(insert(record_outcome), [
            dict(snapshot_id=1, account_key="ACC-1", party_key="P1", outcome="ACCEPTED", reason_rule_id=None),
            dict(snapshot_id=2, account_key="ACC-1", party_key="P1", outcome="ACCEPTED", reason_rule_id=None),
            dict(snapshot_id=2, account_key="ACC-1", party_key="P2", outcome="REJECTED", reason_rule_id="R.PAN"),
            dict(snapshot_id=2, account_key="ACC-2", party_key="P9", outcome="ACCEPTED", reason_rule_id=None),  # another sanction's
        ])  # fmt: skip
        conn.execute(insert(validation_finding).values(snapshot_id=2, rule_id="R.PAN", entity="party", account_key="ACC-1",
                     party_key="P2", outcome="REJECT_RECORD", message="PAN is not valid"))  # fmt: skip
        conn.execute(insert(snapshot_adjustment_effect).values(snapshot_id=1, adjustment_id=7, action="EXCLUDE",
                                                               account_key="ACC-1"))  # fmt: skip
    status, body = api.get("/customers/1/submissions", tenant_id=T)
    assert status == 200 and body["accounts"] == ["ACC-1"]
    assert [r["batch_id"] for r in body["requests"]] == ["B2", "B1"] and body["requests"][0]["bureaus"] == [
        "CIBIL",
        "EQUIFAX",
    ]
    assert body["requests"][0]["accounts"] == [
        {"account_number": "ACC-1", "result": "REJECTED", "message": "PAN is not valid"}
    ]
    assert body["requests"][1]["accounts"][0]["result"] == "EXCLUDED"
    assert api.get("/customers/2/submissions", tenant_id=T)[1]["requests"][0]["accounts"][0]["result"] == "ACCEPTED"


def test_ask_credit_to_fix_raise_list_and_close(api, saved, engine):
    """#253: a fix request needs a note; it is listed for the sanction and in the open list until closed with a note."""
    from sqlalchemy import select

    from app.audit import audit_event

    assert api.post("/customers/1/fix-requests", tenant_id=T, note=" ")[0] == 400
    status, out = api.post("/customers/1/fix-requests", tenant_id=T, note="PAN looks wrong", field="PAN")
    assert status == 201 and out["message"].startswith("Sent to the Credit team")
    fid = out["fix_request_id"]
    listed = api.get("/fix-requests", tenant_id=T)[1]["requests"]
    assert [(r["fix_request_id"], r["sanction_reference_number"], r["field"]) for r in listed] == [(fid, "SR/1", "PAN")]
    assert api.post(f"/fix-requests/{fid}/close", tenant_id=T)[0] == 400  # a note is needed
    assert api.post(f"/fix-requests/{fid}/close", tenant_id=T, note="corrected by upload")[0] == 200
    assert api.post(f"/fix-requests/{fid}/close", tenant_id=T, note="again")[0] == 400
    assert api.post("/fix-requests/999/close", tenant_id=T, note="x")[0] == 400
    one = api.get("/customers/1/fix-requests", tenant_id=T)[1]["requests"][0]
    assert one["state"] == "CLOSED" and one["close_note"] == "corrected by upload"
    assert api.get("/fix-requests", tenant_id=T)[1]["requests"] == []
    assert api.post("/customers/99/fix-requests", tenant_id=T, note="x")[0] == 404
    with engine.connect() as conn:
        acts = list(conn.execute(select(audit_event.c.action)).scalars())
    assert acts.count("FIX_REQUESTED") == 1 and acts.count("FIX_CLOSED") == 1
