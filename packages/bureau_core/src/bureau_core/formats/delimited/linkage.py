"""Read a written group/record delimited file (Commercial) back into its borrower sets and check that every segment of a
set belongs to the set's account (owner 2026-12-10, "1b"): the BS is the borrower of the account's sanction, and each
RS, GS and SS row is one of that sanction's rows. A row of another borrower's sanction, a set whose account maps to no
sanction, or a borrower that is not the sanction's fails the request; the problems name the record (account, line,
segment) so the user can fix it.

The expected rows come from the customer tables (the upload), not from the snapshot the file was rendered from, so a
wrong join anywhere between the upload and the file is caught. Rows the file leaves out (validation rejected the
segment) are not problems here: the file must never carry a foreign row, it may carry fewer rows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal

from bureau_core.formats.delimited.layout import Field, Layout, Segment
from bureau_core.formats.tudf.encoding import whole_rupees


@dataclass(frozen=True)
class Person:
    """Who a BS / RS / GS line names: the PAN (letters and digits, upper case) and the name (likewise, spaces kept)."""

    pan: str = ""
    name: str = ""


@dataclass
class Expected:
    """One account's sanction as the upload holds it."""

    sanction: str  # the sanction reference number, as written
    borrower: Person
    relationships: list[Person] = field(default_factory=list)
    guarantors: list[Person] = field(default_factory=list)
    securities: list[str] = field(default_factory=list)  # value of security in whole rupees, as written in SS 2


@dataclass(frozen=True)
class Line:
    number: int  # 1-based line in the file
    tag: str
    fields: tuple[str, ...]  # fields[0] is the tag


@dataclass
class BorrowerSet:
    """A BS line and every line up to the next BS (or the trailer)."""

    lines: list[Line]

    @property
    def first_line(self) -> int:
        return self.lines[0].number

    def of(self, tag: str) -> list[Line]:
        return [x for x in self.lines if x.tag == tag]


@dataclass(frozen=True)
class Problem:
    account: str
    line: int
    segment: str
    found: str
    expected: str
    message: str


def norm_pan(value: object) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def norm_name(value: object) -> str:
    return " ".join(re.sub(r"[^A-Z0-9 ]", " ", str(value or "").upper()).split())


def person(pan: object, name: object) -> Person:
    return Person(norm_pan(pan), norm_name(name))


def money(value: object) -> str:
    return str(whole_rupees(Decimal(str(value))))


def read_sets(content: bytes, layout: Layout) -> list[BorrowerSet]:
    """The file's borrower sets in file order (header and trailer left out)."""
    enc = layout.encoding
    text = content.decode(enc.charset if enc.charset != "ascii" else "latin-1")
    sets: list[BorrowerSet] = []
    for n, raw in enumerate(text.splitlines(), 1):
        if not raw:
            continue
        parts = raw.split(enc.delimiter)
        if enc.trailing_delimiter and parts and parts[-1] == "":
            parts = parts[:-1]
        line = Line(n, parts[0], tuple(parts))
        if line.tag in (layout.header.tag, layout.trailer.tag):
            continue
        if line.tag == layout.group.tag or not sets:
            sets.append(BorrowerSet([]))
        sets[-1].lines.append(line)
    return sets


def _sources(f: Field) -> set[str]:
    return {s for s in (f.source, *(a.source for a in f.alternatives)) if s}


def positions(segment: Segment, source: str) -> list[int]:
    """The 0-based positions on the line (0 = the tag) of the fields written from `source`."""
    return [i + 1 for i, f in enumerate(segment.fields) if source in _sources(f)]


def child(layout: Layout, tag: str) -> Segment:
    return next(c for s in (layout.group, layout.record) for c in s.children if c.tag == tag)


class Reader:
    def __init__(self, layout: Layout) -> None:
        self.bs_tag, self.cr_tag = layout.group.tag, layout.record.tag
        self.account = positions(layout.record, "account_number")[0]
        self.bs_pan, self.bs_name = positions(layout.group, "id.PAN"), positions(layout.group, "full_name")
        self.people = {
            tag: (positions(child(layout, tag), "pan"), positions(child(layout, tag), "full_name"))
            for tag in ("RS", "GS")
        }
        self.ss_value = positions(child(layout, "SS"), "security_value")[0]

    @staticmethod
    def _pick(line: Line, at: list[int]) -> str:
        return next((line.fields[i] for i in at if i < len(line.fields) and line.fields[i]), "")

    def person(self, line: Line) -> Person:
        pan_at, name_at = (self.bs_pan, self.bs_name) if line.tag == self.bs_tag else self.people[line.tag]
        return person(self._pick(line, pan_at), self._pick(line, name_at))

    def name_as_written(self, line: Line) -> str:
        return self._pick(line, self.bs_name if line.tag == self.bs_tag else self.people[line.tag][1])

    def account_of(self, line: Line) -> str:
        return line.fields[self.account] if self.account < len(line.fields) else ""

    def value(self, line: Line) -> str:
        return line.fields[self.ss_value] if self.ss_value < len(line.fields) else ""


def same(found: Person, expected: Person) -> bool:
    """The same party: the same PAN when the file has one; else the same name (the file may have cut a long name)."""
    if found.pan:
        return found.pan == expected.pan
    return bool(found.name) and bool(expected.name) and expected.name.startswith(found.name)


def show(p: Person) -> str:
    return " / ".join(x for x in (p.name, p.pan) if x) or "(blank)"


def check(content: bytes, layout: Layout, expected: dict[str, Expected]) -> list[Problem]:
    """Every problem of the written file against the upload: `expected` maps each account number to its sanction."""
    r = Reader(layout)
    problems: list[Problem] = []
    for s in read_sets(content, layout):
        bs, crs = s.of(r.bs_tag), s.of(r.cr_tag)
        first = s.lines[0]
        if len(bs) != 1 or len(crs) != 1:
            accounts = ", ".join(r.account_of(c) for c in crs) or "(none)"
            problems.append(Problem(accounts, first.number, "set", f"{len(bs)} BS, {len(crs)} CR", "1 BS, 1 CR",
                                    "A borrower set must hold exactly one BS and one CR line"))  # fmt: skip
            continue
        account = r.account_of(crs[0])
        exp = expected.get(account)
        if exp is None:
            problems.append(Problem(account, crs[0].number, "CR", account, "an account of an uploaded sanction",
                                    "The account maps to no uploaded sanction"))  # fmt: skip
            continue
        borrower = r.person(bs[0])
        if not same(borrower, exp.borrower):
            problems.append(Problem(account, bs[0].number, "BS", show(borrower), show(exp.borrower),
                                    f"The borrower is not sanction {exp.sanction}'s borrower"))  # fmt: skip
        for tag, allowed in (("RS", exp.relationships), ("GS", exp.guarantors)):
            for line in s.of(tag):
                found = r.person(line)
                if not any(same(found, a) for a in allowed):
                    problems.append(Problem(account, line.number, tag, show(found),
                                            "; ".join(show(a) for a in allowed) or "(none in the upload)",
                                            f"This {tag} row is not one of sanction {exp.sanction}'s rows"))  # fmt: skip
        for line in s.of("SS"):
            value = r.value(line)
            if value not in exp.securities:
                problems.append(Problem(account, line.number, "SS", value, ", ".join(exp.securities) or "(none in the upload)",
                                        f"This security is not one of sanction {exp.sanction}'s securities"))  # fmt: skip
    return problems
