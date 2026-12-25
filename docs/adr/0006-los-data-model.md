# 6. LOS data model (fields from the sanction documents)

Date: 2026-12-23 · Status: accepted (migration 038, 2026-12-25) · Decisions by the owner on 2026-12-23 marked **(owner)**

## Context

ADR 0005 puts the LOS on the shared `dm_` tables: one data model for the LOS and Submissions. The new tables
below are customer tables too (prefix `dm_`, owner 2026-12-23). The diagram is in
[data-model.md](../data-model.md). This ADR lists the fields the LOS must hold. They come from
rarfincare's five document templates, where every placeholder is marked `XXXX` or is a Word merge field:

| Code | Template |
|---|---|
| SL | Sanction Letter (with Annexure II, Key Fact Statement) |
| LA | Loan Agreement (with schedule, promissory note, letters, end-use declaration) |
| DH | Deed of Hypothecation |
| CG | Corporate Guarantee |
| GA | Guarantor Agreement |

The templates are client documents and are not committed. Each placeholder was matched against migrations 019–034.

**Status codes:** EXISTS = existing column · NEW COL = new nullable column on an existing table · NEW TABLE = new
`dm_` table · DERIVED = calculated when a document is generated, never stored.

## Decision

### Borrower: existing tables plus 3 columns

| Field | Used in | Status | Where |
|---|---|---|---|
| Borrower name | all | EXISTS | `dm_sanction.full_name` |
| Constitution | CG | EXISTS | `dm_sanction.legal_constitution` |
| Registered office, administration / business office | SL, LA, CG, DH | EXISTS | `dm_sanction_address` (holder_seq 0, by `address_category`) |
| CIN, PAN | CG | EXISTS | `dm_sanction_identifier` |
| Sanction letter no. / Credit Arrangement Letter no. | SL, LA, DH | EXISTS | `dm_sanction.sanction_reference_number` **(owner)** |
| Kind attention: name | SL | EXISTS | `dm_sanction.contact_person_name` (migration 030, NeSL) |
| Kind attention: designation | SL | NEW COL | `dm_sanction.contact_person_designation` NVARCHAR(100) |
| Borrower's authorised signatory: name, designation | LA, SL | NEW COL | `dm_sanction.authorised_signatory_name` NVARCHAR(200), `authorised_signatory_designation` NVARCHAR(100) |

### `dm_sanction_terms`: one row per sanction (NEW TABLE)

| Column | Type | Used in | Note |
|---|---|---|---|
| `sanction_id`, `seq` | key | | PK (one row: seq 1, so the write service treats it like the other lists), FK `dm_sanction`; `sanction_ref_key`, `load_id` as every list |
| (repayment frequency) | | LA | EXISTS `dm_sanction.payment_frequency` (migration 028); not repeated here |
| `sanction_date` | DATE | SL, DH, LA | |
| `loan_type` | ref code | SL, LA | e.g. Unsecured Business Loan |
| `facility_name` | ref code | SL, DH | Nature of facility |
| `loan_purpose` | NVARCHAR(500) | SL, LA | |
| `sanctioned_amount` | DECIMAL(18,2) | all | In rupees. Lakhs and words are DERIVED |
| `interest_rate` | DECIMAL(5,2) | SL, LA, CG | % p.a. |
| `interest_type` | ref code | SL | fixed / floating / hybrid |
| `tenor_months` | INT | SL | |
| `repayment_terms` | NVARCHAR(1000) | SL, LA, DH | |
| `emi_count` | INT | SL, LA | |
| `emi_amount` | DECIMAL(18,2) | SL, LA | Words DERIVED |
| `repayment_commencement` | NVARCHAR(200) | LA, SL | |
| `disbursal_schedule` | NVARCHAR(500) | SL | |
| `prepayment_charges` | NVARCHAR(1000) | SL | |
| `delayed_payment_charges` | NVARCHAR(1000) | SL | Delayed payment and additional finance charges |
| `travel_visit_charges` | NVARCHAR(500) | SL | |
| `overdue_interest` | NVARCHAR(500) | LA | |
| `place_of_execution` | NVARCHAR(100) | LA, DH, CG | |
| `jurisdiction` | NVARCHAR(100) | DH, CG | Court city |
| `agreement_date` | DATE | LA, CG, DH | |
| `execution_date` | DATE | all | Separate from `agreement_date`; they can differ **(owner)** |

### `dm_sanction_fee`: one row per fee (NEW TABLE)

| Column | Type | Note |
|---|---|---|
| `sanction_id`, `seq` | key | |
| `fee_code` | ref code | processing, insurance, valuation, legal verification, CERSAI, credit bureau, account monitoring, documentation / client visit, stamp duty |
| `amount` | DECIMAL(18,2) NULL | |
| `fee_percent` | DECIMAL(9,4) NULL | (`percent` is a reserved word in SQL Server) |
| `basis` | ref code | of loan amount / of limit |
| `frequency` | ref code | one-time / recurring |
| `payable_to` | ref code | lender / third party |
| `gst_extra` | BIT | "+ GST" / "+ applicable taxes" |
| `include_in_apr` | BIT | Default from the fee code |

### `dm_sanction_existing_facility`: rows (NEW TABLE)

`sanction_id`, `seq`, `facility_name`, `limit_amount` DECIMAL(18,2), `outstanding_amount` DECIMAL(18,2),
`as_of_date` DATE. Feeds the "existing facilities" table in the SL.

### `dm_sanction_condition`: rows (NEW TABLE)

