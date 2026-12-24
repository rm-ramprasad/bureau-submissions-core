-- ADR 0005, the LOS write service: every value an approved LOS change writes is in the change log, linked to its
-- change request (who made it, who approved it, when). Rows the LOS writes carry load_id 0 (not an upload).
-- Adds only (ADR 0005 rules). Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT.
ALTER TABLE automn.dm_change_log ADD change_request_id BIGINT NULL;
