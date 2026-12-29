# 004: Optional bond-tent setting for the projection

Issue: #4 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

The Retirement tab gains an optional **Bond Tent** setting (off by default) that gradually shifts a configurable share of the portfolio from the household's baseline return/volatility into a lower-volatility bond sleeve in the years leading up to household retirement, peaks in Year 1 of retirement, and glides back linearly to the baseline portfolio afterward. When enabled, the projection, Monte Carlo simulation, Safe Spending & Earliest Retirement solver, Stress Tests, and Scenario Comparison all reflect the time-varying return and volatility schedule, and a dedicated **Bond tent: with vs. without** comparison card (plus a glidepath mini-chart and projection band) shows the exact effect on Monte Carlo chance of success, bad-market (10th-percentile) ending wealth, median ending wealth, and expected ending balance.

## Non-goals

- No holding-level rebalancing recommendations, asset-location optimization, or automatic reading of bond share from the Investments / Portfolio Analysis tab (`#3`); the bond tent shifts a configurable share of the retirement projection's baseline portfolio into a modeled bond sleeve (`bond_tent_bond_return_pct` and `bond_tent_bond_volatility_pct`).
- No per-tax-bucket (pre-tax vs. Roth vs. taxable) return split; in each projected year the blended portfolio return applies uniformly across all buckets, matching the existing `compute_projection` architecture.
- No tax cost or capital-gains realization modeled for rebalancing into or out of bonds (assuming rebalancing happens inside tax-advantaged accounts or via cash flows/contributions).
- No changes to the `retirement_scenarios` table schema (`#2`) or to the `scripts/seed_demo_db.py` seed script; scenarios inherit the Base Plan's bond-tent configuration (centering the tent on each scenario's retirement ages) and default demo data keeps `bond_tent_enabled = false`.
- No changes to `_REQUIRED_RESTORE_SCHEMA`, Plan Coach rules (`#22`), or the Home Overview layout (`GET /api/home` automatically reflects the active bond tent via `_saved_retirement(..., comparisons=False)` without running the extra with-vs-without comparison).
- No external network fetches or browser test tooling.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`), which is the year of `projection[0]`. Projection row `i` (`i >= 1`) is calendar year `Y + i`. "API and data changes" specifies every database column, default, validation rule, formula, and response field. "Test setup" shows how to build the plans below through the HTTP API.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated request (session cookies cleared), **when** `GET /api/retirement` is called, **then** it returns `401`. **Given** a signed-in session saving a plan via `POST /api/retirement` that omits all `bond_tent_*` fields, **when** read back from the `POST` response, `GET /api/retirement`, and `GET /api/report/plan`, **then**:
   - `bond_tent_enabled == false`, `bond_tent_years_before == 5`, `bond_tent_years_after == 10`, `bond_tent_peak_shift_pct == 40.0`, `bond_tent_bond_return_pct == 4.0`, and `bond_tent_bond_volatility_pct == 5.0`;
   - `bond_tent_comparison` is `null`;
   - every `projection` row has `bond_tent_shift_pct == 0.0`, row `0` has `expected_return_pct == 0.0`, and every row `i >= 1` has `expected_return_pct == round(annual_return_pct, 2)`;
   - `GET /api/report/plan` returns all 6 `bond_tent_*` fields under `retirement.assumptions`.
   **When** invalid bond-tent parameters are posted to `POST /api/retirement` (`bond_tent_years_before` `-1` or `21`; `bond_tent_years_after` `-1` or `31`; `bond_tent_peak_shift_pct` `-0.1` or `100.1`; `bond_tent_bond_return_pct` `-10.1` or `20.1`; `bond_tent_bond_volatility_pct` `-0.1` or `30.1`), **then** each returns `400`.
2. **Given** a deterministic single-person plan (`Shaka`, `birth_year: Y - 58`, `retirement_age: 60`, `life_expectancy: 65`, `$100,000` taxable brokerage with `taxable_cost_basis_pct: 100.0`, `annual_return_pct: 10.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `healthcare_inflation_pct: 0.0`, `taxable_dividend_yield_pct: 0.0`, `return_volatility_pct: 0.0`, `retirement_spending_monthly: 0.0`), **when** saved with `bond_tent_enabled: true`, `bond_tent_years_before: 2`, `bond_tent_years_after: 2`, `bond_tent_peak_shift_pct: 50.0`, `bond_tent_bond_return_pct: 4.0`, and `bond_tent_bond_volatility_pct: 5.0`, **then**:
   - `bond_tent_comparison` is non-null with `peak_year == Y + 3`, `ramp_start_year == Y + 1`, `ramp_end_year == Y + 5`, `peak_expected_return_pct == 7.0`, `peak_volatility_pct == 0.0`, `with_bond_tent_success_pct == 100.0`, `without_bond_tent_success_pct == 100.0`, `mc_success_delta_pct == 0.0`, `ending_balance_delta_real == -11609.91`, and `after_tax_wealth_delta_real == -11609.91` (all dollar values within `$0.02`);
   - `projection` rows `1..7` have exact `bond_tent_shift_pct` `[0.0, 25.0, 50.0, 25.0, 0.0, 0.0, 0.0]` and `expected_return_pct` `[10.0, 8.5, 7.0, 8.5, 10.0, 10.0, 10.0]`;
   - `projection` row balances (`balance_real`, within `$0.02`) are: row `1` (`Y+1`): `110471.31`, row `2` (`Y+2`): `120235.97`, row `3` (`Y+3`, peak): `128927.83`, row `4` (`Y+4`): `140323.88`, row `5` (`Y+5`): `155017.63`, row `6` (`Y+6`): `171250.0`, row `7` (`Y+7`): `189182.11`;
   - `bond_tent_comparison.without_bond_tent_summary.balance_at_plan_end_real == 200792.02` (within `$0.02`), and re-saving the same plan with `bond_tent_enabled: false` reproduces `200792.02` identically.
