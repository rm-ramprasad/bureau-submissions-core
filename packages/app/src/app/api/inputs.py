"""Shared pieces for uploaded workbooks (the Uploads page, app.api.uploads): size limit, the upload's result and its
problems per check. A request no longer takes a workbook of its own: every type with customer tables builds its
snapshot from them (ADR 0005, the source views retired as a data source, owner 2026-12-23).
"""

from __future__ import annotations

import json
import logging
import re

from sqlalchemy import Engine, select

from canonical.staging.spec import available_specs
from canonical.staging.tables import input_issue

log = logging.getLogger(__name__)
MAX_UPLOAD = 25 * 1024 * 1024
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
ISSUES_SHOWN = 200


def needs_workbook(submission_type: str) -> bool:
    return submission_type in available_specs()


def _load_json(engine: Engine, load: dict | None) -> dict | None:
    if load is None:
        return None
    with engine.connect() as conn:
        issues = [
            dict(r._mapping)
            for r in conn.execute(
                select(
                    input_issue.c.severity,
                    input_issue.c.code,
                    input_issue.c.sheet,
                    input_issue.c.source_row,
                    input_issue.c.column_name,
                    input_issue.c.message,
                )
                .where(input_issue.c.load_id == load["load_id"])
                .order_by(input_issue.c.issue_id)
                .limit(ISSUES_SHOWN)
            )
        ]
    return {k: load[k] for k in ("load_id", "file_name", "status", "loaded_by", "loaded_at", "error_message")} | {
        "row_counts": json.loads(load["row_counts"] or "{}"),
        "issues": issues,
        "summary": _issue_summary(engine, load["load_id"]),
    }


def _issue_summary(engine: Engine, load_id: int) -> list[dict]:
    """The upload's problems per check (blocking first, then by count): what, where, how many rows, and the rows."""
    i = input_issue.c
    with engine.connect() as conn:
        rows = conn.execute(
            select(i.severity, i.code, i.sheet, i.column_name, i.source_row, i.message)
            .where(i.load_id == load_id)
            .order_by(i.issue_id)
        ).all()
    groups: dict[tuple, dict] = {}
    for r in rows:
        key = (r.severity, r.code, r.sheet, r.column_name)
        g = groups.setdefault(
            key,
            {
                "severity": r.severity,
                "code": r.code,
                "sheet": r.sheet,
                "column": r.column_name,
                "title": _title(r.message),
                "count": 0,
                "rows": [],
            },
        )
        if r.source_row is None and "more row(s) not listed" in (r.message or ""):
            more = re.search(r"(\d+) more row", r.message or "")
            g["count"] += int(more.group(1)) if more else 0  # the rows past the list limit
            g["truncated"] = True
            continue
        g["count"] += 1
        g["rows"].append({"row": r.source_row, "message": r.message})
    return sorted(groups.values(), key=lambda g: (g["severity"] != "ERROR", -g["count"], g["code"]))


def _title(message: str | None) -> str:
    """'Consumer row 12 (Account No A1, Consumer Name ASHA): Gender is not a known label ('F' ...)' -> 'Gender is not
    a known label' (also the older 'row 12: ...')."""
    text = re.sub(r"^(?:[\w-]+ )?row \d+(?: \(.*?\))?: ", "", message or "", flags=re.S)
    return re.sub(r" \(.*\)$", "", text, flags=re.S)
