"""LOS L3-4: make a document from a template, keep the copy."""

from __future__ import annotations

import io
import json
import re
from datetime import datetime

import docx
import pytest
from los import generate
from sqlalchemy import select, update

import app.configstore.settings  # noqa: F401  (its tables, before the engine fixture creates them)
from app.users import CREDIT_MAKER, UserRepository
from canonical.master.apply import PersonIn, SanctionIn, apply_upload
from canonical.master.tables import dm_sanction, los_document


def _docx(*lines: str) -> bytes:
    d = docx.Document()
    for line in lines:
        d.add_paragraph(line)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def _text(data: bytes) -> str:
    return "\n".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs)


LETTER = _docx("Dear {{ borrower_name }},", "{% for g in guarantors %}{{ g.number }}. {{ g.name }} {% endfor %}")
GUARANTEE = _docx("I, {{ guarantor.name }}, guarantee {{ borrower_name }}.")


@pytest.fixture
def setup(make_api, engine):
    apply_upload(engine, "nbfc_001", 1, [SanctionIn(
        "ZN/1", PersonIn("ENTITY", {"full_name": "Zen & Co Ltd"}),
        guarantors=[{"full_name": "R Kumar", "related_type": "INDIAN_INDIVIDUAL"},
                    {"full_name": "S Devi", "related_type": "INDIAN_INDIVIDUAL"},
                    {"full_name": "Devi Holdings", "related_type": "INDIAN_ENTITY"},
                    {"full_name": "Kumar Mills", "related_type": "INDIAN_ENTITY"}])], [],
        now=datetime(2026, 12, 1))  # fmt: skip
    users = UserRepository(engine)
    users.add("priya", "Priya", "p@nbfc.in")
    users.set_role("priya", CREDIT_MAKER, True, "admin")
    admin = make_api()
    admin.post("/admin/modules/LOS", enabled=True, reason="pilot")
    for name, data in (("Sanction Letter", LETTER), ("Guarantee", GUARANTEE)):
        admin.client.post("/api/los/templates", query_string={"tenant": "nbfc_001"}, content_type="multipart/form-data",
                          data={"tenant_id": "nbfc_001", "name": name, "file": (io.BytesIO(data), "t.docx")})  # fmt: skip
    with engine.connect() as conn:
        sid = conn.execute(select(dm_sanction.c.sanction_id)).scalar_one()
    return make_api().as_user("priya"), sid


def _ids(api, sid):
    out = api.get(f"/los/sanctions/{sid}/documents")[1]
    return {t["name"]: t["template_id"] for t in out["templates"]}, out


def test_make_a_document_and_keep_the_copy(setup, engine):
    api, sid = setup
    ids, out = _ids(api, sid)
    assert [g["name"] for g in out["guarantors"]] == ["R Kumar", "S Devi", "Devi Holdings", "Kumar Mills"]
    assert out["why_not"] is None
    status, made = api.post(f"/los/sanctions/{sid}/documents", template_id=ids["Sanction Letter"])
    assert status == 201
    resp = api.client.get(f"/api/los/documents/{made['document_id']}/file", query_string={"tenant": "nbfc_001"},
                          headers={"X-Forwarded-User": "priya"})  # fmt: skip
    assert resp.status_code == 200
    text = _text(resp.data)
    assert "Dear Zen & Co Ltd," in text and "1. R Kumar 2. S Devi 3. Devi Holdings" in text
    docs = api.get(f"/los/sanctions/{sid}/documents")[1]["documents"]
    assert [(d["name"], d["version"], d["made_by"], d["guarantor_seq"]) for d in docs] == [
        ("Sanction Letter", 1, "priya", None)
    ]
    with engine.connect() as conn:
        row = conn.execute(select(los_document)).mappings().one()
    assert json.loads(row["data"])["borrower_name"] == "Zen & Co Ltd" and row["sanction_row_version"] >= 1


def test_a_per_guarantor_template_needs_the_guarantor(setup):
    api, sid = setup
    ids, _ = _ids(api, sid)
    status, err = api.post(f"/los/sanctions/{sid}/documents", template_id=ids["Guarantee"])
    assert status == 400 and "Choose the corporate guarantor" in err["error"] and "3, 4" in err["error"]
    assert api.post(f"/los/sanctions/{sid}/documents", template_id=ids["Guarantee"], guarantor_number=1)[0] == 400
    status, made = api.post(f"/los/sanctions/{sid}/documents", template_id=ids["Guarantee"], guarantor_number=3)
    assert status == 201
    resp = api.client.get(f"/api/los/documents/{made['document_id']}/file", query_string={"tenant": "nbfc_001"},
                          headers={"X-Forwarded-User": "priya"})  # fmt: skip
    assert "I, Devi Holdings, guarantee Zen & Co Ltd." in _text(resp.data)


