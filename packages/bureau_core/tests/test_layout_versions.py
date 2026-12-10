"""Layout version toggle (versions: + since:) on the Commercial delimited layout (owner 2026-12-09)."""

import copy

import pytest
import yaml

from bureau_core.formats.delimited.layout import LayoutError, parse_layout
from bureau_core.types import SubmissionType, type_definition

RAW = yaml.safe_load(type_definition(SubmissionType.COMMERCIAL).path("layout.yaml").read_text(encoding="utf-8"))


def counts(active: str | None) -> dict[str, int]:
    raw = copy.deepcopy(RAW)
    raw["versions"]["active"] = active
    lay = parse_layout(raw)
    segs = (lay.header, lay.group, lay.record, lay.trailer, *lay.group.children, *lay.record.children)
    return {s.tag: len(s.fields) + 1 for s in segs}  # field 1 is the tag


def test_pre_3_10_is_active_and_matches_the_accepted_manual_file():
    assert RAW["versions"]["active"] == "pre-3.10"
    assert counts("pre-3.10") == {"HD": 6, "BS": 27, "CR": 43, "TS": 3, "AS": 17, "RS": 39, "GS": 37, "SS": 7, "CD": 8}


def test_3_10_writes_every_spec_field():
    assert counts("3.10") == {"HD": 7, "BS": 27, "CR": 45, "TS": 4, "AS": 17, "RS": 39, "GS": 38, "SS": 7, "CD": 8}


@pytest.mark.parametrize(
    "versions, message",
    [
        ({"known": ["pre-3.10", "3.10"], "active": "9.9"}, "active must be one of them"),
        ({"known": [], "active": None}, "active must be one of them"),
        ({"known": ["old", "new"], "active": "new"}, "not one of versions.known"),
        ({"known": ["a", "a"], "active": "a"}, "distinct"),
    ],
)
def test_version_mistakes_fail_at_load(versions, message):
    raw = copy.deepcopy(RAW)
    raw["versions"] = versions
    with pytest.raises(LayoutError, match=message):
        parse_layout(raw)


def test_since_without_versions_fails_at_load():
    raw = copy.deepcopy(RAW)
    del raw["versions"]
    with pytest.raises(LayoutError, match="no versions"):
        parse_layout(raw)


def test_cr_field_15_is_the_asset_class_else_dpd():
    """Owner 2026-12-10: CR field 15 carries the asset class (0001, 0006 ...) as the accepted manual file does; DPD as
    1nnn only when the asset class is missing."""
    lay = parse_layout(copy.deepcopy(RAW))
    field15 = lay.record.fields[13]
    assert [a.source for a in field15.alternatives] == ["asset_classification", "days_past_due"]
