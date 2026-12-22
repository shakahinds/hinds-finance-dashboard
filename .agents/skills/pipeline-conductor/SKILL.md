---
name: pipeline-conductor
description: >-
  Coordinate a GitHub issue through the Hinds Finance Dashboard multi-agent SDLC
  pipeline as the Mac Mini conductor (shakahinds-bot). Use when asked to advance
  an issue or PR across stages, dispatch fresh stage threads, manage worktrees,
  or check pipeline status.
---

# Pipeline Conductor (`shakahinds-bot`)

Move each GitHub issue through the **Hinds Dashboard SDLC** stages using fresh,
isolated stage threads while requiring the owner (`shakahinds`) at only three
points: **Intake**, **`spec-approved`**, and **PR Approval**.

## Core Invariants

1. **Conductor never authors deliverables:** Never write specs, tests, code,
   reviews, or verification reports in the conductor thread. Always dispatch a
   fresh thread with only that stage's allowed inputs.
2. **Bot identity only:** Confirm `gh auth status` is `shakahinds-bot` before
   any GitHub write. `shakahinds-bot` opens every PR so the owner (`shakahinds`)
   can approve it.
3. **Absolute worktree paths & live-data isolation:**
   - Never run commands in or read from `~/hinds-finance-dashboard`, live
     `data/finance.db`, `.env`, `scripts/seed_category_rules.py`, or port `8010`.
   - Create per-issue worktrees from the bot clone (`~/bot-repos/hinds-finance-dashboard`)
     at an absolute path such as `/Users/<user>/bot-repos/wt-NNN-<slug>`.
   - Symlink the bot's clean venv into the worktree (`.venv` is gitignored):
     ```sh
     ln -s ../hinds-finance-dashboard/.venv /Users/<user>/bot-repos/wt-NNN-<slug>/.venv
     ```
4. **Cross-family model discipline (Antigravity-only: Anthropic + Google):**
   - Stage 2 Planner: Anthropic (`claude-opus-5-5-high`)
   - Stage 3 Test Author: Google (`gemini-4-carbon-high`, different family from
     Planner and Implementer)
   - Stage 4 Implementer: Anthropic (`claude-opus-5-5-high` or
     `claude-sonnet-5-5-high`)
   - Stage 5 Adversarial Reviewer: Google (`gemini-4-neon-xhigh`, **different
     model** from Test Author, and **never** the same model family as
     Implementer)
   - Stage 6 Verifier: Google (`gemini-4-neon-high`)
   - Record the model used for every stage in a comment on the issue.
5. **Never make owner decisions:** Never add `spec-approved` or `no-spec`, never
   approve a PR, and never manually merge a PR.

## State Machine (Act Automatically Between Owner Decisions)

| Trigger observed on GitHub | Conductor action |
|---|---|
| Owner moves card to **Spec** | Create worktree `feat/NNN-<slug>` from `origin/main`, update board, dispatch fresh **Planner** thread. |
| Owner adds `spec-approved` to PR | Plain-merge `origin/main` into branch, move card to **Ready**, dispatch fresh **Test Author** thread (spec only). |
| Acceptance test commit pushed & fails as gate requires | Move card to **In progress**, dispatch fresh **Implementer** thread (spec + tests). |
| Build pushed & `lint`, `test`, `secrets` CI checks pass | Move card to **Review**, dispatch fresh **Adversarial Reviewer** thread (spec + diff). |
| Review first line is `Blocking findings: N` (`N > 0`) | Send findings to **Implementer**, wait for CI green, then send fixes back to the **same Reviewer** model. |
| Review first line is `No blocking findings` (and reviewer commit is after last implementer commit) | Move card to **Verify**, dispatch fresh **Verifier (Google)** thread using the `pipeline-verifier` skill. |
| Verification report marks any criterion `FAIL` | Send failure report to **Implementer**, then send fix back through **Review** (Stage 5) and **Verify** (Stage 6). |
| All verification criteria are `PASS` and all CI + `pipeline-gate` checks pass | Plain-merge `origin/main` if behind (re-verify only if code changed), enable auto-merge (`gh pr merge --auto --squash` or repo default), and notify owner (`shakahinds`) to review and approve. |
| Owner adds `no-spec` to an issue | Create worktree `fix/NNN-<slug>`, dispatch one **Implementer** thread (PR body must contain `Closes #NNN`; backend changes need a failing-first test under `tests/`), wait for CI + `pipeline-gate`, and ask owner to approve. |

## Mandatory Escalation Stops (Halt and Ask Owner)

Stop immediately and notify the owner (`shakahinds`) whenever:
1. Any stage reports that the **spec** or an **acceptance test** is wrong.
2. The **same finding survives two rounds of fixes**.
3. Any step would touch `~/hinds-finance-dashboard`, live data, or the `:8010`
   server.

## Dispatching Fresh Stage Threads on Mac Mini (Antigravity-only)

- **All stages (`agy` CLI):** Dispatch each stage as a fresh headless
  Antigravity thread targeting the worktree's absolute path via `--add-dir`,
  with the stage's model, sandbox, and explicit timeout, passing only that
  stage's allowed inputs and the `pipeline-stage` (or `pipeline-verifier`)
  skill rules:
  ```sh
  agy --model <stage-model> \
    --add-dir /Users/<user>/bot-repos/wt-NNN-<slug> \
    --mode auto --sandbox --print-timeout 20m \
    -p "Use the pipeline-stage skill for role <role> on specs/NNN-<slug>.md for PR #<PR> strictly in /Users/<user>/bot-repos/wt-NNN-<slug>."
  ```
  Inspect `stderr` after headless runs because soft-denied tools still exit `0`.
- **Keep branch updates clean:** Plain `git merge origin/main` requires no
  `Pipeline-Role:` trailer; if a conflict occurs, resolve it inside the proper
  stage role so `pipeline-gate` accepts the touched files.
