-- LOS L3-3/L3-4 (owner 2026-12-25): Word templates for sanction documents, and every document made from one.
-- A template is uploaded on the Admin page; a new upload of the same name is a new version (old versions are kept,
-- so a document always names the exact file it was made from). Every generated document is kept (owner: keep
-- copies) with who made it, when, from which template version and sanction version, and the values it used.
-- Adds only (ADR 0005 rules). Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT.
CREATE TABLE automn.los_template (
	template_id INT NOT NULL IDENTITY,
	tenant_id NVARCHAR(30) NOT NULL,
	name NVARCHAR(200) NOT NULL,                 -- e.g. Sanction Letter
	version INT NOT NULL,                        -- 1, 2 ... per name
	file_name NVARCHAR(200) NOT NULL,
	file_uri NVARCHAR(1000) NOT NULL,
	sha256 CHAR(64) NOT NULL,
	per_guarantor BIT NOT NULL,                  -- uses {{ guarantor.* }}: made once per guarantor
	placeholders NVARCHAR(max) NULL,             -- JSON: the placeholders it uses
	is_active BIT NOT NULL,                      -- the latest version of a name in use; 0 = retired
	note NVARCHAR(1000) NULL,
	uploaded_by NVARCHAR(100) NOT NULL,
	uploaded_at DATETIME2 NOT NULL,
	PRIMARY KEY (template_id),
	CONSTRAINT uq_los_template_version UNIQUE (tenant_id, name, version)
);
CREATE TABLE automn.los_document (
	document_id BIGINT NOT NULL IDENTITY,
	tenant_id NVARCHAR(30) NOT NULL,
	sanction_id BIGINT NOT NULL,
	template_id INT NOT NULL,
	guarantor_seq INT NULL,                      -- the guarantor, for a per-guarantor template
	sanction_row_version INT NOT NULL,           -- dm_sanction.row_version the values were read at
	file_name NVARCHAR(300) NOT NULL,
	file_uri NVARCHAR(1000) NOT NULL,
	sha256 CHAR(64) NOT NULL,
	apr DECIMAL(9,2) NULL,                       -- the APR printed (ADR 0006: kept with the document)
	data NVARCHAR(max) NOT NULL,                 -- JSON: every value the document was filled with
	made_by NVARCHAR(100) NOT NULL,
	made_at DATETIME2 NOT NULL,
	PRIMARY KEY (document_id),
	FOREIGN KEY (sanction_id) REFERENCES automn.dm_sanction (sanction_id),
	FOREIGN KEY (template_id) REFERENCES automn.los_template (template_id)
);
CREATE INDEX ix_los_document_sanction ON automn.los_document (sanction_id);
