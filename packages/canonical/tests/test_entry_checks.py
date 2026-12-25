"""L2-3 (#215): upload rules run on one sanction entered in the LOS (canonical.master.entry_checks)."""

from __future__ import annotations

from datetime import date

from canonical.fieldmap import MappedColumn, Target
from canonical.master import entry_checks as ec
from canonical.staging.checks import Check, load_checks


def _col(column: str, table: str, field: str, pick: str | None = None) -> MappedColumn:
    return MappedColumn("GS", column, column.title(), target=Target(table, field, pick))


def _run(check: Check, after, mapped):
    return ec._run(check, "GS", "each", mapped, after, None, date(2026, 12, 25))  # type: ignore[arg-type]


def test_dates_ages_and_order_rules():
    mapped = {
        "dob": _col("dob", "guarantors", "birth_date"),
        "inv": _col("inv", "guarantors", "guarantee_invocation_date"),
    }
    rows = [{"seq": 2, "birth_date": date(2010, 1, 1), "guarantee_invocation_date": date(2000, 1, 1)},
            {"seq": 1, "birth_date": "1980-05-05", "guarantee_invocation_date": date(2027, 1, 1)}]  # fmt: skip
    after = {"sanction": {}, "lists": {"dm_sanction_guarantor": rows}}
    young = _run(Check("AGE", "min_age", ("dob",), "block", "Under age", {"years": 18}), after, mapped)
    assert [(i.row, i.severity) for i in young] == [(2, "ERROR")]  # rows in seq order
    later = _run(Check("FUT", "not_after_as_of", ("inv",), "warn", "In the future"), after, mapped)
    assert [(i.row, i.severity) for i in later] == [(1, "WARN")]
    before = _run(Check("ORD", "not_before", ("inv",), "block", "Too early", {"other": "dob"}), after, mapped)
    assert [i.row for i in before] == [2]


def test_a_picked_list_row_is_a_field_of_the_sanction():
    target = Target("identifiers", "id_number", "PAN")
    after = {"sanction": {}, "lists": {"dm_sanction_identifier": [
        {"holder_seq": 1, "seq": 1, "id_type": "PAN", "id_number": "OTHER"},  # a co-holder's, not the borrower's
        {"holder_seq": 0, "seq": 2, "id_type": "CIN", "id_number": "U1"},
        {"holder_seq": 0, "seq": 3, "id_type": "PAN", "id_number": "AAAAA9999A"}]}}  # fmt: skip
    assert ec._rows(after, target, "one") == [(None, after["lists"]["dm_sanction_identifier"][2])]
    assert ec._rows({"sanction": {}, "lists": {}}, target, "one") == [(None, {})]
    assert ec._rows(after, Target("nowhere", "x"), "each") == []


def test_every_commercial_rule_is_run_or_named_as_not_run():
    checks = load_checks("COMMERCIAL")
    assert checks is not None
    kinds = {c.check for b in checks.sheets for c in b.checks}
    assert kinds <= ec.RUN | ec.NOT_RUN and not ec.RUN & ec.NOT_RUN
