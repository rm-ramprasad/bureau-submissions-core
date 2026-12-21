"""The field map is what the real upload views do (owner 2026-12-21, linkage step 3; marked `db`, CI job "Database").

One workbook per type with every kept column filled with its own value (a real label for a label column, a real bureau
code for a code column, a valid date / amount / number) goes through the T-SQL views into the customer tables; then
every kept column must be found where types/<type>/fieldmap.yaml says, with the value canonical.fieldmap.value gives.
A view that drops a column, swaps two, or keeps one in another place fails here, by column.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import pytest
from sqlalchemy import Engine, and_, select
from src_helpers import workbook

from canonical.db import make_engine
from canonical.fieldmap import Codes, MappedColumn, SheetMap, Target, load_fieldmap, same, value
from canonical.master.apply import apply_upload
from canonical.master.tables import HOLDER_LISTS, SANCTION_LISTS, dm_sanction, dm_sanction_account
from canonical.testing import TENANT
from canonical.testing_db import prepare_mssql
from sources.excel import load_workbook
from sources.master_load import master_inputs

pytestmark = pytest.mark.db

LISTS = {**HOLDER_LISTS, **SANCTION_LISTS}


@pytest.fixture(scope="module")
def db() -> Iterator[Engine]:
    url = os.environ.get("BSC_MSSQL_URL")
    if not url:
        pytest.skip("BSC_MSSQL_URL not set")
    engine = make_engine(url)
    prepare_mssql(engine)
    yield engine
    engine.dispose()


def _sample(c: MappedColumn, n: int, codes: Codes) -> str:
    """A value for column c that the views keep (n makes it unique in its sheet)."""
    if c.how in ("label", "code"):
        table = codes.labels if c.how == "label" else codes.codes
        return (
            next(k for (lst, k) in sorted(table) if lst == c.arg).title()
            if c.how == "label"
            else next(k for (lst, k) in sorted(table) if lst == c.arg)
        )
    if "email" in c.column:
        return f"m{n}@example.in"  # Commercial keeps only what looks like an e-mail address
    return {"date": "15032021", "amount": "1234.56", "int": "7", "percent": "12.5"}.get(str(c.how), f"{n:02d}")


def _row(s: SheetMap, key: str, codes: Codes, start: int) -> dict[str, str]:
    row = {s.key.column: key}
    for n, c in enumerate(s.columns, start=start):
        if c.target is not None:
            row[c.column] = _sample(c, n, codes)
        elif c.skip and any(k.arg == c.column for k in s.kept):  # a partner (area code, entity name)
            row[c.column] = f"P{n}"
    return row


def _stored(conn, sanction_id: int, t: Target, account: str | None) -> Any:
    if t.table in ("sanction", "person"):
        return conn.execute(select(dm_sanction.c[t.column]).where(dm_sanction.c.sanction_id == sanction_id)).scalar()
    if t.table == "account":
        a = dm_sanction_account
        return conn.execute(select(a.c[t.column]).where(a.c.account_number == account)).scalar()
    table = LISTS[t.table]
    where = [table.c.sanction_id == sanction_id]
    if t.pick and t.pick.isdigit():  # the sheet's slot: emails[1], addresses[2]
        where.append(table.c.priority == int(t.pick))
    elif t.pick:  # the row's type: identifiers[PAN], phones[MOBILE]
        where.append(table.c["id_type" if t.table == "identifiers" else "phone_type"] == t.pick)
    if "holder_seq" in table.c:
        where.append(table.c.holder_seq == 0)
    return conn.execute(select(table.c[t.column]).where(and_(*where))).scalar()


def _check(db: Engine, kind: str, sheets: dict[str, list[dict]], ref: str, account: str | None = None) -> None:
    fmap = load_fieldmap(kind)
    assert fmap is not None
    result = load_workbook(db, kind, workbook(kind, sheets), tenant_id=TENANT.tenant_id, file_name="map.xlsx",
                           loaded_by="ci", clock=lambda: datetime(2026, 12, 21))  # fmt: skip
    assert result.status == "LOADED", result.issues
    sanctions, accounts = master_inputs(db, kind, result.load_id)
    apply_upload(db, TENANT.tenant_id, result.load_id, sanctions, accounts)
    with db.connect() as conn:
        codes = Codes.load(conn, kind)
        sid = conn.execute(select(dm_sanction.c.sanction_id).where(
            dm_sanction.c.tenant_id == TENANT.tenant_id, dm_sanction.c.sanction_reference_number == ref)).scalar_one()  # fmt: skip
        wrong = []
        for s in fmap.sheets:
            row = sheets[s.sheet][0]
            for c in s.kept:
                assert c.target is not None
                want, got = value(c, row, codes), _stored(conn, sid, c.target, account)
                if not same(want, got):
                    wrong.append(f"{s.sheet} {c.header!r} -> {c.target}: expected {want!r}, stored {got!r}")
    assert not wrong, "\n".join(wrong)


def test_every_commercial_column_is_kept_where_the_map_says(db: Engine) -> None:
    fmap = load_fieldmap("COMMERCIAL")
    assert fmap is not None
    with db.connect() as conn:
        codes = Codes.load(conn, "COMMERCIAL")
    ref = "FM/2026-27"
    sheets = {s.sheet: [_row(s, ref, codes, start=10)] for s in fmap.sheets}  # two digits: fits every column
    sheets["BS"][0]["pan"] = "ABCDE1234F"  # the borrower's PAN (a format the checks accept)
    _check(db, "COMMERCIAL", sheets, ref)


def test_every_consumer_column_is_kept_where_the_map_says(db: Engine) -> None:
    fmap = load_fieldmap("CONSUMER")
    assert fmap is not None
    with db.connect() as conn:
        codes = Codes.load(conn, "CONSUMER")
    account = "FM000000000001"
    row = _row(fmap.sheet("Consumer"), account, codes, start=10)
    _check(db, "CONSUMER", {"Consumer": [row]}, account, account)
