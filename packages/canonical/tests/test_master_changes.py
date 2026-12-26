"""The LOS write service (canonical.master.changes, ADR 0005): maker proposes, checker approves or rejects; only an
approved request reaches the customer tables."""

import json
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, update

from canonical.db import make_engine, metadata
from canonical.master.apply import PersonIn, SanctionIn, apply_upload, preview_upload
from canonical.master.changes import (
    LOS_LOAD_ID,
    ChangeConflict,
    ChangeError,
    approve,
    propose,
    reject,
    withdraw,
)
from canonical.master.tables import (
    MASTER_TABLES,
    dm_change_log,
    dm_sanction,
    dm_sanction_address,
    dm_sanction_guarantor,
    dm_sanction_security,
    los_change_request,
)

T = "nbfc_001"


def _acme(ref="SR/1", **values) -> SanctionIn:
    """As in test_master_apply: a borrower with an address, a guarantor and a security."""
    base = dict(full_name="Acme Traders", legal_constitution="PROPRIETORSHIP")
    return SanctionIn(
        ref,
        PersonIn("ENTITY", {**base, **values}, addresses=[{"address_line_1": "1 Main Rd", "pin_code": "600001"}]),
        guarantors=[{"related_key": "GS-SR/1-2", "full_name": "Ravi", "pan": "ABCPR1234F"}],
        securities=[{"security_value": Decimal("5000.00"), "security_type": "PROPERTY"}],
    )


NOW = datetime(2026, 12, 24, 10)
MAKER, CHECKER = "priya@rar", "ravi@rar"


@pytest.fixture
def eng(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'c.db'}")
    metadata.create_all(engine, tables=list(MASTER_TABLES))
    apply_upload(engine, T, 1, [_acme()], [], now=NOW)  # SR/1, saved by an upload
    return engine


def _sanction(eng, key="SR1"):
    with eng.connect() as conn:
        return conn.execute(select(dm_sanction).where(dm_sanction.c.sanction_ref_key == key)).mappings().first()


def _request(eng, rid):
    with eng.connect() as conn:
        return (
            conn.execute(select(los_change_request).where(los_change_request.c.change_request_id == rid))
            .mappings()
            .one()
        )


def _log(eng):
    with eng.connect() as conn:
        c = dm_change_log.c
        q = select(c.entity, c.field, c.old_value, c.new_value, c.load_id, c.change_request_id)
        return [tuple(r) for r in conn.execute(q.where(c.change_request_id.isnot(None)).order_by(c.change_id))]


def test_a_change_waits_for_the_checker_and_is_written_on_approval(eng):
    rid = propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "Acme Traders Pvt"}}, MAKER, now=NOW)
    r = _request(eng, rid)
    assert (r["state"], r["base_row_version"], r["sanction_id"]) == ("PENDING", 1, _sanction(eng)["sanction_id"])
    assert json.loads(r["changes"])["sanction"] == {"full_name": {"old": "Acme Traders", "new": "Acme Traders Pvt"}}
    assert _sanction(eng)["full_name"] == "Acme Traders"  # nothing written yet: approved data only
    approve(eng, rid, CHECKER, comment="ok", now=NOW)
    s = _sanction(eng)
    assert (s["full_name"], s["row_version"], s["last_load_id"], s["status"]) == ("Acme Traders Pvt", 2, LOS_LOAD_ID,
                                                                                   "APPROVED")  # fmt: skip
    r = _request(eng, rid)
    assert (r["state"], r["checker"], r["checker_comment"]) == ("APPROVED", CHECKER, "ok")
    assert _log(eng) == [("dm_sanction", "full_name", "Acme Traders", "Acme Traders Pvt", 0, rid)]


def test_the_maker_never_checks_their_own_change(eng):
    rid = propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "X"}}, MAKER, now=NOW)
    for act in (lambda: approve(eng, rid, " PRIYA@rar "), lambda: reject(eng, rid, MAKER, "no")):
        with pytest.raises(ChangeError, match="maker of a change cannot"):
            act()
    assert _request(eng, rid)["state"] == "PENDING"


