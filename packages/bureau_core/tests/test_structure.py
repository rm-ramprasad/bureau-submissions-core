"""The File structure summary (owner 2026-12-10, "1a"): a written Commercial file read back, one row per borrower set,
and the checks that tell the credit team whether anything needs fixing."""

from pathlib import Path

import pytest

from bureau_core.formats.delimited.layout import load_layout
from bureau_core.formats.delimited.linkage import positions
from bureau_core.formats.delimited.structure import as_json, sheet, structure
from bureau_core.types import SubmissionType, type_definition

LAYOUT = load_layout(type_definition(SubmissionType.COMMERCIAL).path("layout.yaml"))
CHILD = {c.tag: c for s in (LAYOUT.group, LAYOUT.record) for c in s.children}
OPTIONAL = {"9026"}
GOLDEN_DIR = Path(__file__).parent / "golden"


def line(segment, **values) -> str:
    fields = [""] * (len(segment.fields) + 1)
    fields[0] = segment.tag
    for source, value in values.items():
        fields[positions(segment, source.replace("__", "."))[0]] = value
    return "|".join(fields) + "|"


def borrower_set(account="A1", pan="AAACB1111B", credit_type="0100", branch="BR1") -> dict[str, list[str]]:
    return {
        "BS": [line(LAYOUT.group, id__PAN=pan, full_name="BORROWER ONE", account__branch_code=branch)],
        "AS": [line(CHILD["AS"], address_category="01")],
        "RS": [line(CHILD["RS"], pan="ABCPR1111R", full_name="RELATED ONE")],
        "CR": [line(LAYOUT.record, account_number=account, account_type=credit_type)],
        "GS": [line(CHILD["GS"], pan="ABCPG1111G", full_name="GUARANTOR ONE")],
        "SS": [line(CHILD["SS"], security_value="500000")],
    }


def file(*sets: dict[str, list[str]], trailer: tuple[int, int] | None = None) -> bytes:
    body = [x for s in sets for tag in ("BS", "AS", "RS", "CR", "GS", "SS") for x in s.get(tag, [])]
    bs, cr = trailer or (len(sets), len(sets))
    return ("\r\n".join(["HD|X|", *body, f"TS|{bs}|{cr}|"]) + "\r\n").encode()


def issues(content: bytes, sanction_of: dict[str, str] | None = None) -> list[str]:
    st = structure(content, LAYOUT, sanction_of or {}, OPTIONAL)
    return st.file_issues + [x for r in st.rows for x in r.issues]


def test_the_golden_files_are_in_order_and_counted():
    for bureau in ("cibil", "crif_highmark", "equifax"):
        st = structure((GOLDEN_DIR / f"commercial_nbfc_001_{bureau}.txt").read_bytes(), LAYOUT, {}, OPTIONAL)
        assert st.issue_count == 0, bureau
        assert st.totals["sets"] == st.totals["BS"] == st.totals["CR"] == int(st.trailer["CR"]) == len(st.rows)


def test_a_clean_file_gives_one_row_per_set_with_its_counts_and_sanction():
    st = structure(file(borrower_set(), borrower_set("A2", "AAACC2222C")), LAYOUT, {"A1": "S/1", "A2": "S/2"}, OPTIONAL)
    assert st.issue_count == 0
    first = as_json(st)["rows"][0]
    assert (first["account"], first["sanction"], first["pan"], first["borrower"]) == (
        "A1",
        "S/1",
        "AAACB1111B",
        "BORROWER ONE",
    )
    assert first["counts"] == {"BS": 1, "AS": 1, "RS": 1, "CR": 1, "GS": 1, "SS": 1, "CD": 0}
    rows = sheet(st)
    assert rows[0] == ["File structure", "OK"]
    assert ["Borrower sets", 2] in rows


