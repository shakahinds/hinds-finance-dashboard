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
| 1 | Intake | Backlog | Owner | ROADMAP.md | Issue; for a small fix, `no-spec` on the issue |
| 2 | Spec | Spec | Planner (Google — Gemini Neon High) | Issue, code | `specs/NNN-name.md` from `specs/000-template.md`, committed first on branch `feat/NNN-name`; draft PR saying `Spec: specs/NNN-name.md` |
| 3 | Tests | Ready | Test author (Google — Gemini Carbon High, different model from planner) | Spec only | One commit adding `tests/acceptance/test_NNN_*.py`; the tests must fail |
| 4 | Build | In progress | Implementer (Google — Orchestrator / Gemini Helium Medium, parallel workers on disjoint files when beneficial) | Spec, tests | Code commits; the PR leaves draft |
| 5 | Review | Review | Adversarial reviewer (Google — Gemini Hydrogen High primary; automatic OpenRouter fallback if Gemini quota is low or dispatch fails) | Spec, diff, repo | PR review whose first line is `Blocking findings: N` or `No blocking findings`; any new tests go in `tests/`, outside `tests/acceptance/` |
| 6 | Verify | Verify | Verifier (Google — Gemini Neon Medium) | Spec, running app on demo data | `specs/NNN-name.verification.md`: each acceptance criterion with pass or fail and a screenshot or response |
| 7 | Merge | Done | Owner | All of the above | Approve the pull request, which merges it; then restart the :8010 server |

**Every commit names its stage** with a trailer on the last line of its
message, for example `git commit -m "Add RSU markers" -m "Pipeline-Role: implementer"`.
Each role may touch only its own files:

| `Pipeline-Role:` | May change |
|---|---|
| `planner` | Its spec, `specs/NNN-name.md` |
| `test-author` | `tests/acceptance/` |
| `implementer` | Anything except `specs/`, `tests/acceptance/`, `.github/`, and `scripts/check_pipeline.py` |
| `reviewer` | `tests/` outside `tests/acceptance/`. The commit goes in once nothing blocks, after the last implementer commit; a review with no new tests is an empty commit (`--allow-empty`) |
| `verifier` | `specs/NNN-name.verification.md` and `specs/NNN-name.verification/` for screenshots. Each criterion the spec numbers gets a line that starts, in the first column, with its number and PASS or FAIL, such as `3. **PASS** ...`; one that could not be checked is a FAIL. Totals and prose are not read |

Rules the `pipeline-gate` check enforces:

- **The owner approves the spec** by adding the `spec-approved` label. No build
  work starts without it. The gate asks GitHub who added the label and counts
  it only when the owner did; the same goes for `no-spec`.
- **Every commit has a valid role and stays inside that role's files.** A merge
  that is exactly git's own merge of its parents needs no role: bring a branch
  up to date with GitHub's "Update branch" or a plain `git merge`. A merge that
  settles a conflict or edits anything names a role and is checked on the files
  it changed, like any other commit.
