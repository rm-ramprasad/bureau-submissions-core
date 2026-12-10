# Commercial pack: changes

Every change to this type's rule and format files (`codes.yaml`, `excel_layout.yaml`, `layout.yaml`,
`requirements.yaml`, `rules.yaml`) is a new version here, newest first. The checksum is checked by
`bureau_core/tests/test_pack_versions.py`; each generated file records the version (`out_file.pack_version`).
A change goes live on the day it is deployed.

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
