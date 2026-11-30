"""The migrations and source views on real databases (CI job "Database: views and migrations"; marked `db`).

- SQL Server (stands in for Azure SQL): the baseline as the administrator runs it, then 002-006 through the runner,
  then the T-SQL views. Every view must compile and run, and every column the app tables define must exist in the
  migrated schema with a compatible type (the migrations and the SQLAlchemy tables must not drift apart).

The client's LMS views (schema `wip`, e.g. wip.VwConsumerSubmissionAccountSegment on rarfincare) are stand-in tables
with the columns the views read (canonical.testing_db).

    BSC_MSSQL_URL=mssql+pyodbc://sa:...@localhost:1433/bsc?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes
    uv run pytest -m db
"""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, inspect, text

import canonical.master.tables
import canonical.position
import canonical.staging.loads
import canonical.staging.tables  # noqa: F401  (registers all app tables)
from canonical.db import SCHEMA, make_engine, metadata, schema_name
from canonical.migrate import AZURE_MIGRATIONS, apply_migrations, apply_views, pending_migrations
from canonical.testing_db import prepare_mssql, schema_drift

pytestmark = pytest.mark.db

TABLES_NOT_IN_MIGRATIONS: set[str] = {
    # MFI's upload tables: the tests load MFI from types/aws (conftest.py), but it is not in the Azure product and
    # migration 027 drops them (owner 2026-11-29)
    "stg_mfi_loan",
    "stg_mfi_group",
}  # app tables a migration has not created (yet)


def _engine(var: str) -> Engine:
    url = os.environ.get(var)
    if not url:
        pytest.skip(f"{var} not set")
    return make_engine(url)


def _views(engine: Engine) -> list[str]:
    return sorted(v for v in inspect(engine).get_view_names(schema=schema_name(engine)) if v.startswith("vw_"))


@pytest.fixture(scope="module")
def mssql_migrated() -> Iterator[Engine]:
    engine = _engine("BSC_MSSQL_URL")
    prepare_mssql(engine)
    yield engine
    engine.dispose()


def test_mssql_migrations_all_applied(mssql_migrated: Engine) -> None:
    assert pending_migrations(mssql_migrated) == []
    with mssql_migrated.connect() as conn:
        versions = conn.execute(text(f"SELECT version FROM {SCHEMA}.schema_migration ORDER BY version")).scalars()
        assert list(versions) == [p.stem for p in sorted(AZURE_MIGRATIONS.glob("*.sql"))]
    assert apply_migrations(mssql_migrated) == []


def test_mssql_views_run_and_can_be_applied_again(mssql_migrated: Engine) -> None:
    views = _views(mssql_migrated)
    assert {"vw_consumer_account", "vw_consumer_party", "vw_commercial_account", "vw_ref_label"} <= set(views)
    with mssql_migrated.connect() as conn:
        for v in views:
            conn.execute(text(f"SELECT TOP 1 * FROM {SCHEMA}.{v}")).all()
    apply_views(mssql_migrated)  # CREATE OR ALTER: safe to run again


def test_mssql_labels_sql_runs_to_the_end(mssql_migrated: Engine) -> None:
    """labels.sql is hundreds of UPDATEs in one batch: every one must apply, the last ones included."""
    with mssql_migrated.connect() as conn:
        missing = conn.execute(
            text(
                f"SELECT COUNT(*) FROM {SCHEMA}.ref_code_translation WHERE label IS NULL AND submission_type = 'CONSUMER' AND code_list IN "
                "('gender', 'ownership_indicator')"
            )
        ).scalar_one()
    assert missing == 0


def test_mssql_schema_matches_the_app_tables(mssql_migrated: Engine) -> None:
    problems = schema_drift(mssql_migrated, metadata.sorted_tables, TABLES_NOT_IN_MIGRATIONS)
    assert not problems, "\n".join(problems)


def test_mssql_row_counts_still_work_after_the_views(mssql_migrated: Engine) -> None:
    """run_batch turns NOCOUNT off again: the app relies on UPDATE row counts on reused connections."""
    apply_views(mssql_migrated)
    with mssql_migrated.begin() as conn:
        changed = conn.execute(text(f"UPDATE {SCHEMA}.tenant SET display_name = display_name WHERE 1 = 0")).rowcount
    assert changed == 0


