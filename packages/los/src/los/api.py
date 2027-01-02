"""The LOS module's routes (/api/los/...). Every route answers 404 unless the client switched the module on."""

from __future__ import annotations

import re
from collections.abc import Callable
from functools import wraps
from typing import Any

from flask import Blueprint, jsonify
from sqlalchemy import func, select

from app import audit, fixes
from app.api.auth import admin_only, current_user
from app.api.common import _tenant_required, arg, body, fail, message, svc
from app.api.modules import enabled_for_request
from app.users import CREDIT_CHECKER, CREDIT_MAKER, CREDIT_ROLES, UserError, UserRepository
from canonical.master import changes, entry_checks
from canonical.master.apply import ref_key
from canonical.master.tables import (
    CHANGE_CANCEL,
    CHANGE_EDIT,
    CHANGE_NEW,
    REQUEST_PENDING,
    REQUEST_STATES,
    SANCTION_APPROVED,
    dm_sanction,
    los_change_request,
)
from los import MODULE

bp = Blueprint("los", __name__)


def module_on[F: Callable[..., Any]](view: F) -> F:
    """404 unless the module is switched on for the caller's NBFC (Admin page, Modules)."""

    @wraps(view)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if MODULE not in enabled_for_request(svc().engine):
            fail("Not found", 404)
        return view(*args, **kwargs)

    return wrapper  # type: ignore[return-value]


@bp.get("/status")
@module_on
def status() -> Any:
    """The module is on (the pages use it to check before showing LOS actions)."""
    return jsonify(module=MODULE, enabled=True)


# ---------------------------------------------------------------- credit roles (L1-2, Admin page)
@bp.get("/roles")
@module_on
def roles() -> Any:
    """Every app user with the credit roles they hold (everyone may read; administrators change)."""
    repo = UserRepository(svc().engine)
    held = repo.all_roles()
    return jsonify(
        roles=[{"role": r, "label": label} for r, label in CREDIT_ROLES.items()],
        users=[
            {"username": u.username, "display_name": u.display_name, "email": u.email, "is_active": u.is_active,
             "roles": sorted(held.get(u.username, set()))}
            for u in repo.list()
        ],
    )  # fmt: skip


@bp.post("/roles/<username>/<role>")
@module_on
@admin_only
def set_role(username: str, role: str) -> Any:
    """Give or take a credit role: {held: true | false, reason}. One user may hold both roles."""
    b = body()
    role = role.upper()
    if not isinstance(b.get("held"), bool):
        fail("held must be true or false")
    reason = (b.get("reason") or "").strip()
    if not reason:
        fail("Give a reason for the change (it is kept in the audit trail).")
    try:
        changed = UserRepository(svc().engine).set_role(username, role, b["held"], current_user())
    except UserError as exc:
        fail(str(exc), 404)
    if not changed:
        return message("Nothing changed.")
    audit.record(svc().engine, current_user(), "ROLE_GIVEN" if b["held"] else "ROLE_TAKEN", target=username.lower(),
                 reason=reason[:500], after=role)  # fmt: skip
    return message(f"{CREDIT_ROLES[role]}: {'given to' if b['held'] else 'taken from'} {username.lower()}.")


# ---------------------------------------------------------------- change requests (L1-3)
# Commercial first (owner 2026-12-24): only an entity's sanction can be changed in the LOS for now.
LOS_PARTY_KINDS = ("ENTITY",)
NEW_SANCTION_TYPE = "COMMERCIAL"  # whose tabs a new sanction's form follows


def _need_role(role: str) -> str:
    """The caller's username when they hold the credit role; 403 otherwise."""
    user = current_user()
    if role not in UserRepository(svc().engine).roles(user):
        fail(f"You need the {CREDIT_ROLES[role]} role (Admin settings, Credit roles).", 403)
    return user


def _sanction(tenant_id: str, sanction_id: int) -> dict[str, Any]:
    t = dm_sanction.c
    with svc().engine.connect() as conn:
        row = conn.execute(select(t.sanction_id, t.sanction_reference_number, t.party_kind, t.status, t.row_version)
                           .where(t.sanction_id == sanction_id, t.tenant_id == tenant_id)).mappings().one_or_none()  # fmt: skip
    if row is None:
        fail(f"No sanction {sanction_id}", 404)
    return dict(row)


