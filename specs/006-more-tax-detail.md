# 006: More tax detail — NIIT, IRMAA, senior deduction, yearly dividend tax

Issue: #6 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

The Retirement tab models the remaining federal retirement tax effects that materially change high-income drawdown and Roth conversion math: automatic 2026 Medicare Part B/D IRMAA surcharges with the statutory 2-year MAGI lookback and cliff warning flags, automatic 3.8% Net Investment Income Tax (NIIT) above statutory unindexed thresholds, configurable yearly qualified dividend tax drag on the taxable brokerage bucket (default `1.5%`, editable to `0%`), the automatic permanent IRS 65+ additional standard deduction, and an optional toggle for the temporary 2025–2028 `$6,000` senior bonus deduction. The household sees these tax effects across projection balances, `Lifetime taxes and penalties`, Roth conversion comparisons, `Lifetime Income & Taxes` tooltips, `#ret-warnings`, and `Year-by-year detail` hover breakdowns.

## Non-goals

- No Alternative Minimum Tax (AMT), state-specific capital gains or IRMAA rules, state senior deductions, itemized deductions, or Social Security provisional-income phase-in formula (`85%` federal taxable share and flat `state_tax_rate_pct` stay unchanged).
- No separate ordinary vs. qualified dividend split on the taxable bucket; all yearly brokerage dividends are taxed at `capital_gains_tax_rate_pct` (qualified dividend rate) plus applicable `3.8%` NIIT, and step-up in basis at death remains out of scope.
- No automatic Roth-conversion IRMAA-ceiling optimizer or SSA-44 life-changing-event appeals; the engine computes statutory IRMAA tiers and emits clear cliff warning flags so the user can adjust conversion brackets or timing.
- No changes to `scripts/seed_demo_db.py`, the 5 existing Stress Tests presets (`year1_crash`, `lost_decade`, `high_inflation`, `ss_cut`, `longevity_shock`), `_REQUIRED_RESTORE_SCHEMA`, or the Home Overview tab.
- No external network fetches for tax tables or CDN assets; all 2026 IRS and CMS tables are built in offline.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`), which is the year of `projection[0]`. Projection row `i` (`i >= 1`) is calendar year `Y + i`, with start-of-year inflation factor `t = cum_infl[i - 1]` and tax-table inflation scale `scale` (equal to `(1 + inflation_pct / 100) ** max(Y + i - 2026, 0)` in the Base Plan).

"API and data changes" specifies every constant, table, field name, default, validation rule, and formula. "Test setup" shows how to build the plans below through the HTTP API.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated request (session cookie cleared), **when** `GET /api/retirement` is called, **then** it returns `401`. **Given** a signed-in session saving a plan via `POST /api/retirement` that omits `taxable_dividend_yield_pct` and `senior_bonus_deduction_enabled`, **when** read back from the `POST` response, `GET /api/retirement`, and `GET /api/report/plan`, **then** `taxable_dividend_yield_pct == 1.5`, `senior_bonus_deduction_enabled == false`, every `projection` row contains `dividend_income`, `dividend_tax`, `niit_tax`, `irmaa_surcharge`, `magi`, and `senior_deduction` (all `0.0` on row `0`), and `summary` contains `lifetime_niit_real`, `lifetime_irmaa_real`, `lifetime_dividend_tax_real`, and `irmaa_cliff_years`. **When** custom values (`taxable_dividend_yield_pct: 3.0`, `senior_bonus_deduction_enabled: true`, and then `taxable_dividend_yield_pct: 0.0`, `senior_bonus_deduction_enabled: false`) are saved via `POST /api/retirement`, **then** `GET /api/retirement` and `GET /api/report/plan` return those exact saved values. **When** `POST /api/retirement` is called with `taxable_dividend_yield_pct < 0` or `taxable_dividend_yield_pct > 20`, **then** each returns `400`.
2. **Given** a Single retiree age `64` (`birth_year: Y - 64`, `retirement_age: 64`, `life_expectancy: 68`) with `$100,000` taxable brokerage (`taxable_cost_basis_pct: 100`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`, `taxable_dividend_yield_pct: 0.0`, `retirement_spending_monthly: 0.0`, `other_income_monthly: 50000 / 12`), **when** saved with `senior_bonus_deduction_enabled: false`, **then** row `1` (`Y+1`, age `65`) has `senior_deduction == 2050.0` and `taxes == 3574.0` (standard deduction `$16,100 + $2,050 = $18,150`, all dollar checks within `$0.02`). **When** re-saved with `senior_bonus_deduction_enabled: true` (and `Y == 2026`, so rows `1`, `2`, `3` are `2027`, `2028`, `2029`), **then**:
   - row `1` (`2027`, MAGI `$50,000 <= $75,000`) has `senior_deduction == 8050.0` (`$2,050 + $6,000`) and `taxes == 2854.0`;
   - row `2` (`2028`) has `senior_deduction == 8050.0` and `taxes == 2854.0`;
   - row `3` (`2029`, after sunset) has `senior_deduction == 2050.0` and `taxes == 3574.0`.
   - **When** re-saved with `other_income_monthly: 125000 / 12` (`$125,000/yr`, `$50,000` above the `$75,000` Single phaseout threshold -> `6%` reduction of `$3,000`, and inside Single Tier 1 IRMAA `$109,000 < $125,000 <= $137,000`), **then** in `2027` (`Y == 2026`) row `1` has `senior_deduction == 5050.0` (`$2,050 + $3,000`), `irmaa_surcharge == 1148.4`, and `taxes == 18707.4` (`$17,559.0` federal + `$1,148.4` IRMAA), compared to `senior_deduction == 2050.0`, `irmaa_surcharge == 1148.4`, and `taxes == 19390.4` (`$18,242.0` federal + `$1,148.4` IRMAA) with the toggle off.
   - **Given** a Married Filing Jointly household where both spouses are age `64` (`birth_year: Y - 64`, `retirement_age: 64`, `life_expectancy: 68`) with `other_income_monthly: 180000 / 12` (`$180,000/yr`, `$30,000` above `$150,000` MFJ threshold -> `$4,200` bonus per spouse = `$8,400` total) and `senior_bonus_deduction_enabled: true`, **then** (when `Y == 2026`) row `1` (`2027`) has `senior_deduction == 11700.0` (`$3,300 + $8,400`) and `taxes == 19366.0`, while row `3` (`2029`, sunset) has `senior_deduction == 3300.0` and `taxes == 21214.0`.
   - **Given** the Single age `64` plan with `inflation_pct: 5.0` and `senior_bonus_deduction_enabled: false`, **when** `Y == 2026`, **then** row `1` (`2027`) scales the permanent 65+ deduction to `senior_deduction == 2152.5` (`2050.0 * 1.05`).
