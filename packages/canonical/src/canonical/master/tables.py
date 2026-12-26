"""L2a customer tables (ADR 0002; sanction model, owner 2026-11-11, migration 019_sanction_master): one data model for
consumer and commercial, keyed by the SANCTION REFERENCE NUMBER.

  dm_sanction                one row per sanction: its borrower (the customer) and who they are
   +- dm_sanction_holder         other holders of the sanction (consumer: joint holders, co-borrowers, guarantors on
   |                             the account), holder_seq 1, 2, ...; the borrower is holder_seq 0, on dm_sanction
   +- dm_sanction_identifier     IDs, phones, e-mails, addresses of the borrower (holder_seq 0) and the holders
   +- dm_sanction_phone / _email / _address (AS)
   +- dm_sanction_guarantor (GS) many guarantors, each a flat row (name, IDs, one address, phones)
   +- dm_sanction_relationship (RS)  many related parties of the borrower, flat rows
   +- dm_sanction_security (SS)  many securities
   +- dm_sanction_cheque (CD)    cheque dishonours
   +- dm_sanction_nesl_security  NeSL securities (NeSL_Security sheet)
   +- dm_sanction_account        the loan accounts of the sanction (one or more), keyed by account number: the link to
                                 the LMS position (L2b, per account and date) and the account's static fields

The reference key between all these tables is sanction_ref_key (owner 2026-11-11): the sanction reference number in
upper case, letters and digits only (F012/2025-26 -> F012202526, as automn.fn_ref_key matches the workbook to the
LMS); dm_sanction keeps the number as written too. sanction_id is the internal row number the foreign keys use.
Consumer: the sanction reference number is the account number (rarfincare's consumer data has no sanction number).
Overwrite by key: the newest upload wins completely (a blank clears), lists are replaced per sanction, nothing is
deleted (is_active). L1 staging is the history; dm_change_log keeps overwritten values.
"""

from __future__ import annotations

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Table,
    Text,
    Unicode,
    UniqueConstraint,
    true,
)

from canonical.db import metadata

_PK = BigInteger().with_variant(Integer(), "sqlite")
_AMOUNT = Numeric(20, 2)
_RATE = Numeric(9, 4)
KEY_LENGTH = 100  # sanction reference numbers and account numbers

# dm_sanction.status (ADR 0005, migration 035): the customer tables hold approved data only, so a sanction is APPROVED
# (every uploaded sanction, and an LOS sanction once its checker approves) or CANCELLED (sanctioned, then called off
# before any account; the LMS reports closures). Drafts live only as change requests. Submissions reads APPROVED.
SANCTION_APPROVED = "APPROVED"
SANCTION_CANCELLED = "CANCELLED"
SANCTION_STATUSES = (SANCTION_APPROVED, SANCTION_CANCELLED)


def _code() -> Unicode:
    return Unicode(40)


def _like(entity: str, *skip: str) -> list[Column]:
    """Columns typed like the snapshot's (canonical model): text as Unicode of the same length."""
    from canonical.schema import ENTITY_TABLES

    out = []
    for c in ENTITY_TABLES[entity].columns:
        if c.name in ("row_id", "snapshot_id", *skip):
            continue
        length = getattr(c.type, "length", None)
        out.append(Column(c.name, Unicode(length) if length else c.type))
    return out


def _versioned() -> list[Column]:
    """Every master row: active flag, the uploads that created and last wrote it, when."""
    return [
        Column("is_active", Boolean, nullable=False, server_default=true()),
        Column("first_load_id", _PK, nullable=False),
        Column("last_load_id", _PK, nullable=False),
        Column("updated_at", DateTime, nullable=False),
    ]


