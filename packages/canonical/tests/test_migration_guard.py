"""ADR 0005 shared-database rules (canonical.migration_guard)."""

import pytest

from canonical.migration_guard import BASELINE, accepted, check_migrations, check_statement

EXISTING = {"dm_sanction", "c_account"}


def rules(sql: str) -> list[str]:
    return [v.rule for v in check_statement(sql, EXISTING, "035_x")]


def test_the_repository_migrations_keep_the_rules():
    """Fails the build when a new migration breaks a rule, unless the owner listed it in guard_exceptions.txt."""
    found = {str(v) for v in check_migrations()}
    ok = accepted()
    assert not found - ok, "Shared-database rules (ADR 0005) broken:\n" + "\n".join(sorted(found - ok))
    assert not ok - found, f"guard_exceptions.txt lists exceptions no migration has: {sorted(ok - found)}"


def test_exceptions_are_read_with_their_comments(tmp_path):
    (tmp_path / "guard_exceptions.txt").write_text("# header\n\n035_x: t: rule  # why, owner\n", "utf-8")
    assert accepted(tmp_path) == {"035_x: t: rule"}
    assert accepted(tmp_path / "none") == set()


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE TABLE automn.dm_sanction_terms (sanction_id BIGINT NOT NULL, x INT NULL)",
        "ALTER TABLE automn.dm_sanction ADD status NVARCHAR(20) NOT NULL DEFAULT 'APPROVED'",
        "ALTER TABLE automn.dm_sanction ADD contact_person_designation NVARCHAR(100) NULL, rate DECIMAL(5, 2) NULL",
        "ALTER TABLE automn.dm_sanction ADD CONSTRAINT uq_x UNIQUE (sanction_ref_key)",
        "ALTER TABLE automn.dm_sanction DROP CONSTRAINT ck_x",
        "CREATE INDEX ix_x ON automn.dm_sanction (status)",
        "DROP TABLE automn.dm_new_this_pr",  # not created by an earlier migration
        "ALTER TABLE automn.dm_new_this_pr DROP COLUMN y",
    ],
)
def test_adding_is_allowed(sql):
    assert rules(sql) == []


@pytest.mark.parametrize(
    "sql, rule",
    [
        ("DROP TABLE automn.dm_sanction", "an existing table may not be dropped"),
        ("DROP TABLE IF EXISTS [automn].[c_account]", "an existing table may not be dropped"),
        ("ALTER TABLE automn.dm_sanction DROP COLUMN full_name", "an existing column may not be dropped"),
        ("ALTER TABLE automn.dm_sanction ALTER COLUMN full_name NVARCHAR(50) NULL", "only widening is allowed"),
        ("EXEC sp_rename 'automn.dm_sanction.full_name', 'name', 'COLUMN'", "renames are not allowed"),
        ("DROP VIEW automn.vw_pos_account_position", "may not be dropped"),
        ("ALTER TABLE automn.dm_sanction ADD a INT NULL, status NVARCHAR(20) NOT NULL", "status must allow NULL"),
    ],
)
def test_taking_away_or_changing_is_refused(sql, rule):
    (found,) = rules(sql)
    assert rule in found


def test_only_migrations_after_the_baseline_are_checked(tmp_path):
    (tmp_path / "001_a.sql").write_text("CREATE TABLE automn.t (a INT NULL);\n", "utf-8")
    (tmp_path / f"{BASELINE:03d}_b.sql").write_text("ALTER TABLE automn.t DROP COLUMN a;\n", "utf-8")  # frozen
    (tmp_path / f"{BASELINE + 1:03d}_c.sql").write_text(
        "-- a comment\nCREATE TABLE automn.u (a INT NULL);\nALTER TABLE automn.u DROP COLUMN a;\nDROP TABLE automn.t;\n",
        "utf-8",
    )
    (tmp_path / f"{BASELINE + 2:03d}_d.sql").write_text("DROP TABLE automn.u;\n", "utf-8")  # u is now existing
    assert [str(v) for v in check_migrations(tmp_path)] == [
        f"{BASELINE + 1:03d}_c: t: an existing table may not be dropped",
        f"{BASELINE + 2:03d}_d: u: an existing table may not be dropped",
    ]
