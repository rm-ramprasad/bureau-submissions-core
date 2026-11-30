"""Workspace-wide test options."""

import os
from pathlib import Path

import pytest

# Types that are not in the Azure product (owner 2026-11-29: MFI is for AWS later) live in types/aws/; the tests load
# them through SUBMISSIONS_TYPE_PATH so the shared engine features they use stay tested. The Azure build never sees them.
AWS_TYPES = Path(__file__).resolve().parent / "types" / "aws"
os.environ.setdefault("SUBMISSIONS_TYPE_PATH", str(AWS_TYPES))


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Workbook tests need the local input templates (gitignored): skipped unless BSC_WORKBOOK_DIR is set."""
    if os.environ.get("BSC_WORKBOOK_DIR"):
        return
    skip = pytest.mark.skip(reason="BSC_WORKBOOK_DIR not set (local input workbooks)")
    for item in items:
        if "workbook" in item.keywords:
            item.add_marker(skip)