def _why_not_editable(sanction: dict[str, Any], pending: list[dict[str, Any]]) -> str | None:
    if str(sanction["party_kind"]).upper() not in LOS_PARTY_KINDS:
        return "Only commercial sanctions can be changed in the LOS for now."
    if sanction["status"] != SANCTION_APPROVED:
        return f"The sanction is {str(sanction['status']).lower()}."
    if pending:
        p = pending[0]
        return f"A change is waiting for approval (request {p['change_request_id']}, made by {p['maker']})."
    return None


def _run(action: Callable[[], Any]) -> Any:
    """Call the write service; its refusals become 409 (reload) or 400 with the message."""
    try:
        return action()
    except changes.ChangeConflict as exc:
        fail(str(exc), 409)
    except changes.ChangeError as exc:
        fail(str(exc))


MAX_ISSUES_IN_MESSAGE = 5


def _issues(ref: str, changes_body: Any) -> list[entry_checks.Issue]:
    """The upload rules on the sanction as it would be with this change (L2-3)."""
    c = changes_body if isinstance(changes_body, dict) else {}
    fields = {k: v for k, v in dict(c.get("sanction") or {}).items() if k != "sanction_reference_number"}
    lists = {k: v for k, v in dict(c.get("lists") or {}).items() if isinstance(v, list)}
    tenant_id = _tenant_required("sanctions")
    with svc().engine.connect() as conn:
        after = entry_checks.sanction_after(conn, tenant_id, ref_key(ref), fields, lists)
        return entry_checks.check_sanction(conn, NEW_SANCTION_TYPE, after)


def _refuse_errors(issues: list[entry_checks.Issue], what: str) -> None:
    errors = [i for i in issues if i.severity == "ERROR"]
    if errors:
        shown = "; ".join(i.message for i in errors[:MAX_ISSUES_IN_MESSAGE])
        more = f"; and {len(errors) - MAX_ISSUES_IN_MESSAGE} more" if len(errors) > MAX_ISSUES_IN_MESSAGE else ""
        fail(f"{what}: {len(errors)} problem(s) to fix first. {shown}{more}")


@bp.post("/check")
@module_on
def check() -> Any:
    """The upload's checks on a sanction being entered (L2-3): {sanction_id | sanction_reference_number, changes}.
    ERROR issues stop it being sent or approved; WARN issues are shown only."""
    tenant_id = _tenant_required("sanctions")
    b = body()
    if isinstance(b.get("sanction_id"), int):
        ref = _sanction(tenant_id, b["sanction_id"])["sanction_reference_number"]
    else:
        ref = str(b.get("sanction_reference_number") or "").strip()
    issues = _issues(ref, b.get("changes"))
    return jsonify(issues=[i.as_json() for i in issues], errors=sum(i.severity == "ERROR" for i in issues),
                   warnings=sum(i.severity == "WARN" for i in issues))  # fmt: skip


@bp.get("/sanctions/<int:sanction_id>/edit")
@module_on
def edit_form(sanction_id: int) -> Any:
    """What the Sanctions page needs to offer a change: may it be changed (and why not), its version, the fields a
    change may name, the open request. The values and labels come from /api/customers/<id>."""
    tenant_id = _tenant_required("sanctions")
    sanction = _sanction(tenant_id, sanction_id)
    pending = changes.list_requests(svc().engine, tenant_id, state=REQUEST_PENDING, sanction_id=sanction_id)
    reason = _why_not_editable(sanction, pending)
    return jsonify(
        sanction_id=sanction_id, sanction_reference_number=sanction["sanction_reference_number"],
        status=sanction["status"], row_version=sanction["row_version"], editable=reason is None, reason=reason,
        pending=pending[0] if pending else None, fields=changes.editable_fields(), required=entry_checks.required_fields(NEW_SANCTION_TYPE),
        roles=sorted(UserRepository(svc().engine).roles(current_user())), apr=_apr(sanction_id),
    )  # fmt: skip


def _apr(sanction_id: int) -> list[dict[str, Any]]:
    """The calculated APR of each terms row, shown on the Terms card (same method as documents, ADR 0006)."""
    from los import documents

    with svc().engine.connect() as conn:
        return documents.sanction_apr(conn, sanction_id)