def test_one_open_request_per_sanction(eng):
    propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "X"}}, MAKER, now=NOW)
    with pytest.raises(ChangeError, match=r"already has a change waiting for approval \(made by priya@rar on 24-12"):
        propose(eng, T, "sr 1", "CHANGE", {"sanction": {"full_name": "Y"}}, "someone@rar", now=NOW)


def test_an_approval_after_the_sanction_moved_on_is_refused(eng):
    rid = propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "X"}}, MAKER, now=NOW)
    with eng.begin() as conn:  # something else wrote the sanction meanwhile (as an upload or another approval does)
        conn.execute(update(dm_sanction).values(row_version=dm_sanction.c.row_version + 1))
    with pytest.raises(ChangeConflict, match="reload"):
        approve(eng, rid, CHECKER, now=NOW)
    assert (_sanction(eng)["full_name"], _request(eng, rid)["state"]) == ("Acme Traders", "PENDING")
    reject(eng, rid, CHECKER, "data changed, please redo", now=NOW)  # the checker sends it back instead
    assert _request(eng, rid)["state"] == "REJECTED"


def test_a_rejection_needs_a_reason_and_writes_nothing(eng):
    rid = propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "X"}}, MAKER, now=NOW)
    with pytest.raises(ChangeError, match="Say why"):
        reject(eng, rid, CHECKER, "  ")
    reject(eng, rid, CHECKER, "wrong name", now=NOW)
    assert (_sanction(eng)["full_name"], _log(eng)) == ("Acme Traders", [])
    with pytest.raises(ChangeError, match="rejected already"):
        approve(eng, rid, CHECKER)


def test_only_the_maker_withdraws(eng):
    rid = propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "X"}}, MAKER, now=NOW)
    with pytest.raises(ChangeError, match="Only its maker"):
        withdraw(eng, rid, CHECKER)
    withdraw(eng, rid, MAKER, now=NOW)
    assert _request(eng, rid)["state"] == "WITHDRAWN"
    propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "Y"}}, MAKER, now=NOW)  # a new one may follow


def test_a_list_is_replaced_as_a_whole_and_logged(eng):
    new = [{"holder_seq": 0, "seq": 1, "address_line_1": "2 New Rd", "pin_code": "600002", "state_code": "TAMIL_NADU"},
           {"holder_seq": 0, "seq": 2, "address_line_1": "Branch", "pin_code": "600003"}]  # fmt: skip
    rid = propose(eng, T, "SR/1", "CHANGE", {"lists": {"dm_sanction_address": new}}, MAKER, now=NOW)
    change = json.loads(_request(eng, rid)["changes"])["lists"]["dm_sanction_address"]
    assert [a["address_line_1"] for a in change["old"]] == ["1 Main Rd"]
    approve(eng, rid, CHECKER, now=NOW)
    with eng.connect() as conn:
        rows = conn.execute(select(dm_sanction_address).order_by(dm_sanction_address.c.seq)).mappings().all()
    assert [(a["address_line_1"], a["load_id"], a["sanction_ref_key"]) for a in rows] == [
        ("2 New Rd", 0, "SR1"), ("Branch", 0, "SR1")]  # fmt: skip
    assert [(e, f) for e, f, *_ in _log(eng)] == [("dm_sanction_address", "*list*")]