def _person() -> list[Column]:
    """Who a borrower or holder is (consumer: a person; commercial: a business)."""
    return [
        Column("party_kind", Unicode(20), nullable=False),  # INDIVIDUAL / ENTITY
        Column("ownership_indicator", _code()),
        Column("full_name", Unicode(200)),
        Column("name_prefix", Unicode(20)),
        Column("short_name", Unicode(20)),
        Column("birth_date", Date),
        Column("gender", _code()),
        Column("occupation", _code()),
        Column("income", _AMOUNT),
        Column("income_basis", _code()),
        Column("income_period", _code()),
        Column("legal_constitution", _code()),
        Column("business_category", _code()),
        Column("industry_type", _code()),
        Column("incorporation_date", Date),
        Column("activity_class_1", Unicode(100)),
        Column("activity_class_2", Unicode(100)),
        Column("activity_class_3", Unicode(100)),
        Column("hsn_code", Unicode(20)),
        Column("sales_amount", _AMOUNT),
        Column("sales_year", Date),
        Column("employee_count", Integer),
        Column("credit_rating", Unicode(20)),
        Column("rating_agency", _code()),
        Column("rating_date", Date),
        Column("rating_expiry_date", Date),
        Column("party_type", _code()),  # bureau type: INDIAN_INDIVIDUAL, INDIAN_ENTITY, ...
    ]


dm_sanction = Table(
    "dm_sanction",
    metadata,
    Column("sanction_id", _PK, primary_key=True, autoincrement=True),
    Column("tenant_id", Unicode(30), nullable=False),
    Column("sanction_reference_number", Unicode(KEY_LENGTH), nullable=False),  # as written (shown, reported)
    Column("sanction_ref_key", Unicode(KEY_LENGTH), nullable=False),  # the key: letters and digits, upper case
    *_person(),  # the borrower
    # the sanction's terms from the workbook (commercial: Sanction and BS sheets; owner 2026-12-04, migration 028):
    # each loan account of the sanction takes them at request time (the LMS gives the accounts, 1:n)
    Column("account_type", _code()),
    Column("payment_frequency", _code()),
    Column("branch_code", Unicode(20)),
    Column("previous_branch_code", Unicode(20)),
    Column("suit_filed_status", _code()),
    Column("suit_reference", Unicode(50)),
    Column("suit_amount", _AMOUNT),
    Column("suit_date", Date),
    # NeSL fields of the commercial Sanction sheet (owner 2026-12-06, migration 030): which sanctions NeSL reports
    # (indicator as written; NeSL takes "Yes" / "yes") and what its file needs per sanction
    Column("nesl_indicator", Unicode(20)),
    Column("contact_person_name", Unicode(100)),
    Column("creditor_rm_email", Unicode(100)),
    Column("nesl_debt_subtype", _code()),
    Column("last_acknowledgement_date", Date),
    *_versioned(),
    # ADR 0005 (migration 035): only approved data here; every write to the sanction or its lists adds 1 to
    # row_version, so a change request made on an older version is refused at approval ("reload")
    Column("status", Unicode(20), nullable=False, server_default=SANCTION_APPROVED),
    Column("row_version", Integer, nullable=False, server_default="1"),
    # ADR 0006 (migration 038), LOS only: the sanction documents' kind attention and the borrower's signatory
    Column("contact_person_designation", Unicode(100)),
    Column("authorised_signatory_name", Unicode(200)),
    Column("authorised_signatory_designation", Unicode(100)),
    UniqueConstraint("tenant_id", "sanction_ref_key", name="uq_dm_sanction_ref_key"),
)


def _sanction_list(name: str, *columns: Column, holder: bool = False) -> Table:
    keys = [Column("holder_seq", Integer, primary_key=True, autoincrement=False)] if holder else []
    return Table(
        name,
        metadata,
        Column("sanction_id", _PK, ForeignKey("automn.dm_sanction.sanction_id"), primary_key=True),
        Column("sanction_ref_key", Unicode(KEY_LENGTH), nullable=False),  # the sanction's key (migration 020)
        *keys,
        Column("seq", Integer, primary_key=True, autoincrement=False),
        *columns,
        Column("load_id", _PK, nullable=False),
    )


