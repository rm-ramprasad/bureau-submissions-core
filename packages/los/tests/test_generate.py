"""LOS L3-4: make a document from a template, keep the copy."""

from __future__ import annotations

import io
import json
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
                    {"full_name": "S Devi", "related_type": "INDIAN_INDIVIDUAL"}])], [],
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
    assert [g["name"] for g in out["guarantors"]] == ["R Kumar", "S Devi"] and out["why_not"] is None
    status, made = api.post(f"/los/sanctions/{sid}/documents", template_id=ids["Sanction Letter"])
    assert status == 201
    resp = api.client.get(f"/api/los/documents/{made['document_id']}/file", query_string={"tenant": "nbfc_001"},
                          headers={"X-Forwarded-User": "priya"})  # fmt: skip
    assert resp.status_code == 200
    text = _text(resp.data)
    assert "Dear Zen & Co Ltd," in text and "1. R Kumar 2. S Devi" in text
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
    assert status == 400 and "Choose the guarantor" in err["error"]
    status, made = api.post(f"/los/sanctions/{sid}/documents", template_id=ids["Guarantee"], guarantor_number=2)
    assert status == 201
    resp = api.client.get(f"/api/los/documents/{made['document_id']}/file", query_string={"tenant": "nbfc_001"},
                          headers={"X-Forwarded-User": "priya"})  # fmt: skip
    assert "I, S Devi, guarantee Zen & Co Ltd." in _text(resp.data)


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
        with pytest.raises(generate.DocumentError, match="no guarantors"):
            generate.make(conn, {"name": "Guarantee", "per_guarantor": True}, GUARANTEE, sid, 1,
                          today=datetime(2026, 12, 25))  # fmt: skip
