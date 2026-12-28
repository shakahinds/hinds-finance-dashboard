# Verification Report: 002 Side-by-side retirement scenarios

- **Issue:** #2
- **PR:** https://github.com/shakahinds/hinds-finance-dashboard/pull/75
- **Branch:** `feat/002-side-by-side-retirement-scenarios`
- **Commit verified:** `e1355f1`
- **Verifier model:** `Gemini 4 Neon (Medium)`
- **Date:** 2026-12-28 (`Y = 2026`)
- **Environment:** Isolated worktree (`/Users/shakahinds/bot-repos/hinds-finance-dashboard-002-side-by-side-retirement-scenarios`), `uvicorn backend.main:app --host 127.0.0.1 --port 8102`, seeded demo DB (`scripts/seed_demo_db.py`, login `shaka` / `demo`), Playwright Chromium (`1440x900` desktop, `390x844` & `393x852` mobile, `@media print`).

## Summary

- **PASS:** 16 / 16
- **FAIL:** 0 / 16
- **Test suite:** `.venv/bin/python -m pytest -q` → `592 passed in 59.33s`

## Acceptance Criteria Verdicts

1. **PASS** — Unauthenticated scenario endpoints return `401`, and a signed-in no-plan database returns `200 null` on `GET` and `400` on `POST`.
   - Live server (`127.0.0.1:8102`) without session cookies returned `401` for `GET /api/retirement/scenarios`, `POST /api/retirement/scenarios`, `PATCH /api/retirement/scenarios/1`, `DELETE /api/retirement/scenarios/1`, and `POST /api/retirement/scenarios/1/promote`.
   - On an empty database (`FINANCE_PIN_SHAKA=demo`, no saved plan), signed-in `GET /api/retirement/scenarios` returned `200` with JSON `null` and `POST /api/retirement/scenarios` returned `400` (`"Save a retirement plan before creating scenarios."`).

2. **PASS** — Built-in presets (`preset_optimistic`, `preset_average`, `preset_pessimistic`) use deterministic Monte Carlo, exact relative offsets with `0.0%` inflation floor, exact `GET /api/retirement` parity, and `drawdown_configured == false` handling when spending is `null`.
   - Verified via isolated `TestClient` with `inflation_pct: 0.2`, `return_volatility_pct: 12.0`: two consecutive `GET /api/retirement/scenarios` calls returned identical `mc_success_pct` values; `preset_optimistic` floored `inflation_pct` to `0.0` (`annual_return_pct: 7.5`); `preset_pessimistic` used `4.5%` / `1.2%`; `preset_average` matched `GET /api/retirement` with `0.0` deltas.
   - With `retirement_spending_monthly: null`, `base_drawdown_configured == false`, all 3 presets reported `drawdown_configured == false`, `mc_success_pct == null`, `mc_success_delta_pct == null`, and non-empty `trajectory`.

3. **PASS** — `POST /api/retirement/scenarios` clones Base Plan defaults when levers are omitted (`0.0` deltas) and evaluates custom overrides ordered by `custom_id ASC` after the 3 built-in presets.
   - `POST` with `{"name": "Base Clone"}` returned `200`, `kind == "custom"`, `id == f"custom_{custom_id}"`, `is_base_plan == false`, and `0.0` deltas vs. `preset_average`.
   - Additional custom scenarios overriding retirement age, spending, return/inflation, and Roth conversion strategies returned `200` with evaluated fields and deltas and appeared in `custom_id ASC` order after the 3 built-ins.

4. **PASS** — Deterministic single-person SSA FRA-67 auto-scaling, manual `ss_monthly_benefit` override, and earlier-retirement projections match spec reference values for `Y = 2026`.
   - `SS at 70` (omitting `ss_monthly_benefit`): `effective_ss_monthly_benefit == 2480.0`, `ss_benefit_auto_scaled == true`, `balance_at_age_90_real == 1067481.88`, `ending_balance_real == 1141359.65`, `lifetime_taxes_real == 20010.0`.
   - `SS at 62` (omitting `ss_monthly_benefit`): `effective_ss_monthly_benefit == 1400.0`, `ss_benefit_auto_scaled == true`, `ending_balance_real == 1082352.22`, `lifetime_taxes_real == 0.0`.
   - `SS at 70 Custom` (`ss_monthly_benefit: 2600.0`): `ss_benefit_auto_scaled == false`, `effective_ss_monthly_benefit == 2600.0`, `ending_balance_real > ss_at_70["ending_balance_real"]`.
   - `Retire at 60`: `retirement_ages == {"Shaka": 60}`, `balance_at_age_90_real == 833711.91`, `ending_balance_real == 876899.76`.