@pytest.mark.parametrize(
    "change, expected",
    [
        (lambda s: s.update(AS=[]), "No AS (address) line"),
        (lambda s: s.update(RS=[]), "No RS (relationship) line"),
        (lambda s: s.update(CR=[]), "0 CR lines (expected 1)"),
        (lambda s: s.update(GS=s["GS"] * 2), "GS written 2 times: GUARANTOR ONE / ABCPG1111G"),
        (lambda s: s.update(SS=s["SS"] * 2), "SS written 2 times: value 500000"),
    ],
)
def test_a_set_missing_or_repeating_a_segment_is_flagged(change, expected):
    s = borrower_set()
    change(s)
    assert any(x.startswith(expected) for x in issues(file(s))), issues(file(s))


def test_credit_type_9026_needs_no_relationship_line():
    s = borrower_set(credit_type="9026")
    s["RS"] = []
    assert issues(file(s)) == []


def test_a_segment_out_of_order_is_flagged():
    s = borrower_set()
    content = (
        file(s)
        .replace(s["AS"][0].encode() + b"\r\n", b"")
        .replace(s["GS"][0].encode(), s["GS"][0].encode() + b"\r\n" + s["AS"][0].encode())
    )
    assert any("AS at line" in x and "out of order" in x for x in issues(content))


def test_the_trailer_counts_are_compared():
    assert issues(file(borrower_set(), trailer=(2, 1))) == ["The trailer says 2 BS lines; the file has 1"]


def test_an_account_written_twice_is_flagged():
    assert "Account A1 is in 2 sets (1, 2)" in issues(file(borrower_set(), borrower_set(pan="AAACC2222C")))


def test_accounts_of_one_sanction_must_carry_the_same_guarantors_and_securities():
    other = borrower_set("A2")
    other["SS"] = [line(CHILD["SS"], security_value="900000")]
    found = issues(file(borrower_set(), other), {"A1": "S/1", "A2": "S/1"})
    assert found == ["SS differs from account A1 (set 1) of the same sanction S/1"]


def test_one_borrower_with_other_details_on_another_sanction_is_not_an_output_issue():
    """Owner 2026-12-14: that is the upload's to fix, on the Data quality page; the file only mirrors it."""
    other = borrower_set("A2", branch="BR2")
    other["BS"] = [line(LAYOUT.group, id__PAN="AAACB1111B", full_name="BORROWER 1")]
    other["AS"] = [line(CHILD["AS"], address_category="04")]
    assert issues(file(borrower_set(), other), {"A1": "S/1", "A2": "S/2"}) == []


def test_a_difference_names_each_field_with_both_values():
    """Owner 2026-12-14: the user sees what differs, value by value, not only that something does."""
    other = borrower_set("A2")
    other["GS"] = [line(CHILD["GS"], pan="ABCPG1111G", full_name="GUARANTOR 1")]
    other["SS"] = [line(CHILD["SS"], security_value="500000"), line(CHILD["SS"], security_value="900000")]
    st = structure(file(borrower_set(), other), LAYOUT, {"A1": "S/1", "A2": "S/1"}, OPTIONAL)
    name_at = positions(CHILD["GS"], "full_name")[0] + 1
    value_at = positions(CHILD["SS"], "security_value")[0] + 1
    gs, ss = as_json(st)["rows"][1]["differences"]
    assert (gs["segment"], gs["other_set"], gs["other_account"]) == ("GS", 1, "A1")
    (gs_line,) = gs["lines"]
    assert gs_line["fields"] == [{"field": name_at, "other": "GUARANTOR ONE", "this": "GUARANTOR 1"}]
    (extra,) = ss["lines"]  # the equal security is set aside; the second has no counterpart
    assert extra["other_line"] == 0 and extra["fields"] == [{"field": value_at, "other": "", "this": "900000"}]
    what = next(r for r in sheet(st) if r and r[0] == 2)[-1]
    assert f"field {name_at}: 'GUARANTOR ONE' (set 1) -> 'GUARANTOR 1'" in what and "has no match in set 1" in what
