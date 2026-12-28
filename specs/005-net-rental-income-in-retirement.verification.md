# Verification Report: 005 — Count net rental income as retirement income

- **Issue:** #5
- **PR:** https://github.com/shakahinds/hinds-finance-dashboard/pull/78
- **Branch:** `feat/005-net-rental-income-in-retirement`
- **Commit verified:** `8ab031f`
- **Verifier model:** Gemini 4 Neon (Medium)
- **Date:** 2026-12-28
- **Environment:** Seeded demo database (`scripts/seed_demo_db.py`, `shaka` / `demo`) on `http://127.0.0.1:8105`, Playwright headless Chromium (`1440×900` desktop, `393×852` and `390×844` mobile), full pytest suite (`626 passed in 67.90s`, including `12/12` in `tests/acceptance/test_005_net_rental_income_in_retirement.py`).

## Summary

- **PASS:** 13
- **FAIL:** 0

## Acceptance Criteria Verdicts

1. **PASS** — `GET /api/retirement/rental-summary` accurately computes configured run-rate and trailing 12-month actual net rental cash flow, omits primary residences without rental activity, ignores inactive/expired/future fixed costs, counts credit card charges as expenses, excludes transactions older than 12 months, and returns `401` when unauthenticated.
   - Verified via `test_005_criterion_1_rental_summary_configured_and_trailing_12m` (PASSED) and live unauthenticated probe (`GET /api/retirement/rental-summary` → `401 Unauthorized`; authenticated fresh demo DB → `200 OK` with `window_start_month: "2026-01"`, `window_end_month: "2026-12"`, `property_count: 0`).

2. **PASS** — Multi-property USD/EUR FX conversion and PM statement reconciliation (`gross_statement` vs `net_bank`) prevent double-counting of reconciled bank deposits.
   - Verified via `test_005_criterion_2_multi_currency_and_pm_reconciliation` (PASSED): `property_count == 2`, `configured_run_rate.annual_net_cash_flow_usd == 31800.0`, `monthly_net_cash_flow_usd == 2650.0`, `gross_statement` TTM (`3000.0` gross / `300.0` opex / `2700.0` net) switching cleanly to `net_bank` (`2700.0` gross / `0.0` opex / `2700.0` net).

3. **PASS** — `POST /api/retirement` and `GET /api/retirement` auto-enable `include_rental_income` when net rental > 0, support switching between `configured_run_rate` and `trailing_12m_actual`, honor explicit `include_rental_income: false`, flow net rental income in drawdown years only (`0.0` during accumulation), and include net rental in `summary.income_coverage_pct`.
   - Verified via `test_005_criterion_3_projection_toggle_source_and_accumulation_phase` (PASSED).

4. **PASS** — `rental_income_growth_pct` defaults to plan inflation (`None`, also tracking stressed `cum_infl` under `GET /api/retirement/stress-tests`) and supports explicit fixed growth rates (`5.0%`, `0.0%`).
   - Verified via `test_005_criterion_4_growth_rate_and_stress_tests` (PASSED).

5. **PASS** — `rental_taxable_pct` (default `100.0%`, e.g. `50.0%` or `0.0%`) reduces federal/state ordinary-income taxes and Roth `fill_bracket` consumption without reducing spendable rental cash flow (`rental_income`, `gap`, `total_spendable_income`).
   - Verified via `test_005_criterion_5_taxable_pct_depreciation_shield_and_roth_conversions` (PASSED) and live demo projection comparison (age 60 drawdown taxes dropped from `$25,321.94` at `100%` taxable to `$24,940.12` at `50%` taxable while `rental_income` stayed `$12,000.00`).

6. **PASS** — Cash-flow-negative properties clamp household total to `$0.0` (`is_clamped: true`) with negative properties listed in `negative_properties_configured`, default `include_rental_income` to `False`, and net positive + negative multi-property households before clamping while still flagging the negative property.
   - Verified via `test_005_criterion_6a_single_negative_property_clamping` and `test_005_criterion_6b_multi_property_positive_and_negative` (both PASSED).

7. **PASS** — `rental_income_end_age` stops rental income starting the year `people[0]` reaches `end_age` (including surviving-spouse years), while `null` continues rental income for the full drawdown horizon.
   - Verified via `test_005_criterion_7_rental_income_end_age_and_surviving_spouse` (PASSED) and live demo projection (`end_age: 70` → age 69 `rental_income == 12000.0`, age 70+ all `0.0`).

8. **PASS** — Live reactivity without re-saving `/api/retirement`, `400` input validation on invalid rental parameters, idempotent live DB migration (`init_db(seed_users=False)`), fresh demo seed compatibility (`include_rental_income is False`, `0.0` across all 49 rows), and Plan Report integration (`GET /api/report/plan` includes all 6 rental assumption keys) all work as specified.
   - Verified via `test_005_criterion_8a_live_reactivity_and_validation`, `test_005_criterion_8b_migration_safety`, and `test_005_criterion_8c_demo_seed_and_plan_report` (all PASSED), plus live server checks: updating `Austin Rental` `monthly_rent` from `$3,200` to `$3,500` via `POST /api/rental/config` immediately updated `GET /api/retirement` `effective_rental_income_annual_usd` to `15600.0` and `#ret-rental-active-badge` to `+$1,300/mo ($15,600/yr)`; fresh demo `GET /api/report/plan` returned all 6 expected keys under `retirement.assumptions`.

