-- ADR 0005 (owner 2026-12-23), LOS foundation: the customer tables hold approved data only.
-- - dm_sanction.status: APPROVED (every sanction saved so far, and an LOS sanction once approved) or CANCELLED.
--   Submissions reads APPROVED sanctions only. Existing rows become APPROVED through the default.
-- - dm_sanction.row_version: +1 on every write to the sanction or its lists, so an LOS change made on an older
--   version is refused at approval.
-- - los_change_request: a maker's new sanction or change, waiting for a checker; one open request per sanction.
-- Adds only (ADR 0005 rules). Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT.
ALTER TABLE automn.dm_sanction ADD
	status NVARCHAR(20) NOT NULL CONSTRAINT df_dm_sanction_status DEFAULT 'APPROVED',
	row_version INT NOT NULL CONSTRAINT df_dm_sanction_row_version DEFAULT 1;

CREATE TABLE automn.los_change_request (
	change_request_id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(30) NOT NULL,
	sanction_ref_key NVARCHAR(100) NOT NULL,      -- the sanction's key (a new sanction's too)
	sanction_id BIGINT NULL,                      -- empty for a new sanction
	kind NVARCHAR(20) NOT NULL,                   -- NEW / CHANGE / CANCEL
	state NVARCHAR(20) NOT NULL,                  -- PENDING / APPROVED / REJECTED / WITHDRAWN
	base_row_version INT NULL,                    -- dm_sanction.row_version the maker saw
	changes NVARCHAR(max) NOT NULL,               -- JSON: per table and field, the old and the new value
	maker NVARCHAR(100) NOT NULL,
	made_at DATETIME2 NOT NULL,
	checker NVARCHAR(100) NULL,
	checked_at DATETIME2 NULL,
	checker_comment NVARCHAR(1000) NULL,
	PRIMARY KEY (change_request_id),
	FOREIGN KEY (sanction_id) REFERENCES automn.dm_sanction (sanction_id)
);
CREATE UNIQUE INDEX uq_los_change_request_pending ON automn.los_change_request (tenant_id, sanction_ref_key)
	WHERE state = 'PENDING';
CREATE INDEX ix_los_change_request_state ON automn.los_change_request (tenant_id, state);
