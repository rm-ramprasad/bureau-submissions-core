# Types for the AWS product only

Submission type folders that are **not** in the Azure product. Each folder holds a type's whole definition (the
`bureau_core` files: `type.yaml`, `codes.yaml`, `requirements.yaml`, `rules.yaml`, `layout.yaml`, `CHANGES.md`, and
the upload files: `inputs.yaml`, `input_checks.yaml`). It sits outside `packages/`, so the Azure build never ships it
and `deploy/check_package.py azure` refuses it.

- `mfi/`: UCRF MFI 3.3.1 (ADR 0003). Moved here 2026-11-29 (owner: not applicable on Azure, AWS later).

The tests load this folder through `SUBMISSIONS_TYPE_PATH` (root `conftest.py`), so the shared engine features these
types use stay tested. The AWS shell will list it in `SUBMISSIONS_TYPE_PATH` (or package it) when it is built.
