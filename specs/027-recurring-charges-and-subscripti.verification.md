# 027: Recurring charges and subscriptions — Verification Report

- **Issue:** #27
- **PR:** #66
- **Branch:** `feat/027-recurring-charges-and-subscripti`
- **Commit verified:** `a9f6e7e` (post-merge re-verification after `685e222` merged `origin/main`; initial verification on `38cf881`)
- **Verifier model:** `Google / google-vertex/gemini-4-neon, medium`
- **Date:** 2026-12-28
- **Environment:** Isolated worktree `/Users/shakahinds/bot-repos/wt-027-recurring-charges-and-subscripti`, uvicorn on `http://127.0.0.1:8127`, headless Chromium via Playwright (`1280×800` desktop and `390×844` mobile), full test suite (`491 passed in 36.13s`, including `12 passed` in `tests/acceptance/test_027_recurring_charges_and_subscriptions.py`).

## Summary

- **PASS:** 12
- **FAIL:** 0

## Acceptance Criteria Verdicts

1. **PASS** — Unauthenticated requests to all three endpoints return `401`, and an authenticated request on an empty database returns `200` with zeroed totals and empty lists.
   - Verified directly against the live empty-database server on `127.0.0.1:8127` (`FINANCE_PIN_SHAKA=demo`):
     - `GET /api/spending/recurring` → `401`
     - `POST /api/spending/recurring/dismiss` → `401`
     - `DELETE /api/spending/recurring/dismiss?merchant_key=streamflix` → `401`
     - Authenticated `GET /api/spending/recurring` → `200` with `{"as_of_date": null, "total_monthly_equivalent": 0, "total_yearly_cost": 0, "active_count": 0, "fixed_count": 0, "variable_count": 0, "new_count": 0, "price_change_count": 0, "dismissed_count": 0, "series": [], "dismissed": []}`.
   - Also passed `test_027_criterion_1_unauthenticated_requests_return_401` and `test_027_criterion_1_empty_database_returns_zeroed_summary`.
2. **PASS** — Counted spending filtering, account-type exclusions, credit card refund handling, and descending `annualized_cost` ordering match the spec.
   - Verified via `test_027_criterion_2_counted_spending_filtering_and_refund_handling` (`PASSED`): returns `as_of_date == "2026-04-14"`, `active_count == 3`, `total_yearly_cost == 2099.88`, `total_monthly_equivalent == 174.99`, and `series == [zelle payment to cleaner, gym membership, cloud storage]` while ignoring the `-9.99` refund, payroll, transfers, card payments, savings/brokerage fees, deposits, and `$0.00` voids.
3. **PASS** — Merchant normalization strips dates, card suffixes, store/ref/invoice tokens, and hash/asterisk codes while preserving brand numbers (`Microsoft 365`, `1Password`) and formatting display names accurately.
   - Verified via `test_027_criterion_3_merchant_normalization_and_display_names` and `test_027_criterion_3b_merchant_normalization_edge_cases` (`PASSED`): returns `active_count == 5` with exact keys/names (`t-mobile bill` / `"T-mobile Bill"`, `netflix.com` / `"Netflix.com"`, `spotify usa` / `"Spotify Usa"`, `microsoft 365` / `"Microsoft 365"`, `1password` / `"1password"`).
4. **PASS** — Monthly/yearly cadence detection, contiguous trailing-run extraction, active cutoffs (45d monthly / 400d yearly), `is_new` 60-day window from the 2nd charge, and exclusion of weekly/biweekly/irregular/stale series match the spec.
   - Verified via `test_027_criterion_4_cadences_active_windows_new_flag_and_exclusions` and `test_027_criterion_4b_exact_day_window_and_tiebreak_boundaries` (`PASSED`): returns `as_of_date == "2026-04-25"`, `active_count == 6`, `new_count == 4`, `total_yearly_cost == 1384.88`, `total_monthly_equivalent == 115.41`, excluding `one off shop`, `weekly grocer`, `biweekly lawn`, `random cafe`, `old gym`, and `old magazine`.
5. **PASS** — `fixed` vs. `variable` spread math and integer-cent `price_change` thresholds (`>= $1.00` and `>= 5%` over prior median, increases only, prior-baseline spread preservation on hiked fixed subscriptions) match the spec.
   - Verified via `test_027_criterion_5_fixed_variable_and_price_change_math` and `test_027_criterion_5b_prior_median_window_and_spread_cent_boundaries` (`PASSED`): returns `price_change_count == 4`, `fixed_count == 4`, `variable_count == 4`, including exact boundary `21.00 → 22.05` (`+5.0%`, `+$1.05`) and `hiked sub` remaining `fixed`.
