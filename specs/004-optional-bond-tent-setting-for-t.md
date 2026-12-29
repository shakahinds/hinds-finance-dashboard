# 004: Optional bond-tent setting for the projection

Issue: #4 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

The Retirement tab gains an optional **Bond Tent** setting (off by default) that gradually shifts a configurable share of the portfolio from the household's baseline return/volatility into a modeled fixed-income sleeve in the years leading up to household retirement, peaks in Year 1 of retirement, and glides back linearly to the baseline portfolio afterward. The household can choose an explicit fixed-income sleeve (`Short-term Treasury ladder` by default, `TIPS ladder`, `Intermediate / total bond fund`, `CD ladder / money market`, or `Custom`) that accurately models **state/local income tax exemption** on U.S. Treasury and TIPS interest in the taxable brokerage bucket (while keeping federal ordinary tax, NIIT, and MAGI/IRMAA active) and **inflation-linked nominal returns** for TIPS (`year_inflation_pct + real_yield_pct`). When enabled, the projection, Monte Carlo simulation, Safe Spending & Earliest Retirement solver, Stress Tests, and Scenario Comparison all reflect the time-varying return, volatility, and tax schedule, and a dedicated **Bond tent: with vs. without** comparison card (plus a glidepath mini-chart and projection band) shows the exact effect on Monte Carlo odds, bad-market (10th-percentile) wealth, median ending wealth, expected ending balance, and state tax saved.

## Non-goals

- No holding-level rebalancing recommendations, asset-location optimization, or automatic reading of bond share from the Investments / Portfolio Analysis tab (`#3`); the bond tent shifts a configurable share of the retirement projection's baseline portfolio into the configured fixed-income sleeve.
- No per-tax-bucket (pre-tax vs. Roth vs. taxable) return split; in each projected year the blended portfolio return applies uniformly across all buckets, matching the existing `compute_projection` architecture, while taxable-bucket ordinary bond interest and state-tax exemption apply only to the taxable brokerage bucket's bond-tent share.
- No tax cost or capital-gains realization modeled for rebalancing into or out of bonds (assuming rebalancing happens via cash flows, contributions, or inside tax-advantaged accounts).
- No municipal-bond federal tax exemption or stochastic inflation simulation in Monte Carlo (TIPS track the deterministic annual inflation schedule `inflation_pct` / `annual_inflations`, including Stress Tests' `High Inflation` and Scenarios' inflation shifts).
- No changes to the `retirement_scenarios` table schema (`#2`) or to the `scripts/seed_demo_db.py` seed script; scenarios inherit the Base Plan's bond-tent configuration (centering the tent on each scenario's retirement ages and tracking each scenario's `inflation_pct` for TIPS) and default demo data keeps `bond_tent_enabled = false`.
- No changes to `_REQUIRED_RESTORE_SCHEMA`, Plan Coach rules (`#22`), or the Home Overview layout (`GET /api/home` automatically reflects the active bond tent via `_saved_retirement(..., comparisons=False)` without running the extra with-vs-without comparison).
- No external network fetches or browser test tooling.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`), which is the year of `projection[0]`. Projection row `i` (`i >= 1`) is calendar year `Y + i`. "API and data changes" specifies every database column, default, validation rule, formula, and response field. "Test setup" shows how to build the plans below through the HTTP API.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated request (session cookies cleared), **when** `GET /api/retirement` is called, **then** it returns `401`. **Given** a signed-in session saving a plan via `POST /api/retirement` that omits all `bond_tent_*` fields, **when** read back from the `POST` response, `GET /api/retirement`, and `GET /api/report/plan`, **then**:
   - `bond_tent_enabled == false`, `bond_tent_sleeve_type == "treasury_ladder"`, `bond_tent_years_before == 5`, `bond_tent_years_after == 10`, `bond_tent_peak_shift_pct == 40.0`, `bond_tent_bond_return_pct == 4.0`, `bond_tent_tips_real_yield_pct == 2.0`, `bond_tent_bond_volatility_pct == 2.0`, and `bond_tent_state_tax_exempt == true`;
   - `bond_tent_comparison` is `null`;
   - every `projection` row has `bond_tent_shift_pct == 0.0`, `bond_interest_income == 0.0`, and `bond_interest_state_tax_saved == 0.0`; row `0` has `expected_return_pct == 0.0`, and every row `i >= 1` has `expected_return_pct == round(annual_return_pct, 2)`;
   - `summary.lifetime_bond_interest_state_tax_saved_real == 0.0`;
   - `GET /api/report/plan` returns all 9 `bond_tent_*` fields under `retirement.assumptions`.
   **When** invalid bond-tent parameters are posted to `POST /api/retirement` (`bond_tent_sleeve_type` `"municipal_bond"`; `bond_tent_years_before` `-1` or `21`; `bond_tent_years_after` `-1` or `31`; `bond_tent_peak_shift_pct` `-0.1` or `100.1`; `bond_tent_bond_return_pct` `-10.1` or `20.1`; `bond_tent_tips_real_yield_pct` `-5.1` or `15.1`; `bond_tent_bond_volatility_pct` `-0.1` or `30.1`), **then** each returns `400`.
   **When** `bond_tent_sleeve_type` is saved as `"cd_money_market"` or `"intermediate_bond"` (even if `bond_tent_state_tax_exempt: true` is sent), **then** the saved response normalizes `bond_tent_state_tax_exempt == false`; when saved as `"treasury_ladder"` or `"tips_ladder"` (even if `bond_tent_state_tax_exempt: false` is sent), it normalizes `bond_tent_state_tax_exempt == true`; and when saved as `"custom"`, omitting `bond_tent_state_tax_exempt` saves `false` while explicitly passing `true` saves `true`.
2. **Given** a deterministic single-person plan (`Shaka`, `birth_year: Y - 58`, `retirement_age: 60`, `life_expectancy: 65`, `$100,000` taxable brokerage with `taxable_cost_basis_pct: 100.0`, `annual_return_pct: 10.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `healthcare_inflation_pct: 0.0`, `taxable_dividend_yield_pct: 0.0`, `return_volatility_pct: 0.0`, `retirement_spending_monthly: 0.0`), **when** saved with `bond_tent_enabled: true`, `bond_tent_sleeve_type: "treasury_ladder"`, `bond_tent_years_before: 2`, `bond_tent_years_after: 2`, `bond_tent_peak_shift_pct: 50.0`, `bond_tent_bond_return_pct: 4.0`, and `bond_tent_bond_volatility_pct: 2.0`, **then**:
   - `bond_tent_comparison` is non-null with `sleeve_type == "treasury_ladder"`, `state_tax_exempt == true`, `inflation_linked == false`, `effective_bond_return_pct == 4.0`, `peak_year == Y + 3`, `ramp_start_year == Y + 1`, `ramp_end_year == Y + 5`, `peak_expected_return_pct == 7.0`, `peak_volatility_pct == 0.0`, `lifetime_state_tax_saved_real == 0.0`, `with_bond_tent_success_pct == 100.0`, `without_bond_tent_success_pct == 100.0`, `mc_success_delta_pct == 0.0`, `ending_balance_delta_real == -11609.91`, and `after_tax_wealth_delta_real == -11609.91` (all dollar values within `$0.02`);
   - `projection` rows `1..7` have exact `bond_tent_shift_pct` `[0.0, 25.0, 50.0, 25.0, 0.0, 0.0, 0.0]`, `expected_return_pct` `[10.0, 8.5, 7.0, 8.5, 10.0, 10.0, 10.0]`, and `bond_interest_income` (within `$0.02`) `[0.0, 1104.71, 2404.72, 1289.28, 0.0, 0.0, 0.0]`;
   - `projection` row balances (`balance_real`, within `$0.02`) are: row `1` (`Y+1`): `110471.31`, row `2` (`Y+2`): `120235.97`, row `3` (`Y+3`, peak): `128927.83`, row `4` (`Y+4`): `140323.88`, row `5` (`Y+5`): `155017.63`, row `6` (`Y+6`): `171250.0`, row `7` (`Y+7`): `189182.11`;
   - `bond_tent_comparison.without_bond_tent_summary.balance_at_plan_end_real == 200792.02` (within `$0.02`), and re-saving the same plan with `bond_tent_enabled: false` reproduces `200792.02` identically.
3. **Given** the same `$100,000` deterministic setup (zero inflation/taxes/dividends/volatility/spending, `annual_return_pct: 10.0`, `bond_tent_bond_return_pct: 4.0`, `bond_tent_peak_shift_pct: 40.0`), **when** tested on four timing/spending edge cases:
   - **Pure rising-equity glidepath** (`birth_year: Y - 58`, `retirement_age: 60`, `life_expectancy: 66`, `bond_tent_years_before: 0`, `bond_tent_years_after: 4`): `peak_year == Y + 3`, `ramp_start_year == Y + 3`, `ramp_end_year == Y + 7`, and rows `1..8` report `bond_tent_shift_pct == [0.0, 0.0, 40.0, 30.0, 20.0, 10.0, 0.0, 0.0]`;
   - **Already-retired person** (`birth_year: Y - 65`, `retirement_age: 62`, `life_expectancy: 69`, `bond_tent_years_before: 5`, `bond_tent_years_after: 5`): `peak_year == Y - 2`, and rows `1..4` (`Y+1..Y+4`, `d = +3..+6`) start partway down the glide-back slope with `bond_tent_shift_pct == [16.0, 8.0, 0.0, 0.0]` (never rebuilding a tent retroactively);
   - **Staggered two-person household** (`Shaka` born `Y - 50`, `retirement_age: 58`, `life_expectancy: 65`; `Candy` born `Y - 47`, `retirement_age: 56`, `life_expectancy: 65`; `bond_tent_years_before: 2`, `bond_tent_years_after: 2`): `peak_year == Y + 10` (Year 1 when both are retired), `ramp_start_year == Y + 8`, `ramp_end_year == Y + 12`, and `projection` peaks at row `10` (`Y + 10`) with `bond_tent_shift_pct == 40.0`;
   - **Zero-spending / accumulation-only plan** (`retirement_spending_monthly: null` with `bond_tent_enabled: true`): `monte_carlo` is `null`, `bond_tent_comparison` is non-null with `with_bond_tent_success_pct == null`, `without_bond_tent_success_pct == null`, `mc_success_delta_pct == null`, `p10_end_delta_real == null`, `p50_end_delta_real == null`, and a non-zero `ending_balance_delta_real`.
