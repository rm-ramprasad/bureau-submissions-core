"""LOS L3-3: the Word template store (migration 039, ADR 0006).

A template is a .docx with {{ placeholder }} tags (docxtpl). An upload is refused when the file is not a Word
document, a tag is broken, or it uses a placeholder that does not exist; the refusal names them. A new upload of a
name already stored is its next version: older versions stay, so a generated document always names its file.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.engine import Connection

from canonical.master.tables import los_template
from los.documents import LISTS, OBJECTS, PLACEHOLDERS

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_TEMPLATE = 10 * 1024 * 1024
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 &()'._-]{0,99}$")


class TemplateError(ValueError):
    """A template upload that is refused; the message says why, in plain words."""


@dataclass(frozen=True)
class Inspection:
    placeholders: list[str]
    per_guarantor: bool


def known_names() -> set[str]:
    return {p.name for p in PLACEHOLDERS} | set(LISTS) | set(OBJECTS) | {"loop"}


def inspect(data: bytes) -> Inspection:
    """The placeholders a template uses; TemplateError if it is not a usable template."""
    from docxtpl import DocxTemplate  # imported here: only the LOS needs it
    from jinja2 import TemplateSyntaxError

    if not data.startswith(b"PK"):
        raise TemplateError("This is not a Word document (.docx). Save it in Word as 'Word Document (.docx)'.")
    try:
        doc = DocxTemplate(io.BytesIO(data))
        used = doc.get_undeclared_template_variables()
    except TemplateSyntaxError as exc:
        raise TemplateError(f"A placeholder tag is broken near line {exc.lineno}: {exc.message}. "
                            "Check every {{ … }} and {% … %} is closed.") from exc  # fmt: skip
    except Exception as exc:  # a damaged or non-Word zip
        raise TemplateError("This file could not be read as a Word document (.docx).") from exc
    if not used:
        raise TemplateError("This file has no placeholders, so every document made from it would be the same. It looks "
                            "like a filled-in document; upload the template, with {{ … }} placeholders, instead.")  # fmt: skip
    unknown = sorted(set(used) - known_names())
    if unknown:
        raise TemplateError("Unknown placeholder(s): " + ", ".join(unknown)
                            + ". Use the names in the placeholder list.")  # fmt: skip
    return Inspection(sorted(used), "guarantor" in used)


def check_name(name: str) -> str:
    name = " ".join((name or "").split())
    if not _NAME.match(name):
        raise TemplateError("Give the template a name of up to 100 letters, digits or spaces, e.g. Sanction Letter.")
    return name


def next_version(conn: Connection, tenant_id: str, name: str) -> int:
    top = conn.execute(select(func.max(los_template.c.version))
                       .where(los_template.c.tenant_id == tenant_id, los_template.c.name == name)).scalar()  # fmt: skip
    return int(top or 0) + 1


def add(conn: Connection, *, tenant_id: str, name: str, file_name: str, file_uri: str, data: bytes,
        found: Inspection, note: str | None, user: str, now: datetime) -> tuple[int, int]:  # fmt: skip
    """Store a new version and make it the one in use. Returns (template_id, version)."""
    version = next_version(conn, tenant_id, name)
    conn.execute(update(los_template).where(los_template.c.tenant_id == tenant_id, los_template.c.name == name)
                 .values(is_active=False))  # fmt: skip
    template_id = conn.execute(los_template.insert().values(
        tenant_id=tenant_id, name=name, version=version, file_name=file_name[:200], file_uri=file_uri,
        sha256=hashlib.sha256(data).hexdigest(), per_guarantor=found.per_guarantor,
        placeholders=json.dumps(found.placeholders), is_active=True, note=(note or None) and note[:1000],
        uploaded_by=user[:100], uploaded_at=now,
    )).inserted_primary_key  # fmt: skip
    assert template_id is not None
    return int(template_id[0]), version


def retire(conn: Connection, tenant_id: str, name: str) -> bool:
    """Stop offering a template (its versions and documents stay). False if nothing was in use."""
    done = conn.execute(update(los_template)
                        .where(los_template.c.tenant_id == tenant_id, los_template.c.name == name,
                               los_template.c.is_active.is_(True)).values(is_active=False))  # fmt: skip
    return bool(done.rowcount)


def listing(conn: Connection, tenant_id: str) -> list[dict[str, Any]]:
    """Every version, newest first per name; the one in use is marked."""
    rows = conn.execute(select(los_template).where(los_template.c.tenant_id == tenant_id)
                        .order_by(los_template.c.name, los_template.c.version.desc())).mappings()  # fmt: skip
    out = []
    for r in rows:
        item = {k: r[k] for k in ("template_id", "name", "version", "file_name", "per_guarantor", "is_active",
                                  "note", "uploaded_by")}  # fmt: skip
        item["uploaded_at"] = r["uploaded_at"].isoformat(timespec="seconds")
        item["placeholders"] = json.loads(r["placeholders"] or "[]")
        out.append(item)
    return out


def get(conn: Connection, tenant_id: str, template_id: int) -> dict[str, Any] | None:
    row = conn.execute(select(los_template).where(los_template.c.tenant_id == tenant_id,
                                                  los_template.c.template_id == template_id)).mappings().first()  # fmt: skip
    return dict(row) if row else None
