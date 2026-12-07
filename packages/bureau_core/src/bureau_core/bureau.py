"""Bureau profile: the only values that differ between bureau files."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import TYPE_CHECKING

from bureau_core.enums import BureauCode, SubmissionType

if TYPE_CHECKING:
    from bureau_core.formats.nesl import Creditor

# Placeholders available in file_name_pattern
PATTERN_FIELDS = "{member_id} {bureau} {cycle} {as_of:%d%m%Y} {created:%d%m%Y} {created:%H%M%S} {file} {seq:03d}"
NO_CYCLE = "AH"  # {cycle} of a run without a reporting cycle: ad hoc submission


class InvalidFileNamePatternError(ValueError):
    pass


@dataclass(frozen=True)
class BureauProfile:
    tenant_id: str
    bureau_code: BureauCode
    submission_type: SubmissionType
    display_name: str
    member_id: str
    member_short_name: str | None
    header_segment_tag: str
    file_name_pattern: str
    is_active: bool = True
    # NeSL (bureau NESL, migration 033): the creditor's details; the member ID is the PAN
    creditor_name: str | None = None
    gstin: str | None = None
    billing_address: str | None = None
    contact_email: str | None = None

    def file_name(
        self, created: datetime, as_of: date, cycle: str | None = None, file: str | None = None, seq: int = 1
    ) -> str:
        """`file`: the file's key when a format writes several files per request (MFI: SHG / JLG). A pattern without
        {file} then gets "-<file>" before the extension, so the names never collide. `seq`: the file's number among
        this bureau's files of the month (NeSL: PAN_MMDDYYYY_nnn.csv)."""
        try:
            name = self.file_name_pattern.format(
                member_id=self.member_id,
                bureau=str(self.bureau_code),
                cycle=str(cycle) if cycle else NO_CYCLE,
                created=created,
                as_of=as_of,
                file=file or "",
                seq=seq,
            )
        except (KeyError, IndexError, ValueError) as exc:
            raise InvalidFileNamePatternError(
                f"Bad file_name_pattern for {self.tenant_id}/{self.bureau_code}/{self.submission_type}: "
                f"{self.file_name_pattern!r} ({exc}). Allowed: {PATTERN_FIELDS}"
            ) from exc
        if file and "{file" not in self.file_name_pattern:
            stem, dot, ext = name.rpartition(".")
            name = f"{stem}-{file}.{ext}" if dot else f"{name}-{file}"
        return name

    def creditor(self) -> Creditor | None:
        """NeSL: the creditor row's details (the PAN is the member ID); None until every detail is filled in."""
        from bureau_core.formats.nesl import Creditor

        details = (self.creditor_name, self.member_id, self.gstin, self.billing_address, self.contact_email)
        if not all(details):
            return None
        return Creditor(*(str(d) for d in details))

    @classmethod
    def from_row(cls, row) -> BureauProfile:
        m = dict(row._mapping)
        m.pop("updated_at", None)
        m["bureau_code"] = BureauCode(m["bureau_code"])
        m["submission_type"] = SubmissionType(m["submission_type"])
        m["is_active"] = bool(m["is_active"])
        return cls(**m)
