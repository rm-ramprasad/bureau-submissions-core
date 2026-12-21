"""Linkage traps (owner 2026-12-21): workbooks built to cross-link a sanction's BS / AS / RS / GS / SS rows with
another sanction's (Commercial) or a holder with another account (Consumer).

Step 1 wrote each hole as a strict xfail; step 2 (key gate) closed them, so they are plain tests now. The owner's rules:
- a key problem holds back only that sanction (or account), HOLD, and the message says what is wrong and what to fix;
- a reference written two ways (same letters and digits, other punctuation) is held, never merged; spaces at the
  ends and upper / lower case do not count; matching the LMS stays on letters and digits only.
Protections that held before are guards. Later steps add their own traps: lineage and the written-file proof (T-SQL
views: Database job), re-uploads that mix rows of two uploads.
"""

from datetime import datetime

import pytest
from sqlalchemy import select
from src_helpers import workbook
from test_input_checks import BS, ROW, SANCTION, commercial, found

from canonical.master.apply import AccountIn, PersonIn, SanctionIn, apply_upload, preview_upload
from canonical.master.tables import dm_sanction
from canonical.staging.tables import input_issue
from sources.excel import load_workbook
from sources.keygate import held, hold_back

LONG = "301/2024-25/" + "9" * 120  # longer than the staging key column (100)
ADDRESS = {"address_line_1": "1 MAIN RD", "state_label": "Tamil Nadu", "pin_code": "600001"}
PERSON = PersonIn("ENTITY", {"full_name": "SRI TRADERS"})


def _load(engine, submission_type, sheets):
    return load_workbook(engine, submission_type, workbook(submission_type, sheets), tenant_id="nbfc_001",
                         file_name="trap.xlsx", loaded_by="t", batch_id="b",
                         clock=lambda: datetime(2026, 10, 28))  # fmt: skip


def _issues(engine, load_id):
    i = input_issue.c
    with engine.connect() as conn:
        return conn.execute(select(i.severity, i.code, i.sheet, i.source_row, i.message)
                            .where(i.load_id == load_id)).all()  # fmt: skip


def _holds(engine, kind, load_id, *refs):
    gate = held(engine, kind, load_id)
    return [r for r in refs if gate.holds(r)], gate


# ---------------------------------------------------------------- R2: a key cut to fit the column
def test_a_sanction_reference_too_long_is_held_never_cut(engine):
    """Cut to 100 characters, two long references with the same start would become one sanction."""
    res = _load(engine, "COMMERCIAL", {"Sanction": [{**SANCTION, "sanction_reference_number": LONG}, SANCTION],
                                       "BS": [{**BS, "sanction_reference_number": LONG}, BS]})  # fmt: skip
    assert res.status == "LOADED" and res.row_counts["BS"] == 1 and res.row_counts["Sanction"] == 1  # the good one only
    issues = _issues(engine, res.load_id)
    assert {(x.severity, x.code, x.sheet, x.source_row) for x in issues if x.code == "KEY_TOO_LONG"} == {
        ("HOLD", "KEY_TOO_LONG", "BS", 2), ("HOLD", "KEY_TOO_LONG", "Sanction", 2),
    }  # fmt: skip
    assert not any(x.code == "VALUE_TOO_LONG" for x in issues)
    assert "correct the reference and upload again" in issues[0].message
    _, gate = _holds(engine, "COMMERCIAL", res.load_id)
    assert [i["code"] for i in gate.items] == ["KEY_TOO_LONG", "KEY_TOO_LONG"]


def test_an_account_number_too_long_is_held_never_cut(engine):
    res = _load(engine, "CONSUMER", {"Consumer": [{**ROW, "curr_new_account_no": "A" * 300}, ROW]})
    assert res.status == "LOADED" and res.row_counts["Consumer"] == 1
    assert ("HOLD", "KEY_TOO_LONG") in {(x.severity, x.code) for x in _issues(engine, res.load_id)}


# ---------------------------------------------------------------- R3: a key typed as a number
def test_an_account_number_typed_as_a_number_is_held(engine):
    """Excel keeps 15 digits: a 16-digit account number typed as a number may be another account."""
    res = _load(engine, "CONSUMER", {"Consumer": [{**ROW, "curr_new_account_no": 1234567890123456}, ROW]})
    hit = next(x for x in _issues(engine, res.load_id) if x.code == "KEY_NOT_TEXT")
    assert (hit.severity, hit.source_row) == ("HOLD", 2)
    assert "format the column as Text" in hit.message
    got, gate = _holds(engine, "CONSUMER", res.load_id, "1234567890123456", "A1")
    assert got == ["1234567890123456"]  # A1 (text) is saved
    assert gate.items[0]["account_number"] == "1234567890123456" and gate.items[0]["message"].startswith("Not saved")