@bp.post("/changes")
@module_on
def propose() -> Any:
    """A credit maker proposes a change or a cancellation: {sanction_id, kind: CHANGE | CANCEL, changes, note}.
    Nothing in the customer tables changes until a credit checker approves it."""
    tenant_id = _tenant_required("sanctions")
    maker = _need_role(CREDIT_MAKER)
    b = body()
    kind = str(b.get("kind") or CHANGE_EDIT).upper()
    if kind == CHANGE_NEW:
        return _propose_new(tenant_id, maker, b)
    if kind not in (CHANGE_EDIT, CHANGE_CANCEL):
        fail("kind must be NEW, CHANGE or CANCEL")
    if not isinstance(b.get("sanction_id"), int):
        fail("sanction_id is required")
    sanction = _sanction(tenant_id, b["sanction_id"])
    reason = _why_not_editable(sanction, [])
    if reason:
        fail(reason)
    body_changes = b.get("changes") or {}
    if kind == CHANGE_EDIT and not isinstance(body_changes, dict):
        fail("changes must be an object: {sanction: {...}, lists: {...}}")
    ref = sanction["sanction_reference_number"]
    if kind == CHANGE_EDIT:
        _refuse_errors(_issues(ref, body_changes), "Not sent")
    request_id = _run(lambda: changes.propose(svc().engine, tenant_id, ref, kind, body_changes, maker))
    audit.record(svc().engine, maker, "LOS_CHANGE_PROPOSED", tenant_id=tenant_id, target=ref,
                 after={"change_request_id": request_id, "kind": kind})  # fmt: skip
    return message(f"Sent for approval (request {request_id}).", 201, change_request_id=request_id)


def _propose_new(tenant_id: str, maker: str, b: dict[str, Any]) -> Any:
    """A new commercial sanction (L2-2): {kind: NEW, sanction_reference_number, changes}. The maker types the
    reference number (owner 2026-12-25); it becomes an Approved sanction when a checker approves it."""
    ref = str(b.get("sanction_reference_number") or "").strip()
    if not ref:
        fail("Type the sanction reference number.")
    body_changes = b.get("changes") or {}
    if not isinstance(body_changes, dict):
        fail("changes must be an object: {sanction: {...}, lists: {...}}")
    fields = dict(body_changes.get("sanction") or {})
    fields.pop("sanction_reference_number", None)
    if not str(fields.get("full_name") or "").strip():
        fail("Type the borrower's name.")
    new = {"sanction": {**fields, "party_kind": LOS_PARTY_KINDS[0]}, "lists": body_changes.get("lists") or {}}
    with svc().engine.connect() as conn:  # said before the checks: the reference is taken whatever they find
        taken = conn.execute(select(dm_sanction.c.sanction_id).where(
            dm_sanction.c.tenant_id == tenant_id, dm_sanction.c.sanction_ref_key == ref_key(ref))).first()  # fmt: skip
    if taken is not None:
        fail(f"{ref} is saved already: change it instead")
    _refuse_errors(_issues(ref, new), "Not sent")
    request_id = _run(lambda: changes.propose(svc().engine, tenant_id, ref, CHANGE_NEW, new, maker))
    audit.record(svc().engine, maker, "LOS_CHANGE_PROPOSED", tenant_id=tenant_id, target=ref,
                 after={"change_request_id": request_id, "kind": CHANGE_NEW})  # fmt: skip
    return message(f"New sanction {ref} sent for approval (request {request_id}).", 201,
                   change_request_id=request_id)  # fmt: skip


@bp.get("/new-sanction")
@module_on
def new_sanction_form() -> Any:
    """What the page needs to offer a new commercial sanction: the tabs (layout), code labels, the fields a sanction
    may have, and the caller's credit roles."""
    from app.api.customers import _code_labels
    from canonical.customer_page import load_layout

    tenant_id = _tenant_required("sanctions")
    layout = load_layout(NEW_SANCTION_TYPE)
    if layout is None:
        fail(f"No page layout for {NEW_SANCTION_TYPE}", 404)
    roles = sorted(UserRepository(svc().engine).roles(current_user()))
    return jsonify(
        submission_type=NEW_SANCTION_TYPE, layout=layout.as_json(),
        codes=_code_labels(svc().engine, NEW_SANCTION_TYPE, layout.code_lists()),
        fields=changes.editable_fields(), required=entry_checks.required_fields(NEW_SANCTION_TYPE), roles=roles, editable=CREDIT_MAKER in roles, tenant_id=tenant_id,
        reason=None if CREDIT_MAKER in roles else "You need the Credit maker role (Admin settings, Credit roles).",
    )  # fmt: skip


