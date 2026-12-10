# Commercial pack: changes

Every change to this type's rule and format files (`codes.yaml`, `excel_layout.yaml`, `layout.yaml`,
`requirements.yaml`, `rules.yaml`) is a new version here, newest first. The checksum is checked by
`bureau_core/tests/test_pack_versions.py`; each generated file records the version (`out_file.pack_version`).
A change goes live on the day it is deployed.

## 2026.7 (2026-12-10) — checksum 8a4c57ca40c4

AS telephone (owner 2026-12-10): split into STD code (field 13) and number(s) (field 14), as in the manually built file
the CIC accepted: `0674-3137080` -> `0674` | `3137080`. A later number with the same STD code drops it
(`0674-3137080,0674-2303999` -> `0674` | `3137080,2303999`); a value without `-` stays whole in field 14.

## 2026.6 (2026-12-10) — checksum b4c568256fb7

CR field 15 (owner 2026-12-10): the asset class from the LMS (0001 standard, 0006-0008 SMA-0/1/2, 0012 NPA ...), as
in the manually built file the CIC accepted, instead of days past due written as 1nnn. Days past due as 1nnn is
written only when an account has no asset class.

## 2026.5 (2026-12-09) — checksum 938fddd6ebe5

Layout versions (owner 2026-12-09): `layout.yaml` now has a `versions:` toggle (known: pre-3.10, 3.10).
Active is **pre-3.10**, the layout of the manually built file the CIC accepted cleanly. Compared with 2026.4, each line
drops the fields UCRF 3.10 added: HD 7 filler, CR 44-45 (UFCE amount and date), GS 38 (Udyam number) and TS 4 filler.
These fields were always blank in our files. Moving to 3.10 later means setting `active: "3.10"` plus a new entry here.

## 2026.4 (2026-12-09) — checksum 888eeb9295ee

One borrower set per loan account (owner 2026-12-09): every CR gets its own BS, AS and RS before it, so the file reads
BS-AS-RS-CR-GS-SS for each account. Before, the accounts of one sanction shared one BS. The BS count in TS now equals
the CR count.

## 2026.3 (2026-12-06) — checksum f0af539332ec

Business category MSME and SME (new canonical values, owner 2026-12-06) are reported as 01 and 02, as the NBFC's
reference file maps them. No other change.

## 2026.2 (2026-12-06) — checksum fba539574628

Legal constitution LLP (new canonical value, owner 2026-12-06: NeSL reports it apart) is reported as 40, partnership,
as the NBFC's reference file maps it. No other change: the file is unchanged for every other value.

## 2026.1 (2026-11-27) — checksum 7b2a22fb40da

First versioned pack: the rules and the file layout as released before pack versions (up to migration 024).
