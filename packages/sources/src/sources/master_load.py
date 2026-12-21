"""Apply an upload to the L2a customer tables through the client's source views (ADR 0002 PR 6; sanction model, owner
2026-11-11: one data model for consumer and commercial, keyed by the sanction reference number).

The views give canonical snapshot rows (party, identifiers, phones, e-mails, addresses, account, holders, guarantors,
related parties, securities, cheque dishonours). entities_to_master groups them per sanction:

- consumer: the sanction reference number is the account number (rarfincare's consumer data has no sanction number).
  The account's holders in workbook order: the first that is not a guarantor is the borrower (on the sanction), the
  others are holders (GUARANTOR or CO_BORROWER).
- commercial (owner 2026-12-04, #119): the upload is customer data at sanction level only, with no LMS and no account
  numbers: automn.vw_commercial_sanction_<entity> give one borrower per Sanction Reference Number (BS) with its IDs,
  phones, addresses (AS), guarantors (GS), related parties (RS), securities (SS), cheque dishonours (CD), and
  vw_commercial_sanction_terms the sanction's terms (credit type, repayment frequency, branches, suit), kept on the
  sanction. Its loan accounts come from the LMS at request time (1:n, sources.master, #120).
- loan accounts (consumer): automn.vw_<type>_account_static, no date: the workbook's fields (owner 2026-11-12). The
  LMS's fields (dates, amounts, tenure, figures) are read at request time, by the request's as-of date (L2b).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, Engine, Numeric, text

from canonical.db import SCHEMA
from canonical.master.apply import (
    ACCOUNT_FIELDS,
    HOLDER_LIST_FIELDS,
    PERSON_FIELDS,
    SANCTION_LIST_FIELDS,
    AccountIn,
    ApplyResult,
    PersonIn,
    SanctionIn,
    apply_upload,
    preview_upload,
)
from canonical.master.tables import dm_sanction, dm_sanction_nesl_security
from canonical.schema import MODEL
from sources.extract import coerce
from sources.views import bind_params, compile_views

Rows = Mapping[str, Iterable[Mapping[str, Any]]]
SANCTION_VIEWS = "COMMERCIAL_SANCTION"  # commercial upload at sanction level: automn.vw_commercial_sanction_<entity>
TERMS_VIEW = "vw_commercial_sanction_terms"  # ... and each sanction's terms
TERM_FIELDS = ("account_type", "payment_frequency", "branch_code", "previous_branch_code", "suit_filed_status",
               "suit_reference", "suit_amount", "suit_date",
               # NeSL (owner 2026-12-06, migration 030)
               "nesl_indicator", "contact_person_name", "creditor_rm_email", "nesl_debt_subtype",
               "last_acknowledgement_date")  # fmt: skip
NESL_SECURITY_VIEW = "vw_commercial_sanction_nesl_security"  # NeSL_Security rows per sanction (migration 030)
LISTS = {"identifiers": "party_identifier", "phones": "party_phone", "emails": "party_email",
         "addresses": "party_address"}  # fmt: skip


def typed(entity: str, row: Mapping[str, Any]) -> dict[str, Any]:
    """Values in the canonical column types (drivers differ: SQLite gives dates as text)."""
    cols = {c.name: c for c in MODEL.entities[entity].columns}
    return {k: coerce(cols[k], v) if k in cols else v for k, v in row.items()}


def _pick(row: Mapping[str, Any], allowed: tuple[str, ...]) -> dict[str, Any]:
    return {k: row.get(k) for k in allowed if k in row}


def _row_no(party_key: str) -> int:
    """The workbook row of a consumer holder (<account>-<row>), for ordering; 0 when the key has none."""
    tail = str(party_key).rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def entities_to_master(
    entities: Rows,
    submission_type: str,
    account_refs: Mapping[str, str] | None = None,
    terms: Mapping[str, Mapping[str, Any]] | None = None,
) -> tuple[list[SanctionIn], list[AccountIn]]:
    """Snapshot-shaped rows (one upload) -> sanctions and accounts. account_refs: account -> sanction reference
    number (commercial; consumer uses the account number; commercial at sanction level: each key is the reference).
    terms: sanction reference number -> its terms (TERM_FIELDS), kept on the sanction."""
    e = {k: [typed(k, r) for r in v] for k, v in entities.items()}
    commercial = str(submission_type).upper() == "COMMERCIAL"
    refs = dict(account_refs or {})

    def ref_of(account: str) -> str | None:
        return refs.get(account) if commercial else account

    def by(entity: str, key: str) -> dict[str, list[dict[str, Any]]]:
        out: dict[str, list[dict[str, Any]]] = {}
        for r in e.get(entity, []):
            out.setdefault(str(r[key]), []).append(r)
        return out

    parties, lists = by("party", "party_key"), {name: by(entity, "party_key") for name, entity in LISTS.items()}

    def person(party_key: str, role: str, ownership: Any, kind: str) -> PersonIn:
        p = (parties.get(party_key) or [{}])[0]
        values = _pick(p, PERSON_FIELDS) | {"ownership_indicator": ownership}
        return PersonIn(kind, values, role=role, **{
            name: [_pick(r, HOLDER_LIST_FIELDS[name]) for r in lists[name].get(party_key, [])] for name in LISTS
        })  # fmt: skip

    # the holders of each sanction, in account order (commercial: the sanction's first account gives them)
    holders_of: dict[str, list[dict[str, Any]]] = {}
    accounts_of: dict[str, list[str]] = {}
    for account, hs in sorted(by("account_holder", "account_key").items()):
        ref = ref_of(account)
        if ref is None:
            continue
        accounts_of.setdefault(ref, []).append(account)
        holders_of.setdefault(ref, sorted(hs, key=lambda h: _row_no(h["party_key"])))

    def of_sanction(rows: dict[str, list[dict[str, Any]]], ref: str, name: str) -> list[dict[str, Any]]:
        """The sanction's rows from all its accounts, each once (the views repeat a sanction's rows per account)."""
        out = [_pick(r, SANCTION_LIST_FIELDS[name]) for a in accounts_of[ref] for r in rows.get(a, [])]
        return [dict(t) for t in dict.fromkeys(tuple(r.items()) for r in out)]

    kind = "ENTITY" if commercial else "INDIVIDUAL"
    guarantors, relationships = by("guarantor", "account_key"), by("relationship", "party_key")
    securities, cheques = by("security", "account_key"), by("cheque_dishonour", "account_key")
    sanctions = []
    for ref, hs in holders_of.items():
        borrower = next((h for h in hs if h.get("ownership_indicator") != "GUARANTOR"), hs[0])
        others = [
            person(str(h["party_key"]), "GUARANTOR" if h.get("ownership_indicator") == "GUARANTOR" else "CO_BORROWER",
                   h.get("ownership_indicator"), kind)
            for h in hs if h is not borrower
        ]  # fmt: skip
        b_key = str(borrower["party_key"])
        b = person(b_key, "BORROWER", borrower.get("ownership_indicator"), kind)
        if terms and ref in terms:
            b = replace(b, values={**b.values, **_pick(terms[ref], TERM_FIELDS)})
        sanctions.append(SanctionIn(
            ref,
            b,
            others,
            guarantors=of_sanction(guarantors, ref, "guarantors"),
            relationships=[_pick(r, SANCTION_LIST_FIELDS["relationships"]) for r in relationships.get(b_key, [])],
            securities=of_sanction(securities, ref, "securities"),
            cheques=of_sanction(cheques, ref, "cheques"),
        ))  # fmt: skip

    accounts = [
        AccountIn(str(a["account_number"] or a["account_key"]), ref, _pick(a, ACCOUNT_FIELDS))
        for a in e.get("account", [])
        if (ref := ref_of(str(a["account_key"]))) is not None
    ]
    return sanctions, accounts


def rows_from_views(
    source_engine: Engine,
    submission_type: str,
    as_of_date: date | None,
    load_id: int,
    *,
    skip: tuple[str, ...] = (),
    only: tuple[str, ...] = (),
    required: tuple[str, ...] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """One upload as the type's source views give it (no exclusions or overrides: the master holds the source)."""
    kwargs = {} if required is None else {"required": required}
    compiled = compile_views(source_engine, submission_type, dated=as_of_date is not None, **kwargs)
    out: dict[str, list[dict[str, Any]]] = {}
    with source_engine.connect() as conn:
        for entity, sql in compiled.sql.items():
            if entity in skip or (only and entity not in only):
                continue
            params = bind_params(sql, {"as_of_date": as_of_date, "load_id": load_id})
            out[entity] = [dict(r._mapping) for r in conn.execute(text(sql), params)]
    return out


