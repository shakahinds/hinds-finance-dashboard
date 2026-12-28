# Verification Report: 026 — Category rules editor

- **Issue:** #26
- **PR:** #70
- **Branch:** `feat/026-category-rules-editor`
- **Commit verified:** `49578a6` (`Stage 5 re-review passed after 54b171d (Gemini 4 Hydrogen High)`; post-merge of `origin/main` in `54b171d`)
- **Verifier model:** `Google / google-vertex/gemini-4-neon, medium`
- **Date:** 2026-12-28
- **Environment:** Isolated worktree `/Users/shakahinds/bot-repos/hinds-finance-dashboard-026-category-rules-editor`, FastAPI + uvicorn on `http://127.0.0.1:8126` seeded with `scripts/seed_demo_db.py` (`shaka` / `demo`), Playwright Chromium headless (`1280x900` desktop and `390x844` mobile), full pytest suite (`501 passed in 35.81s`, including all 9 tests in `tests/acceptance/test_026_category_rules_editor.py`).

## Summary

- **PASS:** 16 / 16
- **FAIL:** 0 / 16
- **Not checked:** 0 / 16

## Acceptance criteria

1. **PASS** — Empty database responses and unauthenticated 401 enforcement verified.
   - `GET /api/category-rules` returned `200 []` and `POST /api/category-rules/run` returned `200 {"checked": 0, "updated": 0, "remaining_uncategorized": 0, "updates_by_category": []}` on both the fresh demo database on `127.0.0.1:8126` and `test_026_criterion_1_empty_db_and_unauthenticated` (empty DB).
   - Without a session cookie on `127.0.0.1:8126`, all seven endpoints (`GET /api/category-rules`, `POST /api/category-rules`, `PATCH /api/category-rules/1`, `DELETE /api/category-rules/1`, `POST /api/category-rules/run`, `GET /api/transactions/similar?keyword=test`, `POST /api/transactions/apply-similar`) returned `401 {"detail": "Not authenticated"}`.

2. **PASS** — Category rule CRUD, keyword trimming, alphabetical ordering, literal wildcard filtering, self-case PATCH, and DELETE verified.
   - `POST /api/category-rules` trimmed `"  starbucks  "` to `"starbucks"` and created all 4 rules (`50% off`, `club_cafe`, `starbucks`, `Trader Joe's`) with `category_name` populated; `GET /api/category-rules` returned them in case-insensitive alphabetical order.
   - Filtering returned exact matches for `q=STAR` (`starbucks`), `q=%25` (`50% off`), `q=_` (`club_cafe`), `q=%20%20%20` (all 4), `category_id=<Dining>` (`club_cafe`, `starbucks`), and `q=club&category_id=<Dining>` (`club_cafe`).
   - `PATCH /api/category-rules/{id}` updated `"starbucks"` to `"Starbucks"` without self-conflict, updated `category_id` alone, and updated both fields; `DELETE` returned `200 {"status": "ok"}`, kept existing transactions intact, and subsequent `PATCH`/`DELETE` returned `404`.

3. **PASS** — Input validation (422), missing references (404), and case-insensitive duplicate conflicts (409) verified.
   - `POST /api/category-rules` returned `422` for `""`, `"   "`, and 201-char keywords; `404` for non-existent `category_id`; `409` for `"STARBUCKS"` and `"  Starbucks  "`.
   - `PATCH /api/category-rules/{id}` returned `422` for `{}`, `"   "`, and 201-char keywords; `404` for non-existent `category_id` or rule ID; `409` for `"AMAZON"` while leaving `"starbucks"` unchanged. `DELETE` on a non-existent rule ID returned `404`.

4. **PASS** — Longest-keyword-first specificity precedence, `id ASC` tie-breaking, and CSV import auto-categorization verified.
   - With `"amazon"` (`Shopping`) created before `"amazon prime"` (`Subscriptions`), `"AMAZON PRIME VIDEO 03/14"` received `"Subscriptions"` and `"AMAZON MKTPL ORDER"` received `"Shopping"`.
   - With equal-length `"coffee"` (`Dining`) before `"bakery"` (`Groceries`), `"COFFEE BAKERY"` received `"Dining"`.
   - `POST /api/import/csv` imported `"AMAZON PRIME RENEWAL"` as `"Subscriptions"` and `"AMAZON BOOKS"` as `"Shopping"` (`200`, `rows_imported: 2`).

