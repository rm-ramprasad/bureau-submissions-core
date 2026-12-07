from dataclasses import replace
from datetime import date, datetime

import pytest
from sqlalchemy.exc import IntegrityError

from app.bureaus import BureauProfileNotFoundError, InvalidFileNamePatternError
from app.bureaus.seed import placeholder_profiles, seed, seed_missing
from app.enums import BureauCode as B
from app.enums import SubmissionType as T

NBFC1, NBFC2 = "nbfc_001", "nbfc_002"


def test_seed_loads_four_bureaus_per_tenant_and_type(bureau_repo):
    assert seed(bureau_repo, [NBFC1, NBFC2]) == 24  # 2 NBFCs x 3 types x 4 bureaus
    assert {p.bureau_code for p in bureau_repo.list(NBFC1, T.CONSUMER)} == set(B) - {
        B.NESL
    }  # NeSL: its own type only (step 4e)
    commercial = bureau_repo.list(NBFC1, T.COMMERCIAL)
    assert {p.bureau_code for p in commercial} == set(B) - {B.NESL}
    cibil = bureau_repo.get(NBFC1, "CIBIL", "COMMERCIAL")
    assert (cibil.member_id, cibil.header_segment_tag) == ("CIBC000001", "")
    assert (
        cibil.file_name(datetime(2026, 10, 5, 9, 30), date(2026, 9, 30), "ME")
        == "Commercial-ME-30092026-CIBC000001-093000.txt"
    )
    assert cibil.file_name(datetime(2026, 10, 5, 9, 30), date(2026, 9, 30)).startswith("Commercial-AH-")
    mfi = bureau_repo.get(NBFC1, "CIBIL", "MFI")  # MFI 1.3: MFI-<cycle>-<date>-<member>-<SHG|JLG>
    assert (mfi.member_id, mfi.header_segment_tag) == ("CIBM000001", "")
    assert (
        mfi.file_name(datetime(2026, 10, 5), date(2026, 9, 30), "ME", file="SHG")
        == "MFI-ME-30092026-CIBM000001-SHG.txt"
    )


def test_seed_missing_adds_new_types_and_keeps_real_values(bureau_repo):
    for p in placeholder_profiles(NBFC1, 1, "ONE")[:4]:  # consumer only, as before commercial existed
        bureau_repo.upsert(p)
    real = replace(bureau_repo.get(NBFC1, "CIBIL", "CONSUMER"), member_id="REAL123456")
    bureau_repo.upsert(real)
    assert seed_missing(bureau_repo, NBFC1) == 8  # the four commercial and four MFI profiles
    assert bureau_repo.get(NBFC1, "CIBIL", "CONSUMER").member_id == "REAL123456"
    assert seed_missing(bureau_repo, NBFC1) == 0


def test_seed_is_rerunnable(bureau_repo):
    seed(bureau_repo, [NBFC1])
    seed(bureau_repo, [NBFC1])
    assert len(bureau_repo.list(NBFC1)) == 12


def test_member_ids_are_per_tenant(bureau_repo):
    seed(bureau_repo, [NBFC1, NBFC2])
    one, two = bureau_repo.get(NBFC1, "CIBIL", "CONSUMER"), bureau_repo.get(NBFC2, "CIBIL", "CONSUMER")
    assert (one.member_id, two.member_id) == ("CIB0000001", "CIB0000002")
    assert one.header_segment_tag == two.header_segment_tag == "TUDF"
    assert all(len(p.member_id) == 10 for p in bureau_repo.list(NBFC2))


def test_profile_for_unknown_tenant_rejected(bureau_repo):
    with pytest.raises(IntegrityError):
        bureau_repo.upsert(placeholder_profiles("nbfc_999", 9, "X")[0])


def test_get_missing_profile(bureau_repo):
    seed(bureau_repo, [NBFC1])
    with pytest.raises(ValueError):
        bureau_repo.get(NBFC1, B.CIBIL, "NESL_COMMERCIAL")  # no such type
    with pytest.raises(BureauProfileNotFoundError):
        bureau_repo.get(NBFC2, B.CIBIL, T.CONSUMER)


def test_upsert_updates_and_inactive_hidden(bureau_repo):
    seed(bureau_repo, [NBFC1, NBFC2])
    exp = bureau_repo.get(NBFC1, B.EXPERIAN, T.CONSUMER)
    bureau_repo.upsert(replace(exp, member_id="NB99999999", is_active=False))
    assert bureau_repo.get(NBFC1, B.EXPERIAN, T.CONSUMER).member_id == "NB99999999"
    assert B.EXPERIAN not in {p.bureau_code for p in bureau_repo.list(NBFC1, T.CONSUMER)}
    assert B.EXPERIAN in {p.bureau_code for p in bureau_repo.list(NBFC1, T.CONSUMER, active_only=False)}
    assert bureau_repo.get(NBFC2, B.EXPERIAN, T.CONSUMER).member_id == "EXP0000002"  # other tenant untouched