`sanction_id`, `seq`, `kind` (specific / precedent / subsequent / covenant), `condition_text` NVARCHAR(2000), `due_date` DATE,
`status` (open / met / waived). Feeds "Specific Condition" (SL) and conditions precedent (LA).

### Security: existing tables plus 2 columns

| Field | Used in | Status |
|---|---|---|
| Primary / collateral security description | SL, LA, DH | NEW COL `dm_sanction_security.document_description` NVARCHAR(2000) (not `description`: that name is the bureau security description, so the bureau files would pick it up). Primary vs collateral is the existing `security_classification` |
| Security value | | EXISTS `security_value` |
| Hypothecated assets (schedule to the deed), one row per asset **(owner)** | DH | EXISTS `dm_sanction_nesl_security` (migration 030): already one row per asset with `asset_type`, `asset_id` (serial / registration no.), `description`, `security_value`, `charge_type`, `cersai_id`. NEW COL `location` NVARCHAR(200). The name says NeSL, but it becomes the sanction's asset list for every type; a rename is not allowed (ADR 0005), so a view `vw_sanction_security_asset` gives it a neutral name |

### Guarantors: existing table plus 8 columns

`dm_sanction_guarantor` already has name, PAN, CIN, address, mobile, telephone, fax and birth date. Personal vs
corporate is `related_type`; `seq` orders them (Guarantor 1, 2, 3 …).

| Field | Used in | Status |
|---|---|---|
| Email | CG | NEW COL `email` NVARCHAR(200) |
| S/o, D/o, W/o, C/o | GA | NEW COL `relative_type` (ref code), `relative_name` NVARCHAR(200) |
| Designation | GA | NEW COL `designation` NVARCHAR(100) |
| Constitution (corporate guarantor) | CG | NEW COL `legal_constitution` (ref code, same list as `dm_sanction`) |
| Relationship with the applicant | LA | NEW COL `relationship_to_borrower` NVARCHAR(100) |
| Guarantee amount | CG | NEW COL `guarantee_amount` DECIMAL(18,2); empty = full loan amount |
| Board resolution date | CG | NEW COL `board_resolution_date` DATE |
| Age ("aged XX years") | GA | DERIVED from `birth_date` at execution date |
| "Presently XXXX of XXXX" | GA | DERIVED: guarantor type + borrower name **(owner)** |

### Derived at generation

Amount in lakhs, amounts in words (Indian numbering), total fee, guarantor age, "Presently … of …", and the **APR**.

**APR (provisional, owner 2026-12-23):** the annualised internal rate of return of the net amount (sanctioned
amount minus the upfront fees with `include_in_apr`, with GST where `gst_extra`) against the EMI schedule
(`emi_count` × `emi_amount`, by `dm_sanction.payment_frequency`): APR = (1 + periodic IRR)^periods per year − 1, in the
style of the RBI Key Fact Statement. To be checked against a real rarfincare KFS when the owner shares one. The
value used is stored with the generated document.

### Ref lists (new `ref_code` groups)

`loan_type`, `facility`, `interest_type`, `fee_code`, `fee_basis`, `fee_frequency`,
`fee_payable_to`, `condition_kind`, `relative_type` (asset types already exist for NeSL).

### Template clean-up (LOS L3, not schema)

1. Most placeholders in CG, DH and GA, the LA schedules and parts of the SL are plain `XXXX` text. They become named
   placeholders.
2. One name per field: today `Processing_Fee` / `Processing_Fees`, `Borrower_Name` / `Name_of_the_borrower_`,
   `Executed_date` / `Executed_Date_` / `Date_of_execution` and others differ between templates.
3. Fixed guarantor slots (`Guarantor_1/2`, `Personal_Guarantee_1/2/4`) become a repeating row per guarantor.
4. Lender details (name, address) stay fixed text in the templates.

## Summary of schema changes

- **4 new customer tables:** `dm_sanction_terms`, `dm_sanction_fee`, `dm_sanction_existing_facility`,
  `dm_sanction_condition` (plus the LOS workflow tables from ADR 0005, prefix `los_`).
- **13 new nullable columns:** `dm_sanction` 3, `dm_sanction_security` 1, `dm_sanction_nesl_security` 1,
  `dm_sanction_guarantor` 8.
- **Terms per sanction vs per account:** `dm_sanction_terms` holds the terms *as sanctioned* (LOS).
  `dm_sanction_account` keeps the per-account static fields from the LMS (amount, rate, tenure, EMI per disbursed
  account); LMS wins for those in Submissions (ADR 0005 point 16).
- Nothing dropped, renamed or narrowed: Submissions is unaffected (ADR 0005 rules).
- Migration numbers are given when the PRs are written (ADR 0005 foundation first, from 035).

## Who writes these fields (migration 038, owner 2026-12-25)

- The new tables and the 13 new columns are kept by the LOS only. An upload never writes them
  (`canonical.master.apply.LOS_ONLY`), and Submissions does not read them: the bureau files do not change.
- A sanction created or changed in the LOS is **kept by the LOS**: an upload holds it back (`KEPT_BY_LOS`, with the
  message to change it on its Sanctions page), so a workbook can never overwrite what the LOS holds. Excel stays the
  one-time history load (ADR 0005).
- Code lists (loan type, facility, fee, …) are free text for now; they become dropdowns when the client's lists are
  agreed.

## Open

- APR method to be confirmed against a real KFS (owner will share).
- Whether the borrower needs more than one authorised signatory (a list table instead of two columns).