def test_refusals(setup, engine, make_api):
    api, sid = setup
    ids, _ = _ids(api, sid)
    assert api.post(f"/los/sanctions/{sid}/documents")[0] == 400  # no template chosen
    assert make_api().as_user("nobody").post(f"/los/sanctions/{sid}/documents",
                                             template_id=ids["Sanction Letter"])[0] == 403  # fmt: skip
    with engine.begin() as conn:
        conn.execute(update(dm_sanction).values(status="CANCELLED"))
    status, err = api.post(f"/los/sanctions/{sid}/documents", template_id=ids["Sanction Letter"])
    assert status == 400 and "approved sanctions only" in err["error"]
    assert "approved sanctions only" in api.get(f"/los/sanctions/{sid}/documents")[1]["why_not"]


def test_no_guarantors_for_a_per_guarantor_template(engine):
    apply_upload(engine, "nbfc_001", 1, [SanctionIn("A/1", PersonIn("ENTITY", {"full_name": "A Ltd"}))], [],
                 now=datetime(2026, 12, 1))  # fmt: skip
    with engine.connect() as conn:
        sid = conn.execute(select(dm_sanction.c.sanction_id)).scalar_one()
        with pytest.raises(generate.DocumentError, match="has none"):
            generate.make(conn, {"name": "Guarantee", "per_guarantor": True}, GUARANTEE, sid, 1,
                          today=datetime(2026, 12, 25))  # fmt: skip


def test_make_all_documents_as_one_zip(setup, engine):
    import zipfile

    api, sid = setup
    status, out = api.post(f"/los/sanctions/{sid}/documents/all")
    assert status == 201 and out["skipped"] == [] and len(out["document_ids"]) == 3  # letter + 2 corporate
    resp = api.client.get(f"/api/los/sanctions/{sid}/documents/zip", headers={"X-Forwarded-User": "priya"},
                          query_string={"tenant": "nbfc_001", "ids": ",".join(map(str, out["document_ids"]))})  # fmt: skip
    assert resp.status_code == 200 and resp.mimetype == "application/zip"
    name = out["zip_name"]
    assert re.fullmatch(r"[A-Za-z0-9._-]+_\d{8}\.zip", name) and "_documents_" not in name
    assert resp.headers["Content-Disposition"] == f'attachment; filename="{name}"'
    assert resp.headers["Access-Control-Expose-Headers"] == "Content-Disposition"
    with zipfile.ZipFile(io.BytesIO(resp.data)) as z:
        texts = sorted(_text(z.read(n)) for n in z.namelist())
    assert (
        len(texts) == 3 and any("I, Kumar Mills," in t for t in texts) and any("I, Devi Holdings," in t for t in texts)
    )
    docs = api.get(f"/los/sanctions/{sid}/documents")[1]["documents"]
    assert sorted(d["guarantor_seq"] or 0 for d in docs) == [0, 3, 4]
    bad = api.client.get(f"/api/los/sanctions/{sid}/documents/zip", headers={"X-Forwarded-User": "priya"},
                         query_string={"tenant": "nbfc_001", "ids": "999"})  # fmt: skip
    assert bad.status_code == 404


def test_make_all_skips_a_guarantee_without_corporate_guarantors(setup, engine):
    from canonical.master.tables import dm_sanction_guarantor

    api, sid = setup
    with engine.begin() as conn:
        conn.execute(update(dm_sanction_guarantor).values(related_type="INDIAN_INDIVIDUAL"))
    status, out = api.post(f"/los/sanctions/{sid}/documents/all")
    assert status == 201 and len(out["document_ids"]) == 1
    assert out["skipped"] == ["Guarantee: no corporate guarantor"] and "Not made" in out["message"]


def test_bundle_numbers_a_repeated_name():
    import zipfile

    with zipfile.ZipFile(io.BytesIO(generate.bundle([("a.docx", b"1"), ("a.docx", b"2")]))) as z:
        assert z.namelist() == ["a.docx", "a_2.docx"]


def test_an_empty_loop_in_a_table_cell_leaves_a_paragraph():
    """No assets: the {%p for %} rows go, and the cell keeps one paragraph so Word can open the file."""
    from los.generate import render

    d = docx.Document()
    cell = d.add_table(rows=1, cols=1).cell(0, 0)
    cell.paragraphs[0].text = "{%p for a in assets %}"
    cell.add_paragraph("{{ a.description }}")
    cell.add_paragraph("{%p endfor %}")
    buf = io.BytesIO()
    d.save(buf)
    out = docx.Document(io.BytesIO(render(buf.getvalue(), {"assets": []})))
    tcs = list(out.element.body.iter(docx.oxml.ns.qn("w:tc")))
    assert tcs and all(tc.find(docx.oxml.ns.qn("w:p")) is not None for tc in tcs)