4. **Given** a deterministic state-tax exemption scenario (all dollar values within `$0.02`, year-independent because `inflation_pct == 0.0`):
   - **Treasury vs. CD vs. Custom in a taxable brokerage** (`Shaka`, `birth_year: Y - 58`, `retirement_age: 60`, `life_expectancy: 65`, `$1,000,000` taxable brokerage with `taxable_cost_basis_pct: 100.0`, `annual_return_pct: 6.0`, `state_tax_rate_pct: 6.0`, `inflation_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `healthcare_inflation_pct: 0.0`, `taxable_dividend_yield_pct: 0.0`, `return_volatility_pct: 0.0`, `retirement_spending_monthly: 0.0`, `bond_tent_enabled: true`, `bond_tent_years_before: 2`, `bond_tent_years_after: 2`, `bond_tent_peak_shift_pct: 50.0`, `bond_tent_bond_return_pct: 4.0`):
     - With `bond_tent_sleeve_type: "treasury_ladder"`: `bond_tent_state_tax_exempt == true`, `bond_tent_comparison.state_tax_exempt == true`, row `3` taxes `633.13` (federal ordinary tax only), `summary.lifetime_taxes_real == 633.13`, `summary.lifetime_bond_interest_state_tax_saved_real == 2689.86`, `bond_tent_comparison.lifetime_state_tax_saved_real == 2689.86`, and `summary.balance_at_plan_end_real == 1489562.02`;
     - With `bond_tent_sleeve_type: "cd_money_market"` (same `4.0%` return): `bond_tent_state_tax_exempt == false`, `bond_tent_comparison.state_tax_exempt == false`, rows `2..4` incur taxes `[637.01, 1976.85, 705.70]`, `summary.lifetime_taxes_real == 3319.56` (`$2,686.43` more than `treasury_ladder`), `summary.lifetime_bond_interest_state_tax_saved_real == 0.0`, and `summary.balance_at_plan_end_real == 1485990.03` (`$3,571.99` less than `treasury_ladder`);
     - With `bond_tent_sleeve_type: "custom"` and `bond_tent_state_tax_exempt: false`, ending balance and taxes match `cd_money_market` identically; with `bond_tent_state_tax_exempt: true`, they match `treasury_ladder` identically.
   - **Federal ordinary tax and 3.8% NIIT still apply to Treasury interest** (`Shaka`, `birth_year: Y - 59`, `retirement_age: 59`, `life_expectancy: 62`, `$5,000,000` taxable brokerage with `taxable_cost_basis_pct: 100.0`, `other_income_monthly: 15000.0`, `state_tax_rate_pct: 6.0`, `inflation_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `healthcare_inflation_pct: 0.0`, `taxable_dividend_yield_pct: 0.0`, `return_volatility_pct: 0.0`, `retirement_spending_monthly: 0.0`, `bond_tent_enabled: true`, `bond_tent_years_before: 0`, `bond_tent_years_after: 2`, `bond_tent_peak_shift_pct: 40.0`, `bond_tent_bond_return_pct: 4.0`):
     - On row `1` (peak, `bond_interest_income == 80000.0`, `magi == 260000.0`), BOTH `treasury_ladder` and `cd_money_market` incur `niit_tax == 2280.0`; `treasury_ladder` pays `taxes == 67584.0` with `bond_interest_state_tax_saved == 4800.0`, while `cd_money_market` pays `taxes == 72384.0` (exactly `$4,800.00` higher) with `bond_interest_state_tax_saved == 0.0`.
   - **Tax-advantaged-only household** (moving the `$1,000,000` into a pre-tax retirement account with `$0` taxable brokerage): `bond_interest_income == 0.0` and `bond_interest_state_tax_saved == 0.0` on every row, and `treasury_ladder` and `cd_money_market` (at identical `4.0%` return) produce identical `summary.lifetime_taxes_real` and `summary.balance_at_plan_end_real`.
5. **Given** a deterministic TIPS plan (`Shaka`, `birth_year: Y - 58`, `retirement_age: 60`, `life_expectancy: 65`, `$100,000` taxable brokerage with `taxable_cost_basis_pct: 100.0`, `annual_return_pct: 10.0`, `state_tax_rate_pct: 6.0`, `capital_gains_tax_rate_pct: 0.0`, `healthcare_inflation_pct: 0.0`, `taxable_dividend_yield_pct: 0.0`, `return_volatility_pct: 0.0`, `retirement_spending_monthly: 0.0`, `bond_tent_enabled: true`, `bond_tent_sleeve_type: "tips_ladder"`, `bond_tent_years_before: 2`, `bond_tent_years_after: 2`, `bond_tent_peak_shift_pct: 50.0`, `bond_tent_bond_return_pct: 4.0`, `bond_tent_tips_real_yield_pct: 2.0`), **when** `inflation_pct` is varied, **then** (all dollar values within `$0.02`):
   - at `inflation_pct: 2.5`: `bond_tent_comparison.sleeve_type == "tips_ladder"`, `inflation_linked == true`, `state_tax_exempt == true`, `effective_bond_return_pct == 4.5`, `peak_expected_return_pct == 7.25`, rows `1..7` have `expected_return_pct == [10.0, 8.62, 7.25, 8.62, 10.0, 10.0, 10.0]`, row `3` nominal `balance == 129409.16`, and `summary.balance_at_plan_end_real == 159944.89`;
   - at `inflation_pct: 5.5`: `effective_bond_return_pct == 7.5`, `peak_expected_return_pct == 8.75`, rows `1..7` have `expected_return_pct == [10.0, 9.38, 8.75, 9.38, 10.0, 10.0, 10.0]`, row `3` nominal `balance == 132333.34`, and `summary.balance_at_plan_end_real == 134650.33`.
   **Given** the year-independent `$1,000,000` Roth stochastic plan from criterion 6 (`retirement_spending_monthly: 2800.0`), **when** `GET /api/retirement/stress-tests` is called under `treasury_ladder` (`4.0%` fixed nominal, `2.0%` vol) vs. `tips_ladder` (`2.0%` real yield, `4.0%` vol), **then** the `high_inflation` stress scenario (`5.5%` inflation for the first 10 retirement years) returns `mc_success_pct == 81.5` and `ending_balance_real == 906772.2` under `tips_ladder`, outperforming `treasury_ladder`'s `mc_success_pct == 77.3` and `ending_balance_real == 728454.85` (within `0.1` pp / `$0.05`).