3. **Given** a Single person age `60` (`birth_year: Y - 60`, `retirement_age: 65`, `life_expectancy: 66`) with `$100,000` taxable brokerage (`taxable_cost_basis_pct: 50.0`, `capital_gains_tax_rate_pct: 20.0`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`, `retirement_spending_monthly: 0.0`), **when** saved with default `taxable_dividend_yield_pct` (`1.5`), **then** row `1` (accumulation year) has `dividend_income == 1500.0`, `dividend_tax == 300.0`, `taxes == 300.0`, `taxable_balance == 99700.0`, and `taxable_basis == 51200.0` (total return is not double-counted, and reinvested after-tax dividends increase basis so remaining unrealized gain is `$48,500`, zero double taxation). **When** re-saved with `taxable_dividend_yield_pct: 0.0`, **then** row `1` has `dividend_income == 0.0`, `dividend_tax == 0.0`, `taxes == 0.0`, `taxable_balance == 100000.0`, `taxable_basis == 50000.0`, and `summary.lifetime_dividend_tax_real == 0.0`. **Given** a retired Single person age `60` (`retirement_age: 60`) with `$200,000` taxable brokerage (`taxable_cost_basis_pct: 50.0`, `capital_gains_tax_rate_pct: 20.0`, `taxable_dividend_yield_pct: 2.0`, `retirement_spending_monthly: 2000.0`, `0%` return/inflation/state), **when** saved, **then** row `1` has `dividend_income == 4000.0`, `dividend_tax == 800.0`, `magi >= 4000.0`, and `abs(total_spendable_income - total_outflow) <= 0.02`.
4. **Given** a Single retiree age `61` (`birth_year: Y - 61`, `retirement_age: 60`, `life_expectancy: 63`) with `$1,000,000` taxable brokerage (`taxable_cost_basis_pct: 100.0`, `capital_gains_tax_rate_pct: 15.0`, `taxable_dividend_yield_pct: 5.0`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`, `retirement_spending_monthly: 1000.0`, `other_income_monthly: 15000.0`), **when** saved via `POST /api/retirement`, **then** row `1` has `dividend_income == 50000.0`, `magi == 230000.0`, `niit_tax == 1140.0` (`3.8% * min(50000, 230000 - 200000)`), `niit_tax` is included in `taxes`, and `summary.lifetime_niit_real >= 1140.0`. **When** a second spouse (age `61`, retired) is added so filing status becomes MFJ with the same `$230,000` MAGI (`<= $250,000`), **then** row `1` has `niit_tax == 0.0`. **When** MFJ `other_income_monthly` is raised to `260000 / 12` with `$800,000` brokerage (`5.0%` yield -> `$40,000` dividend, `MAGI == $300,000`, `NII == $40,000`), **then** row `1` has `niit_tax == 1520.0` (`3.8% * min(40000, 300000 - 250000)`). **Given** a Single retiree age `74` with `$3,000,000` pretax IRA and `$0` brokerage/rental (`NII == 0`, `RMD > $100,000`, `other_income_monthly: 15000.0` -> `MAGI > $300,000`), **then** `niit_tax == 0.0`. **Given** the first Single plan with `inflation_pct: 10.0` (`other_income_monthly: 15000.0`, `$1,000,000` brokerage, `taxable_dividend_yield_pct: 5.0`), **then** on row `2` NIIT still uses the **unindexed** `$200,000` threshold (`abs(row2["niit_tax"] - 0.038 * min(row2["dividend_income"], max(0.0, row2["magi"] - 200000.0))) <= 0.05`).
5. **Given** a Single retiree age `64` (`birth_year: Y - 64`, `retirement_age: 64`, `life_expectancy: 66`, `$100,000` taxable at `100%` basis, `0%` return/inflation/state/CG, `taxable_dividend_yield_pct: 0.0`, `retirement_spending_monthly: 0.0`), **when** saved across each 2026 CMS Single IRMAA tier via `other_income_monthly` (`109000/12`, `109001/12`, `137001/12`, `171001/12`, `205001/12`, `500000/12`), **then** row `1` (age `65`, falling back to current-year MAGI) reports `irmaa_surcharge` of `0.0`, `1148.4`, `2884.8`, `4620.0`, `6355.2`, and `6936.0` respectively (each within `$0.02`, included in `taxes`). **Given** a Single retiree age `62` (`birth_year: Y - 62`, `retirement_age: 62`, `life_expectancy: 66`, `$500,000` pretax, `$100,000` taxable at `100%` basis, `0%` return/inflation/state/CG, `taxable_dividend_yield_pct: 0.0`, `retirement_spending_monthly: 0.0`, `roth_conversion_strategy: "fixed"`, `roth_conversion_annual: 150000.0`, `roth_conversion_stop_age: 64`), **when** saved, **then**:
   - row `1` (age `63`): `magi == 150000.0`, `irmaa_surcharge == 0.0` (under 65), `"IRMAA cliff (Tier 2): Roth conversion"` in `flags`;
   - row `2` (age `64`): `roth_conversion == 0.0`, `magi == 0.0`, `irmaa_surcharge == 0.0`;
   - row `3` (age `65`): 2-year lookback hits row `1` (`MAGI == 150000.0`, Tier 2) -> `irmaa_surcharge == 2884.8`;
   - row `4` (age `66`): 2-year lookback hits row `2` (`MAGI == 0.0`, Tier 0) -> `irmaa_surcharge == 0.0`.
   - **Given** an MFJ couple where Shaka is age `64` (`life_expectancy: 67`) and Candy is age `62` (`life_expectancy: 68`), both retired, `other_income_monthly: 220000 / 12` (`$220,000` MFJ Tier 1, `0%` inflation), **then** row `1` (only Shaka `>= 65`) has `irmaa_surcharge == 1148.4`, row `3` (both `>= 65`) has `irmaa_surcharge == 2296.8`, and row `4` (Shaka past `life_expectancy`, Candy `66` Single, `$220,000` is Single Tier 4) has `irmaa_surcharge == 6355.2`. **Given** that MFJ couple with `inflation_pct: 5.0` and `Y == 2026`, **then** on row `1` (`2027`, indexed MFJ Tier 1 threshold `$218,000 * 1.05 = $228,900`), `other_income_monthly: 225000 / 12` gives `irmaa_surcharge == 0.0`, whereas `other_income_monthly: 230000 / 12` gives `irmaa_surcharge == round(1148.4 * 1.05, 2)` (`1205.82`).
6. **Given** a Single retiree age `55` (`birth_year: Y - 55`, `retirement_age: 55`, `life_expectancy: 60`, `$500,000` pretax, `$100,000` taxable at `100%` basis, `0%` return/inflation/state/CG, `taxable_dividend_yield_pct: 0.0`, `retirement_spending_monthly: 0.0`, `roth_conversion_strategy: "fixed"`, `roth_conversion_annual: 150000.0`), **when** saved, **then** no row flag starts with `"IRMAA cliff"` and `summary.irmaa_cliff_years == 0` (no false alarms before age `63`). **Given** a Single retiree age `74` (`birth_year: Y - 74`, `retirement_age: 65`, `life_expectancy: 78`, `$3,000,000` pretax, `$0` brokerage, `0%` return/inflation/state/CG, `taxable_dividend_yield_pct: 0.0`, `retirement_spending_monthly: 0.0`), **when** saved, **then** row `1` (age `75`, RMD `$3,000,000 / 24.6 = $121,951.22 > $109,000`, Tier 1) has `irmaa_surcharge == 1148.4`, `"IRMAA cliff (Tier 1): RMD"` in `flags`, and `summary.irmaa_cliff_years >= 1`.
7. **Given** `GET /` returns `200` HTML, **when** the Retirement tab markup, `<style>`, and `<script>` are inspected, **then**:
   - `#retirement-form` includes `#ret-dividend-yield` (`type="number"`, `min="0"`, `max="20"`, `value="1.5"`) and `#ret-senior-bonus` (`type="checkbox"`, unchecked by default) under the **Taxes** heading;
   - `HOUSEHOLD_INPUTS` includes `['ret-dividend-yield', 'taxable_dividend_yield_pct']`, and `submitRetirement` sends `senior_bonus_deduction_enabled`;
   - `renderRetirementWarnings` surfaces IRMAA cliff warnings from `summary.irmaa_cliff_years` / `lifetime_irmaa_real`, `renderConversionComparison` displays `Lifetime IRMAA surcharges`, `renderRetirementIncomeTaxChart` includes `dividend_income`, `dividend_tax`, `niit_tax`, `irmaa_surcharge`, and `senior_deduction`, and `renderRetirementYearTable` formats `IRMAA cliff` flags in amber/orange (not red penalty) and provides tax breakdown hover tooltips;
   - all new money formatting delegates to `formatWholeMoney` / `formatCompactMoney` (via `fmt0` / `fmtShort` or direct calls) with ASCII `-` before `$`, no legacy `$${...toFixed(2)}` templates, and no Unicode minus `−$`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8106`, signed in as `shaka` / `demo`, in a `1280 × 800` window unless a criterion says otherwise.

8. **Given** the user has signed in on the demo database and opened the Retirement tab, **when** they inspect the **Taxes** form section, `Lifetime Income & Taxes` chart, and `Year-by-year detail` table, **then**:
   - `Taxable dividend yield (%/yr, 0 = off)` (`#ret-dividend-yield`) shows `1.5`, and `Include temporary 2025–2028 $6,000 senior bonus deduction (age 65+)` (`#ret-senior-bonus`) is unchecked, with updated Taxes helper text mentioning automatic 65+ deduction, 3.8% NIIT, and 2026 IRMAA;
   - hovering a drawdown year on `Lifetime Income & Taxes` (`#retirement-income-tax-chart`) displays `Taxable dividends` in spendable inflows and itemized `Dividend tax` / `Capital gains` under `Taxes`;
   - expanding `Year-by-year detail` shows tax-breakdown hover tooltips (`title`) on `Taxes & penalties` cells.
