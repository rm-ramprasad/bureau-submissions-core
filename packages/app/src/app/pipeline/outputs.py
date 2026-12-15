"""The three outputs of one bureau, for types with an Excel layout (types/<type>/excel_layout.yaml, e.g. consumer):

  1. bureau Excel   <stem>.xlsx         the Data Submission Form only: what is uploaded to the bureau's portal
  2. review Excel   <stem>-review.xlsx  the check sheets: Reconciliation, Column map, Sample, Mismatches,
                                        Findings, Left out, Data quality (for the credit team; the rows are in file 1)
  3. TUDF           <stem>.txt          converted from file 1 by the standalone converter (bureau_core.tudf)

File 3 is made from file 1, and the reconciliation (file 1 vs file 3, cell by cell at its TUDF place) goes into file 2.
If it does not match, only file 2 is stored and the request fails (OutputsNotMatched carries file 2's location).
"""

from __future__ import annotations

import hashlib
import io
from collections import Counter
from datetime import datetime
from pathlib import Path

import yaml
from sqlalchemy import select

from app import audit, outputfiles, reconciliation
from app.adjustments.summary import adjustments_csv
from app.bureaus import BureauProfile
from app.enums import RecordOutcome
from app.pipeline.structure import file_structure, has_structure, quality_note, sanctions
from app.render import build_excel
from app.requests import RequestResult, SubmissionRequest
from app.validation.tables import record_outcome, validation_finding
from app.version import release_version
from bureau_core.formats.excel.engine import new_workbook
from bureau_core.tudf import convert
from bureau_core.tudf.reconcile import reconcile
from bureau_core.types import pack_version, type_definition
from canonical.schema import ENTITY_TABLES
from canonical.snapshot import Snapshot
from canonical.staging.loads import loaded_workbook
from canonical.staging.tables import input_issue

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class OutputsNotMatched(Exception):
    """The TUDF does not reconcile with the bureau Excel: only the review Excel was stored."""

    def __init__(self, message: str, review_file_path: str):
        super().__init__(message)
        self.review_file_path = review_file_path


def _findings(engine, snapshot_id: int) -> list[list]:
    f = validation_finding.c
    rows = [["Rule", "Outcome", "Record type", "Account", "Borrower", "Field", "Value", "Message"]]
    with engine.connect() as conn:
        rows += [
            list(r)
            for r in conn.execute(
                select(f.rule_id, f.outcome, f.entity, f.account_key, f.party_key, f.field, f.value, f.message)
                .where(f.snapshot_id == snapshot_id)
                .order_by(f.rule_id, f.account_key, f.party_key)
            )
        ]
    return rows


def _left_out(engine, snapshot_id: int) -> list[list]:
    """Records validation rejected (not in the bureau Excel or the TUDF), with the borrower's name and the reason."""
    o, party, f = record_outcome.c, ENTITY_TABLES["party"].c, validation_finding.c
    rows = [["Account", "Borrower", "Name", "Reason rule", "Reason"]]
    with engine.connect() as conn:
        names = dict(
            conn.execute(select(party.party_key, party.full_name).where(party.snapshot_id == snapshot_id)).all()
        )
        messages = dict(conn.execute(select(f.rule_id, f.message).where(f.snapshot_id == snapshot_id)).all())
        for r in conn.execute(
            select(o.account_key, o.party_key, o.reason_rule_id)
            .where(o.snapshot_id == snapshot_id, o.outcome == str(RecordOutcome.REJECTED))
            .order_by(o.account_key, o.party_key)
        ):
            rows.append(
                [
                    r.account_key,
                    r.party_key,
                    names.get(r.party_key) or "",
                    r.reason_rule_id or "",
                    messages.get(r.reason_rule_id) or "",
                ]
            )
    return rows


