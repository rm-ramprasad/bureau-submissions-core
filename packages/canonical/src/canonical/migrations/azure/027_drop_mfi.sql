-- MFI out of the Azure product (owner 2026-11-29: not applicable on Azure, AWS later; its type folder moved to
-- types/aws/mfi): drops the MFI source views (views/mfi.sql, deleted) and the MFI upload tables (migration 018).
-- Kept: c_party_relative and c_borrower_group (migration 016; the shared data model still has them) and the MFI
-- columns 016 added to existing tables (owner: ignore them). Their rows are none: MFI never ran on rarfincare.
-- Stops (nothing changed) if any MFI request, snapshot, upload or adjustment exists: the pages could not list them
-- once MFI is gone, so tell Open Terrace first. MFI's settings rows (bureau profiles, rules, codes) are removed.
-- Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT (the runner wraps the file).
IF EXISTS (SELECT 1 FROM automn.submission_request WHERE submission_type = 'MFI')
    OR EXISTS (SELECT 1 FROM automn.extract_snapshot WHERE submission_type = 'MFI')
    OR EXISTS (SELECT 1 FROM automn.input_load WHERE submission_type = 'MFI')
    OR EXISTS (SELECT 1 FROM automn.submission_adjustment WHERE submission_type = 'MFI')
    THROW 50027, '027_drop_mfi: MFI requests, snapshots, uploads or adjustments exist. Nothing was changed; send this message to Open Terrace.', 1;
DELETE FROM automn.bureau_profile WHERE submission_type = 'MFI';
DELETE FROM automn.validation_rule WHERE submission_type = 'MFI';
DELETE FROM automn.validation_parameter WHERE submission_type = 'MFI';
DELETE FROM automn.validation_policy WHERE rule_id LIKE 'MFI.%';
DELETE FROM automn.input_check_policy WHERE submission_type = 'MFI';
DELETE FROM automn.ref_code_translation WHERE submission_type = 'MFI';
DELETE FROM automn.ref_code_group WHERE submission_type = 'MFI';
DROP VIEW IF EXISTS automn.vw_mfi_borrower_group;
DROP VIEW IF EXISTS automn.vw_mfi_party_address;
DROP VIEW IF EXISTS automn.vw_mfi_party_email;
DROP VIEW IF EXISTS automn.vw_mfi_party_phone;
DROP VIEW IF EXISTS automn.vw_mfi_party_identifier;
DROP VIEW IF EXISTS automn.vw_mfi_party_relative;
DROP VIEW IF EXISTS automn.vw_mfi_party;
DROP VIEW IF EXISTS automn.vw_mfi_account_holder;
DROP VIEW IF EXISTS automn.vw_mfi_account;
DROP VIEW IF EXISTS automn.vw_mfi_member;
DROP VIEW IF EXISTS automn.vw_mfi_loan;
DROP VIEW IF EXISTS automn.vw_mfi_group_latest;
DROP VIEW IF EXISTS automn.vw_mfi_stg_latest;
DROP TABLE IF EXISTS automn.stg_mfi_group;
DROP TABLE IF EXISTS automn.stg_mfi_loan;
