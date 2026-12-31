-- Ask Credit to fix (owner 2026-12-31, #253): a Submissions user asks the Credit team to fix a sanction. A request
-- stays OPEN until a credit checker approves a change to that sanction (change_request_id) or someone closes it by
-- hand with a note. Adds a table only (ADR 0005 rules). Run in SSMS from the release's migrations.zip (it records
-- itself). No BEGIN/COMMIT.
CREATE TABLE automn.sanction_fix_request (
	fix_request_id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(30) NOT NULL,
	sanction_id BIGINT NOT NULL,
	field NVARCHAR(100) NULL,                    -- the field that is wrong, when the user knows it
	note NVARCHAR(1000) NOT NULL,                -- what is wrong
	state NVARCHAR(10) NOT NULL,                 -- OPEN / CLOSED
	raised_by NVARCHAR(100) NOT NULL,
	raised_at DATETIME2 NOT NULL,
	closed_by NVARCHAR(100) NULL,
	closed_at DATETIME2 NULL,
	close_note NVARCHAR(500) NULL,
	change_request_id BIGINT NULL,               -- the approved LOS change that closed it
	PRIMARY KEY (fix_request_id),
	FOREIGN KEY (sanction_id) REFERENCES automn.dm_sanction (sanction_id)
);
CREATE INDEX ix_sanction_fix_request_sanction ON automn.sanction_fix_request (sanction_id, state);