def test_values_are_typed_and_checked(eng):
    rows = [{"seq": 1, "full_name": "Ravi", "birth_date": "1980-03-23", "guarantee_invocation_date": None}]
    rid = propose(eng, T, "SR/1", "CHANGE", {"lists": {"dm_sanction_guarantor": rows}}, MAKER, now=NOW)
    approve(eng, rid, CHECKER, now=NOW)
    with eng.connect() as conn:
        g = conn.execute(select(dm_sanction_guarantor)).mappings().one()
    assert (g["full_name"], g["birth_date"]) == ("Ravi", date(1980, 3, 23))
    bad = [
        ({"sanction": {"colour": "red"}}, "Unknown sanction field"),
        ({"sanction": {"party_kind": "INDIVIDUAL"}}, "Unknown sanction field"),  # set once, by a new sanction
        ({"sanction": {"status": "CANCELLED"}}, "Unknown sanction field"),  # only through a cancellation
        ({"sanction": {"incorporation_date": "31-02-2020"}}, "not a valid value"),
        ({"sanction": {"full_name": "x" * 500}}, "longer than"),
        ({"lists": {"dm_sanction_account": []}}, "Unknown list"),
        ({"lists": {"dm_sanction_phone": [{"seq": 1, "phone_number": "9"}]}}, "every row needs holder_seq"),
        ({"lists": {"dm_sanction_security": [{"seq": 1}, {"seq": 1}]}}, "appears twice"),
        ({"other": {}}, '"sanction" fields and "lists" only'),
        ({}, "Nothing to change"),
    ]
    for changes, message in bad:
        with pytest.raises(ChangeError, match=message):
            propose(eng, T, "SR/1", "CHANGE", changes, MAKER, now=NOW)
    with pytest.raises(ChangeError, match="the values are the saved ones"):
        propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "Acme Traders"}}, MAKER, now=NOW)


def test_a_new_sanction_is_saved_only_when_approved(eng):
    changes = {"sanction": {"party_kind": "ENTITY", "full_name": "Beta Foods", "incorporation_date": "2020-01-15"},
               "lists": {"dm_sanction_security": [{"seq": 1, "security_value": "250000.50", "security_type": "PLANT"}]}}  # fmt: skip
    with pytest.raises(ChangeError, match="needs party_kind"):
        propose(eng, T, "SR/2", "NEW", {"sanction": {"full_name": "Beta"}}, MAKER, now=NOW)
    with pytest.raises(ChangeError, match="saved already"):
        propose(eng, T, "SR/1", "NEW", changes, MAKER, now=NOW)
    rid = propose(eng, T, " SR/2 ", "NEW", changes, MAKER, now=NOW)
    assert _sanction(eng, "SR2") is None
    sid = approve(eng, rid, CHECKER, now=NOW)
    s = _sanction(eng, "SR2")
    assert (s["sanction_id"], s["sanction_reference_number"], s["status"], s["row_version"], s["first_load_id"]) == (
        sid,
        "SR/2",
        "APPROVED",
        1,
        0,
    )
    assert s["incorporation_date"] == date(2020, 1, 15)
    assert ("dm_sanction", "*new*", None, "SR/2", 0, rid) in _log(eng)


def test_a_new_sanction_saved_meanwhile_is_a_conflict(eng):
    rid = propose(eng, T, "SR/3", "NEW", {"sanction": {"party_kind": "ENTITY", "full_name": "Gamma"}}, MAKER, now=NOW)
    res = apply_upload(eng, T, 2, [_acme("SR/3")], [], now=NOW)  # an upload holds it back: the request is open
    assert [i["code"] for i in res.items] == ["PENDING_CHANGE"] and _sanction(eng, "SR3") is None
    with eng.begin() as conn:  # saved some other way at the same moment (a race)
        conn.execute(update(dm_sanction).where(dm_sanction.c.sanction_ref_key == "SR1").values(sanction_ref_key="SR3"))
    with pytest.raises(ChangeConflict, match="saved meanwhile"):
        approve(eng, rid, CHECKER, now=NOW)


def test_a_cancelled_sanction_is_no_longer_changed(eng):
    with pytest.raises(ChangeError, match="changes nothing else"):
        propose(eng, T, "SR/1", "CANCEL", {"sanction": {"full_name": "X"}}, MAKER, now=NOW)
    rid = propose(eng, T, "SR/1", "CANCEL", {}, MAKER, now=NOW)
    approve(eng, rid, CHECKER, now=NOW)
    assert (_sanction(eng)["status"], _sanction(eng)["row_version"]) == ("CANCELLED", 2)
    assert ("dm_sanction", "status", "APPROVED", "CANCELLED", 0, rid) in _log(eng)
    with pytest.raises(ChangeError, match="is cancelled"):
        propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "X"}}, MAKER, now=NOW)


