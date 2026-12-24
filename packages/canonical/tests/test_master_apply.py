"""Applying an upload to the L2a customer tables (sanction model, owner 2026-11-11): one test per rule."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from canonical.db import make_engine, metadata
from canonical.master.apply import (
    LIST_FIELD,
    AccountIn,
    Change,
    PersonIn,
    SanctionIn,
    UploadConflict,
    apply_upload,
    preview_upload,
)
from canonical.master.tables import (
    MASTER_TABLES,
    dm_change_log,
    dm_sanction,
    dm_sanction_account,
    dm_sanction_address,
    dm_sanction_guarantor,
    dm_sanction_holder,
    dm_sanction_phone,
    dm_sanction_relationship,
    dm_sanction_security,
)

T = "nbfc_001"
NOW = datetime(2026, 11, 11, 10)


@pytest.fixture
def eng(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'm.db'}")
    metadata.create_all(engine, tables=list(MASTER_TABLES))
    return engine


def _acme(ref="SR/1", **values) -> SanctionIn:
    base = dict(full_name="Acme Traders", legal_constitution="PROPRIETORSHIP")
    return SanctionIn(
        ref,
        PersonIn("ENTITY", {**base, **values}, phones=[{"phone_number": "9000000001", "phone_type": "MOBILE"}],
                 addresses=[{"address_line_1": "1 Main Rd", "state_code": "TAMIL_NADU", "pin_code": "600001"}]),
        guarantors=[{"related_key": "GS-SR/1-2", "full_name": "Ravi", "pan": "ABCPR1234F"}],
        relationships=[{"related_key": "RS-SR/1-2", "full_name": "Meena", "relationship_type": "PROPRIETOR"}],
        securities=[{"security_value": Decimal("5000.00"), "security_type": "PROPERTY"}],
    )  # fmt: skip


def _acc(number="A1", ref="SR/1", **values) -> AccountIn:
    return AccountIn(number, ref, {"account_type": "TERM_LOAN", "sanctioned_amount": Decimal("100000.00"), **values})


def _all(eng, table) -> list:
    with eng.connect() as conn:
        return conn.execute(select(table)).all()


def _count(eng, table) -> int:
    with eng.connect() as conn:
        return conn.execute(select(func.count()).select_from(table)).scalar_one()


def _log(eng) -> list[tuple]:
    t = dm_change_log
    with eng.connect() as conn:
        q = select(t.c.entity, t.c.entity_key, t.c.field, t.c.old_value, t.c.new_value).order_by(t.c.change_id)
        return [tuple(r) for r in conn.execute(q)]


def test_one_sanction_with_its_lists_and_several_accounts(eng) -> None:
    r = apply_upload(eng, T, 1, [_acme()], [_acc("A1"), _acc("A2")], now=NOW)
    assert (r.sanctions_added, r.accounts_added, r.changes, r.warnings) == (1, 2, 0, [])
    (s,) = _all(eng, dm_sanction)
    assert (s.sanction_reference_number, s.party_kind, s.full_name, s.first_load_id) == ("SR/1", "ENTITY",
                                                                                          "Acme Traders", 1)  # fmt: skip
    assert {(a.account_number, a.sanction_id, a.sanction_ref_key) for a in _all(eng, dm_sanction_account)} == {
        ("A1", s.sanction_id, "SR1"), ("A2", s.sanction_id, "SR1")}  # fmt: skip
    assert s.sanction_ref_key == "SR1"
    for t in (
        dm_sanction_phone,
        dm_sanction_address,
        dm_sanction_guarantor,
        dm_sanction_relationship,
        dm_sanction_security,
    ):
        assert {r.sanction_ref_key for r in _all(eng, t)} == {"SR1"}, t.name  # the key on every table
    assert [(p.holder_seq, p.seq, p.phone_number) for p in _all(eng, dm_sanction_phone)] == [(0, 1, "9000000001")]
    assert [a.pin_code for a in _all(eng, dm_sanction_address)] == ["600001"]
    assert [g.pan for g in _all(eng, dm_sanction_guarantor)] == ["ABCPR1234F"]
    assert [x.relationship_type for x in _all(eng, dm_sanction_relationship)] == ["PROPRIETOR"]
    assert [x.security_value for x in _all(eng, dm_sanction_security)] == [Decimal("5000.00")]


def test_same_upload_again_changes_nothing(eng) -> None:
    apply_upload(eng, T, 1, [_acme()], [_acc()], now=NOW)
    r = apply_upload(eng, T, 2, [_acme()], [_acc()], now=NOW)
    assert (r.sanctions_unchanged, r.accounts_unchanged, r.changes) == (1, 1, 0)
    assert _all(eng, dm_sanction)[0].last_load_id == 1


def test_newest_wins_and_a_blank_clears_with_change_log(eng) -> None:
    apply_upload(eng, T, 1, [_acme()], [_acc()], now=NOW)
    r = apply_upload(eng, T, 2, [_acme(full_name="Acme Traders Pvt", legal_constitution=" ")],
                     [_acc(sanctioned_amount=Decimal("90000.00"))], now=NOW)  # fmt: skip
    assert (r.sanctions_updated, r.accounts_updated, r.cleared) == (1, 1, 1)
    s = _all(eng, dm_sanction)[0]
    assert (s.full_name, s.legal_constitution, s.last_load_id) == ("Acme Traders Pvt", None, 2)
    assert ("dm_sanction", "SR1", "full_name", "Acme Traders", "Acme Traders Pvt") in _log(eng)
    assert ("dm_sanction_account", "A1", "sanctioned_amount", "100000.00", "90000.00") in _log(eng)


def test_lists_are_replaced_per_sanction(eng) -> None:
    apply_upload(eng, T, 1, [_acme()], [], now=NOW)
    moved = SanctionIn("SR/1", PersonIn("ENTITY", {"full_name": "Acme Traders", "legal_constitution": "PROPRIETORSHIP"},
                                        phones=[{"phone_number": "9000000002"}, {"phone_number": "9000000003"}]))  # fmt: skip
    apply_upload(eng, T, 2, [moved], [], now=NOW)
    assert [p.phone_number for p in _all(eng, dm_sanction_phone)] == ["9000000002", "9000000003"]
    assert _count(eng, dm_sanction_guarantor) == _count(eng, dm_sanction_address) == 0  # replaced by nothing
    assert any(e == "dm_sanction_guarantor" and f == LIST_FIELD for e, _, f, *_ in _log(eng))


def test_a_sanction_whose_only_change_is_a_new_list_counts_as_changed(eng) -> None:
    apply_upload(eng, T, 1, [_acme(), _acme("SR/2")], [], now=NOW)
    a = _acme()
    with_email = replace(a, borrower=replace(a.borrower, emails=[{"email": "info@acme.in"}]))
    for run in (preview_upload, apply_upload):
        r = run(eng, T, 2, [with_email, _acme("SR/2")], [], now=NOW)
        assert (r.sanctions_added, r.sanctions_updated, r.sanctions_unchanged) == (0, 1, 1), run.__name__


def test_consumer_holders_keep_their_order_and_contacts(eng) -> None:
    joint = SanctionIn(
        "L1",
        PersonIn("INDIVIDUAL", {"full_name": "Asha", "ownership_indicator": "JOINT"},
                 phones=[{"phone_number": "9000000001"}]),
        holders=[PersonIn("INDIVIDUAL", {"full_name": "Ravi", "ownership_indicator": "JOINT"}, role="co_borrower",
                          phones=[{"phone_number": "9000000009"}]),
                 PersonIn("INDIVIDUAL", {"full_name": "Kumar", "ownership_indicator": "GUARANTOR"}, role="GUARANTOR")],
    )  # fmt: skip
    apply_upload(eng, T, 1, [joint], [AccountIn("L1", "L1")], now=NOW)
    assert [(h.holder_seq, h.role, h.full_name) for h in _all(eng, dm_sanction_holder)] == [
        (1, "CO_BORROWER", "Ravi"), (2, "GUARANTOR", "Kumar")]  # fmt: skip
    assert sorted((p.holder_seq, p.phone_number) for p in _all(eng, dm_sanction_phone)) == [(0, "9000000001"),
                                                                                           (1, "9000000009")]  # fmt: skip


def test_sanctions_and_accounts_not_in_the_upload_are_untouched(eng) -> None:
    apply_upload(eng, T, 1, [_acme(), _acme("SR/2")], [_acc("A1"), _acc("A2", "SR/2")], now=NOW)
    apply_upload(eng, T, 2, [_acme(full_name="Changed")], [_acc("A1")], now=NOW)
    names = {s.sanction_reference_number: s.full_name for s in _all(eng, dm_sanction)}
    assert names == {"SR/1": "Changed", "SR/2": "Acme Traders"}
    assert _count(eng, dm_sanction_account) == 2


def test_an_account_may_link_a_sanction_from_an_earlier_upload(eng) -> None:
    apply_upload(eng, T, 1, [_acme()], [], now=NOW)
    r = apply_upload(eng, T, 2, [], [_acc("A9")], now=NOW)
    assert r.accounts_added == 1 and r.warnings == []


def test_an_account_of_an_unknown_sanction_is_left_out_with_a_warning(eng) -> None:
    r = apply_upload(eng, T, 1, [_acme()], [_acc("A1"), _acc("A2", "SR/9")], now=NOW)
    assert r.accounts_added == 1 and "no borrower" in r.warnings[0] and "A2" in r.warnings[0]
    assert [(i["code"], i["account_number"], i["sanction_reference_number"]) for i in r.items] == [
        ("NO_BORROWER", "A2", "SR/9")]  # fmt: skip


def test_the_same_key_with_different_values_uses_the_first_and_warns(eng) -> None:
    r = apply_upload(eng, T, 1, [_acme(), _acme(full_name="Other")], [_acc(), _acc(remark="x")], now=NOW)
    assert _all(eng, dm_sanction)[0].full_name == "Acme Traders"
    assert any("Sanction(s)" in w and "SR1" in w for w in r.warnings)
    assert any("Account(s)" in w and "A1" in w for w in r.warnings)
    assert {(i["code"], i.get("sanction_reference_number") or i.get("account_number")) for i in r.items} == {
        ("LISTED_TWICE", "SR1"), ("LISTED_TWICE", "A1")}  # fmt: skip


def test_an_exact_repeat_counts_once(eng) -> None:
    r = apply_upload(eng, T, 1, [_acme(), _acme()], [_acc(), _acc()], now=NOW)
    assert (r.sanctions_added, r.accounts_added, r.warnings) == (1, 1, [])


def test_a_sanction_without_a_reference_blocks_the_upload(eng) -> None:
    with pytest.raises(UploadConflict, match="without a key"):
        apply_upload(eng, T, 1, [_acme(" ")], [], now=NOW)
    assert _count(eng, dm_sanction) == 0


def test_unknown_fields_are_refused(eng) -> None:
    with pytest.raises(ValueError, match="shoe_size"):
        apply_upload(eng, T, 1, [SanctionIn("SR/1", PersonIn("ENTITY", {"shoe_size": 9}))], now=NOW)


def test_clearing_many_values_warns(eng) -> None:
    many = [_acme(f"SR/{i}", short_name="A", hsn_code="1") for i in range(15)]
    apply_upload(eng, T, 1, many, [], now=NOW)
    r = apply_upload(eng, T, 2, [_acme(f"SR/{i}") for i in range(15)], [], now=NOW)
    assert r.cleared == 30 and "clears 30" in r.warnings[0]


def test_the_same_sanction_written_differently_is_held_never_merged(eng) -> None:
    """Owner 2026-12-21 (linkage step 2, rule A): the key keeps letters and digits only, so f012-2025 26 would be
    F012/2025-26; written otherwise than saved, it is not saved. Spaces at the ends and case do not count."""
    apply_upload(eng, T, 1, [_acme("F012/2025-26")], [_acc("A1", "F012/2025-26")], now=NOW)
    r = apply_upload(eng, T, 2, [_acme("f012-2025 26")], [_acc("A2", "F012.2025.26")], now=NOW)
    assert (r.sanctions_added, r.sanctions_updated, r.accounts_added) == (0, 0, 0)
    assert [i["code"] for i in r.items] == ["REF_SPELLING"]
    (s,) = _all(eng, dm_sanction)
    assert s.sanction_reference_number == "F012/2025-26"  # kept as saved
    assert [a.account_number for a in _all(eng, dm_sanction_account)] == ["A1"]
    same = apply_upload(eng, T, 3, [_acme(" f012/2025-26 ")], [_acc("A3", "F012/2025-26")], now=NOW)
    assert not same.items and same.accounts_added == 1


def test_dates_survive(eng) -> None:
    s = SanctionIn("L1", PersonIn("INDIVIDUAL", {"birth_date": date(1990, 1, 2)}))
    apply_upload(eng, T, 1, [s], [], now=NOW)
    assert _all(eng, dm_sanction)[0].birth_date == date(1990, 1, 2)


# ---------------------------------------------------------------- preview (owner 2026-12-01: see before it is saved)
def _snapshot(eng) -> dict:
    return {t.name: sorted(map(tuple, _all(eng, t)), key=repr) for t in MASTER_TABLES}


def test_a_preview_saves_nothing_and_lists_the_new_records(eng) -> None:
    r = preview_upload(eng, T, 1, [_acme()], [_acc("A1"), _acc("A2")], now=NOW)
    assert all(_count(eng, t) == 0 for t in MASTER_TABLES)
    assert (r.sanctions_added, r.accounts_added, r.changes) == (1, 2, 0)
    assert r.preview == [Change("ADDED", "dm_sanction", "SR1"), Change("ADDED", "dm_sanction_account", "A1"),
                         Change("ADDED", "dm_sanction_account", "A2")]  # fmt: skip


def test_a_preview_shows_what_the_save_then_does(eng) -> None:
    apply_upload(eng, T, 1, [_acme()], [_acc()], now=NOW)
    before = _snapshot(eng)
    upload = (
        [_acme(full_name="Acme Traders Pvt", legal_constitution=" ")],
        [_acc(sanctioned_amount=Decimal("90000.00"))],
    )
    p = preview_upload(eng, T, 2, *upload, now=NOW)
    assert _snapshot(eng) == before  # nothing saved
    a = apply_upload(eng, T, 2, *upload, now=NOW)
    for f in ("sanctions_added", "sanctions_updated", "sanctions_unchanged", "accounts_added", "accounts_updated",
              "accounts_unchanged", "changes", "cleared", "clearable", "warnings", "items"):  # fmt: skip
        assert getattr(p, f) == getattr(a, f), f
    assert a.preview == []  # only a preview lists them
    assert Change("CHANGED", "dm_sanction", "SR1", "full_name", "Acme Traders", "Acme Traders Pvt") in p.preview
    assert Change("CHANGED", "dm_sanction", "SR1", "legal_constitution", "PROPRIETORSHIP", None) in p.preview
    assert Change("CHANGED", "dm_sanction_account", "A1", "sanctioned_amount", Decimal("100000.00"),
                  Decimal("90000.00")) in p.preview  # fmt: skip


def test_a_preview_shows_a_replaced_list_with_its_rows(eng) -> None:
    apply_upload(eng, T, 1, [_acme()], [], now=NOW)
    moved = SanctionIn("SR/1", PersonIn("ENTITY", {"full_name": "Acme Traders", "legal_constitution": "PROPRIETORSHIP"},
                                        phones=[{"phone_number": "9000000002"}]))  # fmt: skip
    p = preview_upload(eng, T, 2, [moved], [], now=NOW)
    lists = {c.entity: c for c in p.preview if c.kind == "LIST"}
    assert set(lists) == {"dm_sanction_phone", "dm_sanction_address", "dm_sanction_guarantor",
                          "dm_sanction_relationship", "dm_sanction_security"}  # fmt: skip
    phone = lists["dm_sanction_phone"]
    assert [x["phone_number"] for x in phone.old] == ["9000000001"]
    assert [x["phone_number"] for x in phone.new] == ["9000000002"]
    assert lists["dm_sanction_address"].new == [] and lists["dm_sanction_address"].old[0]["pin_code"] == "600001"


def test_a_preview_of_an_unchanged_upload_is_empty(eng) -> None:
    apply_upload(eng, T, 1, [_acme()], [_acc()], now=NOW)
    p = preview_upload(eng, T, 2, [_acme()], [_acc()], now=NOW)
    assert (p.preview, p.sanctions_unchanged, p.accounts_unchanged) == ([], 1, 1)


def test_a_preview_links_a_new_account_to_a_new_sanction(eng) -> None:
    p = preview_upload(eng, T, 1, [_acme()], [_acc(), _acc("A9", ref="SR/9")], now=NOW)
    assert p.accounts_added == 1 and [i["code"] for i in p.items] == ["NO_BORROWER"]


def test_rs_ss_and_gs_in_another_order_are_unchanged(eng) -> None:
    """Owner 2026-12-22: RS, SS (and GS, 2026-12-10) are order free; only values count. The rows' Excel place
    (seq, the RS-/GS- related_key) moving is no change, and the saved order stays."""
    s1, s2 = {"security_value": Decimal("55000000.00"), "security_type": "AR"}, {"security_value": Decimal("27500000.00"),
                                                                                  "security_type": "AR"}  # fmt: skip
    r1, r2 = {"related_key": "RS-SR/1-2", "full_name": "Meena"}, {"related_key": "RS-SR/1-3", "full_name": "Ravi"}
    g1, g2 = {"related_key": "GS-SR/1-2", "full_name": "Kumar"}, {"related_key": "GS-SR/1-3", "full_name": "Arun"}
    person = PersonIn("ENTITY", {"full_name": "Acme Traders"})
    apply_upload(eng, T, 1, [SanctionIn("SR/1", person, guarantors=[g1, g2], relationships=[r1, r2],
                                        securities=[s1, s2])], now=NOW)  # fmt: skip
    moved = SanctionIn("SR/1", person, securities=[s2, s1],
                       relationships=[{**r2, "related_key": "RS-SR/1-2"}, {**r1, "related_key": "RS-SR/1-3"}],
                       guarantors=[{**g2, "related_key": "GS-SR/1-2"}, {**g1, "related_key": "GS-SR/1-3"}])  # fmt: skip
    preview = preview_upload(eng, T, 2, [moved], now=NOW)
    assert (preview.sanctions_updated, preview.sanctions_unchanged, preview.preview) == (0, 1, [])
    r = apply_upload(eng, T, 2, [moved], now=NOW)
    assert (r.sanctions_updated, r.sanctions_unchanged, r.changes) == (0, 1, 0)
    assert [x.security_value for x in _all(eng, dm_sanction_security)] == [
        Decimal("55000000.00"),
        Decimal("27500000.00"),
    ]
    changed = replace(moved, securities=[s2, {**s1, "security_value": Decimal("60000000.00")}])
    r = apply_upload(eng, T, 3, [changed], now=NOW)
    assert r.sanctions_updated == 1  # a value changed: the list is replaced
    assert sorted(x.security_value for x in _all(eng, dm_sanction_security)) == [Decimal("27500000.00"),
                                                                                Decimal("60000000.00")]  # fmt: skip


# ---------------------------------------------------------------- ADR 0005 (migration 035): status and row_version
def _versions(eng) -> dict[str, tuple[str, int]]:
    return {s.sanction_ref_key: (s.status, s.row_version) for s in _all(eng, dm_sanction)}


def test_a_saved_sanction_is_approved_and_each_change_is_a_new_version(eng) -> None:
    apply_upload(eng, T, 1, [_acme(), _acme("SR/2")], [], now=NOW)
    assert _versions(eng) == {"SR1": ("APPROVED", 1), "SR2": ("APPROVED", 1)}
    apply_upload(eng, T, 2, [_acme(), _acme("SR/2")], [], now=NOW)  # the same again: no new version
    assert _versions(eng) == {"SR1": ("APPROVED", 1), "SR2": ("APPROVED", 1)}
    a = _acme()
    with_email = replace(a, borrower=replace(a.borrower, emails=[{"email": "info@acme.in"}]))  # a list only
    apply_upload(eng, T, 3, [with_email, _acme("SR/2", full_name="Acme Two")], [], now=NOW)  # a field
    assert _versions(eng) == {"SR1": ("APPROVED", 2), "SR2": ("APPROVED", 2)}
    preview_upload(eng, T, 4, [_acme(), _acme("SR/2")], [], now=NOW)  # a preview writes nothing
    assert _versions(eng) == {"SR1": ("APPROVED", 2), "SR2": ("APPROVED", 2)}


def test_one_open_change_request_per_sanction(eng) -> None:
    from sqlalchemy import insert
    from sqlalchemy.exc import IntegrityError

    from canonical.master.tables import REQUEST_PENDING, REQUEST_REJECTED, los_change_request

    los_change_request.create(eng)
    row = dict(tenant_id=T, sanction_ref_key="SR1", kind="CHANGE", changes="{}", maker="m@x", made_at=NOW)
    with eng.begin() as conn:
        conn.execute(insert(los_change_request), [{**row, "state": REQUEST_REJECTED}] * 2)  # closed ones: any number
        conn.execute(insert(los_change_request).values(**row, state=REQUEST_PENDING))
    with pytest.raises(IntegrityError), eng.begin() as conn:
        conn.execute(insert(los_change_request).values(**row, state=REQUEST_PENDING))
