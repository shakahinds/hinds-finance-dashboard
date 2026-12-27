# 025: Stress tests for the retirement plan

Issue: #25 · Status: Draft · Planner model: Gemini Neon High (Google)

## Goal

The Retirement tab gains a Boldin-style **Stress Tests** card that replays the household's saved retirement plan through five fixed adverse scenarios—a Year-1 retirement market crash, a lost decade of 2% returns, a decade of 5.5% high inflation, a 23% Social Security benefit cut starting in 2034, and living five years longer—showing both deterministic outcomes (shortfall year/ages, guardrail-triggered years, ending balance in today's dollars, and delta vs. Base Plan) and Monte Carlo chance-of-success impact, plus an interactive overlay chart comparing any clicked scenario's balance trajectory against the Base Plan.

## Non-goals

- No custom user-editable stress scenarios, sliders, or multi-shock combinations in v1 (fixed core 5 presets only).
- No changes to the Base Plan projection math, tax brackets, RMD schedule, withdrawal order, Roth conversion rules, RSU vesting logic, or existing fields on `GET /api/retirement` and `POST /api/retirement`.
- No new database tables, columns, migrations, or changes to `scripts/seed_demo_db.py`.
- No changes to the Home Overview tab, Printable Plan Report (`#tab-backup`), existing `Projection` chart (`#retirement-line-chart`), `Lifetime Income & Taxes` chart (`#retirement-income-tax-chart`), or `Year-by-year detail` table.
- No browser test tooling.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`). "API and data changes" defines the exact endpoint contract and shock math. "Test setup" shows how to build the plans below.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated request (session cookie cleared), **when** `GET /api/retirement/stress-tests` is called, **then** it returns `401`. **Given** a signed-in session on a database with no saved retirement plan, **when** `GET /api/retirement/stress-tests` is called, **then** it returns `200` with JSON `null`. **Given** a saved retirement plan with `retirement_spending_monthly: null`, **when** `GET /api/retirement/stress-tests` is called, **then** it returns `200` with `drawdown_configured == false`, `base.mc_success_pct == null`, and `scenarios == []`.
2. **Given** a saved retirement plan with `retirement_spending_monthly` set and `return_volatility_pct: 12.0`, **when** `GET /api/retirement/stress-tests` is called twice, **then** both responses return `200` with identical `mc_success_pct` values (deterministic seeded Monte Carlo), `drawdown_configured == true`, `base` matching `GET /api/retirement` (`base.ending_balance_real == summary.balance_at_plan_end_real`, `base.depletion_year == summary.depletion_year`, `base.guardrail_years == summary.guardrail_years`, and `base.mc_success_pct == monte_carlo.success_pct`), and `scenarios` containing exactly 5 entries in order: `["year1_crash", "lost_decade", "high_inflation", "ss_cut", "longevity_shock"]`, each with `id`, `name`, `description`, `status`, `plan_end_year`, `depletion_year`, `depletion_ages`, `ending_balance_real`, `ending_balance`, `ending_balance_delta_real`, `guardrail_years`, `mc_success_pct`, `mc_success_delta_pct`, and `trajectory` (items with `year`, `ages`, `balance_real`, `balance`, `shortfall`, `guardrail_triggered`).
3. **Given** Shaka (age 59, retires at 60, life expectancy 72 — 1 accumulation year `Y+1` followed by 12 drawdown years `Y+2..Y+13`), `$500,000` taxable brokerage (`taxable_cost_basis_pct: 100`, `annual_return_pct: 6.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`), and `retirement_spending_monthly: 1000`, **when** `GET /api/retirement/stress-tests` is called, **then**:
   - `base.first_drawdown_year == Y + 2` and `base.ending_balance_real == 871575.83`;
   - `year1_crash` leaves accumulation row `Y+1` unchanged (`530838.91`), applies `-35%` in `Y+2` (`363721.26`), ends at `510135.28` (`ending_balance_delta_real == -361440.55`), has `status == "funded"`, and `mc_success_pct == 100.0`;
   - `lost_decade` leaves accumulation row `Y+1` unchanged (`530838.91`), applies `2%` for the 10 drawdown years `Y+2..Y+11` (`Y+2 == 529311.33`, `Y+11 == 514098.33`), resumes `6%` in `Y+12` (`533066.65`), and ends at `553204.9` (`ending_balance_delta_real == -318370.93`).
4. **Given** Shaka (age 60, retires at 60, life expectancy 72 — 12 drawdown years `Y+1..Y+12`), `$500,000` taxable brokerage (`taxable_cost_basis_pct: 100`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`), and `retirement_spending_monthly: 1000`, **when** `GET /api/retirement/stress-tests` is called, **then** `base.ending_balance_real == 356000.0`, and `high_inflation` applies `5.5%` inflation during `Y+1..Y+10` before returning to `0.0%` in `Y+11..Y+12`: trajectory row `Y+1` has `balance_real == 462559.24`, row `Y+2` has `427070.37`, row `Y+10` has `202263.78`, row `Y+11` has `190263.78`, row `Y+12` has `178263.78`, and `ending_balance_delta_real == -177736.22` (within `$0.02`).
5. **Given** Shaka (born `Y - 64`, retires at `64`, `ss_claim_age: 65`, `ss_monthly_benefit: 1000`, `life_expectancy: max(75, 2037 - (Y - 64))`), `$100,000` taxable brokerage (`taxable_cost_basis_pct: 100`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`), and `retirement_spending_monthly: 1000`, **when** `GET /api/retirement/stress-tests` is called, **then** `base` keeps `balance_real == 100000.0` in every year, while `ss_cut` leaves every projected year `< 2034` at `100000.0` (no cut before 2034), reduces SS by `23%` in `2034` (dropping `2034` `balance_real` to `97240.0`), and reduces `balance_real` by `$2,760.00` for each year `>= 2034` (for `Y == 2026`, `2033 == 100000.0`, `2034 == 97240.0`, `ending_balance_real == 88960.0`, `ending_balance_delta_real == -11040.0`).
6. **Given** Shaka (age 60, retires at 60, life expectancy 65 — 5 drawdown years), `$100,000` taxable brokerage (`taxable_cost_basis_pct: 100`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`), and `retirement_spending_monthly: 1500`, **when** `GET /api/retirement/stress-tests` is called, **then** `base` has `plan_end_year == Y + 5`, `depletion_year == null`, `ending_balance_real == 10000.0`, `len(base.trajectory) == 6`, and `mc_success_pct == 100.0`; while `longevity_shock` has `plan_end_year == Y + 10`, `len(trajectory) == 11`, `status == "shortfall"`, `depletion_year == Y + 6`, `depletion_ages == {"Shaka": 66}`, `ending_balance_real == 0.0`, `ending_balance_delta_real == -10000.0`, `mc_success_pct == 0.0`, and `mc_success_delta_pct == -100.0`.
7. **Given** Shaka (age 60, retires at 60, life expectancy 65), `$250,000` taxable brokerage (`taxable_cost_basis_pct: 100`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`), `retirement_spending_monthly: 1000`, `guardrail_cut_pct: 25.0`, and `guardrail_trigger_pct: 20.0`, **when** `GET /api/retirement/stress-tests` is called, **then** `guardrail_configured == true`, `base.guardrail_years == 0`, `base.ending_balance_real == 190000.0`, and `year1_crash` has `guardrail_years == 4`, `sum(pt["guardrail_triggered"] for pt in trajectory) == 4` (`false` in `Y+1`, `true` in `Y+2..Y+5`), and `ending_balance_real == 130844.97` — exactly `$12,000.00` higher than when the same plan is re-saved with `guardrail_cut_pct: 0.0` (where `year1_crash.guardrail_years == 0` and `ending_balance_real == 118844.97`).
8. **Given** a plan where Shaka (age 60, `retirement_age: 65`, `life_expectancy: 65`) has zero drawdown years (`retirement_spending_monthly: 1000`, `$100,000` taxable brokerage, `0%` return, `0%` inflation, `0%` tax, `0%` volatility), **when** `GET /api/retirement/stress-tests` is called, **then** it returns `200` without error, `base.first_drawdown_year == null`, `year1_crash` / `lost_decade` / `high_inflation` match `base.ending_balance_real` (`100000.0`), and `longevity_shock` extends `plan_end_year` by 5 years to `Y + 10` (creating 5 drawdown years and ending at `40000.0`).
9. **Given** a database seeded by `scripts/seed_demo_db.py`, **when** `GET /api/retirement/stress-tests` is called, **then** `drawdown_configured == true`, `guardrail_configured == false`, `base` matches `GET /api/retirement`, and all 5 scenarios reflect their shocks:
   - `year1_crash`, `lost_decade`, and `high_inflation` each have `status == "shortfall"`, `ending_balance_real == 0.0`, `ending_balance_delta_real == -base.ending_balance_real`, and `mc_success_pct < base.mc_success_pct` (with `year1_crash` depleting earliest and having the lowest `mc_success_pct`);
   - `ss_cut` and `longevity_shock` each have `status == "funded"`, `0 < ending_balance_real < base.ending_balance_real`, and `mc_success_pct < base.mc_success_pct`, with `longevity_shock.plan_end_year == base.plan_end_year + 5`;
   - when `Y == 2026` (within `$0.02` / `0.1` pp): `base` is `$778,040.53` / `53.6%`; `year1_crash` depletes `2055` (`Alex 79, Sam 76`) / `23.4%` (`-30.2` pp); `lost_decade` depletes `2064` (`Alex 88, Sam 85`) / `32.3%` (`-21.3` pp); `high_inflation` depletes `2070` (`Alex 94, Sam 91`) / `38.3%` (`-15.3` pp); `ss_cut` ends at `$52,726.89` (`-$725,313.64`) / `45.0%` (`-8.6` pp); `longevity_shock` ends at `$691,621.11` (`-$86,419.42`) / `51.2%` (`-2.4` pp).

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8125`, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a criterion says otherwise. Years in parentheses are for `Y = 2026`.

10. **Given** the user has signed in on the demo database, **when** they open the Retirement tab, **then** directly below `Lifetime Income & Taxes` and above the collapsed `Year-by-year detail` card appears a **Stress Tests** card (`#ret-stress-card`) with a summary comparison table showing a `Base Plan` reference row plus all 5 named scenarios (`Year-1 Retirement Crash`, `Lost Decade`, `High Inflation`, `Social Security Cut`, `Longevity Shock`) across columns `Scenario`, `Status / Shortfall Age`, `Ending Balance (today's $)`, `MC Success %`, and `Delta vs. Base Plan`. `Year-1 Retirement Crash` is selected by default (`aria-selected="true"`), and the comparison chart (`#retirement-stress-chart`) overlays `Year-1 Retirement Crash` against `Base Plan` in today's dollars with a `Shortfall (2055)` vertical marker.
11. **Given** the Retirement tab on the demo database, **when** the user clicks the `Social Security Cut` row, **then** that row becomes highlighted (`aria-selected="true"`), the chart title updates to `Base Plan vs. Social Security Cut`, and the overlay line updates to show the funded `$52,727` trajectory through `2074`. **When** the user then clicks the `Longevity Shock` row, **then** that row becomes highlighted, the chart title updates to `Base Plan vs. Longevity Shock`, and the chart X-axis extends through `2079` (`Alex 100 / Sam 100`) while the `Base Plan` line ends cleanly at `2074` (no artificial drop to `$0`).
12. **Given** the Retirement tab on the demo database with `Year-1 Retirement Crash` selected, **when** the user hovers year `2050` on the comparison chart, **then** the tooltip displays the year and ages, `Base Plan` balance, `Year-1 Retirement Crash` balance, and their dollar difference in today's dollars.
13. **Given** the Retirement tab on the demo database, **when** the user sets `Guardrail: cut spending by` to `10` (keeping trigger at `20`) and clicks `Save & Project`, **then** the `Stress Tests` card automatically refreshes to show the active guardrails note, `Year-1 Retirement Crash` updates from `Shortfall 2055` (`23.4%`) to `Shortfall 2064` (`33.0%`) with an amber `Guardrail: 38 yrs` badge in its Status cell, and the comparison chart updates to the new trajectories.
14. **Given** the Retirement tab on the demo database, **when** the user clears `Retirement spending per month (today's $)` and clicks `Save & Project`, **then** the `Stress Tests` card hides its table and chart and shows `Set a monthly retirement spending goal above and save to run stress tests.` with no `NaN`, `null`, `undefined`, or broken canvas.
15. **Given** a server started on a checkout with no database (`FINANCE_PIN_SHAKA=demo` set, no saved retirement plan), **when** the user signs in and opens the Retirement tab, **then** the `Stress Tests` card displays `Save a retirement plan above to run stress tests.` with no table or empty canvas visible.
16. **Given** the demo database in a 390 px wide window, **when** the Retirement tab is open, **then** the Stress Tests table scrolls horizontally inside its card wrapper without overflowing the page width, the comparison chart fits inside its card, and clicking a scenario row updates the chart cleanly.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a fresh temporary database. Use HTTP requests through `client`; do not import from `backend.main` at module level.
- Compute `Y = datetime.now(timezone.utc).year`.
- Create an account with balance:
  - `acct = client.post("/api/accounts", json={"name": "Brokerage", "type": "investment", "tax_treatment": "taxable", "owner": "Shaka"}).json()`
  - `client.post("/api/networth", json={"month": f"{Y}-11", "account_id": acct["id"], "balance": 500000.0})`
- Save a retirement plan via `POST /api/retirement` with fields `annual_return_pct`, `inflation_pct`, `state_tax_rate_pct`, `capital_gains_tax_rate_pct`, `taxable_cost_basis_pct`, `healthcare_inflation_pct`, `return_volatility_pct`, `retirement_spending_monthly`, `other_income_monthly`, `guardrail_cut_pct`, `guardrail_trigger_pct`, and `people: [{"name": "Shaka", "birth_year": ..., "retirement_age": ..., "life_expectancy": ..., "ss_claim_age": ..., "ss_monthly_benefit": ...}]`.
- For criterion 9, import `from scripts.seed_demo_db import seed` inside the test function and call `seed(client)`.
- For criterion 1's `401` check, call `client.cookies.clear()` and then `client.get("/api/retirement/stress-tests")`.
- Because `GET /api/retirement/stress-tests` does not exist yet, assert `resp.status_code == 200` (or `401`) so stage-3 tests fail on status/value assertions rather than import errors.

## API and data changes

### Projection & Monte Carlo engine extensions (`backend/main.py`)

1. **Extend `compute_projection`** with three optional, backwards-compatible keyword arguments (defaulting to exact current behavior so all existing callers and tests are bit-for-bit unchanged):
   - `annual_inflations: Optional[list[float]] = None`: per-year general inflation rates (%) for projected years `1..years`. When `None`, `cum_infl = [infl ** i for i in range(years + 1)]`. When provided, `cum_infl[0] = 1.0` and `cum_infl[i] = cum_infl[i - 1] * (1 + annual_inflations[i - 1] / 100.0)`.
     - Use `t = cum_infl[i - 1]` for start-of-year flows (`living_spending`, `other`, `ss`, fixed `roth_conversion`, `total_spendable_income_real`, `total_outflow_real`) and for `start_real` in the guardrail check.
     - Use `cum_infl[i]` to compute end-of-year `balance_real` (both full and `mc_only` modes).
     - Use `base_tax_scale = infl ** max(this_year - TAX_BASE_YEAR, 0)` with `scale = 1.0` if `this_year + i <= TAX_BASE_YEAR`, `base_tax_scale * cum_infl[i]` if `this_year >= TAX_BASE_YEAR`, else `cum_infl[i] / cum_infl[TAX_BASE_YEAR - this_year]`.
   - `ss_cut_pct: float = 0.0` and `ss_cut_start_year: Optional[int] = None`: when `ss_cut_pct > 0` and `(ss_cut_start_year is None or this_year + i >= ss_cut_start_year)`, multiply that year's `ss` by `1.0 - ss_cut_pct / 100.0` before computing `income`, federal taxes, and `gap`.
2. **Extend `summarize_projection`** with optional `annual_inflations: Optional[list[float]] = None` so real-dollar summary totals (`lifetime_taxes_real`, `total_rmds_real`, `peak_rmd_real`, `total_roth_conversions_real`, `after_tax_wealth_at_plan_end_real`) deflate by `cum_infl[i]`.
3. **Extend `_run_monte_carlo_cached` and `run_monte_carlo`** with optional:
   - `return_overrides: Optional[tuple[tuple[int, float], ...]] = None` (0-based year index → forced annual return %),
   - `base_years: Optional[int] = None` (defaults to `years`).
   - Path generation uses Common Random Numbers from `random.Random(MONTE_CARLO_SEED)`: generate `runs` paths of length `base_years` first (identical to existing Base Plan paths), extend each path with `years - base_years` additional `rng.gauss(mean_return_pct, volatility_pct)` draws when `years > base_years` (for Longevity Shock), and apply `return_overrides` to every path (both `volatility_pct == 0.0` and `volatility_pct > 0.0`).
   - Keep `@lru_cache(maxsize=256)` so repeated stress-test fetches return from cache in milliseconds and Base Plan calls hit the exact same cache key.
4. **Extract `_prepare_retirement_projection_inputs(data, people, conn)`** shared by `_build_retirement_out` and `get_retirement_stress_tests` so both build identical `projection_kwargs` (linked accounts or manual balance fallback, RSU vests, `this_year`, people, and household assumptions).

### New endpoint: `GET /api/retirement/stress-tests`

- Protected by the existing session cookie auth dependency (`401` when unauthenticated).
- Response model: `Optional[RetirementStressTestsOut]` (`null` with status `200` when no retirement plan is saved).
- When a plan is saved with `retirement_spending_monthly is None`: returns `drawdown_configured: false`, `base` populated with `mc_success_pct: null`, `mc_runs: null`, and `scenarios: []`.
- When `retirement_spending_monthly is not None`: runs the Base Plan and the 5 fixed presets in canonical order using the household's saved assumptions (including guardrails, Roth conversions, spending pattern, withdrawal order, taxes, and RSUs).

Let `first_dd` be the 1-based row index of the first `phase == "drawdown"` row in the Base Plan (`None` if no drawdown rows exist), `base_years = len(base_rows) - 1`, and `ret_idx = first_dd - 1` (0-based index into `annual_returns` / `annual_inflations`):

| Order | `id` | `name` | `description` | Deterministic & MC shock |
|---|---|---|---|---|
| 1 | `year1_crash` | `Year-1 Retirement Crash` | `-35% return in the first year of retirement, then normal returns.` | If `first_dd` exists: override return at `ret_idx` to `-35.0` (both deterministic and every MC path). |
| 2 | `lost_decade` | `Lost Decade` | `2% nominal annual returns for the first 10 years of retirement.` | If `first_dd` exists: override returns at `range(ret_idx, min(ret_idx + 10, base_years))` to `2.0` (both deterministic and every MC path). |
| 3 | `high_inflation` | `High Inflation` | `5.5% annual inflation for the first 10 years of retirement, then baseline.` | If `first_dd` exists: set `annual_inflations` to `5.5` for `range(ret_idx, min(ret_idx + 10, base_years))` and `inflation_pct` elsewhere (same base MC return paths). |
| 4 | `ss_cut` | `Social Security Cut` | `-23% reduction to Social Security benefits starting in 2034.` | Pass `ss_cut_pct=23.0, ss_cut_start_year=2034` (same base MC return paths). |
| 5 | `longevity_shock` | `Longevity Shock` | `+5 years added to every person's life expectancy.` | Copy `people` with `life_expectancy = p["life_expectancy"] + 5` for every person (`years = base_years + 5`, MC `base_years = base_years`). |

Response fields:
- Top level (`RetirementStressTestsOut`): `drawdown_configured: bool`, `guardrail_configured: bool` (`guardrail_cut_pct > 0`), `guardrail_cut_pct: float`, `guardrail_trigger_pct: float`, `inflation_pct: float`, `annual_return_pct: float`, `people_names: list[str]`, `base: StressTestBaseOut`, `scenarios: list[StressTestScenarioOut]`.
- `StressTestBaseOut`: `ending_balance_real: float`, `ending_balance: float`, `plan_end_year: int`, `first_drawdown_year: Optional[int]` (`base_rows[first_dd]["year"]` or `None`), `depletion_year: Optional[int]`, `depletion_ages: Optional[dict[str, int]]`, `guardrail_years: int`, `mc_success_pct: Optional[float]`, `mc_runs: Optional[int]`, `trajectory: list[StressTestTrajectoryPoint]`.
- `StressTestScenarioOut`: `id: str`, `name: str`, `description: str`, `status: str` (`"shortfall"` if `depletion_year is not None` else `"funded"`), `plan_end_year: int`, `depletion_year: Optional[int]`, `depletion_ages: Optional[dict[str, int]]`, `ending_balance_real: float`, `ending_balance: float`, `ending_balance_delta_real: float` (`round(scenario - base, 2)`), `guardrail_years: int`, `mc_success_pct: Optional[float]`, `mc_success_delta_pct: Optional[float]` (`round(scenario - base, 1)`), `trajectory: list[StressTestTrajectoryPoint]`.
- `StressTestTrajectoryPoint`: `year: int`, `ages: dict[str, int]`, `balance_real: float`, `balance: float`, `shortfall: float`, `guardrail_triggered: bool` (`any(f.startswith("Guardrail") for f in row["flags"])`).

### Data

None (no database tables, columns, or migrations).

## UI changes

All changes are on the **Retirement** tab (`#tab-retirement`) in `frontend/index.html`.

### New card: `🧪 Stress Tests` (`#ret-stress-card`)

Placed directly below `#ret-income-tax-card` (`💵 Lifetime Income & Taxes`) and directly above the collapsed `Year-by-year detail` card.

**Header & subtitle**:
- Heading: `🧪 Stress Tests`
- Subtitle (`#ret-stress-subtitle`): explains that clicking any scenario overlays its trajectory against the Base Plan in today's dollars; when `guardrail_configured` is true, prepends a guardrail summary (`Guardrails active: {cut}% spending cut if portfolio drops {trigger}% below retirement value.`).

**Empty / loading states** (hides table and chart, destroys any existing `#retirement-stress-chart` Chart.js instance):
- Loading: `Running stress tests…`
- No saved plan (`null`): `Save a retirement plan above to run stress tests.`
- No spending goal (`!drawdown_configured`): `Set a monthly retirement spending goal above and save to run stress tests.`

**Summary comparison table** (`.ret-stress-table-wrap` with `overflow-x: auto; max-width: 100%;`):
- Columns: `Scenario`, `Status / Shortfall Age`, `Ending Balance (today's $)`, `MC Success %`, `Delta vs. Base Plan`.
- First row: non-clickable **Base Plan** reference row showing its status (`Funded through {plan_end_year}` or `Shortfall {depletion_year}` + ages, plus guardrail badge if `guardrail_years > 0`), ending balance (`fmt0`), MC success (`${v.toFixed(1)}%`), and `—` for delta.
- Five clickable scenario rows (`data-scenario-id`, `tabindex="0"`, `role="button"`, `aria-selected="true|false"`):
  - Default selection on first load: `year1_crash` (selection preserved across re-saves if still present).
  - Clicking a row (or pressing `Enter`/`Space` when focused) highlights that row and updates the comparison chart.
  - **Status / Shortfall Age cell**: green `Funded through {plan_end_year}` or red `Shortfall {depletion_year}` with ages subtext (`Alex 79 / Sam 76`, omitting anyone past life expectancy), plus an amber pill badge `Guardrail: {N} yr` / `Guardrail: {N} yrs` whenever `guardrail_years > 0`.
  - **Ending Balance (today's $)**: `fmt0(ending_balance_real)`.
  - **MC Success %**: `${mc_success_pct.toFixed(1)}%`.
  - **Delta vs. Base Plan**: signed real-dollar delta (`−$778,041` red / `+$...` green / `—` muted) and signed MC percentage-point delta (`−30.2 pp` below it).

**Comparison chart** (`#retirement-stress-chart` inside `.ret-stress-chart-wrap`, Chart.js v4 line chart via `renderChart`):
- Title above canvas (`#ret-stress-chart-title`): `Balance trajectory (today's $): Base Plan vs. {scenario.name}`.
- X-axis: union of years from `base.trajectory` and `scenario.trajectory` (so Longevity Shock extends 5 years past Base Plan while Base Plan plots `null` for the extra 5 years), labeled `${year} (${ages})`, `maxTicksLimit: 12`.
- Datasets (all `balance_real`, today's dollars):
  1. `Base Plan`: solid `#3498db` line (`borderWidth: 2.5`), light fill `rgba(52, 152, 219, 0.12)`, `pointRadius: 0`, `tension: 0.2`.
  2. `{scenario.name}`: dashed (`[6, 4]`) line, `#ff453a` when `status === "shortfall"` else `#ff9f0a`, `borderWidth: 2.5`, `fill: false`, `pointRadius: 0`, `tension: 0.2`.
- Vertical markers (reusing existing `retMarkersPlugin`): red `Shortfall ({depletion_year})` if the selected scenario depletes; blue `Base shortfall ({depletion_year})` if Base Plan depletes in a different year.
- Tooltip (`interaction: { mode: 'index', intersect: false }`): shows year & ages, `Base Plan` balance, `{scenario.name}` balance, dollar difference (`±$...`) when both exist, plus `Guardrail active` when `guardrail_triggered` is true and `Shortfall: $...` when `shortfall > 0`.

**Data flow**:
- `loadRetirementTab()` triggers `loadRetirementStressTests()` whenever a saved plan exists (or renders the no-plan empty state immediately when `data` is `null`).
- `submitRetirement()` calls `loadRetirementStressTests()` immediately after `POST /api/retirement` succeeds.
- A monotonic `stressFetchSeq` guard discards stale out-of-order responses.

## Planner's choices the owner can change

1. **Dedicated endpoint (`GET /api/retirement/stress-tests`) vs. embedding inside `GET /api/retirement`**: Placed on a separate endpoint so `GET /api/retirement`, `POST /api/retirement`, Home Overview, Plan Report, and `seed_demo_db.py` do not pay the ~1.4 s uncached cost of 5,000 extra Monte Carlo simulations on every save, while the Retirement tab fetches and caches stress tests smoothly. Embedding inline would eliminate one frontend fetch at the cost of slower saves and heavier payloads everywhere `/api/retirement` is called.
2. **Lost Decade Monte Carlo injection — fixed `2.0%` return override vs. mean-shifted stochastic `Normal(2.0%, volatility)`**: Uses fixed `2.0%` overrides for the first 10 retirement years in every MC path (matching the deterministic shock and the Year-1 Crash override mechanism; accumulation years and Year 11+ remain stochastic). Mean-shifted stochastic returns would keep year-to-year volatility inside the 10-year window and guarantee monotonicity even for very low baseline expected returns (`<= 2%`), at the cost of individual paths earning well above 2% during the "lost decade".
3. **High Inflation — literal `5.5%` general inflation only vs. also bumping `healthcare_inflation_pct` or flooring at `max(5.5, inflation_pct)`**: Uses literal `5.5%` for general inflation during the first 10 retirement years while keeping `healthcare_inflation_pct` at the user's configured rate (default `5.0%`). Flooring at `max(5.5, inflation_pct)` or adding the inflation delta (`+3.0%`) to healthcare inflation would make High Inflation harsher for pre-Medicare retirees or plans with baseline inflation above `5.5%`.
4. **No-spending-goal behavior (`retirement_spending_monthly is None`)**: Returns `scenarios: []` with an explanatory empty state in the UI rather than showing five "Funded" rows with `$0` spending and `null` MC odds. Running deterministic-only accumulation stress tests without spending is an alternative if desired.
5. **Default selected scenario & Base Plan reference row**: Pre-selects `Year-1 Retirement Crash` on load so the comparison chart is immediately useful on first view, and includes a read-only `Base Plan` row at the top of the table for side-by-side comparison. Starting with no scenario selected (hiding the chart until first click) or omitting the Base Plan row are straightforward UI alternatives.

## Risks for the reviewer

- **Off-by-one indexing on retirement start (`first_dd` vs. `first_retirement_year`)**: In `summarize_projection`, `first_retirement_year` is `rows[first_dd - 1]["year"]` (end of the last working year, e.g. `2035` in demo), whereas the first year of retirement drawdown is `rows[first_dd]["year"]` (`2036`, 0-based return/inflation index `first_dd - 1 = 9`). Applying `-35%`, `2%`, or `5.5%` at `first_dd - 2` would wrongly shock the last working year instead of Year 1 of retirement.
- **High Inflation deflation mismatch**: Deflating `balance_real`, `start_real` (guardrails), or `summarize_projection` totals by `(1 + inflation_pct / 100) ** i` instead of `cum_infl[i]` would corrupt real balances and fail to trigger guardrails properly under High Inflation. Conversely, mutating `inflation_pct` globally instead of using `cum_infl` would either break Year-11+ baseline recovery or cause floating-point drift on existing tests when `annual_inflations is None`.
- **Monte Carlo RNG stream drift in Longevity Shock**: Calling `rng.gauss` for `years = base_years + 5` inside the inner loop shifts the random stream for runs `2..1000` relative to the Base Plan, introducing ±1% sampling noise that can make Longevity Shock appear *better* than Base Plan on lucky draws. Generating `runs × base_years` draws first and extending each path by `5` draws preserves Common Random Numbers across all scenarios.
- **Zero drawdown years or short (<10 yr) retirement horizons**: Plans where `retirement_age == life_expectancy` have `first_dd is None`, and plans with `<10` retirement years have `first_dd - 1 + 10 > years`. Indexing without bounds checks will raise `TypeError` or `IndexError`.
- **Longevity Shock chart alignment & ages**: Plotting Base Plan and Longevity Shock on Base Plan's X-axis silently truncates the 5 extra longevity years; plotting `0` instead of `null` for Base Plan in the 5 extra years creates a misleading vertical cliff to `$0` in `2075`. Also verify that `depletion_ages` and chart labels omit or handle deceased spouses cleanly (`ages[k] > life_expectancy`).
- **LRU cache key hashability & isolation**: `annual_inflations` (list) and `return_overrides` must be frozen into tuples before hitting `_run_monte_carlo_cached`, and callers must not mutate cached structures. Verify `tests/test_performance_invariants.py` and existing retirement tests remain completely unchanged and green.
- **Stale async UI updates**: Rapidly editing and re-saving the Retirement form fires concurrent `GET /api/retirement/stress-tests` requests; without a sequence counter (`stressFetchSeq`), an older slow response can overwrite the newer plan's stress test table and chart.