def _data_quality(engine, batch_id: str | None, submission_type: str) -> list[list]:
    """The upload checks' results for the request's workbook."""
    rows = [["Severity", "Check", "Sheet", "Excel row", "Column", "Message"]]
    load_id = loaded_workbook(engine, batch_id, submission_type)
    if load_id is None:
        return [*rows, ["", "", "", "", "", "No uploaded workbook for this request"]]
    i = input_issue.c
    with engine.connect() as conn:
        rows += [
            list(r)
            for r in conn.execute(
                select(i.severity, i.code, i.sheet, i.source_row, i.column_name, i.message)
                .where(i.load_id == load_id)
                .order_by(i.issue_id)
            )
        ]
    return rows


def _loans(engine, snapshot_id: int) -> list[list]:
    """Every loan of the snapshot with its borrower and whether it is in the file (left out: the rule and reason)."""
    o, party, f = record_outcome.c, ENTITY_TABLES["party"].c, validation_finding.c
    rows = [["Account", "Borrower", "Name", "In the file", "Reason rule", "Reason"]]
    with engine.connect() as conn:
        names = dict(
            conn.execute(select(party.party_key, party.full_name).where(party.snapshot_id == snapshot_id)).all()
        )
        messages = dict(conn.execute(select(f.rule_id, f.message).where(f.snapshot_id == snapshot_id)).all())
        for r in conn.execute(
            select(o.account_key, o.party_key, o.outcome, o.reason_rule_id)
            .where(o.snapshot_id == snapshot_id)
            .order_by(o.account_key, o.party_key)
        ):
            rejected = r.outcome == str(RecordOutcome.REJECTED)
            rows.append(
                [
                    r.account_key,
                    r.party_key,
                    names.get(r.party_key) or "",
                    "no" if rejected else "yes",
                    r.reason_rule_id or "" if rejected else "",
                    messages.get(r.reason_rule_id) or "" if rejected else "",
                ]
            )
    return rows


def _adjustments(engine, snapshot_id: int) -> list[list]:
    """The user's exclusions and overrides applied to this snapshot (old -> new); header only when there are none."""
    import csv

    text = adjustments_csv(engine, snapshot_id)
    rows = [r for r in csv.reader(io.StringIO(text)) if r and not r[0].startswith("#")]
    return rows or [
        [
            "adjustment_id",
            "kind",
            "entered_key",
            "effect",
            "account_key",
            "party_key",
            "field",
            "old_value",
            "new_value",
            "reason",
            "entered_by",
        ]
    ]


def _workbook(sheets: dict[str, list[list]]) -> bytes:
    """A new workbook of these sheets (name -> rows), header rows bold, written row by row."""
    return new_workbook(sheets)


def _file_summary(content: bytes, name: str, bureau: BureauProfile, snapshot: Snapshot, delimiter: str) -> list[list]:
    """Read from the file itself: one line per segment, the tag is the first field."""
    lines = [ln for ln in content.decode("ascii", errors="replace").splitlines() if ln]
    head = lines[0].split(delimiter) if lines else []
    if "RELTOCNTRCT" in head:  # NeSL: a header line, then one line per row kind (creditor, Debtor, loandtls ...)
        import csv

        at = head.index("RELTOCNTRCT")
        tags = Counter(r[at] if len(r) > at else "" for r in csv.reader(lines[1:]))
    else:
        tags = Counter(ln.split(delimiter, 1)[0] for ln in lines)
    rows: list[list] = [
        ["Item", "Value"],
        ["File", name],
        ["Bureau", str(bureau.bureau_code)],
        ["Member ID", bureau.member_id or ""],
        ["As of", f"{snapshot.as_of_date:%d-%m-%Y}"],
        ["Size (bytes)", len(content)],
        ["SHA-256", hashlib.sha256(content).hexdigest()],
        ["Lines", len(lines)],
        ["", ""],
        ["Segment", "Lines"],
    ]
    return rows + [[tag, n] for tag, n in tags.items()]