- **One spec per pull request.** The gate takes the spec from the files the
  pull request changes (the template doesn't count), and the description names
  it (`Spec: specs/NNN-name.md`).
- **Exactly one commit touches `tests/acceptance/`**, and its tests must fail
  against the code at that commit. After that, nobody edits them. If a test is
  wrong, the owner sends the work back to stage 3.
- **The spec is frozen once the acceptance tests exist.** A wrong spec goes back
  to the owner, who restarts at stage 2.
- **Only the owner changes the gate** (`.github/`, `scripts/check_pipeline.py`),
  in a pull request that carries the owner's `no-spec` label.
- **No merge before review and verification:** one reviewer commit, and one
  verifier commit that wrote the verification report, must come after every
  implementer commit, so each stage has seen all the code that merges,
  together. The gate reads only the report's verdict lines, and every
  criterion the spec numbers needs one.
- **Small fixes skip the pipeline with the owner's `no-spec` label**, in one of
  two places. On the **issue**, at intake: the pull request that closes it
  (`Closes #N` in the description, so GitHub lists the issue under
  "Development") skips the spec and stage gates, but it may not change the
  gate, `specs/`, or `tests/acceptance/`, and if it changes `backend/` it must
  change a test under `tests/` that fails on the code it branched from. The
  gate checks that such a test exists and fails first, not that it covers the
  fix; the owner's reading of the diff judges that. On the **pull request**
  itself: every gate is skipped. That is the only way to change the gate, and
  it suits anything else the owner has read, such as a typo.

Not checked by a machine: **the implementer and the reviewer never use the same
model** (Stage 5 runs agentic Google `Gemini Hydrogen (High)` as primary —
distinct from the `Gemini Helium (Medium)` implementer and `Gemini Carbon (High)`
test author — with automatic OpenRouter fallback if Gemini quota is low). The
orchestrator picks the models and records them on the issue.

Test through the HTTP API with the `client` fixture, as the existing tests do,
so that a missing feature fails on an assertion, not an import error.

## The owner's part

The pipeline needs the owner at three points and nowhere else:

| When | The owner |
|---|---|
| Intake | Opens the issue. Moving a feature's card to **Spec** starts it; adding `no-spec` to a small fix's issue starts that. |
| Spec | Reads the spec and adds `spec-approved` to the pull request. |
| Merge | Reads the verification report, or a small fix's diff, and approves the pull request. Where the repository allows auto-merge, that merges it once the checks pass; otherwise the owner merges. |

So that those three are enough:

- **A spec carries decisions, not questions.** The planner decides everything
  it can and lists, under "Planner's choices the owner can change", each choice
  the owner might want different and what the other choice would change.
  `spec-approved` accepts them. The planner asks before finishing only when the
  answer changes what the feature is for.
- **Agents never approve.** They don't add `spec-approved` or `no-spec`, approve
  a pull request, or merge one. The gate ignores a label the owner didn't add,
  and `main` takes only the owner's approval (`.github/CODEOWNERS`).

## The conductor

One thread, the conductor, moves each issue through the stages. It starts each
stage as a fresh thread with that stage's inputs, passes findings between
stages, and moves the issue's card. It writes no spec, test, code, review, or
verification report, and it makes none of the owner's decisions. It acts as
soon as the result is on the pull request, without asking the owner:

| When | The conductor |
|---|---|
| The owner moves a card to **Spec** | Starts the planner |
| The owner adds `spec-approved` | Brings the branch up to date with `main` and starts the test author |
| The acceptance tests are pushed and fail the way the gate requires | Starts the implementer |
| The build is pushed and `lint`, `test`, and `secrets` pass | Starts the reviewer |
| The review says `Blocking findings: N` | Sends the findings to the implementer, then the fixes to the same reviewer |
| The review says `No blocking findings` | Starts the verifier |
| The verification report marks a criterion FAIL | Sends it to the implementer, then the fix back through review |
| Every criterion is PASS and every check passes | Brings the branch up to date, turns on auto-merge, and asks the owner to approve |
| The owner adds `no-spec` to an issue | Starts one implementer for the fix, then asks the owner to approve its pull request |

It stops and asks the owner when a stage reports that the spec or an acceptance
test is wrong, when the same finding survives two rounds of fixes, or when a
step would touch the main checkout, the live data, or the :8010 server.

## Accounts and working directories

- Agents act on GitHub as `shakahinds-bot`. On the Mac mini, `gh` is signed in
  as the bot, and this repository's git config pushes with the bot's key and
  commits under its name. The bot opens every pull request, because GitHub
  doesn't let the owner approve one that the owner's account opened. Never use
  another account's token or key.
- Give every command your worktree's absolute path as its working directory. A
  relative path can resolve to the main checkout, which runs the live dashboard.
