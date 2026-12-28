# Verification Report: 009 — Envelope budgeting with rollover

- **Issue:** #9
- **PR:** #71 (`https://github.com/shakahinds/hinds-finance-dashboard/pull/71`)
- **Branch:** `feat/009-envelope-budgeting-with-rollover`
- **Commit verified:** `ae45f02` (post-merge re-verification after merging `origin/main` `#21` in `312bfa5`; initial verification at `6c3753f`)
- **Verifier model:** Gemini 4 Neon (Medium) (`google-vertex/gemini-4-neon`)
- **Date:** 2026-12-28
- **Environment:** Demo server on `http://127.0.0.1:8109` with freshly seeded demo data (`scripts/seed_demo_db.py`, login `shaka` / `demo`); isolated temporary SQLite databases via `TestClient` for custom household/migration fixtures; Chromium headless (`1280×800`, `1280×900` with `#21` desktop sidebar, `393×852`, `375×812`); full test suite (`562 passed` post-merge; `541 passed` pre-merge).

## Summary

- **PASS:** 13
- **FAIL:** 0
- **Console / page errors during UI verification:** 0

## Acceptance Criteria Verdicts

1. **PASS** — Freshly initialized `GET /api/budgets/summary`, month validation (`422`), and auth enforcement (`401`).
   - `GET /api/budgets/summary?month=2026-03` returned `200` with `month == "2026-03"`, `previous_month == "2026-02"`, `has_saved_budgets == False`, `inherited_from_month == None`, `can_copy_from_previous == False`, `copy_source_month == None`, 14 non-income `DEFAULT_CATEGORIES` sorted case-insensitively (`COLLATE NOCASE`, excluding `Income`), all zeroed/false fields, and zeroed `totals`.
   - Missing or malformed `month` (`""`, `2026-13`, `2026-3`, `March`) returned `422`.
   - With cleared session cookies, `GET /api/budgets/summary`, `PATCH /api/budgets/rollover/1`, `POST /api/budgets/rollover/reset`, and `POST /api/budgets/copy-previous` all returned `401`.

2. **PASS** — Per-category rollover opt-in toggle, income guard, error codes, and `/api/categories` contract preservation.
   - `PATCH /api/budgets/rollover/{id}` enabled rollover (`200`) for default `"Travel"` and custom `"Gifts"`, persisted across `GET /api/budgets/summary?month=2026-03`, and toggled `"Travel"` back to `False` (`200`).
   - Calling `PATCH /api/budgets/rollover/{id}` on `"Income"` and custom `"Rental Income"` returned `400` with `detail == "Income categories cannot use budget rollover"`.
   - Unknown ID returned `404`; omitted or `null` `rollover_enabled` returned `422`.
   - `GET /api/categories` preserved exact keys `{"id", "name", "is_income", "is_default"}` and `PATCH /api/categories/{travel_id}` returned `400` `"Default categories cannot be modified"`.

3. **PASS** — Multi-month rollover math (surplus, deficit, `$0` pause, pre-budget isolation, negative available, retroactive edits).
   - Verified `2026-01`, `2026-02`, and `2026-03` for `"Travel"` (`rollover`: `0.0 -> 150.0 -> 70.0`; `available`: `200.0 -> 350.0 -> 70.0`; `progress_pct == 80.0` in `2026-02` despite `actual > budgeted`), `"Dining"` (`rollover`: `0.0 -> -60.0 -> 10.0`; `available`: `100.0 -> 40.0 -> 110.0`; `progress_pct == 75.0` in `2026-02`), and non-rollover `"Groceries"` (`rollover == 0.0`).
   - Pre-budget `$500.00` `"Travel"` spending in `2025-12` did not leak into `2026-01` (`rollover == 0.0`).
   - Negative `available` (`budgeted == 100.0`, `rollover == -150.0`, `available == -50.0`, `actual == 0.0`) returned `remaining == -50.0`, `over == True`, `progress_pct == 100.0`.
   - Updating `2026-01` `"Travel"` budget from `$200.00` to `$250.00` immediately updated `2026-02` to `rollover == 200.0` and `available == 400.0`.

