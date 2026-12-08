-- NeSL Commercial (2026-12-08): NeSL's segments are words (DEBTOR, GUARANTOR, LOAN, SECURITY), not the credit
-- bureaus' 2-4 letter tags, so a NeSL validation failed saving its findings (String data, right truncation).
-- Widen the segment of the rules and findings from 4 to 16 characters.
-- Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT.
ALTER TABLE automn.validation_rule ALTER COLUMN segment NVARCHAR(16) NULL;
ALTER TABLE automn.validation_finding ALTER COLUMN segment NVARCHAR(16) NULL;