def test_unknown_or_missing_things_are_refused(eng):
    with pytest.raises(ChangeError, match="Unknown kind"):
        propose(eng, T, "SR/1", "EDIT", {}, MAKER)
    with pytest.raises(ChangeError, match="reference number is needed"):
        propose(eng, T, " / ", "CHANGE", {}, MAKER)
    with pytest.raises(ChangeError, match="not in the customer tables"):
        propose(eng, T, "SR/9", "CHANGE", {"sanction": {"full_name": "X"}}, MAKER)
    with pytest.raises(ChangeError, match="No change request 999"):
        approve(eng, 999, CHECKER)


# ---------------------------------------------------------------- an upload and an open request (owner 2026-12-24)
def test_an_upload_holds_back_only_a_sanction_with_an_open_request(eng):
    apply_upload(eng, T, 2, [_acme("SR/2")], [], now=NOW)
    propose(eng, T, "SR/1", "CHANGE", {"sanction": {"full_name": "From the LOS"}}, MAKER, now=NOW)
    upload = [_acme(full_name="From the upload"), _acme("SR/2", full_name="Two, updated")]
    for run in (preview_upload, apply_upload):  # the review screen shows it before the save
        res = run(eng, T, 3, upload, [], now=NOW)
        (item,) = [i for i in res.items if i["code"] == "PENDING_CHANGE"]
        assert item["sanction_reference_number"] == "SR/1" and "made by priya@rar on 24-12-2026" in item["message"]
        assert res.sanctions_updated == 1 and any("waiting for approval" in w for w in res.warnings)
    assert (_sanction(eng)["full_name"], _sanction(eng, "SR2")["full_name"]) == ("Acme Traders", "Two, updated")


def test_amounts_keep_their_decimals(eng):
    rows = [{"seq": 1, "security_value": 1234.5, "security_type": "PROPERTY"}]
    approve(eng, propose(eng, T, "SR/1", "CHANGE", {"lists": {"dm_sanction_security": rows}}, MAKER, now=NOW),
            CHECKER, now=NOW)  # fmt: skip
    with eng.connect() as conn:
        assert conn.execute(select(dm_sanction_guarantor.c.full_name)).scalar() == "Ravi"  # untouched list
        assert conn.execute(select(dm_sanction_security.c.security_value)).scalar() == Decimal("1234.50")


# ---------------------------------------------------------------------------------------------- ADR 0006 (migration 038)
def test_terms_fees_and_los_only_fields_are_written_on_approval(eng):
    from canonical.master.tables import dm_sanction_fee, dm_sanction_terms

    rid = propose(eng, T, "SR/1", "CHANGE", {
        "sanction": {"authorised_signatory_name": "Anil Kumar"},
        "lists": {
            "dm_sanction_terms": [{"seq": 1, "sanction_date": "2026-12-20", "sanctioned_amount": "2500000",
                                   "interest_rate": "14.5", "tenor_months": "36"}],
            "dm_sanction_fee": [{"seq": 1, "fee_code": "PROCESSING", "fee_percent": "1", "gst_extra": "yes",
                                 "include_in_apr": True}],
            "dm_sanction_guarantor": [{"seq": 1, "related_key": "GS-SR/1-2", "full_name": "Ravi", "pan": "ABCPR1234F",
                                       "relative_type": "S/O", "relative_name": "Mohan", "guarantee_amount": "1000000"}],
        },
    }, MAKER, now=NOW)  # fmt: skip
    approve(eng, rid, CHECKER, now=NOW)
    assert _sanction(eng)["authorised_signatory_name"] == "Anil Kumar"
    with eng.connect() as conn:
        terms = conn.execute(select(dm_sanction_terms)).mappings().one()
        fee = conn.execute(select(dm_sanction_fee)).mappings().one()
        guarantor = conn.execute(select(dm_sanction_guarantor)).mappings().one()
    assert (terms["sanction_date"], terms["sanctioned_amount"], terms["tenor_months"]) == (
        date(2026, 12, 20),
        Decimal("2500000.00"),
        36,
    )
    assert fee["gst_extra"] is True and fee["include_in_apr"] is True and fee["fee_percent"] == Decimal("1")
    assert (guarantor["relative_name"], guarantor["guarantee_amount"]) == ("Mohan", Decimal("1000000.00"))


