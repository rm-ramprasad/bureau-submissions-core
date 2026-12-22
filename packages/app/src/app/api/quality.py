"""Data quality page (owner 2026-12-14): the upload's findings for the operations team to fix in the workbook.
Warnings only; read live from the customer tables, so a finding goes away once the corrected workbook is uploaded."""

from __future__ import annotations

from flask import jsonify, request
from sqlalchemy import Engine

from app.api.common import bp, fail, svc
from app.api.customers import _code_labels
from app.api.uploads import _tenant
from app.uploadjobs import QUALITY_TYPES
from sources.quality import SameBorrower, SanctionFinding, duplicate_guarantors, relationship_not_allowed, same_borrower

TYPES = QUALITY_TYPES  # owner 2026-12-10: Commercial first, Consumer later (the upload preview uses the same)


@bp.get("/data-quality")
def data_quality():
    """?type=COMMERCIAL: the checks, each with its findings. Codes are shown as the workbook names them."""
    s = svc()
    tenant_id = _tenant(request.args.get("tenant_id"))
    submission_type = (request.args.get("type") or "COMMERCIAL").upper()
    if submission_type not in TYPES:
        fail(f"No data quality checks for {submission_type} yet (Commercial only)", 404)
    checks = checks_json(
        s.engine,
        submission_type,
        same_borrower(s.engine, tenant_id, submission_type),
        duplicate_guarantors(s.engine, tenant_id, submission_type),
        relationship_not_allowed(s.engine, tenant_id, submission_type),
    )
    return jsonify(tenant_id=tenant_id, submission_type=submission_type, checks=checks)


def checks_json(
    engine: Engine,
    submission_type: str,
    groups: list[SameBorrower],
    duplicates: list[SanctionFinding],
    relationships: list[SanctionFinding],
) -> list[dict]:
    """The checks with their findings as the Data quality page and the upload preview show them (codes as labels)."""
    lists = {d.code_list for g in groups for d in g.differences if d.code_list} | {"address_category"}
    labels = _code_labels(engine, submission_type, lists)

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

    def per_sanction(code: str, tab: str, title: str, help_: str, found: list[SanctionFinding]) -> dict:
        return {
            "code": code,
            "kind": "sanction",
            "tab": tab,
            "title": title,
            "help": help_,
            "count": len(found),
            "findings": [
                {
                    "sanction_id": f.sanction.sanction_id,
                    "reference": f.sanction.reference,
                    "name": f.sanction.name,
                    "upload": f.sanction.upload,
                    "uploaded_at": f.sanction.uploaded_at,
                    "sheet": f.sheet,
                    "field": f.field,
                    "value": f.value,
                    "detail": f.detail,
                }
                for f in found
            ],
        }

    return [
        {
            "code": "SAME_BORROWER",
            "kind": "borrower",
            "tab": "Same borrower",
            "title": "Same borrower (PAN), different details across sanctions",
            "help": "The PAN identifies the borrower. Its BS details and other IDs should agree on every sanction, "
            "and so should its addresses of the same address type. Its related parties (RS) and securities (SS) "
            "are compared as whole lists: they may rightly differ between sanctions, so check them against the "
            "sanction letters. Fix the workbook and upload it again; branch codes are the sanction's and are not "
            "compared.",
            "count": len(findings),
            "findings": findings,
        },
        per_sanction(
            "DUPLICATE_GUARANTOR",
            "Guarantor twice",
            "Guarantor listed more than once on a sanction",
            "The same guarantor (same PAN, or same name when there is no PAN) is on the GS sheet twice for one "
            "sanction. Nothing is dropped automatically: remove the extra row in the workbook and upload it again.",
            duplicates,
        ),
        per_sanction(
            "RELATIONSHIP_NOT_ALLOWED",
            "Relationship not allowed",
            "Relationship type not allowed for the borrower's constitution",
            "Annexure D part A lists the relationship types each legal constitution may have (for example a "
            "proprietorship: Proprietor, Karta or Holding company). The bureau rejects the borrower's record "
            "otherwise. Correct the RS relationship or the constitution in the workbook.",
            relationships,
        ),
    ]
