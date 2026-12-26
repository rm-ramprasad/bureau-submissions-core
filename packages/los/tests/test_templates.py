"""LOS L3-3: the template store (migration 039)."""

from __future__ import annotations

import io

import docx
import pytest
from los import templates

import app.configstore.settings
import app.users  # noqa: F401


def _docx(*lines: str) -> bytes:
    d = docx.Document()
    for line in lines:
        d.add_paragraph(line)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


LETTER = _docx("Dear {{ borrower_name }},", "Amount {{ sanctioned_amount }}",
               "{% for f in fees %}{{ f.name }}{% endfor %}")  # fmt: skip


def test_inspect_lists_the_placeholders():
    found = templates.inspect(LETTER)
    assert "borrower_name" in found.placeholders and "fees" in found.placeholders
    assert not found.per_guarantor
    assert templates.inspect(_docx("{{ guarantor.name }}")).per_guarantor


def test_inspect_names_unknown_placeholders():
    with pytest.raises(templates.TemplateError, match="Unknown placeholder\\(s\\): borower_name, xyz"):
        templates.inspect(_docx("{{ borower_name }} {{ xyz }}"))


@pytest.mark.parametrize("data,why", [(b"not a zip", "not a Word document"), (b"PK broken", "could not be read"),
                                      (_docx("{{ borrower_name "), "broken"),
                                      (_docx("Dear Sample Traders"), "no placeholders")])  # fmt: skip
def test_inspect_refuses_unusable_files(data, why):
    with pytest.raises(templates.TemplateError, match=why):
        templates.inspect(data)


def test_check_name():
    assert templates.check_name("  Sanction   Letter ") == "Sanction Letter"
    with pytest.raises(templates.TemplateError):
        templates.check_name("")


@pytest.fixture
def api(make_api, engine):
    admin = make_api()
    admin.post("/admin/modules/LOS", enabled=True, reason="pilot")
    return admin


def _upload(api, data, name="Sanction Letter", file_name="letter.docx"):
    resp = api.client.post("/api/los/templates", data={"tenant_id": "nbfc_001", "name": name, "note": "first",
                                                      "file": (io.BytesIO(data), file_name)},
                           query_string={"tenant": "nbfc_001"}, content_type="multipart/form-data")  # fmt: skip
    return resp.status_code, resp.get_json(silent=True)


def test_upload_keeps_versions_and_the_latest_is_in_use(api):
    assert _upload(api, LETTER)[0] == 201
    status, out = _upload(api, LETTER)
    assert status == 201 and out["version"] == 2
    status, rows = api.get("/los/templates")
    assert status == 200
    assert [(r["version"], r["is_active"]) for r in rows] == [(2, True), (1, False)]
    assert rows[0]["note"] == "first" and "borrower_name" in rows[0]["placeholders"]
    resp = api.client.get(f"/api/los/templates/{rows[1]['template_id']}/file", query_string={"tenant": "nbfc_001"})
    assert resp.status_code == 200 and resp.data == LETTER


def test_upload_refuses_and_saves_nothing(api):
    status, out = _upload(api, _docx("{{ nope }}"))
    assert status == 400 and "nope" in out["error"]
    assert _upload(api, LETTER, file_name="letter.doc")[0] == 400
    assert api.get("/los/templates")[1] == []


def test_retire_needs_a_reason_and_keeps_the_versions(api):
    _upload(api, LETTER)
    assert api.post("/los/templates/retire", tenant_id="nbfc_001", name="Sanction Letter")[0] == 400
    assert api.post("/los/templates/retire", tenant_id="nbfc_001", name="Sanction Letter", reason="old")[0] == 200
    assert [r["is_active"] for r in api.get("/los/templates")[1]] == [False]
    assert api.post("/los/templates/retire", tenant_id="nbfc_001", name="Sanction Letter", reason="x")[0] == 404
