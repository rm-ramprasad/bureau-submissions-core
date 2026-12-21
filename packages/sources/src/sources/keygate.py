"""Key gate (owner 2026-12-21, linkage step 2): a problem with a row's key holds back only that sanction (Consumer:
that account), never the whole upload, and says what to fix. The loader (sources.excel) records the problems as HOLD
issues on the rows; this module turns them into the sanctions not to save and the "not saved" items the upload's
details page lists.

- KEY_NOT_TEXT: the key was typed as a number. Excel drops leading zeros (000112000186 -> 112000186), so the sanction
  written with its zeros on other sheets is held too (same digits after leading zeros).
- REF_SPELLING: one reference written two ways; every spelling of it is held.
- KEY_TOO_LONG: the row was not loaded (a cut reference could be another sanction's); listed only.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Engine, select

from canonical.master.apply import AccountIn, SanctionIn, ref_key
from canonical.staging.spec import load_spec
from canonical.staging.tables import input_issue, staging_tables


@dataclass
class Held:
    keys: set[str] = field(default_factory=set)  # reference keys held
    digits: set[str] = field(default_factory=set)  # KEY_NOT_TEXT: digits after leading zeros
    items: list[dict[str, Any]] = field(default_factory=list)  # one per HOLD issue (input_save_item)

    def holds(self, reference: str) -> bool:
        key = ref_key(reference)
        return key in self.keys or (bool(self.digits) and key.lstrip("0") in self.digits)


def held(engine: Engine, submission_type: str, load_id: int) -> Held:
    """What this upload's HOLD issues hold back."""
    spec = load_spec(submission_type)
    tables = staging_tables(spec)
    keys = {s.sheet: s.key for s in spec.sheets}
    consumer = str(submission_type).upper() == "CONSUMER"
    out = Held()
    i = input_issue.c
    with engine.connect() as conn:
        issues = conn.execute(select(i.code, i.sheet, i.source_row, i.message)
                              .where(i.load_id == load_id, i.severity == "HOLD").order_by(i.issue_id)).all()  # fmt: skip
        for code, sheet, row, message in issues:
            key = None
            if sheet in tables and row is not None:
                t = tables[sheet]
                key = conn.execute(select(t.c[keys[sheet]]).where(t.c.load_id == load_id, t.c.source_row == row)
                                   ).scalar_one_or_none()  # fmt: skip
            if key is not None:
                out.keys.add(ref_key(key))
                if code == "KEY_NOT_TEXT":
                    out.digits.add(ref_key(key).lstrip("0"))
            item = {"code": code, "message": f"Not saved: {message}"}
            item["account_number" if consumer else "sanction_reference_number"] = key
            out.items.append(item)
    return out


def hold_back(
    gate: Held, sanctions: Sequence[SanctionIn], accounts: Sequence[AccountIn]
) -> tuple[list[SanctionIn], list[AccountIn]]:
    """The sanctions and accounts to save: the held ones left out."""
    return (
        [s for s in sanctions if not gate.holds(s.sanction_reference_number)],
        [a for a in accounts if not gate.holds(a.sanction_reference_number)],
    )
