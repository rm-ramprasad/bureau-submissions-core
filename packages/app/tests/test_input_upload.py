"""Uploading a request's input workbooks through the API (app.api.inputs)."""

import io
import sys
from datetime import date
from pathlib import Path

import pytest
from app_helpers import install_golden_views
from sqlalchemy import select
from test_api import new_request

import canonical.master.tables  # noqa: F401  (the customer tables exist in every test database, whatever runs first)
from app.audit import audit_event
from app.ports.files import LocalFileStore
from canonical.staging.tables import STAGING_TABLES, input_load
from canonical.testing import add_view_accounts

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sources" / "tests"))
from src_helpers import workbook

ACCOUNT = "000110710000006"
VALID = {
    "curr_new_account_no": ACCOUNT,
    "consumer_name": "ARIVUMANI CK",
    "date_of_birth": "23031981",
    "gender_label": "Male",
    "income_tax_id_number": "BIVPA9062Q",
    "address_line_1": "4, THULUKANATHAMMAN KOIL ST",
    "state_code_1_label": "Tamil Nadu",
    "pin_code_1": "600005",
    "account_type": "02",
    "account_type_label": "Housing Loan",
    "ownership_indicator_label": "Individual",
}
GOOD = workbook("CONSUMER", {"Consumer": [VALID, {"consumer_name": "no account number"}]})
BAD = workbook("CONSUMER", headers={"Consumer": ["Consumer Name"]})
FAILS_CHECKS = workbook("CONSUMER", {"Consumer": [{**VALID, "date_of_birth": "2404199"}]})


@pytest.fixture
def api(make_api, tmp_path, engine):
    install_golden_views(engine)  # the types are set up (their views exist)
    add_view_accounts(engine, date(2026, 9, 30), ACCOUNT)  # new_request's as-of date
    return make_api(store=LocalFileStore(tmp_path / "files"), require_inputs=True)


def upload(api, batch_id, data, name="Consumer.xlsx", submission_type="CONSUMER"):
    resp = api.client.post(
        f"/api/batches/{batch_id}/inputs/{submission_type}",
        data={"file": (io.BytesIO(data), name)},
        content_type="multipart/form-data",
    )
    return resp.status_code, resp.get_json(silent=True)


def draft(api, types=("CONSUMER",)) -> str:
    status, data = new_request(api, submit=False, submission_types=list(types))
    assert status == 201, data
    return data["batch_id"]


def test_upload_loads_the_workbook_and_shows_the_result(api, engine, tmp_path):
    batch_id = draft(api)
    status, inputs = api.get(f"/batches/{batch_id}/inputs")
    assert status == 200 and inputs["is_draft"] is True
    assert inputs["inputs"] == [
        {"submission_type": "CONSUMER", "needs_workbook": True, "on_customer_tables": False, "latest": None}
    ]
    status, data = upload(api, batch_id, GOOD)
    assert status == 201 and "loaded and checked: 1 rows from 1 sheet(s)" in data["message"]
    assert "1 warning(s)" in data["message"]
    latest = data["latest"]
    assert latest["status"] == "LOADED" and latest["row_counts"] == {"Consumer": 1}
    assert latest["file_name"] == "Consumer.xlsx" and latest["loaded_by"] == "internal-user"
    assert [i["code"] for i in latest["issues"]] == ["KEY_MISSING"]
    with engine.connect() as conn:
        load = conn.execute(select(input_load)).one()
        assert load.batch_id == batch_id and load.file_uri.endswith(".xlsx")
        (row,) = conn.execute(select(STAGING_TABLES["CONSUMER"]["Consumer"])).all()
        assert row.consumer_name == "ARIVUMANI CK" and row.load_id == load.load_id
        assert conn.execute(select(audit_event.c.action).where(audit_event.c.action == "INPUT_UPLOADED")).scalar()
    stored = list((tmp_path / "files").rglob("*.xlsx"))
    assert len(stored) == 1 and stored[0].read_bytes() == GOOD and f"{batch_id}" in str(stored[0])
    assert api.get(f"/batches/{batch_id}/inputs")[1]["inputs"][0]["latest"]["load_id"] == load.load_id