9. **Given** the Retirement tab on the demo database, **when** the user sets `#ret-dividend-yield` to `0` and clicks `Save & Project`, **then** `0` persists across a page reload, `Taxable dividends` disappears from the `Lifetime Income & Taxes` chart legend and tooltip, and projected ending wealth (`#ret-lasts-sub`) is strictly higher than at `1.5%`.
10. **Given** the Retirement tab on the demo database (with `#ret-dividend-yield` restored to `1.5`), **when** the user selects Roth conversion strategy `Fixed amount each year` with `$250,000` per year and clicks `Save & Project`, **then**:
    - `#ret-warnings` displays a non-blocking IRMAA cliff warning naming the count of cliff years, first cliff year, and lifetime IRMAA surcharges in today's dollars;
    - `#ret-compare-card` (`Roth conversions: with vs. without`) includes a `Lifetime IRMAA surcharges` row showing non-zero IRMAA with conversions;
    - expanding `Year-by-year detail` shows amber `⚠️ IRMAA cliff (Tier ...): Roth conversion` notes on affected rows (ages `>= 63`) without applying `.flagged` red row highlighting.
11. **Given** the Retirement tab on the demo database, **when** the user checks `#ret-senior-bonus` (`Include temporary 2025–2028 $6,000 senior bonus deduction`) and clicks `Save & Project`, **then** the checked state persists across a page reload, and opening **Data & Settings → Plan Report** (`#plan-report-card`) displays `Taxable dividend yield` and `2025–2028 senior bonus deduction` (`Included ($6,000/person 65+)`) in the assumptions table.
12. **Given** the demo database in a `390 × 844` mobile viewport, **when** the Retirement tab is open, **then** `#ret-dividend-yield` and `#ret-senior-bonus` meet `#8`'s `>= 44px` touch target and `16px` input font rules, wrap cleanly with no horizontal page overflow (`scrollWidth <= clientWidth`), and `#ret-warnings`, charts, and tables stay cleanly contained inside their scroll wrappers.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a fresh temporary database. Test through the HTTP API with `client`; do not import from `backend.main` at module level.
- Compute `Y = datetime.now(timezone.utc).year`.
- Create accounts with balances via `POST /api/accounts` and `POST /api/networth` (month `f"{Y}-11"`):
  - Taxable brokerage: `{"name": "Brokerage", "type": "investment", "tax_treatment": "taxable", "owner": "Shaka"}`
  - Pre-tax IRA: `{"name": "IRA", "type": "retirement", "tax_treatment": "pretax", "owner": "Shaka"}`
- Save a retirement plan with `POST /api/retirement` passing `annual_return_pct`, `inflation_pct`, `state_tax_rate_pct`, `capital_gains_tax_rate_pct`, `taxable_cost_basis_pct`, `healthcare_inflation_pct`, `return_volatility_pct`, `retirement_spending_monthly`, `other_income_monthly`, optional `taxable_dividend_yield_pct`, optional `senior_bonus_deduction_enabled`, optional `roth_conversion_strategy`, `roth_conversion_annual`, `roth_conversion_stop_age`, and `people`.
- For criterion 1's `401` check, call `client.cookies.clear()` and `client.get("/api/retirement")`.
- For criterion 7, inspect `client.get("/").text` (HTML, inline `<style>`, and inline `<script>`).

### Existing acceptance test baseline updates (in the same Stage 3 commit)

Because Issue #6 intentionally upgrades the core retirement tax engine (automatic permanent 65+ additional standard deduction, automatic IRMAA/NIIT, and `1.5%` default `taxable_dividend_yield_pct`), seven earlier acceptance test files pin pre-#6 tax or demo-seed baselines and must be updated in the single Stage 3 `Pipeline-Role: test-author` commit alongside adding `tests/acceptance/test_006_more_tax_detail.py`:

- `tests/acceptance/test_002_side_by_side_retirement_scenarios.py`:
  - In Criterion 4 (`ss_at_70` and `ret_60`, Single age `60` -> `92`, `2%` inflation, `0%` CG): update `ss_at_70` to `balance_at_age_90_real == pytest.approx(1074505.92, abs=0.05)`, `ending_balance_real == pytest.approx(1149413.61, abs=0.05)`, `lifetime_taxes_real == pytest.approx(15295.0, abs=0.05)`, and `ret_60` to `balance_at_age_90_real == pytest.approx(842312.6, abs=0.05)`, `ending_balance_real == pytest.approx(886661.85, abs=0.05)`.
  - In Criterion 8 (demo seed `seed(client)`): replace the stale pre-#6 hardcoded dollar and Monte Carlo percentages under `if y == 2026:` with parity and ordering assertions against `GET /api/retirement` (`avg["ending_balance_real"] == ret["summary"]["balance_at_plan_end_real"]`, `avg["lifetime_taxes_real"] == ret["summary"]["lifetime_taxes_real"]`, `avg["mc_success_pct"] == ret["monte_carlo"]["success_pct"]`, `opt["ending_balance_real"] > avg["ending_balance_real"] > pess["ending_balance_real"] == 0.0`, `opt["balance_at_age_90_real"] > avg["balance_at_age_90_real"] > pess["balance_at_age_90_real"] == 0.0`, `opt["lifetime_taxes_real"] > avg["lifetime_taxes_real"] > pess["lifetime_taxes_real"] > 0`, and `pess["depletion_year"] is not None`).