dm_sanction_holder = Table(
    "dm_sanction_holder",
    metadata,
    Column("sanction_id", _PK, ForeignKey("automn.dm_sanction.sanction_id"), primary_key=True),
    Column("sanction_ref_key", Unicode(KEY_LENGTH), nullable=False),  # the sanction's key (migration 020)
    Column("holder_seq", Integer, primary_key=True, autoincrement=False),  # 1, 2, ... (0 = the borrower)
    Column("role", Unicode(30), nullable=False),  # CO_BORROWER / GUARANTOR
    *_person(),
    Column("load_id", _PK, nullable=False),
)

dm_sanction_identifier = _sanction_list(
    "dm_sanction_identifier",
    Column("id_type", _code(), nullable=False),  # PAN, AADHAAR, PASSPORT, VOTER_ID, CIN, TIN, CKYC, ...
    Column("id_number", Unicode(50), nullable=False),
    Column("issue_date", Date),
    Column("expiry_date", Date),
    holder=True,
)
dm_sanction_phone = _sanction_list(
    "dm_sanction_phone",
    Column("phone_number", Unicode(60), nullable=False),
    Column("extension", Unicode(10)),
    Column("phone_type", _code()),
    Column("area_code", Unicode(10)),
    Column("priority", Integer),
    holder=True,
)
dm_sanction_email = _sanction_list(
    "dm_sanction_email", Column("email", Unicode(200), nullable=False), Column("priority", Integer), holder=True
)
dm_sanction_address = _sanction_list(
    "dm_sanction_address",
    *(Column(f"address_line_{i}", Unicode(200)) for i in range(1, 6)),
    Column("city", Unicode(100)),
    Column("district", Unicode(100)),
    Column("state_code", _code()),
    Column("pin_code", Unicode(20)),
    Column("country", _code()),
    Column("address_category", _code()),
    Column("residence_code", _code()),
    Column("priority", Integer),
    holder=True,
)
dm_sanction_guarantor = _sanction_list(  # GS; the last 8 columns are LOS only (ADR 0006, migration 038)
    "dm_sanction_guarantor",
    *_like("guarantor", "account_key"),
    Column("email", Unicode(200)),
    Column("relative_type", _code()),  # S/o, D/o, W/o, C/o
    Column("relative_name", Unicode(200)),
    Column("designation", Unicode(100)),
    Column("legal_constitution", _code()),
    Column("relationship_to_borrower", Unicode(100)),
    Column("guarantee_amount", _AMOUNT),  # empty = the full loan amount
    Column("board_resolution_date", Date),
)
dm_sanction_relationship = _sanction_list("dm_sanction_relationship", *_like("relationship", "party_key"))  # RS
dm_sanction_security = _sanction_list(  # SS; document_description is LOS only (ADR 0006, migration 038): not the
    "dm_sanction_security",  # bureau's security description, so the bureau files never pick it up
    *_like("security", "account_key"),
    Column("document_description", Unicode(2000)),
    Column("location", Unicode(200)),  # LOS only (migration 040): the hypothecation schedule
)
# Owner 2026-12-25 (#237): the LOS keeps ONE security list. A row written by the LOS (security_source LOS) holds both
# the SS fields and the NeSL_Security fields (NeSL security type in security_type_text). dm_sanction_nesl_security
# stays for sanctions only uploads wrote: the NeSL readers use it when a sanction has no LOS security row.
SECURITY_SOURCE_LOS = "LOS"
DEFAULT_CURRENCY = "INR"
dm_sanction_cheque = _sanction_list("dm_sanction_cheque", *_like("cheque_dishonour", "account_key"))  # CD
dm_sanction_nesl_security = _sanction_list(  # NeSL_Security sheet (owner 2026-12-06, migration 030): NeSL Part B
    "dm_sanction_nesl_security",
    Column("charge_created_date", Date),
    Column("charge_type", _code()),
    Column("asset_type", _code()),
    Column("security_type", _code()),
    Column("security_category", _code()),
    Column("asset_id", Unicode(100)),
    Column("description", Unicode(1000)),
    Column("security_value", _AMOUNT),
    Column("valuation_date", Date),
    Column("roc_charge_id", Unicode(50)),
    Column("cersai_id", Unicode(50)),
    Column("remarks", Unicode(300)),
    Column("location", Unicode(200)),  # LOS only (ADR 0006, migration 038): the hypothecation schedule
)

