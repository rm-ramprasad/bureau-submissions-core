"""NeSL Commercial snapshot (owner 2026-12-06, step 4b): the same L3 as Commercial, from the customer tables: only
sanctions marked NeSL, the NeSL procedure's accounts and details, the NeSL_Security rows (security_source
NESL_SECURITY); Commercial keeps its SS rows (security_source blank, as the views give them)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Column, Date, MetaData, Numeric, String, Table, insert, text

from canonical.master.tables import dm_sanction, dm_sanction_nesl_security, dm_sanction_security
from canonical.position import POSITION_COLUMNS, SCHEMA, VIEW
from canonical.testing import TENANT, engine  # noqa: F401  (fixture)
from sources.master import NESL_DETAIL, NESL_DETAIL_COLUMNS, compile_master

AS_OF = date(2026, 11, 30)
NOW = datetime(2026, 12, 6)
DATES = {"as_of_date", "date_opened", "date_closed", "npa_date", "sanctioned_date"}
AMOUNTS = {"current_balance", "principal_outstanding", "net_payoff_amount", "interest_due", "charges_due"}


def _kind(c: str):
    return Date() if c in DATES else Numeric(18, 2) if c in AMOUNTS else String(100)


def install(engine) -> None:  # noqa: F811
    meta = MetaData(schema=SCHEMA)
    pos = Table(VIEW, meta, *(Column(c, _kind(c)) for c in POSITION_COLUMNS))
    detail = Table(NESL_DETAIL, meta, Column("account_number", String(100)), Column("as_of_date", Date()),
                   *(Column(c, _kind(c)) for c in NESL_DETAIL_COLUMNS))  # fmt: skip
    meta.create_all(engine)

    def position(account: str, sanction: str, lms_type: str) -> dict:
        return {c: None for c in POSITION_COLUMNS} | dict(
            account_number=account, sanction_number=sanction, as_of_date=AS_OF, current_balance=Decimal("100"),
            source="VIEW", lms_type=lms_type,
        )  # fmt: skip

    with engine.begin() as conn:
        ids = {}
        for ref, key, indicator in [("234/2024-25", "234202425", " YES "), ("999/2024-25", "999202425", None)]:
            ids[key] = conn.execute(insert(dm_sanction).values(
                tenant_id=TENANT.tenant_id, sanction_reference_number=ref, sanction_ref_key=key, party_kind="ENTITY",
                full_name=f"Firm {key}", nesl_indicator=indicator, nesl_debt_subtype="Term loans",
                contact_person_name="Jeyavishnu Ram", is_active=True, first_load_id=1, last_load_id=1, updated_at=NOW,
            )).inserted_primary_key[0]  # fmt: skip
        for key, sid in ids.items():
            k = dict(sanction_id=sid, sanction_ref_key=key, load_id=1, seq=1)
            conn.execute(insert(dm_sanction_security).values(**k, security_value=Decimal("700")))
            conn.execute(insert(dm_sanction_nesl_security).values(
                **k, security_type="Accounts Receivable", security_value=Decimal("25000000"), cersai_id="C/9",
            ))  # fmt: skip
        conn.execute(insert(pos), [
            position("N1", "234202425", "NESL_COMMERCIAL"),
            position("N2", "999202425", "NESL_COMMERCIAL"),  # sanction not marked NeSL: out
            position("K1", "234202425", "COMMERCIAL"),
            position("K2", "999202425", "COMMERCIAL"),
        ])  # fmt: skip
        conn.execute(insert(detail).values(account_number="N1", as_of_date=AS_OF, product_name="Term Loan",
                                           net_payoff_amount=Decimal("123.45"), account_closed="No"))  # fmt: skip


def extract(engine, submission_type: str) -> dict[str, list]:  # noqa: F811
    """The compiled per-entity SELECTs, run as the extract runs them (NeSL stays planned until step 4e, so no
    snapshot row can be made for it yet)."""
    compiled = compile_master(engine, submission_type)
    params = {"tenant_id": TENANT.tenant_id, "as_of_date": AS_OF}
    with engine.connect() as conn:
        return {
            e: conn.execute(text(compiled.sql[e]), params).all() if e in compiled.sql else []
            for e in ("account", "security", "relationship", "cheque_dishonour")
        }


def test_nesl_takes_only_sanctions_marked_nesl_with_the_nesl_details_and_securities(engine):  # noqa: F811
    install(engine)
    got = extract(engine, "NESL_COMMERCIAL")
    [acc] = got["account"]
    assert (acc.account_number, acc.product_name, str(acc.net_payoff_amount), acc.account_closed) == (
        "N1", "Term Loan", "123.45", "No"
    )  # fmt: skip
    assert (acc.nesl_debt_subtype, acc.contact_person_name) == ("Term loans", "Jeyavishnu Ram")
    [sec] = got["security"]
    assert (sec.security_source, sec.security_type_text, Decimal(str(sec.security_value)), sec.cersai_id) == (
        "NESL_SECURITY", "Accounts Receivable", Decimal("25000000"), "C/9"
    )  # fmt: skip
    assert got["relationship"] == [] and got["cheque_dishonour"] == []


def test_commercial_keeps_its_own_accounts_and_ss_rows(engine):  # noqa: F811
    install(engine)
    got = extract(engine, "COMMERCIAL")
    assert sorted(a.account_number for a in got["account"]) == ["K1", "K2"]
    assert {a.product_name for a in got["account"]} == {None}
    assert sorted((s.security_source, Decimal(str(s.security_value))) for s in got["security"]) == [
        (None, Decimal("700")), (None, Decimal("700"))
    ]  # fmt: skip