def test_a_bad_workbook_is_refused_and_shown(api):
    batch_id = draft(api)
    status, data = upload(api, batch_id, BAD)
    assert status == 422 and "missing column" in data["message"]
    assert data["latest"]["status"] == "FAILED" and data["latest"]["issues"][0]["code"] == "COLUMN_MISSING"


@pytest.mark.parametrize(
    "name, data, error",
    [
        ("Consumer.csv", GOOD, ".xlsx"),
        ("Consumer.xlsx", b"", "empty"),
        ("", GOOD, "Choose the workbook"),
    ],
)
def test_upload_checks_the_file(api, name, data, error):
    status, body = upload(api, draft(api), data, name=name)
    assert status == 400 and error in body["error"]


def test_upload_size_limit_is_only_for_this_route(api):
    batch_id = draft(api)
    assert upload(api, batch_id, b"x" * (26 * 1024 * 1024))[0] == 413
    big = api.client.post(
        f"/api/batches/{batch_id}/exceptions/exclude",
        data=b"{" + b" " * (2 * 1024 * 1024) + b"}",
        content_type="application/json",
    )
    assert big.status_code == 413  # the rest of the API keeps 1 MB


def test_submit_needs_a_loaded_workbook_for_every_type(api, dispatcher):
    batch_id = draft(api, ("CONSUMER", "COMMERCIAL"))
    status, err = api.post(f"/batches/{batch_id}/submit")
    assert status == 409 and "Consumer" in err["error"] and "Commercial" in err["error"]
    assert dispatcher.dispatched == []
    upload(api, batch_id, GOOD)
    upload(api, batch_id, BAD)  # the latest upload counts: failed
    assert "Consumer" in api.post(f"/batches/{batch_id}/submit")[1]["error"]
    upload(api, batch_id, GOOD)
    assert upload(api, batch_id, workbook("COMMERCIAL"), "Commercial.xlsx", "COMMERCIAL")[0] == 201
    status, _ = api.post(f"/batches/{batch_id}/submit")
    assert status == 200 and len(dispatcher.dispatched) == 2


def test_uploads_are_locked_after_submit(api):
    batch_id = draft(api)
    upload(api, batch_id, GOOD)
    assert api.post(f"/batches/{batch_id}/submit")[0] == 200
    status, err = upload(api, batch_id, GOOD)
    assert status == 409 and "locked" in err["error"]
    assert api.get(f"/batches/{batch_id}/inputs")[1]["is_draft"] is False


def test_unknown_request_or_type(api):
    assert upload(api, "nope", GOOD)[0] == 404
    batch_id = draft(api)
    assert upload(api, batch_id, GOOD, submission_type="COMMERCIAL")[0] == 404
    assert api.get("/batches/nope/inputs")[0] == 404


def test_the_requirement_can_be_switched_off(make_api, engine):
    install_golden_views(engine)
    api = make_api(require_inputs=False)
    batch_id = draft(api)
    assert api.post(f"/batches/{batch_id}/submit")[0] == 200


def test_blocking_data_quality_problems_stop_the_request_until_fixed(api, dispatcher):
    batch_id = draft(api)
    status, data = upload(api, batch_id, FAILS_CHECKS)
    assert status == 422 and "fail blocking data-quality checks" in data["message"]
    latest = data["latest"]
    assert latest["status"] == "DQ_FAILED" and latest["row_counts"] == {"Consumer": 1}
    dq = [i for i in latest["issues"] if i["code"] == "DQ.DATE_FORMAT"]
    assert dq and dq[0]["severity"] == "ERROR" and dq[0]["source_row"] == 2 and dq[0]["column_name"] == "date_of_birth"
    group = next(g for g in latest["summary"] if g["code"] == "DQ.DATE_FORMAT")  # the per-check summary
    assert (group["severity"], group["sheet"], group["column"], group["count"]) == (
        "ERROR",
        "Consumer",
        "date_of_birth",
        1,
    )
    assert group["title"] == "Date is not valid" and group["rows"][0]["row"] == 2
    assert latest["summary"][0]["severity"] == "ERROR"  # blocking checks first
    status, err = api.post(f"/batches/{batch_id}/submit")
    assert status == 409 and "data-quality checks" in err["error"] and dispatcher.dispatched == []
    assert upload(api, batch_id, GOOD)[0] == 201  # corrected workbook
    assert api.post(f"/batches/{batch_id}/submit")[0] == 200


