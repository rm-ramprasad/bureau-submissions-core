"""The file viewer (frontend/tudf-labels.json + tudf-reader.js) reads every Commercial layout version the generator
can write (owner 2026-12-13: the viewer's layout must always match the generator's).

layout.yaml `versions:` is the source; the JSON's COMMERCIAL.versions mirrors it, field counts per version per
segment. A layout change that is not carried into the JSON fails here, with the expected block in the message.
"""

import json
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

import bureau_core.types as types_pkg
from bureau_core.formats.delimited.layout import Field, Layout, Segment, layout_versions, load_layout

ROOT = Path(__file__).resolve().parents[3]
LABELS = ROOT / "frontend" / "tudf-labels.json"
READER = ROOT / "frontend" / "js" / "tudf-reader.js"
LAYOUT = Path(types_pkg.__file__).parent / "commercial" / "layout.yaml"
GOLDEN = ROOT / "packages" / "bureau_core" / "tests" / "golden" / "commercial_nbfc_001_cibil.txt"


def _segments(layout: Layout) -> Iterator[Segment]:
    def walk(seg: Segment) -> Iterator[Segment]:
        yield seg
        for child in seg.children:
            yield from walk(child)

    for top in (layout.header, layout.group, layout.record, layout.trailer):
        yield from walk(top)


def _fields(version: str) -> dict[str, tuple[Field, ...]]:
    return {seg.tag: seg.fields for seg in _segments(load_layout(LAYOUT, version))}


def _labels() -> dict:
    return json.loads(LABELS.read_text(encoding="utf-8"))["COMMERCIAL"]


def test_the_viewer_knows_every_layout_version_and_its_field_counts() -> None:
    known, active = layout_versions(LAYOUT)
    expected = {
        "known": list(known),
        "active": active,
        "fields_count": {v: {tag: len(f) + 1 for tag, f in _fields(v).items()} for v in known},  # +1: the tag
    }
    assert _labels()["versions"] == expected, f"set COMMERCIAL.versions in tudf-labels.json to {json.dumps(expected)}"


def test_the_viewer_field_names_fit_every_version() -> None:
    """Names are listed once, by position, for the newest version: an older version may only leave out trailing
    fields, so every position names the same field in every version."""
    known, _ = layout_versions(LAYOUT)
    newest = _fields(known[-1])
    segments = _labels()["segments"]
    for tag, fields in newest.items():
        assert segments[tag]["fields_count"] == len(fields) + 1, tag
    for version in known[:-1]:
        for tag, fields in _fields(version).items():
            assert newest[tag][: len(fields)] == fields, f"{version} {tag}: not a leading part of {known[-1]}"


def _read(text: str) -> dict:
    script = (
        "const r=require(process.argv[1]);const fs=require('fs');"
        "const L=JSON.parse(fs.readFileSync(process.argv[2],'utf8')).COMMERCIAL;"
        "const o=r.readDelimited(fs.readFileSync(0,'latin1'),L);"
        "console.log(JSON.stringify({version:o.version,problems:o.problems.map(p=>p.message)}));"
    )
    node = shutil.which("node")
    assert node
    out = subprocess.run(
        [node, "-e", script, str(READER), str(LABELS)], input=text.encode("latin-1"), capture_output=True, check=True
    )
    return dict(json.loads(out.stdout))


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_viewer_reads_a_file_of_each_version_without_problems() -> None:
    sys.path.insert(0, str(Path(__file__).parent))
    from app_helpers import commercial_expected  # the golden file (3.10) as this app writes it (pre-3.10)

    newest = GOLDEN.read_bytes()
    for version, content in (("3.10", newest), ("pre-3.10", commercial_expected(newest))):
        assert _read(content.decode("latin-1")) == {"version": version, "problems": []}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_a_line_of_the_wrong_length_is_still_flagged() -> None:
    lines = GOLDEN.read_bytes().decode("latin-1").split("\r\n")
    cr = next(i for i, line in enumerate(lines) if line.startswith("CR|"))
    lines[cr] = lines[cr].replace("|", "|x|", 1)
    seen = _read("\r\n".join(lines))
    assert seen["version"] == "3.10"
    assert seen["problems"] == ["CR line has 46 fields; the 3.10 layout has 45"]