# ---------------------------------------------------------------------------------------------- LOS sanction details
# ADR 0006 (migration 038): what the sanction documents need. Customer tables (dm_), kept by the LOS only (an upload
# never writes them), keyed like the other lists (sanction, seq). Terms are one row (seq 1).
dm_sanction_terms = _sanction_list(
    "dm_sanction_terms",
    Column("sanction_date", Date),
    Column("loan_type", _code()),
    Column("facility_name", _code()),
    Column("loan_purpose", Unicode(500)),
    Column("sanctioned_amount", _AMOUNT),
    Column("interest_rate", _RATE),  # % a year
    Column("interest_type", _code()),  # fixed / floating / hybrid
    Column("tenor_months", Integer),
    Column("repayment_terms", Unicode(1000)),
    Column("emi_count", Integer),
    Column("emi_amount", _AMOUNT),
    Column("repayment_commencement", Unicode(200)),
    Column("disbursal_schedule", Unicode(500)),
    Column("prepayment_charges", Unicode(1000)),
    Column("delayed_payment_charges", Unicode(1000)),
    Column("travel_visit_charges", Unicode(500)),
    Column("overdue_interest", Unicode(500)),
    Column("place_of_execution", Unicode(100)),
    Column("jurisdiction", Unicode(100)),
    Column("agreement_date", Date),
    Column("execution_date", Date),
)
dm_sanction_fee = _sanction_list(
    "dm_sanction_fee",
    Column("fee_code", _code()),  # processing, insurance, valuation, legal, CERSAI, credit bureau, ...
    Column("amount", _AMOUNT),
    Column("fee_percent", _RATE),
    Column("basis", _code()),  # of loan amount / of limit
    Column("frequency", _code()),  # one-time / recurring
    Column("payable_to", _code()),  # lender / third party
    Column("gst_extra", Boolean),
    Column("include_in_apr", Boolean),
)
dm_sanction_existing_facility = _sanction_list(
    "dm_sanction_existing_facility",
    Column("facility_name", Unicode(200)),
    Column("limit_amount", _AMOUNT),
    Column("outstanding_amount", _AMOUNT),
    Column("as_of_date", Date),
)
dm_sanction_condition = _sanction_list(
    "dm_sanction_condition",
    Column("kind", _code()),  # specific / precedent / subsequent / covenant
    Column("condition_text", Unicode(2000)),
    Column("due_date", Date),
    Column("status", _code()),  # open / met / waived
)

