"""Uploads page, in the background (owner 2026-11-12): an upload is recorded at once (input_load, stage RECEIVED) and
processed by the worker, stage by stage, so the page can show where it is and no web request runs long enough to be
cut off:

  RECEIVED -> LOADING (sheets into staging) -> CHECKING (input_checks.yaml) -> SAVING (customer tables) -> DONE

DONE whatever the result; the row says what happened: status (LOADED / FAILED), the checks, applied_at and
apply_summary ("Not saved: <why>" when saving failed). Every failure is caught and kept with the upload.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import Engine, func, insert, select, update

from app import audit
from app.configstore.settings import data_source
from app.ports.files import FileStore
from canonical.db import utcnow
from canonical.staging.checks import run_checks
from canonical.staging.tables import input_load, input_save_item
from sources.excel import load_workbook

log = logging.getLogger(__name__)

DATED_CHECKS = ("in_source",)  # need the loan system for a date: a request's checks, not the Uploads page's
RECEIVED, LOADING, CHECKING, SAVING, DONE = "RECEIVED", "LOADING", "CHECKING", "SAVING", "DONE"
WAITING = "WAITING"  # checked, waiting for the uploader to confirm the changes (owner 2026-12-01; NVARCHAR(20))
INTERRUPTED_AFTER = timedelta(minutes=10)  # a stage that has not moved for this long: the processing stopped
INTERRUPTED = "Not saved: the upload was interrupted (the server stopped while processing it). Upload it again."


def db_reason(exc: BaseException) -> str:
    """A database or code error in a line the page can show: the driver's message without its codes and prefixes."""
    orig = getattr(exc, "orig", None)  # the driver's error (pyodbc: args = (sqlstate, message))
    text = str(orig.args[-1]) if orig is not None and orig.args else str(orig or exc)
    text = re.sub(r"\[[^\]]*\]", "", text)  # [23000] [Microsoft][ODBC Driver 18 ...][SQL Server]
    text = re.sub(r"\(\d+\) \(SQL\w+\)", "", text).strip(" ('\")")
    return " ".join(text.split())[:400] or type(exc).__name__


def interrupted(row: Any) -> bool:
    """True if the upload's processing stopped without finishing (no stage change for INTERRUPTED_AFTER)."""
    stage = getattr(row, "stage", None)
    since = getattr(row, "stage_at", None) or row.loaded_at
    return stage not in (None, DONE, WAITING) and since is not None and utcnow() - since > INTERRUPTED_AFTER