6. **Given** a year-independent stochastic single-person plan (`Shaka`, `birth_year: Y - 57`, `retirement_age: 60`, `life_expectancy: 90`, `$1,000,000` Roth IRA, `annual_return_pct: 6.0`, `return_volatility_pct: 15.0`, `inflation_pct: 2.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `healthcare_inflation_pct: 0.0`, `taxable_dividend_yield_pct: 0.0`), **when** saved with `retirement_spending_monthly: 2800.0` and `bond_tent_enabled: true` (`bond_tent_sleeve_type: "treasury_ladder"`, `bond_tent_years_before: 3`, `bond_tent_years_after: 10`, `bond_tent_peak_shift_pct: 40.0`, `bond_tent_bond_return_pct: 4.0`, `bond_tent_bond_volatility_pct: 2.0`), **then**:
   - calling `GET /api/retirement` twice returns identical deterministic Monte Carlo results;
   - `bond_tent_comparison.peak_expected_return_pct == 5.2` and `bond_tent_comparison.peak_volatility_pct == 9.04` (`round(hypot(0.6 * 15.0, 0.4 * 2.0), 2)`);
   - `bond_tent_comparison.without_bond_tent_success_pct == 88.9`, `bond_tent_comparison.with_bond_tent_success_pct == 91.7`, `monte_carlo.success_pct == 91.7`, and `bond_tent_comparison.mc_success_delta_pct == 2.8` (all MC % within `0.1` pp);
   - `bond_tent_comparison.without_bond_tent_p10_end_real == 0.0`, `bond_tent_comparison.with_bond_tent_p10_end_real == 64059.71`, and `bond_tent_comparison.p10_end_delta_real == 64059.71` (within `$0.05`) while deterministic expected ending wealth decreases (`ending_balance_delta_real == -171424.26` within `$0.05`);
   - re-saving the exact same plan with `bond_tent_enabled: false` gives `monte_carlo.success_pct == 88.9` and `summary.balance_at_plan_end_real == 1759448.94` (exact match to `without_bond_tent_*`);
   - **when** re-saved with higher spending `retirement_spending_monthly: 4500.0` and `bond_tent_enabled: true` (same tent parameters), `bond_tent_comparison.without_bond_tent_success_pct == 59.7`, `bond_tent_comparison.with_bond_tent_success_pct == 58.0`, and `bond_tent_comparison.mc_success_delta_pct == -1.7` (honestly surfacing the negative trade-off on an underfunded plan).
7. **Given** the stochastic plan from criterion 6 (`retirement_spending_monthly: 2800.0`, `bond_tent_enabled: true`, `bond_tent_sleeve_type: "treasury_ladder"`), **when** cross-endpoint retirement APIs are called, **then**:
   - `GET /api/retirement/scenarios` returns `preset_average` matching `GET /api/retirement` identically (`ending_balance_real == ret.summary.balance_at_plan_end_real`, `mc_success_pct == ret.monte_carlo.success_pct`, `lifetime_taxes_real == ret.summary.lifetime_taxes_real`, `depletion_year == ret.summary.depletion_year`);
   - `GET /api/retirement/stress-tests` returns `base` matching `GET /api/retirement` identically (`ending_balance_real == ret.summary.balance_at_plan_end_real`, `mc_success_pct == ret.monte_carlo.success_pct`, `depletion_year == ret.summary.depletion_year`);
   - `GET /api/retirement/solver?target_success_pct=90` returns `current_plan.base_success_pct == ret.monte_carlo.success_pct` (`91.7`) and `current_plan.ending_balance_real == ret.summary.balance_at_plan_end_real`;
   - creating a custom scenario via `POST /api/retirement/scenarios` that changes `retirement_age` to `61` and promoting it via `POST /api/retirement/scenarios/{id}/promote` preserves all 9 `bond_tent_*` Base Plan settings unchanged (`bond_tent_enabled == true`, `bond_tent_sleeve_type == "treasury_ladder"`, `bond_tent_years_before == 3`, `bond_tent_years_after == 10`, `bond_tent_peak_shift_pct == 40.0`, `bond_tent_bond_return_pct == 4.0`, `bond_tent_tips_real_yield_pct == 2.0`, `bond_tent_bond_volatility_pct == 2.0`, `bond_tent_state_tax_exempt == true`) and shifts `bond_tent_comparison.peak_year` forward by `1` year.
8. **Given** a database with a saved plan having `bond_tent_enabled: true`, `bond_tent_sleeve_type: "tips_ladder"`, `bond_tent_peak_shift_pct: 35.0`, `bond_tent_years_before: 4`, `bond_tent_years_after: 8`, `bond_tent_tips_real_yield_pct: 2.2`, and `bond_tent_bond_volatility_pct: 4.5`, **when** backed up via `GET /api/backup` and restored via `POST /api/restore`, **then** all 9 `bond_tent_*` values survive the round-trip identically. **Given** an older SQLite backup whose `retirement_assumptions` table lacks all 9 `bond_tent_*` columns, **when** restored via `POST /api/restore`, **then** restore returns `200`, `init_db(seed_users=False)` adds all 9 columns non-destructively via `_migrate_retirement_bond_tent_columns`, and `GET /api/retirement` succeeds (`200`) with `bond_tent_enabled == false`, `bond_tent_sleeve_type == "treasury_ladder"`, `bond_tent_state_tax_exempt == true`, and all default bond-tent parameters.
9. **Given** a database seeded by `scripts/seed_demo_db.py`, **when** `GET /api/retirement` is called immediately after seeding, **then** `bond_tent_enabled == false`, `bond_tent_sleeve_type == "treasury_ladder"`, and `bond_tent_comparison == null`. **When** the demo plan is updated via `POST /api/retirement` with `bond_tent_enabled: true` (keeping default `treasury_ladder`, `5 / 10 / 40.0 / 4.0 / 2.0` and default `$9,000/mo` spending), **then** when `Y == 2026` (within `$0.05` / `0.1` pp):
   - `bond_tent_comparison.peak_year == 2036`, `ramp_start_year == 2031`, `ramp_end_year == 2046`, `peak_expected_return_pct == 5.2`, `peak_volatility_pct == 8.44`, `state_tax_exempt == true`, `lifetime_state_tax_saved_real == 2091.41`;
   - `without_bond_tent_success_pct == 53.6`, `with_bond_tent_success_pct == 52.2`, `mc_success_delta_pct == -1.4`, `ending_balance_delta_real == -301112.37`.
   **When** demo spending is updated to `$6,500/mo` with default `treasury_ladder` enabled, **then** when `Y == 2026` (within `$0.05` / `0.1` pp):
   - `without_bond_tent_success_pct == 89.3`, `with_bond_tent_success_pct == 91.6`, `mc_success_delta_pct == 2.3`, `without_bond_tent_p10_end_real == 0.0`, `with_bond_tent_p10_end_real == 72567.41`, `p10_end_delta_real == 72567.41`, `ending_balance_delta_real == -309911.39`, and `lifetime_state_tax_saved_real == 2313.04`.
   **When** the `$6,500/mo` demo plan is switched to `bond_tent_sleeve_type: "tips_ladder"` (`bond_tent_tips_real_yield_pct: 2.0`, `bond_tent_bond_volatility_pct: 4.0`), **then** when `Y == 2026` (within `$0.05` / `0.1` pp):
   - `effective_bond_return_pct == 4.5`, `peak_expected_return_pct == 5.4`, `peak_volatility_pct == 8.55`, `with_bond_tent_success_pct == 92.3`, `mc_success_delta_pct == 3.0`, `with_bond_tent_p10_end_real == 93699.39`, `lifetime_state_tax_saved_real == 2622.31`, and `GET /api/retirement/stress-tests` `high_inflation` returns `mc_success_pct == 86.2` and `ending_balance_real == 2206832.71`.

### Document, stylesheet & script contract (stage 3 tests via `GET /`)

10. **Given** `GET /` returns `200` HTML, **when** `#tab-retirement`, inline `<style>`, and inline `<script>` are inspected, **then**:
    - `#retirement-form` contains `.ret-bond-tent-group` with `#ret-bond-tent-enabled` (`type="checkbox"`, unchecked by default), `#ret-bond-tent-fields-wrap`, `#ret-bond-tent-sleeve-type` (`<select>` with all 5 values `treasury_ladder`, `tips_ladder`, `intermediate_bond`, `cd_money_market`, `custom`, defaulting to `treasury_ladder`), `#ret-bond-tent-state-exempt` (`type="checkbox"`, checked & disabled by default), `#ret-bond-tent-peak-shift` (`min="0"`, `max="100"`, `value="40"`), `#ret-bond-tent-years-before` (`min="0"`, `max="20"`, `value="5"`), `#ret-bond-tent-years-after` (`min="0"`, `max="30"`, `value="10"`), `#ret-bond-tent-bond-return` (`min="-10"`, `max="20"`, `value="4"`), `#ret-bond-tent-tips-real-yield` (`min="-5"`, `max="15"`, `value="2"`), and `#ret-bond-tent-bond-vol` (`min="0"`, `max="30"`, `value="2"`);
    - Inside `<section id="tab-retirement">`, `#ret-bond-tent-card` (`style="display:none;"`) appears directly after `#ret-compare-card` and before the `📈 Projection` card (`#retirement-line-chart`), and contains `#ret-bond-tent-verdict`, `#ret-bond-tent-tbody`, and `#retirement-bond-tent-chart` inside `.chart-scroll-wrap`;
    - `submitRetirement` sends all 9 `bond_tent_*` fields, `loadRetirementTab` and scenario promotion populate them, `onBondTentSleeveTypeChange` auto-fills sleeve presets and toggles `#ret-bond-tent-bond-return-wrap` vs. `#ret-bond-tent-tips-real-yield-wrap` and `#ret-bond-tent-state-exempt` disabled state, `renderBondTentComparison` formats dollar amounts via `fmt0` / `fmtShort` (ASCII `-` before `$`, never Unicode minus `−$`) with `tabular-nums`, `renderRetirementYearTable` annotates active bond-tent years without red `.flagged` highlighting, `renderPlanReport` displays a `Bond tent` row including sleeve type and state-tax status, and zero external `<script>`, `<link>`, or `<img>` URLs are added.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8104`, signed in as `shaka` / `demo`, in a `1280 × 800` window unless a criterion says otherwise. Years and dollar amounts shown below are for `Y = 2026`.

11. **Given** the user has signed in on the demo database and opened the Retirement tab, **when** they inspect the Household section of `#retirement-form`, **then** `Use a bond tent around retirement` (`#ret-bond-tent-enabled`) is unchecked, `#ret-bond-tent-fields-wrap` is dimmed, `#ret-bond-tent-sleeve-type` defaults to `Short-term Treasury ladder (state-tax exempt)`, `#ret-bond-tent-state-exempt` is checked and disabled, the numeric inputs are pre-filled with `40`, `5`, `10`, `4`, `2` (`#ret-bond-tent-tips-real-yield-wrap` hidden), and `#ret-bond-tent-card` is hidden.
12. **Given** the Retirement tab on the demo database, **when** the user checks `Use a bond tent around retirement` (`#ret-bond-tent-enabled`), sets `Retirement spending per month (today's $)` to `6500`, and clicks `Save & Project`, **then**:
    - `#ret-bond-tent-fields-wrap` is undimmed and the checked state + defaults persist across a full page reload;
    - the headline `Chance of success` KPI shows `92%` with `Bond tent +2.3 pp` in `#ret-success-sub`;
    - `#ret-bond-tent-card` (`🛡️ Bond tent: with vs. without`) appears with a green positive verdict mentioning `Short-term Treasury ladder (state-tax exempt)`, `Improves Monte Carlo odds by +2.3 pp`, tent window `2031–2046`, peak `40%` bonds in `2036` (`5.2%` return, `8.4%` vol), and `$2,313` lifetime state tax saved; the comparison table shows `Chance of success (Monte Carlo)` (`91.6%` vs `89.3%`, `+2.3 pp`), `Bad markets ending wealth (10th pct)` (`$72,567` vs `$0`, `+$72,567`), `Typical markets ending wealth (median)` (`$2,627,722` vs `$2,768,089`), `Expected ending balance` (`$3,035,253` vs `$3,345,164`), and `State tax saved (Treasuries/TIPS)` (`$2,313`), plus `#retirement-bond-tent-chart` plotting the triangular bond-shift glidepath peaking at `40%` in `2036`;
    - `#retirement-line-chart` shades the `2031–2046` bond tent window and displays a `Bond tent peak (40%)` marker at `2036`, and expanding `Year-by-year detail` shows teal `Bond tent ...% (...% ret)` notes on `2032–2045` without red row highlighting.
13. **Given** the Retirement tab on the demo database with the bond tent enabled at `$6,500/mo` as in criterion 12, **when** the user switches `#ret-bond-tent-sleeve-type` to `TIPS ladder (inflation-linked, state-tax exempt)` and clicks `Save & Project`, **then**:
    - changing the dropdown auto-hides `#ret-bond-tent-bond-return-wrap`, shows `#ret-bond-tent-tips-real-yield-wrap` with `2`, sets `#ret-bond-tent-bond-vol` to `4`, and keeps `#ret-bond-tent-state-exempt` checked and disabled;
    - after saving, `#ret-bond-tent-card` updates to `TIPS ladder` (`4.5%` effective nominal return, `5.4%` peak return, `8.6%` peak vol), `92.3%` vs `89.3%` (`+3.0 pp`), `$93,699` 10th-pct wealth, and `$2,622` state tax saved;
    - **when** the user opens **Data & Settings → Plan Report** (`#plan-report-card`), the assumptions table displays `Bond tent` showing `On — TIPS ladder` with `+2.0% real yield above inflation`, `4.0% vol`, and `state-tax exempt`;
    - **when** the user returns to Retirement, switches back to `Short-term Treasury ladder (state-tax exempt)`, sets `Retirement spending per month` back to `9000`, and clicks `Save & Project`, `#ret-bond-tent-card` shows the negative trade-off (`Reduces Monte Carlo odds by -1.4 pp`, `52.2%` vs `53.6%`);
    - **when** the user unchecks `Use a bond tent around retirement` and clicks `Save & Project`, `#ret-bond-tent-card` disappears, `#ret-success` returns to `54%` (`53.6%`), and the bond tent shading and marker disappear from `#retirement-line-chart`.
14. **Given** the demo database (with bond tent enabled at `$6,500/mo`) in a `390 × 844` mobile viewport, **when** the Retirement tab is open, **then** `#ret-bond-tent-enabled`, `#ret-bond-tent-sleeve-type`, `#ret-bond-tent-state-exempt`, and all visible bond-tent numeric inputs meet `#8`'s `>= 44px` touch target and `16px` input font rules, wrap cleanly with no horizontal page overflow (`scrollWidth <= clientWidth`), and `#ret-bond-tent-card`'s table and `#retirement-bond-tent-chart` stay cleanly contained inside their scroll wrappers.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client` (a signed-in FastAPI `TestClient` on a fresh temporary database) and `db_conn` (a `sqlite3` connection to that same database). Test through the HTTP API with `client`; do not import from `backend.main` at module level.
- Compute `Y = datetime.now(timezone.utc).year`.
- Create accounts with balances via `POST /api/accounts` and `POST /api/networth` (month `f"{Y}-11"`):
  - Taxable brokerage: `client.post("/api/accounts", json={"name": "Brokerage", "type": "investment", "tax_treatment": "taxable", "owner": "Shaka"})`
  - Roth IRA (criterion 6): `client.post("/api/accounts", json={"name": "Roth IRA", "type": "retirement", "tax_treatment": "roth", "owner": "Shaka"})`
  - Pre-tax 401(k) (criterion 4 tax-advantaged check): `client.post("/api/accounts", json={"name": "401k", "type": "retirement", "tax_treatment": "pretax", "owner": "Shaka"})`
  - Balance: `client.post("/api/networth", json={"month": f"{Y}-11", "account_id": acct["id"], "balance": 100000.0})`
- Save a retirement plan via `POST /api/retirement` passing household assumptions (`annual_return_pct`, `return_volatility_pct`, `inflation_pct`, `healthcare_inflation_pct`, `state_tax_rate_pct`, `capital_gains_tax_rate_pct`, `taxable_cost_basis_pct`, `taxable_dividend_yield_pct`, `retirement_spending_monthly`, optional `other_income_monthly`, and optional `bond_tent_enabled`, `bond_tent_sleeve_type`, `bond_tent_years_before`, `bond_tent_years_after`, `bond_tent_peak_shift_pct`, `bond_tent_bond_return_pct`, `bond_tent_tips_real_yield_pct`, `bond_tent_bond_volatility_pct`, `bond_tent_state_tax_exempt`) and `people`.
- For criterion 1's `401` check, call `client.cookies.clear()` in a dedicated test function so later tests keep their authenticated session.
- For criterion 8's legacy backup restore test, take a backup via `GET /api/backup`, rebuild `retirement_assumptions` in a temp copy of the SQLite bytes without the 9 `bond_tent_*` columns (using Python `sqlite3`), and restore that copy via `POST /api/restore` with `pin="test-pin-1234"`.
- For criterion 9, import `from scripts.seed_demo_db import seed` inside the test function and call `seed(client)`.
- For criterion 10, inspect `client.get("/").text` (HTML, inline `<style>`, and inline `<script>`).

## API and data changes

### Database schema and migration (`backend/database.py`)

1. Add 9 columns to `SCHEMA` on `retirement_assumptions`:
   - `bond_tent_enabled INTEGER NOT NULL DEFAULT 0`
   - `bond_tent_sleeve_type TEXT NOT NULL DEFAULT 'treasury_ladder'`
   - `bond_tent_years_before INTEGER NOT NULL DEFAULT 5`
   - `bond_tent_years_after INTEGER NOT NULL DEFAULT 10`
   - `bond_tent_peak_shift_pct REAL NOT NULL DEFAULT 40.0`
   - `bond_tent_bond_return_pct REAL NOT NULL DEFAULT 4.0`
   - `bond_tent_tips_real_yield_pct REAL NOT NULL DEFAULT 2.0`
   - `bond_tent_bond_volatility_pct REAL NOT NULL DEFAULT 2.0`
   - `bond_tent_state_tax_exempt INTEGER NOT NULL DEFAULT 1`
2. Add an idempotent PRAGMA-checked migration `_migrate_retirement_bond_tent_columns(conn)` called from `init_db()` immediately after `_migrate_retirement_rental_columns(conn)`:
   - Checks `PRAGMA table_info(retirement_assumptions)` before each `ALTER TABLE`.
   - Adds each missing column with its exact default above.
   - Do **not** add these columns to `_REQUIRED_RESTORE_SCHEMA`; older SQLite backups migrate automatically on restore via `init_db(seed_users=False)`.
   - Stage 4 adds a unit test in `tests/test_retirement_drawdown.py` verifying `_migrate_retirement_bond_tent_columns` on an older database missing all 9 columns.

### Bond-tent constants, tax-exemption helper, & schedule math (`backend/main.py`)

Add module constants:

```python
BOND_TENT_SLEEVE_TYPES = {
    "treasury_ladder",
    "tips_ladder",
    "intermediate_bond",
    "cd_money_market",
    "custom",
}
DEFAULT_BOND_TENT_SLEEVE_TYPE = "treasury_ladder"
DEFAULT_BOND_TENT_YEARS_BEFORE = 5
DEFAULT_BOND_TENT_YEARS_AFTER = 10
DEFAULT_BOND_TENT_PEAK_SHIFT_PCT = 40.0
DEFAULT_BOND_TENT_BOND_RETURN_PCT = 4.0
DEFAULT_BOND_TENT_TIPS_REAL_YIELD_PCT = 2.0
DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT = 2.0
```

Add pure helper functions:

- `_bond_tent_is_state_tax_exempt(sleeve_type: str, custom_exempt: bool) -> bool`:
  - Returns `True` when `sleeve_type in ("treasury_ladder", "tips_ladder")`.
  - Returns `False` when `sleeve_type in ("intermediate_bond", "cd_money_market")`.
  - Returns `bool(custom_exempt)` for `"custom"`.
- `bond_tent_peak_year(people: list[dict]) -> int`:
  - Returns `max(p["birth_year"] + p["retirement_age"] for p in people) + 1` (Year 1 of household retirement — the first calendar year in which every person in the plan is retired, matching `compute_projection`'s `retired_year` and the Solver's `current_hh_ret_year + 1`).
- `bond_tent_schedule(people: list[dict], this_year: int, years: int, *, enabled: bool, sleeve_type: str = DEFAULT_BOND_TENT_SLEEVE_TYPE, years_before: int, years_after: int, peak_shift_pct: float, base_return_pct: float, base_volatility_pct: float, bond_return_pct: float, tips_real_yield_pct: float = DEFAULT_BOND_TENT_TIPS_REAL_YIELD_PCT, bond_volatility_pct: float = DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT, inflation_pct: float = 2.5, annual_inflations: Optional[list[float]] = None) -> tuple[int, list[float], list[float], list[float], list[float]]`:
  - Computes `peak_year = bond_tent_peak_year(people)`.
  - For each projected year index `j` in `0..years - 1` (`year = this_year + j + 1`):
    - `year_infl = annual_inflations[j] if (annual_inflations is not None and j < len(annual_inflations)) else inflation_pct`
    - `eff_bond_ret = (year_infl + tips_real_yield_pct) if sleeve_type == "tips_ladder" else bond_return_pct`
    - If `not enabled`: `shift_pct = 0.0`, `mu = base_return_pct`, `sigma = base_volatility_pct`.
    - Else let `d = year - peak_year`:
      - If `d == 0`: `frac = 1.0`.
      - Else if `d < 0`: `frac = 0.0` if `(years_before <= 0 or d <= -years_before)` else `(years_before + d) / years_before`.
      - Else (`d > 0`): `frac = 0.0` if `(years_after <= 0 or d >= years_after)` else `(years_after - d) / years_after`.
      - `w = frac * (peak_shift_pct / 100.0)`
      - `shift_pct = round(w * 100.0, 2)`
      - `mu = (1.0 - w) * base_return_pct + w * eff_bond_ret`
      - `sigma = 0.0 if base_volatility_pct == 0.0 else math.hypot((1.0 - w) * base_volatility_pct, w * bond_volatility_pct)` (independent baseline & bond sleeves, $\rho = 0$, while keeping `0%` baseline volatility strictly deterministic).
  - Returns `(peak_year, shifts_pct, annual_means, annual_volatilities, effective_bond_returns)` (each list of length `years`).

### Projection, Taxable Bond Interest & State-Tax Exemption, Monte Carlo, Solver, Stress Tests, and Scenarios (`backend/main.py`)

1. **`compute_projection`** — add optional backward-compatible keyword arguments:
   - `bond_tent_enabled: bool = False`
   - `bond_tent_sleeve_type: str = DEFAULT_BOND_TENT_SLEEVE_TYPE`
   - `bond_tent_years_before: int = DEFAULT_BOND_TENT_YEARS_BEFORE`
   - `bond_tent_years_after: int = DEFAULT_BOND_TENT_YEARS_AFTER`
   - `bond_tent_peak_shift_pct: float = DEFAULT_BOND_TENT_PEAK_SHIFT_PCT`
   - `bond_tent_bond_return_pct: float = DEFAULT_BOND_TENT_BOND_RETURN_PCT`
   - `bond_tent_tips_real_yield_pct: float = DEFAULT_BOND_TENT_TIPS_REAL_YIELD_PCT`
   - `bond_tent_state_tax_exempt: bool = True`
   - Schedule computation:
     - When `bond_tent_enabled` is `True`, call `(_, shifts_pct, tent_means, _, eff_bond_rets) = bond_tent_schedule(...)` passing `inflation_pct=inflation_pct` and `annual_inflations=annual_inflations` (with `base_volatility_pct=0.0`, `bond_volatility_pct=0.0`).
     - Compute `is_state_exempt = _bond_tent_is_state_tax_exempt(bond_tent_sleeve_type, bond_tent_state_tax_exempt)`.
     - If `annual_returns is None`: `returns = tent_means if bond_tent_enabled else [annual_return_pct] * years`.
     - If `annual_returns is not None` (Monte Carlo or Stress Tests): keep `returns = annual_returns` unchanged.
   - **Taxable-bucket bond interest & state-tax exemption** (inside the yearly loop `i = 1..years`, replacing the single `dividend_income` block before RSU vesting):
     - `w_shift = shifts_pct[i - 1] / 100.0 if bond_tent_enabled else 0.0`
     - `bond_yield_rate = min(1.0, max(0.0, eff_bond_rets[i - 1] / 100.0)) if bond_tent_enabled else 0.0`
     - `bond_interest_income = taxable * w_shift * bond_yield_rate`
     - `dividend_income = taxable * (1.0 - w_shift) * (taxable_dividend_yield_pct / 100.0)`
     - `taxable -= dividend_income + bond_interest_income` (interest and dividends are part of total return paid out as cash; cost basis is unchanged, and any unspent net cash reinvested at Step 4 increases both `taxable` and `basis` dollar-for-dollar, preventing double taxation).
     - `dividend_tax = dividend_income * cg_tax_rate`
     - `state_taxable_bond_interest = 0.0 if is_state_exempt else bond_interest_income`
     - `bond_interest_state_tax_saved = state * bond_interest_income if is_state_exempt else 0.0`
     - **Federal ordinary tax**: include `bond_interest_income` in `base_non_event_income` (`rmd_total + other + taxable_rental + SS_TAXABLE_SHARE * ss + bond_interest_income`), so federal brackets, Roth conversion bracket room, pretax withdrawal gross-ups, and life-event marginal taxes stack on top of taxable bond interest automatically.
     - **State income tax**: charge `state * (rmd_total + other + taxable_rental + life_event_ordinary_income + state_taxable_bond_interest)` (zero state tax on `treasury_ladder`, `tips_ladder`, or exempt `custom`; full `state_tax_rate_pct` on `intermediate_bond`, `cd_money_market`, or non-exempt `custom`).
     - **MAGI & IRMAA & Senior Bonus phaseout**: because `bond_interest_income` is already in `income`, it automatically counts toward `base_magi` and `magi` for IRMAA tiers, NIIT threshold, and the 65+ senior bonus phaseout (matching IRS rules: U.S. Treasury/TIPS interest is included in federal MAGI).
     - **3.8% NIIT**: add `bond_interest_income` to `nii` (`realized_gains + life_event_cg_income + dividend_income + taxable_rental + bond_interest_income`).
     - **Cash flow**: subtract `bond_interest_income` from `gap` (alongside `- dividend_income`) and add `bond_interest_income` to `total_spendable_income` (alongside `+ dividend_income`).
     - When `bond_tent_enabled` is `False` (or `w_shift == 0.0`), `bond_interest_income == 0.0`, `bond_interest_state_tax_saved == 0.0`, and `dividend_income == taxable * (taxable_dividend_yield_pct / 100.0)` — 100% bit-for-bit identical to existing behavior.
   - Row output:
     - Add `"bond_interest_income"` and `"bond_interest_state_tax_saved"` to `_FLOW_KEYS`.
     - On row `0`: `bond_tent_shift_pct = 0.0`, `expected_return_pct = 0.0`, `bond_interest_income = 0.0`, `bond_interest_state_tax_saved = 0.0`.
     - On rows `i = 1..years` (when `not mc_only`): populate `bond_tent_shift_pct = shifts_pct[i - 1] if bond_tent_enabled else 0.0`, `expected_return_pct = round(returns[i - 1], 2)`, `bond_interest_income`, and `bond_interest_state_tax_saved`.
     - Never add extra strings to `flags` for the bond tent (keeping `flags` reserved for warnings/events).
   - **`summarize_projection`**:
     - Add `"lifetime_bond_interest_state_tax_saved_real": round(sum(real("bond_interest_state_tax_saved")), 2)`.

2. **`_run_monte_carlo_cached` and `run_monte_carlo`** — add optional hashable keyword arguments:
   - `annual_means: Optional[tuple[float, ...]] = None`
   - `annual_volatilities: Optional[tuple[float, ...]] = None`
   - Normalize `annual_means` / `annual_volatilities` to `None` when not provided (preserving exact cache keys when `bond_tent_enabled == False`).
   - For year index `j` (`0 <= j < years`):
     - `mu_j = annual_means[j] if (annual_means is not None and j < len(annual_means)) else mean_return_pct`
     - `sig_j = annual_volatilities[j] if (annual_volatilities is not None and j < len(annual_volatilities)) else volatility_pct`
   - When `volatility_pct == 0.0`: `returns = [mu_j for j in range(years)]`, apply `return_overrides`, run 1 deterministic path.
   - When `volatility_pct > 0.0`: draw `rng.gauss(mu_j, sig_j)` per year from `random.Random(MONTE_CARLO_SEED)` (consuming the exact same Box-Muller stream as `rng.gauss(mean_return_pct, volatility_pct)` — Common Random Numbers with zero sampling noise between with-tent and without-tent runs!), extending `draw_base..years` when `years > draw_base`, then apply `return_overrides`.

3. **Shared helper `_mc_schedule_for_kwargs(kwargs: dict, years: int, mean_return_pct: float, volatility_pct: float, bond_volatility_pct: float) -> tuple[Optional[tuple[float, ...]], Optional[tuple[float, ...]]]`**:
   - Returns `(None, None)` when `not kwargs.get("bond_tent_enabled")`.
   - Otherwise calls `bond_tent_schedule(...)` using `kwargs["people"]`, `kwargs["this_year"]`, `kwargs.get("bond_tent_sleeve_type")`, `kwargs.get("bond_tent_years_before")`, `kwargs.get("bond_tent_years_after")`, `kwargs.get("bond_tent_peak_shift_pct")`, `kwargs.get("bond_tent_bond_return_pct")`, `kwargs.get("bond_tent_tips_real_yield_pct")`, `kwargs.get("inflation_pct", 2.5)`, and `kwargs.get("annual_inflations")`, and returns `(tuple(mus), tuple(sigs))`.

4. **`_prepare_retirement_projection_inputs` and `_build_retirement_out`**:
   - Coerce `household["bond_tent_enabled"] = bool(household["bond_tent_enabled"])` and normalize `household["bond_tent_state_tax_exempt"] = _bond_tent_is_state_tax_exempt(household["bond_tent_sleeve_type"], bool(household["bond_tent_state_tax_exempt"]))` (ensuring clean `bool` cache keys and authoritative preset tax status).
   - Exclude `"bond_tent_bond_volatility_pct"` from `projection_kwargs` alongside `"return_volatility_pct"` (so deterministic projection cache/signature stays independent of volatility).
   - Inside `_build_retirement_out`:
     - `run(kwargs)` computes `(annual_means, annual_volatilities)` via `_mc_schedule_for_kwargs(kwargs, len(rows) - 1, household["annual_return_pct"], household["return_volatility_pct"], household["bond_tent_bond_volatility_pct"])` and passes them to `run_monte_carlo`.
     - When `comparisons and household["bond_tent_enabled"]`:
       - Run `_, without_bt_summary, without_bt_mc = run({**projection_kwargs, "bond_tent_enabled": False})`.
       - Compute `sleeve_type = household["bond_tent_sleeve_type"]`, `state_tax_exempt = household["bond_tent_state_tax_exempt"]`, `inflation_linked = (sleeve_type == "tips_ladder")`, `eff_bond_ret = (household["inflation_pct"] + household["bond_tent_tips_real_yield_pct"]) if inflation_linked else household["bond_tent_bond_return_pct"]`, `peak_year = bond_tent_peak_year(projection_kwargs["people"])`, `ramp_start_year = peak_year - household["bond_tent_years_before"]`, `ramp_end_year = peak_year + household["bond_tent_years_after"]`, `peak_w = household["bond_tent_peak_shift_pct"] / 100.0`, `peak_expected_return_pct = round((1.0 - peak_w) * household["annual_return_pct"] + peak_w * eff_bond_ret, 2)`, and `peak_volatility_pct = 0.0 if household["return_volatility_pct"] == 0.0 else round(math.hypot((1.0 - peak_w) * household["return_volatility_pct"], peak_w * household["bond_tent_bond_volatility_pct"]), 2)`.
       - Populate `bond_tent_comparison = BondTentComparisonOut(...)` using final-year `bands_real[-1]["p10"]` and `bands_real[-1]["p50"]` when `monte_carlo` and `without_bt_mc` are non-null, plus `lifetime_state_tax_saved_real = summary["lifetime_bond_interest_state_tax_saved_real"]` and `lifetime_taxes_delta_real = round(summary["lifetime_taxes_real"] - without_bt_summary["lifetime_taxes_real"], 2)`.
     - Otherwise `bond_tent_comparison = None`.

5. **Stress Tests (`GET /api/retirement/stress-tests`)**:
   - Pass `(base_means, base_vols)` from `_mc_schedule_for_kwargs` into `base_mc`.
   - For `year1_crash` and `lost_decade`: start deterministic `annual_returns` from `list(base_means)` when `bond_tent_enabled` is `True` (instead of flat `[mean_ret] * base_years`), then apply the scenario's literal shock overrides (`-35.0` at `ret_idx` / `2.0` for 10 years) on both deterministic and MC runs.
   - For every scenario inside `build_scenario`: compute `(scen_means, scen_vols)` via `_mc_schedule_for_kwargs(scen_kwargs, scen_years, mean_ret, vol, household["bond_tent_bond_volatility_pct"])` and pass them to `run_monte_carlo`. This automatically handles `longevity_shock`'s `+5` years AND `high_inflation`'s `annual_inflations` (`5.5%` for 10 years) for `tips_ladder` in both deterministic projection and Monte Carlo!

6. **Solver (`GET /api/retirement/solver`)**:
   - Pass `bond_volatility_pct: float = DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT` into `_solve_spending_curve_cached` and `_solve_earliest_and_current_cached`.
   - For `_solve_spending_curve_cached` (fixed retirement ages): generate paths using the plan's `(annual_means, annual_volatilities)` schedule from `_mc_schedule_for_kwargs` (bit-for-bit identical to `_run_monte_carlo_cached`).
   - For `_solve_earliest_and_current_cached` (varying retirement ages): when `bond_tent_enabled` is `False`, keep existing `paths` unchanged; when `bond_tent_enabled` is `True` and `volatility_pct > 0.0`, pre-generate standard-normal draws `z_paths = [[rng.gauss(0.0, 1.0) for _ in range(years)] for _ in range(MONTE_CARLO_RUNS)]` once, and for each candidate's `people` compute its `(mus, sigs)` schedule via `_mc_schedule_for_kwargs` (centered on that candidate's retirement ages) and transform `paths = [[mus[j] + sigs[j] * z for j, z in enumerate(zp)] for zp in z_paths]` (exact match to `rng.gauss(mus[j], sigs[j])`). When `volatility_pct == 0.0`, use `[list(mus)]`.

7. **Scenarios (`GET /api/retirement/scenarios` & `POST /api/retirement/scenarios/{id}/promote`)**:
   - In `_evaluate_scenario`: compute `(scen_means, scen_vols)` using `_mc_schedule_for_kwargs(kwargs, len(rows) - 1, annual_return_pct, household["return_volatility_pct"], household["bond_tent_bond_volatility_pct"])` (which automatically reads each scenario's `inflation_pct` for TIPS and each scenario's `people` retirement ages for `peak_year`) and pass them to `run_monte_carlo`.
   - In `promote_retirement_scenario` and `create_retirement`: store `"bond_tent_enabled": int(assumptions.bond_tent_enabled)` and `"bond_tent_state_tax_exempt": int(_bond_tent_is_state_tax_exempt(assumptions.bond_tent_sleeve_type, assumptions.bond_tent_state_tax_exempt))` in `columns` alongside `ltc_enabled` and `senior_bonus_deduction_enabled`.

### Pydantic models, validation, and Plan Report (`backend/main.py`)

- `RetirementAssumptionsIn` (inherited by `RetirementAssumptionsOut`):
  - `bond_tent_enabled: bool = Field(False, description="Temporarily shift toward bonds around retirement, then glide back.")`
  - `bond_tent_sleeve_type: str = Field(DEFAULT_BOND_TENT_SLEEVE_TYPE, description="Fixed-income sleeve: 'treasury_ladder', 'tips_ladder', 'intermediate_bond', 'cd_money_market', or 'custom'.")`
  - `bond_tent_years_before: int = Field(DEFAULT_BOND_TENT_YEARS_BEFORE, description="Ramp-in years before Year 1 of household retirement (0–20).")`
  - `bond_tent_years_after: int = Field(DEFAULT_BOND_TENT_YEARS_AFTER, description="Glide-back years after Year 1 of household retirement (0–30).")`
  - `bond_tent_peak_shift_pct: float = Field(DEFAULT_BOND_TENT_PEAK_SHIFT_PCT, description="Peak % of portfolio shifted into bonds at Year 1 of retirement (0–100).")`
  - `bond_tent_bond_return_pct: float = Field(DEFAULT_BOND_TENT_BOND_RETURN_PCT, description="Expected nominal annual return (%) of non-TIPS bond sleeves (-10 to 20).")`
  - `bond_tent_tips_real_yield_pct: float = Field(DEFAULT_BOND_TENT_TIPS_REAL_YIELD_PCT, description="Real yield (%) above inflation for 'tips_ladder' (-5 to 15).")`
  - `bond_tent_bond_volatility_pct: float = Field(DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT, description="Annual return std. dev. (%) of the bond sleeve (0–30).")`
  - `bond_tent_state_tax_exempt: bool = Field(False, description="Exempt taxable-bucket bond interest from state income tax (used for 'custom'; presets enforce statutory treatment).")`
- `RetirementProjectionYear`:
  - `bond_tent_shift_pct: float = 0.0`
  - `expected_return_pct: float = 0.0`
  - `bond_interest_income: float = 0.0`
  - `bond_interest_state_tax_saved: float = 0.0`
- `RetirementSummary`:
  - `lifetime_bond_interest_state_tax_saved_real: float = 0.0`
- New model `BondTentComparisonOut(BaseModel)`:
  - `sleeve_type: str`
  - `state_tax_exempt: bool`
  - `inflation_linked: bool`
  - `effective_bond_return_pct: float`
  - `peak_year: int`
  - `ramp_start_year: int`
  - `ramp_end_year: int`
  - `peak_expected_return_pct: float`
  - `peak_volatility_pct: float`
  - `lifetime_state_tax_saved_real: float`
  - `without_bond_tent_summary: RetirementSummary`
  - `without_bond_tent_success_pct: Optional[float] = None`
  - `without_bond_tent_p10_end_real: Optional[float] = None`
  - `without_bond_tent_p50_end_real: Optional[float] = None`
  - `with_bond_tent_success_pct: Optional[float] = None`
  - `with_bond_tent_p10_end_real: Optional[float] = None`
  - `with_bond_tent_p50_end_real: Optional[float] = None`
  - `mc_success_delta_pct: Optional[float] = None`
  - `p10_end_delta_real: Optional[float] = None`
  - `p50_end_delta_real: Optional[float] = None`
  - `ending_balance_delta_real: float`
  - `after_tax_wealth_delta_real: float`
  - `lifetime_taxes_delta_real: float`
- `RetirementAssumptionsOut`:
  - `bond_tent_comparison: Optional[BondTentComparisonOut] = None`
- `_validate_retirement(assumptions)` (reject with HTTP `400`):
  - `assumptions.bond_tent_sleeve_type not in BOND_TENT_SLEEVE_TYPES` -> `f"bond_tent_sleeve_type must be one of {sorted(BOND_TENT_SLEEVE_TYPES)}"`
  - `not 0 <= assumptions.bond_tent_years_before <= 20` -> `"bond_tent_years_before must be 0–20"`
  - `not 0 <= assumptions.bond_tent_years_after <= 30` -> `"bond_tent_years_after must be 0–30"`
  - `not math.isfinite(assumptions.bond_tent_peak_shift_pct) or not 0.0 <= assumptions.bond_tent_peak_shift_pct <= 100.0` -> `"bond_tent_peak_shift_pct must be 0–100"`
  - `not math.isfinite(assumptions.bond_tent_bond_return_pct) or not -10.0 <= assumptions.bond_tent_bond_return_pct <= 20.0` -> `"bond_tent_bond_return_pct must be between -10 and 20"`
  - `not math.isfinite(assumptions.bond_tent_tips_real_yield_pct) or not -5.0 <= assumptions.bond_tent_tips_real_yield_pct <= 15.0` -> `"bond_tent_tips_real_yield_pct must be between -5 and 15"`
  - `not math.isfinite(assumptions.bond_tent_bond_volatility_pct) or not 0.0 <= assumptions.bond_tent_bond_volatility_pct <= 30.0` -> `"bond_tent_bond_volatility_pct must be 0–30"`
- `_PLAN_ASSUMPTION_FIELDS`:
  - Append `"bond_tent_enabled"`, `"bond_tent_sleeve_type"`, `"bond_tent_years_before"`, `"bond_tent_years_after"`, `"bond_tent_peak_shift_pct"`, `"bond_tent_bond_return_pct"`, `"bond_tent_tips_real_yield_pct"`, `"bond_tent_bond_volatility_pct"`, `"bond_tent_state_tax_exempt"`.

## UI changes

All Retirement tab changes are inside `<section id="tab-retirement">` in `frontend/index.html`, plus one row in `#tab-backup` (`renderPlanReport`).

### 1. Bond-tent form controls (`#retirement-form`)

Placed inside **Household**, directly below the `Expected annual return (%)` / `Return volatility (% std. dev., for the odds)` row (above `Inflation (%)`), styled identically to `.ret-ltc-group`:

- Container `.ret-bond-tent-group` (`margin-top: 0.85rem; padding-top: 0.75rem; border-top: 1px solid var(--border);`)
- Touch-friendly checkbox toggle `.ret-bond-tent-toggle` (`min-height: 44px`, `for="ret-bond-tent-enabled"`):
  - `<input type="checkbox" id="ret-bond-tent-enabled" onchange="updateBondTentInputs()">`
  - Label: `Use a bond tent around retirement`
- Parameter wrapper `#ret-bond-tent-fields-wrap` (toggles `.ret-bond-tent-fields-dim` with `opacity: 0.65` when unchecked):
  - Row 1 (`.form-row`) — Sleeve type & state-tax treatment:
    - `#ret-bond-tent-sleeve-type` (`<select onchange="onBondTentSleeveTypeChange()">`):
      - `treasury_ladder` (selected by default): `Short-term Treasury ladder (state-tax exempt)`
      - `tips_ladder`: `TIPS ladder (inflation-linked, state-tax exempt)`
      - `intermediate_bond`: `Intermediate / total bond fund`
      - `cd_money_market`: `CD ladder / money market`
      - `custom`: `Custom fixed-income sleeve`
    - `#ret-bond-tent-state-exempt-wrap` (`.ret-bond-tent-subtoggle`, `min-height: 44px`, `for="ret-bond-tent-state-exempt"`):
      - `<input type="checkbox" id="ret-bond-tent-state-exempt" checked disabled>`
      - Label: `State/local tax-exempt interest (taxable brokerage)`
  - Row 2 (`.form-row`) — Tent shape:
    - `#ret-bond-tent-peak-shift` (`min="0" max="100" step="1" value="40"`): `Peak shift toward bonds at retirement (%)`
    - `#ret-bond-tent-years-before` (`min="0" max="20" step="1" value="5"`): `Ramp-in years before retirement`
    - `#ret-bond-tent-years-after` (`min="0" max="30" step="1" value="10"`): `Glide-back years after retirement`
  - Row 3 (`.form-row`) — Sleeve return & volatility:
    - `#ret-bond-tent-bond-return-wrap` (visible for all sleeves except `tips_ladder`):
      - `#ret-bond-tent-bond-return` (`min="-10" max="20" step="0.1" value="4"`): `Bond sleeve expected return (%/yr)`
    - `#ret-bond-tent-tips-real-yield-wrap` (`style="display:none;"`, visible when `sleeve_type === 'tips_ladder'`):
      - `#ret-bond-tent-tips-real-yield` (`min="-5" max="15" step="0.1" value="2"`): `TIPS real yield above inflation (%/yr)`
    - `#ret-bond-tent-bond-vol` (`min="0" max="30" step="0.1" value="2"`): `Bond sleeve volatility (% std. dev.)`
- Preset auto-fill (`BOND_TENT_SLEEVE_PRESETS` in `onBondTentSleeveTypeChange()`):
  - `treasury_ladder`: `bond_return = 4.0`, `vol = 2.0`, `state_exempt = true` (checkbox disabled/locked)
  - `tips_ladder`: `tips_real_yield = 2.0`, `vol = 4.0`, `state_exempt = true` (checkbox disabled/locked)
  - `intermediate_bond`: `bond_return = 4.5`, `vol = 5.5`, `state_exempt = false` (checkbox disabled/locked)
  - `cd_money_market`: `bond_return = 3.8`, `vol = 1.0`, `state_exempt = false` (checkbox disabled/locked)
  - `custom`: keeps current numeric values and enables `#ret-bond-tent-state-exempt` so the user can toggle state-tax exemption freely.
- Dynamic helper text (`#ret-bond-tent-hint`, `.file-hint`): explains the tent shape plus the selected sleeve's exact behavior (state-tax exemption on taxable-brokerage interest while federal ordinary tax and NIIT still apply; for `tips_ladder`, displays live `plan inflation + real yield = nominal return`, updating when `#ret-inflation` or `#ret-bond-tent-tips-real-yield` changes).
- `loadRetirementTab`, `confirmScenarioAction` (promote), and `submitRetirement` all read/write all 9 `bond_tent_*` fields (`bond_tent_enabled` boolean, `bond_tent_sleeve_type` string, `bond_tent_years_before` / `bond_tent_years_after` integers, `bond_tent_peak_shift_pct` / `bond_tent_bond_return_pct` / `bond_tent_tips_real_yield_pct` / `bond_tent_bond_volatility_pct` floats, and `bond_tent_state_tax_exempt` boolean). When no plan exists yet, reset checkbox to unchecked, sleeve to `treasury_ladder`, state-exempt to checked & disabled, and inputs to `40 / 5 / 10 / 4 / 2 / 2`.

### 2. Comparison card: `🛡️ Bond tent: with vs. without` (`#ret-bond-tent-card`)

Placed directly after `#ret-compare-card` (`🔁 Roth conversions: with vs. without`) and directly before the `📈 Projection` card (`#retirement-line-chart`), hidden (`style="display:none;"`) whenever `!data.bond_tent_enabled || !data.bond_tent_comparison`:

- Verdict paragraph (`#ret-bond-tent-verdict`):
  - Reports the sleeve name, tax/inflation attributes, tent window, and peak blend:
    - Non-TIPS example: `Short-term Treasury ladder (state-tax exempt) · Tent window {ramp_start_year}–{ramp_end_year} (peak {peak_shift}% bonds in {peak_year}: {peak_expected_return_pct}% return, {peak_volatility_pct}% vol vs. {annual_return_pct}% / {return_volatility_pct}% baseline).`
    - TIPS example: `TIPS ladder (inflation-linked: {effective_bond_return_pct}% nominal at {inflation_pct}% inflation, state-tax exempt) · Tent window {ramp_start_year}–{ramp_end_year} (peak {peak_shift}% bonds in {peak_year}: {peak_expected_return_pct}% return, {peak_volatility_pct}% vol vs. {annual_return_pct}% / {return_volatility_pct}% baseline).`
  - When `mc_success_delta_pct != null`:
    - `> 0`: green `<strong style="color:var(--good);">Improves Monte Carlo odds by +{d.toFixed(1)} pp</strong> ({without}% → {with}%).`
    - `< 0`: red `<strong style="color:var(--bad);">Reduces Monte Carlo odds by {d.toFixed(1)} pp</strong> ({without}% → {with}%).`
    - `=== 0`: `Leaves Monte Carlo odds unchanged at {with}%.`
  - When `cmp.state_tax_exempt && cmp.lifetime_state_tax_saved_real > 0`: appends `Saves ${fmt0(cmp.lifetime_state_tax_saved_real)} in lifetime state income tax (today's $) on taxable-brokerage bond interest.`
- Comparison table (`.ret-compare-table` inside `<div style="overflow-x:auto;">`, tabular numerals, `#ret-bond-tent-tbody`):
  - Columns: `""`, `With bond tent`, `Without bond tent`, `Difference`
  - Rows:
    - `Chance of success (Monte Carlo)` — `${with.toFixed(1)}%` | `${without.toFixed(1)}%` | signed `+X.X pp` / `-X.X pp` (green when positive, red when negative; `—` when null or `0.0`)
    - `Bad markets ending wealth (10th pct)` — `fmt0(with_p10)` | `fmt0(without_p10)` | signed dollar diff (`fmt0`, ASCII `-`)
    - `Typical markets ending wealth (median)` — `fmt0(with_p50)` | `fmt0(without_p50)` | signed dollar diff
    - `Expected ending balance` — `fmt0(summary.balance_at_plan_end_real)` | `fmt0(without.balance_at_plan_end_real)` | signed dollar diff
    - `After-tax wealth at the end` — `fmt0(summary.after_tax_wealth_at_plan_end_real)` | `fmt0(without.after_tax_wealth_at_plan_end_real)` | signed dollar diff
    - `Lifetime taxes (today's $)` — `fmt0(summary.lifetime_taxes_real)` | `fmt0(without.lifetime_taxes_real)` | signed dollar diff (green when negative / lower taxes, red when positive)
    - When `cmp.state_tax_exempt`: `State tax saved (Treasuries/TIPS)` — `fmt0(cmp.lifetime_state_tax_saved_real)` | `$0` | signed `fmt0` (green when `> 0`)
    - `Money lasts` — `until {year}` or `through the plan` | `until {year}` or `through the plan` | `""`
- Compact glidepath chart (`#retirement-bond-tent-chart`, height `150`, inside `.chart-scroll-wrap`):
  - Plots `projection.slice(1)` `bond_tent_shift_pct` (`0–100%`) as a filled teal line (`#5ac8fa`) showing the triangular ramp-in, peak, and glide-back shape, with hover tooltips showing year, living ages, `Bond shift: X%`, and `Expected return: Y%`. Destroyed via `destroyChart('retirement-bond-tent-chart')` when hidden.

### 3. Headline KPI, Projection chart, Year-by-year table, and Plan Report

- **Headline `Chance of success` subtext (`#ret-success-sub`)**: when `data.bond_tent_enabled && data.bond_tent_comparison && data.bond_tent_comparison.mc_success_delta_pct != null`, append ` · Bond tent ${delta >= 0 ? '+' : ''}${delta.toFixed(1)} pp`.
- **Projection chart (`#retirement-line-chart`)**:
  - Add a lightweight Chart.js plugin `retBondTentBandPlugin` that shades the active tent window (`firstIdx` to `lastIdx` where `bond_tent_shift_pct > 0`, extended one index on each side when present to span `ramp_start_year..ramp_end_year`) in subtle translucent teal (`rgba(90, 200, 250, 0.10)`).
  - Add a teal vertical marker at `peak_year` labeled `Bond tent peak (${data.bond_tent_peak_shift_pct}%)` when `peak_year` is within the projected years.
  - Append a sentence to `#ret-chart-note` noting the shaded bond-tent window (`Shaded band: bond tent (${ramp_start_year}–${ramp_end_year}, peaking at ${peak_shift}% bonds in ${peak_year}).`).
- **Year-by-year detail table (`renderRetirementYearTable`)**:
  - For any row with `p.bond_tent_shift_pct > 0`, append `<span style="color:#5ac8fa;">Bond tent ${p.bond_tent_shift_pct}% (${p.expected_return_pct}% ret)</span>` in the `Notes` cell without adding `.flagged` red row highlighting.
- **Plan Report (`#tab-backup`, `renderPlanReport`)**:
  - Add a `Bond tent` row to `assumptionRows`:
    - `'Off'` when disabled;
    - When `a.bond_tent_sleeve_type === 'tips_ladder'`: `'On — TIPS ladder (peak ${reportPct(a.bond_tent_peak_shift_pct, 0)} bonds, ${a.bond_tent_years_before}y before / ${a.bond_tent_years_after}y after; +${reportPct(a.bond_tent_tips_real_yield_pct, 1)} real yield above inflation, ${reportPct(a.bond_tent_bond_volatility_pct, 1)} vol, state-tax exempt)'`;
    - Otherwise: `'On — ${sleeveLabel} (peak ${reportPct(a.bond_tent_peak_shift_pct, 0)} bonds, ${a.bond_tent_years_before}y before / ${a.bond_tent_years_after}y after; ${reportPct(a.bond_tent_bond_return_pct, 1)} return, ${reportPct(a.bond_tent_bond_volatility_pct, 1)} vol, ${a.bond_tent_state_tax_exempt ? "state-tax exempt" : "state-taxable"})'`.

## Planner's choices the owner can change

1. **Dedicated `bond_tent_tips_real_yield_pct` field (additive `year_infl + real_yield`) vs. overloading `bond_tent_bond_return_pct` or Fisher compounding**: Keeping `bond_tent_tips_real_yield_pct` (`2.0%` default) separate from `bond_tent_bond_return_pct` (`4.0%` nominal default) prevents a caller or user switching to `tips_ladder` from accidentally applying a `4.0%` real yield (`6.5%` nominal), and additive `year_infl + tips_real_yield_pct` keeps effective nominal rates exact and transparent (`2.5% + 2.0% = 4.5%`, `5.5% + 2.0% = 7.5%`). Switching to Fisher multiplicative compounding `((1 + infl)(1 + real) - 1)` would add ~5 bps at typical inflation (`4.55%` vs `4.50%`).
2. **State-tax-exempt flag authoritative for presets, editable only on `custom`**: Named presets enforce statutory U.S. tax treatment (`treasury_ladder` and `tips_ladder` are always state-tax exempt; `intermediate_bond` and `cd_money_market` are always state-taxable) so saving a preset via API or UI can never leave a mismatched tax flag, while `custom` exposes `bond_tent_state_tax_exempt` (default `false`) for hybrid funds or Treasury-only ETFs. Making the checkbox editable on all presets would allow overriding statutory rules (e.g. a partially-Treasury intermediate bond fund) at the risk of stale flags when switching presets.
3. **Taxable-bucket ordinary interest modeled as 100% of the bond sleeve's positive effective return (`taxable * w * max(0, eff_bond_ret)`)**: Treats the taxable brokerage's bond-tent slice as distributing ordinary interest (including TIPS annual inflation accrual / "phantom income") while reducing qualified equity dividends to `(1 - w) * taxable_dividend_yield_pct`, paid out and reinvested net of tax just like Spec 006's dividends. An alternative separate `bond_tent_interest_yield_pct` input would allow modeling capital-gain-heavy zero-coupon or long-duration bond funds at the cost of extra form clutter for a short-term ladder strategy.
4. **Default sleeve (`treasury_ladder`: `4.0%` nominal, `2.0%` volatility, state-tax exempt) and preset auto-fill defaults**: Tailors the out-of-the-box default to the owner's short-term U.S. Treasury ladder strategy (`2.0%` vol vs. `5.5%` for `intermediate_bond`, `4.0%` for `tips_ladder`, `1.0%` for `cd_money_market`). Changing preset defaults alters only initial pre-filled values when toggling on or switching sleeve presets.
5. **Portfolio blend model — shift % into an independent bond sleeve ($\rho = 0$) vs. back-solving an explicit stock/bond split**: Parameterizes the tent as shifting `0–100%` (default `40%`) of the household's baseline portfolio into an uncorrelated bond sleeve so the user's existing `Expected annual return (%)` and `Return volatility (%)` stay authoritative outside the tent and cannot divide by zero or produce negative implied stock returns.
6. **Default bond-tent shape (`5` years before, `10` years after, `40%` peak shift)**: Mirrors the classic Kitces & Pfau rising-equity glidepath (faster pre-retirement buildup into bonds, slower 10-year post-retirement glide back into equities). Setting `0` years before models a pure retirement-day rising-equity glidepath.
7. **Peak anchor — Year 1 of household retirement (`max(birth_year + retirement_age) + 1`) vs. first person's retirement year**: Centers the peak on the first calendar year in which **everyone** in the household is retired (when portfolio drawdown actually starts in `compute_projection`, matching `Stress Tests` and the `Solver`), so sequence-of-returns protection peaks right as withdrawals begin, and an already-retired household starts naturally on the glide-back slope.
8. **Stress Tests (`Year-1 Retirement Crash` and `Lost Decade`) — literal portfolio shock vs. equity-sleeve-only blended shock**: When the bond tent is on, unshocked years in Stress Tests use the bond-tent schedule (including inflation-linked TIPS in `High Inflation`) while the shocked year(s) in `Year-1 Crash` and `Lost Decade` keep Spec 025's literal `-35%` and `2%` portfolio return overrides so their descriptions remain literally accurate.
9. **Base Plan setting only vs. adding a bond-tent lever to custom Scenarios (`#2`)**: Keeps the bond tent as a Base Plan household assumption with its own dedicated `with vs. without` comparison card, rather than expanding the `retirement_scenarios` table and scenario editor; scenarios inherit the Base Plan tent centered on each scenario's retirement ages and inflation rate.

## Risks for the reviewer

- **Stale `bond_tent_state_tax_exempt` flag when switching presets via API**: Because `bond_tent_state_tax_exempt` defaults to `False` in `RetirementAssumptionsIn` (for `custom`) and `1` in SQLite (for default `treasury_ladder`), failing to normalize via `_bond_tent_is_state_tax_exempt(sleeve_type, custom_exempt)` in `create_retirement`, `promote_retirement_scenario`, `_prepare_retirement_projection_inputs`, and `compute_projection` would silently charge state tax on Treasuries/TIPS or exempt CDs when callers omit the boolean.
- **Double-taxing or losing cost basis on taxable bond interest**: Carving `bond_interest_income` out of `taxable` without subtracting it from `gap` (or failing to reinvest `surplus` into both `taxable` and `basis` at Step 4) would double-count the bond interest return or misstate unrealized gains. Verify Criterion 2's zero-tax balance stays exact (`189182.11` / delta `-11609.91`) and Criterion 4's NIIT + federal + state math matches to the cent.
- **Omitting `bond_interest_income` from federal MAGI / NII or exempting it from federal tax**: U.S. Treasury and TIPS interest is exempt ONLY from **state/local** income tax — it MUST still enter `base_non_event_income` (federal brackets, Roth conversion room, MAGI/IRMAA/senior bonus phaseout) and `nii` (3.8% NIIT). Verify Criterion 4 Part B (`niit_tax == 2280.0` for both `treasury_ladder` and `cd_money_market`, with exactly `$4,800.00` state-tax difference).
- **Forgetting `annual_inflations` or scenario `inflation_pct` in TIPS `bond_tent_schedule`**: If `_mc_schedule_for_kwargs` or `compute_projection` reads only the Base Plan's static `inflation_pct` instead of `annual_inflations` / scenario `inflation_pct`, TIPS will fail to step up during `High Inflation` Stress Tests (`5.5%` for 10y) and `Pessimistic`/`Optimistic` Scenarios, breaking Criterion 5 and Criterion 9.
- **Breaking Common Random Numbers or existing Monte Carlo baselines**: Calling `rng.gauss(mu_j, sig_j)` once per year from `random.Random(MONTE_CARLO_SEED)` (and returning `(None, None)` when `bond_tent_enabled=False`) guarantees bit-for-bit parity when off and zero-noise Common Random Numbers when on.
- **Injecting randomness into `0%` volatility plans**: `sigma` must be `0.0` whenever `base_volatility_pct == 0.0` so `math.hypot` never introduces `w * bond_vol` into deterministic tests.
- **Stale tent peak year in the Earliest Retirement solver**: `_solve_earliest_and_current_cached` must re-scale cached standard-normal draws `z_paths` by each candidate's `(mus, sigs)` (computed for that candidate's `people`) rather than reusing the Base Plan's fixed `peak_year`.
- **Legacy DB backup restore**: Keeping all 9 columns out of `_REQUIRED_RESTORE_SCHEMA` and relying on `_migrate_retirement_bond_tent_columns(conn)` inside `init_db(seed_users=False)` ensures seamless migration on restore and live startup.