5. **PASS** — `POST /api/category-rules/run` categorizes only uncategorized rows (`"Uncategorized"`, `NULL`, `""`), ignores `"Uncategorized"`-target rules, and is idempotent.
   - First call returned `200 {"checked": 5, "updated": 3, "remaining_uncategorized": 2, "updates_by_category": [{"category": "Dining", "count": 1}, {"category": "Shopping", "count": 1}, {"category": "Subscriptions", "count": 1}]}`; `"AMAZON PRIME GIFT"` stayed `"Entertainment"`, and `"IGNOREME CHARGE"` and `"MYSTERY SHOP"` stayed uncategorized.
   - Immediate second call returned `200 {"checked": 2, "updated": 0, "remaining_uncategorized": 2, "updates_by_category": []}`.

6. **PASS** — `GET /api/transactions/similar` merchant keyword extraction, literal filtering, sample capping/ordering, and error codes verified.
   - All 11 noisy descriptions returned the exact expected `suggested_keyword` (including `"STARBUCKS"`, `"TRADER JOE'S"`, `"TARGET"`, `"BLUE BOTTLE COFFEE"`, `"AUDIBLE"`, `"NETFLIX.COM"`, `"WHOLEFDS MKT"`, `"FRESH MARKET"`, `"GAS N GO"`, `"7-ELEVEN"`, and fallback `"#12345 03/14"`), excluding `transaction_id` from `matching_count` and `samples`.
   - Non-existent `transaction_id` returned `404`; whitespace-only `keyword` and omitting both parameters returned `422`.

7. **PASS** — Overwrite-safety preview counts and `POST /api/transactions/apply-similar` behavior verified.
   - `GET /api/transactions/similar` returned `safe_count: 4`, `other_category_count: 1`, `matching_count: 4` with `overwrite_other_categories=false`, and `matching_count: 5` with `overwrite_other_categories=true`.
   - `POST /api/transactions/apply-similar` with `overwrite_other_categories: false` returned `200` with `updated: 4`, `skipped_other_category: 1`, `rule_status: null`, `rule: null`; re-running with `overwrite_other_categories: true` returned `updated: 1`, `skipped_other_category: 0`. Blank/201-char `keyword` returned `422`; unknown `category` returned `404`.

8. **PASS** — `POST /api/transactions/apply-similar` with `save_rule: true` upserts rules (`created`, `unchanged`, `updated`) verified.
   - First call with `updated: 0` returned `rule_status: "created"` and `rule.category_name: "Dining"`.
   - Second call with `"zestcafe"` (`Dining`) returned `rule_status: "unchanged"`; third call with `"ZestCafe"` (`Groceries`) returned `rule_status: "updated"` with `rule.category_name: "Groceries"`, keeping exactly 1 rule for that keyword.

9. **PASS** — Spending tab toolbar button, no new top-level nav tab, and Category Rules modal empty state and close interactions verified.
   - Top-level navigation tabs remained `['Home', 'Spending', 'Budget', 'Net Worth', 'Investments', 'Rental', 'Retirement', 'Backup & Report']`.
   - `Category Rules` button appeared beside `+ New Category`, `Clear filters`, and `Export CSV` in the Transactions card toolbar (verified cleanly coexisting after merging `origin/main`), opened the modal with the longest-keyword-first matching note and empty state (`No category rules yet...`), and closed cleanly via `✕`, backdrop click, and `Escape`.
   - Screenshots: [09-spending-toolbar.png](026-category-rules-editor.verification/09-spending-toolbar.png), [09-rules-modal-empty.png](026-category-rules-editor.verification/09-rules-modal-empty.png).

10. **PASS** — Adding rules, alphabetical ordering, duplicate conflict error, and search/category filtering in Category Rules modal verified.
    - Adding `fresh` (`Groceries`), `fresh market` (`Dining`), and `corner bistro` (`Dining`) listed all 3 alphabetically with `3 rules`.
    - Attempting to add `FRESH` (`Shopping`) displayed inline error `A category rule for keyword 'FRESH' already exists` while keeping `3 rules`.
    - Searching `fresh` narrowed to 2 rules (`2 of 3 rules`); selecting `Dining` narrowed to `fresh market` (`1 of 3 rules`).
    - Screenshots: [10-rules-added-conflict.png](026-category-rules-editor.verification/10-rules-added-conflict.png), [10-rules-filtered.png](026-category-rules-editor.verification/10-rules-filtered.png).

