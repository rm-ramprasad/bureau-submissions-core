"""LOS L3-4: make a Word document from a template for an approved sanction, and keep every copy (owner 2026-12-25).

The copy is stored with who made it, when, the template version, the sanction version and every value it was
filled with (los_document, migration 039), so what was handed out can always be shown again.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Connection

from canonical.master.tables import dm_sanction, los_document, los_template
from los import documents

CORPORATE = "Corporate"  # a template made per guarantor is made for each corporate guarantor (owner 2026-12-25)


class DocumentError(ValueError):
    """A document that cannot be made; the message says why, in plain words."""


@dataclass(frozen=True)
class Made:
    data: bytes
    file_name: str
    values: dict[str, Any]


def render(template: bytes, values: dict[str, Any]) -> bytes:
    from docxtpl import DocxTemplate  # only the LOS needs it

    doc = DocxTemplate(io.BytesIO(template))
    doc.render(values, autoescape=True)  # & and < in names stay valid Word XML
    _fill_empty_cells(doc.docx)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _fill_empty_cells(document: Any) -> None:
    """A {%p for %} loop with nothing to repeat (a sanction with no assets) leaves its table cell without a paragraph,
    and Word then calls the file unreadable. Each such cell gets one empty paragraph back."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    for tc in document.element.body.iter(qn("w:tc")):
        if tc.find(qn("w:p")) is None:
            tc.append(OxmlElement("w:p"))


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")[:80] or "document"


def make(conn: Connection, template: dict[str, Any], template_file: bytes, sanction_id: int,
         guarantor_number: int | None, *, today: datetime) -> Made:  # fmt: skip
    """Fill a template for one sanction. A per-guarantor template needs one of the sanction's guarantors."""
    values = documents.document_data(conn, sanction_id, today=today.date(), guarantor_number=guarantor_number)
    numbers = corporate_numbers(values)
    if template["per_guarantor"]:
        if not numbers:
            raise DocumentError(f"{template['name']} is made for each corporate guarantor, and this sanction has none.")
        if guarantor_number is None or str(guarantor_number) not in numbers:
            raise DocumentError(f"Choose the corporate guarantor for {template['name']} ({', '.join(numbers)}).")
    else:
        guarantor_number = None
    ref = str(values.get("sanction_reference_number") or sanction_id)
    who = f"_G{guarantor_number}" if guarantor_number else ""
    file_name = f"{_safe(template['name'])}_{_safe(ref)}{who}_{today:%Y%m%d%H%M%S}.docx"
    return Made(render(template_file, values), file_name, values)


def corporate_numbers(values: dict[str, Any]) -> list[str]:
    """The numbers of the sanction's corporate guarantors (as on the Guarantors tab, 1, 2 ...)."""
    return [g["number"] for g in values["guarantors"] if g["kind"] == CORPORATE]


def bundle(files: list[tuple[str, bytes]]) -> bytes:
    """One zip of documents; a name used twice gets a number."""
    import zipfile

    out, seen = io.BytesIO(), set()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files:
            base, n = name, 2
            while name in seen:
                name, n = base.replace(".docx", f"_{n}.docx"), n + 1
            seen.add(name)
            z.writestr(name, data)
    return out.getvalue()


def record(conn: Connection, *, tenant_id: str, sanction_id: int, template_id: int, guarantor_number: int | None,
           made: Made, file_uri: str, user: str, now: datetime) -> int:  # fmt: skip
    version = conn.execute(select(dm_sanction.c.row_version).where(dm_sanction.c.sanction_id == sanction_id)).scalar()
    try:
        apr: Decimal | None = Decimal(str(made.values.get("apr"))) if made.values.get("apr") else None
    except InvalidOperation:
        apr = None
    new_id = conn.execute(los_document.insert().values(
        tenant_id=tenant_id, sanction_id=sanction_id, template_id=template_id,
        guarantor_seq=guarantor_number if guarantor_number else None, sanction_row_version=int(version or 1),
        file_name=made.file_name[:300], file_uri=file_uri, sha256=hashlib.sha256(made.data).hexdigest(), apr=apr,
        data=json.dumps(made.values, default=str), made_by=user[:100], made_at=now,
    )).inserted_primary_key  # fmt: skip
    assert new_id is not None
    return int(new_id[0])


def listing(conn: Connection, tenant_id: str, sanction_id: int) -> list[dict[str, Any]]:
    """The documents made for a sanction, newest first."""
    d, t = los_document, los_template
    rows = conn.execute(
        select(d.c.document_id, d.c.file_name, d.c.guarantor_seq, d.c.sanction_row_version, d.c.made_by,
               d.c.made_at, t.c.name, t.c.version)
        .join(t, t.c.template_id == d.c.template_id)
        .where(d.c.tenant_id == tenant_id, d.c.sanction_id == sanction_id)
        .order_by(d.c.document_id.desc())
    ).mappings()  # fmt: skip
    return [{**dict(r), "made_at": r["made_at"].isoformat(timespec="seconds")} for r in rows]


def get(conn: Connection, tenant_id: str, document_id: int) -> dict[str, Any] | None:
    row = conn.execute(select(los_document).where(los_document.c.tenant_id == tenant_id,
                                                  los_document.c.document_id == document_id)).mappings().first()  # fmt: skip
    return dict(row) if row else None
