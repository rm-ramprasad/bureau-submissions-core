"""The output Summary points to the Data quality page for the file's own borrowers only (owner 2026-12-14)."""

from types import SimpleNamespace

from app.pipeline import structure as page
from bureau_core.formats.delimited.structure import SetRow, Structure, sheet


def _structure(*pans: str) -> Structure:
    rows = [SetRow(n, n, f"A{n}", "", "", pan, {}) for n, pan in enumerate(pans, 1)]
    return Structure([], rows, [], {"sets": len(rows)}, {})


def test_only_the_borrowers_in_the_file_are_counted(monkeypatch):
    findings = [SimpleNamespace(pan="AAACB1111B"), SimpleNamespace(pan="ZZZZZ9999Z")]
    monkeypatch.setattr("sources.quality.same_borrower", lambda *_: findings)
    note = page.quality_note(None, "nbfc_001", "COMMERCIAL", _structure("AAACB1111B", "AAACC2222C"))
    assert note.startswith("1 borrower(s) in this file") and "Data quality page" in note
    assert page.quality_note(None, "nbfc_001", "COMMERCIAL", _structure("AAACC2222C")) == ""


def test_the_review_sheet_carries_the_note_under_the_result():
    rows = sheet(_structure("AAACB1111B"), "1 borrower(s) in this file ...")
    assert rows[:3] == [["File structure", "OK"], ["Data quality", "1 borrower(s) in this file ..."], []]
    assert sheet(_structure("AAACB1111B"))[:2] == [["File structure", "OK"], []]