5. **PASS** — `PATCH`, `DELETE`, validation errors (`400`), duplicate names (`409`), unknown IDs (`404`), and the 20-custom-scenario cap (`400` on 21st) all behave per spec.
   - `PATCH` preserved unspecified fields and `created_at` while updating `updated_at`; `DELETE` returned `{"deleted": true, "id": id}` and left Base Plan and other scenarios intact.
   - Verified `400` for blank/whitespace names, reserved names (`Optimistic`, `average`, `Average (Base Plan)`, `PESSIMISTIC`), out-of-range return/inflation/spending, invalid Roth strategy, unknown person name, and 21st custom scenario; `409` for case-insensitive duplicate names on `POST` and `PATCH`; `404` for unknown IDs on `PATCH`, `DELETE`, and `POST .../promote`.

6. **PASS** — `POST /api/retirement/scenarios/{id}/promote` atomically promotes scenario levers into a new versioned `retirement_assumptions` row, updates `retirement_people` with resolved `effective_ss_monthly_benefit` (without double-scaling), preserves all non-lever Base Plan settings, and keeps the custom scenario saved with `0.0` deltas.
   - Verified all 8 non-lever fields (`state_tax_rate_pct: 6.5`, `heir_tax_rate_pct: 28.0`, `capital_gains_tax_rate_pct: 15.0`, `guardrail_cut_pct: 10.0`, `guardrail_trigger_pct: 25.0`, `spending_pattern: "smile"`, `withdrawal_order: "roth_first"`, `other_income_monthly: 500.0`) survived unchanged, `retirement_assumptions` row count incremented by 1, promoted response matched the scenario identically, and subsequent `GET /api/retirement/scenarios` reported `0.0` deltas and `effective_ss_monthly_benefit == 2480.0`.

7. **PASS** — Primary `life_expectancy < 90` returns `balance_at_age_90_real == null` with populated `ending_balance_real`, and backup/restore preserves custom scenarios and restores legacy SQLite backups lacking `retirement_scenarios`.
   - With `life_expectancy: 75`, every scenario returned `balance_at_age_90_real == null`, `balance_at_age_90 == null`, and non-null `ending_balance_real`.
   - `GET /api/backup` → delete scenario → `POST /api/restore` restored the custom scenario; dropping `retirement_scenarios` from a backup copy and restoring via `POST /api/restore` succeeded (`200`) and recreated the table cleanly.

8. **PASS** — Demo database `GET /api/retirement/scenarios` returns exact expected household metadata and `Y = 2026` preset metrics.
   - Live demo server (`127.0.0.1:8102`): `people_names == ["Alex", "Sam"]`, `primary_person == "Alex"`, `base_drawdown_configured == true`, `len(scenarios) == 3`.
   - `preset_optimistic`: `7.5%` / `2.0%`, `mc_success_pct == 81.1`, `balance_at_age_90_real == 5074925.59`, `ending_balance_real == 6926173.91`, `lifetime_taxes_real == 942751.16`, `depletion_year == null`, `status == "funded"`.
   - `preset_average`: `6.0%` / `2.5%`, `mc_success_pct == 53.6`, `balance_at_age_90_real == 1006731.41`, `ending_balance_real == 778040.53`, `lifetime_taxes_real == 462316.52`, `depletion_year == null`, `status == "funded"`.
   - `preset_pessimistic`: `4.5%` / `3.5%`, `mc_success_pct == 17.3`, `balance_at_age_90_real == 0.0`, `ending_balance_real == 0.0`, `lifetime_taxes_real == 292447.42`, `depletion_year == 2056`, `depletion_ages == {"Alex": 80, "Sam": 77}`, `status == "shortfall"`.

9. **PASS** — `GET /` HTML/CSS/JS contract places `#ret-scenarios-card` between `#retirement-line-chart` and `#ret-income-tax-card` (preserving `#ret-stress-card`, 8 nav tabs, `#tab-backup`, and `@media print` isolation).
   - Verified DOM order (`#retirement-line-chart` < `#ret-scenarios-card` < `#ret-income-tax-card` < `#ret-stress-card`), all required element IDs and wrappers (`.chart-scroll-wrap`, `.ret-scen-table-wrap`), `tabular-nums`, `formatWholeMoney` / `formatCompactMoney`, 8 `<nav class="tabs">` buttons, and `@media print` keeping `#tab-retirement` hidden (`display: none`) and `#tab-backup` intact (`display: block`).

10. **PASS** — On the demo database at desktop (`1440x900`), `#ret-scenarios-card` renders below `📈 Projection` and above `💵 Lifetime Income & Taxes` with `Today's $` active, all 3 built-in presets checked and plotted on `#retirement-scenarios-chart`, and exact formatted table figures.
    - Verified DOM coordinates (`projBottom: 3001 < scenTop: 3025`, `scenBottom: 3945 < incTop: 3969 < stressTop: 4588`), 3 plotted datasets (`Optimistic`, `Average (Base Plan)`, `Pessimistic`), and all table metrics (`Alex 58 / Sam 56`, `81.1%` / `53.6%` / `17.3%`, `$6,926,174` / `$5,074,926`, `$778,041` / `$1,006,731`, `$0` / `$0`, `$942,751` / `$462,317` / `$292,447`, `Funded through 2074`, `Shortfall 2056` / `Alex 80 / Sam 77`).
    - Screenshot: `specs/002-side-by-side-retirement-scenarios.verification/10-desktop-presets-1440x900.png`