# ---------------------------------------------------------------- Uploads page (ADR 0002 PR 7)
def upload_page(api, data, as_of="2026-09-30", name="Consumer.xlsx", submission_type="CONSUMER"):
    resp = api.client.post(
        f"/api/uploads/{submission_type}",
        data={"file": (io.BytesIO(data), name), "as_of_date": as_of, "tenant_id": "nbfc_001"},
        content_type="multipart/form-data",
    )
    return resp.status_code, resp.get_json(silent=True)


def confirm(api, load_id):
    """Confirm a waiting upload as its uploader does: preview (for the marker), then confirm."""
    status, body = api.get(f"/uploads/{load_id}/preview", tenant_id="nbfc_001")
    assert status == 200, body
    return api.post(f"/uploads/{load_id}/confirm", tenant_id="nbfc_001", marker=body["marker"])


def upload_and_confirm(api, data):
    """Upload on the Uploads page (it waits for confirmation), then confirm: (status, confirm response)."""
    status, out = upload_page(api, data)
    assert status == 202 and out["upload"]["stage"] == "WAITING", out
    return confirm(api, out["upload"]["load_id"])


def test_an_upload_on_the_uploads_page_is_checked_and_kept_for_its_date(api, engine):
    status, data = upload_page(api, GOOD)
    assert status == 202 and "source views" in data["message"]  # consumer is still on the source views
    u = data["upload"]
    today = date.today().isoformat()  # no date asked: the upload date (owner 2026-11-12)
    assert (u["status"], u["as_of_date"], u["applied_at"], u["source"]) == ("LOADED", today, None, "views")
    with engine.connect() as conn:
        load = conn.execute(select(input_load)).one()
    assert load.batch_id is None and load.as_of_date == date.today()
    _, listed = api.get("/uploads", tenant_id="nbfc_001")
    assert [x["load_id"] for x in listed["uploads"]] == [u["load_id"]]
    assert {t["submission_type"] for t in listed["types"]} == {"CONSUMER", "COMMERCIAL", "MFI"}
    with engine.connect() as conn:
        assert conn.execute(select(audit_event.c.action).where(audit_event.c.action == "DATA_UPLOADED")).scalar()


def test_a_type_on_the_customer_tables_saves_the_upload_and_its_requests_need_no_workbook(api, engine):
    from app.configstore import settings as S
    from canonical.master.tables import dm_sanction

    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    status, data = upload_page(api, GOOD)
    assert status == 202 and "confirm" in data["message"] and not data["upload"]["applied_at"]
    with engine.connect() as conn:
        assert conn.execute(select(dm_sanction)).first() is None  # waits for the uploader
    status, data = confirm(api, data["upload"]["load_id"])
    assert status == 200 and "saved in the customer tables" in data["message"], data
    assert data["upload"]["stage"] == "DONE"
    assert data["upload"]["applied_at"] and "accounts" in data["upload"]["apply_summary"]
    with engine.connect() as conn:
        assert conn.execute(select(dm_sanction)).first() is not None
    batch_id = draft(api)
    _, inputs = api.get(f"/batches/{batch_id}/inputs")
    assert inputs["inputs"][0]["needs_workbook"] is False and inputs["inputs"][0]["on_customer_tables"] is True
    assert api.post(f"/batches/{batch_id}/submit")[0] == 200  # no workbook of its own needed


def test_blocking_checks_or_a_bad_file_save_nothing(api, engine):
    from app.configstore import settings as S
    from canonical.master.tables import dm_sanction

    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    status, data = upload_page(api, FAILS_CHECKS)
    assert status == 202 and "blocking data-quality checks" in data["message"] and not data["upload"]["applied_at"]
    status, data = upload_page(api, BAD)
    assert status == 202 and data["upload"]["status"] == "FAILED" and "not loaded" in data["message"]
    with engine.connect() as conn:
        assert conn.execute(select(dm_sanction)).first() is None


