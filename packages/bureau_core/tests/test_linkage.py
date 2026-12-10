"""The post-write linkage check (owner 2026-12-10, "1b"): every segment of a Commercial borrower set belongs to its
account's sanction."""

import pytest

from bureau_core.formats.delimited.layout import load_layout
from bureau_core.formats.delimited.linkage import Expected, check, person, positions, read_sets
from bureau_core.types import SubmissionType, type_definition

LAYOUT = load_layout(type_definition(SubmissionType.COMMERCIAL).path("layout.yaml"))
CHILD = {c.tag: c for s in (LAYOUT.group, LAYOUT.record) for c in s.children}


def line(segment, **values) -> str:
    """A line of `segment` with each source's value at its (first) position."""
    fields = [""] * (len(segment.fields) + 1)
    fields[0] = segment.tag
    for source, value in values.items():
        fields[positions(segment, source.replace("__", "."))[0]] = value
    return "|".join(fields) + "|"


def borrower_set(account="A1", bs_pan="AAACB1111B", rs_pan="ABCPR1111R", gs_pan="ABCPG1111G", ss="500000") -> list[str]:
    return [
        line(LAYOUT.group, id__PAN=bs_pan, full_name="BORROWER ONE"),
        line(CHILD["AS"]),
        line(CHILD["RS"], pan=rs_pan, full_name="RELATED ONE"),
        line(LAYOUT.record, account_number=account),
        line(CHILD["GS"], pan=gs_pan, full_name="GUARANTOR ONE"),
        line(CHILD["SS"], security_value=ss),
    ]


def file(*sets: list[str]) -> bytes:
    lines = ["HD|X|", *(x for s in sets for x in s), "TS|1|1|"]
    return ("\r\n".join(lines) + "\r\n").encode()


EXPECTED = {
    "A1": Expected("S/1", person("AAACB1111B", "Borrower One"), [person("ABCPR1111R", "Related One")],
                   [person("ABCPG1111G", "Guarantor One")], ["500000", "250000"]),
    "A2": Expected("S/2", person("AAACC2222C", "Borrower Two"), [person("ABCPR2222R", "Related Two")],
                   [person("ABCPG2222G", "Guarantor Two")], ["900000"]),
}  # fmt: skip


def test_a_file_whose_sets_tie_up_has_no_problem():
    content = file(borrower_set(), borrower_set("A2", "AAACC2222C", "ABCPR2222R", "ABCPG2222G", "900000"))
    assert [len(s.lines) for s in read_sets(content, LAYOUT)] == [6, 6]
    assert check(content, LAYOUT, EXPECTED) == []


@pytest.mark.parametrize(
    "kwargs, segment, found",
    [
        ({"bs_pan": "AAACC2222C"}, "BS", "AAACC2222C"),  # borrower two's BS on borrower one's account
        ({"rs_pan": "ABCPR2222R"}, "RS", "ABCPR2222R"),  # borrower two's related party
        ({"gs_pan": "ABCPG2222G"}, "GS", "ABCPG2222G"),  # borrower two's guarantor
        ({"ss": "900000"}, "SS", "900000"),  # borrower two's security
        ({"account": "A9"}, "CR", "A9"),  # an account of no uploaded sanction
    ],
)
def test_a_segment_of_another_sanction_is_a_problem_naming_the_record(kwargs, segment, found):
    (p,) = check(file(borrower_set(**kwargs)), LAYOUT, EXPECTED)
    assert (p.segment, p.account) == (segment, kwargs.get("account", "A1"))
    assert found in p.found and p.line > 1 and p.message


def test_a_set_with_two_credit_lines_is_a_problem():
    s = borrower_set()
    (p,) = check(file([*s, line(LAYOUT.record, account_number="A2")]), LAYOUT, EXPECTED)
    assert p.segment == "set" and p.account == "A1, A2"


def test_without_a_pan_the_name_decides_and_a_cut_name_still_matches():
    exp = {"A1": Expected("S/1", person("AAACB1111B", "B"), [], [person("", "A VERY LONG GUARANTOR NAME")], [])}
    ok = [line(LAYOUT.group, id__PAN="AAACB1111B"), line(LAYOUT.record, account_number="A1"),
          line(CHILD["GS"], full_name="A VERY LONG GUAR")]  # fmt: skip
    assert check(file(ok), LAYOUT, exp) == []
    bad = [*ok[:2], line(CHILD["GS"], full_name="SOMEONE ELSE")]
    assert [p.segment for p in check(file(bad), LAYOUT, exp)] == ["GS"]
