-- NeSL Commercial, step 4e-2 (owner 2026-12-06): NeSL is a receiver with its own bureau profile (bureau NESL). Its
-- member ID is the NBFC's PAN; the creditor's other details, until now the Admin setting "NeSL creditor", move to the
-- profile. Empty for the other bureaus.
-- Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT.
ALTER TABLE automn.bureau_profile ADD
	creditor_name NVARCHAR(200) NULL,
	gstin NVARCHAR(15) NULL,
	billing_address NVARCHAR(500) NULL,
	contact_email NVARCHAR(100) NULL;
