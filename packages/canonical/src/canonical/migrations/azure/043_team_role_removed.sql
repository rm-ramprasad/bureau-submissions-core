-- Team roles from Entra groups (owner 2027-01-02, #268): at each sign-in a member of a team's group gets both roles of
-- that team (granted_by 'group'). A role an administrator took away by hand on the Admin page is kept here, so the
-- sign-in never gives it back; ticking it again on the Admin page deletes the row. Adds a table only (ADR 0005 rules).
-- Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT.
CREATE TABLE automn.team_role_removed (
	username NVARCHAR(50) NOT NULL,
	role NVARCHAR(30) NOT NULL,
	removed_by NVARCHAR(100) NOT NULL,
	removed_at DATETIME2 NOT NULL,
	PRIMARY KEY (username, role),
	FOREIGN KEY (username) REFERENCES automn.app_user (username)
);
