# Data layers: tables and how data moves

This page is the single reference for every table in the app's database (schema `automn`), the layer it
belongs to, and how rows get in, change and leave. The design behind it is ADR 0002
([docs/adr/0002-data-load-and-adapters.md](adr/0002-data-load-and-adapters.md)).

```
L0 Sources ──► L1 Staging ──► L2a Customer tables ─┐
(workbooks,    (every upload,  (latest customer    ├─► L3 Snapshot ──► L4 Output files
 LMS procs)     kept as is)     details)            │   (frozen per      (bureau files,
                       LMS ──► L2b Account position ┘    request)          fingerprints)
```

## What "canonical" means

The **canonical model** is one set of field names and code values (party, account, guarantor, security, …)
that belongs to no workbook and no bureau format. It is defined in
`packages/bureau_core/src/bureau_core/model.yaml`. The L3 snapshot tables (`c_*`) hold exactly that shape,
and L2a / L2b hold the same fields in their own tables. Workbook labels are turned into canonical values on the way
in (through `ref_code_translation.label`); each bureau's codes are produced on the way out. A submission type such as
Consumer, Commercial or NeSL reads only canonical data (L2a + L2b, copied into L3), never a workbook or another
bureau's format.

## Tables per layer

| Layer | What it holds | Tables |
|---|---|---|
| **L0 Sources** | Data outside the app | The uploaded workbooks; the LMS procedures `dbo.usp_GetConsumerSubmissionCR` and `dbo.usp_GetCommercialSubmissionCR` |
| **L1 Staging** | Every upload, row for row as in the sheet; append only (the history) | `stg_consumer`; `stg_commercial_sanction`, `stg_commercial_bs`, `stg_commercial_as`, `stg_commercial_rs`, `stg_commercial_gs`, `stg_commercial_ss`, `stg_commercial_cd`, `stg_commercial_nesl_security`; `stg_lms_position` (LMS figures uploaded as a file, for a client without an LMS connection) |
| | Upload bookkeeping | `input_load` (one row per upload: file, type, uploader, status, stage), `input_issue` (upload check findings), `input_save_item` (rows not saved, with the reason), `input_check_policy` (the NBFC's upload check settings) |
| **L2a Customer tables** | Latest customer details: the newest upload wins | `dm_sanction` (one per sanction: its borrower), `dm_sanction_holder` (consumer co-borrowers / guarantors), `dm_sanction_identifier`, `dm_sanction_phone`, `dm_sanction_email`, `dm_sanction_address`, `dm_sanction_guarantor` (GS), `dm_sanction_relationship` (RS), `dm_sanction_security` (SS), `dm_sanction_cheque` (CD), `dm_sanction_account` (loan accounts, link to the LMS); `dm_change_log` (every overwritten value) |
| **L2b Account position** | LMS figures per account per date | `lms_cr_consumer`, `lms_cr_commercial` (procedure results saved per request date), `lms_cr_fetch` (one row per fetch); view `vw_pos_account_position` over `vw_pos_lms_consumer`, `vw_pos_lms_commercial`, `vw_pos_upload` |
| **L3 Snapshot** | Frozen input for one request | `extract_snapshot` (header: type, as-of date, status, row counts, view fingerprint); `c_party`, `c_party_identifier`, `c_party_phone`, `c_party_email`, `c_party_address`, `c_account`, `c_account_holder`, `c_account_history`, `c_guarantor`, `c_relationship`, `c_security`, `c_cheque_dishonour` (`c_party_relative`, `c_borrower_group`, `c_extension_attribute` for other types); `snapshot_code_translation` (the codes as they were) |
| | Request adjustments | `submission_adjustment` (exclusions and overrides set on a request), `snapshot_adjustment` and `snapshot_adjustment_effect` (the ones frozen into a snapshot, and the rows they hit) |
| **L4 Output** | The generated files | `out_file` (name, SHA-256 fingerprint, size, record count; the file itself is in file storage), `out_submission` (marked as submitted, by whom) |
| *Reference* | Codes and labels, used by all layers | `ref_code`, `ref_code_translation` (workbook labels and each format's output codes), `ref_code_group`, `ref_state_pin`, `tenant` |

The views `vw_consumer_*` and `vw_commercial_*` map staging rows to canonical fields on their way from L1 into L2a.
They are SQL files under `packages/canonical/src/canonical/migrations/azure/views/`, run in SSMS (deploy does not apply
them).

## How rows get in, change and leave

### L1 Staging: insert only

- An upload gets a new `input_load` row (`load_id`). Each sheet's rows are inserted into its `stg_*` table with
  `load_id` and `source_row` (the Excel row number) as the key.
- Staged rows are **never updated or deleted** by a later upload. Uploading a corrected workbook creates a new
  `load_id`; the earlier rows stay. This is the full history of what was sent.
- The only removal is the retention job (`app/ops/retention.py`): it deletes old staged rows and marks the
  `input_load` header PURGED. Retention is **off** for rarfincare (owner decision: keep everything).

### L2a Customer tables: overwrite by key, with a change log

Saving an upload (`canonical/master/apply.py`, after the upload checks pass and the uploader confirms the preview):

| Table | Key | What happens |
|---|---|---|
| `dm_sanction` | `sanction_ref_key` (sanction reference, upper case, letters and digits only) | **New key → INSERT** with `first_load_id` = `last_load_id` = this upload. **Existing key → compare every field**: if any differs, UPDATE the row (`last_load_id`, `updated_at`) and write one `dm_change_log` row per changed field (old value, new value, upload). If nothing differs, the row is not touched. A blank in the upload **clears** the field (the newest upload wins completely). |
| `dm_sanction_account` | `account_number` | Same as `dm_sanction`. |
| Lists: `dm_sanction_holder`, `_identifier`, `_phone`, `_email`, `_address`, `_guarantor`, `_relationship`, `_security`, `_cheque` | the sanction | **Replaced as a whole per sanction**: the stored list is compared with the upload's list. If they differ, the sanction's rows are DELETED and the upload's rows INSERTED, and one `dm_change_log` row (field `*list*`) records the old and new list. If they are the same, nothing is written. |

- **Nothing is deleted from L2a by an upload.** A sanction that is missing from a later workbook stays as it was;
  only the sanctions in the upload are touched. (`is_active` exists for a future "closed" rule; nothing sets it to
  false today.)
- If an upload would clear many previously filled values, the save goes ahead with a warning ("Is the file
  complete?"); the old values are in `dm_change_log`.
- The Customers page shows L2a and its History tab reads `dm_change_log`.

**Change data capture.** There is no database CDC feature (no SQL Server CDC, no triggers, no SCD2 history rows).
Changes are captured by the app at save time:
1. L1 keeps every upload as it was (full history of inputs).
2. `dm_change_log` keeps every overwritten field and every replaced list, with the upload that changed it and when.
3. Each L3 snapshot keeps the data as it was used for a file.

So "what did we report in November, and why is it different now?" is answered by the November snapshot (L3),
`dm_change_log` (what changed since) and the uploads in L1 (where each change came from).

### L2b Account position: replaced per date

- At request time the LMS procedure runs for the request's date (`canonical/lms_cr.py`). Its rows replace that
  date's rows in `lms_cr_consumer` / `lms_cr_commercial` (DELETE for the date, then INSERT), so a re-run picks up
  the LMS's latest figures. Every run is logged in `lms_cr_fetch`.
- `vw_pos_account_position` is a view, so it always shows what those tables (or an LMS file upload) hold.

### L3 Snapshot: built once per request, never edited

When a request is validated (`app/pipeline/views.py`, `sources/extract.py`):
1. An `extract_snapshot` row is created (status BUILDING) for the request's batch, type and as-of date. Only one
   snapshot can exist per batch, tenant and type.
2. For each canonical entity, one `INSERT … SELECT` copies rows into its `c_*` table with the `snapshot_id`. The
   SELECT reads L2a (customer tables) joined to L2b (the LMS position for the as-of date), through the type's views.
   Commercial: the LMS accounts of the date joined to the uploaded sanctions; an LMS account whose sanction is not
   in the customer tables is left out and reported (`LMS.NO_SANCTION`).
3. The request's adjustments (exclude a loan or borrower, override an amount) are frozen into
   `snapshot_adjustment` and applied inside the same SELECT, so they never change L2a or L2b.
4. Status becomes EXTRACTED (row counts recorded), then VALIDATED after the rule checks. A snapshot with no records
   fails with the reason instead of producing an empty file.

Rows in a snapshot are **never updated**. New customer data or new adjustments need a new validation, which builds
a new snapshot. A failed snapshot is deleted and rebuilt when its request is retried. Retention (off for rarfincare)
would delete the `c_*` rows and keep the header as PURGED.

### L4 Output: one row per file

- Each generated file is written to file storage and gets an `out_file` row (name, SHA-256 fingerprint, size,
  records). Generating again from the same validated snapshot gives a new file and a new `out_file` row.
- "Mark as submitted" adds an `out_submission` row. Files are never deleted (owner decision 2026-11-06).

## Same approach for every type

Consumer and Commercial both follow this path today. NeSL Commercial (planned) uses the same layers: the NeSL
fields of the Commercial workbook are saved to L2a, the NeSL LMS procedure feeds L2b, and the NeSL file is built
from an L3 snapshot.