def test_a_reference_typed_as_a_number_holds_the_sanction_written_with_its_zeros_too(engine):
    """BS has the number (112000186: Excel dropped the zeros), AS the text 000112000186: one sanction, both held."""
    res = _load(engine, "COMMERCIAL", {
        "Sanction": [{**SANCTION, "sanction_reference_number": "000112000186"}, SANCTION],
        "BS": [{**BS, "sanction_reference_number": 112000186}, BS],
        "AS": [{**ADDRESS, "sanction_reference_number": "000112000186"}],
    })  # fmt: skip
    assert {x.sheet for x in _issues(engine, res.load_id) if x.code == "KEY_NOT_TEXT"} == {"BS"}
    got, _ = _holds(
        engine, "COMMERCIAL", res.load_id, "000112000186", "112000186", SANCTION["sanction_reference_number"]
    )
    assert got == ["000112000186", "112000186"]  # 301/2024-25 is saved


# ---------------------------------------------------------------- R1: punctuation twins
def test_one_reference_written_two_ways_in_the_workbook_is_held_on_every_sheet(engine):
    """F012/2025-26 on Sanction and BS, F0122025-26 on AS: held (never merged), whichever spelling the rows use."""
    twin = "F0122025-26"
    res = _load(engine, "COMMERCIAL", {
        "Sanction": [{**SANCTION, "sanction_reference_number": "F012/2025-26"}, SANCTION],
        "BS": [{**BS, "sanction_reference_number": "F012/2025-26"}, BS],
        "AS": [{**ADDRESS, "sanction_reference_number": twin}],
    })  # fmt: skip
    (hit,) = [x for x in _issues(engine, res.load_id) if x.code == "REF_SPELLING"]
    assert (hit.severity, hit.sheet, hit.source_row) == ("HOLD", "AS", 2)
    assert hit.message.startswith(f"AS row 2: Sanction Reference Number {twin} is written F012/2025-26 on BS row 2")
    got, _ = _holds(engine, "COMMERCIAL", res.load_id, "F012/2025-26", twin, SANCTION["sanction_reference_number"])
    assert got == ["F012/2025-26", twin]


@pytest.mark.parametrize("other", ["f012/2025-26", "  F012/2025-26  "])
def test_case_and_spaces_at_the_ends_do_not_count(engine, other):
    res = _load(engine, "COMMERCIAL", {"Sanction": [{**SANCTION, "sanction_reference_number": "F012/2025-26"}],
                                       "BS": [{**BS, "sanction_reference_number": other}]})  # fmt: skip
    assert not any(x.severity == "HOLD" for x in _issues(engine, res.load_id))


def test_matching_the_lms_stays_on_letters_and_digits(engine):
    """The LMS writes F012-2025-26: not a twin (it is not in the workbook), still linked."""
    result = commercial(engine, {"Sanction": [{**SANCTION, "sanction_reference_number": "F012/2025-26"}],
                                 "BS": [{**BS, "sanction_reference_number": "F012/2025-26"}]},
                        refs=("F012-2025-26",))  # fmt: skip
    assert result.passed and not any(i["code"] == "DQ.SANCTION_REF_NOT_IN_VIEW" for i in result.issues)
    assert not any(x.severity == "HOLD" for x in _issues(engine, result.load_id))


def test_a_reference_written_otherwise_than_the_saved_sanction_is_held(engine):
    """Saved as F012/2025-26; a later upload writes F0122025-26: not saved, the saved sanction is kept as it was."""
    apply_upload(engine, "nbfc_001", 1, [SanctionIn("F012/2025-26", PERSON)])
    other = SanctionIn("302/2024-25", PERSON)
    twin = [SanctionIn("F0122025-26", PersonIn("ENTITY", {"full_name": "SOMEONE ELSE"})), other]
    accounts = [AccountIn("L9", "F0122025-26")]
    assert [i["code"] for i in preview_upload(engine, "nbfc_001", 2, twin, accounts).items] == ["REF_SPELLING"]
    res = apply_upload(engine, "nbfc_001", 2, twin, accounts)
    (item,) = res.items
    assert item["code"] == "REF_SPELLING" and "is saved as F012/2025-26" in item["message"]
    assert (res.sanctions_added, res.accounts_added) == (1, 0)  # 302/2024-25 saved; L9 not
    with engine.connect() as conn:
        rows = conn.execute(select(dm_sanction.c.sanction_reference_number, dm_sanction.c.full_name)).all()
    assert sorted(rows) == [("302/2024-25", "SRI TRADERS"), ("F012/2025-26", "SRI TRADERS")]


def test_hold_back_leaves_out_the_held_sanctions_and_their_accounts(engine):
    res = _load(engine, "COMMERCIAL", {
        "Sanction": [{**SANCTION, "sanction_reference_number": "F012/2025-26"}],
        "BS": [{**BS, "sanction_reference_number": "F012/2025-26"}],
        "AS": [{**ADDRESS, "sanction_reference_number": "F0122025-26"}],
    })  # fmt: skip
    gate = held(engine, "COMMERCIAL", res.load_id)
    sanctions, accounts = hold_back(gate, [SanctionIn("F012/2025-26", PERSON), SanctionIn("7/2026", PERSON)],
                                    [AccountIn("L1", "F012-2025-26"), AccountIn("L2", "7/2026")])  # fmt: skip
    assert [s.sanction_reference_number for s in sanctions] == ["7/2026"]
    assert [a.account_number for a in accounts] == ["L2"]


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
