# 5. LOS module and the shared database

Date: 2026-12-23 · Status: proposed · Decisions by the owner on 2026-12-23 marked **(owner)**

## Context

Submissions reads borrower data from the customer tables (`automn.dm_*`, ADR 0002 L2a), which today are filled by
Excel uploads. rarfincare wants its credit team to **create and correct sanctions in the app** and to **generate the
sanction documents** (sanction letter, loan agreement, deeds) from Word templates. That makes the app a loan
origination system (LOS): a system of record with no external APIs. Submissions then follows automatically.

Only rarfincare needs the LOS. Every other client stays Submissions only. In ADR 0004 terms the LOS is
`optional:los`.

## Decision

### One repository, one database

1. **The LOS lives in this repository** as its own package, `packages/los` **(owner)**. Open Terrace owns the code of
   both Submissions and the LOS **(owner)**. No fork, no second repository.
2. **One shared database and schema** (`automn`) **(owner)**. The LOS writes the same `dm_` tables Submissions reads;
   there is no second copy of borrower data.
3. **All DDL is in the one core migration series** (035 onward). **One data model:** every table that holds
   customer or sanction data is a customer table with the prefix `dm_`, whether the LOS or Submissions needs it
   (e.g. `dm_sanction_terms`) **(owner)**. Only the LOS *workflow* tables (change requests, templates, generated
   documents) are prefixed `los_`. All are created for every client and stay empty where the module is off. One
   `schema_migration` ledger, one `migrations.zip`, the same SSMS routine.
4. **One release covers both** **(owner)**: one tag, one `migrations.zip`; release notes have an "LOS" section.

### Rules for changing the shared database

| Change | Allowed |
|---|---|
| New table | Yes, reviewed in its PR **(owner)** |
| New column on an existing table | Yes **(owner)**. It must allow NULL or have a default |
| Drop a table or column that Submissions uses | **No (owner)** |
| Rename a table or column | No (a rename is a drop as far as Submissions is concerned) |
| Narrow a column (shorter, other type) | No. Widening is allowed |
| Change what an existing column means or how it is filled | No. Add a new column |
| Views (`views/*.sql`) | Same rules. Existing view columns stay; new ones go at the end |
| New constraint on an existing table (NOT NULL, unique, foreign key) | Only with the owner's review: it can make old data fail |
| Edit a migration that is already in a PR | No (standing rule) |

**Enforced in CI** (`canonical.migration_guard`, every migration after 034): on a table created by an earlier
migration it fails on `DROP TABLE`, `DROP COLUMN`, a rename (`sp_rename`), any `ALTER COLUMN` (widening is allowed,
as a listed exception) and a new `NOT NULL` column without a `DEFAULT`; `DROP VIEW` always fails. A reviewed exception
is a line in `migrations/azure/guard_exceptions.txt`; CI refuses a change to that file unless the PR carries the
label `db-override`, which only the owner adds. Every PR with a migration carries `db-change`.

### Who writes a sanction

5. **Excel upload becomes a one-time history load** per type **(owner)**: sanctions from before the LOS are loaded
   once through today's upload flow (checks and confirm screen) and become Approved. The upload for that type is then
   switched off: client setting `data_source: los` (next to `views` and `master`).
6. **After that, the credit team creates and corrects sanctions in the LOS only** **(owner)**. There are no Excel
   corrections.
7. **Every change needs a checker** **(owner)**, for new sanctions and for corrections. The maker can never be the
   checker; core enforces this, not only the screen.
8. **The `dm_` tables hold approved data only.** A maker's edit is stored as a pending change request
   (`los_change_request`: field-level old and new values, maker, time). The `dm_` tables are not touched until a
   checker approves; the change is then applied in one transaction. A rejected change goes back to the maker with a
   comment. One open change request per sanction.
9. **One core write service** (`canonical.master.changes`: propose, approve, reject, withdraw) writes approved
   changes; uploads keep `canonical.master.apply`. Both write the change log and raise `row_version`. The LOS never
   writes SQL to `dm_` tables directly. Rows the LOS writes carry `load_id` 0 (not an upload), and each change-log
   row links to its request (`dm_change_log.change_request_id`, migration 036).
9a. **An upload holds back a sanction with an open change request** **(owner 2026-12-24)**: that sanction is not
   saved, listed as PENDING_CHANGE (who made the change, when) on the review screen and the upload's details page;
   the rest of the file is saved. The save checks again as it writes; `row_version` catches anything left.

### What Submissions reads

10. **Submissions reads Approved sanctions only** **(owner)**. New column `dm_sanction.status` (migration 035):
    APPROVED or CANCELLED (called off before any account). Every existing row and every history-loaded row is
    APPROVED, so Submissions-only clients see no change. Draft and submitted sanctions exist only as change requests
    (`los_change_request`) until approval. There is no Closed status: closures come from the LMS position, so a
    closed loan is still reported.
