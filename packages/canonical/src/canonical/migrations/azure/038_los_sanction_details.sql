-- LOS L2-1 (ADR 0006, owner 2026-12-25): the fields the sanction documents need, entered in the LOS when a sanction
-- is created or changed. Customer tables (dm_), kept by the LOS only: an upload never writes these columns or tables,
-- and Submissions does not read them, so bureau files do not change.
-- Adds only (ADR 0005 rules). Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT.
ALTER TABLE automn.dm_sanction ADD
	contact_person_designation NVARCHAR(100) NULL,
	authorised_signatory_name NVARCHAR(200) NULL,
	authorised_signatory_designation NVARCHAR(100) NULL;

ALTER TABLE automn.dm_sanction_guarantor ADD
	email NVARCHAR(200) NULL,
	relative_type NVARCHAR(40) NULL,
	relative_name NVARCHAR(200) NULL,
	designation NVARCHAR(100) NULL,
	legal_constitution NVARCHAR(40) NULL,
	relationship_to_borrower NVARCHAR(100) NULL,
	guarantee_amount NUMERIC(20, 2) NULL,
	board_resolution_date DATE NULL;

ALTER TABLE automn.dm_sanction_security ADD document_description NVARCHAR(2000) NULL;

ALTER TABLE automn.dm_sanction_nesl_security ADD location NVARCHAR(200) NULL;

CREATE TABLE automn.dm_sanction_terms (
	sanction_id BIGINT NOT NULL,
	sanction_ref_key NVARCHAR(100) NOT NULL,
	seq INTEGER NOT NULL,
	sanction_date DATE NULL,
	loan_type NVARCHAR(40) NULL,
	facility_name NVARCHAR(40) NULL,
	loan_purpose NVARCHAR(500) NULL,
	sanctioned_amount NUMERIC(20, 2) NULL,
	interest_rate NUMERIC(9, 4) NULL,
	interest_type NVARCHAR(40) NULL,
	tenor_months INTEGER NULL,
	repayment_terms NVARCHAR(1000) NULL,
	emi_count INTEGER NULL,
	emi_amount NUMERIC(20, 2) NULL,
	repayment_commencement NVARCHAR(200) NULL,
	disbursal_schedule NVARCHAR(500) NULL,
	prepayment_charges NVARCHAR(1000) NULL,
	delayed_payment_charges NVARCHAR(1000) NULL,
	travel_visit_charges NVARCHAR(500) NULL,
	overdue_interest NVARCHAR(500) NULL,
	place_of_execution NVARCHAR(100) NULL,
	jurisdiction NVARCHAR(100) NULL,
	agreement_date DATE NULL,
	execution_date DATE NULL,
	load_id BIGINT NOT NULL,
	PRIMARY KEY (sanction_id, seq),
	FOREIGN KEY (sanction_id) REFERENCES automn.dm_sanction (sanction_id)
);

CREATE TABLE automn.dm_sanction_fee (
	sanction_id BIGINT NOT NULL,
	sanction_ref_key NVARCHAR(100) NOT NULL,
	seq INTEGER NOT NULL,
	fee_code NVARCHAR(40) NULL,
	amount NUMERIC(20, 2) NULL,
	fee_percent NUMERIC(9, 4) NULL,
	basis NVARCHAR(40) NULL,
	frequency NVARCHAR(40) NULL,
	payable_to NVARCHAR(40) NULL,
	gst_extra BIT NULL,
	include_in_apr BIT NULL,
	load_id BIGINT NOT NULL,
	PRIMARY KEY (sanction_id, seq),
	FOREIGN KEY (sanction_id) REFERENCES automn.dm_sanction (sanction_id)
);

CREATE TABLE automn.dm_sanction_existing_facility (
	sanction_id BIGINT NOT NULL,
	sanction_ref_key NVARCHAR(100) NOT NULL,
	seq INTEGER NOT NULL,
	facility_name NVARCHAR(200) NULL,
	limit_amount NUMERIC(20, 2) NULL,
	outstanding_amount NUMERIC(20, 2) NULL,
	as_of_date DATE NULL,
	load_id BIGINT NOT NULL,
	PRIMARY KEY (sanction_id, seq),
	FOREIGN KEY (sanction_id) REFERENCES automn.dm_sanction (sanction_id)
);

CREATE TABLE automn.dm_sanction_condition (
	sanction_id BIGINT NOT NULL,
	sanction_ref_key NVARCHAR(100) NOT NULL,
	seq INTEGER NOT NULL,
	kind NVARCHAR(40) NULL,
	condition_text NVARCHAR(2000) NULL,
	due_date DATE NULL,
	status NVARCHAR(40) NULL,
	load_id BIGINT NOT NULL,
	PRIMARY KEY (sanction_id, seq),
	FOREIGN KEY (sanction_id) REFERENCES automn.dm_sanction (sanction_id)
);
