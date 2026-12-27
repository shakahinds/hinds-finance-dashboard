# Verification Report: 030 — Backup, restore, and printable plan report

- **Issue:** #30
- **PR:** #51
- **Branch:** `feat/030-backup-restore-and-printable-pla`
- **Commit verified:** `c103dfc` (branch HEAD after merging `main` on top of review `223ae60` / `7603b4b` and implementer `0c0c9eb`)
- **Spec:** `specs/030-backup-restore-and-printable-pla.md`
- **Verifier model:** Gemini Neon Medium (Google)
- **Date:** 2026-12-27
- **Environment:** Isolated worktree (`/Users/shakahinds/bot-repos/wt-030-backup-restore-and-printable-pla`), seeded demo database (`scripts/seed_demo_db.py`, login `shaka` / `demo`), FastAPI + Uvicorn on `http://127.0.0.1:8130`, Playwright Chromium headless (1280 × 800 desktop & 390 × 844 mobile), plus isolated temporary DBs for mutation/empty-DB checks.
- **Full pytest suite:** `338 passed in 30.37s`

## Summary

- **PASS:** 13
- **FAIL:** 0
- **Not checked:** 0

## Acceptance Criteria Results

1. **PASS** — Signed-out requests to `GET /api/backup`, `POST /api/restore`, and `GET /api/report/plan` all return `401`, leave the active database unchanged, and create no files in `data/backups/`.
   - Verified against live server on `http://127.0.0.1:8130` without session cookie: `GET /api/backup` -> `401`, `POST /api/restore` (with file and `pin`) -> `401`, `GET /api/report/plan` -> `401`; `backups_created == 0`.
2. **PASS** — Signed-in `GET /api/backup` returns `200` with valid SQLite headers, `Cache-Control: no-store`, timestamped attachment filename, valid SQLite integrity, and all active database rows.
   - Verified against live demo server: `200 OK`, `Content-Type: application/x-sqlite3`, `Cache-Control: no-store`, `Content-Disposition: attachment; filename="hinds-finance-backup-20261227-105600Z.db"`, `167,936` bytes starting with `SQLite format 3\x00`, `PRAGMA integrity_check` -> `[("ok",)]`, matching live demo counts (`8` accounts, `156` transactions, `91` net worth snapshots).
3. **PASS** — Round-trip backup, mutation, and restore via `POST /api/restore` with valid PIN restores prior state, preserves session, and writes a valid timestamped safety backup containing the pre-restore state.
   - Verified in isolated temp DB: downloaded backup with `"Original Checking"` (`$5,000.00`), added `"After Backup Card"` and a transaction, restored with valid PIN -> `200 OK` with `status: "restored"`, `session_preserved: true`, `counts: {"accounts": 1, "transactions": 0, "net_worth_snapshots": 1}`, `safety_backup: "pre-restore-20261227-105600Z.db"`. Safety backup passed `PRAGMA integrity_check` (`ok`) and contained `"After Backup Card"`; subsequent `GET /api/accounts` returned only `["Original Checking"]` and `GET /api/networth` returned `totals.net_worth == 5000.0`.
4. **PASS** — Wrong or empty PIN on `POST /api/restore` returns `403` without side effects and keeps the session valid; missing `file` or `pin` returns `422`.
   - Verified in isolated temp DB: wrong PIN -> `403`, empty PIN -> `403`, `GET /api/auth/me` -> `200`, missing `file` -> `422`, missing `pin` -> `422`, `0` files created in `backups/`, domain data unchanged.
5. **PASS** — All six invalid upload cases return `400`, leave the active database unchanged, create no safety backups, and leave no leftover temp files.
   - Verified in isolated temp DB: plain-text CSV (`400`), 0-byte empty file (`400`), corrupted SQLite with valid 16-byte header (`400`), SQLite missing core tables (`400`), SQLite with `accounts` missing `type` (`400`), and SQLite with 0 rows in `users` (`400`); `0` safety backups created and `0` leftover temp files in `<DB_DIR>`.
6. **PASS** — Forward migration on older-schema backups, same-second safety-backup collision handling, and session invalidation when the signed-in user is absent all work as specified.
   - Verified in isolated temp DB: restoring a backup without `equity_grants` and without `sessions.last_active_at` returned `200`, migrated schema cleanly (`GET /api/equity-grants` -> `200`, `GET /api/auth/me` -> `200`); immediate second restore created two distinct backups (`pre-restore-20261227-105601Z.db` and `pre-restore-20261227-105601-1Z.db`); restoring a `candy`-only backup returned `200` with `session_preserved: false` and subsequent `GET /api/auth/me` -> `401`.
7. **PASS** — `GET /api/report/plan` on an empty database returns `200` with UTC `generated_at` ending in `Z`, zeroed `net_worth`, empty `accounts`, and `retirement: null`.
   - Verified in isolated empty DB: `200 OK`, `generated_at: "2026-12-27T10:56:01Z"`, `net_worth: {"assets": 0.0, "liabilities": 0.0, "net_worth": 0.0, "as_of_month": null, "unvested_equity_value": 0, "by_type": []}`, `accounts: []`, `retirement: null`.