3. **Given** the same `$100,000` deterministic setup (zero inflation/taxes/dividends/volatility/spending, `annual_return_pct: 10.0`, `bond_tent_bond_return_pct: 4.0`, `bond_tent_peak_shift_pct: 40.0`), **when** tested on three timing edge cases:
   - **Pure rising-equity glidepath** (`birth_year: Y - 58`, `retirement_age: 60`, `life_expectancy: 66`, `bond_tent_years_before: 0`, `bond_tent_years_after: 4`): `peak_year == Y + 3`, `ramp_start_year == Y + 3`, `ramp_end_year == Y + 7`, and rows `1..8` report `bond_tent_shift_pct == [0.0, 0.0, 40.0, 30.0, 20.0, 10.0, 0.0, 0.0]`;
   - **Already-retired person** (`birth_year: Y - 65`, `retirement_age: 62`, `life_expectancy: 69`, `bond_tent_years_before: 5`, `bond_tent_years_after: 5`): `peak_year == Y - 2`, and rows `1..4` (`Y+1..Y+4`, `d = +3..+6`) start partway down the glide-back slope with `bond_tent_shift_pct == [16.0, 8.0, 0.0, 0.0]` (never rebuilding a tent retroactively);
   - **Staggered two-person household** (`Shaka` born `Y - 50`, `retirement_age: 58`, `life_expectancy: 65`; `Candy` born `Y - 47`, `retirement_age: 56`, `life_expectancy: 65`; `bond_tent_years_before: 2`, `bond_tent_years_after: 2`): `peak_year == Y + 10` (Year 1 when both are retired), `ramp_start_year == Y + 8`, `ramp_end_year == Y + 12`, and `projection` peaks at row `10` (`Y + 10`) with `bond_tent_shift_pct == 40.0`.
   - **Zero-spending / accumulation-only plan** (`retirement_spending_monthly: null` with `bond_tent_enabled: true`): `monte_carlo` is `null`, `bond_tent_comparison` is non-null with `with_bond_tent_success_pct == null`, `without_bond_tent_success_pct == null`, `mc_success_delta_pct == null`, `p10_end_delta_real == null`, `p50_end_delta_real == null`, and a non-zero `ending_balance_delta_real`.
