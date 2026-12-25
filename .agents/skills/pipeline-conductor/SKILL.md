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
4. **Cross-family model discipline (low-Claude-risk hybrid matrix):**
   - Stage 2 Planner: Google (`gemini-4-neon-high`)
   - Stage 3 Test Author: Google (`gemini-4-carbon-high`, different model from
     Planner and Reviewer)
   - Stage 4 Implementer: Google (`Orchestrator` with `gemini-4-helium` executor,
     or `gemini-4-neon-high`) — keeps token-heavy edit/test loops on the larger
     shared Gemini quota and speeds up execution.
   - Stage 5 Adversarial Reviewer: **Anthropic** (`claude-opus-5-5-high` or
     `claude-sonnet-5-5-high`, **never** the same model family as Implementer).
     If `agy usage --json` reports low Anthropic quota (or when configured by
     the watcher), automatically fall back to the OpenRouter Stage 5 reviewer
     runner (e.g., `anthropic/claude-sonnet-4.6`, `anthropic/claude-opus-4.6`,
     or `openai/gpt-5.4` via `OPENROUTER_API_KEY`) to preserve cross-family
     review without stalling.
   - Stage 6 Verifier: Google (`gemini-4-neon-high` or `gemini-4-helium`)
   - Record the exact model (and provider/fallback if OpenRouter was used) for
     every stage in a comment on the issue.
5. **Never make owner decisions:** Never add `spec-approved` or `no-spec`, never
   approve a PR, and never manually merge a PR.

## State Machine (Act Automatically Between Owner Decisions)

| Trigger observed on GitHub | Conductor action |
|---|---|
| Owner moves card to **Spec** | Create worktree `feat/NNN-<slug>` from `origin/main`, update board, dispatch fresh **Planner** thread. |
| Owner adds `spec-approved` to PR | Plain-merge `origin/main` into branch, move card to **Ready**, dispatch fresh **Test Author** thread (spec only). |
| Acceptance test commit pushed & fails as gate requires | Move card to **In progress**, dispatch fresh **Implementer** thread (spec + tests). |
| Build pushed & `lint`, `test`, `secrets` CI checks pass | Move card to **Review**, dispatch fresh **Adversarial Reviewer** thread (spec + diff) on Anthropic, or OpenRouter cross-family fallback if Antigravity Claude quota is low. |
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

## Dispatching Fresh Stage Threads on Mac Mini (Hybrid + OpenRouter Fallback)

- **Parallel worktrees:** Up to 2–3 non-overlapping issues may run concurrently
  on the Mac Mini, each in its own worktree (`/Users/<user>/bot-repos/wt-NNN-<slug>`)
  and demo port (`8100 + issue number`; never `8010`).
- **Antigravity stages (`agy` CLI):** Dispatch each stage as a fresh headless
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
- **Stage 5 quota-aware OpenRouter fallback:** Before dispatching Stage 5 on
  Anthropic via `agy`, check `agy usage --json`. If remaining Claude/GPT quota
  is below threshold (default `20%`) and `OPENROUTER_API_KEY` is configured on
  the Mac Mini, run `openrouter_reviewer.py` against the PR spec + diff to post
  the formatted PR review and push the `Pipeline-Role: reviewer` commit under
  `shakahinds-bot`.
- **Keep branch updates clean:** Plain `git merge origin/main` requires no
  `Pipeline-Role:` trailer; if a conflict occurs, resolve it inside the proper
  stage role so `pipeline-gate` accepts the touched files.
