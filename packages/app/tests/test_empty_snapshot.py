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


def build(monkeypatch, *, lms_rows: int | None, accounts: int):
    fetched = None if lms_rows is None else FetchResult("CONSUMER", AS_OF, date(2026, 10, 31), lms_rows)
    monkeypatch.setattr(views, "fetch_cr", lambda *a, **k: fetched)
    monkeypatch.setattr(views, "loaded_workbook", lambda *a, **k: None)
    monkeypatch.setattr(ViewsPipeline, "_compiled", staticmethod(lambda *a, **k: None))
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
