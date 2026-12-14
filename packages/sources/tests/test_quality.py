"""Data quality of the upload (owner 2026-12-14): one PAN, several sanctions, details that do not agree. Warnings
only; the PAN identifies the borrower; addresses are compared within one address type."""

from datetime import date, datetime

from sqlalchemy import insert

from canonical.master.tables import dm_sanction, dm_sanction_address, dm_sanction_identifier
from canonical.staging.tables import input_load
from sources.quality import same_borrower

NOW = datetime(2026, 12, 1, 10, 0)


def sanction(conn, sid, ref, pan, *, kind="ENTITY", tenant="nbfc_001", active=True, load=1, **values):
    key = ref.replace("/", "").replace("-", "")
    conn.execute(insert(dm_sanction).values(
        sanction_id=sid, tenant_id=tenant, sanction_reference_number=ref, sanction_ref_key=key, party_kind=kind,
        is_active=active, first_load_id=load, last_load_id=load, updated_at=NOW, **values,
    ))  # fmt: skip
    if pan:
        conn.execute(insert(dm_sanction_identifier).values(
            sanction_id=sid, sanction_ref_key=key, holder_seq=0, seq=1, id_type="PAN", id_number=pan, load_id=load,
        ))  # fmt: skip
    return key


def address(conn, sid, key, seq, category, line_1, pin="600001"):
    conn.execute(insert(dm_sanction_address).values(
        sanction_id=sid, sanction_ref_key=key, holder_seq=0, seq=seq, address_category=category,
        address_line_1=line_1, pin_code=pin, load_id=1,
    ))  # fmt: skip


def setup(engine):
    with engine.begin() as conn:
        conn.execute(insert(input_load).values(
            load_id=1, tenant_id="nbfc_001", submission_type="COMMERCIAL", file_name="Commercial-Oct.xlsx",
            sha256="x", status="LOADED", loaded_by="ops", loaded_at=NOW,
        ))  # fmt: skip
        a = sanction(conn, 1, "145/2023-24", "AAYCS1713M", full_name="SABRIMALA FINTECH PRIVATE LIMITED",
                     legal_constitution="11", incorporation_date=date(2015, 4, 1), branch_code="BR1")  # fmt: skip
        b = sanction(conn, 2, "216/2024-25", "aaycs 1713m", full_name="SABRIMALA FINTECH PVT LTD",
                     legal_constitution="11", incorporation_date=date(2015, 4, 1), branch_code="BR2")  # fmt: skip
        address(conn, 1, a, 1, "01", "12 MG ROAD")
        address(conn, 2, b, 1, "01", "12, M G ROAD")  # same type, other text: a difference
        address(conn, 2, b, 2, "04", "PLOT 9 SIDCO")  # a type on one sanction only: none
        # agrees in everything: no finding
        sanction(conn, 3, "234/2024-25", "AADCA1219K", full_name="ORANGE RETAIL", legal_constitution="11")
        sanction(conn, 4, "287/2024-25", "AADCA1219K", full_name="ORANGE RETAIL", legal_constitution="11")
        # not counted: inactive, another client, an individual, no PAN
        sanction(conn, 5, "9/2020-21", "AAYCS1713M", full_name="OLD NAME", active=False)
        sanction(conn, 6, "1/2025-26", "AAYCS1713M", full_name="OTHER CLIENT", tenant="nbfc_002")
        sanction(conn, 7, "2/2025-26", "AAYCS1713M", full_name="A PERSON", kind="INDIVIDUAL")
        sanction(conn, 8, "3/2025-26", None, full_name="NO PAN")


def test_one_pan_on_two_sanctions_with_other_details_is_listed_field_by_field(engine):
    setup(engine)
    (group,) = same_borrower(engine, "nbfc_001", "COMMERCIAL")
    assert group.pan == "AAYCS1713M"
    assert [(s.sanction_id, s.reference, s.upload) for s in group.sanctions] == [
        (1, "145/2023-24", "Commercial-Oct.xlsx"), (2, "216/2024-25", "Commercial-Oct.xlsx"),
    ]  # fmt: skip
    found = {(d.sheet, d.area, d.column): d.values for d in group.differences}
    assert found == {
        ("BS", "Borrower", "full_name"): {1: "SABRIMALA FINTECH PRIVATE LIMITED", 2: "SABRIMALA FINTECH PVT LTD"},
        ("AS", "Address: 01", "address_line_1"): {1: "12 MG ROAD", 2: "12, M G ROAD"},
    }  # branch codes are the sanction's; address type 04 is on one sanction only
    name = next(d for d in group.differences if d.column == "full_name")
    assert name.field == "Borrower‟s Name"  # the workbook header, from customer_page.yaml


def test_other_ids_are_compared_by_type(engine):
    setup(engine)
    with engine.begin() as conn:
        for sid, cin in ((3, "U65999TN2019PTC1"), (4, "U65999TN2019PTC2")):
            conn.execute(insert(dm_sanction_identifier).values(
                sanction_id=sid, sanction_ref_key=f"K{sid}", holder_seq=0, seq=2, id_type="CIN", id_number=cin, load_id=1,
            ))  # fmt: skip
    groups = {g.pan: g for g in same_borrower(engine, "nbfc_001", "COMMERCIAL")}
    (cin,) = groups["AADCA1219K"].differences
    assert (cin.area, cin.values) == ("ID: CIN", {3: "U65999TN2019PTC1", 4: "U65999TN2019PTC2"})


def test_a_type_without_a_customer_page_has_no_findings(engine):
    setup(engine)
    assert same_borrower(engine, "nbfc_001", "NO_SUCH_TYPE") == []
