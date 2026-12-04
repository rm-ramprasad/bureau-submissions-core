"""The standard pipeline: the type's source views -> canonical snapshot (with the request's exclusions and
overrides) -> the client's rule set, validated by the core -> the type's files per bureau. A type only supplies its
file writer (app.types.<type>.file)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from app.adjustments.extract import SqlAdjustments
from app.bureaus import BureauProfile
from app.pipeline.base import Services
from app.requests import RequestResult, SubmissionRequest
from app.validation.run import ValidationSummary, add_warnings, validate_snapshot
from app.validation.settings import load_rule_set
from bureau_core.formats.tudf.engine import FileStats
from canonical.lms_cr import fetch_cr
from canonical.snapshot import Snapshot
from canonical.staging.loads import loaded_workbook
from canonical.tenants import Tenant
from sources.extract import Adjustments, run_extract
from sources.views import CompiledViews, compile_views

# (services, request, snapshot, bureau, created) -> [(file key or None, content, stats)]: one or more files
FileWriter = Callable[
    [Services, SubmissionRequest, Snapshot, BureauProfile, datetime], list[tuple[str | None, bytes, FileStats]]
]


UNLINKED_RULE = "LMS.NO_SANCTION"  # an LMS account whose sanction is not in the customer tables (left out)
MAX_UNLINKED = 1000  # findings listed per request


class EmptySnapshotError(RuntimeError):
    """A validation with nothing to report: it fails instead of producing empty bureau files (owner 2026-11-30)."""


class ViewsPipeline:
    def __init__(self, write_file: FileWriter) -> None:
        self.write_file = write_file

    def build_snapshot(
        self,
        services: Services,
        tenant: Tenant,
        request: SubmissionRequest,
        owner: str,
        *,
        load_id: int | None = None,
        adjustments: Adjustments | None = None,
    ) -> tuple[int, ValidationSummary]:
        """`load_id` / `adjustments` default to the request's upload and its own exclusions and overrides (the parity
        check passes an old request's upload and frozen adjustments)."""
        if load_id is None:
            load_id = loaded_workbook(services.app_engine, request.batch_id, request.submission_type)
        # the LMS's figures for the date, from its procedure (owner 2026-11-16): read by the source views
        fetched = fetch_cr(
            services.source_engine, services.app_engine, str(request.submission_type), request.as_of_date, by=owner
        )
        compiled = self._compiled(services, tenant, request, load_id)
        unlinked = self._unlinked(services, tenant, request, compiled)
        extract = run_extract(
            tenant=tenant,
            compiled=compiled,
            submission_type=request.submission_type,
            as_of_date=request.as_of_date,
            app_engine=services.app_engine,
            source_engine=services.source_engine,
            snapshots=services.snapshots,
            owner=owner,
            batch_id=request.batch_id,
            load_id=load_id,
            adjustments=adjustments or SqlAdjustments(services.app_engine),
        )
        if not extract.row_counts.get("account"):  # owner 2026-11-30: never an empty run that "succeeds"
            day = f"{request.as_of_date:%d-%m-%Y}"
            message = (
                f"No loans for {day}: the LMS procedure returned 0 rows for this date. "
                "Try again once the LMS has the day's figures."
                if fetched is not None and fetched.rows == 0
                else f"No loans for {day}: the LMS has {len(unlinked)} account(s) for this date, but none of their "
                f"sanctions is in the customer tables (e.g. {', '.join(sorted({r for _, r in unlinked})[:3])}). "
                "Upload the workbook with these Sanction Reference Numbers, then try again."
                if unlinked
                else f"No loans for {day}: the snapshot has 0 records (no account has both customer data and "
                "LMS figures for this date)."
            )
            services.snapshots.mark_failed(extract.snapshot_id, message)
            raise EmptySnapshotError(message)
        rules = load_rule_set(services.app_engine, tenant.tenant_id, request.submission_type)
        result = validate_snapshot(services.app_engine, services.snapshots, extract.snapshot_id, rules)
        add_warnings(
            services.app_engine,
            extract.snapshot_id,
            UNLINKED_RULE,
            "account",
            [
                {
                    "account_key": a,
                    "value": r,
                    "message": f"Loan {a} is in the LMS for this date, but its sanction "
                    f"({r or 'none'}) is not in the customer tables: not reported. Upload the workbook with its sanction.",
                }
                for a, r in unlinked[:MAX_UNLINKED]
            ],
        )  # fmt: skip (owner 2026-12-04: left out, with a warning)
        return extract.snapshot_id, result

    @staticmethod
    def _unlinked(
        services: Services, tenant: Tenant, request: SubmissionRequest, compiled: CompiledViews
    ) -> list[tuple[str, str]]:
        """On the customer tables: the LMS's accounts for the date whose sanction was never uploaded (commercial)."""
        if not compiled.version.startswith("master-"):
            return []
        from sources.master import unlinked_accounts

        return unlinked_accounts(services.source_engine, tenant.tenant_id, str(request.submission_type),
                                 request.as_of_date)  # fmt: skip

    @staticmethod
    def _compiled(services: Services, tenant: Tenant, request: SubmissionRequest, load_id: int | None) -> CompiledViews:
        """The snapshot's SQL: the type's source views (default), or, when the client switched the type to the master
        (Admin page, data source), the upload applied to the demographics master first, then master + position."""
        from app.configstore.settings import data_source

        kind = str(request.submission_type)
        if data_source(services.app_engine, tenant.tenant_id, kind) != "master":
            return compile_views(services.app_engine, kind)
        from sources.master import compile_master
        from sources.master_load import load_upload

        if load_id is not None:  # a workbook attached to the request (before the Uploads page): saved first
            load_upload(
                services.app_engine, services.source_engine, tenant.tenant_id, kind, request.as_of_date, load_id
            )
        # otherwise the customer tables as the Uploads page left them
        return compile_master(services.app_engine, kind)  # account history off (owner 2026-11-09)

    def generate_file(
        self, services: Services, tenant: Tenant, request: SubmissionRequest, snapshot: Snapshot, bureau: BureauProfile
    ) -> RequestResult:
        from bureau_core.formats.excel import excel_layout

        if excel_layout(str(request.submission_type)) is not None:  # bureau Excel -> TUDF -> review Excel
            from app.pipeline.outputs import generate_outputs

            return generate_outputs(services, tenant, request, snapshot, bureau)
        from app.pipeline.outputs import generate_file_with_review  # the file + a review Excel

        return generate_file_with_review(services, tenant, request, snapshot, bureau, self.write_file)