11. **PASS** — Inline rule editing, persistence across reopen, rename conflict handling, and rule deletion verified.
    - Editing `fresh market` to `Groceries` and saving returned to view mode showing `Groceries` and persisted after closing and reopening the modal.
    - Renaming `fresh market` to `CORNER BISTRO` displayed inline conflict error `A category rule for keyword 'CORNER BISTRO' already exists` while keeping edit mode open.
    - Deleting `fresh` removed the row immediately, updated count to `2 rules`, and left existing `FRESH MARKET` transactions in `Groceries`.
    - Screenshots: [11-rules-edit-conflict.png](026-category-rules-editor.verification/11-rules-edit-conflict.png), [11-rules-after-edit-delete.png](026-category-rules-editor.verification/11-rules-after-edit-delete.png).

12. **PASS** — `Run rules on uncategorized` categorizes matching rows, shows summary banner, and refreshes the Spending tab behind the modal.
    - With saved rules `fresh market` (`Groceries`) and `corner bistro` (`Dining`) and 3 uncategorized rows (`FRESH MARKET`, `CORNER BISTRO`, `UNKNOWN CAFE`), clicking `Run rules on uncategorized` showed `2 of 3 uncategorized transactions categorized · 1 still uncategorized` (`Dining: 1, Groceries: 1`) and updated the Transactions table behind the modal immediately.
    - Screenshot: [12-run-rules-result.png](026-category-rules-editor.verification/12-run-rules-result.png).

13. **PASS** — Inline Apply-to-Similar prompt for `STREAMFLIX` with `Save as keyword rule` verified.
    - Changing `STREAMFLIX` from `Subscriptions` to `Entertainment` opened the inline prompt above `#transactions-table` with pre-filled `STREAMFLIX`, preview of `11` matching transactions, `Apply to 11 similar transactions`, `Save as keyword rule`, and dismiss button.
    - Checking `Save as keyword rule` and clicking Apply closed the prompt, showed toast `Updated 11 similar transactions · rule saved`, updated all 12 `STREAMFLIX` rows to `Entertainment`, and saved `STREAMFLIX` → `Entertainment` in Category Rules.
    - Screenshots: [13-streamflix-similar-prompt.png](026-category-rules-editor.verification/13-streamflix-similar-prompt.png), [13-streamflix-applied.png](026-category-rules-editor.verification/13-streamflix-applied.png).

14. **PASS** — Noisy merchant keyword suggestion and live 0-match / empty-keyword Apply disabling verified.
    - Changing `STARBUCKS STORE #4521 CARD ENDING 9876 03/14/2026` to `Dining` pre-filled `STARBUCKS` and previewed `1` matching transaction (`STARBUCKS COFFEE #0912`).
    - Editing the keyword to `ZZZZNONMATCH` and clearing it both updated the preview live to `0` matches and disabled the Apply button while `Save as keyword rule` was unchecked.
    - Screenshots: [14-noisy-starbucks-prompt.png](026-category-rules-editor.verification/14-noisy-starbucks-prompt.png), [14-noisy-keyword-zero.png](026-category-rules-editor.verification/14-noisy-keyword-zero.png).

15. **PASS** — Overwrite-safety opt-in checkbox on `CORNER BISTRO` verified.
    - With 1 `Entertainment`, 1 `Uncategorized`, and 10 `Dining` `CORNER BISTRO` rows, changing one `Dining` row to `Shopping` previewed `10` matching transactions (`Apply to 10 similar transactions`) and showed unchecked `Also overwrite 1 transaction with a different category`.
    - Checking the box updated the button to `Apply to 11 similar transactions`; unchecking returned it to `Apply to 10 similar transactions`; applying with it unchecked left the `Entertainment` row unchanged.
    - Screenshot: [15-overwrite-safety-prompt.png](026-category-rules-editor.verification/15-overwrite-safety-prompt.png).

16. **PASS** — 390 px mobile responsive layout, existing Transactions controls, and zero browser console errors verified.
    - At `390x844`, `document.documentElement.scrollWidth === 390` (`innerWidth === 390`) across the Spending tab, the inline Apply-to-Similar prompt, and the Category Rules modal (zero page-level horizontal overflow).
    - Existing Transactions search (`STREAMFLIX`), `Clear filters`, and `Export CSV` (`transactions-2026-11.csv`) worked cleanly with `0` console errors and `0` page errors.
    - Screenshots: [16-mobile-spending-390.png](026-category-rules-editor.verification/16-mobile-spending-390.png), [16-mobile-similar-390.png](026-category-rules-editor.verification/16-mobile-similar-390.png), [16-mobile-modal-390.png](026-category-rules-editor.verification/16-mobile-modal-390.png).
