"""The file viewer's field counts (frontend/tudf-labels.json) agree with the active Commercial layout version.

The viewer checks every line's field count against this JSON. When layout.yaml's `versions: active` writes an
earlier version, the count it writes must be listed under `fields_count_earlier`, or every request's file shows
hundreds of false "line has N fields" problems in the viewer.
"""

import json
from pathlib import Path

import bureau_core.types as types_pkg
from bureau_core.formats.delimited.layout import load_layout

LABELS = Path(__file__).resolve().parents[3] / "frontend" / "tudf-labels.json"
LAYOUT = Path(types_pkg.__file__).parent / "commercial" / "layout.yaml"


def _segments(seg):  # type: ignore[no-untyped-def]
    yield seg
    for child in getattr(seg, "children", ()):
        yield from _segments(child)


def test_the_viewer_accepts_the_field_count_the_active_commercial_layout_writes() -> None:
    layout = load_layout(LAYOUT)
    active = layout.name.partition(" (")[2].rstrip(")") or None
    labels = json.loads(LABELS.read_text(encoding="utf-8"))["COMMERCIAL"]["segments"]
    for top in (layout.header, layout.group, layout.record, layout.trailer):
        for seg in _segments(top):
            spec = labels[seg.tag]
            written = len(seg.fields) + 1  # the tag is the line's first field
            accepted = {spec["fields_count"], *spec.get("fields_count_earlier", {}).values()}
            assert written in accepted, f"{seg.tag}: the file has {written} fields, the viewer accepts {accepted}"
            if written != spec["fields_count"]:
                assert spec["fields_count_earlier"].get(active) == written, f"{seg.tag}: not listed for {active}"