def test_an_upload_the_customer_tables_refuse_keeps_the_reason(api, engine, monkeypatch):
    from app.configstore import settings as S
    from canonical.master.apply import UploadConflict

    def refuse(*_a, **_k):
        raise UploadConflict("Customer C1 appears twice in the upload with different values")

    monkeypatch.setattr("sources.master_load.load_upload", refuse)
    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    status, data = upload_and_confirm(api, GOOD)
    assert status == 200 and "appears twice" in data["message"] and not data["upload"]["applied_at"]
    assert "not saved in the customer tables" in data["message"]
    _, listed = api.get("/uploads", tenant_id="nbfc_001")
    assert (
        listed["uploads"][0]["apply_summary"]
        == "Not saved: Customer C1 appears twice in the upload with different values"
    )


def test_an_upload_with_no_sanction_is_not_shown_as_saved(api, engine, monkeypatch):
    """Upload 67 (2026-12-04): nothing reached the customer tables, yet the page said "Saved ... 0 added"."""
    from app.configstore import settings as S
    from canonical.master.apply import ApplyResult

    monkeypatch.setattr("sources.master_load.load_upload", lambda *_a, **_k: ApplyResult())
    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    status, data = upload_and_confirm(api, GOOD)
    assert status == 200 and not data["upload"]["applied_at"] and "not saved in the customer tables" in data["message"]
    _, listed = api.get("/uploads", tenant_id="nbfc_001")
    assert listed["uploads"][0]["apply_summary"].startswith("Not saved: the upload has no sanction with a borrower")


def test_a_database_error_while_saving_is_shown_and_kept_in_plain_words(api, engine, monkeypatch):
    """Upload 50 (2026-11-12): the database refused an account row; the page said nothing. Now it says why."""
    from app.configstore import settings as S

    class DBError(Exception):
        orig = Exception(
            "23000",
            "[23000] [Microsoft][ODBC Driver 18 for SQL Server][SQL Server]Cannot insert the "
            "value NULL into column 'x', table 'rarfinmisdb.automn.dm_sanction_account'; column does not "
            "allow nulls. INSERT fails. (515) (SQLExecDirectW)",
        )  # fmt: skip (as pyodbc gives it)

    def fail(*_a, **_k):
        raise DBError("wrapped")

    monkeypatch.setattr("sources.master_load.load_upload", fail)
    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    status, data = upload_and_confirm(api, GOOD)
    reason = ("Cannot insert the value NULL into column 'x', table 'rarfinmisdb.automn.dm_sanction_account'; "
              "column does not allow nulls. INSERT fails.")  # fmt: skip
    assert status == 200 and data["message"].endswith(reason) and "not saved in the customer tables" in data["message"]
    _, listed = api.get("/uploads", tenant_id="nbfc_001")
    assert listed["uploads"][0]["apply_summary"] == f"Not saved: {reason}"
    with engine.connect() as conn:
        details = conn.execute(select(audit_event.c.details).where(audit_event.c.action == "UPLOAD_CONFIRMED")).scalar()
    assert reason in details  # the audit trail has it too


def test_an_upload_that_never_finished_shows_as_interrupted(api, engine):
    from datetime import datetime, timedelta

    from sqlalchemy import update

    from app.configstore import settings as S

    upload_page(api, GOOD)
    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    with engine.begin() as conn:  # as if the worker had stopped while saving, 20 minutes ago
        conn.execute(update(input_load).values(stage="SAVING", stage_at=datetime.now() - timedelta(minutes=20)))
    _, listed = api.get("/uploads", tenant_id="nbfc_001")
    u = listed["uploads"][0]
    assert "interrupted" in u["apply_summary"] and u["stage"] == "DONE"