@bp.get("/changes")
@module_on
def list_changes() -> Any:
    """Requests, newest first: ?state=PENDING (the checker's queue), ?mine=1 (the maker's own), ?sanction_id=."""
    tenant_id = _tenant_required("sanctions")
    state = (arg("state") or "").upper() or None
    if state and state not in REQUEST_STATES:
        fail(f"state must be one of {', '.join(REQUEST_STATES)}")
    sanction_id = arg("sanction_id")
    found = changes.list_requests(
        svc().engine, tenant_id, state=state, maker=current_user() if arg("mine") else None,
        sanction_id=int(sanction_id) if sanction_id and str(sanction_id).isdigit() else None,
    )  # fmt: skip
    return jsonify(requests=found)


@bp.get("/placeholders")
@module_on
def placeholders() -> Any:
    """The placeholders a document template may use (L3-1)."""
    from los.documents import catalogue

    return jsonify(catalogue())


@bp.get("/templates")
@module_on
def list_templates() -> Any:
    """Document templates: every version, the one in use marked (L3-3)."""
    from los import templates

    tenant_id = _tenant_required("templates")
    with svc().engine.connect() as conn:
        return jsonify(templates.listing(conn, tenant_id))


@bp.post("/templates")
@module_on
@admin_only
def upload_template() -> Any:
    """Upload a template (or its next version). Refused, naming the problem, if a placeholder is unknown."""
    from flask import request

    from canonical.db import utcnow
    from los import templates

    request.max_content_length = templates.MAX_TEMPLATE
    tenant_id = (request.form.get("tenant_id") or "").strip()
    if not tenant_id:
        fail("Choose the client first.")
    upload = request.files.get("file")
    if upload is None or not upload.filename:
        fail("Choose a Word file (.docx) to upload.")
    if not upload.filename.lower().endswith(".docx"):
        fail("Only Word documents (.docx) can be templates. Save a .doc in Word as 'Word Document (.docx)'.")
    data = upload.read()
    try:
        name = templates.check_name(request.form.get("name") or "")
        found = templates.inspect(data)
    except templates.TemplateError as exc:
        fail(str(exc))
    s, user, now = svc(), current_user(), utcnow()
    with s.engine.connect() as conn:
        version = templates.next_version(conn, tenant_id, name)
    key = f"{tenant_id}/los/templates/{name.replace(' ', '_')}_v{version}_{now:%Y%m%d%H%M%S}.docx"
    uri = s.store.put(key, data, templates.DOCX_TYPE)
    with s.engine.begin() as conn:
        template_id, version = templates.add(conn, tenant_id=tenant_id, name=name, file_name=upload.filename,
                                             file_uri=uri, data=data, found=found, note=request.form.get("note"),
                                             user=user, now=now)  # fmt: skip
    audit.record(s.engine, user, "LOS_TEMPLATE_UPLOADED", tenant_id=tenant_id, target=name,
                 after={"template_id": template_id, "version": version, "file": upload.filename})  # fmt: skip
    return message(f"{name}: version {version} saved and in use ({len(found.placeholders)} placeholders).", 201,
                   template_id=template_id, version=version)  # fmt: skip


@bp.post("/templates/retire")
@module_on
@admin_only
def retire_template() -> Any:
    """Stop offering a template; its versions and the documents made from it are kept."""
    from los import templates

    b = body()
    tenant_id, name, reason = str(b.get("tenant_id") or ""), str(b.get("name") or ""), str(b.get("reason") or "")
    if not reason.strip():
        fail("Give a reason.")
    with svc().engine.begin() as conn:
        if not templates.retire(conn, tenant_id, name):
            fail(f"No template named {name} is in use.", 404)
    audit.record(svc().engine, current_user(), "LOS_TEMPLATE_RETIRED", tenant_id=tenant_id, target=name,
                 reason=reason[:500])  # fmt: skip
    return message(f"{name}: no longer offered. Its versions and documents are kept.")


@bp.get("/templates/<int:template_id>/file")
@module_on
def template_file(template_id: int) -> Any:
    """Download a stored template version."""
    from flask import Response

    from app.ports.files import StoredFileNotFound
    from los import templates

    tenant_id = _tenant_required("templates")
    s = svc()
    with s.engine.connect() as conn:
        t = templates.get(conn, tenant_id, template_id)
    if t is None:
        fail(f"Template {template_id} not found.", 404)
    file_name = f"{t['name']} v{t['version']}.docx"
    try:
        url = s.store.download_url(t["file_uri"], file_name, templates.DOCX_TYPE)
    except StoredFileNotFound:
        fail("The template file no longer exists in storage.", 404)
    audit.record(s.engine, current_user(), "FILE_DOWNLOADED", tenant_id=tenant_id, target=template_id,
                 kind="los_template", file=file_name)  # fmt: skip
    if url:
        return jsonify(url=url, file_name=file_name)
    return Response(s.store.read_chunks(t["file_uri"]), mimetype=templates.DOCX_TYPE,
                    headers={"Content-Disposition": f'attachment; filename="{file_name}"'})  # fmt: skip


