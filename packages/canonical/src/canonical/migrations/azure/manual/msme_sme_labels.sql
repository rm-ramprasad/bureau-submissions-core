-- MSME / SME labels (owner 2026-12-06, NeSL step 3c): the commercial workbook's Business Category words 'MSME' and
-- 'SME' for the new canonical values MSME and SME (commercial file 01 / 02, NeSL MEDM / SMAL). Without a label an
-- upload with them is stopped as an unknown label.
-- One-off, run by hand in SSMS (admin login, rarfinmisdb) AFTER the deploy that seeds the new rows.
-- Only fills a label that is empty, and never one already used by another value of the list. Safe to run again.
UPDATE t SET label = l.label
OUTPUT inserted.submission_type, inserted.code_list, inserted.code, inserted.output_code, inserted.label
FROM automn.ref_code_translation t
JOIN (VALUES (N'MSME', N'MSME'), (N'SME', N'SME')) l(code, label) ON l.code = t.code
WHERE t.submission_type = 'COMMERCIAL' AND t.code_list = 'business_category'
  AND NULLIF(LTRIM(RTRIM(t.label)), '') IS NULL
  AND NOT EXISTS (SELECT 1 FROM automn.ref_code_translation o
                  WHERE o.submission_type = t.submission_type AND o.code_list = t.code_list AND o.code <> t.code
                    AND UPPER(LTRIM(RTRIM(o.label))) = l.label);

-- Check: the whole list, Commercial and NeSL Commercial.
SELECT submission_type, code, output_code, label
FROM automn.ref_code_translation
WHERE code_list = 'business_category' AND submission_type IN ('COMMERCIAL', 'NESL_COMMERCIAL')
ORDER BY submission_type, output_code;