def test_a_queued_upload_is_received_at_once_and_processed_by_the_worker(api, engine, dispatcher, tmp_path,
                                                                        monkeypatch):  # fmt: skip
    """With a queue (Azure), the request only records the upload; the worker loads, checks and saves it, and the page
    follows its stage."""
    from app.ports.files import LocalFileStore
    from app.ports.jobs import upload_id_from_message, upload_message
    from app.uploadjobs import process_upload

    sent: list[int] = []
    monkeypatch.setattr(type(dispatcher), "dispatch_upload", lambda self, load_id: sent.append(load_id),
                        raising=False)  # fmt: skip
    store = LocalFileStore(tmp_path)  # the API's store (make_api)
    status, data = upload_page(api, GOOD)
    u = data["upload"]
    assert status == 202 and sent == [u["load_id"]] and u["stage"] == "RECEIVED" and "received" in data["message"]
    _, one = api.get(f"/uploads/{u['load_id']}", tenant_id="nbfc_001")
    assert one["upload"]["stage"] == "RECEIVED"
    assert upload_id_from_message(upload_message(u["load_id"])) == u["load_id"]
    done = process_upload(engine, store, u["load_id"])  # the worker
    assert done.ran and done.ok
    assert not process_upload(engine, store, u["load_id"]).ran  # a second delivery does nothing
    _, one = api.get(f"/uploads/{u['load_id']}", tenant_id="nbfc_001")
    assert (one["upload"]["stage"], one["upload"]["status"]) == ("DONE", "LOADED")
    assert api.get("/uploads/999999", tenant_id="nbfc_001")[0] == 404


def test_the_details_page_lists_every_issue_and_what_the_save_left_out(api, engine, monkeypatch):
    from app.configstore import settings as S
    from canonical.master.apply import ApplyResult

    def saved(*_a, **_k):
        return ApplyResult(sanctions_added=2, accounts_added=3, items=[
            {"code": "NO_BORROWER", "account_number": "A9", "sanction_reference_number": "SR/9",
             "message": "Not saved: its sanction has no borrower (no BS row in the workbook)"}])  # fmt: skip

    monkeypatch.setattr("sources.master_load.load_upload", saved)
    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    _, data = upload_and_confirm(api, GOOD)
    u = data["upload"]
    assert u["applied_at"] and "1 account(s) not saved" in u["apply_summary"] and u["not_saved"] == 1
    _, listed = api.get("/uploads", tenant_id="nbfc_001")
    row = listed["uploads"][0]
    assert {"dq_errors", "dq_warnings", "not_saved"} <= set(row) and "all_issues" not in row  # the list stays small
    _, one = api.get(f"/uploads/{u['load_id']}", tenant_id="nbfc_001", details=1)
    d = one["upload"]
    assert d["save_items"] == [{"code": "NO_BORROWER", "sanction_reference_number": "SR/9", "account_number": "A9",
                                "message": "Not saved: its sanction has no borrower (no BS row in the workbook)"}]  # fmt: skip
    assert isinstance(d["all_issues"], list) and d["detail_limit"] == 20000


def test_a_failed_save_is_an_item_on_the_details_page(api, engine, monkeypatch):
    from app.configstore import settings as S

    def fail(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr("sources.master_load.load_upload", fail)
    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    _, data = upload_and_confirm(api, GOOD)
    _, one = api.get(f"/uploads/{data['upload']['load_id']}", tenant_id="nbfc_001", details=1)
    assert one["upload"]["not_saved"] == 1
    assert [(i["code"], i["message"]) for i in one["upload"]["save_items"]] == [
        ("SAVE_FAILED", "Nothing was saved: boom")
    ]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"name": "Consumer.csv"}, ".xlsx"),
        ({"submission_type": "NOPE"}, "has no input workbook"),
    ],
)
def test_upload_page_input_is_checked(api, kwargs, message):
    status, data = upload_page(api, GOOD, **kwargs)
    assert status in (400, 404) and message in data["error"]


