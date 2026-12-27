---
name: pipeline-stage
description: >-
  Enforce Hinds Finance Dashboard pipeline-gate commit trailers, per-role file
  boundaries, and check commands for planner, test-author, implementer,
  reviewer, and no-spec small-fix stages. Use whenever executing a single SDLC
  stage on a feature or fix branch.
---

# Pipeline Stage Guardrails (`scripts/check_pipeline.py`)

Follow these exact rules so `pipeline-gate` (`.github/workflows/pipeline.yml`)
and CI (`.github/workflows/ci.yml`) pass on the first run.

## Universal Rules (Every Stage)

1. **Absolute worktree paths & no live data:** Use the worktree's absolute path
   for every command. Never read, copy, edit, or commit live
   `~/hinds-finance-dashboard/data/finance.db`, `.env`, or
   `scripts/seed_category_rules.py`, and never use port `8010`.
2. **Valid `Pipeline-Role:` trailer on every commit:** Put the role on the last
   line of the commit message:
   ```sh
   git commit -m "Short imperative summary" -m "Pipeline-Role: <role>"
   ```
   A plain `git merge origin/main` with no conflicts or edits needs no role; a
   merge that resolves conflicts must carry a valid `Pipeline-Role:` and only
   modify files allowed for that role.
3. **Never approve or apply owner labels:** Never add `spec-approved` or
   `no-spec`, never approve a PR, and never merge a PR.

## Allowed Files & Requirements by Role

| Role (`Pipeline-Role:`) | May modify | Required outputs & checks |
|---|---|---|
| `planner` | Only `specs/NNN-name.md` (never `specs/000-template.md`) | Copy structure from `specs/000-template.md`. Include numbered `## Acceptance criteria` and `## Planner's choices the owner can change` (decisions, not open questions). Commit first on `feat/NNN-name` and open a Draft PR whose body includes `Spec: specs/NNN-name.md`. |
| `test-author` | Only `tests/acceptance/` | Inputs: **spec only**. Make **exactly one** commit adding `tests/acceptance/test_NNN_*.py`. Test through the HTTP API `client` fixture. Confirm `.venv/bin/python -m pytest tests/acceptance/test_NNN_*.py` exits `1` with at least one `failed` test (not only `error`). After this commit, the spec and `tests/acceptance/` are frozen. |
| `implementer` | Anything **except** `specs/`, `tests/acceptance/`, `.github/`, `scripts/check_pipeline.py` | Inputs: **spec + tests**. Use `Orchestrator` / `gemini-4-helium-medium`; fan out parallel `gemini-4-helium-medium` subagents across disjoint files (e.g., `backend/`, `frontend/`, `tests/`) when a feature cleanly splits, otherwise run a single loop (never two workers editing the same file). Pass `.venv/bin/pre-commit run --all-files`, `.venv/bin/python -m pytest -q`, mypy (`backend/auth.py backend/database.py`), and >=90% diff coverage on changed `backend/` lines. Mark PR ready for review. |
| `reviewer` | Only `tests/` outside `tests/acceptance/` (or `--allow-empty`) | Inputs: **spec + diff + worktree files**. Run agentic Google `gemini-4-hydrogen-high` as primary (falling back to OpenRouter if Gemini quota is low; always a distinct model from the implementer and test author). Post a PR review whose **first line** is literally `Blocking findings: N` or `No blocking findings`. Once nothing blocks, push one `Pipeline-Role: reviewer` commit **after** the last implementer commit (`git commit --allow-empty` if no new tests were added). |
| `verifier` | Only `specs/NNN-name.verification.md` and `specs/NNN-name.verification/` | Follow the `pipeline-verifier` skill. Commit **after** the last implementer commit. |

## Small Fixes (`no-spec` Label on Issue)

When the owner adds `no-spec` to an issue at intake:
- Put `Closes #NNN` in the PR description so GitHub links the issue under
  "Development".
- Do **not** touch `.github/`, `scripts/check_pipeline.py`, `specs/`, or
  `tests/acceptance/`.
- If changing `backend/`, include a test change under `tests/` that **fails**
  on the base commit (`origin/main`) and passes with the fix.

## Pre-Push Self-Check

Before pushing any stage commit, verify locally:
```sh
git log -n 5 --format="%h %s | %(trailers:key=Pipeline-Role,valueonly)"
git show --stat HEAD
.venv/bin/pre-commit run --all-files
.venv/bin/python -m pytest -q
```