11. **Snapshot reads:** the database gets `READ_COMMITTED_SNAPSHOT ON` **(owner)**, so an extract reads a consistent
    picture while the credit team edits. Azure SQL Database has it on by default; the owner confirms once in SSMS
    (`SELECT is_read_committed_snapshot_on FROM sys.databases WHERE name = DB_NAME()` gives 1).
12. **Edit conflicts:** `dm_sanction.row_version` (migration 035), one number per sanction: every write to the
    sanction or any of its lists adds 1 (uploads included). A change request keeps the version its maker saw; an
    approval whose sanction has moved on is refused with "reload". One number covers the sanction and its lists,
    which is simpler than a `rowversion` column on every table.
13. **History:** the existing `dm_change_log` records every applied change with maker, checker and time; the LOS
    shows it per field. (System-versioned temporal tables were considered; not needed while every change goes
    through change requests.)

### Code boundary

14. `packages/los` may import core packages; core packages never import `los` (import-linter contract, as ADR 0004
    point 3). The module registers its pages, menu items and roles at start-up.
15. Switched on per client (`modules: [los]` in client settings), off by default. The Publish workflow bundles `los`
    only for clients that have it. CI runs the suite with the module on and off.

### Ownership of data with the LMS

16. LMS wins for **position** fields (outstanding, DPD, account status: unchanged from ADR 0002). The LOS owns the
    **terms as sanctioned** (amount, rate, tenor, fees, conditions; ADR 0006).

### Retiring the source views (owner 2026-12-23)

The **source views** are `vw_consumer_*` and `vw_commercial_*` (`views/consumer.sql`, `views/commercial.sql`). They
read the uploaded workbooks (`stg_` tables) and the LMS CR tables. They have two jobs today:

- **(a) `data_source: views`:** a request reads them directly, with its own workbook upload on the Request page.
- **(b) The upload path into the customer tables:** `stg_` → source views → `sources.master_load` → `dm_`.

Not affected, and kept: the LMS position views (`vw_pos_*`, `views/position.sql`), the label and code views
(`vw_ref_*`), and the `stg_` tables (L1 history, append only).

| Step | Impact |
|---|---|
| 19. Every rarfincare type is on `data_source: master` | **Done:** the Admin page shows Consumer, Commercial and NeSL Commercial on "Customer tables" (owner, 2026-12-23) |
| 20. Remove mode (a) | Requests never take a workbook. Removed: `ViewsPipeline` (`app/pipeline/views.py`), `sources/views.py`, the in-request upload (`/api/inputs`), the "source views" choice on the Admin page; client config default becomes `master`. `master_parity` goes too (its job is done). Golden files stay byte identical: they are already proven on the customer-table path (`test_master_golden.py`) |
| 21. After the last history load (LOS L4), path (b) has no reader for that type | The source views stay in the database, unused and no longer maintained. A later migration may drop them with `db-override` once no type of any client uses them |

**Other clients:** a Submissions-only client still loads its customer tables through uploads (or a configured
mapping, ADR 0002), so path (b) as a *loader* stays in the product; only mode (a) goes.

### Planning

22. GitHub labels `track:submissions`, `track:los`, `track:core`, `ops`, `db-change`, `db-override`; milestones
    "Core – Shared DB foundation" and "LOS L1" to "LOS L4" **(owner)**. Submissions work for a client deadline goes
    before LOS work.
23. **Operations bar before LOS L2 goes live** **(owner)**: tested point-in-time restore, agreed uptime, role-based
    access to PII, a support path.

## Order of work

| Milestone | Contents |
|---|---|
| Core – Shared DB foundation | migration guard (CI); 035: `dm_sanction.status`, `rowversion` columns, `los_change_request`; core write service; `READ_COMMITTED_SNAPSHOT`; Submissions filters on Approved |
| LOS L1 – Change and approve existing sanctions | `packages/los`, module switch, roles (credit maker, credit checker), edit forms built from the field list, change requests, approval screen |
| LOS L2 – Create new sanctions | new sanction forms (ADR 0006 tables), same approval flow; operations bar |
| LOS L3 – Documents | template store, placeholder catalogue, Word generation, then PDF |
| LOS L4 – History load and Excel switch-off | one-time load per type, parity run, `data_source: los` |

## Open

- **Approval levels**: one checker assumed; levels by amount if rarfincare needs them.
- **Consumer sanctions**: they are keyed by account number today, which does not exist at sanction time. The LOS
  pilot is commercial; decide before consumer goes on the LOS.
- **PDF hosting**: Word to PDF needs LibreOffice headless, which the Functions plan cannot run. Options: a small
  container (cloud change, owner decision) or Word output only at first.

## Consequences

- Submissions-only clients get a few empty tables and nullable columns, and nothing else.
- A new LOS table needs a core migration and release first; the LOS code then uses it.
- The app becomes the system of record for rarfincare: downtime now blocks the credit team, hence point 23.
