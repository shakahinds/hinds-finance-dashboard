# Verification Report — 017: Safe spending and earliest retirement date

- **Issue:** #17
- **PR:** #81
- **Branch:** `feat/017-safe-spending-and-earliest-retirement`
- **Commit verified:** `3983d2e`
- **Verifier model:** `Gemini 4 Neon (Medium)`
- **Date:** 2026-12-28
- **Environment:** Local uvicorn on `http://127.0.0.1:8117` (fresh seeded demo database via `scripts/seed_demo_db.py`, login `shaka` / `demo`; plus fresh empty database with `FINANCE_PIN_SHAKA=demo` for criterion 14 and isolated temporary SQLite databases via `TestClient` for synthetic fixture criteria 2–6); Playwright headless Chromium (`1280×800` desktop, `390×844` mobile).
- **Full pytest suite:** `645 passed in 125.13s` (`.venv/bin/python -m pytest -q`).

## Summary

- **PASS:** 14 / 15
- **FAIL:** 1 / 15 (Criterion 15 — mobile `390×844` horizontal overflow in `.ret-solver-sensitivity-grid`)

## Acceptance Criteria Verdicts

1. **PASS** — Auth guard, empty-DB response, and query parameter validation on `GET /api/retirement/solver`.
   - Unauthenticated `GET /api/retirement/solver` on `127.0.0.1:8117` returned `401`.
   - Signed-in `GET /api/retirement/solver` on a fresh database with no saved retirement plan returned `200` with JSON `null`.
   - Signed-in requests with `target_success_pct=65`, `83`, `100` and `min_legacy_real=-1` each returned `400`.
2. **PASS** — Single-person deterministic safe spending, `$50/mo` flooring, legacy floor, and unreachable floor.
   - Default (`target_success_pct=85`, `min_legacy_real=0`): `mc_runs=1`, `spending_step=50`, `drawdown_configured=True`, `has_drawdown_years=True`, `current_plan.success_pct=0.0`, `safe_spending` `status="ok"`, `monthly_amount=1000.0`, `annual_amount=12000.0`, `achieved_success_pct=100.0`, `delta_vs_current=-500.0`; 5-entry `sensitivity_curve` `[75, 80, 85, 90, 95]` all `$1,000/mo` with only `85` having `is_selected_target=True`.
   - `min_legacy_real=30000`: `monthly_amount=750.0`, `achieved_success_pct=100.0`, `delta_vs_current=-750.0`.
   - `min_legacy_real=200000`: `status="unreachable"`, `monthly_amount=None`, `annual_amount=None`, `delta_vs_current=None`, `achieved_success_pct=0.0`.
3. **PASS** — Automatic pre-Medicare healthcare impact on safe spending and earliest retirement age.
   - With `pre_medicare_health_monthly=0`: `safe_spending.monthly_amount=1650.0`, `earliest_retirement.individual[0]` `status="ok"`, `earliest_age=55`, `earliest_year=2026`, `delta_years=-5`, `achieved_success_pct=100.0`.
   - Re-saved with `pre_medicare_health_monthly=1000`: `safe_spending.monthly_amount=1250.0`, `earliest_retirement.individual[0]` `status="ok"`, `earliest_age=59`, `earliest_year=2030`, `delta_years=-1`, `achieved_success_pct=100.0`.
4. **PASS** — Preserved unvested RSU vests across safe spending and earliest retirement solves.
   - Without grant: `safe_spending.monthly_amount=800.0`, `earliest_age=62`, `delta_years=2`.
   - After inserting unvested equity grant (`unvested_quantity=1000`, `current_value=100000`, `next_vest_date=2029-03-15`, `rsu_vest_tax_rate_pct=40`): `rsu_vests_preserved=True`, `safe_spending.monthly_amount=1300.0`, `earliest_age=57`, `earliest_year=2028`, `delta_years=-3`, `achieved_success_pct=100.0`.
5. **PASS** — Two-person individual and joint earliest retirement plus single-person `joint=None`.
   - Two-person deterministic plan: `safe_spending.monthly_amount=1800.0`, non-empty `individual_note`, `Alex` (`earliest_age=57`, `earliest_year=2028`, `delta_years=-5`, `100.0%`), `Sam` (`earliest_age=53`, `earliest_year=2027`, `delta_years=-7`, `100.0%`), `joint` (`earliest_year=2032`, `current_household_retirement_year=2034`, `delta_years=-2`, `100.0%`, `Alex: 61 (-1)`, `Sam: 58 (-2)`).
   - Single-person plan (criterion 2): `len(earliest_retirement.individual) == 1` and `earliest_retirement.joint is None`.
6. **PASS** — Boundary plans: blank spending goal, zero drawdown years, and unreachable earliest retirement.
   - Blank spending (`None`): `drawdown_configured=False`, `has_drawdown_years=True`, `current_plan.success_pct=None`, `safe_spending.monthly_amount=1000.0`, `delta_vs_current=None`, all 5 curve entries `$1,000/mo` with `delta_vs_current=None`, `individual[0].status="no_spending_goal"`, `earliest_age=None`.
   - Zero drawdown years (`retirement_age=70`): `drawdown_configured=True`, `has_drawdown_years=False`, `safe_spending.status="no_drawdown_years"`, all curve entries `"no_drawdown_years"`, while `individual[0]` solved `status="ok"`, `earliest_age=60`.
   - Unreachable (`$0` balance, `$5,000/mo` spending): `individual[0].status="unreachable"`, `earliest_age=None`.
