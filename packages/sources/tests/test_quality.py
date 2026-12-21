"""Data quality of the upload (owner 2026-12-14): one PAN, several sanctions, details that do not agree. Warnings
only; the PAN identifies the borrower; addresses are compared within one address type."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import insert, select

from canonical.master.apply import PersonIn, SanctionIn
from canonical.master.tables import (
    dm_sanction,
    dm_sanction_address,
    dm_sanction_guarantor,
    dm_sanction_identifier,
    dm_sanction_relationship,
    dm_sanction_security,
)
from canonical.staging.tables import input_load
from sources.quality import (
    UploadFindings,
    duplicate_guarantors,
    relationship_not_allowed,
    same_borrower,
    upload_findings,
)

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


def related(conn, sid, seq, name, pan, rel):
    conn.execute(insert(dm_sanction_relationship).values(
        sanction_id=sid, sanction_ref_key=f"K{sid}", seq=seq, full_name=name, pan=pan, relationship_type=rel, load_id=1,
    ))  # fmt: skip


def security(conn, sid, seq, kind, value):
    conn.execute(insert(dm_sanction_security).values(
        sanction_id=sid, sanction_ref_key=f"K{sid}", seq=seq, security_type=kind, security_value=value, load_id=1,
    ))  # fmt: skip


def guarantor(conn, sid, seq, name, pan):
    conn.execute(insert(dm_sanction_guarantor).values(
        sanction_id=sid, sanction_ref_key=f"K{sid}", seq=seq, full_name=name, pan=pan, load_id=1,
    ))  # fmt: skip


def test_rs_and_ss_lists_are_compared_across_one_borrowers_sanctions(engine):
    """U3: RS people and SS amounts swapped between two sanctions of one borrower; sheet order does not matter."""
    setup(engine)
    with engine.begin() as conn:
        related(conn, 3, 1, "SHIV KUMAR AGARWAL", "ABCPA1234A", "PARTNER")
        related(conn, 4, 1, "RAJESH MISHRA", "ABCPM1234B", "PARTNER")
        security(conn, 3, 1, "LAND", Decimal("11000000"))
        security(conn, 3, 2, "VEHICLE", Decimal("500000"))
        security(conn, 4, 1, "VEHICLE", Decimal("500000"))  # same rows, other order: no difference
        security(conn, 4, 2, "LAND", Decimal("11000000"))
    groups = {g.pan: g for g in same_borrower(engine, "nbfc_001", "COMMERCIAL")}
    (rs,) = groups["AADCA1219K"].differences
    assert (rs.sheet, rs.area) == ("RS", "Related parties")
    assert rs.values == {3: "SHIV KUMAR AGARWAL · ABCPA1234A · PARTNER", 4: "RAJESH MISHRA · ABCPM1234B · PARTNER"}


def test_a_guarantor_twice_on_one_sanction_is_flagged_never_dropped(engine):
    setup(engine)
    with engine.begin() as conn:
        guarantor(conn, 1, 1, "R KUMAR", "ABCPK1234C")
        guarantor(conn, 1, 2, "RAMESH KUMAR", "abcpk 1234c")  # same PAN, other spelling
        guarantor(conn, 1, 3, "LATHA", None)
        guarantor(conn, 1, 4, "LATHA", None)  # no PAN: same name
        guarantor(conn, 2, 1, "R KUMAR", "ABCPK1234C")  # on another sanction: fine
        guarantor(conn, 5, 1, "X", "ABCPX1234D")  # inactive sanction: not counted
        guarantor(conn, 5, 2, "X", "ABCPX1234D")
    found = duplicate_guarantors(engine, "nbfc_001", "COMMERCIAL")
    assert [(f.sanction.reference, f.sheet, f.value) for f in found] == [
        ("145/2023-24", "GS", "LATHA"), ("145/2023-24", "GS", "R KUMAR / RAMESH KUMAR ABCPK1234C"),
    ]  # fmt: skip
    with engine.connect() as conn:  # nothing removed
        assert len(conn.execute(select(dm_sanction_guarantor)).all()) == 7


def test_relationship_not_allowed_for_the_constitution(engine):
    """U1: a proprietorship with an "Other Director" RS is rejected by the bureau (Annexure D part A)."""
    setup(engine)
    with engine.begin() as conn:
        sanction(conn, 10, "E023/2026-27", "AAAPS1234E", full_name="SANJAY SALES CORPORATION",
                 legal_constitution="PROPRIETORSHIP")  # fmt: skip
        related(conn, 10, 1, "SANJAY", "AAAPS1234E", "OTHER_DIRECTOR")
        related(conn, 10, 2, "SANJAY", "AAAPS1234E", "PROPRIETOR")
        related(conn, 1, 1, "A DIRECTOR", None, "OTHER_DIRECTOR")  # "11": no list for it, not checked
    (f,) = relationship_not_allowed(engine, "nbfc_001", "COMMERCIAL")
    assert (f.sanction.reference, f.sheet, f.value) == ("E023/2026-27", "RS", "SANJAY: OTHER_DIRECTOR")
    assert "PROPRIETOR" in f.detail
    assert relationship_not_allowed(engine, "nbfc_001", "NO_SUCH_TYPE") == []


# ---------------------------------------------------------------- the upload preview (owner 2026-12-21)
def _new_upload() -> SanctionIn:
    """A sanction not saved yet: its borrower's PAN is on two saved sanctions under another name, and a guarantor is on
    its GS sheet twice."""
    return SanctionIn(
        "500/2025-26",
        PersonIn("ENTITY", {"full_name": "ORANGE RETAIL LLP", "legal_constitution": "11"},
                 identifiers=[{"id_type": "PAN", "id_number": "AADCA1219K"}]),
        guarantors=[{"related_key": "GS-1", "full_name": "Ravi", "pan": "ABCPR1234F"},
                    {"related_key": "GS-2", "full_name": "Ravi K", "pan": "ABCPR1234F"}],
    )  # fmt: skip


def test_the_preview_runs_the_same_checks_on_the_unsaved_upload_and_keeps_nothing(engine):
    setup(engine)
    with engine.begin() as conn:
        conn.execute(insert(input_load).values(
            load_id=2, tenant_id="nbfc_001", submission_type="COMMERCIAL", file_name="Commercial-Nov.xlsx",
            sha256="y", status="LOADED", loaded_by="ops", loaded_at=NOW,
        ))  # fmt: skip
        before = conn.execute(select(dm_sanction.c.sanction_id)).scalars().all()
    found = upload_findings(engine, "nbfc_001", "COMMERCIAL", 2, [_new_upload()])
    (group,) = found.same_borrower  # 145/216 differ too, but neither is in this upload
    assert group.pan == "AADCA1219K"
    assert [x.reference for x in group.sanctions] == ["234/2024-25", "287/2024-25", "500/2025-26"]
    assert group.sanctions[-1].upload == "Commercial-Nov.xlsx"
    (dup,) = found.duplicate_guarantors
    assert (dup.sanction.reference, dup.sheet) == ("500/2025-26", "GS")
    assert found.relationship_not_allowed == []
    with engine.connect() as conn:  # rolled back: nothing of the upload was kept
        assert conn.execute(select(dm_sanction.c.sanction_id)).scalars().all() == before
        assert conn.execute(select(dm_sanction_guarantor)).all() == []


def test_the_preview_has_no_findings_without_sanctions_or_checks(engine):
    assert upload_findings(engine, "nbfc_001", "COMMERCIAL", 2, []) == UploadFindings()
    assert upload_findings(engine, "nbfc_001", "NO_SUCH_TYPE", 2, [_new_upload()]) == UploadFindings()
