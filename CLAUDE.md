# CLAUDE.md

Credit bureau submission files for NBFCs: cloud-neutral layers (uv workspace under `packages/`) in thin per-cloud
shells. Design: `docs/requirements.md`. Plan and status: `docs/PLAN.md` and the GitHub issues.

## Rules

- **Layers** (enforced by `lint-imports`): `shell_*` → `los` (optional module, ADR 0005) → `app` → `sources` → `canonical` → `bureau_core`;
  `clientconfig` stands alone. Cloud SDKs (`azure.*`, `boto3`) only in `shell_*`.
- **Workflow:** one branch and PR per numbered step (owner decision 2026-11-06), strictly in order; PR with the template filled in, CI green.
  The owner (a data engineer, not a web developer) does not review code: each PR opens with **Decide / Risk / Merge
  if CI is green** in plain words, details folded away. The owner squash-merges; never merge, never push to `main`.
  Reference the issue (`Closes #N`). Verification: CI, golden files, the Database job, `/code-review` on risky PRs,
  and a parity report (old app vs new on the same inputs) before go-live.
- **Behaviour changes need the owner's OK.** Ports keep behaviour; golden files stay byte-identical. A changed
  bureau file is stated in the PR with the reason. Gaps found in the reference behaviour become `known-gap` issues
  (and an `xfail` test), not silent fixes.
- **Data:** no workbooks, CSVs or real data in git (gitignored + pre-commit). CI uses synthetic fixtures built in
  code; workbook tests are marked `workbook` and run locally with `BSC_WORKBOOK_DIR` set to the input templates.
- **No secrets** in the repo; never read `.env*` or `local.settings.json`. The real database is reached only by the
  owner, running scripts prepared here.
- **Never** create, change or delete cloud resources; infrastructure is written as code for review.
- **Types:** strict mypy for new code. No module is exempt from type errors (the ported-module baseline was cleared, #12); never add an `ignore_errors` override.
- **Coverage gate:** `fail_under` in `pyproject.toml`, never lowered.

## Commands

```
uv sync                                   # Python 3.14, all packages editable, dev tools
uv run pytest --cov                       # tests + coverage gate
uv run ruff check . && uv run ruff format --check . && uv run mypy packages && uv run lint-imports
REGENERATE_GOLDEN=1 uv run pytest packages/bureau_core   # only for an intended, reviewed output change
BSC_WORKBOOK_DIR=/workspace/test-workbooks uv run pytest -m workbook
```

## Reference code

The previous app (`submission-azure-functionapp`, never in git) was retired on 2026-11-26. Its backup is the owner's
OneDrive zip `submission-azure-functionapp-archive-2026-11-26.zip` (no secrets): its `CLAUDE.md` and `docs/` hold
the domain rules (cycles, workbook handling, views, file formats), plus the unported `infra/` Bicep, `clients/` YAML
and `mock_data/`. Ask the owner for it; do not recreate the folder.

The test workbooks hold real client data: they live outside every repository in `/workspace/test-workbooks/` and are
never committed.