def test_mssql_master_apply_is_stable(mssql_migrated: Engine) -> None:
    """Applying the same upload twice on SQL Server logs no change (types read back compare equal)."""
    from datetime import date
    from decimal import Decimal

    from canonical.master.apply import AccountIn, PersonIn, SanctionIn, apply_upload

    sanction = SanctionIn(
        "DBT/SR-1",
        PersonIn("ENTITY", {"full_name": "Test Ünicode", "incorporation_date": date(1990, 1, 2),
                            "sales_amount": Decimal("50000.5")}, phones=[{"phone_number": "9000000001"}]),
        relationships=[{"related_key": "RS-1", "control_percentage": Decimal("100")}],
        securities=[{"security_value": Decimal("1.5")}, {"security_value": Decimal("2")}],
    )  # fmt: skip
    accounts = [AccountIn("DBT-L1", "DBT/SR-1", {"rate_of_interest": Decimal("12.25"), "repayment_tenure": 36}),
                AccountIn("DBT-L2", "DBT/SR-1")]  # fmt: skip
    first = apply_upload(mssql_migrated, "dbtest", 1, [sanction], accounts)
    again = apply_upload(mssql_migrated, "dbtest", 2, [sanction], accounts)
    assert (first.sanctions_added, first.accounts_added) == (1, 2)
    assert (again.sanctions_unchanged, again.accounts_unchanged, again.changes) == (1, 2, 0)