def _fingerprint(services, request, snapshot, bureau, kind, name, uri, content, records=None) -> None:
    """L4: the stored file's fingerprint (SHA-256, size, records) and what built it (release, pack version), for
    proving later what was generated and with which logic; audited as FILE_GENERATED."""
    pack = pack_version(snapshot.submission_type)
    release = release_version()
    sha = outputfiles.record_file(
        services.app_engine,
        request_id=request.request_id,
        snapshot_id=snapshot.snapshot_id,
        bureau_code=str(bureau.bureau_code),
        kind=kind,
        file_name=name,
        file_uri=uri,
        content=content,
        record_count=records,
        release_version=release,
        pack_version=pack.version,
        pack_checksum=pack.checksum,
    )
    audit.record(
        services.app_engine,
        "system",
        "FILE_GENERATED",
        tenant_id=request.tenant_id,
        target=request.request_id,
        file=name,
        kind=kind,
        bureau=str(bureau.bureau_code),
        sha256=sha,
        release=release,
        pack=f"{snapshot.submission_type} {pack.version}",
        pack_checksum=pack.checksum,
    )


def _rejected(engine, snapshot_id: int) -> int:
    o = record_outcome.c
    with engine.connect() as conn:
        return len(
            conn.execute(
                select(o.account_key).where(o.snapshot_id == snapshot_id, o.outcome == str(RecordOutcome.REJECTED))
            ).all()
        )


LINKAGE_CHECKED = {"COMMERCIAL"}  # owner 2026-12-10: Commercial first, Consumer later


def _expected(services, tenant, snapshot: Snapshot, submission_type: str) -> dict:
    """account number -> its sanction as uploaded (sources.linkage), for the types whose file is linkage-checked."""
    if submission_type.upper() not in LINKAGE_CHECKED:
        return {}
    from sources.linkage import expected_rows

    return expected_rows(services.app_engine, tenant.tenant_id, submission_type, snapshot.as_of_date)


def _linkage(submission_type: str, layout_file: Path, named, expected: dict) -> list:
    """Every segment of the written file(s) tied to the wrong sanction or borrower (bureau_core linkage.check)."""
    if submission_type.upper() not in LINKAGE_CHECKED:
        return []
    from bureau_core.formats.delimited.layout import load_layout
    from bureau_core.formats.delimited.linkage import check

    layout = load_layout(layout_file)
    return [p for _key, _name, content, _stats in named for p in check(content, layout, expected)]


def structure_sheet_of(content: bytes, submission_type: str, sanction_of: dict[str, str], note=None) -> list[list]:
    """`note(st)`: the Data quality line for this file's borrowers (needs the customer tables)."""
    from bureau_core.formats.delimited.structure import sheet

    st = file_structure(content, submission_type, sanction_of)
    return sheet(st, note(st) if note else "")


def _linkage_sheet(problems: list) -> list[list]:
    rows: list[list] = [["Account", "Line", "Segment", "Found in the file", "Expected (upload)", "Problem"]]
    return rows + [[p.account, p.line, p.segment, p.found, p.expected, p.message] for p in problems]


def _linkage_message(problems: list) -> str:
    shown = "; ".join(
        f"account {p.account} line {p.line} {p.segment}: {p.message} (found {p.found})" for p in problems[:3]
    )
    more = f" and {len(problems) - 3} more" if len(problems) > 3 else ""
    return (
        f"Linkage check failed: {len(problems)} segment(s) do not belong to their account's sanction: {shown}{more}. "
        "No bureau file was kept; see the Linkage problems sheet of the review Excel."
    )


