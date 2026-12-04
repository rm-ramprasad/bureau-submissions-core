"""Owner 2026-11-30: a validation with 0 records fails with a reason, instead of "Succeeded" and empty bureau files
(production, 30-11-2026: the LMS procedure returned no rows for the day)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from app.pipeline import views
from app.pipeline.views import EmptySnapshotError, ViewsPipeline
from canonical.lms_cr import FetchResult
from sources.extract import ExtractResult

AS_OF = date(2026, 11, 30)


class Snapshots:
    def __init__(self) -> None:
        self.failed: list[tuple[int, str]] = []

    def mark_failed(self, snapshot_id: int, message: str) -> None:
        self.failed.append((snapshot_id, message))


def build(monkeypatch, *, lms_rows: int | None, accounts: int, unlinked=()):
    fetched = None if lms_rows is None else FetchResult("CONSUMER", AS_OF, date(2026, 10, 31), lms_rows)
    monkeypatch.setattr(views, "fetch_cr", lambda *a, **k: fetched)
    monkeypatch.setattr(views, "loaded_workbook", lambda *a, **k: None)
    monkeypatch.setattr(ViewsPipeline, "_compiled", staticmethod(lambda *a, **k: SimpleNamespace(version="views-1")))
    monkeypatch.setattr(ViewsPipeline, "_unlinked", staticmethod(lambda *a, **k: list(unlinked)))
    monkeypatch.setattr(views, "add_warnings", lambda *a: None)
    monkeypatch.setattr(views, "run_extract", lambda **k: ExtractResult(7, "v1", {"account": accounts, "party": 0}))
    validated = []
    monkeypatch.setattr(views, "load_rule_set", lambda *a, **k: None)
    monkeypatch.setattr(views, "validate_snapshot", lambda *a, **k: validated.append(a[2]) or "summary")
    services = SimpleNamespace(source_engine=None, app_engine=None, snapshots=Snapshots())
    request = SimpleNamespace(batch_id="b", submission_type="CONSUMER", as_of_date=AS_OF)
    tenant = SimpleNamespace(tenant_id="nbfc_001")
    run = lambda: ViewsPipeline(lambda *a: []).build_snapshot(services, tenant, request, "worker")  # noqa: E731
    return run, services.snapshots, validated


def test_no_lms_rows_fails_with_the_reason(monkeypatch):
    run, snapshots, validated = build(monkeypatch, lms_rows=0, accounts=0)
    with pytest.raises(EmptySnapshotError, match="LMS procedure returned 0 rows") as exc:
        run()
    assert "No loans for 30-11-2026" in str(exc.value)
    assert snapshots.failed == [(7, str(exc.value))] and validated == []  # never validated, so never generated


def test_lms_rows_but_no_matching_accounts_fails_too(monkeypatch):
    run, snapshots, _ = build(monkeypatch, lms_rows=12, accounts=0)
    with pytest.raises(EmptySnapshotError, match="the snapshot has 0 records"):
        run()
    assert snapshots.failed[0][0] == 7


def test_a_type_without_an_lms_procedure_fails_on_an_empty_snapshot(monkeypatch):
    run, _, _ = build(monkeypatch, lms_rows=None, accounts=0)
    with pytest.raises(EmptySnapshotError, match="the snapshot has 0 records"):
        run()


def test_a_snapshot_with_records_is_validated(monkeypatch):
    run, snapshots, validated = build(monkeypatch, lms_rows=0, accounts=3)  # e.g. positions from an LMS upload
    assert run() == (7, "summary") and validated == [7] and snapshots.failed == []


UNLINKED = [("000110410000080", "F012202526"), ("000110410000081", "F012202526")]


def test_lms_accounts_without_an_uploaded_sanction_say_so(monkeypatch):
    """Owner 2026-12-04 (#120): commercial accounts come from the LMS, joined to the uploaded sanctions."""
    run, _, _ = build(monkeypatch, lms_rows=2, accounts=0, unlinked=UNLINKED)
    with pytest.raises(EmptySnapshotError, match="the LMS has 2 account") as exc:
        run()
    assert "none of their sanctions is in the customer tables (e.g. F012202526)" in str(exc.value)


def test_accounts_left_out_are_warnings_on_the_request(monkeypatch):
    import app.pipeline.views as v

    run, _, _ = build(monkeypatch, lms_rows=5, accounts=3, unlinked=UNLINKED)
    calls: list = []
    monkeypatch.setattr(v, "add_warnings", lambda *a: calls.append(a))
    assert run() == (7, "summary")
    ((_, sid, rule, entity, rows),) = calls
    assert (sid, rule, entity) == (7, "LMS.NO_SANCTION", "account")
    assert [r["account_key"] for r in rows] == ["000110410000080", "000110410000081"]
    assert "not reported" in rows[0]["message"] and rows[0]["value"] == "F012202526"