def test_a_tick_must_be_yes_or_no(eng):
    with pytest.raises(ChangeError, match="not a valid value"):
        propose(eng, T, "SR/1", "CHANGE", {"lists": {"dm_sanction_fee": [{"seq": 1, "gst_extra": "maybe"}]}}, MAKER)


def test_an_upload_never_writes_los_only_fields():
    from canonical.master.apply import LOS_ONLY, PERSON_FIELDS, SANCTION_LIST_FIELDS

    assert not LOS_ONLY["dm_sanction"] & set(PERSON_FIELDS)
    assert not LOS_ONLY["dm_sanction_guarantor"] & set(SANCTION_LIST_FIELDS["guarantors"])
    assert "document_description" not in SANCTION_LIST_FIELDS["securities"]
    assert "location" not in SANCTION_LIST_FIELDS["nesl_securities"]


def test_an_upload_keeps_its_hands_off_a_sanction_kept_by_the_los(eng):
    rid = propose(eng, T, "SR/1", "CHANGE", {"sanction": {"authorised_signatory_name": "Anil"}}, MAKER, now=NOW)
    approve(eng, rid, CHECKER, now=NOW)
    res = apply_upload(eng, T, 2, [_acme(full_name="Acme From Excel"), _acme("SR/9")], [], now=NOW)
    assert _sanction(eng)["full_name"] == "Acme Traders" and _sanction(eng)["authorised_signatory_name"] == "Anil"
    kept = [i for i in res.items if i["code"] == "KEPT_BY_LOS"]
    assert [i["sanction_reference_number"] for i in kept] == ["SR/1"] and "Sanctions page" in kept[0]["message"]
    assert _sanction(eng, "SR9") is not None  # the rest of the upload is saved


def test_a_los_security_row_holds_both_sections_and_defaults_to_inr(eng):
    """Owner 2026-12-25 (#237): one security list in the LOS; its rows are marked LOS, currency INR when blank."""
    new = [{"seq": 1, "security_value": "5000", "security_type": "PROPERTY", "security_classification": "PRIMARY",
            "security_type_text": "Immovable Property", "security_category": "PRIMARY", "asset_id": "SY-12",
            "location": "Chennai"},
           {"seq": 2, "security_value": "10", "currency": "USD", "security_source": "SS"}]  # fmt: skip
    rid = propose(eng, T, "SR/1", "CHANGE", {"lists": {"dm_sanction_security": new}}, MAKER, now=NOW)
    approve(eng, rid, CHECKER, now=NOW)
    with eng.connect() as conn:
        rows = conn.execute(select(dm_sanction_security).order_by(dm_sanction_security.c.seq)).mappings().all()
    assert [(r["security_source"], r["currency"], r["security_type_text"], r["location"]) for r in rows] == [
        ("LOS", "INR", "Immovable Property", "Chennai"), ("LOS", "USD", None, None)]  # fmt: skip


def test_the_old_nesl_list_is_read_only_in_the_los(eng):
    rows = [{"seq": 1, "charge_type": "Mortgage"}]
    with pytest.raises(ChangeError, match="read only"):
        propose(eng, T, "SR/1", "CHANGE", {"lists": {"dm_sanction_nesl_security": rows}}, MAKER, now=NOW)