def generate_file_with_review(
    services, tenant, request: SubmissionRequest, snapshot: Snapshot, bureau: BureauProfile, write_files
) -> RequestResult:
    """Types without an Excel layout (commercial, MFI): the bureau file(s) from the type's engine, plus a review Excel
    (Summary, Loans, Findings, Data quality) for the credit team. The files are never changed by the review. A format
    that writes several files per request (MFI: SHG and JLG + Individual, ADR 0003) gets each stored and fingerprinted;
    the request shows the first, the Submitted files page lists all."""
    created = datetime.now()
    outputs = write_files(services, request, snapshot, bureau, created)
    if sum(stats.written for _key, _content, stats in outputs) == 0:
        total = sum(stats.total_records for _key, _content, stats in outputs)
        raise ValueError(
            f"No accepted records to submit: all {total} records were rejected by "
            f"validation. Review the findings of snapshot {snapshot.snapshot_id} (no file written)."
        )
    engine, folder = services.app_engine, f"{tenant.tenant_id}/{request.batch_id}"
    submission_type = str(request.submission_type)
    layout_file = type_definition(submission_type).path("layout.yaml")
    layout = yaml.safe_load(layout_file.read_text(encoding="utf-8")) if layout_file.exists() else {}
    delimiter = (layout.get("encoding") or {}).get("delimiter", "|" if layout else ",")  # NeSL: CSV, no layout.yaml
    # the file's number in the month ({seq:03d}, NeSL): every bureau file of this NBFC, type and bureau counts
    seq = outputfiles.next_sequence(engine, tenant.tenant_id, submission_type, str(bureau.bureau_code),
                                    snapshot.as_of_date)  # fmt: skip
    several = len(outputs) > 1 or outputs[0][0] is not None
    named = []
    for key, content, stats in outputs:
        name = bureau.file_name(
            created, snapshot.as_of_date, request.reporting_cycle, file=key if several else None, seq=seq
        )
        if Path(name).name != name:
            raise ValueError(f"File name {name!r} from the bureau profile must not contain a path")
        named.append((key, name, content, stats))
    expected = _expected(services, tenant, snapshot, submission_type)
    linkage_problems = _linkage(submission_type, layout_file, named, expected)
    structure_sheet = (  # owner 2026-12-10 ("1a"): the file read back, one row per borrower set, with its checks
        {
            "File structure": structure_sheet_of(
                named[0][2],
                submission_type,
                sanctions(expected),
                (lambda st: quality_note(engine, tenant.tenant_id, submission_type, st)) if expected else None,
            )
        }
        if has_structure(submission_type) and not several
        else {}
    )
    summary: list[list] = []
    for _key, name, content, _stats in named:
        summary += ([["", ""]] if summary else []) + _file_summary(content, name, bureau, snapshot, delimiter)
    stem = Path(named[0][1]).stem
    review = _workbook(
        {
            **({"Linkage problems": _linkage_sheet(linkage_problems)} if linkage_problems else {}),
            "Summary": summary,
            **structure_sheet,
            "Loans": _loans(engine, snapshot.snapshot_id),
            "Findings": _findings(engine, snapshot.snapshot_id),
            "Exceptions applied": _adjustments(engine, snapshot.snapshot_id),
            "Data quality": _data_quality(engine, snapshot.batch_id, submission_type),
        }
    )
    if linkage_problems:  # owner 2026-12-10: a segment tied to the wrong borrower fails the request, no file kept
        review_uri = services.store.put(f"{folder}/{stem}-review.xlsx", review, XLSX)
        _fingerprint(
            services, request, snapshot, bureau, outputfiles.REVIEW_EXCEL, f"{stem}-review.xlsx", review_uri, review
        )
        raise OutputsNotMatched(_linkage_message(linkage_problems), review_uri)
    uris = []
    for _key, name, content, stats in named:
        uri = services.store.put(f"{folder}/{name}", content, "text/plain")  # never overwrites
        _fingerprint(services, request, snapshot, bureau, outputfiles.BUREAU_FILE, name, uri, content, stats.written)
        uris.append(uri)
    review_uri = services.store.put(f"{folder}/{stem}-review.xlsx", review, XLSX)
    _fingerprint(
        services, request, snapshot, bureau, outputfiles.REVIEW_EXCEL, f"{stem}-review.xlsx", review_uri, review
    )
    if several:  # per-file stats count the records each file selected; rejected records belong to no file
        rejected = _rejected(engine, snapshot.snapshot_id)
        written = sum(st.written for *_, st in named)
        return RequestResult(
            output_file_name=named[0][1],
            output_file_path=uris[0],
            review_file_path=review_uri,
            total_records=sum(st.total_records for *_, st in named) + rejected,
            accepted_records=written,
            rejected_records=rejected,
            duplicate_records=sum(st.duplicates for *_, st in named),
        )
    _key, name, _content, stats = named[0]
    return RequestResult(
        output_file_name=name,
        output_file_path=uris[0],
        review_file_path=review_uri,
        total_records=stats.total_records,
        accepted_records=stats.written,
        rejected_records=stats.rejected,
        duplicate_records=stats.duplicates,
    )