# ---------------------------------------------------------------- preview (owner 2026-12-01: see before saving)
def test_the_preview_compares_a_loaded_upload_with_the_customer_tables_and_saves_nothing(api, engine):
    from app.configstore import settings as S
    from canonical.master.tables import dm_sanction

    _, data = upload_page(api, GOOD)  # on the source views: loaded, not saved
    load_id = data["upload"]["load_id"]
    status, _ = api.get(f"/uploads/{load_id}/preview", tenant_id="nbfc_001")
    assert status == 409  # not a type on the customer tables
    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    status, body = api.get(f"/uploads/{load_id}/preview", tenant_id="nbfc_001")
    assert status == 200, body
    p = body["preview"]
    assert p["counts"]["sanctions_added"] > 0 and p["counts"]["values_changed"] == 0
    assert p["changes_total"] == len(p["changes"]) and {c["kind"] for c in p["changes"]} == {"ADDED"}
    with engine.connect() as conn:
        assert conn.execute(select(dm_sanction)).first() is None  # nothing saved


def test_the_preview_after_saving_the_same_file_shows_no_changes(api, engine):
    from app.configstore import settings as S

    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    _, data = upload_and_confirm(api, GOOD)
    status, body = api.get(f"/uploads/{data['upload']['load_id']}/preview", tenant_id="nbfc_001")
    assert status == 200 and body["preview"]["changes"] == [] and body["preview"]["counts"]["values_changed"] == 0


def test_a_consumer_preview_has_no_data_quality_section(api, engine):
    from app.configstore import settings as S

    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    _, data = upload_page(api, GOOD)
    status, body = api.get(f"/uploads/{data['upload']['load_id']}/preview", tenant_id="nbfc_001")
    assert status == 200 and "quality" not in body["preview"] and "findings" not in body["preview"]
    status, body = api.get(f"/uploads/{data['upload']['load_id']}/preview/quality", tenant_id="nbfc_001")
    assert status == 200 and body["quality"] is None


def test_the_preview_shows_the_data_quality_checks_for_the_upload(api, engine, monkeypatch):
    """Commercial: the Data quality page's checks, as JSON the page shows (owner 2026-12-21, warnings only)."""
    from datetime import datetime as dt

    from app.api import uploads as U
    from app.configstore import settings as S
    from sources.quality import SanctionFinding, SanctionRef, UploadFindings

    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    _, data = upload_page(api, GOOD)
    ref = SanctionRef(7, "500/2025-26", "ORANGE RETAIL", "Commercial.xlsx", dt(2026, 12, 21))
    dup = SanctionFinding(ref, "GS", "Guarantor listed more than once", "Ravi ABCPR1234F", "2 GS rows; keep one.")
    monkeypatch.setattr(U, "preview_quality", lambda engine, row: UploadFindings(duplicate_guarantors=[dup]))
    status, body = api.get(f"/uploads/{data['upload']['load_id']}/preview/quality", tenant_id="nbfc_001")
    assert status == 200, body
    quality = body["quality"]
    assert quality["total"] == 1
    assert [(c["code"], c["count"]) for c in quality["checks"]] == [
        ("SAME_BORROWER", 0), ("DUPLICATE_GUARANTOR", 1), ("RELATIONSHIP_NOT_ALLOWED", 0),
    ]  # fmt: skip
    assert quality["checks"][1]["findings"][0]["reference"] == "500/2025-26"


def test_the_preview_needs_a_loaded_upload_of_this_tenant(api, engine):
    assert api.get("/uploads/999/preview", tenant_id="nbfc_001")[0] == 404
    _, data = upload_page(api, b"not a workbook")
    assert api.get(f"/uploads/{data['upload']['load_id']}/preview", tenant_id="nbfc_001")[0] == 409


def test_preview_values_are_shown_as_plain_text():
    from datetime import datetime as dt
    from decimal import Decimal

    from app.uploadjobs import _plain

    assert _plain(date(2026, 1, 2)) == "2026-01-02" and _plain(Decimal("1.50")) == "1.50"
    assert _plain(dt(2026, 1, 2, 3)) == "2026-01-02T03:00:00" and _plain(None) is None
    assert _plain([{"d": date(2026, 1, 2), "n": 5}]) == [{"d": "2026-01-02", "n": 5}]


# ---------------------------------------------------------------- confirm / discard (owner 2026-12-01)
def _master(engine):
    from app.configstore import settings as S

    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")


def _saved(engine) -> bool:
    from canonical.master.tables import dm_sanction

    with engine.connect() as conn:
        return conn.execute(select(dm_sanction)).first() is not None