def static_accounts(source_engine: Engine, submission_type: str, load_id: int) -> list[dict[str, Any]] | None:
    """The upload's accounts with their workbook fields, no date (automn.vw_<type>_account_static); None when the
    view does not exist (then the account view is read for a date, as before)."""
    from sources.views import has_view

    view = f"vw_{str(submission_type).lower()}_account_static"
    if not has_view(source_engine, view):
        return None
    sql = f"SELECT * FROM {SCHEMA}.{view} WHERE load_id = :l"  # noqa: S608 (names from code, value bound)
    with source_engine.connect() as conn:
        return [
            {k: v for k, v in r._mapping.items() if k != "load_id"} for r in conn.execute(text(sql), {"l": load_id})
        ]


def master_inputs(
    source_engine: Engine, submission_type: str, load_id: int, as_of_date: date | None = None
) -> tuple[list[SanctionIn], list[AccountIn]]:
    """One upload as the customer tables take it (owner 2026-11-12: no date at upload): borrowers, holders and lists
    from the type's source views (they have no date), accounts and their workbook fields from the static view. The
    LMS's fields are read at request time, by the request's as-of date. as_of_date: only where a client has no static
    view yet (then the account view is read for that date). Commercial: at sanction level, no accounts (#119)."""
    if str(submission_type).upper() == "COMMERCIAL":
        return sanction_inputs(source_engine, load_id), []
    rows = rows_from_views(source_engine, submission_type, as_of_date, load_id, skip=("account",))
    static = static_accounts(source_engine, submission_type, load_id)
    if static is not None:
        rows["account"] = static
    elif as_of_date is not None:
        rows["account"] = rows_from_views(source_engine, submission_type, as_of_date, load_id, only=("account",))[
            "account"
        ]
    return entities_to_master(rows, submission_type)