7. **PASS** — Demo database Monte Carlo determinism, target/legacy sweeps, and Apply-to-Plan parity.
   - Repeat calls to `GET /api/retirement/solver` returned byte-identical JSON (`mc_runs=1000`).
   - Default (`85%`, `$0`): `current_plan` `$9,000/mo`, `53.6%` (exact match to `GET /api/retirement`'s `monte_carlo.success_pct=53.6`); `safe_spending` `$6,800/mo` (`$81,600/yr`, `85.3%`, `-$2,200/mo`); `sensitivity_curve` `[(75, 7450.0, 75.5, -1550.0), (80, 7150.0, 80.0, -1850.0), (85, 6800.0, 85.3, -2200.0), (90, 6400.0, 90.3, -2600.0), (95, 5950.0, 95.1, -3050.0)]`; `Alex` `65` (`2041`, `+7`, `86.9%`), `Sam` `62` (`2041`, `+6`, `85.3%`); `joint` `2041` (`+6`, `87.3%`, `Alex: 65`, `Sam: 62`).
   - `target_success_pct=70&min_legacy_real=0`: `$7,750/mo` (`70.2%`, `-$1,250/mo`), all 5 curve rows `is_selected_target=False`, `Alex 62` (`72.4%`), `Sam 59` (`70.5%`), `joint 2038` (`73.3%`).
   - `target_success_pct=85&min_legacy_real=250000`: `base_success_pct=53.6`, `success_pct=50.4`, `$6,450/mo` (`85.2%`, `-$2,550/mo`), curve `[7150.0, 6800.0, 6450.0, 6000.0, 5600.0]`, `Alex 66` (`86.7%`), `Sam 64` (`87.3%`), `joint 2042` (`Alex 66 / Sam 63`, `87.2%`).
   - Apply-to-Plan parity: saving `retirement_spending_monthly=6800` via `POST /api/retirement` yielded `monte_carlo.success_pct=85.3`.
8. **PASS** — `GET /` HTML structure, read-first ordering, required IDs, formatting, and zero external URLs.
   - Inside `<section id="tab-retirement">`: `#ret-pattern-card` (pos 2500) < `#ret-solver-card` (pos 3170) < `#retirement-form` (pos 6382), and `#ret-income-tax-card` (pos 25303) < `#ret-stress-card` (pos 27128).
   - Verified presence of `#ret-solver-target` (`70..95` with `85` selected), `#ret-solver-legacy` (`type="number" min="0"`), `#ret-solver-recalc-btn`, `#ret-solver-empty`, `#ret-solver-content`, `#ret-solver-kpis`, `#ret-solver-assumptions-note`, `#retirement-solver-chart` inside `.chart-scroll-wrap`, `#ret-solver-table` inside `.ret-solver-table-wrap`.
   - Inline script fetches `/api/retirement/solver`, uses `formatWholeMoney` and `tabular-nums`, and contains zero external `<script>`, `<link>`, or `<img>` URLs.
9. **PASS** — Default Retirement tab solver card on desktop (`1280×800`) on demo data.
   - Confirmed heading `🎯 Safe Spending & Earliest Retirement`, target `85%`, legacy `0`, all 4 KPI cards (`$6,800/mo`, Joint `2041` `Alex 65 / Sam 62`, Alex `Age 65`, Sam `Age 62`) with enabled `Apply to Plan` buttons, assumptions note, Chart.js sensitivity curve with `Current Plan` diamond marker, and 5-row table with `85%` highlighted (`is-selected`, `aria-current="true"`).
   - Screenshot: [c09-default-desktop.png](017-safe-spending-and-earliest-retirement.verification/c09-default-desktop.png)
10. **PASS** — Interactive target (`70%`) and legacy floor (`$250,000`) updates on desktop.
    - Changing `#ret-solver-target` to `70%` updated KPIs to `$7,750/mo` (`-$1,250/mo`, `70.2%`), Joint `2038` (`Alex 62 / Sam 59`, `+3 yrs`, `73.3%`), Alex `Age 62`, Sam `Age 59`.
    - Switching back to `85%`, entering `250000` in `#ret-solver-legacy`, and clicking `Update` updated KPIs to `$6,450/mo` (`-$2,550/mo`, `85.2%`, `$250,000 legacy floor`), Joint `2042` (`Alex 66 / Sam 63`, `87.2%`), Alex `Age 66`, Sam `Age 64`, and table rows to `$7,150 / $6,800 / $6,450 / $6,000 / $5,600`.
    - Screenshots: [c10-target-70.png](017-safe-spending-and-earliest-retirement.verification/c10-target-70.png), [c10-legacy-250k.png](017-safe-spending-and-earliest-retirement.verification/c10-legacy-250k.png)
11. **PASS** — Apply to Plan (Max Safe Monthly Spending) highlights without auto-saving, then persists on Save & Project.
    - Clicking `#ret-solver-apply-spending` set `#ret-spending` to `6800` with `.ret-apply-highlight`, displayed unsaved toast and `#ret-status` notice (`Applied $6,800/mo spending — click Save & Project to persist.`), while `GET /api/retirement` still returned `9000`.
    - Clicking `Save & Project` persisted `6800` (`monte_carlo.success_pct=85.3`), updated headline `Chance of success` to `85%`, cleared `.ret-apply-highlight`, and refreshed `#ret-solver-card` to `$0/mo vs. current $6,800/mo`.
    - Screenshots: [c11-apply-spending-unsaved.png](017-safe-spending-and-earliest-retirement.verification/c11-apply-spending-unsaved.png), [c11-apply-spending-saved.png](017-safe-spending-and-earliest-retirement.verification/c11-apply-spending-saved.png)
12. **PASS** — Apply to Plan for Individual (Alex) and Joint retirement ages, then persist on Save & Project.
    - After resetting spending to `$9,000/mo`, clicking Alex's `Apply to Plan` updated only `#ret-p0-retirement_age` to `65` with `.ret-apply-highlight` while `#ret-p1-retirement_age` stayed `56` (unhighlighted) and `GET /api/retirement` remained `[('Alex', 58), ('Sam', 56)]`.
    - Clicking Joint `Apply to Plan` set `#ret-p0-retirement_age=65` and `#ret-p1-retirement_age=62`, both with `.ret-apply-highlight`, still unsaved.
    - Clicking `Save & Project` persisted `[('Alex', 65), ('Sam', 62)]` (`monte_carlo.success_pct=87.3`), cleared highlights, and updated headline `Chance of success` to `87%`.
    - Screenshots: [c12-apply-alex-unsaved.png](017-safe-spending-and-earliest-retirement.verification/c12-apply-alex-unsaved.png), [c12-apply-joint-saved.png](017-safe-spending-and-earliest-retirement.verification/c12-apply-joint-saved.png)
13. **PASS** — Blank spending goal keeps Max Safe Monthly Spending and sensitivity table while showing earliest-retirement prompt.
    - Clearing `#ret-spending` (with demo ages Alex `58`, Sam `56`) and clicking `Save & Project` kept `$6,800/mo` (`Delta: —`) and all 5 sensitivity table rows, displayed `Set a monthly retirement spending goal above and save to solve earliest retirement dates.`, and contained no `NaN`, `null`, or `undefined` tokens.
    - Screenshot: [c13-blank-spending.png](017-safe-spending-and-earliest-retirement.verification/c13-blank-spending.png)
14. **PASS** — Fresh empty database (no saved retirement plan) shows empty state with content hidden.
    - Server started on `127.0.0.1:8117` with `FINANCE_PIN_SHAKA=demo` and no `data/finance.db`. Opening Retirement tab displayed `Save a retirement plan above to solve safe spending and earliest retirement dates.` with `#ret-solver-content` hidden (`display: none`) and neither `#retirement-solver-chart` nor `#ret-solver-kpis` visible.
    - Screenshot: [c14-empty-db.png](017-safe-spending-and-earliest-retirement.verification/c14-empty-db.png)
15. **FAIL** — Mobile `390×844` viewport suffers horizontal page overflow (`document.documentElement.scrollWidth = 673 > window.innerWidth = 390`, `+283px` overflow) inside `.ret-solver-sensitivity-grid`.
    - Controls (`#ret-solver-target`, `#ret-solver-legacy`, `#ret-solver-recalc-btn` all `44px` tall), single-column KPI cards (`329px` wide), and `#mobile-bottom-nav` rendered cleanly.
    - **Defect:** `.ret-solver-sensitivity-grid` (`clientWidth: 329px`, `scrollWidth: 642px`) has two direct `<div>` grid items whose computed `min-width` is `auto` (missing `min-width: 0` on `.ret-solver-sensitivity-grid > *`). Because CSS Grid defaults items to `min-width: auto`, both children expand to `642px` (`right: 673px`) to accommodate `.chart-scroll-inner.chart-scroll-wide`, pushing both the chart and sensitivity table past the `390px` viewport edge instead of scrolling inside `.chart-scroll-wrap` and `.ret-solver-table-wrap`.
    - **Expected:** `document.documentElement.scrollWidth <= window.innerWidth` (`<= 390`) with horizontal scrolling contained strictly inside `.chart-scroll-wrap` and `.ret-solver-table-wrap`.
    - **Suggested fix:** Add `.ret-solver-sensitivity-grid > * { min-width: 0; }` (and verify `.ret-solver-table-wrap` / `.chart-scroll-wrap` constrain `max-width: 100%`) in `frontend/index.html`.
    - Screenshots: [c15-mobile-top.png](017-safe-spending-and-earliest-retirement.verification/c15-mobile-top.png), [c15-mobile-sensitivity.png](017-safe-spending-and-earliest-retirement.verification/c15-mobile-sensitivity.png)
