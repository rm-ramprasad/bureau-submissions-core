# LOS L1 go-live on rarfincare: change and approve existing sanctions

For the owner. About 1 hour, plus the try-out with one maker and one checker from the credit team. Nothing here
creates or deletes an Azure resource. Until step 4 nobody sees anything new; step 4 can be undone at any time
(switch the module off: the data stays).

## 1. Release

1. On GitHub, **Releases → Draft a new release**, tag the next version from `main`, publish. The Release workflow
   builds `function.zip`, `function-los.zip`, `web.zip` and `migrations.zip`, and the notes list the new migrations:
   **035, 036, 037**.
2. **Actions → Publish**: the version, client `rarfincare`. Because `installs/rarfincare/install.json` lists
   `"modules": ["los"]`, rarfincare gets the package with the LOS.

## 2. SSMS: the migrations, in order

From the **new release's** `migrations.zip` (never from the repository folder), in rarfinmisdb with the admin login:

1. `035_sanction_status_and_change_requests.sql`: sanction status (every sanction becomes Approved), version number,
   the table of changes waiting for approval.
2. `036_change_log_request.sql`: links each logged change to its approved request.
3. `037_los_user_role.sql`: the credit roles table.

Each script records itself. Then check snapshot reads are on (it should return **1**; Azure SQL has it on by default):

```sql
SELECT is_read_committed_snapshot_on FROM sys.databases WHERE name = DB_NAME();
```

If it returns 0, stop and tell me before going on.

## 3. Deploy and check nothing changed for submissions

1. In the deployment repository, **Actions → Deploy**: the version, confirm, `mark_applied` **037**.
2. Validate one recent date for **Commercial** and **Consumer**, as usual. The record counts must match the last
   run for the same date: every sanction is Approved, so submissions read exactly what they read before.

## 4. Switch the LOS on and give roles

1. **Admin settings → Modules**: tick **Loan origination (LOS)**, with a reason.
2. Ask the two try-out users to sign in once (users appear after their first sign-in).
3. **Admin settings → Credit roles (LOS)**: give one user **Credit maker** and the other **Credit checker**.

The menu now shows **Approvals** and the How-to page has a **Change a sanction** section.

## 5. Try-out (maker and checker from the credit team)

Pick a commercial sanction with a harmless field to change and change back (for example a contact person's name).

| # | Who | Do | Expect |
|---|---|---|---|
| 1 | Maker | Sanctions → the sanction → **Change**; edit one field and one row (e.g. an address line); **Send for approval** | "Sent for approval (request N)"; the page says a change is waiting |
| 2 | Maker | Open the sanction again | The saved values are unchanged; **Change** is not offered |
| 3 | Checker | **Approvals** (count shows 1) → the request | Each field as *Was* → *Becomes* |
| 4 | Checker | **Send back** with a comment | Maker sees it under **My changes** with the comment |
| 5 | Maker | Send the change again; Checker **Approve** | "Approved: request N is saved"; the sanction shows the new values |
| 6 | Either | The sanction's **History** tab | "LOS change #N, made by …, approved by …" |
| 7 | Maker | Give themselves Checker too (you, in Admin), then try to approve their own next change | Refused: another checker approves it |
| 8 | You | Change the value back the same way, then validate one date for Commercial | Counts as in step 3 |

Tell me anything that looks wrong (a screenshot helps): these screens were first tried here, in this step.

## 6. Way back

- **Screens only:** Admin settings → Modules → switch the LOS off. Pending changes stay waiting; nothing is lost.
- **Code:** deploy the previous release. Migrations 035–037 only added columns and tables, so the previous release
  runs on them unchanged.
