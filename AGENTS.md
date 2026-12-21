# Hinds Finance Dashboard: guidance for agents

A local FastAPI + SQLite app (`backend/`) with a single-page frontend
(`frontend/index.html`), served on http://127.0.0.1:8010 by `run_server.sh`.
It holds a real family's finances.

## Never touch real data

- `data/finance.db` and `.env` in the main checkout (`~/hinds-finance-dashboard`)
  are the live family data and login PINs. Do not read, copy, edit, or commit them.
- Work in a git worktree or a cloud checkout. Neither has a database, so create
  a fake household with `.venv/bin/python scripts/seed_demo_db.py` (login
  `shaka` / `demo`). The script refuses to overwrite an existing database.
- Tests use a temporary database per test (`tests/conftest.py`). Keep it that way.

## Setup and checks

```sh
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pre-commit install          # ruff lint + format, blocks .db/.env commits
.venv/bin/python -m pytest -q         # all tests
.venv/bin/python -m uvicorn backend.main:app --port 81NN   # 8100 + issue number; never 8010
```

CI (`.github/workflows/ci.yml`) runs the same checks plus a secret scan, type
checks, at least 90% coverage on changed lines, and the demo database build.
The pipeline gates in `scripts/check_pipeline.py` run separately
(`.github/workflows/pipeline.yml`, check `pipeline-gate`) from main's copy of
the script, so a pull request can't change the rules it is judged by. `main`
only accepts pull requests that pass all of them.

## Development pipeline

Each feature is a GitHub issue on the **Hinds Dashboard SDLC** project board and
moves through these stages. Each stage is a fresh agent that works only from
the listed inputs, never from another agent's conversation. Record the model
used for each stage in a comment on the issue.

| # | Stage | Board column | Role and model family | Inputs | Output |
|---|---|---|---|---|---|
| 1 | Intake | Backlog | Owner | ROADMAP.md | Issue |
| 2 | Spec | Spec | Planner (Anthropic) | Issue, code | `specs/NNN-name.md` from `specs/000-template.md`, committed first on branch `feat/NNN-name`; draft PR saying `Spec: specs/NNN-name.md` |
| 3 | Tests | Ready | Test author (OpenAI) | Spec only | One commit adding `tests/acceptance/test_NNN_*.py`; the tests must fail |
| 4 | Build | In progress | Implementer (Anthropic) | Spec, tests | Code commits; the PR leaves draft |
| 5 | Review | Review | Adversarial reviewer (OpenAI, different model from the test author) | Spec, diff | PR review with findings; any new tests go in `tests/`, outside `tests/acceptance/` |
| 6 | Verify | Verify | Verifier (Google) | Spec, running app on demo data | `specs/NNN-name.verification.md`: each acceptance criterion with pass or fail and a screenshot or response |
| 7 | Merge | Done | Owner | All of the above | Merge, then restart the :8010 server |

**Every commit names its stage** with a trailer on the last line of its
message, for example `git commit -m "Add RSU markers" -m "Pipeline-Role: implementer"`.
Each role may touch only its own files:

| `Pipeline-Role:` | May change |
|---|---|
| `planner` | Its spec, `specs/NNN-name.md` |
| `test-author` | `tests/acceptance/` |
| `implementer` | Anything except `specs/`, `tests/acceptance/`, `.github/`, and `scripts/check_pipeline.py` |
| `reviewer` | `tests/` outside `tests/acceptance/`; a review with no new tests is an empty commit (`--allow-empty`) |
| `verifier` | `specs/NNN-name.verification.md` (each criterion marked PASS or FAIL) and `specs/NNN-name.verification/` for screenshots |

Rules the `pipeline-gate` check enforces:

- **The owner approves the spec** by adding the `spec-approved` label. No build
  work starts without it.
- **Every commit has a valid role and stays inside that role's files.**
- **Exactly one commit touches `tests/acceptance/`**, and its tests must fail
  against the code at that commit. After that, nobody edits them. If a test is
  wrong, the owner sends the work back to stage 3.
- **The spec is frozen once the acceptance tests exist.** A wrong spec goes back
  to the owner, who restarts at stage 2.
- **Only the owner changes the gate** (`.github/`, `scripts/check_pipeline.py`),
  in a `no-spec` pull request.
- **No merge before review and verification:** the branch needs a reviewer
  commit and a verifier commit, and the verification file must record no FAIL.
- Small fixes that don't need the pipeline (typos, dependency bumps) get the
  `no-spec` label from the owner, which skips these gates. Agents never add
  `spec-approved` or `no-spec`.

Not checked by a machine: **the implementer and the reviewer never come from
the same model family.** The orchestrator picks the models and records them on
the issue.

Test through the HTTP API with the `client` fixture, as the existing tests do,
so that a missing feature fails on an assertion, not an import error.