def _credit_user() -> str:
    """The caller's username when they hold either credit role (documents are for the credit team); 403 otherwise."""
    user = current_user()
    if not UserRepository(svc().engine).roles(user) & {CREDIT_MAKER, CREDIT_CHECKER}:
        fail("You need the Credit maker or Credit checker role (Admin settings, Credit roles).", 403)
    return user


@bp.get("/sanctions/<int:sanction_id>/documents")
@module_on
def sanction_documents(sanction_id: int) -> Any:
    """The documents made for a sanction, the templates in use and its guarantors (L3-4)."""
    from los import generate, templates

    tenant_id = _tenant_required("sanctions")
    sanction = _sanction(tenant_id, sanction_id)
    with svc().engine.connect() as conn:
        offered = [{k: t[k] for k in ("template_id", "name", "version", "per_guarantor")}
                   for t in templates.listing(conn, tenant_id) if t["is_active"]]  # fmt: skip
        made = generate.listing(conn, tenant_id, sanction_id)
        guarantors = []
        if sanction["status"] == SANCTION_APPROVED:
            from los import documents

            guarantors = [{"number": g["number"], "name": g["name"], "kind": g["kind"]}
                          for g in documents.document_data(conn, sanction_id)["guarantors"]]  # fmt: skip
    why = None if sanction["status"] == SANCTION_APPROVED else (
        f"Documents are made for approved sanctions only; this one is {str(sanction['status']).lower()}.")  # fmt: skip
    return jsonify(templates=offered, documents=made, guarantors=guarantors, why_not=why)


@bp.post("/sanctions/<int:sanction_id>/documents")
@module_on
def make_document(sanction_id: int) -> Any:
    """Make a Word document from a template in use, store the copy and record it. Approved sanctions only."""
    from app.ports.files import StoredFileNotFound
    from canonical.db import utcnow
    from los import generate, templates

    from .generate import DocumentError

    tenant_id = _tenant_required("sanctions")
    user = _credit_user()
    b = body()
    sanction = _sanction(tenant_id, sanction_id)
    if sanction["status"] != SANCTION_APPROVED:
        fail(f"Documents are made for approved sanctions only; this one is {str(sanction['status']).lower()}.")
    try:
        template_id = int(b["template_id"])
        number = int(b["guarantor_number"]) if b.get("guarantor_number") not in (None, "") else None
    except KeyError, TypeError, ValueError:
        fail("Choose a template.")
    s, now = svc(), utcnow()
    with s.engine.connect() as conn:
        t = templates.get(conn, tenant_id, template_id)
    if t is None or not t["is_active"]:
        fail("That template is not in use; reload the page.", 404)
    try:
        template_file = b"".join(s.store.read_chunks(t["file_uri"]))
    except StoredFileNotFound:
        fail("The template file no longer exists in storage; upload the template again.", 404)
    try:
        with s.engine.connect() as conn:
            made = generate.make(conn, t, template_file, sanction_id, number, today=now)
    except DocumentError as exc:
        fail(str(exc))
    except Exception as exc:  # a template that passed the upload check but cannot be filled
        fail(f"{t['name']} v{t['version']} could not be filled: {exc}. Check the template and upload it again.")
    uri = s.store.put(f"{tenant_id}/los/documents/{sanction_id}/{made.file_name}", made.data, templates.DOCX_TYPE)
    with s.engine.begin() as conn:
        document_id = generate.record(conn, tenant_id=tenant_id, sanction_id=sanction_id, template_id=template_id,
                                      guarantor_number=number if t["per_guarantor"] else None, made=made,
                                      file_uri=uri, user=user, now=now)  # fmt: skip
    audit.record(s.engine, user, "LOS_DOCUMENT_MADE", tenant_id=tenant_id, target=sanction["sanction_reference_number"],
                 after={"document_id": document_id, "template": t["name"], "version": t["version"]})  # fmt: skip
    return message(f"{t['name']} made ({made.file_name}).", 201, document_id=document_id)


