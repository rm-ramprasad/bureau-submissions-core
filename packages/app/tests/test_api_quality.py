"""Data quality page API (owner 2026-12-14): the upload's findings, warnings only, with codes named as in the workbook."""

from datetime import datetime

from sqlalchemy import insert

from canonical.master.tables import dm_sanction, dm_sanction_identifier

NOW = datetime(2026, 12, 1, 10, 0)


def _sanction(conn, sid, ref, constitution):
    conn.execute(insert(dm_sanction).values(
        sanction_id=sid, tenant_id="nbfc_001", sanction_reference_number=ref, sanction_ref_key=f"K{sid}",
        party_kind="ENTITY", is_active=True, first_load_id=1, last_load_id=1, updated_at=NOW,
        full_name="SABRIMALA FINTECH", legal_constitution=constitution,
    ))  # fmt: skip
    conn.execute(insert(dm_sanction_identifier).values(
        sanction_id=sid, sanction_ref_key=f"K{sid}", holder_seq=0, seq=1, id_type="PAN", id_number="AAYCS1713M",
        load_id=1,
    ))  # fmt: skip


def test_the_page_lists_one_pan_with_differing_details_and_names_the_codes(engine, make_api):
    with engine.begin() as conn:
        _sanction(conn, 1, "145/2023-24", "PRIVATE_LIMITED")
        _sanction(conn, 2, "216/2024-25", "PROPRIETORSHIP")
    status, data = make_api().get("/data-quality", tenant_id="nbfc_001", type="COMMERCIAL")
    assert status == 200, data
    check, dup, rel = data["checks"]
    assert [c["tab"] for c in data["checks"]] == ["Same borrower", "Guarantor twice", "Relationship not allowed"]
    assert (check["code"], check["kind"], check["count"]) == ("SAME_BORROWER", "borrower", 1)
    assert [(c["code"], c["kind"], c["count"]) for c in (dup, rel)] == [
        ("DUPLICATE_GUARANTOR", "sanction", 0), ("RELATIONSHIP_NOT_ALLOWED", "sanction", 0),
    ]  # fmt: skip
    (finding,) = check["findings"]
    assert finding["pan"] == "AAYCS1713M"
    assert [x["reference"] for x in finding["sanctions"]] == ["145/2023-24", "216/2024-25"]
    (diff,) = finding["differences"]
    assert (diff["sheet"], diff["area"]) == ("BS", "Borrower")
    first, second = diff["values"]["1"], diff["values"]["2"]
    assert first.endswith("(11)") and second.endswith("(30)") and first != second  # named as in the workbook


def test_consumer_has_no_checks_yet(make_api):
    status, data = make_api().get("/data-quality", tenant_id="nbfc_001", type="CONSUMER")
    assert status == 404 and "Commercial only" in str(data)