def test_a_waiting_upload_is_not_interrupted_and_a_confirm_saves_it_once(api, engine):
    from datetime import datetime, timedelta

    from sqlalchemy import update

    _master(engine)
    _, data = upload_page(api, GOOD)
    load_id = data["upload"]["load_id"]
    with engine.begin() as conn:  # waiting an hour is fine: no time limit
        conn.execute(update(input_load).values(stage_at=datetime.now() - timedelta(hours=1)))
    _, one = api.get(f"/uploads/{load_id}", tenant_id="nbfc_001")
    assert one["upload"]["stage"] == "WAITING" and not one["upload"]["apply_summary"]
    _, listed = api.get("/uploads", tenant_id="nbfc_001")
    assert listed["uploads"][0]["stage"] == "WAITING"
    status, body = api.get(f"/uploads/{load_id}/preview", tenant_id="nbfc_001")
    assert api.post(f"/uploads/{load_id}/confirm", tenant_id="nbfc_001", marker=body["marker"])[0] == 200
    assert _saved(engine)
    status, again = api.post(f"/uploads/{load_id}/confirm", tenant_id="nbfc_001", marker=body["marker"])
    assert status == 409 and "not waiting" in again["error"]  # a double click saves once
    with engine.connect() as conn:
        assert conn.execute(select(audit_event.c.action).where(audit_event.c.action == "UPLOAD_CONFIRMED")).scalar()


def test_discarding_saves_nothing_and_says_why(api, engine):
    _master(engine)
    _, data = upload_page(api, GOOD)
    load_id = data["upload"]["load_id"]
    status, out = api.post(f"/uploads/{load_id}/discard", tenant_id="nbfc_001", left=True)
    assert status == 200 and "nothing was saved" in out["message"]
    assert not _saved(engine)
    _, one = api.get(f"/uploads/{load_id}", tenant_id="nbfc_001")
    assert one["upload"]["stage"] == "DONE"
    assert one["upload"]["apply_summary"] == "Not saved: discarded: the uploader left the page without confirming"
    status, _ = api.post(f"/uploads/{load_id}/confirm", tenant_id="nbfc_001", marker="")
    assert status == 409  # it cannot be confirmed later
    with engine.connect() as conn:
        assert conn.execute(select(audit_event.c.action).where(audit_event.c.action == "UPLOAD_DISCARDED")).scalar()


def test_a_newer_upload_of_the_type_discards_the_waiting_one(api, engine):
    _master(engine)
    _, first = upload_page(api, GOOD)
    _, second = upload_page(api, GOOD)
    _, one = api.get(f"/uploads/{first['upload']['load_id']}", tenant_id="nbfc_001")
    assert one["upload"]["stage"] == "DONE" and "newer upload" in one["upload"]["apply_summary"]
    assert second["upload"]["stage"] == "WAITING"


def test_a_confirm_after_another_save_is_refused_and_the_upload_still_waits(api, engine):
    _master(engine)
    _, first = upload_page(api, GOOD)
    first_id = first["upload"]["load_id"]
    _, preview = api.get(f"/uploads/{first_id}/preview", tenant_id="nbfc_001")
    from sqlalchemy import update

    from canonical.db import utcnow

    with engine.begin() as conn:  # as if another upload had been saved after the preview was shown
        conn.execute(update(input_load).where(input_load.c.load_id != first_id).values(applied_at=utcnow()))
        conn.execute(input_load.insert().values(tenant_id="nbfc_001", submission_type="COMMERCIAL", file_name="x",
                                                file_uri="x", sha256="x", status="LOADED", loaded_by="other",
                                                loaded_at=utcnow(), applied_at=utcnow(), stage="DONE"))  # fmt: skip
    status, out = api.post(f"/uploads/{first_id}/confirm", tenant_id="nbfc_001", marker=preview["marker"])
    assert status == 409 and "Review the changes again" in out["error"]
    assert not _saved(engine)
    _, one = api.get(f"/uploads/{first_id}", tenant_id="nbfc_001")
    assert one["upload"]["stage"] == "WAITING"
    assert confirm(api, first_id)[0] == 200 and _saved(engine)  # a fresh preview, then it saves


