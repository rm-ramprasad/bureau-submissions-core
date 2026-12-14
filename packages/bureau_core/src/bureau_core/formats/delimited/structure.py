"""The structure of a written group/record delimited file (Commercial), read back from the file itself (owner
2026-12-10, "1a"): one row per borrower set with its segment counts, and the checks that tell the credit team whether
anything needs fixing before the file is sent. Shown on screen (Summary, next to view) and in the review Excel
(File structure). These checks inform; they do not fail the request (the linkage check, linkage.py, does).

Checks, per set: segment order (BS, its children, CR, its children, in the layout's order); exactly one BS and one
CR; at least one AS; at least one RS unless the credit type needs none (9026); no GS or SS written twice. Across the
file: the trailer's counts; each account once; the accounts of one sanction carry the same GS and SS; the same
borrower PAN carries the same BS and AS lines in every set.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import pairwise

from bureau_core.formats.delimited.layout import Layout
from bureau_core.formats.delimited.linkage import BorrowerSet, Line, Reader, child, positions, read_sets, show


@dataclass
class Compared:
    """One line of this set against the earlier set's line it should equal: the fields that differ (1-based, field 1
    the tag) with both values. A line with no counterpart has `other_line` (or `this_line`) 0 and every non-blank field
    listed."""

    this_line: int
    other_line: int
    fields: list[tuple[int, str, str]]  # (field number, earlier set's value, this set's value)


@dataclass
class Difference:
    """What an issue "X differs from set N" is about, so the screen can show it value by value."""

    issue: str
    segment: str
    other_set: int
    other_account: str
    lines: list[Compared]


@dataclass
class SetRow:
    set_no: int
    line: int  # the set's first line in the file
    account: str
    sanction: str  # from the upload ("" when the account maps to no sanction)
    borrower: str
    pan: str
    counts: dict[str, int]  # segment tag -> lines in the set
    issues: list[str] = field(default_factory=list)
    differences: list[Difference] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


@dataclass
class Structure:
    tags: list[str]  # the set's segment tags in layout order (BS AS RS CR GS SS CD)
    rows: list[SetRow]
    file_issues: list[str]
    totals: dict[str, int]  # segment tag -> lines in the file; plus "sets"
    trailer: dict[str, str]  # the trailer's own counts, as written (segment tag -> value)

    @property
    def issue_count(self) -> int:
        return sum(len(r.issues) for r in self.rows) + len(self.file_issues)


def _trailer(content: bytes, layout: Layout) -> Line | None:
    enc = layout.encoding
    text = content.decode(enc.charset if enc.charset != "ascii" else "latin-1")
    for n, raw in enumerate(text.splitlines(), 1):
        if raw.startswith(layout.trailer.tag + enc.delimiter):
            parts = raw.split(enc.delimiter)
            return Line(n, parts[0], tuple(parts))
    return None


def _order(layout: Layout) -> list[str]:
    g, r = layout.group, layout.record
    return [g.tag, *(c.tag for c in g.children), r.tag, *(c.tag for c in r.children)]


def _lines(s: BorrowerSet, tag: str) -> list[tuple[str, ...]]:
    return sorted(x.fields for x in s.of(tag))


def _differs(a: tuple[str, ...], b: tuple[str, ...], skip: frozenset[int] = frozenset()) -> str:
    """The 1-based field numbers where two lines of one segment differ (field 1 is the tag)."""
    n = max(len(a), len(b))
    return ", ".join(
        str(i + 1) for i in range(n) if i not in skip and (a[i] if i < len(a) else "") != (b[i] if i < len(b) else "")
    )


def _compare(this: list[Line], other: list[Line], skip: frozenset[int] = frozenset()) -> list[Compared]:
    """Lines of one segment in two sets: equal lines set aside, the rest paired in file order; a line left over
    has no counterpart."""
    key = lambda x: tuple(v for i, v in enumerate(x.fields) if i + 1 not in skip)  # noqa: E731
    left, right = list(this), list(other)
    for x in list(left):
        match = next((y for y in right if key(y) == key(x)), None)
        if match is not None:
            left.remove(x)
            right.remove(match)
    out: list[Compared] = []
    for n in range(max(len(left), len(right))):
        a = left[n] if n < len(left) else None
        b = right[n] if n < len(right) else None
        fa, fb = (a.fields if a else ()), (b.fields if b else ())
        fields = [
            (i + 1, fb[i] if i < len(fb) else "", fa[i] if i < len(fa) else "")
            for i in range(1, max(len(fa), len(fb)))
            if i + 1 not in skip and (fa[i] if i < len(fa) else "") != (fb[i] if i < len(fb) else "")
        ]
        if fields:
            out.append(Compared(a.number if a else 0, b.number if b else 0, fields))
    return out


def _flag(row: SetRow, issue: str, segment: str, other: SetRow, lines: list[Compared]) -> None:
    row.issues.append(issue)
    row.differences.append(Difference(issue, segment, other.set_no, other.account, lines))


def _say(c: list[Compared], other_set: int) -> str:
    """The differences in words, for the review Excel: field N: 'earlier' (set M) -> 'this'."""
    parts = []
    for x in c:
        if not x.other_line:
            parts.append(f"line {x.this_line} has no match in set {other_set}")
        elif not x.this_line:
            parts.append(f"set {other_set}'s line {x.other_line} is missing here")
        else:
            parts += [f"field {n}: '{o}' (set {other_set}) -> '{t}'" for n, o, t in x.fields]
    return "; ".join(parts)


def structure(
    content: bytes, layout: Layout, sanction_of: dict[str, str], relationship_optional: set[str] | None = None
) -> Structure:
    """`sanction_of` maps account number -> sanction reference (the upload); `relationship_optional` holds the credit
    type codes (as written in CR) whose sets need no RS."""
    r = Reader(layout)
    tags = _order(layout)
    rank = {t: i for i, t in enumerate(tags)}
    credit_type = positions(layout.record, "account_type")
    optional = relationship_optional or set()
    # BS fields written from the account (branch codes) differ between one borrower's accounts by design
    per_account = frozenset(i + 1 for i, f in enumerate(layout.group.fields) if (f.source or "").startswith("account."))
    sets = read_sets(content, layout)
    rows: list[SetRow] = []
    by_account: dict[str, list[int]] = defaultdict(list)
    by_sanction: dict[str, list[tuple[SetRow, BorrowerSet]]] = defaultdict(list)
    by_pan: dict[str, list[tuple[SetRow, BorrowerSet]]] = defaultdict(list)
    as_tag, rs_tag = (c.tag for c in layout.group.children[:2])
    gs_tag, ss_tag = child(layout, "GS").tag, child(layout, "SS").tag

    for n, s in enumerate(sets, 1):
        counts = Counter(x.tag for x in s.lines)
        bs, crs = s.of(r.bs_tag), s.of(r.cr_tag)
        who = r.person(bs[0]) if bs else None
        account = ", ".join(r.account_of(c) for c in crs)
        row = SetRow(n, s.first_line, account, ", ".join(dict.fromkeys(sanction_of.get(r.account_of(c), "") for c in crs)),
                     r.name_as_written(bs[0]) if bs else "", who.pan if who else "", {t: counts.get(t, 0) for t in tags})  # fmt: skip
        unknown = sorted(set(counts) - set(rank))
        if unknown:
            row.issues.append(f"Unexpected segment(s) {', '.join(unknown)}")
        seen = [x for x in s.lines if x.tag in rank]
        wrong = next((b for a, b in pairwise(seen) if rank[b.tag] < rank[a.tag]), None)
        if wrong is not None:
            row.issues.append(f"{wrong.tag} at line {wrong.number} is out of order (expected {' → '.join(tags)})")
        if len(bs) != 1:
            row.issues.append(f"{len(bs)} BS lines (expected 1)")
        if len(crs) != 1:
            row.issues.append(f"{len(crs)} CR lines (expected 1)")
        if not counts.get(as_tag):
            row.issues.append(f"No {as_tag} (address) line")
        types = {c.fields[credit_type[0]] for c in crs if credit_type and credit_type[0] < len(c.fields)}
        if not counts.get(rs_tag) and not (types and types <= optional):
            row.issues.append(
                f"No {rs_tag} (relationship) line; only credit type(s) {', '.join(sorted(optional)) or '-'} may have none"
            )
        # a guarantor is the same person (PAN, else name) even when other details differ; a security, the same line
        guarantors = Counter(show(r.person(x)) for x in s.of(gs_tag))
        securities = Counter(x.fields for x in s.of(ss_tag))
        for who_, times in guarantors.items():
            if times > 1:
                row.issues.append(f"{gs_tag} written {times} times: {who_}")
        for line, times in securities.items():
            if times > 1:
                value = line[r.ss_value] if r.ss_value < len(line) else ""
                row.issues.append(f"{ss_tag} written {times} times: value {value}")
        rows.append(row)
        for c in crs:
            by_account[r.account_of(c)].append(n)
        if len(crs) == 1 and row.sanction:
            by_sanction[row.sanction].append((row, s))
        if who and who.pan:
            by_pan[who.pan].append((row, s))

    file_issues: list[str] = []
    for account, at in by_account.items():
        if len(at) > 1:
            file_issues.append(f"Account {account} is in {len(at)} sets ({', '.join(map(str, at))})")
    for sanction, group in by_sanction.items():
        first_row, first = group[0]
        for row, s in group[1:]:
            for tag in (gs_tag, ss_tag):
                if _lines(s, tag) != _lines(first, tag):
                    msg = f"{tag} differs from account {first_row.account} (set {first_row.set_no}) of the same sanction {sanction}"
                    _flag(row, msg, tag, first_row, _compare(s.of(tag), first.of(tag)))
    for pan, group in by_pan.items():
        first_row, first = group[0]
        for row, s in group[1:]:
            a, b = first.of(r.bs_tag)[0].fields, s.of(r.bs_tag)[0].fields
            fields = _differs(a, b, per_account)
            if fields:
                msg = f"BS differs from set {first_row.set_no} (same PAN {pan}) in field(s) {fields}"
                _flag(row, msg, r.bs_tag, first_row, _compare(s.of(r.bs_tag), first.of(r.bs_tag), per_account))
            if _lines(s, as_tag) != _lines(first, as_tag):
                msg = f"{as_tag} lines differ from set {first_row.set_no} (same PAN {pan})"
                _flag(row, msg, as_tag, first_row, _compare(s.of(as_tag), first.of(as_tag)))

    totals = {"sets": len(sets), **{t: sum(row.counts[t] for row in rows) for t in tags}}
    trailer: dict[str, str] = {}
    ts = _trailer(content, layout)
    if ts is None:
        file_issues.append(f"No {layout.trailer.tag} (trailer) line")
    else:
        for tag in (r.bs_tag, r.cr_tag):
            at = positions(layout.trailer, f"count.{tag}")
            if at:
                written = ts.fields[at[0]] if at[0] < len(ts.fields) else ""
                trailer[tag] = written
                if written.strip() != str(totals[tag]):
                    file_issues.append(
                        f"The trailer says {written or '(blank)'} {tag} lines; the file has {totals[tag]}"
                    )
    return Structure(tags, rows, file_issues, totals, trailer)


def sheet(st: Structure) -> list[list]:
    """The review Excel's File structure sheet: the checks first, then a row per set, then the totals."""
    out: list[list] = [["File structure", "OK" if not st.issue_count else f"{st.issue_count} issue(s) to look at"], []]
    if st.file_issues:
        out += [["File-level issue"]] + [[x] for x in st.file_issues] + [[]]
    out.append(["Set", "Line", "Account", "Sanction", "Borrower", "PAN", *st.tags, "Status", "Issues", "What differs"])
    for r in st.rows:
        out.append([r.set_no, r.line, r.account, r.sanction, r.borrower, r.pan, *(r.counts[t] for t in st.tags),
                    "OK" if r.ok else "Check", "; ".join(r.issues),
                    " | ".join(f"{d.segment}: {_say(d.lines, d.other_set)}" for d in r.differences)])  # fmt: skip
    out += [[], ["Totals", "Lines"], ["Borrower sets", st.totals["sets"]]]
    out += [[t, st.totals[t]] for t in st.tags]
    out += [[f"Trailer says {t}", v] for t, v in st.trailer.items()]
    return out


def as_json(st: Structure) -> dict:
    return {
        "tags": st.tags,
        "issue_count": st.issue_count,
        "file_issues": st.file_issues,
        "totals": st.totals,
        "trailer": st.trailer,
        "rows": [
            {
                "set": r.set_no,
                "line": r.line,
                "account": r.account,
                "sanction": r.sanction,
                "borrower": r.borrower,
                "pan": r.pan,
                "counts": r.counts,
                "issues": r.issues,
                "differences": [
                    {
                        "issue": d.issue,
                        "segment": d.segment,
                        "other_set": d.other_set,
                        "other_account": d.other_account,
                        "lines": [
                            {
                                "this_line": c.this_line,
                                "other_line": c.other_line,
                                "fields": [{"field": n, "other": o, "this": t} for n, o, t in c.fields],
                            }
                            for c in d.lines
                        ],
                    }
                    for d in r.differences
                ],
            }
            for r in st.rows
        ],
    }
