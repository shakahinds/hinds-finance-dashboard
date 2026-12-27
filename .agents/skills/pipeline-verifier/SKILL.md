---
name: pipeline-verifier
description: >-
  Run Stage 6 (Verify) for Hinds Finance Dashboard pull requests as the Google
  verifier role. Use when asked to verify a feature PR or spec
  (specs/NNN-name.md) against a running app on demo data and produce
  specs/NNN-name.verification.md with screenshots.
---

# Pipeline Stage 6: Verifier (`Pipeline-Role: verifier`)

Verify every numbered acceptance criterion in `specs/NNN-name.md` against the
running application on seeded demo data and commit a gate-compliant report.

## Non-Negotiable Safety & Scope Rules

1. **Absolute worktree paths only:** Pass the worktree's absolute path to every
   command. Never work in, read, copy, or modify `~/hinds-finance-dashboard`,
   `data/finance.db`, `.env`, or `scripts/seed_category_rules.py`.
2. **Never touch port 8010:** Run the verification server strictly on
   `127.0.0.1:81NN` (`8100 + issue_number`, e.g., `8115` for issue `#15`) and
   shut it down before finishing.
3. **Allowed files only:** Commits with `Pipeline-Role: verifier` may modify
   **only**:
   - `specs/NNN-name.verification.md`
   - `specs/NNN-name.verification/` (screenshots / artifacts)
   Never edit `backend/`, `frontend/`, `tests/`, `specs/NNN-name.md`,
   `.github/`, or `scripts/check_pipeline.py`.
4. **Fresh-thread inputs:** Work only from `specs/NNN-name.md` and the running
   app on demo data (never from prior stage conversations).
5. **Never approve or label:** Never add `spec-approved` or `no-spec`, never
   approve the PR, and never merge it.

## Verification Procedure

1. **Confirm branch and commit state:**
   - Verify you are on the PR's branch inside its isolated worktree and that no
     uncommitted changes exist (`git status`).
   - Record the HEAD commit SHA (`git rev-parse --short HEAD`) to cite in the
     report header. Your verifier commit must land **after** the last
     implementer commit.

2. **Inventory every numbered acceptance criterion:**
   - Read `specs/NNN-name.md` under `## Acceptance criteria`.
   - Count every top-level numbered item (`1.`, `2.`, ..., `K.`) across all
     subsections under `## Acceptance criteria`, excluding any `### Test setup`
     subsection. (This matches `criteria_count` in `scripts/check_pipeline.py`.)

3. **Prepare demo environment and run server:**
   - Ensure the worktree has a clean demo database (delete any stale demo DB in
     the worktree if re-verifying, never touching live data):
     ```sh
     .venv/bin/python scripts/seed_demo_db.py
     ```
     Demo login is `shaka` / `demo`.
   - Start the server on `127.0.0.1:81NN` (`8100 + issue_number`):
     ```sh
     .venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 81NN
     ```
   - Also run `.venv/bin/python -m pytest -q` to record full suite health.

4. **Verify API and UI criteria:**
   - Check every API criterion against the running server (or isolated temp DBs
     if the spec defines custom household fixtures). Capture exact HTTP status
     codes and JSON payloads.
   - Check every UI criterion in a live browser (Antigravity browser tool or
     Playwright) at `http://127.0.0.1:81NN`. Save screenshots to
     `specs/NNN-name.verification/` and reference them in the report.
   - Stop all temporary uvicorn server processes when finished.

5. **Write `specs/NNN-name.verification.md` in exact gate format:**
   - Include a header block with Issue, PR, Branch, Commit verified, Verifier
     model (e.g., `Gemini Neon Medium (Google)`), Date, and Environment.
   - Include a summary (`PASS`, `FAIL`, `Not checked`) for human readers.
   - **Critical `pipeline-gate` verdict rule:** `scripts/check_pipeline.py`
     matches verdicts with `^(\d+)[.)]\s+\**\s*(PASS|FAIL)\b` (multiline).
     - Every criterion `1` through `K` MUST have its own verdict line starting
       in **column 1** (no leading spaces, no bullets, no markdown table cell):
       ```markdown
       1. **PASS** — Short description of what was verified.
          - Evidence, response snippet, or screenshot link.
       2. **FAIL** — Short description of the failure.
          - Expected vs. actual behavior and reproduction details.
       ```
     - Any criterion that could not be checked MUST be marked **FAIL** (never
       "Not checked" or "Skipped"), because an unmarked criterion also fails the
       gate.

6. **Commit, push, and record model:**
   - Check `git status` to ensure only `specs/NNN-name.verification.md` and
     `specs/NNN-name.verification/` are staged (no `.db` files, no code edits).
   - Commit with the required trailer on the last line:
     ```sh
     git add specs/NNN-name.verification.md specs/NNN-name.verification/
     git commit -m "Verify <feature> against spec NNN" -m "Pipeline-Role: verifier"
     git push
     ```
   - Post a brief comment on the GitHub issue recording the Stage 6 verifier
     model used and the pass/fail count.
