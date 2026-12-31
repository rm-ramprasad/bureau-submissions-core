"""Fix requests (#253, owner 2026-12-31): a Submissions user asks Credit to fix a sanction ("Ask Credit to fix").

A request says what is wrong (a note, and the field if known). It stays OPEN until a credit checker approves a change
to that sanction (closed with that change request's number) or someone closes it by hand with a note. Nothing in the
sanction changes here: Credit makes the fix through the LOS change requests (maker, then checker). Migration 042.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, Column, DateTime, Engine, ForeignKey, Index, Integer, Table, Unicode, select, update

import canonical.master.tables  # noqa: F401  (dm_sanction, for the foreign key)
from canonical.db import metadata, utcnow

OPEN, CLOSED = "OPEN", "CLOSED"
_PK = BigInteger().with_variant(Integer(), "sqlite")

sanction_fix_request = Table(
    "sanction_fix_request",
    metadata,
    Column("fix_request_id", _PK, primary_key=True, autoincrement=True),
    Column("tenant_id", Unicode(30), nullable=False),
    Column("sanction_id", _PK, ForeignKey("automn.dm_sanction.sanction_id"), nullable=False),
    Column("field", Unicode(100)),
    Column("note", Unicode(1000), nullable=False),
    Column("state", Unicode(10), nullable=False),
    Column("raised_by", Unicode(100), nullable=False),
    Column("raised_at", DateTime, nullable=False),
    Column("closed_by", Unicode(100)),
    Column("closed_at", DateTime),
    Column("close_note", Unicode(500)),
    Column("change_request_id", BigInteger),  # the approved LOS change that closed it
    Index("ix_sanction_fix_request_sanction", "sanction_id", "state"),
)

COLUMNS = [c.name for c in sanction_fix_request.columns]


class FixError(ValueError):
    """Shown to the user."""


def raise_request(engine: Engine, tenant_id: str, sanction_id: int, note: str | None, field: str | None, by: str,
                  clock: Callable[[], datetime] = utcnow) -> int:  # fmt: skip
    note, field = (note or "").strip(), (field or "").strip() or None
    if not note:
        raise FixError("Say what is wrong (the note goes to the Credit team).")
    with engine.begin() as conn:
        return int(conn.execute(sanction_fix_request.insert().values(
            tenant_id=tenant_id, sanction_id=sanction_id, field=field and field[:100], note=note[:1000], state=OPEN,
            raised_by=by[:100], raised_at=clock())).inserted_primary_key[0])  # type: ignore[index]  # fmt: skip


def listed(engine: Engine, tenant_id: str, sanction_id: int | None = None, state: str | None = None,
           limit: int = 200) -> list[dict[str, Any]]:  # fmt: skip
    """Newest first; one sanction's or all, open or every state."""
    f = sanction_fix_request.c
    q = select(sanction_fix_request).where(f.tenant_id == tenant_id)
    if sanction_id is not None:
        q = q.where(f.sanction_id == sanction_id)
    if state:
        q = q.where(f.state == state)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(q.order_by(f.fix_request_id.desc()).limit(limit)).mappings()]


def close(engine: Engine, tenant_id: str, fix_request_id: int, by: str, note: str | None,
          clock: Callable[[], datetime] = utcnow) -> dict[str, Any]:  # fmt: skip
    """Close one open request by hand (fixed another way, or not needed); returns it."""
    note = (note or "").strip()
    if not note:
        raise FixError("Say why it is closed.")
    f = sanction_fix_request.c
    with engine.begin() as conn:
        row = conn.execute(select(sanction_fix_request).where(
            f.fix_request_id == fix_request_id, f.tenant_id == tenant_id)).mappings().one_or_none()  # fmt: skip
        if row is None:
            raise FixError(f"No fix request {fix_request_id}")
        if row["state"] != OPEN:
            raise FixError(f"Fix request {fix_request_id} is closed already")
        conn.execute(update(sanction_fix_request).where(f.fix_request_id == fix_request_id).values(
            state=CLOSED, closed_by=by[:100], closed_at=clock(), close_note=note[:500]))  # fmt: skip
    return dict(row)


def close_for_change(engine: Engine, tenant_id: str, sanction_id: int, change_request_id: int, by: str,
                     clock: Callable[[], datetime] = utcnow) -> int:  # fmt: skip
    """An approved LOS change to the sanction closes its open fix requests; returns how many."""
    f = sanction_fix_request.c
    with engine.begin() as conn:
        return conn.execute(update(sanction_fix_request).where(
            f.tenant_id == tenant_id, f.sanction_id == sanction_id, f.state == OPEN).values(
            state=CLOSED, closed_by=by[:100], closed_at=clock(), change_request_id=change_request_id,
            close_note=f"Fixed by LOS change {change_request_id}")).rowcount  # fmt: skip
