"""What each account of a request should carry, read from the customer tables (the upload) and the LMS position: the
account's sanction (position sanction_number = dm_sanction.sanction_ref_key), its borrower, related parties,
guarantors and securities (owner 2026-12-10, "1b": every segment ties to the account by the sanction number). The
written file is checked against this (bureau_core.formats.delimited.linkage), not against the snapshot it was
rendered from."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from sqlalchemy import Engine, and_, select, true

from bureau_core.formats.delimited.linkage import Expected, money, person
from canonical.master.tables import (
    dm_sanction,
    dm_sanction_guarantor,
    dm_sanction_identifier,
    dm_sanction_relationship,
    dm_sanction_security,
)
from sources.master import SELECTION, position


def expected_rows(engine: Engine, tenant_id: str, submission_type: str, as_of: Any) -> dict[str, Expected]:
    """account number -> its sanction as uploaded, for the LMS's accounts of `submission_type` on `as_of`."""
    selection = SELECTION[str(submission_type).upper()]
    s, p, i = dm_sanction, position, dm_sanction_identifier
    accounts = (
        select(p.c.account_number, s.c.sanction_id, s.c.sanction_reference_number, s.c.full_name, i.c.id_number)
        .select_from(
            p.join(s, and_(s.c.sanction_ref_key == p.c.sanction_number, s.c.tenant_id == tenant_id,
                           s.c.is_active == true(), s.c.party_kind == selection.borrower_kind))
            .outerjoin(i, and_(i.c.sanction_id == s.c.sanction_id, i.c.holder_seq == 0, i.c.id_type == "PAN"))
        )
        .where(p.c.as_of_date == as_of, p.c.lms_type == str(submission_type).upper())
    )  # fmt: skip
    out: dict[str, Expected] = {}
    by_sanction: dict[int, list[Expected]] = defaultdict(list)
    with engine.connect() as conn:
        for account, sanction_id, ref, name, pan in conn.execute(accounts):
            if str(account) in out:
                continue
            exp = Expected(str(ref), person(pan, name))
            out[str(account)] = exp
            by_sanction[sanction_id].append(exp)
        ids = list(by_sanction)
        if not ids:
            return out
        for table, attr in ((dm_sanction_relationship, "relationships"), (dm_sanction_guarantor, "guarantors")):
            for sanction_id, pan, name in conn.execute(
                select(table.c.sanction_id, table.c.pan, table.c.full_name).where(table.c.sanction_id.in_(ids))
            ):
                for exp in by_sanction[sanction_id]:
                    getattr(exp, attr).append(person(pan, name))
        ss = dm_sanction_security
        for sanction_id, value in conn.execute(
            select(ss.c.sanction_id, ss.c.security_value).where(
                ss.c.sanction_id.in_(ids), ss.c.security_value.isnot(None)
            )
        ):
            for exp in by_sanction[sanction_id]:
                exp.securities.append(money(value))
    return out
