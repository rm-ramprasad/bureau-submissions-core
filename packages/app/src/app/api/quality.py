"""Data quality page (owner 2026-12-14): the upload's findings for the operations team to fix in the workbook.
Warnings only; read live from the customer tables, so a finding goes away once the corrected workbook is uploaded."""

from __future__ import annotations

from flask import jsonify, request

from app.api.common import bp, fail, svc
from app.api.customers import _code_labels
from app.api.uploads import _tenant
from sources.quality import same_borrower

TYPES = {"COMMERCIAL"}  # owner 2026-12-10: Commercial first, Consumer later


@bp.get("/data-quality")
def data_quality():
    """?type=COMMERCIAL: the checks, each with its findings. Codes are shown as the workbook names them."""
    s = svc()
    tenant_id = _tenant(request.args.get("tenant_id"))
    submission_type = (request.args.get("type") or "COMMERCIAL").upper()
    if submission_type not in TYPES:
        fail(f"No data quality checks for {submission_type} yet (Commercial only)", 404)
    groups = same_borrower(s.engine, tenant_id, submission_type)
    lists = {d.code_list for g in groups for d in g.differences if d.code_list} | {"address_category"}
    labels = _code_labels(s.engine, submission_type, lists)

    def shown(code_list: str | None, value: str) -> str:
        return labels.get(code_list or "", {}).get(value, value) if value else ""

    def area(text: str) -> str:  # "Address: 01" -> "Address: Registered Office (01)"
        head, _, code = text.partition(": ")
        return f"{head}: {shown('address_category', code) or code}" if head == "Address" else text

    findings = [
        {
            "pan": g.pan,
            "name": g.name,
            "sanctions": [
                {
                    "sanction_id": x.sanction_id,
                    "reference": x.reference,
                    "name": x.name,
                    "upload": x.upload,
                    "uploaded_at": x.uploaded_at,
                }
                for x in g.sanctions
            ],
            "differences": [
                {
                    "sheet": d.sheet,
                    "area": area(d.area),
                    "field": d.field,
                    "values": {str(k): shown(d.code_list, v) for k, v in d.values.items()},
                }
                for d in g.differences
            ],
        }
        for g in groups
    ]
    return jsonify(
        tenant_id=tenant_id,
        submission_type=submission_type,
        checks=[
            {
                "code": "SAME_BORROWER",
                "title": "Same borrower (PAN), different details across sanctions",
                "help": "The PAN identifies the borrower. Its BS details and other IDs should agree on every sanction, "
                "and so should its addresses of the same address type. Fix the workbook and upload it again; "
                "branch codes are the sanction's and are not compared.",
                "count": len(findings),
                "findings": findings,
            }
        ],
    )