11. **PASS** — `+ New Scenario` pre-fills from Base Plan, saving `Retire 2 Yrs Later` (`Alex 60 / Sam 58`) updates the table and overlay chart immediately, and persists across page reload.
    - Verified pre-filled editor values (`Alex 58`, `Sam 56`, `108000` with `= $9,000/mo`, `SS 67 / 67`, `6%`, `2.5%`, `none`).
    - Saved row displayed `Alex 60 / Sam 58`, `66.3%` (`+12.7 pp`), `$2,026,120` (`Age 90: $2,039,678`, `+$1,248,079 vs Base`), `$551,154` (`+$88,838 vs Base`), `Funded through 2074`, overlaid on the chart, and persisted after reload.
    - Screenshot: `specs/002-side-by-side-retirement-scenarios.verification/11-new-scenario-saved.png`

12. **PASS** — Unchecking presets filters `#retirement-scenarios-chart`, toggling `Today's $` / `Nominal $` updates chart and table values, and hovering year `2055` displays formatted tooltip balances.
    - Unchecking `Optimistic` and `Pessimistic` reduced chart datasets to `['Average (Base Plan)', 'Retire 2 Yrs Later']`.
    - Switching to `Nominal $` set `aria-pressed="true"`, updated column header and balances, and switching back restored `Today's $`.
    - Hovering `2055 (79/76)` rendered tooltip: `Average (Base Plan): $1,191,745` and `Retire 2 Yrs Later: $1,919,818`.
    - Screenshot: `specs/002-side-by-side-retirement-scenarios.verification/12-filtered-and-tooltip-2055.png`

13. **PASS** — Editing `Retire 2 Yrs Later` (`SS 70 / 70` with live SSA hints + `Roth fill 22%`) updates metrics immediately, and creating + deleting `Cut Spending` via inline confirmation removes only `Cut Spending`.
    - Verified live hints `Auto at 70: $3,968/mo` (Alex) and `Auto at 70: $2,604/mo` (Sam).
    - Saved row showed `SS 70 / 70 · Roth fill 22%`, `66.7%` (`+13.1 pp`), `$1,944,912` (`Age 90: $1,809,703`), and lower lifetime taxes `$471,283` (down from `$551,154`).
    - Created `Cut Spending` (`$90,000/yr`) and deleted it via `Delete` → `Confirm Delete`; `Retire 2 Yrs Later` and Base Plan remained intact.
    - Screenshot: `specs/002-side-by-side-retirement-scenarios.verification/13-edited-ss70-roth22-after-delete.png`

14. **PASS** — `Promote` → `Confirm Promote` on `Retire 2 Yrs Later` updates `#retirement-form` and all Retirement tab sections so `Average (Base Plan)` matches `Retire 2 Yrs Later` with `0` deltas while keeping the custom scenario saved.
    - Verified `#retirement-form` inputs updated to Alex `60` / SS `70` / `$3,968`, Sam `58` / SS `70` / `$2,604`, Roth `fill_bracket` `22%`.
    - Verified `Average (Base Plan)` and `Retire 2 Yrs Later` both show `66.7%`, `$1,944,912` (`Age 90: $1,809,703`), `$471,283` taxes, and `0.0 pp` / `$0 vs Base` deltas.
    - Screenshot: `specs/002-side-by-side-retirement-scenarios.verification/14-promoted-base-plan.png`

15. **PASS** — Starting the server on an empty database (`FINANCE_PIN_SHAKA=demo`, no saved retirement plan) shows only the empty-state prompt inside `#ret-scenarios-card` with controls, table, editor, and chart hidden.
    - Verified `#ret-scenarios-card` displays `"Save a retirement plan above to compare scenarios."` with `#ret-scen-new-btn`, `#ret-scenarios-table`, `#ret-scen-editor`, `#retirement-scenarios-chart`, and `#ret-scen-content` hidden and no `NaN`, `null`, or `undefined` text.
    - Screenshot: `specs/002-side-by-side-retirement-scenarios.verification/15-no-plan-empty-state.png`

16. **PASS** — Mobile viewports (`390x844` and `393x852`) wrap header controls cleanly, keep `#retirement-scenarios-chart` inside `.chart-scroll-wrap`, scroll `#ret-scenarios-table` inside `.ret-scen-table-wrap` with zero page horizontal overflow, and stack editor inputs with `>= 44px` touch buttons.
    - Verified `documentElement.scrollWidth == innerWidth` (`390` at `390x844`, `393` at `393x852`), `.ret-scen-table-wrap` `overflow-x: auto` scrollable inside card, `.chart-scroll-wrap` fits card bounds, and `#ret-scen-new-btn`, `#ret-scen-save-btn`, `#ret-scen-cancel-btn` all measure `44px` height.
    - Screenshots: `specs/002-side-by-side-retirement-scenarios.verification/16-mobile-393x852-card.png`, `specs/002-side-by-side-retirement-scenarios.verification/16-mobile-393x852-editor.png`
