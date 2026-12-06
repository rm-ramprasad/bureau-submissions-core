-- NeSL Commercial labels (owner 2026-12-06, step 3a): the words the commercial workbook uses for the NeSL code lists
-- (its NeSL Debt subtype and NeSL Security type columns, as the NeSL Reference File's Master Data lists them), and
-- 'LLP' for the new canonical value LLP of the commercial file (reported there as 40, partnership).
-- One-off, run by hand in SSMS (admin login, rarfinmisdb) AFTER the deploy that seeds the NESL_COMMERCIAL rows.
-- Only fills a label that is empty, and never one already used by another value of the same list: a label you set
-- yourself is kept. Safe to run again. Shows what it changed.
DECLARE @labels TABLE (submission_type NVARCHAR(20), code_list NVARCHAR(40), code NVARCHAR(40), label NVARCHAR(200));
INSERT INTO @labels VALUES
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'CCOD', N'Cash credit/Overdraft'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'DLON', N'Demand loan'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'TLON', N'Term loans'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'IBIL', N'Inland bills'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'PACK', N'Packing credit'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'EBIL', N'Export bills'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'BDIS', N'Bills discounted'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'LC', N'Letter of credit'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'GRNT', N'Guarantees'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'COBL', N'Co-acceptance of bills'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'FCNT', N'Foreign exchange contracts'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'INDR', N'Interest rate derivatives'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'ODRV', N'Other Derivatives'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'FLSE', N'Financial Leasing'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'FCTR', N'Factoring with Recourse'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'DBBO', N'Debentures/ Bonds'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'CP', N'Commercial papers'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'PUBD', N'Public Deposits'),
	(N'NESL_COMMERCIAL', N'nesl_debt_subtype', N'REAL', N'Real Estate Allottee (u/s 5(8)(f))'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'CSBL', N'Cash/Bullion/Bank Deposits'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'EQBO', N'Shares/ Bonds/ Securities'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'INVN', N'Inventory (Raw Material, WIP and Finished Goods)'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'ACRL', N'Accounts Receivable'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'OTCA', N'Other Current Assets'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'PLME', N'Plant & Machinery and Equipment'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'LNDB', N'Land & Buildings'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'OTFA', N'Other Fixed Assets'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'OTHA', N'Other Assets'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'AGCA', N'Aggregate of all Current Assets'),
	(N'NESL_COMMERCIAL', N'nesl_security_type', N'AGFA', N'Aggregate of all Fixed Assets'),
	(N'COMMERCIAL', N'legal_constitution', N'LLP', N'LLP');

UPDATE t SET label = l.label
OUTPUT inserted.submission_type, inserted.code_list, inserted.code, inserted.label
FROM automn.ref_code_translation t
JOIN @labels l ON l.submission_type = t.submission_type AND l.code_list = t.code_list AND l.code = t.code
WHERE NULLIF(LTRIM(RTRIM(t.label)), '') IS NULL
  AND NOT EXISTS (SELECT 1 FROM automn.ref_code_translation o
                  WHERE o.submission_type = t.submission_type AND o.code_list = t.code_list AND o.code <> t.code
                    AND UPPER(LTRIM(RTRIM(o.label))) = UPPER(LTRIM(RTRIM(l.label))));

-- Check: every row above with its label (an empty label means another value of the list already uses that word:
-- clear it there first, then run this again).
SELECT t.submission_type, t.code_list, t.code, t.output_code, t.label
FROM automn.ref_code_translation t
JOIN @labels l ON l.submission_type = t.submission_type AND l.code_list = t.code_list AND l.code = t.code
ORDER BY t.submission_type, t.code_list, t.code;