@bp.post("/sanctions/<int:sanction_id>/documents/all")
@module_on
def make_all_documents(sanction_id: int) -> Any:
    """Make every template in use for an approved sanction in one go (a per-guarantor template once for each
    corporate guarantor). All are made before any is kept: one that cannot be filled stops the lot, naming it."""
    from app.ports.files import StoredFileNotFound
    from canonical.db import utcnow
    from los import documents, generate, templates

    from .generate import DocumentError

    tenant_id = _tenant_required("sanctions")
    user = _credit_user()
    sanction = _sanction(tenant_id, sanction_id)
    if sanction["status"] != SANCTION_APPROVED:
        fail(f"Documents are made for approved sanctions only; this one is {str(sanction['status']).lower()}.")
    s, now = svc(), utcnow()
    with s.engine.connect() as conn:
        offered = [t for t in templates.listing(conn, tenant_id) if t["is_active"]]
        corporate = generate.corporate_numbers(documents.document_data(conn, sanction_id))
    if not offered:
        fail("No templates in use yet; an administrator uploads them on Admin settings.")
    made, skipped = [], []
    for t in offered:
        full = None
        with s.engine.connect() as conn:
            full = templates.get(conn, tenant_id, t["template_id"])
        assert full is not None
        try:
            template_file = b"".join(s.store.read_chunks(full["file_uri"]))
        except StoredFileNotFound:
            fail(f"The file of {t['name']} no longer exists in storage; upload the template again.", 404)
        targets: list[int | None] = [int(n) for n in corporate] if t["per_guarantor"] else [None]
        if not targets:
            skipped.append(f"{t['name']}: no corporate guarantor")
        for number in targets:
            try:
                with s.engine.connect() as conn:
                    made.append((full, number, generate.make(conn, full, template_file, sanction_id, number,
                                                             today=now)))  # fmt: skip
            except DocumentError as exc:
                fail(str(exc))
            except Exception as exc:  # a template that passed the upload check but cannot be filled
                fail(f"{t['name']} v{t['version']} could not be filled: {exc}. Nothing was made; check the "
                     "template and upload it again.")  # fmt: skip
    ids = []
    for full, number, one in made:
        uri = s.store.put(f"{tenant_id}/los/documents/{sanction_id}/{one.file_name}", one.data, templates.DOCX_TYPE)
        with s.engine.begin() as conn:
            ids.append(generate.record(conn, tenant_id=tenant_id, sanction_id=sanction_id,
                                       template_id=full["template_id"], guarantor_number=number, made=one,
                                       file_uri=uri, user=user, now=now))  # fmt: skip
    audit.record(s.engine, user, "LOS_DOCUMENTS_MADE", tenant_id=tenant_id, target=sanction["sanction_reference_number"],
                 after={"document_ids": ids, "skipped": skipped})  # fmt: skip
    note = f" Not made: {'; '.join(skipped)}." if skipped else ""
    return message(f"{len(ids)} document(s) made.{note}", 201, document_ids=ids, skipped=skipped,
                   zip_name=_zip_name(sanction))  # fmt: skip


def _zip_name(sanction: dict[str, Any]) -> str:
    """<sanction number>_<download date, India time, YYYYMMDD>.zip; characters a file name cannot hold become _."""
    from datetime import timedelta

    from canonical.db import utcnow

    ref = re.sub(r"[^A-Za-z0-9._-]+", "_", str(sanction["sanction_reference_number"])).strip("_")
    return f"{ref}_{utcnow() + timedelta(hours=5, minutes=30):%Y%m%d}.zip"


