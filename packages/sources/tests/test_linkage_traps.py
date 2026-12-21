"""Linkage traps (owner 2026-12-21, step 1 of the linkage integrity plan): workbooks built to cross-link a sanction's
BS / AS / RS / GS / SS rows with another sanction's (Commercial) or a holder with another account (Consumer).

Every hole found in the review is an `xfail(strict=True)` test of the behaviour the owner decided:
- a key problem blocks only that sanction (or account) and the message says what is wrong and what to fix;
- a sanction reference written two ways (same letters and digits, other punctuation) is an error, never merged.
The step that closes a hole makes its test pass; strict xfail then fails CI until the marker is removed, so a closed
hole cannot open again unnoticed. Protections that already hold are plain tests (guards).

Later steps add their own traps where they work: lineage and the written-file proof (needs the T-SQL views: Database
job), re-uploads that mix rows of two uploads.
"""

from datetime import datetime

import pytest
from sqlalchemy import select
from src_helpers import workbook
from test_input_checks import BS, ROW, SANCTION, commercial, found

from canonical.master.apply import PersonIn, SanctionIn, apply_upload
from canonical.master.tables import dm_sanction
from canonical.staging.tables import input_issue
from sources.excel import load_workbook

LONG = "301/2024-25/" + "9" * 120  # longer than the staging key column (100)
HOLE = "linkage hole, closed by a later step of the plan (owner 2026-12-21)"


def _load(engine, submission_type, sheets):
    return load_workbook(engine, submission_type, workbook(submission_type, sheets), tenant_id="nbfc_001",
                         file_name="trap.xlsx", loaded_by="t", batch_id="b",
                         clock=lambda: datetime(2026, 10, 28))  # fmt: skip


def _issues(engine, load_id):
    i = input_issue.c
    with engine.connect() as conn:
        return conn.execute(select(i.severity, i.code, i.sheet, i.source_row, i.message)
                            .where(i.load_id == load_id)).all()  # fmt: skip


# ---------------------------------------------------------------- R2: a key cut to fit the column
@pytest.mark.xfail(strict=True, reason=HOLE)
def test_a_sanction_reference_too_long_is_an_error_never_cut(engine):
    """Cut to 100 characters, two long references with the same start become one sanction."""
    res = _load(engine, "COMMERCIAL", {"Sanction": [{**SANCTION, "sanction_reference_number": LONG}],
                                       "BS": [{**BS, "sanction_reference_number": LONG}]})  # fmt: skip
    got = {(x.severity, x.code, x.sheet) for x in _issues(engine, res.load_id)}
    assert ("ERROR", "KEY_TOO_LONG", "BS") in got
    assert not any(x.code == "VALUE_TOO_LONG" for x in _issues(engine, res.load_id))


@pytest.mark.xfail(strict=True, reason=HOLE)
def test_an_account_number_too_long_is_an_error_never_cut(engine):
    res = _load(engine, "CONSUMER", {"Consumer": [{**ROW, "curr_new_account_no": "A" * 300}]})
    assert ("ERROR", "KEY_TOO_LONG") in {(x.severity, x.code) for x in _issues(engine, res.load_id)}


# ---------------------------------------------------------------- R3: a key typed as a number
@pytest.mark.xfail(strict=True, reason=HOLE)
def test_an_account_number_typed_as_a_number_is_an_error(engine):
    """Excel keeps 15 digits: 1234567890123456 typed as a number is stored as 1234567890123450, another account; a
    number also loses leading zeros (000112000186 -> 112000186)."""
    res = _load(engine, "CONSUMER", {"Consumer": [{**ROW, "curr_new_account_no": 1234567890123456}]})
    issues = _issues(engine, res.load_id)
    hit = next(x for x in issues if x.code == "KEY_NOT_TEXT")
    assert hit.severity == "ERROR" and hit.source_row == 2
    assert "text" in hit.message.lower()  # what to fix: format the column as Text and type the number again


@pytest.mark.xfail(strict=True, reason=HOLE)
def test_a_sanction_reference_typed_as_a_number_is_an_error(engine):
    res = _load(engine, "COMMERCIAL", {"Sanction": [{**SANCTION, "sanction_reference_number": 112000186}],
                                       "BS": [{**BS, "sanction_reference_number": 112000186}]})  # fmt: skip
    assert {"Sanction", "BS"} <= {x.sheet for x in _issues(engine, res.load_id) if x.code == "KEY_NOT_TEXT"}


# ---------------------------------------------------------------- R1: punctuation twins
@pytest.mark.xfail(strict=True, reason=HOLE)
def test_one_reference_spelled_two_ways_in_the_workbook_is_an_error(engine):
    """F012/2025-26 on the Sanction and BS sheets, F0122025-26 on AS: today one sanction, silently. Matching the LMS
    on letters and digits stays (F012-2025-26 there); inside one workbook every sheet must write it the same way."""
    twin = "F0122025-26"
    result = commercial(engine, {
        "Sanction": [{**SANCTION, "sanction_reference_number": "F012/2025-26"}],
        "BS": [{**BS, "sanction_reference_number": "F012/2025-26"}],
        "AS": [{"sanction_reference_number": twin, "address_line_1": "1 MAIN RD", "state_label": "Tamil Nadu",
                "pin_code": "600001"}],
    }, refs=("F012-2025-26",))  # fmt: skip
    hit = next(i for i in result.issues if i["code"] == "DQ.REF_SPELLING")
    assert hit["severity"] == "BLOCK" and hit["sheet"] == "AS"
    assert "F012/2025-26" in hit["message"] and twin in hit["message"]


@pytest.mark.xfail(strict=True, reason=HOLE)
def test_a_reference_spelled_otherwise_than_the_saved_sanction_is_refused(engine):
    """Saved as F012/2025-26; a later upload writes F0122025-26: today it overwrites the saved sanction."""
    person = PersonIn("ENTITY", {"full_name": "SRI TRADERS"})
    apply_upload(engine, "nbfc_001", 1, [SanctionIn("F012/2025-26", person)])
    res = apply_upload(engine, "nbfc_001", 2, [SanctionIn("F0122025-26", person)])
    assert [i["code"] for i in res.items] == ["REF_SPELLING"]
    with engine.connect() as conn:
        assert conn.execute(select(dm_sanction.c.sanction_reference_number)).scalars().all() == ["F012/2025-26"]


# ---------------------------------------------------------------- guards: protections that hold today
def test_guard_two_different_borrowers_for_one_sanction_block(engine):
    result = commercial(engine, {"Sanction": [SANCTION], "BS": [BS, {**BS, "borrower_name": "OTHER CO"}]})
    assert ("BS_DUPLICATE", 3, None) in found(result) and not result.passed


@pytest.mark.parametrize("sheet, row", [
    ("AS", {"address_line_1": "1 MAIN RD", "state_label": "Tamil Nadu", "pin_code": "600001"}),
    ("RS", {"full_name": "MEENA"}),
    ("GS", {"full_name": "RAVI"}),
    ("SS", {"value_of_security": "5000"}),
])  # fmt: skip
def test_guard_a_row_of_a_sanction_not_on_the_sanction_sheet_blocks(engine, sheet, row):
    result = commercial(engine, {"Sanction": [SANCTION], "BS": [BS],
                                 sheet: [{**row, "sanction_reference_number": "999/2020-21"}]})  # fmt: skip
    assert (f"{sheet}_LINKED", 2, "sanction_reference_number") in found(result) and not result.passed