def sanction_inputs(source_engine: Engine, load_id: int) -> list[SanctionIn]:
    """A commercial upload's sanctions with their borrowers, lists and terms, from the sanction-level views: customer
    data only, no LMS and no accounts (owner 2026-12-04)."""
    rows = rows_from_views(source_engine, SANCTION_VIEWS, None, load_id, required=("party", "account_holder"))
    sql = f"SELECT * FROM {SCHEMA}.{TERMS_VIEW} WHERE load_id = :l"  # noqa: S608 (names from code, value bound)
    with source_engine.connect() as conn:
        terms = {
            str(r.sanction_reference_number): _nesl_typed(typed("account", dict(r._mapping)))
            for r in conn.execute(text(sql), {"l": load_id})
        }
    keys = {str(r["account_key"]) for r in rows.get("account_holder", [])}
    sanctions, _ = entities_to_master(rows, "COMMERCIAL", {k: k for k in keys}, terms)
    nesl = nesl_securities(source_engine, load_id)
    return [replace(s, nesl_securities=nesl.get(s.sanction_reference_number, [])) for s in sanctions]


def nesl_securities(source_engine: Engine, load_id: int) -> dict[str, list[dict[str, Any]]]:
    """sanction reference -> its NeSL_Security rows in sheet order (dm_sanction_nesl_security fields); empty when the
    view is not there yet (views/commercial.sql not rerun after migration 030)."""
    from sources.views import has_view

    if not has_view(source_engine, NESL_SECURITY_VIEW):
        return {}
    fields = SANCTION_LIST_FIELDS["nesl_securities"]
    types = {c.name: c.type for c in dm_sanction_nesl_security.columns}
    sql = f"SELECT * FROM {SCHEMA}.{NESL_SECURITY_VIEW} WHERE load_id = :l ORDER BY source_row"  # noqa: S608
    out: dict[str, list[dict[str, Any]]] = {}
    with source_engine.connect() as conn:
        for r in conn.execute(text(sql), {"l": load_id}):
            m = r._mapping
            row = {f: _as_type(types[f], m.get(f)) for f in fields}
            out.setdefault(str(m["sanction_reference_number"]), []).append(row)
    return out


def _nesl_typed(row: dict[str, Any]) -> dict[str, Any]:
    """The NeSL term fields in dm_sanction's types (the canonical account entity does not have them)."""
    nesl = TERM_FIELDS[TERM_FIELDS.index("nesl_indicator") :]
    return {k: _as_type(dm_sanction.c[k].type, v) if k in nesl else v for k, v in row.items()}


def _as_type(kind: Any, value: Any) -> Any:
    """A view value in its table column's type (SQLite gives dates and decimals as text)."""
    if value is None or not isinstance(value, str):
        return value
    if isinstance(kind, Date):
        return date.fromisoformat(value[:10])
    if isinstance(kind, Numeric):
        return Decimal(value)
    return value


def load_upload(
    app_engine: Engine,
    source_engine: Engine,
    tenant_id: str,
    submission_type: str,
    as_of_date: date | None,
    load_id: int,
) -> ApplyResult:
    """Apply one upload to the tenant's customer tables through its source views (one transaction). No date needed
    (as_of_date only for a client without the static account view)."""
    sanctions, accounts, items = gated_inputs(source_engine, submission_type, load_id, as_of_date)
    res = apply_upload(app_engine, tenant_id, load_id, sanctions, accounts)
    return with_held(res, items)


def preview_load(
    app_engine: Engine,
    source_engine: Engine,
    tenant_id: str,
    submission_type: str,
    as_of_date: date | None,
    load_id: int,
) -> ApplyResult:
    """What load_upload would save, without saving anything (result.preview lists every change)."""
    sanctions, accounts, items = gated_inputs(source_engine, submission_type, load_id, as_of_date)
    return with_held(preview_upload(app_engine, tenant_id, load_id, sanctions, accounts), items)


def gated_inputs(
    source_engine: Engine, submission_type: str, load_id: int, as_of_date: date | None = None
) -> tuple[list[SanctionIn], list[AccountIn], list[dict[str, Any]]]:
    """master_inputs without the sanctions the key gate holds back (sources.keygate), and the items saying why."""
    from sources.keygate import held, hold_back

    gate = held(source_engine, submission_type, load_id)
    sanctions, accounts = hold_back(gate, *master_inputs(source_engine, submission_type, load_id, as_of_date))
    return sanctions, accounts, gate.items


def with_held(res: ApplyResult, items: list[dict[str, Any]]) -> ApplyResult:
    if items:
        res.items[:0] = items
        res.warnings.insert(0, f"{len(items)} row(s) with a key problem: their sanction is not saved (see Not saved)")
    return res