@bp.get("/sanctions/<int:sanction_id>/documents/zip")
@module_on
def documents_zip(sanction_id: int) -> Any:
    """The stored copies of the given documents of a sanction, as one zip."""
    from flask import Response

    from app.ports.files import StoredFileNotFound
    from los import generate

    tenant_id = _tenant_required("sanctions")
    user = _credit_user()
    sanction = _sanction(tenant_id, sanction_id)
    try:
        ids = [int(x) for x in str(arg("ids") or "").split(",") if x.strip()]
    except ValueError:
        fail("ids: document numbers separated by commas.")
    if not ids or len(ids) > 50:
        fail("Give 1 to 50 document numbers.")
    s, files = svc(), []
    with s.engine.connect() as conn:
        rows = [generate.get(conn, tenant_id, i) for i in ids]
    for d in rows:
        if d is None or d["sanction_id"] != sanction_id:
            fail("A document asked for is not one of this sanction's.", 404)
        try:
            files.append((d["file_name"], b"".join(s.store.read_chunks(d["file_uri"]))))
        except StoredFileNotFound:
            fail(f"The file {d['file_name']} no longer exists in storage.", 404)
    name = _zip_name(sanction)
    audit.record(s.engine, user, "FILE_DOWNLOADED", tenant_id=tenant_id, target=sanction_id, kind="los_documents_zip",
                 file=name, documents=ids)  # fmt: skip
    # The page calls the API from another origin: the browser shows it this header only when exposed.
    return Response(generate.bundle(files), mimetype="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"',
                             "Access-Control-Expose-Headers": "Content-Disposition"})  # fmt: skip


@bp.get("/documents/<int:document_id>/file")
@module_on
def document_file(document_id: int) -> Any:
    """Download a generated document (the stored copy, exactly as it was made)."""
    from flask import Response

    from app.ports.files import StoredFileNotFound
    from los import generate, templates

    tenant_id = _tenant_required("sanctions")
    user = _credit_user()
    s = svc()
    with s.engine.connect() as conn:
        d = generate.get(conn, tenant_id, document_id)
    if d is None:
        fail(f"Document {document_id} not found.", 404)
    try:
        url = s.store.download_url(d["file_uri"], d["file_name"], templates.DOCX_TYPE)
    except StoredFileNotFound:
        fail("The document file no longer exists in storage.", 404)
    audit.record(s.engine, user, "FILE_DOWNLOADED", tenant_id=tenant_id, target=document_id, kind="los_document",
                 file=d["file_name"])  # fmt: skip
    if url:
        return jsonify(url=url, file_name=d["file_name"])
    return Response(s.store.read_chunks(d["file_uri"]), mimetype=templates.DOCX_TYPE,
                    headers={"Content-Disposition": f'attachment; filename="{d["file_name"]}"'})  # fmt: skip


@bp.get("/sanctions/<int:sanction_id>/document-data")
@module_on
def document_data(sanction_id: int) -> Any:
    """Every placeholder's value for an approved sanction, as a document would get them (L3-1)."""
    from los import documents

    tenant_id = _tenant_required("sanctions")
    sanction = _sanction(tenant_id, sanction_id)
    if sanction["status"] != SANCTION_APPROVED:
        fail(f"Documents are made for approved sanctions only; this one is {str(sanction['status']).lower()}.")
    with svc().engine.connect() as conn:
        return jsonify(documents.document_data(conn, sanction_id))


@bp.get("/not-disbursed")
@module_on
def not_disbursed() -> Any:
    """L2-4 (#216): approved commercial sanctions the LMS has no loan account for yet: their reference is in no LMS
    fetch so far (automn.lms_cr_commercial, any date). They reach the bureau file once the LMS has the account."""
    from canonical.lms_cr import lms_cr_commercial as lms
    from canonical.master.tables import dm_sanction_terms as terms

    tenant_id = _tenant_required("sanctions")
    s = dm_sanction.c
    with svc().engine.connect() as conn:
        in_lms = {ref_key(r) for r in conn.execute(select(lms.c.SanctionRefNo).distinct()).scalars() if r}
        last_fetch = conn.execute(select(func.max(lms.c.transactiondate))).scalar()
        rows = conn.execute(
            select(s.sanction_id, s.sanction_reference_number, s.sanction_ref_key, s.full_name, s.first_load_id,
                   s.updated_at, terms.c.sanction_date, terms.c.sanctioned_amount, terms.c.facility_name)
            .outerjoin_from(dm_sanction, terms, (terms.c.sanction_id == s.sanction_id) & (terms.c.seq == 1))
            .where(s.tenant_id == tenant_id, s.status == SANCTION_APPROVED, s.is_active.is_(True),
                   s.party_kind.in_(LOS_PARTY_KINDS))
        ).mappings().all()  # fmt: skip
    found = [
        {**{k: v for k, v in r.items() if k not in ("sanction_ref_key", "first_load_id")},
         "entered_in": "LOS" if r["first_load_id"] == changes.LOS_LOAD_ID else "Upload"}
        for r in rows if r["sanction_ref_key"] not in in_lms
    ]  # fmt: skip
    found.sort(key=lambda r: (r["sanction_date"] is None, r["sanction_date"] or r["updated_at"]))
    return jsonify(sanctions=found, last_lms_date=last_fetch)


