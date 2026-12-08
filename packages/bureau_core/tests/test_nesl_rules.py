"""NeSL Commercial step 4c (owner 2026-12-06): the basic NeSL rule pack (types/nesl_commercial/rules.yaml) run by the
shared validation engine. NeSL stays planned until step 4e, so its pack is loaded with its folder's definition, as
MFI's was before it went live. A clean loan passes; each rule is shown firing on one change."""

import copy
from datetime import date
from decimal import Decimal

import pytest

from bureau_core.canonical import canonical_model
from bureau_core.contract import CanonicalBatch
from bureau_core.enums import SubmissionType
from bureau_core.types import TypeDefinition, check_files, descriptors
from bureau_core.validation.engine import run_validation
from bureau_core.validation.rules import load_pack_file
from bureau_core.validation.validate import SNAPSHOT_ID, load_database, packaged_reference, read_result

AS_OF = date(2026, 11, 30)
TYPE = "NESL_COMMERCIAL"


@pytest.fixture(scope="module")
def nesl():
    folder = descriptors()[TYPE][1]
    name, translations, groups, required = check_files(folder)
    tdef = TypeDefinition(SubmissionType.COMMERCIAL, folder, translations, groups, required)  # planned: no enum member
    pack = load_pack_file(folder / "rules.yaml", tdef)
    reference = packaged_reference()
    labels = {("nesl_debt_subtype", "TLON"): "Term loans", ("nesl_security_type", "ACRL"): "Accounts Receivable"}
    rows = [{"label": None, **r} for r in reference["ref_code_translation"] if r["submission_type"] != TYPE]
    for (code_list, code), output in translations_of(translations).items():
        rows.append(
            dict(
                submission_type=TYPE,
                code_list=code_list,
                code=code,
                output_code=output,
                is_active=True,
                label=labels.get((code_list, output)),
            )
        )
    reference["ref_code_translation"] = rows
    return name, pack, reference


def translations_of(translations) -> dict[tuple[str, str], str]:
    return {(cl, code): t.output_code for cl, values in translations.items() for code, t in values.items()}


def batch() -> dict:
    return {
        "party": [dict(row_id=1, party_key="S1", full_name="Orange Retail", legal_constitution="PRIVATE_LIMITED")],
        "party_identifier": [dict(row_id=1, party_key="S1", id_type="PAN", id_number="AADCA1219K")],
        "party_address": [
            dict(
                row_id=1,
                party_key="S1",
                address_category="REGISTERED_OFFICE",
                address_line_1="1 Mount Road",
                pin_code="600002",
            )
        ],
        "account": [
            dict(
                row_id=1,
                account_key="L1",
                account_number="L1",
                nesl_debt_subtype=" term LOANS ",
                current_balance=Decimal("100"),
            )
        ],
        "account_holder": [dict(row_id=1, account_key="L1", party_key="S1")],
        "security": [
            dict(
                row_id=1,
                account_key="L1",
                security_source="NESL_SECURITY",
                security_type_text="Accounts Receivable",
                security_value=Decimal("25000000"),
            )
        ],
    }


def run(nesl, entities: dict) -> tuple[set[str], dict]:
    _name, pack, reference = nesl
    model = canonical_model()
    full = {
        e: [{"row_id": r["row_id"], **{c.name: r.get(c.name) for c in model.entities[e].columns}} for r in rows]
        for e, rows in entities.items()
    }
    engine = load_database(CanonicalBatch("COMMERCIAL", AS_OF, "1.2", full), reference)
    try:
        with engine.begin() as conn:
            run_validation(conn, SNAPSHOT_ID, AS_OF, list(pack.rules), {}, pack.cascade, TYPE)
            result = read_result(conn, SNAPSHOT_ID)
    finally:
        engine.dispose()
    return {f["rule_id"] for f in result.findings}, {(a, p): (o, r) for a, p, o, r in result.outcomes}


def test_the_pack_is_the_nesl_pack_with_generated_rules(nesl):
    name, pack, _ = nesl
    ids = {r.rule_id for r in pack.rules}
    assert name == TYPE and all(i.startswith("NESL.") for i in ids)
    assert {"NESL.REQUIRED.account.account_number", "NESL.REQUIRED.party.full_name",
            "NESL.ENUM.party.legal_constitution", "NESL.DEBTOR.PAN_MISSING"} <= ids  # fmt: skip


def test_a_clean_loan_is_accepted(nesl):
    fired, outcomes = run(nesl, batch())
    assert not fired and outcomes == {("L1", "S1"): ("ACCEPTED", None)}


def _changed(change) -> dict:
    b = copy.deepcopy(batch())
    change(b)
    return b


@pytest.mark.parametrize(
    ("change", "rule", "rejected"),
    [
        (lambda b: b.update(party_identifier=[]), "NESL.DEBTOR.PAN_MISSING", True),
        (lambda b: b["account"][0].update(account_number=None), "NESL.REQUIRED.account.account_number", True),
        (lambda b: b["party_address"][0].update(address_category="OFFICE"), "NESL.DEBTOR.NO_REGISTERED_OFFICE", False),
        (lambda b: b["account"][0].update(nesl_debt_subtype="Loans"), "NESL.LOAN.DEBT_SUBTYPE_UNKNOWN", False),
        (lambda b: b["account"][0].update(nesl_debt_subtype=None), "NESL.LOAN.DEBT_SUBTYPE_UNKNOWN", False),
        (lambda b: b["security"][0].update(security_source=None), "NESL.LOAN.NO_SECURITY", False),
        (lambda b: b["security"][0].update(security_type_text="Gold"), "NESL.SECURITY.TYPE_UNKNOWN", False),
    ],
)
def test_each_rule_fires(nesl, change, rule, rejected):
    fired, outcomes = run(nesl, _changed(change))
    assert rule in fired, fired
    assert (outcomes[("L1", "S1")][0] == "REJECTED") is rejected


def test_every_rule_segment_fits_the_findings_column():
    """NeSL's segments are words (DEBTOR, GUARANTOR): validation_finding.segment is 16 wide (migration 034)."""
    from bureau_core.validation.tables import validation_finding

    width = validation_finding.c.segment.type.length
    for t, (_label, folder) in descriptors().items():
        _name, translations, groups, required = check_files(folder)
        pack = load_pack_file(folder / "rules.yaml", TypeDefinition(SubmissionType.COMMERCIAL, folder, translations,
                                                                    groups, required))  # fmt: skip
        assert all(len(r.segment or "") <= width for r in pack.rules), t
    assert width == 16