4. **PASS** — Per-category monthly rollover reset, forward/back month isolation, idempotency, and validation.
   - `POST /api/budgets/rollover/reset` for `("Travel", "2026-03")` returned `200` with `{"category_id": ..., "category_name": "Travel", "month": "2026-03", "rollover_reset": true}`.
   - `2026-03` reported `rollover == 0.0`, `rollover_reset == True`, `available == 200.0`, `remaining == 80.0`; `2026-04` rolled forward fresh with `rollover == 80.0`, `rollover_reset == False`, `available == 280.0`; `2026-02` remained unaffected at `rollover == 150.0`.
   - Repeat reset returned `200` idempotently; unknown `category_id` returned `404`, income category returned `400`, invalid `month` returned `422`.

5. **PASS** — Per-category read-only auto-inheritance and explicit-zero stop rule.
   - `GET /api/budgets/summary?month=2026-12` inherited `Groceries: 600.0`, `Dining: 200.0`, `Utilities: 300.0` from `2026-11` (`has_saved_budgets == False`, `inherited_from_month == "2026-11"`, `can_copy_from_previous == True`, `copy_source_month == "2026-11"`), while `GET /api/budgets?month=2026-12` remained `[]` and `GET /api/home?month=2026-12` reported `budget.budgeted == 0`.
   - Saving `Groceries: $650` in `2026-12` kept `Dining` (`200.0`) and `Utilities` (`300.0`) inherited (`is_inherited == True`).
   - Saving `Dining: $0` in `2026-12` stopped inheritance in both `2026-12` and `2027-01` (`budgeted == 0.0`, `is_inherited == False`); querying `2026-10` returned all `0.0` / `is_inherited == False`.

6. **PASS** — `POST /api/budgets/copy-previous` filtering, `overwrite` semantics, and error responses.
   - Copying `2026-11` (`Groceries: 600`, `Dining: 200`, `Income: 5000`, `Utilities: 0`) to `2026-12` returned `200` with `copied_count == 2`, `source_month == "2026-11"`, `overwrite == True`, persisting only `Groceries` and `Dining`.
   - With `Groceries: 750` already saved, `overwrite: false` copied only `Dining` (`copied_count == 1`, keeping `Groceries == 750.0`); `overwrite: true` updated `Groceries` to `600.0` (`copied_count == 2`).
   - Month with no prior positive non-income budgets (`2026-10`) returned `400` `"No previous month budgets found to copy"`; malformed month returned `422`.

7. **PASS** — Multi-currency FX conversion, totals consistency, category rename/income toggle, and delete cascade.
   - With `HKD` rate `0.128`, `"Gifts"` (`1,000 HKD` charge, `-250 HKD` refund, `-$200` USD checking) reported `actual == 296.0`, `remaining == 104.0`, matching `GET /api/spending/summary?month=2026-02`; `totals` summed every category row including unbudgeted `"Subscriptions"` (`$15.99`) to `budgeted == 400.0`, `actual == 311.99`, `remaining == 88.01`; `2026-03` carried `rollover == 104.0` and `available == 504.0`.
   - Updating `HKD` to `0.13` immediately updated `2026-02` `actual` to `297.5` and `2026-03` `rollover` to `102.5`.
   - Renaming `"Gifts"` to `"Holiday Gifts"` preserved rollover state and carried balance; toggling `is_income: true` excluded it from `categories` and `totals`.
   - Deleting unused `"Temp Envelope"` (with `rollover_enabled: true` and a `2026-03` reset row) returned `200` `{"status": "ok"}` and cascaded out its `budget_rollover_resets` row.

8. **PASS** — Pre-009 SQLite schema migration and backup/restore round-trip.
   - Running `init_db(seed_users=False)` directly on a pre-009 DB (lacking `categories.rollover_enabled` and `budget_rollover_resets`) added both cleanly; restoring the pre-009 DB via `POST /api/restore` succeeded (`200`) and `GET /api/budgets/summary?month=2026-03` returned `200`.
   - Downloading via `GET /api/backup` and restoring via `POST /api/restore` preserved `rollover_enabled == True` and `rollover_reset == True` on `"Travel"`.

9. **PASS** — UI auto-inheritance banner, enabled Copy button, 5 inherited targets, and Budget Totals row on demo month `2026-12`.
   - On `#tab-budget` for `2026-12`, all 5 demo targets auto-populated (`Groceries $600.00`, `Dining $200.00`, `Utilities $300.00`, `Transportation $150.00`, `Rent/Mortgage $2,400.00`), `#budget-inherit-banner` displayed `"Showing auto-inherited budget targets from 2026-11..."`, `#budget-copy-prev-btn` was enabled, and `#budget-totals-row` displayed `Budgeted $3,650.00`, `Rollover $0.00`, `Available $3,650.00`, `Actual $0.00`, `Remaining $3,650.00`, plus progress bar.
   - Screenshot: [01-c9-desktop-inherited.png](009-envelope-budgeting-with-rollover.verification/01-c9-desktop-inherited.png)