- `tests/acceptance/test_005_net_rental_income_in_retirement.py`:
  - Pass `"taxable_dividend_yield_pct": 0.0` in `_base_retirement_payload` (isolating Spec #5's rental tests from dividend cash flow).
  - In Criterion 5a (`r1_100`, Single age `65`, `$20,000` ordinary rental income, `5%` state tax): update `taxes` from `1390.0` to `1185.0` (`($20,000 - $18,150) * 10% + $1,000`), `withdrawal_taxable` from `5390.0` to `5185.0`, and `total_spendable_income` / `total_outflow` from `25390.0` to `25185.0`.
  - In Criterion 5d (`roth_100` and `roth_50`, Single age `65`, `12%` bracket fill): update `roth_conversion` from `46500.0` to `48550.0` and from `56500.0` to `58550.0` (`$16,100 + $2,050 + $50,400 = $68,550`).
- `tests/acceptance/test_016_life_events_in_retirement_plan.py`:
  - Pass `"taxable_dividend_yield_pct": 0.0` in the retirement plan payloads of Criteria 3, 4, 5, and 6 (isolating Spec #16's synthetic life-event inflow/outflow and 529 flow assertions from dividend cash flow and dividend tax).
  - In Criterion 4 subcase 4 (`$50,000` progressive `ordinary_income` inflow, Single age `66`): update `taxes` from `6320.0` to `6074.0` (`$3,574.0` federal with `$18,150` 65+ deduction + `$2,500.0` state), `taxable_balance` from `143680.0` to `143926.0`, and `taxable_basis` from `93680.0` to `93926.0`.
  - In Criterion 4 subcase 6 (progressive `$50,000` `ordinary_income` + `fill_bracket` `12%` Roth conversion): update `roth_conversion` from `16500.0` to `18550.0` (`$68,550 - $50,000`).
  - In Criterion 5 (`roth_first`, Single age `66`, `$17,000` net pretax need now below the `$18,150` 65+ standard deduction): update `assert r_roth_first["withdrawal_pretax"] > 17000.0` to `assert r_roth_first["withdrawal_pretax"] == pytest.approx(17000.0, abs=0.02)`.
- `tests/acceptance/test_017_safe_spending_and_earliest_retirement.py`:
  - Criteria 2–6 use `capital_gains_tax_rate_pct=0.0`, `taxable_cost_basis_pct=100.0`, and small balances with zero ordinary income/NIIT/IRMAA and stay green unchanged.
  - In Criterion 7 (`test_c7_demo_seed_solver_targets_and_legacy` and `test_c7_demo_seed_apply_to_plan_parity`, demo seed `seed(client)`): replace the stale pre-#6 hardcoded demo-seed MC percentages and spending/age numbers (`53.6`, `6800.0`, `85.3`, `7450.0`, etc.) with determinism, parity, monotonicity, target-satisfaction, and round-trip apply-to-plan assertions against `GET /api/retirement` and `GET /api/retirement/solver` (asserting `d1 == r2.json()`, `current_plan.success_pct == base_ret["monte_carlo"]["success_pct"]`, `safe_spending.status == "ok"`, `monthly_amount > 0` and multiple of `50`, `achieved_success_pct >= target`, monotonic non-increasing 5-tier sensitivity curve matching `safe_spending` at `85`, `target_success_pct=70` yielding higher safe spending and earlier-or-equal retirement ages, `min_legacy_real=250000` yielding lower-or-equal success/safe spending, and re-saving `safe["monthly_amount"]` reproducing `safe["achieved_success_pct"]` and `delta_vs_current == 0.0`).
- `tests/acceptance/test_023_lifetime_income_and_tax_chart.py`:
  - Pass `"taxable_dividend_yield_pct": 0.0` in `_save_and_read_plan` defaults (isolating Spec #23's synthetic criteria 2–7 from dividend drag).
  - In Criterion 4 (Single age `65`, `$50,000` fixed Roth conversion): update `taxes` from `3820.0` to `3574.0` and `withdrawal_taxable` / `total_spendable_income` / `total_outflow` from `15820.0` to `15574.0`.
  - In Criterion 8 (demo seed `seed(client)` with default `1.5%` dividend yield): update `row1` to `total_spendable_income == pytest.approx(24013.5, abs=0.05)` (`$18,000` after-tax RSU + `$6,013.50` dividend) and `total_outflow == pytest.approx(13202.7, abs=0.05)` (`$12,000` RSU tax + `$1,202.70` dividend tax), and on `row10` verify `living_spending == pytest.approx(134877.2, abs=0.01)`, `total_spendable_income == pytest.approx(row10["total_outflow"], abs=0.01)`, and `total_outflow > 134877.2` (preserving the core `abs(total_spendable_income - total_outflow) <= 0.01` loop across all drawdown rows).
- `tests/acceptance/test_025_stress_tests_for_the_retirement.py`:
  - Criteria 1–8 use `capital_gains_tax_rate_pct=0.0`, `taxable_cost_basis_pct=100.0`, and low-MAGI setups and stay green unchanged.
  - In Criterion 9 (`test_025_criterion_9_demo_seed_stress_test_outcomes`, demo seed `seed(client)`): with the permanent 65+ additional standard deduction offsetting the `1.5%` yearly dividend tax drag, `ss_cut` remains `"funded"` (`depletion_year is None`, `0.0 < ending_balance_real < base["ending_balance_real"]`, `~$59.2K` real vs. `~$52.7K` pre-#6), as does `longevity_shock` (`0.0 < ending_balance_real < base["ending_balance_real"]`). Update the status assertions so `year1_crash`, `lost_decade`, and `high_inflation` assert `"shortfall"` while `ss_cut` and `longevity_shock` assert `"funded"` (`depletion_year is None`, `0.0 < ending_balance_real < base["ending_balance_real"]`, and `mc_success_pct < base["mc_success_pct"]`), and replace the stale pre-#6 hardcoded `if y == 2026:` dollar/MC baselines (lines 628–655) with parity and delta-consistency checks (`base` matches `GET /api/retirement`, each scenario's `ending_balance_delta_real` and `mc_success_delta_pct` equal exact differences vs. `base`, and `year1_crash` has the earliest `depletion_year` and lowest `mc_success_pct`).
- `tests/acceptance/test_029_healthcare_after_65_and_ltc.py`:
  - Pass `"taxable_dividend_yield_pct": 0.0` in `_household_payload` defaults (isolating Spec #29's synthetic Criterion 4 capital-gains arithmetic from dividend drag; Criterion 7 demo seed remains unchanged because IRMAA is not added to `healthcare_medicare`).

## API and data changes

### Database schema and migration (`backend/database.py`)

1. Add columns to `SCHEMA` on `retirement_assumptions`:
   - `taxable_dividend_yield_pct REAL NOT NULL DEFAULT 1.5`
   - `senior_bonus_deduction_enabled INTEGER NOT NULL DEFAULT 0`
2. Add an idempotent PRAGMA-checked migration `_migrate_retirement_tax_detail_columns(conn)` called from `init_db()` immediately after `_migrate_retirement_healthcare_columns(conn)`:
   - Checks `PRAGMA table_info(retirement_assumptions)` before each `ALTER TABLE`.
   - Adds `taxable_dividend_yield_pct REAL NOT NULL DEFAULT 1.5` if absent.
   - Adds `senior_bonus_deduction_enabled INTEGER NOT NULL DEFAULT 0` if absent.
   - Do **not** add these columns to `_REQUIRED_RESTORE_SCHEMA`; older SQLite backups migrate automatically on restore via `init_db(seed_users=False)`.
   - Stage 4 adds a unit test in `tests/test_retirement_drawdown.py` verifying `_migrate_retirement_tax_detail_columns` on an older database missing both columns.

### Tax constants and helper functions (`backend/main.py`)

Add module constants (2026 statutory IRS Rev. Proc. 2025-32, Schedule 1-A Part V, IRC § 1411, and CMS Nov. 14, 2025 fact sheet):

```python
DEFAULT_TAXABLE_DIVIDEND_YIELD_PCT = 1.5

# Permanent IRS 65+ additional standard deduction (2026, indexed to inflation).
SENIOR_STD_DEDUCTION = {"mfj": 1650.0, "single": 2050.0}

# Temporary 2025–2028 OBBBA senior bonus deduction (unindexed, sunsets after 2028).
SENIOR_BONUS_DEDUCTION_PER_PERSON = 6000.0
SENIOR_BONUS_PHASEOUT_START = {"mfj": 150000.0, "single": 75000.0}
SENIOR_BONUS_PHASEOUT_RATE = 0.06
SENIOR_BONUS_FIRST_YEAR = 2025
SENIOR_BONUS_LAST_YEAR = 2028

# Net Investment Income Tax (IRC § 1411, statutory unindexed thresholds).
NIIT_RATE = 0.038
NIIT_THRESHOLD = {"mfj": 250000.0, "single": 200000.0}

# 2026 CMS Medicare Part B + Part D IRMAA surcharges per person per year
# (above standard Part B $202.90/mo). Each tuple is:
#   (upper_magi_limit_2026, strict_upper, annual_surcharge_per_person_2026)
# Monthly Part B + Part D surcharges:
#   Tier 0: $0.00 + $0.00  = $0.00/mo   ($0.00/yr)
#   Tier 1: $81.20 + $14.50 = $95.70/mo  ($1,148.40/yr)
#   Tier 2: $202.90 + $37.50 = $240.40/mo ($2,884.80/yr)
#   Tier 3: $324.60 + $60.40 = $385.00/mo ($4,620.00/yr)
#   Tier 4: $446.30 + $83.30 = $529.60/mo ($6,355.20/yr)
#   Tier 5: $487.00 + $91.00 = $578.00/mo ($6,936.00/yr)
IRMAA_TIERS = {
    "mfj": (
        (218000.0, False, 0.0),
        (274000.0, False, 1148.40),
        (342000.0, False, 2884.80),
        (410000.0, False, 4620.00),
        (750000.0, True, 6355.20),
        (float("inf"), False, 6936.00),
    ),
    "single": (
        (109000.0, False, 0.0),
        (137000.0, False, 1148.40),
        (171000.0, False, 2884.80),
        (205000.0, False, 4620.00),
        (500000.0, True, 6355.20),
        (float("inf"), False, 6936.00),
    ),
}
```

Extend existing tax helpers with backward-compatible `extra_deduction: float = 0.0`:

- `_ordinary_segments(status: str, scale: float, extra_deduction: float = 0.0)`:
  - `deduction = STANDARD_DEDUCTION[status] * scale + extra_deduction`
  - Returns `((deduction, 0.0),) + tuple((deduction + top * scale, rate) for top, rate in FEDERAL_BRACKETS[status])`.
- `federal_tax(ordinary_income: float, status: str, scale: float, extra_deduction: float = 0.0) -> float`
- `federal_marginal_rate(ordinary_income: float, status: str, scale: float, extra_deduction: float = 0.0) -> float`
- `bracket_room(ordinary_income: float, bracket_rate: float, status: str, scale: float, extra_deduction: float = 0.0) -> float`
- `_gross_for_net(needed_net: float, base_income: float, status: str, scale: float, other_rate: float, cap: float, extra_deduction: float = 0.0) -> float`

Add new pure tax helpers:

- `senior_bonus_deduction(year: int, status: str, seniors_65_plus: int, magi: float, enabled: bool) -> float`:
  - Returns `0.0` if `not enabled or seniors_65_plus <= 0 or not (SENIOR_BONUS_FIRST_YEAR <= year <= SENIOR_BONUS_LAST_YEAR)`.
  - Otherwise `excess = max(0.0, magi - SENIOR_BONUS_PHASEOUT_START[status])`, `per_person = max(0.0, SENIOR_BONUS_DEDUCTION_PER_PERSON - SENIOR_BONUS_PHASEOUT_RATE * excess)`, returns `per_person * seniors_65_plus`.
- `compute_niit(net_investment_income: float, magi: float, status: str) -> float`:
  - Returns `0.0` if `net_investment_income <= 0`, else `NIIT_RATE * min(net_investment_income, max(0.0, magi - NIIT_THRESHOLD[status]))`.
- `irmaa_tier_and_surcharge(magi: float, status: str, scale: float) -> tuple[int, float]`:
  - Walks `IRMAA_TIERS[status]`; for `(limit, strict_upper, base_annual)` at index `idx`, compares `magi < limit * scale` (when `strict_upper`) or `magi <= limit * scale`, and returns `(idx, base_annual * scale)`.

### Pydantic models, validation, persistence, and plan report (`backend/main.py`)

- `RetirementAssumptionsIn` (inherited by `RetirementAssumptionsOut`):
  - Add `taxable_dividend_yield_pct: float = Field(DEFAULT_TAXABLE_DIVIDEND_YIELD_PCT, description="Annual qualified dividend yield (%) on the taxable brokerage bucket (0–20; 0 = off).")`
  - Add `senior_bonus_deduction_enabled: bool = Field(False, description="Include the temporary 2025–2028 $6,000 senior bonus deduction per spouse age 65+.")`
- `RetirementProjectionYear` (and `_FLOW_KEYS`):
  - Add:
    - `dividend_income: float = 0.0`
    - `dividend_tax: float = 0.0`
    - `niit_tax: float = 0.0`
    - `irmaa_surcharge: float = 0.0`
    - `magi: float = 0.0`
    - `senior_deduction: float = 0.0`
- `RetirementSummary`:
  - Add:
    - `lifetime_niit_real: float = 0.0`
    - `lifetime_irmaa_real: float = 0.0`
    - `lifetime_dividend_tax_real: float = 0.0`
    - `irmaa_cliff_years: int = 0`
- `_validate_retirement(assumptions)`:
  - If `not 0.0 <= assumptions.taxable_dividend_yield_pct <= 20.0`: raise `HTTPException(status_code=400, detail="taxable_dividend_yield_pct must be 0–20")`.
- Persistence & cache key hygiene:
  - In `_prepare_retirement_projection_inputs`: coerce `household["senior_bonus_deduction_enabled"] = bool(household["senior_bonus_deduction_enabled"])` (matching `ltc_enabled`) so Pydantic and `@lru_cache` keys always receive a Python `bool`.
  - In `create_retirement` and `promote_retirement_scenario`: store `int(assumptions.senior_bonus_deduction_enabled)` (`0`/`1`) in SQLite.
  - Add `"taxable_dividend_yield_pct"` and `"senior_bonus_deduction_enabled"` to `_PLAN_ASSUMPTION_FIELDS` so `GET /api/report/plan` includes them.

### Projection engine (`compute_projection` & `summarize_projection`)

1. Extend `compute_projection` with optional backward-compatible keyword arguments:
   - `taxable_dividend_yield_pct: float = DEFAULT_TAXABLE_DIVIDEND_YIELD_PCT`
   - `senior_bonus_deduction_enabled: bool = False`
2. Maintain `magi_history: dict[int, float] = {}` across projected years `i = 1..years`.
3. In each projected year `i` (`year = this_year + i`):
   - **Senior deduction & Medicare counts:**
     - `seniors_65_plus = min(sum(1 for k in survivors if ages[k] >= MEDICARE_AGE), 2 if status == "mfj" else 1)`
     - `perm_senior_ded = SENIOR_STD_DEDUCTION[status] * seniors_65_plus * scale`
     - `irmaa_eligible = sum(1 for k in range(n) if retired[k] and ages[k] >= MEDICARE_AGE)`
   - **Yearly taxable dividends (computed on start-of-year `taxable` BEFORE `rsu_vest` lands):**
     - `dividend_income = taxable * (taxable_dividend_yield_pct / 100.0)`
     - `taxable -= dividend_income` (ex-dividend price drop; `basis` unchanged, since dividends are part of total return `annual_return_pct`)
     - `dividend_tax = dividend_income * cg_tax_rate`
   - **Start-of-year 2-year-lookback IRMAA (for `i >= 3`):**
     - If `i >= 3`: `_, per_person_irmaa = irmaa_tier_and_surcharge(magi_history[i - 2], status, scale)`; `irmaa_surcharge = irmaa_eligible * per_person_irmaa`.
     - If `i in (1, 2)`: `irmaa_surcharge = 0.0` initially (resolved from current-year MAGI in the reconciliation step below).
   - **Life events (`#16`) & 529 pool interaction:**
     - Alongside `life_event_inflow`, `life_event_outflow`, `life_event_ordinary_income` (progressive, `tax_rate_override_pct is None`), `life_event_flat_tax`, `life_event_cg_tax`, and `wd_529`, track two extra year totals from `active_events`:
       - `life_event_flat_ordinary_income`: sum of `gross` for `inflow` events with `tax_mode == "ordinary_income"` and `tax_rate_override_pct is not None` (keeps `ordinary_income` unchanged for flat-override events while counting them in `magi`, excluded from `nii`).
       - `life_event_cg_income`: sum of `gross` for `inflow` events with `tax_mode == "capital_gains"` (counted in both `magi` and `nii`).
     - `tax_free` inflows and `wd_529` (529 draws) are excluded from both `magi` and `nii`.
   - **Base income & taxes:**
     - `base_non_event_income = rmd_total + other + taxable_rental + SS_TAXABLE_SHARE * ss`
     - `income = base_non_event_income + life_event_ordinary_income`
     - `base_magi = income + life_event_flat_ordinary_income + life_event_cg_income + dividend_income`
     - `bonus_ded = senior_bonus_deduction(year, status, seniors_65_plus, base_magi, senior_bonus_deduction_enabled)`
     - `extra_ded = perm_senior_ded + bonus_ded`
     - `fed_tax_charged = federal_tax(income, status, scale, extra_deduction=extra_ded)`
     - `prog_event_tax = ((fed_tax_charged - federal_tax(base_non_event_income, status, scale, extra_deduction=extra_ded)) + state * life_event_ordinary_income)` when `not mc_only and life_event_ordinary_income > 0` else `0.0`.
     - `taxes = fed_tax_charged + state * (rmd_total + other + taxable_rental + life_event_ordinary_income) + life_event_flat_tax + life_event_cg_tax + dividend_tax + irmaa_surcharge`
     - Track `realized_gains = 0.0` (add `w * gain_share` inside `draw_taxable`), `cg_tax = life_event_cg_tax`, `niit_tax = 0.0`.
   - **Spending withdrawals & Roth conversions:**
     - `rsu_vest` lands into `taxable` and `basis` after `rsu_tax` as before; `gap = need + life_event_outflow - wd_529 + taxes - ss - other - rental - rmd_total - life_event_inflow - dividend_income`; then `taxes += rsu_tax`.
     - Hold `surplus = 0.0`: if `gap < 0`, set `surplus = -gap` and `gap = 0.0` (do not reinvest until after conversion and tax reconciliation so cash surplus pays conversion tax/NIIT/IRMAA before selling appreciated shares).
     - `draw_taxable(gap)` and `draw_pretax` / `draw_roth` in `withdrawal_order` (passing `extra_ded` into `_gross_for_net` and `federal_tax`, and updating `fed_tax_charged` inside `draw_pretax`).
     - Roth conversion uses `bracket_room(..., extra_deduction=extra_ded)` and updates `fed_tax_charged`; pays `conversion_tax` from `surplus` first, then `draw_taxable` -> `draw_roth` -> `draw_pretax`.
   - **Post-conversion tax reconciliation (up to 5 iterations, breaks when `abs(delta_due) < 0.005`):**
     - `magi = income + life_event_flat_ordinary_income + life_event_cg_income + realized_gains + dividend_income`
     - `nii = realized_gains + life_event_cg_income + dividend_income + taxable_rental`
     - `final_bonus_ded = senior_bonus_deduction(year, status, seniors_65_plus, magi, senior_bonus_deduction_enabled)`
     - `final_extra_ded = perm_senior_ded + final_bonus_ded`
     - `target_fed_tax = federal_tax(income, status, scale, extra_deduction=final_extra_ded)`
     - `target_niit = compute_niit(nii, magi, status)`
     - `target_irmaa = irmaa_eligible * irmaa_tier_and_surcharge(magi, status, scale)[1]` if `i in (1, 2)` else `irmaa_surcharge`
     - `delta_due = (target_fed_tax - fed_tax_charged) + (target_niit - niit_tax) + (target_irmaa - irmaa_surcharge)`
     - If `abs(delta_due) < 0.005`: break.
     - Update `fed_tax_charged = target_fed_tax`, `niit_tax = target_niit`, `irmaa_surcharge = target_irmaa`, `taxes += delta_due`, `extra_ded = final_extra_ded`.
     - If `delta_due > 0`: consume `surplus` first (`used = min(surplus, delta_due); surplus -= used; rem = delta_due - used`), then fund `rem` via `draw_taxable(rem)` followed by `withdrawal_order` (`draw_pretax` / `draw_roth`), adding any uncovered remainder to `gap`. Else `surplus += -delta_due`.
   - **Finalize year cash flows & record MAGI / IRMAA cliff flags:**
     - If `surplus > 0`: `taxable += surplus`; `basis += surplus`.
     - `magi = income + life_event_flat_ordinary_income + life_event_cg_income + realized_gains + dividend_income`; store `magi_history[i] = magi`.
     - `senior_deduction = perm_senior_ded + final_bonus_ded`.
     - When `not mc_only and life_event_ordinary_income > 0`: recompute `prog_event_tax` using `final_extra_ded` before assembling `row_life_events` so per-event `tax` and `net_amount` reflect any reconciled senior bonus phaseout.
     - **IRMAA cliff warning flag:** when `(retired_year or rmd_total > 0)` and `any(alive[k] and ages[k] >= MEDICARE_AGE - 2 for k in range(n))`:
       - `tier_full = irmaa_tier_and_surcharge(magi, status, scale)[0]`
       - If `tier_full > 0`:
         - `causes = []`
         - If `conversion > 0 and tier_full > irmaa_tier_and_surcharge(magi - conversion, status, scale)[0]`: `causes.append("Roth conversion")`
         - If `rmd_total > 0 and tier_full > irmaa_tier_and_surcharge(magi - rmd_total, status, scale)[0]`: `causes.append("RMD")`
         - If `not causes and conversion > 0 and rmd_total > 0 and tier_full > irmaa_tier_and_surcharge(magi - conversion - rmd_total, status, scale)[0]`: `causes = ["Roth conversion", "RMD"]`
         - If `causes`: `flags.append(f"IRMAA cliff (Tier {tier_full}): {' + '.join(causes)}")`
   - **Row totals:**
     - `total_spendable_income = ss + other + rental + rmd_total + (rsu_vest - rsu_tax) + life_event_inflow + wd_529 + dividend_income + wd_taxable + wd_pretax + wd_roth`
     - `total_outflow = need + life_event_outflow + taxes + penalties` (unchanged `#16` identity; `taxes` includes federal ordinary, state, life-event taxes, capital gains, dividend tax, NIIT, IRMAA, and RSU tax).
     - `federal_marginal_rate = round(100 * federal_marginal_rate(ordinary_income, status, scale, extra_deduction=final_extra_ded), 1) if retired_year else 0.0`.
   - `mc_only=True` executes the exact same tax, life-event, dividend, NIIT, and IRMAA logic before recording `(this_year + i, round(total / cum_infl[i], 2), round(shortfall, 2) > 0)`, maintaining exact parity with `tests/test_performance_invariants.py`.
4. **Retirement Solver (`#17`: `GET /api/retirement/solver` & `_unfreeze_projection_kwargs`):**
   - Because `_HOUSEHOLD_FIELDS` is derived from `RetirementAssumptionsIn.model_fields`, `_prepare_retirement_projection_inputs` automatically includes `taxable_dividend_yield_pct` (`float`) and `senior_bonus_deduction_enabled` (`bool`, coerced via `bool(...)`) in `projection_kwargs`.
   - `_freeze_projection_value` and `_unfreeze_projection_kwargs` pass scalar `float` and `bool` entries through unchanged (`else: kwargs[k] = v`), so `GET /api/retirement/solver`, `_solve_earliest_and_current_cached`, and `_solve_spending_curve_cached` automatically inherit both fields and share exact cache keys with `GET /api/retirement`.
5. In `summarize_projection`:
   - Add:
     - `lifetime_niit_real = round(sum(real("niit_tax")), 2)`
     - `lifetime_irmaa_real = round(sum(real("irmaa_surcharge")), 2)`
     - `lifetime_dividend_tax_real = round(sum(real("dividend_tax")), 2)`
     - `irmaa_cliff_years = sum(any(f.startswith("IRMAA cliff") for f in r["flags"]) for r in rows)`
   - Existing `lifetime_taxes_real` (`round(sum(real("taxes")) + sum(real("penalties")), 2)`) automatically incorporates dividend tax, NIIT, and IRMAA without double-counting.

## UI changes

All changes live in the **Retirement** tab (`#tab-retirement`) and **Plan Report** (`renderPlanReport`) of `frontend/index.html`, following `#21`'s canonical money helpers (`formatWholeMoney` / `formatCompactMoney`, ASCII `-` before `$`, `tabular-nums`) and `#8`'s mobile rules (`390px` viewport, `>= 44px` touch targets, `16px` inputs, no horizontal page overflow).

### 1. Taxes form controls (`#retirement-form`)

- Update the `.file-hint` under `<h3>Taxes</h3>` to state that federal tax uses 2026 brackets, standard deduction, and automatic 65+ additional deduction (indexed to inflation), plus automatic 3.8% NIIT (`$250k` MFJ / `$200k` Single, unindexed) and inflation-indexed 2026 Medicare Part B/D IRMAA surcharges (2-year MAGI lookback).
- Next to `#ret-rsu-tax` in the same `.form-row`, add:
  - Label: `Taxable dividend yield (%/yr, 0 = off)`
  - Input: `<input type="number" id="ret-dividend-yield" step="0.1" min="0" max="20" value="1.5" required>`
- Below that `.form-row`, add a `.ret-senior-bonus-group` control (matching `.ret-ltc-group` styling and `>= 44px` mobile touch target):
  - `<label class="ret-senior-bonus-toggle" for="ret-senior-bonus"><input type="checkbox" id="ret-senior-bonus"><span>Include temporary 2025–2028 $6,000 senior bonus deduction (age 65+)</span></label>`
  - `.file-hint`: `Adds up to $6,000 per spouse age 65+ for tax years 2025–2028 (phasing out at 6% above $150k MFJ / $75k Single MAGI, sunsetting after 2028). Permanent 65+ additional standard deduction ($1,650 MFJ / $2,050 Single per person, indexed) always applies automatically.`
- Wire `['ret-dividend-yield', 'taxable_dividend_yield_pct']` into `HOUSEHOLD_INPUTS`, and wire `#ret-senior-bonus` (`senior_bonus_deduction_enabled`) in `loadRetirementTab()` (resetting `#ret-dividend-yield` to `1.5` and `#ret-senior-bonus` to `false` when no plan is saved) and `submitRetirement()` (adding `'senior_bonus_deduction_enabled'` to `optional`).

### 2. Warnings banner & Roth conversion comparison

- In `renderRetirementWarnings(data)`:
  - When `(data.summary.irmaa_cliff_years || 0) > 0`, find the first row whose `flags` include an `"IRMAA cliff"` entry and emit a warning banner:
    `IRMAA cliff crossed in ${n} ${n === 1 ? 'year' : 'years'} (first in ${firstYear}; lifetime Medicare IRMAA surcharges ${fmt0(data.summary.lifetime_irmaa_real)} in today's $). Consider lowering Roth conversion targets or timing withdrawals around IRMAA brackets.`
- In `renderConversionComparison(data)`:
  - Add a row `Lifetime IRMAA surcharges` directly below `Lifetime taxes and penalties` comparing `s.lifetime_irmaa_real` vs `w.lifetime_irmaa_real` with `diff(..., false)` so users see IRMAA costs caused by Roth conversions.

### 3. Lifetime Income & Taxes chart (`#retirement-income-tax-chart`)

- In `renderRetirementIncomeTaxChart(data)`:
  - Add a conditional spendable bar dataset `Taxable dividends` (`#5ac8fa`, `stack: 'spendable'`) when `allRows.some(r => (r.dividend_income || 0) > 0)` so spendable bars continue to sum to `total_spendable_income` and match the white `Total outflow` line in funded drawdown years.
  - In the tooltip (`callbacks.label`):
    - Include `['Taxable dividends', r.dividend_income || 0]` in `sources`.
    - Under `  Taxes: ${fmt0(r.taxes * s)}${bracket}`, append indented non-zero breakdown lines (`>= 0.5`):
      - `    Capital gains: ${fmt0(r.capital_gains_tax * s)}`
      - `    Dividend tax: ${fmt0(r.dividend_tax * s)}`
      - `    NIIT (3.8%): ${fmt0(r.niit_tax * s)}`
      - `    Medicare IRMAA: ${fmt0(r.irmaa_surcharge * s)}`
    - When `(r.senior_deduction || 0) * s >= 0.5`, append `  65+ deduction: ${fmt0(r.senior_deduction * s)}`.

### 4. Year-by-year detail schedule (`#ret-year-tbody`) & Plan Report

- In `renderRetirementYearTable(data)`:
  - Replace the plain `cell(p.taxes + p.penalties)` with a `taxCell(p)` helper that displays `formatCompactMoney(p.taxes + p.penalties, 'USD')` (or muted `—` when `0`) with a hover `title` listing `${fmt0(p.taxes + p.penalties)}` and non-zero components (`Cap gains`, `Dividend tax`, `NIIT`, `IRMAA`, `Penalties`, plus `MAGI` and `65+ ded`).
  - Update the `Notes` flag formatter so `f.startsWith('IRMAA cliff')` renders with an amber warning style (`color:#ff9f0a`, `⚠️ ${escapeHtml(f)}`) and does **not** add `.flagged` (keeping `.flagged` reserved for `shortfall` and `penalty`).
- In `renderPlanReport`:
  - Add `['Taxable dividend yield', reportPct(a.taxable_dividend_yield_pct, 1)]` and `['2025–2028 senior bonus deduction', a.senior_bonus_deduction_enabled ? 'Included ($6,000/person 65+)' : 'Off']` to `assumptionRows`.

## Planner's choices the owner can change

1. **Direct upgrade of automatic tax rules & `1.5%` default `taxable_dividend_yield_pct` everywhere (updating 7 pre-#6 acceptance baselines in Stage 3):** IRMAA, NIIT, and the permanent 65+ additional standard deduction apply automatically on every plan (with no hidden legacy toggle), and `taxable_dividend_yield_pct` defaults to `1.5%` across the SQLite migration, API, and UI — matching your `/grill-me` choices directly. Because earlier frozen acceptance tests (`test_002`, `test_005`, `test_016`, `test_017`, `test_023`, `test_025`, `test_029`) pinned pre-#6 tax or demo-seed numbers without the 65+ deduction or dividends, Stage 3 updates those exact stale baselines in its single `tests/acceptance/` commit.
   - *Other choice:* default `taxable_dividend_yield_pct` to `0.0%` on the API/migration and `1.5%` in the UI only (like Spec #29's `medicare_monthly`), or gate all #6 tax effects behind an opt-in boolean so earlier acceptance tests stay untouched. That would leave migrated plans and API callers without dividend tax drag (or without automatic IRMAA/NIIT/65+ deduction) until manually enabled.
2. **Count `irmaa_surcharge` in `taxes` (and `lifetime_taxes_real`) rather than `healthcare_medicare`:** Treating IRMAA as a MAGI-driven tax surcharge keeps Spec #29's `healthcare_medicare` and `lifetime_medicare_real` pure base Medicare costs, preserves `total_outflow = need + life_event_outflow + taxes + penalties`, and immediately reflects IRMAA penalties inside the **Roth conversions: with vs. without** comparison.
   - *Other choice:* fold `irmaa_surcharge` into `healthcare_medicare` (and `lifetime_healthcare_real`), which would shift Spec #29's healthcare metrics and move IRMAA out of `lifetime_taxes_real`.
3. **Index both IRMAA thresholds (including Tier 5 `$500k`/`$750k`) and IRMAA surcharge dollars by general inflation `scale` (`TAX_BASE_YEAR = 2026`):** Scaling thresholds and surcharges uniformly with `scale` keeps IRMAA constant in today's dollars at each real income tier and matches `FEDERAL_BRACKETS` indexing.
   - *Other choice:* freeze Tier 5 (`$500k`/`$750k`) unindexed until 2028 (per current statutory lag) and/or inflate surcharge dollars at `healthcare_inflation_pct` instead of general `inflation_pct`, which would increase real late-life IRMAA surcharges faster than general inflation.
4. **Include `taxable_rental` in Net Investment Income (`NII = realized_gains + dividend_income + taxable_rental`):** Under IRC § 1411, passive net rental income (the taxable share after depreciation) counts as Net Investment Income alongside capital gains and dividends.
   - *Other choice:* exclude `taxable_rental` from NII (appropriate only if the household qualifies as a full-time real estate professional).
5. **Default `senior_bonus_deduction_enabled` to `false` (opt-in toggle):** Keeps the temporary 2025–2028 OBBBA `$6,000` bonus deduction explicitly opt-in (matching `ltc_enabled` in Spec #29), while the permanent IRS 65+ additional standard deduction (`$1,650` MFJ / `$2,050` Single) is always on automatically.
   - *Other choice:* default `senior_bonus_deduction_enabled` to `true` so households with a spouse turning 65 in 2025–2028 receive the temporary bonus automatically unless unchecked.
6. **IRMAA cliff warning window (`age >= 63`) and current-year filing status on lookback:** Flagging Roth conversion / RMD cliffs whenever any living person is `age >= 63` catches the age-63/64 Roth-conversion lookback trap while suppressing irrelevant warnings during early-retirement conversions (e.g., age 55). Evaluating the lookback MAGI against the current year's filing status (`mfj` vs `single`) is conservative after a spouse's death and avoids carrying a stale joint status for 2 years.
   - *Other choice:* evaluate lookback MAGI using the filing status from year `t - 2` (`status_history[i - 2]`), which would preserve MFJ IRMAA brackets for 2 years after the first spouse's death.

## Risks for the reviewer

1. **Double-counting total return or double-taxing dividends in cost basis:** Dividends are *part* of `annual_return_pct`, not extra return on top of it. Verify that `taxable -= dividend_income` happens ex-dividend without reducing `basis`, and that reinvested after-tax dividends (`surplus = dividend_income - dividend_tax`) increase both `taxable` and `basis` so a `$100k` (`$50k` basis) account at `0%` total return, `1.5%` yield, `20%` CG rate ends at `$99,700` balance and `$51,200` basis (`$48,500` remaining gain + `$1,500` taxed dividend = `$50,000`).
2. **Accidentally indexing NIIT thresholds or senior bonus deduction:** Statutory NIIT thresholds (`$250,000` MFJ / `$200,000` Single) and the temporary 2025–2028 `$6,000` senior bonus deduction (`$150,000` MFJ / `$75,000` Single, `6%` phaseout) are **unindexed**. Multiplying them by `scale` is a classic regression; verify `inflation_pct > 0` tests keep both unindexed while indexing the permanent 65+ deduction (`$1,650`/`$2,050`) and IRMAA brackets.
3. **Senior bonus deduction sunset and phaseout math:** Verify the `$6,000` bonus applies strictly for `2025 <= year <= 2028` (zero starting `2029`), reduces each qualifying spouse's `$6,000` by `6%` of excess MAGI (per IRS Schedule 1-A Part V, so MFJ with 2 seniors at `$180k` MAGI gets `$4,200 × 2 = $8,400`, NOT `$12,000 - $1,800 = $10,200`), and never goes negative.
4. **IRMAA Tier 4 / Tier 5 boundary inequality & 2-year lookback off-by-one:** CMS defines Tier 4 as strictly `< $500,000` Single / `< $750,000` MFJ and Tier 5 as `>= $500,000` / `>= $750,000` (whereas Tiers 0–3 are inclusive `<=`). Verify exact boundary values (`109000` vs `109001`, `499999` vs `500000`, `749999` vs `750000`), verify `i in (1, 2)` falls back to current-year MAGI, and verify `i >= 3` reads `magi_history[i - 2]` (NOT `i - 1` or `i - 3`).
5. **Post-conversion tax reconciliation loop convergence & cash-flow identity:** Verify the reconciliation loop for NIIT, senior bonus phaseout, and years 1–2 fallback IRMAA terminates cleanly (monotone, `<= 5` iterations), pays from `surplus` before selling appreciated shares, preserves `abs(total_spendable_income - total_outflow) <= 0.01` in funded drawdown years, and runs identically in `mc_only=True` (`tests/test_performance_invariants.py`).
6. **Counting NII on exempt retirement distributions or forgetting `realized_gains`:** Pre-tax withdrawals, RMDs, Roth conversions, and Social Security count in **MAGI** (so they can push investment income over `$200k`/`$250k`), but are **excluded from NII**. Conversely, `realized_gains` from all `draw_taxable` calls in the year (spending + conversion tax + tax reconciliation) must be summed into both `magi` and `nii`.
7. **Live database migration safety & SQLite `bool` coercion:** `_migrate_retirement_tax_detail_columns` must check `PRAGMA table_info(retirement_assumptions)` before every `ALTER TABLE`, never drop/rebuild tables, and never touch `_REQUIRED_RESTORE_SCHEMA`. Both `_prepare_retirement_projection_inputs` and `create_retirement` / `promote_retirement_scenario` must coerce `senior_bonus_deduction_enabled` cleanly between `bool` and `int` so `@lru_cache` keys never split.
8. **Frontend `IRMAA cliff` flag styling & mobile / money formatting regressions (`#21`, `#8`):** Without an explicit `f.startsWith('IRMAA cliff')` branch in `renderRetirementYearTable`, IRMAA cliff flags fall into the red early-withdrawal-penalty branch. Verify amber warning styling, no `.flagged` row highlight on IRMAA-only rows, `formatWholeMoney` / `formatCompactMoney` usage (ASCII `-` before `$`, `tabular-nums`), and zero horizontal overflow at `390px`.
9. **Life-event (`#16`) MAGI/NII & `prog_event_tax` and Solver (`#17`) cache parity:** Verify `capital_gains` life-event inflows enter both `magi` and `nii`, flat-override `ordinary_income` inflows enter `magi` (without leaking into `ordinary_income` or `nii`), `tax_free` inflows and `wd_529` enter neither, `prog_event_tax` applies `final_extra_ded`, and `GET /api/retirement/solver` matches `GET /api/retirement` `monte_carlo.success_pct` identically via coerced `bool(senior_bonus_deduction_enabled)`.