def test_only_the_uploader_can_confirm_or_discard(api, engine):
    from sqlalchemy import update

    _master(engine)
    _, data = upload_page(api, GOOD)
    load_id = data["upload"]["load_id"]
    with engine.begin() as conn:
        conn.execute(update(input_load).values(loaded_by="someone-else"))
    assert api.post(f"/uploads/{load_id}/confirm", tenant_id="nbfc_001", marker="")[0] == 403
    assert api.post(f"/uploads/{load_id}/discard", tenant_id="nbfc_001")[0] == 403
    assert api.post("/uploads/999/discard", tenant_id="nbfc_001")[0] == 404
    assert not _saved(engine)


def test_a_type_on_the_source_views_does_not_wait(api, engine):
    _, data = upload_page(api, GOOD)
    assert data["upload"]["stage"] == "DONE"


def test_issue_titles_drop_the_row_and_its_record():
    from app.api.inputs import _title

    assert (
        _title(
            "RS row 187 (Sanction Reference Number E003, Full Name A (P) LTD): The related party needs a name "
            "(Full Name and Business Entity Name are all empty)"
        )
        == "The related party needs a name"
    )
    assert _title("row 12: Gender is not a known label ('F')") == "Gender is not a known label"


def test_a_commercial_preview_runs_the_data_quality_checks_on_the_upload(engine, monkeypatch):
    from types import SimpleNamespace

    from app.uploadjobs import preview_quality, preview_upload
    from canonical.master.apply import PersonIn, SanctionIn
    from sources import master_load

    new = SanctionIn("500/2025-26", PersonIn("ENTITY", {"full_name": "ORANGE RETAIL"}),
                     guarantors=[{"related_key": "GS-1", "full_name": "Ravi", "pan": "ABCPR1234F"},
                                 {"related_key": "GS-2", "full_name": "Ravi K", "pan": "ABCPR1234F"}])  # fmt: skip
    monkeypatch.setattr(master_load, "master_inputs", lambda *_a: ([new], []))
    row = SimpleNamespace(tenant_id="nbfc_001", submission_type="COMMERCIAL", load_id=1)
    out = preview_upload(engine, row)
    assert out["counts"]["sanctions_added"] == 1 and "findings" not in out
    (dup,) = preview_quality(engine, row).duplicate_guarantors
    assert dup.sanction.reference == "500/2025-26"


def test_a_key_problem_holds_back_only_that_account_and_says_what_to_fix(api, engine):
    """Linkage step 2 (owner 2026-12-21): an account number typed as a number holds back that account only; the rest
    is saved and the details page lists the held one with the fix."""
    from app.configstore import settings as S
    from canonical.master.tables import dm_sanction

    S.put(engine, "nbfc_001", "data_source", {"CONSUMER": "master"}, "admin")
    data = workbook("CONSUMER", {"Consumer": [VALID, {**VALID, "curr_new_account_no": 110710000099}]})
    status, out = upload_page(api, data)
    assert status == 202 and out["upload"]["stage"] == "WAITING", out  # a HOLD is not a blocking problem
    load_id = out["upload"]["load_id"]
    _, preview = api.get(f"/uploads/{load_id}/preview", tenant_id="nbfc_001")
    assert preview["preview"]["counts"]["sanctions_added"] > 0  # the rest (test views: the golden accounts)
    assert [i["code"] for i in preview["preview"]["items"]] == ["KEY_NOT_TEXT"]
    _, done = confirm(api, load_id)
    assert "1 held back for a key problem" in done["upload"]["apply_summary"]
    with engine.connect() as conn:
        saved = set(conn.execute(select(dm_sanction.c.sanction_reference_number)).scalars())
    assert saved and "110710000099" not in saved
    _, one = api.get(f"/uploads/{load_id}", tenant_id="nbfc_001", details=1)
    (item,) = one["upload"]["save_items"]
    assert (item["code"], item["account_number"]) == ("KEY_NOT_TEXT", "110710000099")
    assert "format the column as Text" in item["message"]