def test_file_name_rendering():
    cibil = placeholder_profiles(NBFC1, 1, "NBFC 001")[1]
    assert cibil.file_name(datetime(2026, 10, 21, 14, 5, 9), date(2026, 9, 30)) == "CIB0000001-21102026-140509.txt"
    custom = replace(cibil, file_name_pattern="{bureau}_{member_id}_{as_of:%Y%m%d}.txt")
    assert custom.file_name(datetime(2026, 10, 21), date(2026, 9, 30)) == "CIBIL_CIB0000001_20260930.txt"


def test_bad_file_name_pattern_rejected_on_upsert(bureau_repo):
    with pytest.raises(InvalidFileNamePatternError):
        bureau_repo.upsert(replace(placeholder_profiles(NBFC1, 1, "X")[0], file_name_pattern="{member}.txt"))


def test_nesl_file_name_and_creditor():
    """NeSL (step 4e-2): PAN_MMDDYYYY_nnn.csv; the creditor row's details on the profile, the PAN is the member ID."""
    nesl = replace(placeholder_profiles(NBFC1, 1, "NBFC 001")[0], bureau_code=B.NESL, member_id="AAJCR6982L",
                   file_name_pattern="{member_id}_{as_of:%m%d%Y}_{seq:03d}.csv")  # fmt: skip
    assert nesl.file_name(datetime(2026, 12, 7), date(2026, 11, 30), seq=3) == "AAJCR6982L_11302026_003.csv"
    assert nesl.creditor() is None  # until every detail is filled in
    full = replace(nesl, creditor_name="RAR FINCARE", gstin="33AAJCR6982L1Z5", billing_address="Chennai",
                   contact_email="ops@example.com")  # fmt: skip
    c = full.creditor()
    assert c is not None and (c.pan, c.name, c.gstin) == ("AAJCR6982L", "RAR FINCARE", "33AAJCR6982L1Z5")


def test_nesl_creditor_details_are_kept(bureau_repo):
    seed(bureau_repo, [NBFC1])
    nesl = replace(bureau_repo.get(NBFC1, B.CIBIL, T.COMMERCIAL), bureau_code=B.NESL, creditor_name="RAR",
                   gstin="33AAJCR6982L1Z5", billing_address="Chennai", contact_email="ops@example.com")  # fmt: skip
    bureau_repo.upsert(nesl)
    assert bureau_repo.get(NBFC1, B.NESL, T.COMMERCIAL) == nesl


def test_the_file_number_counts_the_months_files(engine):
    """Every bureau file of the NBFC, type and bureau for the month counts, across requests (owner 2026-12-06)."""
    from sqlalchemy import insert

    from app.outputfiles import BUREAU_EXCEL, BUREAU_FILE, next_sequence, out_file, record_file
    from app.requests.tables import submission_request

    out_file.create(engine, checkfirst=True)

    def request(as_of: date, submission_type: str = "COMMERCIAL") -> int:
        with engine.begin() as conn:
            return conn.execute(insert(submission_request).values(
                batch_id="b", tenant_id=NBFC1, run_mode="VALIDATE", as_of_date=as_of, submission_type=submission_type,
                requested_at=datetime(2026, 12, 7), status="SUCCEEDED",
            )).inserted_primary_key[0]  # fmt: skip

    def file(request_id: int, bureau: str = "NESL", kind: str = BUREAU_FILE) -> None:
        record_file(engine, request_id=request_id, snapshot_id=1, bureau_code=bureau, kind=kind, file_name="f",
                    file_uri="u", content=b"x")  # fmt: skip

    nov = date(2026, 11, 30)
    assert next_sequence(engine, NBFC1, "COMMERCIAL", "NESL", nov) == 1
    first, second = request(nov), request(nov)
    file(first)
    file(first)  # regenerated
    file(second)
    file(second, kind=BUREAU_EXCEL)  # not a bureau file
    file(second, bureau="CIBIL")  # another bureau
    file(request(date(2026, 10, 31)))  # another month
    file(request(nov, "CONSUMER"))  # another type
    assert next_sequence(engine, NBFC1, "COMMERCIAL", "NESL", nov) == 4
    assert next_sequence(engine, NBFC1, "COMMERCIAL", "NESL", date(2026, 12, 31)) == 1