10. **PASS** — UI Rollover toggles on `Dining` (surplus) and `Groceries` (overspent), Totals update, and persistence across reload.
    - Toggling Rollover ON for `Dining` immediately showed green `+$81.54`, `Available $281.54`, and its `Reset` button; toggling ON for `Groceries` immediately showed red `-$13.56`, `Available $586.44`, and its `Reset` button; `#budget-totals-row` updated to `Rollover +$67.98` and `Available $3,717.98`.
    - Reloading the page preserved both toggles and carried balances.
    - Screenshot: [02-c10-rollover-toggled.png](009-envelope-budgeting-with-rollover.verification/02-c10-rollover-toggled.png)

11. **PASS** — UI per-category `Reset` action, confirmation, badge, Totals update, reload persistence, and `2026-11` isolation.
    - Clicking `Reset` on `Dining` prompted `"Reset carried rollover to $0.00 for 2026-12?"`; after confirming, `Dining` immediately showed `$0.00` rollover, muted `Reset` badge, and `Available $200.00`, while `#budget-totals-row` updated to `Rollover -$13.56` and `Available $3,636.44`.
    - Reloading preserved the reset in `2026-12`; switching `#budget-month` to `2026-11` confirmed `2026-11` was unaffected (`Dining` had `actual $118.46`, `remaining $81.54`, no reset badge).
    - Screenshot: [03-c11-rollover-reset.png](009-envelope-budgeting-with-rollover.verification/03-c11-rollover-reset.png)

12. **PASS** — UI `Copy from previous month`, inline budget edits (including `0`), and `+ New Category` custom envelope.
    - Clicking `Copy from previous month` persisted the 5 targets for `2026-12`, hid `#budget-inherit-banner`, and survived reload.
    - Editing `Utilities` to `350` immediately updated `Available` to `$350.00` and `Totals.Budgeted` to `$3,700.00`; setting `Transportation` to `0` updated `Available` to `$0.00` and `Totals.Budgeted` to `$3,550.00`.
    - Adding custom category `"Gifts"` via `+ New Category` immediately rendered `"Gifts"` in `#budget-table` with an editable input and working Rollover checkbox toggle.
    - Screenshots: [04-c12-copy-edit-custom-cat.png](009-envelope-budgeting-with-rollover.verification/04-c12-copy-edit-custom-cat.png), [07-desktop-totals-row.png](009-envelope-budgeting-with-rollover.verification/07-desktop-totals-row.png)

13. **PASS** — Responsive mobile stacked cards (`393×852` and `375×812`) and desktop table layout (`1280×800`).
    - At `393×852` and `375×812`: `#budget-table thead` had `display: none`, every category rendered as a stacked card with labels `Category`, `Budget`, `Rollover`, `Available`, `Actual`, `Remaining`, `Progress`, `#budget-totals-row` rendered as a stacked `block` summary card, over-budget `Groceries` in `2026-11` kept red border/text/progress styling, all visible inputs/buttons/toggles had height `>= 44px` (`44px`), inputs had `font-size >= 16px` (`16px`), and `scrollWidth == clientWidth` (`393 == 393`, `375 == 375`, zero horizontal overflow).
    - At `1280×800` (and `1280×900` post-merge alongside `#21`'s desktop accounts sidebar and `formatExactMoney` formatting): multi-column table with visible `thead`, aligned `tfoot` Totals row, and zero horizontal overflow (`1280 == 1280`), with zero console errors.
    - Screenshots: [05-c13-mobile-393x852.png](009-envelope-budgeting-with-rollover.verification/05-c13-mobile-393x852.png), [06-c13-mobile-375x812.png](009-envelope-budgeting-with-rollover.verification/06-c13-mobile-375x812.png), [08-mobile-393x852-over-budget.png](009-envelope-budgeting-with-rollover.verification/08-mobile-393x852-over-budget.png), [09-post-merge-desktop-sidebar.png](009-envelope-budgeting-with-rollover.verification/09-post-merge-desktop-sidebar.png), [10-post-merge-mobile-393x852.png](009-envelope-budgeting-with-rollover.verification/10-post-merge-mobile-393x852.png)
