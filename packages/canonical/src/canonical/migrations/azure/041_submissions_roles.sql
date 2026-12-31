-- Team roles (owner 2026-12-31, #249): Submissions maker and Submissions checker join the credit roles in
-- automn.los_user_role (the table holds every team role; the name stays, ADR 0005 adds only). So that nothing changes
-- on release day, every existing user who is not an administrator gets both Submissions roles; administrators hold
-- everything anyway. Take them away on the Admin page from Credit-only users before access is enforced (#250).
-- Adds rows only. Run in SSMS from the release's migrations.zip (it records itself). No BEGIN/COMMIT.
INSERT INTO automn.los_user_role (username, role, granted_by, granted_at)
SELECT u.username, r.role, 'migration 041', SYSUTCDATETIME()
FROM automn.app_user u
CROSS JOIN (VALUES ('SUBMISSIONS_MAKER'), ('SUBMISSIONS_CHECKER')) AS r (role)
WHERE u.is_admin = 0
  AND NOT EXISTS (SELECT 1 FROM automn.los_user_role x WHERE x.username = u.username AND x.role = r.role);