dm_sanction_account = Table(
    "dm_sanction_account",
    metadata,
    Column("account_id", _PK, primary_key=True, autoincrement=True),
    Column("tenant_id", Unicode(30), nullable=False),
    Column("account_number", Unicode(KEY_LENGTH), nullable=False),  # links to L2b (the LMS position)
    Column("sanction_id", _PK, ForeignKey("automn.dm_sanction.sanction_id"), nullable=False),
    Column("sanction_ref_key", Unicode(KEY_LENGTH), nullable=False),  # the sanction's key (migration 020)
    # the account's static fields (the LMS figures for a date are L2b, not stored here)
    Column("account_type", _code()),
    Column("date_opened", Date),
    Column("sanctioned_amount", _AMOUNT),
    Column("currency", Unicode(40)),
    Column("rate_of_interest", _RATE),
    Column("repayment_tenure", Integer),
    Column("emi_amount", _AMOUNT),
    Column("payment_frequency", _code()),
    Column("maturity_date", Date),
    Column("renewal_date", Date),
    Column("branch_code", Unicode(20)),
    Column("previous_branch_code", Unicode(20)),
    Column("previous_account_number", Unicode(50)),
    Column("old_member_code", Unicode(20)),
    Column("old_member_short_name", Unicode(20)),
    Column("old_account_number", Unicode(50)),
    Column("old_account_type", _code()),
    Column("old_ownership_indicator", _code()),
    Column("restructured_notional_amount", _AMOUNT),
    Column("restructuring_reason", _code()),
    Column("security_coverage", _code()),
    Column("guarantee_coverage", _code()),
    Column("other_lenders", Unicode(200)),
    Column("dispute_id", Unicode(50)),
    Column("remark", Unicode(500)),
    Column("suit_filed_status", _code()),
    Column("suit_reference", Unicode(50)),
    Column("suit_amount", _AMOUNT),
    Column("suit_date", Date),
    Column("collateral_value", _AMOUNT),
    Column("collateral_type", _code()),
    Column("actual_payment_amount", _AMOUNT),  # the workbook's, used when the LMS has none
    *_versioned(),
    UniqueConstraint("tenant_id", "account_number", name="uq_dm_sanction_account"),
    Index("ix_dm_sanction_account_sanction", "sanction_id"),
    Index("ix_dm_sanction_account_ref_key", "tenant_id", "sanction_ref_key"),
)

dm_change_log = Table(
    "dm_change_log",
    metadata,
    Column("change_id", _PK, primary_key=True, autoincrement=True),
    Column("tenant_id", Unicode(30), nullable=False),
    Column("entity", _code(), nullable=False),  # dm_sanction, dm_sanction_address, dm_sanction_account, ...
    Column("entity_key", Unicode(150), nullable=False),  # sanction_ref_key or account number
    Column("field", Unicode(60), nullable=False),  # column, or '*list*' when a list was replaced
    Column("old_value", Unicode(1000)),
    Column("new_value", Unicode(1000)),
    Column("load_id", _PK, nullable=False),  # the upload; 0 = a change made in the LOS (see change_request_id)
    Column("changed_at", DateTime, nullable=False),
    Column("change_request_id", _PK),  # the approved LOS change request (migration 036); empty for an upload
    Index("ix_dm_change_log_key", "tenant_id", "entity", "entity_key", "changed_at"),
)

HOLDER_LISTS = {  # PartyIn-style list name -> table (keyed by sanction, holder_seq, seq)
    "identifiers": dm_sanction_identifier,
    "phones": dm_sanction_phone,
    "emails": dm_sanction_email,
    "addresses": dm_sanction_address,
}
SANCTION_LISTS = {  # list name -> table (keyed by sanction, seq)
    "guarantors": dm_sanction_guarantor,
    "relationships": dm_sanction_relationship,
    "securities": dm_sanction_security,
    "cheques": dm_sanction_cheque,
    "nesl_securities": dm_sanction_nesl_security,
}
LOS_LISTS = {  # list name -> table: kept by the LOS only; an upload never writes them (ADR 0006)
    "terms": dm_sanction_terms,
    "fees": dm_sanction_fee,
    "existing_facilities": dm_sanction_existing_facility,
    "conditions": dm_sanction_condition,
}


# ---------------------------------------------------------------------------------------------- LOS change requests
# ADR 0005 (migration 035): a maker's new sanction or change waits here until a checker (never the maker) approves it;
# only then is it written to the customer tables, in one transaction. One open (PENDING) request per sanction.
CHANGE_NEW, CHANGE_EDIT, CHANGE_CANCEL = "NEW", "CHANGE", "CANCEL"
CHANGE_KINDS = (CHANGE_NEW, CHANGE_EDIT, CHANGE_CANCEL)
REQUEST_PENDING, REQUEST_APPROVED, REQUEST_REJECTED, REQUEST_WITHDRAWN = "PENDING", "APPROVED", "REJECTED", "WITHDRAWN"
REQUEST_STATES = (REQUEST_PENDING, REQUEST_APPROVED, REQUEST_REJECTED, REQUEST_WITHDRAWN)

