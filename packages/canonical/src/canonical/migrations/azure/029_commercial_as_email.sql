-- Commercial AS sheet (owner 2026-12-04): the workbook has 'Filler2' and 'Email ID' where 'Fax Area Code' and
-- 'Fax Number(s)' were. Email ID is the borrower's e-mail (reported, views/commercial.sql); Filler2 is not loaded.
-- The fax columns of the AS staging table go (RS and GS keep theirs). Run in SSMS from the release's migrations.zip
-- (it records itself), THEN views/commercial.sql. No BEGIN/COMMIT (the runner wraps the file).
ALTER TABLE automn.stg_commercial_as ADD email_id NVARCHAR(1000) NULL;
ALTER TABLE automn.stg_commercial_as DROP COLUMN fax_area_code, fax_number_s;
