-- NeSL Commercial, step 4b (owner 2026-12-06): NeSL takes its snapshot into the same L3 tables as Commercial (same
-- source: the customer tables + the LMS; only the file differs). New columns, empty for the other types:
-- - c_account: the NeSL LMS procedure's loan details (automn.lms_cr_nesl_commercial, through
--   views/position.sql vw_pos_nesl_commercial) and the sanction's NeSL fields (Sanction sheet).
-- - c_security: one entity for both security sheets (owner 2026-12-06, option 1: the rows cannot be matched, so they
--   are kept apart): security_source SS / NESL_SECURITY and the NeSL_Security columns. dm_sanction_security (SS rows)
--   gets the same columns, as it is typed like c_security (they stay empty there: NeSL_Security rows are in
--   dm_sanction_nesl_security, migration 030).
-- Run in SSMS from the release's migrations.zip (it records itself), THEN run views/position.sql. No BEGIN/COMMIT.
ALTER TABLE automn.c_account ADD
	sanction_reference VARCHAR(100) NULL,
	product_name VARCHAR(255) NULL,
	nature_of_credit VARCHAR(20) NULL,
	lending_arrangement VARCHAR(40) NULL,
	fund_type VARCHAR(20) NULL,
	business_unit VARCHAR(40) NULL,
	secured_status VARCHAR(20) NULL,
	principal_outstanding NUMERIC(20, 2) NULL,
	net_payoff_amount NUMERIC(20, 2) NULL,
	interest_due NUMERIC(20, 2) NULL,
	charges_due NUMERIC(20, 2) NULL,
	account_closed VARCHAR(3) NULL,
	npa_date DATE NULL,
	nesl_asset_class VARCHAR(4) NULL,
	sma_category VARCHAR(4) NULL,
	repayment_frequency_text VARCHAR(20) NULL,
	industry_category VARCHAR(4) NULL,
	contact_email VARCHAR(255) NULL,
	contact_phone VARCHAR(255) NULL,
	contact_person_name VARCHAR(100) NULL,
	creditor_rm_email VARCHAR(100) NULL,
	nesl_debt_subtype VARCHAR(40) NULL,
	last_acknowledgement_date DATE NULL;

ALTER TABLE automn.c_security ADD
	security_source VARCHAR(20) NULL,
	charge_created_date DATE NULL,
	charge_type VARCHAR(40) NULL,
	asset_type VARCHAR(40) NULL,
	security_type_text VARCHAR(100) NULL,
	security_category VARCHAR(40) NULL,
	asset_id VARCHAR(100) NULL,
	description VARCHAR(1000) NULL,
	roc_charge_id VARCHAR(50) NULL,
	cersai_id VARCHAR(50) NULL,
	remarks VARCHAR(300) NULL;

ALTER TABLE automn.dm_sanction_security ADD
	security_source NVARCHAR(20) NULL,
	charge_created_date DATE NULL,
	charge_type NVARCHAR(40) NULL,
	asset_type NVARCHAR(40) NULL,
	security_type_text NVARCHAR(100) NULL,
	security_category NVARCHAR(40) NULL,
	asset_id NVARCHAR(100) NULL,
	description NVARCHAR(1000) NULL,
	roc_charge_id NVARCHAR(50) NULL,
	cersai_id NVARCHAR(50) NULL,
	remarks NVARCHAR(300) NULL;