def generate_outputs(
    services, tenant, request: SubmissionRequest, snapshot: Snapshot, bureau: BureauProfile
) -> RequestResult:
    created = datetime.now()
    tudf_name = bureau.file_name(created, snapshot.as_of_date, request.reporting_cycle)
    if Path(tudf_name).name != tudf_name:
        raise ValueError(f"File name {tudf_name!r} from the bureau profile must not contain a path")
    stem = Path(tudf_name).stem
    engine, folder = services.app_engine, f"{tenant.tenant_id}/{request.batch_id}"
    submission_type = str(request.submission_type)

    excel = build_excel(engine, snapshot.snapshot_id, bureau, submission_type)
    if excel.rows == 0:
        raise ValueError(
            f"No accepted records to submit: all {excel.rejected} records were rejected by validation. "
            f"Review the findings of snapshot {snapshot.snapshot_id} (no file written)."
        )
    tudf = convert(
        excel.content,
        submission_type=submission_type,
        bureau=str(bureau.bureau_code),
        member_id=bureau.member_id,
        member_short_name=bureau.member_short_name,
        header_tag=bureau.header_segment_tag,
        as_of_date=snapshot.as_of_date,
        cycle=str(request.reporting_cycle) if request.reporting_cycle else None,
    )
    recon = reconcile(excel.content, tudf.content, submission_type)
    # kept in the database too (issue #39): trends across months, and the result outlives the files
    reconciliation.save(
        engine, request.request_id, snapshot.snapshot_id, submission_type, str(bureau.bureau_code), recon
    )
    sheets = recon.sheets()
    sheets["Findings"] = _findings(engine, snapshot.snapshot_id)
    sheets["Left out"] = _left_out(engine, snapshot.snapshot_id)
    sheets["Exceptions applied"] = _adjustments(engine, snapshot.snapshot_id)
    sheets["Data quality"] = _data_quality(engine, snapshot.batch_id, submission_type)
    if tudf.warnings:
        sheets["Conversion warnings"] = [["Warning"]] + [[w] for w in tudf.warnings]
    # The review Excel holds the check sheets only (owner decision 2026-11-06): the rows are in the bureau Excel, and
    # copying them into the review file made the app hold the whole form in memory (over 5 GB at 1 lakh rows).
    review = new_workbook(sheets)
    review_uri = services.store.put(f"{folder}/{stem}-review.xlsx", review, XLSX)
    _fingerprint(
        services, request, snapshot, bureau, outputfiles.REVIEW_EXCEL, f"{stem}-review.xlsx", review_uri, review
    )
    if not recon.matched:
        mismatched = reconciliation.mismatch_count(recon)
        raise OutputsNotMatched(
            f"Reconciliation NOT MATCHED for {bureau.bureau_code}: {mismatched} problem(s) "
            "between the bureau Excel and the TUDF. Only the review Excel was kept; see its "
            "Reconciliation and Mismatches sheets.",
            review_uri,
        )
    excel_uri = services.store.put(f"{folder}/{stem}.xlsx", excel.content, XLSX)  # never overwrites
    tudf_uri = services.store.put(f"{folder}/{tudf_name}", tudf.content, "text/plain")
    _fingerprint(
        services,
        request,
        snapshot,
        bureau,
        outputfiles.BUREAU_EXCEL,
        f"{stem}.xlsx",
        excel_uri,
        excel.content,
        excel.rows,
    )
    _fingerprint(
        services,
        request,
        snapshot,
        bureau,
        outputfiles.BUREAU_FILE,
        tudf_name,
        tudf_uri,
        tudf.content,
        tudf.stats.written,
    )
    return RequestResult(
        output_file_name=tudf_name,
        output_file_path=tudf_uri,
        excel_file_path=excel_uri,
        review_file_path=review_uri,
        total_records=excel.rows + excel.rejected,
        accepted_records=tudf.stats.written,
        rejected_records=excel.rejected,
        duplicate_records=tudf.stats.duplicates,
    )
