"""The File structure summary of a written Commercial file (owner 2026-12-10, "1a"): the review Excel's File structure
sheet when the file is generated, and the Summary page (next to view) for any stored file. Both read the file back with
bureau_core.formats.delimited.structure, so the screen and the Excel always agree.
"""

from __future__ import annotations

from typing import Any

import yaml

from bureau_core.formats.delimited.layout import load_layout
from bureau_core.formats.delimited.structure import Structure, structure
from bureau_core.types import type_definition

STRUCTURE_TYPES = {"COMMERCIAL"}  # the group/record delimited types


def has_structure(submission_type: str) -> bool:
    return str(submission_type).upper() in STRUCTURE_TYPES


def relationship_optional(submission_type: str) -> set[str]:
    """The credit type codes, as written in CR, whose borrower sets need no RS (codes.yaml groups)."""
    codes = yaml.safe_load(type_definition(submission_type).path("codes.yaml").read_text(encoding="utf-8"))
    names = (codes.get("groups") or {}).get("relationship_optional_credit_type") or []
    account_type = (codes.get("translations") or {}).get("account_type") or {}
    return {str(account_type[n]) for n in names if n in account_type}


def file_structure(content: bytes, submission_type: str, sanction_of: dict[str, str]) -> Structure:
    """`sanction_of`: account number -> sanction reference, from the upload (sources.linkage.expected_rows)."""
    layout = load_layout(type_definition(submission_type).path("layout.yaml"))
    return structure(content, layout, sanction_of, relationship_optional(submission_type))


def quality_note(engine: Any, tenant_id: str, submission_type: str, st: Structure) -> str:
    """The Data quality page's same-borrower findings for the borrowers in this file, in words ("" when none)."""
    from sources.quality import same_borrower

    pans = {r.pan for r in st.rows if r.pan}
    count = sum(1 for g in same_borrower(engine, tenant_id, submission_type) if g.pan in pans)
    if not count:
        return ""
    return (f"{count} borrower(s) in this file have different details on different sanctions (same PAN): "
            "fix them in the workbook; see the Data quality page.")  # fmt: skip


def sanctions(expected: dict[str, Any]) -> dict[str, str]:
    return {account: exp.sanction for account, exp in expected.items()}
