-- LOS L1-2 (owner 2026-12-24): credit roles per app user, given on the Admin page. CREDIT_MAKER proposes sanctions
-- and changes; CREDIT_CHECKER approves or rejects them. One user may hold both (never checking their own change:
-- the write service refuses that). Adds only (ADR 0005 rules). Run in SSMS from the release's migrations.zip (it
-- records itself). No BEGIN/COMMIT.
CREATE TABLE automn.los_user_role (
	username NVARCHAR(50) NOT NULL,
	role NVARCHAR(30) NOT NULL,                   -- CREDIT_MAKER / CREDIT_CHECKER
	granted_by NVARCHAR(100) NOT NULL,
	granted_at DATETIME2 NOT NULL,
	PRIMARY KEY (username, role),
	FOREIGN KEY (username) REFERENCES automn.app_user (username)
);