@bp.get("/changes/<int:change_request_id>")
@module_on
def get_change(change_request_id: int) -> Any:
    """One request with each field's old and new value."""
    found = changes.get_request(svc().engine, _tenant_required("sanctions"), change_request_id)
    if found is None:
        fail(f"No change request {change_request_id}", 404)
    return jsonify(found)


def _own_request(change_request_id: int) -> dict[str, Any]:
    tenant_id = _tenant_required("sanctions")
    found = changes.get_request(svc().engine, tenant_id, change_request_id)
    if found is None:
        fail(f"No change request {change_request_id}", 404)
    return found


@bp.post("/changes/<int:change_request_id>/approve")
@module_on
def approve(change_request_id: int) -> Any:
    """A credit checker (never the maker) approves: the change is written to the customer tables. 409 = reload."""
    found = _own_request(change_request_id)
    checker = _need_role(CREDIT_CHECKER)
    comment = (body().get("comment") or "").strip() or None
    _check_request(change_request_id)
    _run(lambda: changes.approve(svc().engine, change_request_id, checker, comment=comment))
    audit.record(svc().engine, checker, "LOS_CHANGE_APPROVED", tenant_id=found["tenant_id"],
                 target=found["sanction_ref_key"], after={"change_request_id": change_request_id})  # fmt: skip
    closed = _close_fix_requests(found["tenant_id"], found["sanction_ref_key"], change_request_id, checker)
    extra = f" It closes {closed} fix request(s) from the Submissions team." if closed else ""
    return message(f"Approved: request {change_request_id} is saved.{extra}")


def _close_fix_requests(tenant_id: str, sanction_ref_key: str, change_request_id: int, checker: str) -> int:
    """An approved change closes the sanction's open 'Ask Credit to fix' requests (#253)."""
    t = dm_sanction.c
    with svc().engine.connect() as conn:
        sanction_id = conn.execute(select(t.sanction_id).where(
            t.tenant_id == tenant_id, t.sanction_ref_key == sanction_ref_key)).scalar()  # fmt: skip
    if sanction_id is None:
        return 0
    return fixes.close_for_change(svc().engine, tenant_id, sanction_id, change_request_id, checker)


def _check_request(change_request_id: int) -> None:
    """The checks again at approval, on the sanction as it would be now (a cancellation is not checked)."""
    r = los_change_request.c
    with svc().engine.connect() as conn:
        row = conn.execute(select(r.tenant_id, r.sanction_ref_key, r.kind, r.changes)
                           .where(r.change_request_id == change_request_id)).mappings().one_or_none()  # fmt: skip
        if row is None or row["kind"] == CHANGE_CANCEL:
            return
        after = entry_checks.request_after(conn, row["tenant_id"], row["sanction_ref_key"], row["changes"])
        issues = entry_checks.check_sanction(conn, NEW_SANCTION_TYPE, after)
    _refuse_errors(issues, "Not approved; send it back to the maker")


@bp.post("/changes/<int:change_request_id>/reject")
@module_on
def reject(change_request_id: int) -> Any:
    """A credit checker sends a request back to its maker: {reason} (required)."""
    found = _own_request(change_request_id)
    checker = _need_role(CREDIT_CHECKER)
    reason = (body().get("reason") or "").strip()
    if not reason:
        fail("Give the reason for sending it back (the maker sees it).")
    _run(lambda: changes.reject(svc().engine, change_request_id, checker, reason[:1000]))
    audit.record(svc().engine, checker, "LOS_CHANGE_REJECTED", tenant_id=found["tenant_id"],
                 target=found["sanction_ref_key"], reason=reason[:500],
                 after={"change_request_id": change_request_id})  # fmt: skip
    return message(f"Sent back: request {change_request_id}.")


@bp.post("/changes/<int:change_request_id>/withdraw")
@module_on
def withdraw(change_request_id: int) -> Any:
    """The maker takes back their open request."""
    found = _own_request(change_request_id)
    user = current_user()
    _run(lambda: changes.withdraw(svc().engine, change_request_id, user))
    audit.record(svc().engine, user, "LOS_CHANGE_WITHDRAWN", tenant_id=found["tenant_id"],
                 target=found["sanction_ref_key"], after={"change_request_id": change_request_id})  # fmt: skip
    return message(f"Withdrawn: request {change_request_id}.")
