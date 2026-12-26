-- LOS, one security list (owner 2026-12-25, #237): in the LOS a security is one row of dm_sanction_security holding
-- both the Security (SS) fields and the NeSL Security fields (the NeSL columns were added by migration 032). Rows the
-- LOS writes carry security_source 'LOS'. This adds the asset location (LOS only, for the documents) to that table.
-- dm_sanction_nesl_security stays: sanctions written only by uploads keep their NeSL rows there.
-- Adds only (ADR 0005 rules). Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT.
ALTER TABLE automn.dm_sanction_security ADD location NVARCHAR(200) NULL;
