-- Commercial uploads at sanction level (owner 2026-12-04, #119): an upload is customer data only and never depends on
-- the LMS; every sheet is per Sanction Reference Number. The LMS (stored procedure, at request time) gives each
-- sanction's loan accounts (1:n).
-- - dm_sanction keeps the sanction's terms from the workbook (credit type, repayment frequency, branch codes, suit);
--   each loan account of the sanction takes them at request time.
-- - The workbook no longer has account numbers: Loan Account No leaves the Sanction sheet ("Column2") and the
--   NeSL_Security sheet; the Sanction sheet's "Column1" is now headed Customer Name (same staging column).
-- Run in SSMS from the release's migrations.zip (it records itself), THEN run views/commercial.sql (its views read the
-- staging tables changed here, and it adds the sanction-level views the upload save reads).
-- No BEGIN/COMMIT (the runner wraps the file).
ALTER TABLE automn.dm_sanction ADD
	account_type NVARCHAR(40) NULL,
	payment_frequency NVARCHAR(40) NULL,
	branch_code NVARCHAR(20) NULL,
	previous_branch_code NVARCHAR(20) NULL,
	suit_filed_status NVARCHAR(40) NULL,
	suit_reference NVARCHAR(50) NULL,
	suit_amount NUMERIC(20, 2) NULL,
	suit_date DATE NULL;
ALTER TABLE automn.stg_commercial_sanction DROP COLUMN loan_account_no;
ALTER TABLE automn.stg_commercial_nesl_security DROP COLUMN loan_account_no;