9. **PASS** — Structural HTML and script checks on `GET /` confirm `#ret-rental-panel` and all required controls exist inside `#retirement-form` in `#tab-retirement`, zero rental data-entry forms or legacy `onclick="useRentalIncome()"` button exist in `#tab-retirement`, and inline JS preserves `monthly_net_cash_flow_usd`, fetches `/api/retirement/rental-summary`, plots `'Net rental income'`, renders the `Net rental` table column, uses `formatWholeMoney` with `tabular-nums`, and never formats negatives as `$-`.
   - Verified via `test_005_criterion_9_frontend_structure_and_script_contracts` (PASSED) and live DOM/computed-style checks (`fontVariantNumeric: "tabular-nums"` on `#ret-rental-active-badge`, `#ret-rental-cfg-val`, `#ret-rental-ttm-val`).

10. **PASS** — On the fresh seeded demo database, `#tab-retirement` renders `#ret-rental-panel` alongside `#ret-other-income` with no legacy `"Use net rental income"` button, `#ret-include-rental` unchecked, both Configured run-rate and Trailing 12-month actual at `$0/mo`, an empty-state hint pointing to **Data & Settings → Rental**, and clicking **`Manage Rental Data →`** jumps directly to `#tab-backup`'s `#rental-config-card`.
    - Screenshots: [`10-empty-state-desktop.png`](005-net-rental-income-in-retirement.verification/10-empty-state-desktop.png), [`10-manage-rental-jump.png`](005-net-rental-income-in-retirement.verification/10-manage-rental-jump.png).

11. **PASS** — With `Austin Rental` configured (`$3,200/mo` rent, `$400/mo` operating, `$1,800/mo` mortgage → `+$1,000/mo` / `+$12,000/yr`) plus 2 recent months of TTM transactions with a `$1,400` repair (`$83/mo` / `$1,000/yr` actual), `#ret-rental-panel` displays both sources side by side with `tabular-nums` and `#ret-include-rental` checked by default; **Save & Project** renders the gold (`#ffd60a`) `Net rental income` stacked bar series and legend entry, tooltip shows `Net rental income: $12,000` in drawdown years, the `Net rental` table column is populated (39 drawdown rows), and unchecking `#ret-include-rental` removes the series and zeroes the column.
    - Screenshots: [`11-rental-panel-desktop.png`](005-net-rental-income-in-retirement.verification/11-rental-panel-desktop.png), [`11-chart-tooltip-desktop.png`](005-net-rental-income-in-retirement.verification/11-chart-tooltip-desktop.png), [`11-year-table-desktop.png`](005-net-rental-income-in-retirement.verification/11-year-table-desktop.png), [`11-excluded-chart-desktop.png`](005-net-rental-income-in-retirement.verification/11-excluded-chart-desktop.png).

12. **PASS** — With `Taxable % = 50`, `Net rental growth rate = 0`, and `End rental income at age = 70`, drawdown taxes decrease (`$25,321.94` → `$24,940.12` in first drawdown year) while cash flow remains `$12,000`; `Today's $` bars visibly decline in real value each year (`$9,608.74`, `$9,374.38`, `$9,145.74`, ...), switching to `Nominal $` (`#ret-income-basis-nominal`) shows flat `$12,000` bars across all 10 drawdown years through age 69, and `Net rental income` drops to `$0` starting at Alex's age 70 on both chart and table.
    - Screenshots: [`12-todays-dollars-end-age-70.png`](005-net-rental-income-in-retirement.verification/12-todays-dollars-end-age-70.png), [`12-nominal-dollars-flat-12k.png`](005-net-rental-income-in-retirement.verification/12-nominal-dollars-flat-12k.png).

13. **PASS** — When `Austin Rental` is cash-flow negative (`-$500/mo` raw configured run-rate), `#ret-rental-warning-banner` prominently names `Austin Rental` and `-$500/mo` (ASCII `-` before `$`, never `$-500`) stating negative net rental income is clamped to `$0/mo`, the chart plots no negative bars, **Data & Settings → Plan Summary Report** (`#plan-report-card`) cleanly displays the `Net rental income` assumption row (`#rental-config-card` remains `.no-print`), and mobile viewports (`393×852` and `390×844`) stack `#ret-rental-panel` cleanly with zero horizontal scroll (`scrollWidth === innerWidth`) or clipped controls.
    - Screenshots: [`13-negative-warning-desktop.png`](005-net-rental-income-in-retirement.verification/13-negative-warning-desktop.png), [`13-plan-report-desktop.png`](005-net-rental-income-in-retirement.verification/13-plan-report-desktop.png), [`13-mobile-393x852.png`](005-net-rental-income-in-retirement.verification/13-mobile-393x852.png).
