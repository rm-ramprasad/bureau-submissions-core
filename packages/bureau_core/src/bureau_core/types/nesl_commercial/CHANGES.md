# NeSL Commercial pack: changes

Every change to this type's rule and format files (`codes.yaml`, `excel_layout.yaml`, `layout.yaml`,
`requirements.yaml`, `rules.yaml`) is a new version here, newest first (see commercial/CHANGES.md).

## 2026.4 (2026-12-06) — checksum 195be302e187

Messages only: a debt sub-type or security type that is not a NeSL value is written in the file as given (as the
file builder does), not left blank.

## 2026.3 (2026-12-06) — checksum 3e5e114c8522

Basic rule pack (step 4c): debtor PAN missing and loan number missing reject the loan; no Registered Office address,
a debt sub-type or security type that is not a NeSL value, and a loan without NeSL securities are warnings. Required
columns: debtor name, loan number. The owner's NeSL rule list follows as new versions.

## 2026.2 (2026-12-06) — checksum c209250102bf

MSME sub-type: MSME reported as MEDM and SME as SMAL (owner 2026-12-06).

## 2026.1 (2026-12-06) — checksum 2e15bd871b35

Code lists only (step 3a): legal constitution (T1, LLP as LLP), MSME sub-type (T2), debt sub-type, security type (T7).
The type stays planned until its file builder (step 4).
