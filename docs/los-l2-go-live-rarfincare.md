# LOS L2 go-live on rarfincare: create sanctions on screen

For the owner. About 30 minutes, plus a try-out with one maker and one checker from the credit team. Nothing here
creates or deletes an Azure resource. L1 is live (see `los-go-live-rarfincare.md`); L2 adds no migration after 038,
which you ran with L2-1.

What L2 adds: **New sanction** on Sanctions (credit makers), the **Terms & documents (LOS)** tab, the upload's checks
on every sanction sent or approved, and the **Not disbursed** list.

## 1. Release and deploy

1. On GitHub, **Releases → Draft a new release**, tag the next version from `main`, publish. The notes list no new
   migration (the last is 038).
2. **Actions → Publish**: the version, client `rarfincare`.
3. In the deployment repository, **Actions → Deploy**: the version, confirm, `mark_applied` **038**.
4. Validate one recent date for **Commercial**, as usual. The record counts must match the last run for that date.

## 2. Try-out (maker and checker from the credit team)

Use a reference number that cannot be a real one, for example `TEST/LOS/001`.

| # | Who | Do | Expect |
|---|---|---|---|
| 1 | Maker | Sanctions → **New sanction**; type `TEST/LOS/001` and only the borrower's name; **Send for approval** | Not sent: the problems are listed above the tabs (for example the legal constitution, an address) |
| 2 | Maker | Fill in what the list names, one address with state and PIN, and the Terms tab (date, amount); **Send for approval** | Sent, or warnings listed (for example Credit type empty); a second click sends; you land on **My changes** |
| 3 | Maker | New sanction again with `TEST-LOS-001` | Refused: the reference is taken (punctuation does not count) once step 4 is approved; before that, "already has a change waiting" |
| 4 | Checker | **Approvals** → the request → **Approve** | "Approved"; the sanction is on Sanctions with its Terms tab filled in |
| 5 | Either | **Not disbursed** in the menu | `TEST/LOS/001` is listed with its date and amount; the page shows the latest LMS date |
| 6 | Maker | Open `TEST/LOS/001` → **Change**; edit a term; send; Checker approves | The History tab names maker and checker |
| 7 | Maker | Open it → **Cancel sanction**; Checker approves | It is cancelled: gone from Not disbursed, never reported |
| 8 | You | Validate one date for Commercial | Counts as in step 1: the test sanction is not in the file |

Tell me anything that looks wrong (a screenshot helps), and the field and formatting changes you noted.

## 3. Way back

- **Screens only:** Admin settings → Modules → switch the LOS off. Pending requests stay waiting; nothing is lost.
- **Code:** deploy the previous release; nothing in the database changed with L2-2 to L2-5.

## Still open after L2

- Field and formatting changes on the form (owner, to send).
- Code lists for loan type, facility and fee type (rarfincare's lists turn the free-text fields into drop-downs).
- The APR method checked against a real Key Fact Statement.
- Who owns which fields, Credit or Submissions (decided later).
- Next milestone: **L3 documents** (Word templates, then PDF).
