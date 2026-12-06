-- NeSL Commercial, step 1 (owner 2026-12-06): the NeSL fields of the commercial workbook are saved to the customer
-- tables, so the NeSL file is built from them (never from the workbook).
-- - dm_sanction: the Sanction sheet's Nesl Indicator (as written), Contact Person Name, Creditor RM Email,
--   NeSL Debt subtype and Date of Last Acknowledgement (Date Of Suit Filing is suit_date already).
-- - dm_sanction_nesl_security: the NeSL_Security sheet's rows per sanction (replaced as a list, like SS).
-- Run in SSMS from the release's migrations.zip (it records itself), THEN run views/commercial.sql (its sanction-level
-- views give these fields to the upload save). No BEGIN/COMMIT (the runner wraps the file).
ALTER TABLE automn.dm_sanction ADD
	nesl_indicator NVARCHAR(20) NULL,
	contact_person_name NVARCHAR(100) NULL,
	creditor_rm_email NVARCHAR(100) NULL,
	nesl_debt_subtype NVARCHAR(40) NULL,
	last_acknowledgement_date DATE NULL;

CREATE TABLE automn.dm_sanction_nesl_security (
	sanction_id BIGINT NOT NULL,
	sanction_ref_key NVARCHAR(100) NOT NULL,
	seq INTEGER NOT NULL,
	charge_created_date DATE NULL,
	charge_type NVARCHAR(40) NULL,
	asset_type NVARCHAR(40) NULL,
	security_type NVARCHAR(40) NULL,
	security_category NVARCHAR(40) NULL,
	asset_id NVARCHAR(100) NULL,
	description NVARCHAR(1000) NULL,
	security_value NUMERIC(20, 2) NULL,
	valuation_date DATE NULL,
	roc_charge_id NVARCHAR(50) NULL,
	cersai_id NVARCHAR(50) NULL,
	remarks NVARCHAR(300) NULL,
	load_id BIGINT NOT NULL,
	PRIMARY KEY (sanction_id, seq),
	FOREIGN KEY(sanction_id) REFERENCES automn.dm_sanction (sanction_id)
);