def _position_data(engine: Engine) -> None:
    """One consumer and one commercial LMS row, and two uploads of the same account and date (the newer wins)."""
    from datetime import datetime

    from sqlalchemy import insert

    from canonical.position import stg_lms_position
    from canonical.staging.tables import input_load
    from canonical.testing_db import lms_column as q
    from canonical.testing_db import mirror_lms

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM wip.VwConsumerSubmissionAccountSegment"))
        conn.execute(text("DELETE FROM wip.VwCommercialSubmissionCR"))
        conn.execute(
            text(
                "INSERT INTO wip.VwConsumerSubmissionAccountSegment (AccountNumber, TransactionDate, "
                "TL_CurrentBalance, TL_AmtOverdue, TL_NoofDaysPastDue, TL_CreditFacilityStatus, TL_DateClosed) "
                "VALUES ('POS-C1', '2026-10-31', 1000, 20, 15, NULL, '31102026')"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO wip.VwCommercialSubmissionCR (AccountNumber, transactiondate, {q(engine, 'Current Balance')}, "
                f"RBIODDays, IsAccountClosed, AcClosedDate, {q(engine, 'Overdue Bucket 01 ( 1 – 30 days)')}, "
                f"{q(engine, 'Account Status')}) "
                "VALUES ('POS-K1', '2026-10-31', 5000.00, 0, 'Yes', '2026-10-30', 7.00, '01')"
            )
        )
        loads = []
        for i in range(2):
            loads.append(
                conn.execute(
                    insert(input_load).values(
                        tenant_id="nbfc_001",
                        submission_type="LMS",
                        file_name=f"lms{i}.xlsx",
                        sha256="0" * 64,
                        status="LOADED",
                        loaded_by="test",
                        loaded_at=datetime(2026, 11, 1, i),
                    )
                ).inserted_primary_key[0]
            )
        for load, balance in zip(loads, ("100", "1234.50"), strict=True):
            conn.execute(
                insert(stg_lms_position).values(
                    load_id=load,
                    source_row=2,
                    account_number="POS-U1",
                    position_date="31102026",
                    current_balance=balance,
                    days_past_due="3",
                )
            )
    mirror_lms(engine)  # the stand-in LMS rows, as fetched from the procedures


def test_account_position_view_keeps_the_contract(mssql_migrated: Engine) -> None:
    from datetime import date
    from decimal import Decimal

    from canonical.position import check_view, read_positions

    engine = mssql_migrated
    _position_data(engine)
    assert check_view(engine) == []
    rows = {r["account_number"]: r for r in read_positions(engine, date(2026, 10, 31))}
    assert sorted(rows) == ["POS-C1", "POS-K1", "POS-U1"]
    c, k, u = rows["POS-C1"], rows["POS-K1"], rows["POS-U1"]
    assert (c["current_balance"], c["days_past_due"], c["date_closed"], c["source"]) == (
        Decimal("1000.00"),
        15,
        date(2026, 10, 31),
        "VIEW",
    )
    assert (k["current_balance"], k["overdue_bucket_1"], k["date_closed"], k["credit_facility_status"]) == (
        Decimal("5000.00"),
        Decimal("7.00"),
        date(2026, 10, 30),
        None,
    )
    assert (u["current_balance"], u["days_past_due"], u["source"], u["sanction_number"]) == (
        Decimal("1234.50"),
        3,
        "UPLOAD",
        "",
    )
    assert u["source_load_id"] == max(r["source_load_id"] or 0 for r in rows.values())
    assert [r["account_number"] for r in read_positions(engine, date(2026, 10, 31), ["POS-U1"])] == ["POS-U1"]
    assert read_positions(engine, date(2026, 9, 30)) == []


def test_the_lms_procedures_feed_the_position_view(mssql_migrated: Engine) -> None:
    """fetch_cr runs the (stand-in) procedures with the three dates and saves their rows where the views read them."""
    from datetime import date

    from sqlalchemy import select

    from canonical.lms_cr import fetch_cr, lms_cr_consumer
    from canonical.position import read_positions

    engine = mssql_migrated
    _position_data(engine)
    with engine.begin() as conn:  # nothing fetched yet
        conn.execute(text("DELETE FROM automn.lms_cr_consumer"))
        conn.execute(text("DELETE FROM automn.lms_cr_commercial"))
    assert sorted(r["account_number"] for r in read_positions(engine, date(2026, 10, 31))) == ["POS-U1"]
    for kind in ("CONSUMER", "COMMERCIAL"):
        result = fetch_cr(engine, engine, kind, date(2026, 10, 31), by="ci")
        assert result is not None and (result.rows, result.previous_date) == (1, date(2026, 9, 30))
    rows = {r["account_number"]: r for r in read_positions(engine, date(2026, 10, 31))}
    assert sorted(rows) == ["POS-C1", "POS-K1", "POS-U1"]
    assert str(rows["POS-C1"]["current_balance"]) == "1000.00"
    with engine.connect() as conn:
        reasons = conn.execute(select(lms_cr_consumer.c.SelectionReason)).scalars().all()
    assert reasons == (["stand-in"] if engine.dialect.name == "mssql" else [None])


def test_the_ssms_scripts_run_once_all_or_nothing_and_record_themselves(mssql_migrated: Engine, tmp_path) -> None:
    """The release's migrations.zip files (canonical.migrate.ssms_script) as the owner runs them in SSMS: one batch."""
    from canonical.migrate import run_batch, ssms_script

    def run(path) -> Exception | None:
        try:
            # autocommit, as SSMS runs a script: the script's own BEGIN/COMMIT is the only transaction
            with mssql_migrated.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                run_batch(conn, ssms_script(path))
        except Exception as exc:
            return exc
        return None

    def recorded(version: str) -> bool:
        with mssql_migrated.connect() as conn:
            sql = text("SELECT COUNT(*) FROM automn.schema_migration WHERE version = :v")
            return conn.execute(sql, {"v": version}).scalar() == 1

    def exists(table: str) -> bool:
        with mssql_migrated.connect() as conn:
            return conn.execute(text(f"SELECT OBJECT_ID('automn.{table}')")).scalar() is not None

    latest = sorted(AZURE_MIGRATIONS.glob("*.sql"))[-1]
    assert "already applied" in str(run(latest))  # applied by the fixture: stops, changes nothing

    good = tmp_path / "998_ssms_probe.sql"
    good.write_text("CREATE TABLE automn.t_ssms_probe (id INT NOT NULL);\n", encoding="utf-8")
    assert run(good) is None
    assert exists("t_ssms_probe") and recorded("998_ssms_probe")
    assert "already applied" in str(run(good))

    bad = tmp_path / "999_ssms_fails.sql"
    bad.write_text("CREATE TABLE automn.t_ssms_half (id INT);\nSELECT 1 / 0;\n", encoding="utf-8")
    assert run(bad) is not None
    assert not exists("t_ssms_half") and not recorded("999_ssms_fails")  # all or nothing

    with mssql_migrated.begin() as conn:  # leave the database as the other tests expect it
        conn.execute(text("DROP TABLE automn.t_ssms_probe"))
        conn.execute(text("DELETE FROM automn.schema_migration WHERE version = '998_ssms_probe'"))