def record_upload(engine: Engine, store: FileStore, *, tenant_id: str, submission_type: str, data: bytes,
                  file_name: str, loaded_by: str, as_of_date: date, content_type: str) -> int:  # fmt: skip
    """Keep the workbook and record the upload (stage RECEIVED); returns its load_id. An earlier upload of the same
    type still waiting for confirmation is discarded: the newer file replaces it."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    key = f"{tenant_id}/uploads/{submission_type.lower()}-{as_of_date:%Y%m%d}-{stamp}.xlsx"
    uri = store.put(key, data, content_type)
    now = utcnow()
    _discard_waiting(engine, tenant_id, submission_type, "a newer upload of this type replaced it")
    with engine.begin() as conn:
        key_row = (
            conn.execute(
                insert(input_load).values(
                    tenant_id=tenant_id, submission_type=submission_type, batch_id=None, file_name=file_name[:255],
                    file_uri=uri, sha256=hashlib.sha256(data).hexdigest(), status="RECEIVED", loaded_by=loaded_by,
                    loaded_at=now, as_of_date=as_of_date, stage=RECEIVED, stage_at=now,
                )
            ).inserted_primary_key
        )  # fmt: skip
    assert key_row is not None
    return int(key_row[0])


def _stage(engine: Engine, load_id: int, stage: str, **values: Any) -> None:
    with engine.begin() as conn:
        conn.execute(update(input_load).where(input_load.c.load_id == load_id)
                     .values(stage=stage, stage_at=utcnow(), **values))  # fmt: skip


def _items(engine: Engine, load_id: int, items: list[dict[str, Any]]) -> None:
    """What the save left out or noted, one row each (input_save_item; the upload's details page lists them)."""
    if not items:
        return
    with engine.begin() as conn:
        conn.execute(insert(input_save_item), [
            {"load_id": load_id, "code": i["code"], "sanction_reference_number": i.get("sanction_reference_number"),
             "account_number": i.get("account_number"), "message": str(i["message"])[:1000]}
            for i in items
        ])  # fmt: skip


@dataclass(frozen=True)
class Processed:
    load_id: int
    ran: bool  # False: not RECEIVED any more (a duplicate queue delivery): nothing done
    message: str = ""
    ok: bool = True


def process_upload(engine: Engine, store: FileStore, load_id: int) -> Processed:
    """Load, check and (types on the customer tables) save one recorded upload. Safe to call twice: only a RECEIVED
    upload is processed (claimed atomically)."""
    t = input_load.c
    with engine.begin() as conn:
        claimed = conn.execute(update(input_load).where(t.load_id == load_id, t.stage == RECEIVED)
                               .values(stage=LOADING, stage_at=utcnow())).rowcount  # fmt: skip
        row = conn.execute(select(input_load).where(t.load_id == load_id)).one_or_none()
    if not claimed or row is None:
        log.info("Upload %s is not waiting to be processed: skipped", load_id)
        return Processed(load_id, ran=False)
    kind, name, as_of = row.submission_type, row.file_name, row.as_of_date
    error = None
    applied = False
    waiting = False
    checks = None
    try:
        data = b"".join(store.read_chunks(row.file_uri))
        result = load_workbook(engine, kind, data, tenant_id=row.tenant_id, file_name=name, loaded_by=row.loaded_by,
                               batch_id=None, file_uri=row.file_uri, as_of_date=as_of, load_id=load_id)  # fmt: skip
        if result.status != "LOADED":
            message, ok = "The workbook was not loaded: " + "; ".join(i.message for i in result.errors), False
        else:
            _stage(engine, load_id, CHECKING)
            checks = run_checks(engine, load_id, kind, as_of, skip_kinds=DATED_CHECKS)
            if not checks.passed:
                message, ok = (f"{name}: {checks.blocking} row(s) fail blocking data-quality checks. Fix the workbook "
                               "and upload it again."), False  # fmt: skip
            elif data_source(engine, row.tenant_id, kind) == "master":  # saved only once the uploader confirms
                waiting = True
                message, ok = (f"{name} passed the checks. Review what it changes in the customer tables and confirm "
                               "to save it."), True  # fmt: skip
            else:
                message, ok = (f"{name} loaded and checked. {kind.title()} is on the source views (Admin page, data "
                               "source): attach the workbook to a request as before."), True  # fmt: skip
    except Exception as exc:  # reading the file, loading, checking: the upload says why
        log.exception("Processing upload %s failed", load_id)
        error = db_reason(exc)
        message, ok = f"{name} could not be processed: {error}", False
        _stage(engine, load_id, LOADING, apply_summary=f"Not processed: {error}"[:1000])
        waiting = False
    _stage(engine, load_id, WAITING if waiting else DONE)
    with engine.connect() as conn:
        final = conn.execute(select(input_load).where(t.load_id == load_id)).one()
    audit.record(
        engine, row.loaded_by, "DATA_UPLOADED", tenant_id=row.tenant_id, target=load_id, submission_type=kind,
        as_of_date=as_of.isoformat() if as_of else None, file_name=name, status=final.status,
        dq_blocking=checks.blocking if checks else None, dq_warnings=checks.warnings if checks else None,
        applied=applied, error=error,
    )  # fmt: skip
    return Processed(load_id, ran=True, message=message, ok=ok)


# ---------------------------------------------------------------- preview (owner 2026-12-01: see the changes before saving)
PREVIEW_ROWS = 2000  # changes listed on the page; the counts are always complete


def _plain(v: Any) -> Any:
    """A value as the page shows it: dates as YYYY-MM-DD, amounts as text, lists of rows as they are."""
    if isinstance(v, list):
        return [{k: _plain(x) for k, x in r.items()} for r in v]
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if v is None or isinstance(v, (str, int, bool)):
        return v
    return str(v)


HELD_CODES = {"KEY_NOT_TEXT", "KEY_TOO_LONG", "REF_SPELLING"}  # linkage step 2: the sanction is not saved
QUALITY_TYPES = {"COMMERCIAL"}  # as the Data quality page (owner 2026-12-10: Commercial first)


def preview_upload(engine: Engine, row: Any) -> dict[str, Any]:
    """What saving one loaded upload (its staging rows) in the customer tables would change, compared with them now.
    Nothing is saved. Raises UploadConflict when the upload cannot be saved at all (the reason in plain words)."""
    from time import monotonic

    from canonical.master.apply import preview_upload as preview_changes
    from sources.master_load import gated_inputs, with_held

    t0 = monotonic()
    sanctions, accounts, held = gated_inputs(engine, row.submission_type, row.load_id)
    t1 = monotonic()
    res = with_held(preview_changes(engine, row.tenant_id, row.load_id, sanctions, accounts), held)
    log.info("upload %s preview: read %.1fs, compare %.1fs (%d sanctions, %d accounts)", row.load_id, t1 - t0,
             monotonic() - t1, len(sanctions), len(accounts))  # fmt: skip
    changes = [{"kind": c.kind, "entity": c.entity, "key": c.key, "field": c.field, "old": _plain(c.old),
                "new": _plain(c.new)} for c in res.preview[:PREVIEW_ROWS]]  # fmt: skip
    return {
        "counts": {
            "sanctions_added": res.sanctions_added,
            "sanctions_updated": res.sanctions_updated,
            "sanctions_unchanged": res.sanctions_unchanged,
            "accounts_added": res.accounts_added,
            "accounts_updated": res.accounts_updated,
            "accounts_unchanged": res.accounts_unchanged,
            "values_changed": res.changes,
            "values_cleared": res.cleared,
        },
        "changes": changes,
        "changes_total": len(res.preview),
        "warnings": res.warnings,
        "items": res.items,
    }


def preview_quality(engine: Engine, row: Any) -> Any:
    """The Data quality page's checks on this upload (a trial save, rolled back): sources.quality.UploadFindings, or
    None when the type has no such checks. Asked for apart from the preview (owner 2026-12-22: the review shows at
    once, the warnings follow when ready)."""
    from time import monotonic

    from sources.master_load import gated_inputs
    from sources.quality import upload_findings

    if str(row.submission_type).upper() not in QUALITY_TYPES:
        return None
    t0 = monotonic()
    sanctions, accounts, _held = gated_inputs(engine, row.submission_type, row.load_id)
    out = upload_findings(engine, row.tenant_id, row.submission_type, row.load_id, sanctions, accounts)
    log.info("upload %s quality checks: %.1fs", row.load_id, monotonic() - t0)
    return out


# ---------------------------------------------------------------- confirm / discard (owner 2026-12-01)
# A checked upload of a type on the customer tables waits (stage WAITING) on its own page, which shows the preview.
# The uploader confirms (saved as previewed) or discards; leaving the page discards it. Nothing waits to be reviewed
# later: a newer upload of the same type also discards it.
DISCARDED = "Not saved: discarded"


class ConfirmError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def change_marker(engine: Engine, tenant_id: str) -> str:
    """When the tenant's customer tables last took an upload: a preview carries it, and a confirm is refused when it
    moved (another upload was saved after the preview was shown)."""
    with engine.connect() as conn:
        last = conn.execute(select(func.max(input_load.c.applied_at))
                            .where(input_load.c.tenant_id == tenant_id)).scalar()  # fmt: skip
    return last.isoformat() if last else ""


def _waiting(engine: Engine, load_id: int, tenant_id: str, user: str) -> Any:
    t = input_load.c
    with engine.connect() as conn:
        row = conn.execute(select(input_load).where(t.load_id == load_id, t.tenant_id == tenant_id)).one_or_none()
    if row is None:
        raise ConfirmError(f"No upload {load_id}", 404)
    if row.stage != WAITING:
        raise ConfirmError(f"Upload {load_id} is not waiting for confirmation (it was saved, discarded or replaced).")
    if row.loaded_by != user:
        raise ConfirmError(f"Only {row.loaded_by}, who uploaded it, can confirm or discard this upload.", 403)
    return row


def save_upload(engine: Engine, row: Any) -> tuple[bool, str, str | None]:
    """Save one checked upload in the customer tables (one transaction): (saved, message, error)."""
    from canonical.master.apply import UploadConflict
    from sources.master_load import load_upload

    load_id, name = row.load_id, row.file_name
    try:  # no date: LMS at request time; the views are in the app database
        res = load_upload(engine, engine, row.tenant_id, row.submission_type, None, load_id)
    except Exception as exc:  # nothing was saved (one transaction): say why, kept with the upload
        reason = str(exc) if isinstance(exc, UploadConflict) else db_reason(exc)
        if not isinstance(exc, UploadConflict):
            log.exception("Saving upload %s in the customer tables failed", load_id)
        _stage(engine, load_id, SAVING, apply_summary=f"Not saved: {reason}"[:1000])
        _items(engine, load_id, [{"code": "SAVE_FAILED", "message": f"Nothing was saved: {reason}"}])
        return False, f"{name} was not saved in the customer tables: {reason}", reason
    if not (res.sanctions_added or res.sanctions_updated or res.sanctions_unchanged):  # never "Saved" for nothing
        reason = (
            "the upload has no sanction with a borrower to save (no Sanction Reference Number with its borrower row)"
        )
        _stage(engine, load_id, SAVING, apply_summary=f"Not saved: {reason}"[:1000])
        _items(engine, load_id, [*res.items, {"code": "NOTHING_SAVED", "message": f"Nothing was saved: {reason}"}])
        return False, f"{name} was not saved in the customer tables: {reason}", reason
    left_out = sum(1 for i in res.items if i["code"] == "NO_BORROWER")
    held = len({i.get("sanction_reference_number") or i.get("account_number") or i["message"]
                for i in res.items if i["code"] in HELD_CODES})  # fmt: skip
    waiting = sum(1 for i in res.items if i["code"] == "PENDING_CHANGE")
    summary = (f"sanctions {res.sanctions_added} added, {res.sanctions_updated} updated; accounts "
               f"{res.accounts_added} added, {res.accounts_updated} updated; {res.changes} values changed"
               + (f"; {left_out} account(s) not saved" if left_out else "")
               + (f"; {held} held back for a key problem (see Not saved)" if held else "")
               + (f"; {waiting} held back: a change waits for approval in the LOS (see Not saved)" if waiting else "")
               + ("; many values cleared" if any(i["code"] == "MANY_CLEARED" for i in res.items) else ""))  # fmt: skip
    _items(engine, load_id, res.items)
    _stage(engine, load_id, SAVING, applied_at=utcnow(), apply_summary=summary[:1000])
    return True, f"{name} saved in the customer tables: {summary}.", None


def confirm_upload(engine: Engine, load_id: int, tenant_id: str, user: str, marker: str) -> Processed:
    """Save a waiting upload as previewed. Refused (ConfirmError) if someone else uploaded it, it is not waiting, or
    another upload was saved since the preview (marker): the page then shows the preview again."""
    row = _waiting(engine, load_id, tenant_id, user)
    t = input_load.c
    with engine.begin() as conn:  # claimed atomically: a double click saves once
        claimed = conn.execute(update(input_load).where(t.load_id == load_id, t.stage == WAITING)
                               .values(stage=SAVING, stage_at=utcnow())).rowcount  # fmt: skip
    if not claimed:
        raise ConfirmError(f"Upload {load_id} is not waiting for confirmation (it was saved, discarded or replaced).")
    if marker != change_marker(engine, tenant_id):
        _stage(engine, load_id, WAITING)
        raise ConfirmError("Another upload was saved in the customer tables after this preview was shown. Review "
                           "the changes again (the preview below is up to date) and confirm.")  # fmt: skip
    applied, message, error = save_upload(engine, row)
    _stage(engine, load_id, DONE)
    audit.record(engine, user, "UPLOAD_CONFIRMED", tenant_id=tenant_id, target=load_id,
                 submission_type=row.submission_type, file_name=row.file_name, applied=applied, error=error)  # fmt: skip
    return Processed(load_id, ran=True, message=message, ok=applied)


def discard_upload(engine: Engine, load_id: int, tenant_id: str, user: str, reason: str) -> None:
    """Leave a waiting upload unsaved (the uploader discarded it or left its page)."""
    row = _waiting(engine, load_id, tenant_id, user)
    if _discard(engine, load_id, reason):
        audit.record(engine, user, "UPLOAD_DISCARDED", tenant_id=tenant_id, target=load_id,
                     submission_type=row.submission_type, file_name=row.file_name, reason=reason)  # fmt: skip


def _discard(engine: Engine, load_id: int, reason: str) -> bool:
    t = input_load.c
    with engine.begin() as conn:
        return bool(conn.execute(update(input_load).where(t.load_id == load_id, t.stage == WAITING).values(
            stage=DONE, stage_at=utcnow(), apply_summary=f"{DISCARDED}: {reason}"[:1000])).rowcount)  # fmt: skip


def _discard_waiting(engine: Engine, tenant_id: str, submission_type: str, reason: str) -> None:
    t = input_load.c
    with engine.connect() as conn:
        ids = conn.execute(select(t.load_id).where(t.tenant_id == tenant_id, t.submission_type == submission_type,
                                                   t.stage == WAITING)).scalars().all()  # fmt: skip
    for load_id in ids:
        _discard(engine, load_id, reason)
