# LOS L3 go-live on rarfincare: sanction documents from Word templates

For the owner. About 30 minutes, plus a check of each document by the credit team. Nothing here creates or deletes
an Azure resource. L3 adds one migration, **039** (two new tables), and the `docxtpl` library in the LOS package.

What L3 adds:

- **Admin settings → Document templates (LOS):** upload, version and stop using Word templates.
- **Sanctions → Documents tab:** make a Word document for an approved sanction; every copy is kept.

PDF is not part of this go-live: open the file in Word and save it as PDF (L3-5 waits for a hosting decision).

## 1. Release and deploy

1. On GitHub, **Releases → Draft a new release**, tag the next version from `main`, publish. The notes list
   migration 039.
2. **Actions → Publish**: the version, client `rarfincare`.
3. In SSMS, from the new release's `migrations.zip`, run **`039_los_documents.sql`**. Check it made the two tables:
   `SELECT name FROM sys.tables WHERE name IN ('los_template', 'los_document')` returns two rows.
4. In the deployment repository, **Actions → Deploy**: the version, confirm, `mark_applied` **039**.
5. Validate one recent date for **Commercial**, as usual. The record counts must match the last run for that date.

## 2. Upload the five templates (you, as administrator)

On **Admin settings → Document templates (LOS)**, upload each file from
`/workspace/los-templates-converted/templates/` with this name:

| File | Name |
|---|---|
| `Sanction Letter.docx` | Sanction Letter |
| `Loan Agreement.docx` | Loan Agreement |
| `Deed of Hypothecation.docx` | Deed of Hypothecation |
| `Corporate Guarantee.docx` | Corporate Guarantee (shown as "Per guarantor") |
| `Guarantor Agreement.docx` | Guarantor Agreement |

Each upload should say "version 1 saved and in use". The templates are client documents: they stay out of git.

## 3. Try-out (credit maker or checker)

Use a real approved sanction with guarantors, terms and fees filled in, or the test sanction from the L2 try-out
before it is cancelled.

| # | Who | Do | Expect |
|---|---|---|---|
| 1 | Maker or checker | Sanctions → the sanction → **Documents** | The five templates are offered; no documents yet |
| 2 | Same | Pick **Sanction Letter** → **Make document** | A Word file downloads; it is listed with your name, template v1 and the sanction version |
| 3 | Same | Open it in Word next to the original template | Every value is filled in; nothing left as `{{ … }}` or XXXX; amounts, dates and words read right |
| 4 | Same | Pick **Corporate Guarantee** without a guarantor | Refused: "Choose the guarantor" |
| 5 | Same | Choose guarantor 1 → **Make document** | Filled for that guarantor; the list shows guarantor 1 |
| 6 | Same | Make the other three documents and check them | As in step 3 |
| 7 | You | Upload **Sanction Letter** again (same file) | "version 2"; the Documents tab now offers v2; the earlier document still says v1 |
| 8 | A user without a credit role | Documents → Make document | Refused: needs the Credit maker or Credit checker role |
| 9 | Maker | A cancelled sanction → Documents | "Documents are made for approved sanctions only" |

The credit team's open questions on the templates are in `/workspace/los-templates-converted/REVIEW.md`. A corrected
template is uploaded again under the same name; documents already made are not changed.

## 4. Way back

- **Screens only:** Admin settings → Modules → switch the LOS off. Templates and documents stay; nothing is lost.
- **Code:** deploy the previous release. 039 only added tables, which the older release ignores.

## Still open after L3

- The credit team's answers to `REVIEW.md` (signature dates, "Mr.", the Designation column, security value cells).
- **L3-5 PDF:** made in the app needs LibreOffice running beside it, a new piece of infrastructure (your decision).
- From before: field and formatting changes on the form; code lists for loan type, facility and fee; the APR checked
  against a real Key Fact Statement; field ownership (Credit or Submissions).