4. **Given** a year-independent stochastic single-person plan (`Shaka`, `birth_year: Y - 57`, `retirement_age: 60`, `life_expectancy: 90`, `$1,000,000` taxable brokerage with `taxable_cost_basis_pct: 100.0`, `annual_return_pct: 6.0`, `return_volatility_pct: 15.0`, `inflation_pct: 2.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `healthcare_inflation_pct: 0.0`, `taxable_dividend_yield_pct: 0.0`), **when** saved with `retirement_spending_monthly: 2800.0` and `bond_tent_enabled: true` (`bond_tent_years_before: 3`, `bond_tent_years_after: 10`, `bond_tent_peak_shift_pct: 40.0`, `bond_tent_bond_return_pct: 4.0`, `bond_tent_bond_volatility_pct: 5.0`), **then**:
   - calling `GET /api/retirement` twice returns identical deterministic Monte Carlo results;
   - `bond_tent_comparison.peak_expected_return_pct == 5.2` and `bond_tent_comparison.peak_volatility_pct == 9.22` (`round(hypot(0.6 * 15.0, 0.4 * 5.0), 2)`);
   - `bond_tent_comparison.without_bond_tent_success_pct == 88.9`, `bond_tent_comparison.with_bond_tent_success_pct == 91.7`, `monte_carlo.success_pct == 91.7`, and `bond_tent_comparison.mc_success_delta_pct == 2.8` (all MC % within `0.1` pp);
   - `bond_tent_comparison.without_bond_tent_p10_end_real == 0.0`, `bond_tent_comparison.with_bond_tent_p10_end_real == 58195.3`, and `bond_tent_comparison.p10_end_delta_real == 58195.3` (within `$0.05`) while deterministic expected ending wealth decreases (`ending_balance_delta_real == -171424.26` within `$0.05`);
   - re-saving the exact same plan with `bond_tent_enabled: false` gives `monte_carlo.success_pct == 88.9` and `summary.balance_at_plan_end_real == 1759448.94` (exact match to `without_bond_tent_*`);
   - **when** re-saved with higher spending `retirement_spending_monthly: 4500.0` and `bond_tent_enabled: true` (same tent parameters), `bond_tent_comparison.without_bond_tent_success_pct == 59.7`, `bond_tent_comparison.with_bond_tent_success_pct == 57.8`, and `bond_tent_comparison.mc_success_delta_pct == -1.9` (honestly surfacing the negative trade-off on an underfunded plan).
5. **Given** the stochastic plan from criterion 4 (`retirement_spending_monthly: 2800.0`, `bond_tent_enabled: true`), **when** cross-endpoint retirement APIs are called, **then**:
   - `GET /api/retirement/scenarios` returns `preset_average` matching `GET /api/retirement` identically (`ending_balance_real == ret.summary.balance_at_plan_end_real`, `mc_success_pct == ret.monte_carlo.success_pct`, `lifetime_taxes_real == ret.summary.lifetime_taxes_real`, `depletion_year == ret.summary.depletion_year`);
   - `GET /api/retirement/stress-tests` returns `base` matching `GET /api/retirement` identically (`ending_balance_real == ret.summary.balance_at_plan_end_real`, `mc_success_pct == ret.monte_carlo.success_pct`, `depletion_year == ret.summary.depletion_year`);
   - `GET /api/retirement/solver?target_success_pct=90` returns `current_plan.base_success_pct == ret.monte_carlo.success_pct` (`91.7`) and `current_plan.ending_balance_real == ret.summary.balance_at_plan_end_real`;
   - creating a custom scenario via `POST /api/retirement/scenarios` that changes `retirement_age` to `61` and promoting it via `POST /api/retirement/scenarios/{id}/promote` preserves all 6 `bond_tent_*` Base Plan settings unchanged (`bond_tent_enabled == true`, `bond_tent_years_before == 3`, `bond_tent_years_after == 10`, `bond_tent_peak_shift_pct == 40.0`, `bond_tent_bond_return_pct == 4.0`, `bond_tent_bond_volatility_pct == 5.0`) and shifts `bond_tent_comparison.peak_year` forward by `1` year.
6. **Given** a database with a saved plan having `bond_tent_enabled: true` (`bond_tent_peak_shift_pct: 35.0`, `bond_tent_years_before: 4`, `bond_tent_years_after: 8`), **when** backed up via `GET /api/backup` and restored via `POST /api/restore`, **then** all 6 `bond_tent_*` values survive the round-trip identically. **Given** an older SQLite backup whose `retirement_assumptions` table lacks all 6 `bond_tent_*` columns, **when** restored via `POST /api/restore`, **then** restore returns `200`, `init_db(seed_users=False)` adds the 6 columns non-destructively via `_migrate_retirement_bond_tent_columns`, and `GET /api/retirement` succeeds (`200`) with `bond_tent_enabled == false` and default bond-tent parameters.
7. **Given** a database seeded by `scripts/seed_demo_db.py`, **when** `GET /api/retirement` is called immediately after seeding, **then** `bond_tent_enabled == false` and `bond_tent_comparison == null`. **When** the demo plan is updated via `POST /api/retirement` with `bond_tent_enabled: true` (keeping default `5 / 10 / 40.0 / 4.0 / 5.0` and default `$9,000/mo` spending), **then** when `Y == 2026` (within `$0.05` / `0.1` pp):
   - `bond_tent_comparison.peak_year == 2036`, `ramp_start_year == 2031`, `ramp_end_year == 2046`, `peak_expected_return_pct == 5.2`, `peak_volatility_pct == 8.63`;
   - `without_bond_tent_success_pct == 53.6`, `with_bond_tent_success_pct == 51.4`, `mc_success_delta_pct == -2.2`, `ending_balance_delta_real == -325290.03`.
   **When** demo spending is updated to `$6,500/mo` with the same default bond tent enabled, **then** when `Y == 2026` (within `$0.05` / `0.1` pp):
   - `without_bond_tent_success_pct == 89.3`, `with_bond_tent_success_pct == 91.4`, `mc_success_delta_pct == 2.1`, `without_bond_tent_p10_end_real == 0.0`, `with_bond_tent_p10_end_real == 64239.78`, `p10_end_delta_real == 64239.78`, and `ending_balance_delta_real == -339451.52`.

### Document, stylesheet & script contract (stage 3 tests via `GET /`)

8. **Given** `GET /` returns `200` HTML, **when** `#tab-retirement`, inline `<style>`, and inline `<script>` are inspected, **then**:
   - `#retirement-form` contains `.ret-bond-tent-group` with `#ret-bond-tent-enabled` (`type="checkbox"`, unchecked by default), `#ret-bond-tent-fields-wrap`, `#ret-bond-tent-peak-shift` (`min="0"`, `max="100"`, `value="40"`), `#ret-bond-tent-years-before` (`min="0"`, `max="20"`, `value="5"`), `#ret-bond-tent-years-after` (`min="0"`, `max="30"`, `value="10"`), `#ret-bond-tent-bond-return` (`min="-10"`, `max="20"`, `value="4"`), and `#ret-bond-tent-bond-vol` (`min="0"`, `max="30"`, `value="5"`);
   - Inside `<section id="tab-retirement">`, `#ret-bond-tent-card` (`style="display:none;"`) appears directly after `#ret-compare-card` and before the `📈 Projection` card (`#retirement-line-chart`), and contains `#ret-bond-tent-verdict`, `#ret-bond-tent-tbody`, and `#retirement-bond-tent-chart` inside `.chart-scroll-wrap`;
   - `submitRetirement` sends all 6 `bond_tent_*` fields, `loadRetirementTab` and scenario promotion populate them, `renderBondTentComparison` formats dollar amounts via `fmt0` / `fmtShort` (ASCII `-` before `$`, never Unicode minus `−$`) with `tabular-nums`, `renderRetirementYearTable` annotates active bond-tent years without red `.flagged` highlighting, `renderPlanReport` displays a `Bond tent` row, and zero external `<script>`, `<link>`, or `<img>` URLs are added.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8104`, signed in as `shaka` / `demo`, in a `1280 × 800` window unless a criterion says otherwise. Years and dollar amounts shown below are for `Y = 2026`.

9. **Given** the user has signed in on the demo database and opened the Retirement tab, **when** they inspect the Household section of `#retirement-form`, **then** `Use a bond tent around retirement` (`#ret-bond-tent-enabled`) is unchecked, its 5 inputs are dimmed and pre-filled with defaults (`40`, `5`, `10`, `4`, `5`), and `#ret-bond-tent-card` is hidden.
10. **Given** the Retirement tab on the demo database, **when** the user checks `Use a bond tent around retirement` (`#ret-bond-tent-enabled`), sets `Retirement spending per month (today's $)` to `6500`, and clicks `Save & Project`, **then**:
    - `#ret-bond-tent-fields-wrap` is undimmed and the checked state + defaults persist across a full page reload;
    - the headline `Chance of success` KPI shows `91%` with `Bond tent +2.1 pp` in `#ret-success-sub`;
    - `#ret-bond-tent-card` (`🛡️ Bond tent: with vs. without`) appears with a green positive verdict (`Improves Monte Carlo odds by +2.1 pp`, tent window `2031–2046`, peak `40%` bonds in `2036`: `5.2%` return, `8.6%` vol), comparison table showing `Chance of success (Monte Carlo)` (`91.4%` vs `89.3%`, `+2.1 pp`), `Bad markets ending wealth (10th pct)` (`$64,240` vs `$0`, `+$64,240`), `Typical markets ending wealth (median)` (`$2,587,230` vs `$2,768,089`), and `Expected ending balance` (`$3,005,713` vs `$3,345,164`), plus `#retirement-bond-tent-chart` plotting the triangular bond-shift glidepath peaking at `40%` in `2036`;
    - `#retirement-line-chart` shades the `2031–2046` bond tent window and displays a `Bond tent peak (40%)` marker at `2036`, and expanding `Year-by-year detail` shows teal `Bond tent ...% (...% ret)` notes on `2032–2045` without red row highlighting.
11. **Given** the Retirement tab on the demo database with the bond tent enabled as in criterion 10, **when** the user sets `Retirement spending per month` back to `9000` and clicks `Save & Project`, **then** `#ret-bond-tent-card` updates to show the negative trade-off (`Reduces Monte Carlo odds by -2.2 pp`, `51.4%` vs `53.6%`). **When** the user opens **Data & Settings → Plan Report** (`#plan-report-card`), **then** the assumptions table displays `Bond tent` with `On (peak 40% bonds, 5y before / 10y after; bonds 4.0% return, 5.0% vol)`. **When** the user returns to Retirement, unchecks `Use a bond tent around retirement`, and clicks `Save & Project`, **then** `#ret-bond-tent-card` disappears, `#ret-success` returns to `54%` (`53.6%`), and the bond tent shading and marker disappear from `#retirement-line-chart`.
12. **Given** the demo database (with bond tent enabled at `$6,500/mo`) in a `390 × 844` mobile viewport, **when** the Retirement tab is open, **then** `#ret-bond-tent-enabled` and all 5 bond-tent inputs meet `#8`'s `>= 44px` touch target and `16px` input font rules, wrap cleanly with no horizontal page overflow (`scrollWidth <= clientWidth`), and `#ret-bond-tent-card`'s table and `#retirement-bond-tent-chart` stay cleanly contained inside their scroll wrappers.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client` (a signed-in FastAPI `TestClient` on a fresh temporary database) and `db_conn` (a `sqlite3` connection to that same database). Test through the HTTP API with `client`; do not import from `backend.main` at module level.
- Compute `Y = datetime.now(timezone.utc).year`.
- Create an account with balance via `POST /api/accounts` and `POST /api/networth` (month `f"{Y}-11"`):
  - `acct = client.post("/api/accounts", json={"name": "Brokerage", "type": "investment", "tax_treatment": "taxable", "owner": "Shaka"}).json()`
  - `client.post("/api/networth", json={"month": f"{Y}-11", "account_id": acct["id"], "balance": 100000.0})`
- Save a retirement plan via `POST /api/retirement` passing household assumptions (`annual_return_pct`, `return_volatility_pct`, `inflation_pct`, `healthcare_inflation_pct`, `state_tax_rate_pct`, `capital_gains_tax_rate_pct`, `taxable_cost_basis_pct`, `taxable_dividend_yield_pct`, `retirement_spending_monthly`, optional `bond_tent_enabled`, `bond_tent_years_before`, `bond_tent_years_after`, `bond_tent_peak_shift_pct`, `bond_tent_bond_return_pct`, `bond_tent_bond_volatility_pct`) and `people`.
- For criterion 1's `401` check, call `client.cookies.clear()` in a dedicated test function so later tests keep their authenticated session.
- For criterion 6's legacy backup restore test, take a backup via `GET /api/backup`, rebuild `retirement_assumptions` in a temp copy of the SQLite bytes without the 6 `bond_tent_*` columns (using Python `sqlite3`), and restore that copy via `POST /api/restore` with `pin="test-pin-1234"`.
- For criterion 7, import `from scripts.seed_demo_db import seed` inside the test function and call `seed(client)`.
- For criterion 8, inspect `client.get("/").text` (HTML, inline `<style>`, and inline `<script>`).

## API and data changes

### Database schema and migration (`backend/database.py`)

1. Add 6 columns to `SCHEMA` on `retirement_assumptions`:
   - `bond_tent_enabled INTEGER NOT NULL DEFAULT 0`
   - `bond_tent_years_before INTEGER NOT NULL DEFAULT 5`
   - `bond_tent_years_after INTEGER NOT NULL DEFAULT 10`
   - `bond_tent_peak_shift_pct REAL NOT NULL DEFAULT 40.0`
   - `bond_tent_bond_return_pct REAL NOT NULL DEFAULT 4.0`
   - `bond_tent_bond_volatility_pct REAL NOT NULL DEFAULT 5.0`
2. Add an idempotent PRAGMA-checked migration `_migrate_retirement_bond_tent_columns(conn)` called from `init_db()` immediately after `_migrate_retirement_rental_columns(conn)`:
   - Checks `PRAGMA table_info(retirement_assumptions)` before each `ALTER TABLE`.
   - Adds each missing column with its exact default above.
   - Do **not** add these columns to `_REQUIRED_RESTORE_SCHEMA`; older SQLite backups migrate automatically on restore via `init_db(seed_users=False)`.
   - Stage 4 adds a unit test in `tests/test_retirement_drawdown.py` verifying `_migrate_retirement_bond_tent_columns` on an older database missing all 6 columns.

### Bond-tent math & schedule helper (`backend/main.py`)

Add module defaults:

```python
DEFAULT_BOND_TENT_YEARS_BEFORE = 5
DEFAULT_BOND_TENT_YEARS_AFTER = 10
DEFAULT_BOND_TENT_PEAK_SHIFT_PCT = 40.0
DEFAULT_BOND_TENT_BOND_RETURN_PCT = 4.0
DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT = 5.0
```

Add pure helper functions:

- `bond_tent_peak_year(people: list[dict]) -> int`:
  - Returns `max(p["birth_year"] + p["retirement_age"] for p in people) + 1` (Year 1 of household retirement — the first calendar year in which every person in the plan is retired, matching `compute_projection`'s `retired_year` and the Solver's `current_hh_ret_year + 1`).
- `bond_tent_schedule(people: list[dict], this_year: int, years: int, *, enabled: bool, years_before: int, years_after: int, peak_shift_pct: float, base_return_pct: float, base_volatility_pct: float, bond_return_pct: float, bond_volatility_pct: float) -> tuple[int, list[float], list[float], list[float]]`:
  - Computes `peak_year = bond_tent_peak_year(people)`.
  - For each projected year `i` in `1..years` (`year = this_year + i`):
    - If `not enabled`: `shift_pct = 0.0`, `mu = base_return_pct`, `sigma = base_volatility_pct`.
    - Else let `d = year - peak_year`:
      - If `d == 0`: `frac = 1.0`.
      - Else if `d < 0`: `frac = 0.0` if `(years_before <= 0 or d <= -years_before)` else `(years_before + d) / years_before`.
      - Else (`d > 0`): `frac = 0.0` if `(years_after <= 0 or d >= years_after)` else `(years_after - d) / years_after`.
      - `w = frac * (peak_shift_pct / 100.0)`
      - `shift_pct = round(w * 100.0, 2)`
      - `mu = (1.0 - w) * base_return_pct + w * bond_return_pct`
      - `sigma = 0.0 if base_volatility_pct == 0.0 else math.hypot((1.0 - w) * base_volatility_pct, w * bond_volatility_pct)` (independent baseline & bond sleeves, $\rho = 0$, while keeping `0%` baseline volatility strictly deterministic).
  - Returns `(peak_year, shifts_pct, annual_means, annual_volatilities)` (each list of length `years`).

### Projection, Monte Carlo, Solver, Stress Tests, and Scenarios (`backend/main.py`)

1. **`compute_projection`** — add optional backward-compatible keyword arguments:
   - `bond_tent_enabled: bool = False`
   - `bond_tent_years_before: int = DEFAULT_BOND_TENT_YEARS_BEFORE`
   - `bond_tent_years_after: int = DEFAULT_BOND_TENT_YEARS_AFTER`
   - `bond_tent_peak_shift_pct: float = DEFAULT_BOND_TENT_PEAK_SHIFT_PCT`
   - `bond_tent_bond_return_pct: float = DEFAULT_BOND_TENT_BOND_RETURN_PCT`
   - When `bond_tent_enabled` is `True`, compute `(_, shifts_pct, tent_means, _) = bond_tent_schedule(...)` (with `base_volatility_pct=0.0`, `bond_volatility_pct=0.0`).
   - If `annual_returns is None`: `returns = tent_means if bond_tent_enabled else [annual_return_pct] * years`.
   - If `annual_returns is not None` (Monte Carlo or Stress Tests): keep `returns = annual_returns` unchanged.
   - On row `0`: `bond_tent_shift_pct = 0.0`, `expected_return_pct = 0.0`.
   - On rows `i = 1..years` (when `not mc_only`): populate `bond_tent_shift_pct = shifts_pct[i - 1] if bond_tent_enabled else 0.0` and `expected_return_pct = round(returns[i - 1], 2)`.
   - Never add extra strings to `flags` for the bond tent (keeping `flags` reserved for warnings/events).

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
   - Otherwise calls `bond_tent_schedule(...)` and returns `(tuple(mus), tuple(sigs))`.

4. **`_prepare_retirement_projection_inputs` and `_build_retirement_out`**:
   - Coerce `household["bond_tent_enabled"] = bool(household["bond_tent_enabled"])` (matching `ltc_enabled` and `senior_bonus_deduction_enabled`).
   - Exclude `"bond_tent_bond_volatility_pct"` from `projection_kwargs` alongside `"return_volatility_pct"` (so deterministic projection cache/signature stays independent of volatility).
   - Inside `_build_retirement_out`:
     - `run(kwargs)` computes `(annual_means, annual_volatilities)` via `_mc_schedule_for_kwargs(kwargs, len(rows) - 1, household["annual_return_pct"], household["return_volatility_pct"], household["bond_tent_bond_volatility_pct"])` and passes them to `run_monte_carlo`.
     - When `comparisons and household["bond_tent_enabled"]`:
       - Run `_, without_bt_summary, without_bt_mc = run({**projection_kwargs, "bond_tent_enabled": False})`.
       - Compute `peak_year = bond_tent_peak_year(projection_kwargs["people"])`, `ramp_start_year = peak_year - household["bond_tent_years_before"]`, `ramp_end_year = peak_year + household["bond_tent_years_after"]`, `peak_w = household["bond_tent_peak_shift_pct"] / 100.0`, `peak_expected_return_pct = round((1.0 - peak_w) * household["annual_return_pct"] + peak_w * household["bond_tent_bond_return_pct"], 2)`, and `peak_volatility_pct = 0.0 if household["return_volatility_pct"] == 0.0 else round(math.hypot((1.0 - peak_w) * household["return_volatility_pct"], peak_w * household["bond_tent_bond_volatility_pct"]), 2)`.
       - Populate `bond_tent_comparison = BondTentComparisonOut(...)` using final-year `bands_real[-1]["p10"]` and `bands_real[-1]["p50"]` when `monte_carlo` and `without_bt_mc` are non-null.
     - Otherwise `bond_tent_comparison = None`.

5. **Stress Tests (`GET /api/retirement/stress-tests`)**:
   - Pass `(base_means, base_vols)` from `_mc_schedule_for_kwargs` into `base_mc`.
   - For `year1_crash` and `lost_decade`: start deterministic `annual_returns` from `list(base_means)` when `bond_tent_enabled` is `True` (instead of flat `[mean_ret] * base_years`), then apply the scenario's literal shock overrides (`-35.0` at `ret_idx` / `2.0` for 10 years) on both deterministic and MC runs.
   - For every scenario inside `build_scenario`: compute `(scen_means, scen_vols)` for `scen_kwargs` and `scen_years` (handling `longevity_shock`'s `+5` years automatically) and pass them to `run_monte_carlo`.

6. **Solver (`GET /api/retirement/solver`)**:
   - Pass `bond_volatility_pct: float = DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT` into `_solve_spending_curve_cached` and `_solve_earliest_and_current_cached`.
   - For `_solve_spending_curve_cached` (fixed retirement ages): generate paths using the plan's `(annual_means, annual_volatilities)` schedule (bit-for-bit identical to `_run_monte_carlo_cached`).
   - For `_solve_earliest_and_current_cached` (varying retirement ages): when `bond_tent_enabled` is `False`, keep existing `paths` unchanged; when `bond_tent_enabled` is `True` and `volatility_pct > 0.0`, pre-generate standard-normal draws `z_paths = [[rng.gauss(0.0, 1.0) for _ in range(years)] for _ in range(MONTE_CARLO_RUNS)]` once, and for each candidate's `people` compute its `(mus, sigs)` schedule (centered on that candidate's retirement ages) and transform `paths = [[mus[j] + sigs[j] * z for j, z in enumerate(zp)] for zp in z_paths]` (exact match to `rng.gauss(mus[j], sigs[j])`).

7. **Scenarios (`GET /api/retirement/scenarios` & `POST /api/retirement/scenarios/{id}/promote`)**:
   - In `_evaluate_scenario`: compute `(scen_means, scen_vols)` using `_mc_schedule_for_kwargs(kwargs, len(rows) - 1, annual_return_pct, household["return_volatility_pct"], household["bond_tent_bond_volatility_pct"])` and pass them to `run_monte_carlo`.
   - In `promote_retirement_scenario` and `create_retirement`: store `"bond_tent_enabled": int(assumptions.bond_tent_enabled)` in `columns` alongside `ltc_enabled` and `senior_bonus_deduction_enabled`.

### Pydantic models, validation, and Plan Report (`backend/main.py`)

- `RetirementAssumptionsIn` (inherited by `RetirementAssumptionsOut`):
  - `bond_tent_enabled: bool = Field(False, description="Temporarily shift toward bonds around retirement, then glide back.")`
  - `bond_tent_years_before: int = Field(DEFAULT_BOND_TENT_YEARS_BEFORE, description="Ramp-in years before Year 1 of household retirement (0–20).")`
  - `bond_tent_years_after: int = Field(DEFAULT_BOND_TENT_YEARS_AFTER, description="Glide-back years after Year 1 of household retirement (0–30).")`
  - `bond_tent_peak_shift_pct: float = Field(DEFAULT_BOND_TENT_PEAK_SHIFT_PCT, description="Peak % of portfolio shifted into bonds at Year 1 of retirement (0–100).")`
  - `bond_tent_bond_return_pct: float = Field(DEFAULT_BOND_TENT_BOND_RETURN_PCT, description="Expected nominal annual return (%) of the bond sleeve (-10 to 20).")`
  - `bond_tent_bond_volatility_pct: float = Field(DEFAULT_BOND_TENT_BOND_VOLATILITY_PCT, description="Annual return std. dev. (%) of the bond sleeve (0–30).")`
- `RetirementProjectionYear`:
  - `bond_tent_shift_pct: float = 0.0`
  - `expected_return_pct: float = 0.0`
- New model `BondTentComparisonOut(BaseModel)`:
  - `peak_year: int`
  - `ramp_start_year: int`
  - `ramp_end_year: int`
  - `peak_expected_return_pct: float`
  - `peak_volatility_pct: float`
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
- `RetirementAssumptionsOut`:
  - `bond_tent_comparison: Optional[BondTentComparisonOut] = None`
- `_validate_retirement(assumptions)` (reject with HTTP `400`):
  - `not 0 <= assumptions.bond_tent_years_before <= 20` -> `"bond_tent_years_before must be 0–20"`
  - `not 0 <= assumptions.bond_tent_years_after <= 30` -> `"bond_tent_years_after must be 0–30"`
  - `not math.isfinite(assumptions.bond_tent_peak_shift_pct) or not 0.0 <= assumptions.bond_tent_peak_shift_pct <= 100.0` -> `"bond_tent_peak_shift_pct must be 0–100"`
  - `not math.isfinite(assumptions.bond_tent_bond_return_pct) or not -10.0 <= assumptions.bond_tent_bond_return_pct <= 20.0` -> `"bond_tent_bond_return_pct must be between -10 and 20"`
  - `not math.isfinite(assumptions.bond_tent_bond_volatility_pct) or not 0.0 <= assumptions.bond_tent_bond_volatility_pct <= 30.0` -> `"bond_tent_bond_volatility_pct must be 0–30"`
- `_PLAN_ASSUMPTION_FIELDS`:
  - Append `"bond_tent_enabled"`, `"bond_tent_years_before"`, `"bond_tent_years_after"`, `"bond_tent_peak_shift_pct"`, `"bond_tent_bond_return_pct"`, `"bond_tent_bond_volatility_pct"`.

## UI changes

All Retirement tab changes are inside `<section id="tab-retirement">` in `frontend/index.html`, plus one row in `#tab-backup` (`renderPlanReport`).

### 1. Bond-tent form controls (`#retirement-form`)

Placed inside **Household**, directly below the `Expected annual return (%)` / `Return volatility (% std. dev., for the odds)` row (above `Inflation (%)`), styled identically to `.ret-ltc-group`:

- Container `.ret-bond-tent-group` (`margin-top: 0.85rem; padding-top: 0.75rem; border-top: 1px solid var(--border);`)
- Touch-friendly checkbox toggle `.ret-bond-tent-toggle` (`min-height: 44px`, `for="ret-bond-tent-enabled"`):
  - `<input type="checkbox" id="ret-bond-tent-enabled" onchange="updateBondTentInputs()">`
  - Label: `Use a bond tent around retirement`
- Parameter wrapper `#ret-bond-tent-fields-wrap` (toggles `.ret-bond-tent-fields-dim` with `opacity: 0.65` when unchecked):
  - Row 1 (`.form-row`):
    - `#ret-bond-tent-peak-shift` (`min="0" max="100" step="1" value="40"`): `Peak shift toward bonds at retirement (%)`
    - `#ret-bond-tent-years-before` (`min="0" max="20" step="1" value="5"`): `Ramp-in years before retirement`
    - `#ret-bond-tent-years-after` (`min="0" max="30" step="1" value="10"`): `Glide-back years after retirement`
  - Row 2 (`.form-row`):
    - `#ret-bond-tent-bond-return` (`min="-10" max="20" step="0.1" value="4"`): `Bond sleeve expected return (%/yr)`
    - `#ret-bond-tent-bond-vol` (`min="0" max="30" step="0.1" value="5"`): `Bond sleeve volatility (% std. dev.)`
- Helper text (`#ret-bond-tent-hint`, `.file-hint`): explains the pre-retirement ramp-in, Year-1 retirement peak, and post-retirement glide-back to dampen sequence-of-returns risk.
- `loadRetirementTab`, `confirmScenarioAction` (promote), and `submitRetirement` all read/write these 6 fields (`bond_tent_enabled` boolean, `bond_tent_years_before` / `bond_tent_years_after` integers, and the 3 float inputs). When no plan exists yet, reset checkbox to unchecked and inputs to `40 / 5 / 10 / 4 / 5`.

### 2. Comparison card: `🛡️ Bond tent: with vs. without` (`#ret-bond-tent-card`)

Placed directly after `#ret-compare-card` (`🔁 Roth conversions: with vs. without`) and directly before the `📈 Projection` card (`#retirement-line-chart`), hidden (`style="display:none;"`) whenever `!data.bond_tent_enabled || !data.bond_tent_comparison`:

- Verdict paragraph (`#ret-bond-tent-verdict`):
  - Reports the tent window and peak blend: `Tent window {ramp_start_year}–{ramp_end_year} (peak {peak_shift}% bonds in {peak_year}: {peak_expected_return_pct}% return, {peak_volatility_pct}% vol vs. {annual_return_pct}% / {return_volatility_pct}% baseline).`
  - When `mc_success_delta_pct != null`:
    - `> 0`: green `<strong style="color:var(--good);">Improves Monte Carlo odds by +{d.toFixed(1)} pp</strong> ({without}% → {with}%).`
    - `< 0`: red `<strong style="color:var(--bad);">Reduces Monte Carlo odds by {d.toFixed(1)} pp</strong> ({without}% → {with}%).`
    - `=== 0`: `Leaves Monte Carlo odds unchanged at {with}%.`
- Comparison table (`.ret-compare-table` inside `<div style="overflow-x:auto;">`, tabular numerals, `#ret-bond-tent-tbody`):
  - Columns: `""`, `With bond tent`, `Without bond tent`, `Difference`
  - Rows:
    - `Chance of success (Monte Carlo)` — `${with.toFixed(1)}%` | `${without.toFixed(1)}%` | signed `+X.X pp` / `-X.X pp` (green when positive, red when negative; `—` when null or `0.0`)
    - `Bad markets ending wealth (10th pct)` — `fmt0(with_p10)` | `fmt0(without_p10)` | signed dollar diff (`fmt0`, ASCII `-`)
    - `Typical markets ending wealth (median)` — `fmt0(with_p50)` | `fmt0(without_p50)` | signed dollar diff
    - `Expected ending balance` — `fmt0(summary.balance_at_plan_end_real)` | `fmt0(without.balance_at_plan_end_real)` | signed dollar diff
    - `After-tax wealth at the end` — `fmt0(summary.after_tax_wealth_at_plan_end_real)` | `fmt0(without.after_tax_wealth_at_plan_end_real)` | signed dollar diff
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
  - Add a `Bond tent` row to `assumptionRows`: `'Off'` when disabled, or `'On (peak ${reportPct(a.bond_tent_peak_shift_pct, 0)} bonds, ${a.bond_tent_years_before}y before / ${a.bond_tent_years_after}y after; bonds ${reportPct(a.bond_tent_bond_return_pct, 1)} return, ${reportPct(a.bond_tent_bond_volatility_pct, 1)} vol)'` when enabled.

## Planner's choices the owner can change

1. **Portfolio blend model — shift % into an independent bond sleeve ($\rho = 0$) vs. back-solving an explicit stock/bond split**: Parameterizes the tent as shifting `0–100%` (default `40%`) of the household's baseline portfolio into an uncorrelated bond sleeve (`4.0%` return, `5.0%` volatility) so the user's existing `Expected annual return (%)` and `Return volatility (%)` stay authoritative outside the tent and cannot divide by zero or produce negative implied stock returns. Back-solving an explicit baseline stock/bond split (e.g. `20%` bonds -> `60%` bonds -> `20%` bonds) would require asking for a baseline bond percentage or separate stock return/volatility inputs and changing how non-tent plans are configured.
2. **Default bond-tent shape (`5` years before, `10` years after, `40%` peak shift, `4.0%` bond return, `5.0%` bond volatility)**: Mirrors the classic Kitces & Pfau rising-equity glidepath (faster pre-retirement buildup into bonds, slower 10-year post-retirement glide back into equities). Setting `0` years before models a pure retirement-day rising-equity glidepath. Changing the defaults alters initial pre-filled values when a user first toggles the checkbox on, without changing any math.
3. **Peak anchor — Year 1 of household retirement (`max(birth_year + retirement_age) + 1`) vs. first person's retirement year**: Centers the peak on the first calendar year in which **everyone** in the household is retired (when portfolio drawdown actually starts in `compute_projection`, matching `Stress Tests` and the `Solver`), so sequence-of-returns protection peaks right as withdrawals begin, and an already-retired household starts naturally on the glide-back slope. Anchoring on the earlier spouse's retirement year would peak while the second spouse's salary still covers spending.
4. **Stress Tests (`Year-1 Retirement Crash` and `Lost Decade`) — literal portfolio shock vs. equity-sleeve-only blended shock**: When the bond tent is on, unshocked years in Stress Tests use the bond-tent schedule while the shocked year(s) keep Spec 025's literal `-35%` and `2%` portfolio return overrides so the Stress Tests descriptions remain literally accurate. Blending the shock across sleeves (`(1 - w) * (-35%) + w * bond_return`) would make `Year-1 Retirement Crash` milder (e.g. `-19.4%` at 40% shift) and visually highlight crash protection in Stress Tests at the cost of changing what `-35%` means.
5. **Base Plan setting only vs. adding a bond-tent lever to custom Scenarios (`#2`)**: Keeps the bond tent as a Base Plan household assumption (alongside `guardrail_cut_pct`, `spending_pattern`, `withdrawal_order`, `ltc_enabled`, and `taxable_dividend_yield_pct`) with its own dedicated `with vs. without` comparison card, rather than expanding the `retirement_scenarios` table and scenario editor. Adding bond-tent fields to `retirement_scenarios` would let users save multiple differently-shaped bond tents side by side in Scenario Comparison at the cost of another table migration and larger scenario editor.

## Risks for the reviewer

- **Breaking Common Random Numbers or existing Monte Carlo baselines**: If `_run_monte_carlo_cached` changes how `rng.gauss(...)` is called when `bond_tent_enabled=False`, or draws a second uniform/Gaussian per year for bonds, existing tests pinning exact seeded `mc_success_pct` values (`53.6%`, etc.) will shift and with-vs-without deltas will suffer Monte Carlo noise. Calling `rng.gauss(mu_j, sig_j)` once per year from `random.Random(MONTE_CARLO_SEED)` guarantees bit-for-bit parity when off and exact zero-noise Common Random Numbers when on.
- **Injecting randomness into `0%` volatility plans**: Using `math.hypot((1 - w) * base_vol, w * bond_vol)` unconditionally when `base_vol == 0.0` would produce non-zero `w * bond_vol` and break deterministic `return_volatility_pct = 0.0` tests. `sigma` must be `0.0` whenever `base_volatility_pct == 0.0`.
- **Stale tent peak year in the Earliest Retirement solver**: `_solve_earliest_and_current_cached` tests candidate retirement ages via binary search. If it reuses return paths generated once for the Base Plan's `peak_year`, the bond tent will stay anchored to the wrong retirement year for every candidate age. Re-scaling cached standard-normal draws `z_paths` by each candidate's `(mus, sigs)` keeps the peak aligned with candidate retirement ages while staying fast and exact.
- **Off-by-one indexing on `peak_year` and ramp boundaries**: `birth_year + retirement_age` is the **last working year**, so Year 1 of household retirement is `max(birth_year + retirement_age) + 1`. Subtracting `1` from `peak_year` would peak in the last working year instead of the first drawdown year, breaking Criteria 2, 3, and 7.
- **Forgetting `bond_tent_enabled` coercion or `promote_retirement_scenario` persistence**: SQLite returns `0`/`1` integers for `bond_tent_enabled`, so `_prepare_retirement_projection_inputs` must coerce it to `bool` (matching `ltc_enabled` and `senior_bonus_deduction_enabled`) for clean `@lru_cache` keys, and both `create_retirement` and `promote_retirement_scenario` must store `int(assumptions.bond_tent_enabled)`.
- **Legacy DB backup restore**: Adding the 6 columns to `_REQUIRED_RESTORE_SCHEMA` would reject older backups; keeping them out of `_REQUIRED_RESTORE_SCHEMA` and relying on `_migrate_retirement_bond_tent_columns(conn)` inside `init_db(seed_users=False)` ensures seamless migration on restore and live startup.