8. **PASS** — `GET /api/report/plan` on demo data matches Home, Net Worth, and Retirement figures exactly, orders all 8 accounts alphabetically, and handles 529 beneficiaries and negative-stored liability snapshots correctly.
   - Verified on live demo server: `net_worth` (`assets: 2165650.0`, `liabilities: 311800.0`, `net_worth: 1853850.0`, `unvested_equity_value: 70000.0`, `as_of_month: "2026-11"`, `by_type` matching `/api/networth`); 8 accounts sorted alphabetically including `Demo Credit Card` (`-1800.0`), `Mortgage` (`-310000.0`), `Alex RSU Plan` (`balance: null`, `needs_snapshot: true`); `retirement` balances (`1297650.0` total, `675200.0` pre-tax, `221550.0` Roth, `400900.0` taxable), `summary` matching `/api/retirement` (including Monte Carlo `53.6%` over `1000` runs), `assumptions` (`6.0%`, `2.5%`, `14.0%`, `$9,000`), and `people` (Alex retires at 58, Sam at 56). In isolated seeded DB, adding a `529` with `beneficiary: "Caylee"` and a `credit` account with `-250.0` snapshot reported `beneficiary == "Caylee"`, `net_worth_contribution == -250.0`, and `liabilities == 312050.0`.
9. **PASS** — `Backup & Report` tab (and `Print Plan Report` shortcut on the Retirement tab) renders all four Plan Summary Report sections with exact demo figures.
   - Verified in Playwright at 1280 × 800: Retirement tab shows `Print Plan Report` button which switches to `Backup & Report`; Net Worth Summary shows `$2,165,650.00`, `$311,800.00`, `$1,853,850.00`, `$70,000.00` unvested equity note, and Breakdown by Account Type; Account Balances lists all 8 accounts alphabetically (`-$1,800.00` Demo Credit Card, `-$310,000.00` Mortgage, `No snapshot` Alex RSU Plan); Retirement Plan Summary shows Money lasts, Chance of success, Balance at retirement, End-of-plan/after-tax wealth, and Starting Portfolio by Tax Bucket (`$675,200` / `$221,550` / `$400,900`); Plan Assumptions shows Household Members (Alex 58, Sam 56) and all Return, Spending & Tax Assumptions (`6.0%`, `14.0%`, `2.5%`, `$9,000/mo`, tax rates, Roth conversion settings).
   - Screenshots: [01-retirement-shortcut.png](030-backup-restore-and-printable-pla.verification/01-retirement-shortcut.png), [02-backup-report-tab-top.png](030-backup-restore-and-printable-pla.verification/02-backup-report-tab-top.png), [03-plan-report-full.png](030-backup-restore-and-printable-pla.verification/03-plan-report-full.png).
10. **PASS** — `@media print` emulation and PDF export hide navigation, Backup/Restore cards, and action buttons, rendering all four sections on a clean white background with dark text, crisp borders, and no clipped tables.
    - Verified via Playwright `emulate_media(media="print")` and `page.pdf()` (`341,478` bytes): `.dash-header`, `#backup-card`, `#restore-card`, and `.no-print` buttons all have `display: none`; `body` background is `rgb(255, 255, 255)` with `rgb(17, 17, 17)` text; `0` clipped table wrappers.
    - Screenshot: [04-print-media-preview.png](030-backup-restore-and-printable-pla.verification/04-print-media-preview.png).
11. **PASS** — Clicking `Download Backup (.db)` downloads a valid integrity-checked `.db` file and displays a success message naming the file and size.
    - Verified in Playwright: downloaded `hinds-finance-backup-20261227-105732Z.db` (`167,936` bytes), `PRAGMA integrity_check` -> `[("ok",)]`, Backup card displayed `Downloaded hinds-finance-backup-20261227-105732Z.db (164.0 KB).`.
    - Screenshot: [05-backup-download-success.png](030-backup-restore-and-printable-pla.verification/05-backup-download-success.png).
12. **PASS** — Restore UI rejects wrong PIN and invalid plain-text files with inline errors without mutating data, and restores a valid `.db` backup with PIN `"demo"`, creating a safety backup containing the pre-restore state and reloading the UI.
    - Verified in Playwright: wrong PIN (`"wrong"`) displayed `Invalid PIN. Database was not changed.` while staying signed in; plain-text file with PIN `"demo"` displayed `Uploaded file is not a valid SQLite database`; after creating `"Before Restore Test"` and restoring the downloaded backup with PIN `"demo"`, UI displayed `Restored 8 accounts, 156 transactions, and 91 snapshots. Safety copy saved as pre-restore-20261227-105735Z.db.`, `"Before Restore Test"` disappeared from the reloaded Plan Summary Report and `/api/accounts`, and `data/backups/pre-restore-20261227-105735Z.db` existed on disk containing `"Before Restore Test"`.
    - Screenshots: [06-restore-wrong-pin.png](030-backup-restore-and-printable-pla.verification/06-restore-wrong-pin.png), [07-restore-invalid-file.png](030-backup-restore-and-printable-pla.verification/07-restore-invalid-file.png), [08-restore-success.png](030-backup-restore-and-printable-pla.verification/08-restore-success.png).
13. **PASS** — Empty-database report renders clean empty states with no `NaN`/`null`/`undefined`, and the 390 px mobile viewport fits all cards and report sections with no horizontal page overflow.
    - Verified on fresh empty DB server (`FINANCE_PIN_SHAKA=demo`, port `8131`): displays `$0.00` Total Assets/Liabilities/Net Worth, `No accounts yet.`, and `No retirement plan saved yet. Configure one on the Retirement tab.` with zero `NaN`/`null`/`undefined` tokens.
    - Verified on demo DB at 390 × 844 viewport: `documentElement.scrollWidth == 390 == window.innerWidth` (no sideways page scroll).
    - Screenshots: [09-mobile-390px.png](030-backup-restore-and-printable-pla.verification/09-mobile-390px.png), [10-empty-db-report.png](030-backup-restore-and-printable-pla.verification/10-empty-db-report.png).