6. **PASS** — Dismiss/restore lifecycle, idempotent re-dismiss, blank-key `422`, no-transaction dismissed enrichment (`null` fields), query-param `DELETE` with `/` in `merchant_key`, and nonexistent `404` all behave as specified.
   - Verified via `test_027_criterion_6_dismiss_and_restore_lifecycle` and `test_027_restore_pre_027_backup_creates_dismissed_table` (`PASSED`), plus live dismiss/restore persistence checks on port `8127`.
7. **PASS** — `GET /api/spending/recurring` on the freshly seeded demo database returns the exact expected totals and 5 active series in order.
   - Verified directly against `http://127.0.0.1:8127/api/spending/recurring` on the seeded demo DB (`200 OK`): `as_of_date == "2026-11-25"`, `active_count == 5`, `fixed_count == 2`, `variable_count == 3`, `new_count == 0`, `price_change_count == 3`, `dismissed_count == 0`, `total_yearly_cost == 34375.2`, `total_monthly_equivalent == 2864.6`, ordered `demo mortgage co` (`$28,800.00`), `city power & water` (`$2,930.88`, `+$416.40/yr`), `corner bistro` (`$1,421.52`, `+$226.80/yr`), `gas n go` (`$1,030.92`, `+$163.56/yr`), `streamflix` (`$191.88`); excluded `fresh market`, `acme corp payroll`, `demo credit card payment`, and `payment thank you`.
   - Also passed `test_027_criterion_7_demo_seed_recurring_series`.
8. **PASS** — Spending tab displays `🔁 Recurring & Subscriptions` (`#recurring-card`) directly below `💵 Cash Flow` (`#cashflow-card`) and above `📊 By Account` with no new top-level navigation tab, exact demo KPIs, 5 ordered table rows, badges, `Dismiss` buttons, and hidden `Dismissed` toggle.
   - Verified in Chromium (`1280×800`) on `http://127.0.0.1:8127` and visually inspected:
   - ![Demo default state](027-recurring-charges-and-subscripti.verification/criterion-08-demo-default.png)
9. **PASS** — Dismissing `Corner Bistro` updates KPIs (`$2,746.14` / `$32,953.68`, `4` active `2 fixed · 2 variable`, `2 price changes`) and shows `Dismissed (1)`, persists across page reload, and clicking `Restore` restores `Corner Bistro`, totals (`$2,864.60` / `$34,375.20`), and hides the dismissed panel/button across reload.
   - Verified in Chromium (`1280×800`) on `http://127.0.0.1:8127` and visually inspected:
   - ![Dismissed panel open](027-recurring-charges-and-subscripti.verification/criterion-09-dismissed-panel.png)
10. **PASS** — Adding two monthly charges (`NEW STREAMING APP`, `$14.99` on `2026-10-05` and `2026-11-05`) and two yearly charges (`ANNUAL CLOUD SUITE`, `$120.00` on `2025-11-15` and `2026-11-15`) on `Demo Credit Card` renders both rows with `New` and `Fixed` badges (`$14.99` / `$179.88` Monthly and `$120.00` / `$120.00` Yearly) and updates KPIs to `$2,889.59` monthly, `$34,675.08` yearly, `7` active (`4 fixed · 3 variable`), and `2 new · 3 price changes`.
    - Verified in Chromium (`1280×800`) on `http://127.0.0.1:8127` and visually inspected:
    - ![New monthly and yearly series](027-recurring-charges-and-subscripti.verification/criterion-10-new-and-yearly.png)
11. **PASS** — On a checkout with no database (`FINANCE_PIN_SHAKA=demo`), `#recurring-card` shows `No recurring charges detected yet. Import at least two months of transactions to spot subscriptions and recurring bills.` with 0 table rows and no `$NaN`, `null`, or `undefined`.
    - Verified in Chromium (`1280×800`) on `http://127.0.0.1:8127` and visually inspected:
    - ![Empty database state](027-recurring-charges-and-subscripti.verification/criterion-11-empty-state.png)
12. **PASS** — In a `390×844` mobile viewport, `#recurring-card`'s summary KPI grid stacks cleanly into 2 columns without overlap (`(34,7,155×65)`, `(201,7,155×65)`, `(34,84,155×86)`, `(201,84,155×86)`), `#recurring-table` scrolls horizontally inside `.rec-table-wrap` (`overflow-x: auto`, `clientWidth: 323`, `scrollWidth: 723`) with zero page-level horizontal overflow (`documentElement.scrollWidth == 390 <= innerWidth == 390`), and dismissing/restoring `Streamflix` works cleanly.
    - Verified in Chromium (`390×844`) on `http://127.0.0.1:8127` and visually inspected:
    - ![Mobile 390x844 viewport](027-recurring-charges-and-subscripti.verification/criterion-12-mobile.png)