los_change_request = Table(
    "los_change_request",
    metadata,
    Column("change_request_id", _PK, primary_key=True, autoincrement=True),
    Column("tenant_id", Unicode(30), nullable=False),
    Column("sanction_ref_key", Unicode(KEY_LENGTH), nullable=False),
    Column("sanction_id", _PK, ForeignKey("automn.dm_sanction.sanction_id")),  # empty for a new sanction
    Column("kind", Unicode(20), nullable=False),  # NEW / CHANGE / CANCEL
    Column("state", Unicode(20), nullable=False),  # PENDING / APPROVED / REJECTED / WITHDRAWN
    Column("base_row_version", Integer),  # dm_sanction.row_version the maker saw (empty for a new sanction)
    Column("changes", Text, nullable=False),  # JSON: per table and field, the old and the new value
    Column("maker", Unicode(100), nullable=False),
    Column("made_at", DateTime, nullable=False),
    Column("checker", Unicode(100)),
    Column("checked_at", DateTime),
    Column("checker_comment", Unicode(1000)),
)
Index(
    "uq_los_change_request_pending",
    los_change_request.c.tenant_id,
    los_change_request.c.sanction_ref_key,
    unique=True,  # filtered: one open request per sanction
    mssql_where=los_change_request.c.state == REQUEST_PENDING,
    sqlite_where=los_change_request.c.state == REQUEST_PENDING,
)
Index("ix_los_change_request_state", los_change_request.c.tenant_id, los_change_request.c.state)

# LOS L3 (migration 039): Word templates and the documents made from them
los_template = Table(
    "los_template",
    metadata,
    Column("template_id", Integer, primary_key=True, autoincrement=True),
    Column("tenant_id", Unicode(30), nullable=False),
    Column("name", Unicode(200), nullable=False),
    Column("version", Integer, nullable=False),
    Column("file_name", Unicode(200), nullable=False),
    Column("file_uri", Unicode(1000), nullable=False),
    Column("sha256", Unicode(64), nullable=False),
    Column("per_guarantor", Boolean, nullable=False),
    Column("placeholders", Text),
    Column("is_active", Boolean, nullable=False),
    Column("note", Unicode(1000)),
    Column("uploaded_by", Unicode(100), nullable=False),
    Column("uploaded_at", DateTime, nullable=False),
    UniqueConstraint("tenant_id", "name", "version", name="uq_los_template_version"),
)
los_document = Table(
    "los_document",
    metadata,
    Column("document_id", _PK, primary_key=True, autoincrement=True),
    Column("tenant_id", Unicode(30), nullable=False),
    Column("sanction_id", _PK, ForeignKey("automn.dm_sanction.sanction_id"), nullable=False),
    Column("template_id", Integer, ForeignKey("automn.los_template.template_id"), nullable=False),
    Column("guarantor_seq", Integer),
    Column("sanction_row_version", Integer, nullable=False),
    Column("file_name", Unicode(300), nullable=False),
    Column("file_uri", Unicode(1000), nullable=False),
    Column("sha256", Unicode(64), nullable=False),
    Column("apr", Numeric(9, 2)),
    Column("data", Text, nullable=False),
    Column("made_by", Unicode(100), nullable=False),
    Column("made_at", DateTime, nullable=False),
    Index("ix_los_document_sanction", "sanction_id"),
)

MASTER_TABLES = (
    dm_sanction,
    dm_sanction_holder,
    dm_sanction_identifier,
    dm_sanction_phone,
    dm_sanction_email,
    dm_sanction_address,
    dm_sanction_guarantor,
    dm_sanction_relationship,
    dm_sanction_security,
    dm_sanction_cheque,
    dm_sanction_nesl_security,
    dm_sanction_terms,
    dm_sanction_fee,
    dm_sanction_existing_facility,
    dm_sanction_condition,
    dm_sanction_account,
    dm_change_log,
    los_change_request,  # an upload checks it for open LOS requests (ADR 0005)
    los_template,
    los_document,
)
