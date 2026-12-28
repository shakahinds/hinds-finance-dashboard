# 017: Safe spending and earliest retirement date

Issue: #17 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

The Retirement tab gains a Boldin-style **Safe Spending & Earliest Retirement** solver that works the household's saved retirement plan backwards: it finds the **maximum safe monthly spending** (in today's dollars, rounded down to the nearest `$50/mo`) and the **earliest retirement age** (both for each person individually and jointly retiring together) that achieve a chosen Monte Carlo chance of success (`70%`–`95%` in `5%` steps, defaulting to `85%`) with an optional **minimum legacy floor** (in today's dollars). Headline KPI cards, a Spending vs. Chance of Success sensitivity curve and table across `75% / 80% / 85% / 90% / 95%`, and one-click **Apply to Plan** buttons let the household test and adopt any solved target without auto-saving.

## Non-goals

- No changes to the core `compute_projection` retirement math: federal/state tax brackets, capital gains cost-basis accounting, RMD schedule, withdrawal order, Roth conversion rules, spending smile, guardrails, Social Security math, rental income rules, pre-Medicare healthcare rules, or RSU vesting logic stay untouched.
- No new database tables, columns, migrations, or changes to `scripts/seed_demo_db.py`.
- No changes to `GET /api/retirement`, `POST /api/retirement`, `GET /api/retirement/stress-tests`, `GET /api/retirement/scenarios`, `/api/report/plan`, or the Home Overview tab.
- No simultaneous two-variable optimization (e.g., jointly solving spending and retirement age together) or custom savings-contribution solver in v1: safe spending holds planned retirement ages fixed, and earliest retirement holds planned monthly spending fixed.
- No automatic saving when clicking **Apply to Plan** — the user always reviews the highlighted Retirement Plan form fields and clicks **Save & Project** to persist.
- No browser test tooling or external frontend dependencies.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`). "API and data changes" specifies the exact endpoint contract, binary-search solver algorithm, legacy-floor rule, and response schema. "Test setup" shows how to build each plan below.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated request (session cookies cleared), **when** `GET /api/retirement/solver` is called, **then** it returns `401`. **Given** a signed-in user on a fresh database with no saved retirement plan, **when** `GET /api/retirement/solver` is called, **then** it returns `200` with JSON `null`. **Given** a saved retirement plan, **when** `GET /api/retirement/solver` is called with `target_success_pct` outside `{70, 75, 80, 85, 90, 95}` (such as `65`, `83`, or `100`) or `min_legacy_real` less than `0` (such as `-1`), **then** it returns `400`.
2. **Given** a single-person deterministic plan (`Shaka`, born `Y - 60`, `retirement_age: 60`, `life_expectancy: 70` — 10 drawdown years `Y+1..Y+10`, `$124,000` taxable brokerage with `taxable_cost_basis_pct: 100`, `annual_return_pct: 0`, `inflation_pct: 0`, `state_tax_rate_pct: 0`, `capital_gains_tax_rate_pct: 0`, `healthcare_inflation_pct: 0`, `return_volatility_pct: 0`, `retirement_spending_monthly: 1500`), **when** `GET /api/retirement/solver` is called:
   - with defaults (`target_success_pct=85`, `min_legacy_real=0`): `mc_runs == 1`, `spending_step == 50`, `drawdown_configured is True`, `has_drawdown_years is True`, `current_plan.success_pct == 0.0`, `safe_spending.status == "ok"`, `safe_spending.monthly_amount == 1000.0` (`$124,000 / 120 = $1,033.33` floored to `$50` multiple), `safe_spending.annual_amount == 12000.0`, `safe_spending.achieved_success_pct == 100.0`, `safe_spending.delta_vs_current == -500.0`, and `sensitivity_curve` has exactly 5 entries for `[75, 80, 85, 90, 95]` each with `monthly_amount == 1000.0` and only the `85` entry having `is_selected_target is True`;
   - with `min_legacy_real=30000`: `safe_spending.status == "ok"`, `safe_spending.monthly_amount == 750.0` (`($124,000 - $30,000) / 120 = $783.33` floored to `$50` multiple), `safe_spending.achieved_success_pct == 100.0`, and `safe_spending.delta_vs_current == -750.0`;
   - with `min_legacy_real=200000`: `safe_spending.status == "unreachable"`, `safe_spending.monthly_amount is None`, `safe_spending.annual_amount is None`, `safe_spending.delta_vs_current is None`, and `safe_spending.achieved_success_pct == 0.0`.
3. **Given** a single-person deterministic plan (`Shaka`, born `Y - 55`, `retirement_age: 60`, `life_expectancy: 70`, `$200,000` taxable brokerage, `0%` return/inflation/tax/healthcare-inflation/volatility, `retirement_spending_monthly: 1000`), **when** `GET /api/retirement/solver` is called:
   - with `pre_medicare_health_monthly: 0`: `safe_spending.monthly_amount == 1650.0`, and `earliest_retirement.individual[0]` has `status == "ok"`, `earliest_age == 55`, `earliest_year == Y`, `delta_years == -5`, `achieved_success_pct == 100.0`;
   - after re-saving with `pre_medicare_health_monthly: 1000`: `safe_spending.monthly_amount == 1250.0` (4 pre-Medicare years at ages 61–64 deduct `$48,000`, leaving `$152,000 / 120 = $1,266.67` → `$1,250`), and `earliest_retirement.individual[0]` has `status == "ok"`, `earliest_age == 59`, `earliest_year == Y + 4`, `delta_years == -1`, `achieved_success_pct == 100.0` (automatic pre-Medicare healthcare before age 65 prevents retiring at 58).
4. **Given** a single-person deterministic plan (`Shaka`, born `Y - 55`, `retirement_age: 60`, `life_expectancy: 70`, `$100,000` taxable brokerage, `0%` return/inflation/tax/volatility, `rsu_vest_tax_rate_pct: 40`, `retirement_spending_monthly: 1000`), **when** `GET /api/retirement/solver` is called:
   - without unvested equity grants: `safe_spending.monthly_amount == 800.0`, and `earliest_retirement.individual[0]` has `earliest_age == 62` (`delta_years == 2`);
   - after inserting an unvested equity grant on the brokerage account (`unvested_quantity: 1000`, `current_value: 100000`, `next_vest_date: f"{Y + 3}-03-15"` — `$60,000` after 40% vest tax in year `Y + 3`, when Shaka is age `58`): `rsu_vests_preserved is True`, `safe_spending.monthly_amount == 1300.0`, and `earliest_retirement.individual[0]` has `earliest_age == 57` (`earliest_year == Y + 2`, `delta_years == -3`, `achieved_success_pct == 100.0`), proving saved RSU vests remain intact even when solving retirement ages earlier than the vest year.
5. **Given** a two-person deterministic plan (`$200,000` taxable brokerage, `0%` return/inflation/tax/volatility, `retirement_spending_monthly: 1500`) where `Alex` is born `Y - 55` (`retirement_age: 62`, `life_expectancy: 75`, `contrib_taxable_monthly: 1000`) and `Sam` is born `Y - 52` (`retirement_age: 60`, `life_expectancy: 75`, `contrib_taxable_monthly: 500`), **when** `GET /api/retirement/solver` is called, **then**:
   - `safe_spending.monthly_amount == 1800.0`;
   - `earliest_retirement.individual_note` is a non-empty string explaining that the model assumes the working spouse's salary covers household living expenses until they also retire;
   - `earliest_retirement.individual` contains 2 entries in person order:
     - `Alex` (holding Sam fixed at `60`): `status == "ok"`, `earliest_age == 57`, `earliest_year == Y + 2`, `delta_years == -5`, `achieved_success_pct == 100.0`;
     - `Sam` (holding Alex fixed at `62`): `status == "ok"`, `earliest_age == 53`, `earliest_year == Y + 1`, `delta_years == -7`, `achieved_success_pct == 100.0`;
   - `earliest_retirement.joint` has `status == "ok"`, `earliest_year == Y + 6`, `current_household_retirement_year == Y + 8`, `delta_years == -2`, `achieved_success_pct == 100.0`, and `people` giving `Alex: 61` (`delta_years == -1`) and `Sam: 58` (`delta_years == -2`).
   - **Given** a single-person plan (as in criterion 2), **then** `len(earliest_retirement.individual) == 1` and `earliest_retirement.joint is None`.
6. **Given** three boundary plans (`Shaka`, born `Y - 60`, `life_expectancy: 70`, `0%` return/inflation/tax/volatility):
   - **Blank spending goal** (`$120,000` brokerage, `retirement_age: 60`, `retirement_spending_monthly: None`): `drawdown_configured is False`, `has_drawdown_years is True`, `current_plan.retirement_spending_monthly is None`, `current_plan.success_pct is None`, `current_plan.base_success_pct is None`, `safe_spending.status == "ok"`, `safe_spending.monthly_amount == 1000.0`, `safe_spending.delta_vs_current is None`, all 5 `sensitivity_curve` items have `monthly_amount == 1000.0` and `delta_vs_current is None`, and `earliest_retirement.individual[0]` has `status == "no_spending_goal"` with `earliest_age is None`;
   - **Zero drawdown years** (`$120,000` brokerage, `retirement_age: 70`, `retirement_spending_monthly: 1000`): `drawdown_configured is True`, `has_drawdown_years is False`, `safe_spending.status == "no_drawdown_years"`, `safe_spending.monthly_amount is None`, every `sensitivity_curve` item has `status == "no_drawdown_years"` and `monthly_amount is None`, while `earliest_retirement.individual[0]` still solves with `status == "ok"` and `earliest_age == 60`;
   - **Unreachable earliest retirement** (`$0` brokerage balance, `$0` SS, `$0` contributions, `retirement_age: 65`, `retirement_spending_monthly: 5000`): `earliest_retirement.individual[0].status == "unreachable"` and `earliest_retirement.individual[0].earliest_age is None` (the solver requires at least 1 retired year before `life_expectancy` and never reports `retirement_age == life_expectancy`).
7. **Given** a database seeded by `scripts/seed_demo_db.py`, **when** `GET /api/retirement/solver` is called:
   - calling `GET /api/retirement/solver` twice with default parameters (`target_success_pct=85`, `min_legacy_real=0`) returns identical responses (`mc_runs == 1000`, deterministic seed);
   - at default `target_success_pct=85, min_legacy_real=0`:
     - `current_plan.retirement_spending_monthly == 9000.0`, `current_plan.success_pct == 53.6`, `current_plan.base_success_pct == 53.6` (matching `GET /api/retirement`'s `monte_carlo.success_pct`);
     - `safe_spending` has `status == "ok"`, `monthly_amount == 6800.0`, `annual_amount == 81600.0`, `achieved_success_pct == 85.3`, `delta_vs_current == -2200.0`;
     - `sensitivity_curve` has exactly 5 items matching `(target_success_pct, monthly_amount, achieved_success_pct, delta_vs_current)`: `[(75, 7450.0, 75.5, -1550.0), (80, 7150.0, 80.0, -1850.0), (85, 6800.0, 85.3, -2200.0), (90, 6400.0, 90.3, -2600.0), (95, 5950.0, 95.1, -3050.0)]` (strictly decreasing monthly spending as target odds rise);
     - `earliest_retirement.individual` has `Alex`: `earliest_age == 65`, `earliest_year == Y + 15`, `delta_years == 7`, `achieved_success_pct == 86.9`; and `Sam`: `earliest_age == 62`, `earliest_year == Y + 15`, `delta_years == 6`, `achieved_success_pct == 85.3`;
     - `earliest_retirement.joint` has `earliest_year == Y + 15`, `current_household_retirement_year == Y + 9`, `delta_years == 6`, `achieved_success_pct == 87.3`, with `Alex: 65` (`delta_years == 7`) and `Sam: 62` (`delta_years == 6`);
   - with `target_success_pct=70&min_legacy_real=0`: `safe_spending.monthly_amount == 7750.0` (`achieved_success_pct == 70.2`, `delta_vs_current == -1250.0`), `sensitivity_curve` has `is_selected_target is False` on all 5 rows, `Alex` earliest age is `62` (`72.4%`), `Sam` earliest age is `59` (`70.5%`), and `joint` is `Y + 12` (`Alex: 62`, `Sam: 59`, `73.3%`);
   - with `target_success_pct=85&min_legacy_real=250000`: `current_plan.base_success_pct == 53.6`, `current_plan.success_pct == 50.4`, `safe_spending.monthly_amount == 6450.0` (`achieved_success_pct == 85.2`, `delta_vs_current == -2550.0`), `sensitivity_curve` monthly amounts are `[7150.0, 6800.0, 6450.0, 6000.0, 5600.0]`, `Alex` earliest age is `66` (`86.7%`), `Sam` earliest age is `64` (`87.3%`), and `joint` is `Y + 16` (`Alex: 66`, `Sam: 63`, `87.2%`);
   - **Apply-to-Plan parity**: re-saving the demo plan via `POST /api/retirement` with `retirement_spending_monthly: 6800` produces `monte_carlo.success_pct == 85.3` (exact match to `safe_spending.achieved_success_pct`).
8. **Given** `GET /` returns `200` HTML, **when** the page is inspected, **then**:
   - inside `<section id="tab-retirement">`, `#ret-solver-card` appears after `#ret-pattern-card` and before `#retirement-form` (preserving `#21` read-first ordering and keeping `#ret-stress-card` below `#ret-income-tax-card`);
   - `#ret-solver-card` contains `#ret-solver-target` (`<select>` with options `70`, `75`, `80`, `85` selected by default, `90`, `95`), `#ret-solver-legacy` (`<input type="number" min="0">`), `#ret-solver-recalc-btn`, `#ret-solver-empty`, `#ret-solver-content`, `#ret-solver-kpis`, `#ret-solver-assumptions-note`, `#retirement-solver-chart` inside `.chart-scroll-wrap`, and `#ret-solver-table` inside `.ret-solver-table-wrap`;
   - the inline script fetches `/api/retirement/solver`, formats money with `formatWholeMoney` (never hardcoded `$` string concatenation on raw numbers) and `tabular-nums`, and no `<script>`, `<link>`, or `<img>` references an external URL.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8117`, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a criterion says otherwise. Years in parentheses are for `Y = 2026`.

9. **Given** the user is signed in on the demo database, **when** they open the Retirement tab, **then** directly above the `🏖️ Retirement Plan` card appears `🎯 Safe Spending & Earliest Retirement` (`#ret-solver-card`) with `Target chance of success` defaulted to `85%`, `Min. legacy floor` defaulted to `0`, and:
   - Headline KPI cards showing **Max Safe Monthly Spending** `$6,800/mo` (`-$2,200/mo` vs. current `$9,000/mo`, `85.3%`), **Retire Together (Joint)** `2041` (`Alex 65 / Sam 62`, `+6 yrs`, `87.3%`), **Alex (Individual)** `Age 65` (`2041`, `+7 yrs`, `86.9%`), and **Sam (Individual)** `Age 62` (`2041`, `+6 yrs`, `85.3%`), each with an **Apply to Plan** button;
   - The visible model-assumption note stating the working-spouse salary assumption, automatic pre-Medicare healthcare before age 65, and preserved RSU vests;
   - The **Spending vs. Chance of Success** chart (`#retirement-solver-chart`) plotting the `75%–95%` curve plus a distinct `Current Plan` (`$9,000/mo`, `53.6%`) reference marker, and the 5-row sensitivity table (`75% / 80% / 85% / 90% / 95%`) with the `85%` row (`$6,800/mo`) highlighted and `Apply` buttons per row.
10. **Given** the Retirement tab on the demo database, **when** the user changes `#ret-solver-target` from `85%` to `70%`, **then** the KPI cards update to `$7,750/mo` (`-$1,250/mo`, `70.2%`), Joint `2038` (`Alex 62 / Sam 59`, `+3 yrs`, `73.3%`), Alex `Age 62`, and Sam `Age 59`. **When** the user switches `#ret-solver-target` back to `85%`, enters `250000` in `#ret-solver-legacy`, and clicks `Update`, **then** the KPI cards update to `$6,450/mo` (`-$2,550/mo`, `85.2%`, noting `$250,000` legacy floor), Joint `2042` (`Alex 66 / Sam 63`, `87.2%`), Alex `Age 66`, Sam `Age 64`, and the sensitivity table rows update to `$7,150 / $6,800 / $6,450 / $6,000 / $5,600`.
11. **Given** the Retirement tab on the demo database (at default `85%`, `$0` legacy floor), **when** the user clicks `Apply to Plan` on the Max Safe Monthly Spending KPI card, **then** `#ret-spending` is pre-filled with `6800` and receives the `.ret-apply-highlight` visual highlight, an unsaved notice instructs the user to click `Save & Project`, and `GET /api/retirement` still returns `retirement_spending_monthly == 9000` (not auto-saved). **When** the user then clicks `Save & Project`, **then** the plan persists `$6,800/mo`, the Retirement headline `Chance of success` card updates from `54%` to `85%`, `.ret-apply-highlight` clears, and `#ret-solver-card` refreshes to show `$0/mo` delta vs. current plan.
12. **Given** the Retirement tab on the demo database with spending reset to `$9,000/mo` (`Save & Project`), **when** the user clicks `Apply to Plan` on Alex's individual card, **then** ONLY `#ret-p0-retirement_age` updates to `65` and highlights with `.ret-apply-highlight` while `#ret-p1-retirement_age` stays `56` and the saved plan is untouched. **When** the user then clicks `Apply to Plan` on the `Retire Together (Joint)` card, **then** `#ret-p0-retirement_age` is `65` and `#ret-p1-retirement_age` is `62`, both highlighted with `.ret-apply-highlight` and still unsaved. **When** the user clicks `Save & Project`, **then** both ages persist and the Retirement headline `Chance of success` card updates to `87%`.
13. **Given** the Retirement tab on the demo database, **when** the user clears `Retirement spending per month (today's $)` (`#ret-spending`) and clicks `Save & Project`, **then** `#ret-solver-card` still shows Max Safe Monthly Spending (`$6,800/mo`, delta `—`) and the 5-row sensitivity curve/table, while the Earliest Retirement section displays `Set a monthly retirement spending goal above and save to solve earliest retirement dates.` with no `NaN`, `null`, or `undefined`.
14. **Given** a server started on a fresh checkout with no database (`FINANCE_PIN_SHAKA=demo`, no saved retirement plan), **when** the user signs in and opens the Retirement tab, **then** `#ret-solver-card` displays `Save a retirement plan above to solve safe spending and earliest retirement dates.` with `#ret-solver-content` hidden and no empty chart canvas or KPI placeholders visible.
15. **Given** the demo database in a 390 × 844 mobile viewport, **when** the Retirement tab is open, **then** `#ret-solver-card` controls stack cleanly with touch-friendly (`>= 44px`) inputs/buttons, KPI cards stack cleanly in one column without overlapping text, the chart and sensitivity table scroll only inside their own wrappers without overflowing the page width (`document.documentElement.scrollWidth <= window.innerWidth`), and `#mobile-bottom-nav` remains intact.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client` (a signed-in FastAPI `TestClient` on a fresh temporary SQLite database) and `db_conn` (a `sqlite3.Connection` to that same database). Test through the HTTP API with `client`; do not import from `backend.main` at module level.
- Compute `Y = datetime.now(timezone.utc).year`.
- For criterion 1's `401` check, call `client.cookies.clear()` and then `client.get("/api/retirement/solver")` in its own test function so clearing cookies does not affect other tests.
- Create a taxable brokerage account with balance:
  ```python
  acct = client.post(
      "/api/accounts",
      json={"name": "Brokerage", "type": "investment", "tax_treatment": "taxable", "owner": "Shaka"},
  ).json()
  client.post(
      "/api/networth",
      json={"month": f"{Y}-11", "account_id": acct["id"], "balance": 124000.0},
  )
  ```
- Save a retirement plan via `POST /api/retirement` with fields `annual_return_pct`, `inflation_pct`, `state_tax_rate_pct`, `capital_gains_tax_rate_pct`, `taxable_cost_basis_pct`, `healthcare_inflation_pct`, `return_volatility_pct`, `retirement_spending_monthly`, `other_income_monthly`, `rsu_vest_tax_rate_pct`, and `people: [{"name": ..., "birth_year": ..., "retirement_age": ..., "life_expectancy": ..., "contrib_taxable_monthly": ..., "pre_medicare_health_monthly": ...}]`.
- For criterion 4, there is no HTTP endpoint for creating equity grants; insert the unvested grant directly via `db_conn` and commit:
  ```python
  db_conn.execute(
      """INSERT INTO equity_grants (account_id, award_year, grant_price, vested_quantity,
             unvested_quantity, current_value, next_vest_date, as_of_date)
         VALUES (?, ?, 100, 0, 1000, 100000, ?, ?)""",
      (acct["id"], Y - 1, f"{Y + 3}-03-15", f"{Y}-01-01"),
  )
  db_conn.commit()
  ```
- For criterion 7, import `from scripts.seed_demo_db import seed` inside the test function and call `seed(client)`.

## API and data changes

No database schema changes or migrations.

### New endpoint: `GET /api/retirement/solver`

Requires authenticated session cookie (handled by existing `require_session` middleware; returns `401` otherwise).

#### Query parameters

| Parameter | Type | Default | Validation |
|---|---|---|---|
| `target_success_pct` | `int` | `85` | Must be in `{70, 75, 80, 85, 90, 95}`; return `400` otherwise. |
| `min_legacy_real` | `float` | `0.0` | Must be finite (`math.isfinite`) and `>= 0.0`; return `400` otherwise. |

#### Empty state

When `retirement_assumptions` has no row or `retirement_people` is empty, return `200` with JSON `null`.

#### Monte Carlo evaluation with optional legacy floor

Reuse `_prepare_retirement_projection_inputs(row_to_dict(row), people, conn)` so all saved assumptions (linked balances, tax brackets, cost basis, rental income, guardrails, spending smile, Roth conversions, pre-Medicare healthcare, and saved `rsu_vests`) apply identically to `GET /api/retirement`.

Let `base_rows = compute_projection(**projection_kwargs)` and `years = len(base_rows) - 1`.

- When `return_volatility_pct == 0.0`: `mc_runs = 1`, single deterministic return path `[annual_return_pct] * years`.
- When `return_volatility_pct > 0.0`: `mc_runs = MONTE_CARLO_RUNS` (`1000`), generated once with `random.Random(MONTE_CARLO_SEED)` as `[[rng.gauss(annual_return_pct, return_volatility_pct) for _ in range(years)] for _ in range(MONTE_CARLO_RUNS)]` — the exact same paths `run_monte_carlo` uses.
- For each path `returns`, call `mc_rows = compute_projection(**candidate_kwargs, annual_returns=returns, mc_only=True)`. Each element of `mc_rows` is `(year, balance_real, has_shortfall)`.
- A path **succeeds** iff:
  ```python
  (not any(has_shortfall for _, _, has_shortfall in mc_rows)) and (mc_rows[-1][1] >= min_legacy_real)
  ```
  When `min_legacy_real == 0.0`, `mc_rows[-1][1] >= 0.0` is always true, so this matches `run_monte_carlo` path-for-path.
- `success_pct = round(100.0 * successes / mc_runs, 1)`.
- A candidate **meets** target `T` iff `success_pct >= T`.
- **Caching & speed:**
  - Cache solver results with an `@lru_cache` keyed by `(_freeze_projection_value(projection_kwargs), years, annual_return_pct, return_volatility_pct, min_legacy_real, target_success_pct)` (or cache the spending curve separately by `(..., min_legacy_real)` so changing `target_success_pct` among `75..95` reuses the already-solved spending curve).
  - Within a single spending solve across the sensitivity tiers `[85, 75, 95, 80, 90]` (plus `70` if requested), maintain a `known: dict[int, float]` mapping `step_index -> success_pct` so every evaluated spending multiple narrows `[lo, hi]` for every remaining target tier.
  - For interior binary-search probes on earliest retirement age (where only the boolean `success_pct >= target_success_pct` is needed), use exact early termination once `successes >= needed` (guaranteed pass) or `failures > mc_runs - needed` (guaranteed fail), then run one full evaluation on the converged winning age to record its exact `achieved_success_pct`.

#### Solver rules

1. **Drawdown-year check (`has_drawdown_years`)**:
   True iff at least one projected year `i in 1..years` has `survivors` non-empty and every surviving person satisfying `ages[k] > people[k]["retirement_age"]` (independent of whether `retirement_spending_monthly` is set).
2. **Max Safe Monthly Spending (`safe_spending` and `sensitivity_curve`)**:
   - Fixed grid step: `SPENDING_STEP = 50` (`$50/mo` in today's dollars). Safety upper cap: `MAX_SOLVER_SPENDING_MONTHLY = 1_000_000` (`20,000` steps).
   - If `not has_drawdown_years`: return `status: "no_drawdown_years"`, `monthly_amount: null`, `annual_amount: null`, `achieved_success_pct: null`, `delta_vs_current: null`.
   - Evaluate `step = 0` (`$0/mo`). If `success_pct(0) < T`: return `status: "unreachable"`, `monthly_amount: null`, `annual_amount: null`, `achieved_success_pct: success_pct(0)`, `delta_vs_current: null`.
   - Otherwise, find the **largest** integer `k >= 0` (`k <= 20_000`) such that `success_pct(k * 50) >= T` via exponential bracketing from `max(current_spending_step, 20)` followed by upper-bound binary search (`mid = (lo + hi + 1) // 2`).
   - Return `status: "ok"`, `monthly_amount: float(k * 50)`, `annual_amount: float(k * 50 * 12)`, `achieved_success_pct: success_pct(k * 50)`, `delta_vs_current: round(k * 50 - current_spending, 2)` when `current_spending is not None` else `None`.
   - Always populate `sensitivity_curve` in ascending target order `[75, 80, 85, 90, 95]`, setting `is_selected_target = (tier == target_success_pct)`.
3. **Individual Earliest Retirement Age (`earliest_retirement.individual`)**:
   - One entry per person `idx` in `people` order, holding all other people at their saved `retirement_age` and holding `retirement_spending_monthly`, `pre_medicare_health_monthly`, and `rsu_vests` unchanged.
   - If `retirement_spending_monthly is None`: `status: "no_spending_goal"`, `earliest_age: null`, `earliest_year: null`, `delta_years: null`, `achieved_success_pct: null`.
   - Search integer ages `a` in `[current_age, life_expectancy - 1]` (requiring at least 1 retired year before `life_expectancy`).
   - If `current_age > life_expectancy - 1`: `status: "unreachable"`, `earliest_age: null`, `earliest_year: null`, `delta_years: null`, `achieved_success_pct: null`.
   - Check `hi = life_expectancy - 1`. If `success_pct(hi) < target_success_pct`: `status: "unreachable"`, `earliest_age: null`, `earliest_year: null`, `delta_years: null`, `achieved_success_pct: success_pct(hi)`.
   - Otherwise, lower-bound binary search (`mid = (lo + hi) // 2`) for the **smallest** age `a` in `[current_age, life_expectancy - 1]` with `success_pct(a) >= target_success_pct`.
   - Return `status: "ok"`, `earliest_age: a`, `earliest_year: birth_year + a`, `delta_years: a - planned_retirement_age`, `achieved_success_pct: success_pct(a)`.
4. **Joint / Retire Together (`earliest_retirement.joint`)**:
   - When `len(people) < 2`: `joint` is `null`.
   - When `len(people) >= 2`:
     - `current_household_retirement_year = max(p["birth_year"] + p["retirement_age"] for p in people)`.
     - If `retirement_spending_monthly is None`: `status: "no_spending_goal"`, `earliest_year: null`, `delta_years: null`, `achieved_success_pct: null`, `people: []`.
     - Otherwise, test offsets `k` in `[0, max_k]` where `max_k = min(p["life_expectancy"] - 1 - current_age[j] for j, p in enumerate(people))`, setting every person `j`'s `retirement_age = current_age[j] + k` (all people stop working in calendar year `this_year + k`).
     - If `max_k < 0` or `success_pct(max_k) < target_success_pct`: `status: "unreachable"`, `earliest_year: null`, `delta_years: null`, `achieved_success_pct: (None if max_k < 0 else success_pct(max_k))`, `people: []`.
     - Otherwise, lower-bound binary search for the smallest `k` in `[0, max_k]` with `success_pct(k) >= target_success_pct`.
     - Return `status: "ok"`, `earliest_year: this_year + k`, `current_household_retirement_year`, `delta_years: (this_year + k) - current_household_retirement_year`, `achieved_success_pct: success_pct(k)`, and `people: [{"name", "current_age", "planned_age", "earliest_age": current_age[j] + k, "delta_years": (current_age[j] + k) - planned_age}]`.

#### Response schema (`RetirementSolverOut`)

```json
{
  "target_success_pct": 85,
  "allowed_targets": [70, 75, 80, 85, 90, 95],
  "min_legacy_real": 0.0,
  "spending_step": 50,
  "mc_runs": 1000,
  "drawdown_configured": true,
  "has_drawdown_years": true,
  "rsu_vests_preserved": true,
  "pre_medicare_health_active": true,
  "current_plan": {
    "retirement_spending_monthly": 9000.0,
    "success_pct": 53.6,
    "base_success_pct": 53.6,
    "ending_balance_real": 778040.53,
    "household_retirement_year": 2035,
    "people": [
      {
        "name": "Alex",
        "current_age": 50,
        "planned_retirement_age": 58,
        "planned_retirement_year": 2034,
        "life_expectancy": 95,
        "pre_medicare_health_monthly": 900.0
      }
    ]
  },
  "safe_spending": {
    "target_success_pct": 85,
    "status": "ok",
    "monthly_amount": 6800.0,
    "annual_amount": 81600.0,
    "achieved_success_pct": 85.3,
    "delta_vs_current": -2200.0
  },
  "sensitivity_curve": [
    {
      "target_success_pct": 75,
      "status": "ok",
      "monthly_amount": 7450.0,
      "annual_amount": 89400.0,
      "achieved_success_pct": 75.5,
      "delta_vs_current": -1550.0,
      "is_selected_target": false
    }
  ],
  "earliest_retirement": {
    "individual_note": "Individual ages hold the other person's planned retirement age fixed and assume the working spouse's salary covers household living expenses and employer health coverage until they also retire. Pre-Medicare health insurance remains active whenever a person retires before age 65, and all saved RSU vests stay intact.",
    "individual": [
      {
        "name": "Alex",
        "current_age": 50,
        "planned_age": 58,
        "life_expectancy": 95,
        "status": "ok",
        "earliest_age": 65,
        "earliest_year": 2041,
        "delta_years": 7,
        "achieved_success_pct": 86.9
      }
    ],
    "joint": {
      "status": "ok",
      "earliest_year": 2041,
      "current_household_retirement_year": 2035,
      "delta_years": 6,
      "achieved_success_pct": 87.3,
      "people": [
        {
          "name": "Alex",
          "current_age": 50,
          "planned_age": 58,
          "earliest_age": 65,
          "delta_years": 7
        }
      ]
    }
  }
}
```

`pre_medicare_health_active` is `any(p["pre_medicare_health_monthly"] > 0 for p in people)`. `rsu_vests_preserved` is always `True`.

## UI changes

All UI changes live inside `<section id="tab-retirement">` in `frontend/index.html`. No other tabs are modified.

### Placement & read-first layout (`#21`)

Add a new card `<div class="card" id="ret-solver-card">` directly below `#ret-pattern-card` and directly above the `🏖️ Retirement Plan` card (`#retirement-form`). Placing solved outcomes above the 34-field form keeps the Retirement tab read-first while placing **Apply to Plan** right above the inputs it pre-fills.

### Card header & controls (`.ret-solver-header`, `.ret-solver-controls`)

- Heading: `🎯 Safe Spending & Earliest Retirement` with concise subtitle explaining that the solver works the saved plan backwards in today's dollars.
- **Target chance of success** (`#ret-solver-target`): `<select>` with options `70%`, `75%`, `80%`, `85%` (default), `90%`, `95%`. Changing it triggers `loadRetirementSolver()`.
- **Min. legacy floor (today's $)** (`#ret-solver-legacy`): `<input type="number" id="ret-solver-legacy" min="0" step="10000" value="0" placeholder="0">` plus an `Update` button (`#ret-solver-recalc-btn`). Pressing Enter, changing the input, or clicking `Update` triggers `loadRetirementSolver()` (clamping negative or blank input to `0`).
- Loading state (`#ret-solver-loading`): subtle inline `"Solving safe spending and earliest retirement…"` indicator shown during fetches while preventing stale responses via a monotonic `solverFetchSeq` counter.
- Empty state (`#ret-solver-empty`): when no retirement plan is saved, hide `#ret-solver-content` and the controls, destroy any `#retirement-solver-chart` Chart.js instance, and display `"Save a retirement plan above to solve safe spending and earliest retirement dates."`.

### Headline KPI cards (`#ret-solver-kpis`)

Responsive CSS grid (`grid-template-columns: repeat(auto-fit, minmax(220px, 1fr))` on desktop, single column below `640px`). Every dollar amount uses `formatWholeMoney(v, 'USD')` (with `{ showPlus: true }` on signed deltas) and `tabular-nums`:

1. **Max Safe Monthly Spending (`#ret-solver-kpi-spending`)**:
   - Displays `$X,XXX/mo` (`formatWholeMoney`), annual amount (`$XX,XXX/yr`), achieved chance of success (`85.3%`), legacy-floor badge when `min_legacy_real > 0`, and signed delta vs. current plan (`-$2,200/mo vs. current $9,000/mo`, green when `>= 0`, red/amber when `< 0`, `—` when no spending goal is saved).
   - Displays `No retired drawdown years in current plan` when `status === 'no_drawdown_years'` or `Cannot reach X% even at $0/mo` when `status === 'unreachable'`.
   - One-click **Apply to Plan** button (`#ret-solver-apply-spending`, enabled when `status === 'ok'`).
2. **Retire Together (Joint) (`#ret-solver-kpi-joint`, shown when `earliest_retirement.joint != null`)**:
   - Displays calendar year (`2041`), both people's ages (`Alex 65 / Sam 62`), signed year delta vs. current household retirement year (`+6 yrs vs. 2035`, green when `<= 0`, red/amber when `> 0`), and achieved odds (`87.3%`).
   - One-click **Apply to Plan** button (`#ret-solver-apply-joint`, enabled when `status === 'ok'`).
3. **Individual Earliest Retirement (`#ret-solver-kpi-person-{i}`, one card per person)**:
   - Title: `{Name} (Individual)` (or `{Name}` on a 1-person plan).
   - Displays `Age {earliest_age}` (`{earliest_year}`), signed delta vs. planned age (`+7 yrs vs. planned 58`, or `On plan` for `0`), holding-other-spouse subtext on 2+ person plans, and achieved odds (`86.9%`).
   - One-click **Apply to Plan** button (`#ret-solver-apply-person-{i}`, enabled when `status === 'ok'`).
4. **No-spending-goal notice (`#ret-solver-earliest-empty`)**:
   - When `!drawdown_configured`, replaces the Earliest Retirement KPI cards with `"Set a monthly retirement spending goal above and save to solve earliest retirement dates."` while keeping Max Safe Monthly Spending and the Sensitivity Curve visible.
5. **Model assumptions note (`#ret-solver-assumptions-note`)**:
   - Displays `data.earliest_retirement.individual_note` below the KPI cards (for single-person plans, notes pre-Medicare health insurance before age 65 and preserved RSU vests).

### Spending vs. Chance of Success sensitivity curve & table

- **Chart (`#retirement-solver-chart`)** inside `.chart-scroll-wrap > .chart-scroll-inner.chart-scroll-wide`:
  - Local Chart.js linear XY line chart plotting **Monthly Spending (today's $, X-axis)** vs. **Chance of Success (%, Y-axis)** across the reachable points of `sensitivity_curve` (`95% → 90% → 85% → 80% → 75%`), formatted with `formatWholeMoney` / `formatCompactMoney`.
  - Highlights the active `safe_spending` target point with an accent ring and plots the **Current Plan** (`(current_spending, current_success_pct)`) as a distinct reference marker when `drawdown_configured` is true.
  - Tooltips display formatted monthly spending (`$X,XXX/mo`) and chance of success (`XX.X%`).
- **Table (`#ret-solver-table`)** inside `.ret-solver-table-wrap` (`overflow-x: auto`):
  - Columns: `Target Odds`, `Max Safe / mo`, `Annual (today's $)`, `Actual Odds`, `Delta vs. Plan`, `Action`.
  - All numeric cells carry `tabular-nums` and use `formatWholeMoney`.
  - The row with `is_selected_target === true` receives `.is-selected` and `aria-current="true"`.
  - Each reachable row includes a compact `Apply` button that applies that row's `monthly_amount` to `#ret-spending` using the same non-saving highlight helper.

### Apply-to-Plan behavior & lifecycle

- Helper `applySolverInputs(updates, description)`:
  - Clears `.ret-apply-highlight` from any previously highlighted inputs inside `#retirement-form`.
  - Sets `.value` on each targeted input (`#ret-spending`, `#ret-p{i}-retirement_age`, or all `#ret-p{i}-retirement_age` for Joint) and adds `.ret-apply-highlight` (high-contrast accent border + glow).
  - Never submits `#retirement-form` or calls `POST /api/retirement`.
  - Smoothly scrolls the first updated input into view, focuses it, shows a toast (`Applied {description} — click Save & Project to persist.`), and updates `#ret-status` with the same unsaved reminder.
- `submitRetirement()` clears `.ret-apply-highlight` on save and calls `loadRetirementSolver()` after `POST /api/retirement` succeeds. `loadRetirementTab()` calls `loadRetirementSolver()` alongside `loadRetirementStressTests()` and `loadRetirementScenarios()`.

### Mobile layout (`#8`)

- Below `640px` (`@media (max-width: 639px)`): `.ret-solver-controls` stacks cleanly with full-width `>= 44px` touch targets; `#ret-solver-kpis` uses a single column; `.ret-solver-table-wrap` and `.chart-scroll-wrap` contain horizontal overflow strictly inside `#ret-solver-card` so the page never scrolls sideways.

## Planner's choices the owner can change

1. **Exact `MONTE_CARLO_RUNS = 1000` parity vs. faster `200`-run approximation:** The solver runs all `1,000` deterministic-seed Monte Carlo paths so that `current_plan.success_pct` matches the Retirement headline card to the exact tenth of a percent (`53.6%` on the demo plan) and clicking **Apply to Plan → Save & Project** guarantees the headline card reaches the exact reported `achieved_success_pct` (`85.3%` / `87.3%`). Cold uncached load on the 48-year demo household takes ~6–8s asynchronously in the background (cached across repeat queries and target switches). Switching to `200` runs would cut cold latency to ~2s, but an applied value could occasionally land ~1% below the target on the 1,000-run headline card.
2. **Joint / Retire Together = same calendar year (`current_age + k`) vs. preserving the current gap between planned retirement ages (`planned_age + delta`):** Joint solves for the earliest calendar year when both spouses stop working together (e.g., demo `2041`: Alex `65` / Sam `62`, `87.3%`). Preserving the 1-year gap in the demo plan (`planned_age + delta`) would give Alex `64` (`2040`) / Sam `62` (`2041`, `87.2%`), where they stop working in different years.
3. **Flooring Max Safe Monthly Spending to `$50/mo` multiples:** Choosing the largest `$50/mo` multiple that achieves `>= target_success_pct` guarantees the headline target is genuinely met after applying. Rounding to the nearest `$50` (including up) could yield `84.5%` on an `85%` target.
4. **Solving Max Safe Monthly Spending even when `retirement_spending_monthly` is blank:** Leaving the spending input blank still computes Max Safe Monthly Spending and the 5-tier sensitivity curve (while showing a prompt for Earliest Retirement, which requires a spending goal). Requiring a spending goal for the entire card (like Stress Tests `#25`) would simplify empty-state handling at the cost of hiding safe-spending guidance for first-time plan setup.
5. **Requiring at least 1 retired year (`max_age = life_expectancy - 1`) for Earliest Retirement:** Caps testable retirement ages at `life_expectancy - 1` so a plan that cannot fund even one retired year reports `"unreachable"` instead of claiming `100%` success by retiring at `life_expectancy` (zero drawdown years).
6. **Card placement directly above the `🏖️ Retirement Plan` form:** Keeps `#tab-retirement` read-first (`#21`) and puts **Apply to Plan** right above the form fields it pre-fills. Moving it below `🧪 Stress Tests` would group all exploratory tools at the bottom instead.

## Risks for the reviewer

- **Path-count / seed mismatch with `GET /api/retirement`:** Generating paths with a different seed, draw order, or run count than `run_monte_carlo` (`MONTE_CARLO_SEED = 20261206`, `MONTE_CARLO_RUNS = 1000`) will make `current_plan.success_pct` disagree with `GET /api/retirement` and break Apply-to-Plan parity.
- **Rounding direction on `$50/mo` binary search:** Using lower-bound binary search `(lo + hi) // 2` instead of upper-bound `(lo + hi + 1) // 2` for Max Safe Monthly Spending causes an infinite loop or off-by-`$50` error; conversely, using upper-bound on Earliest Retirement Age finds the *latest* instead of *earliest* age.
- **False `100%` success when `retirement_age == life_expectancy`:** In `compute_projection`, `working = ages[k] <= retirement_age`, so `retirement_age == life_expectancy` produces zero drawdown years and zero shortfall even with `$0` balance. The solver must both guard `has_drawdown_years` for spending and cap testable retirement ages at `life_expectancy - 1`.
- **Legacy floor check on `mc_only=True` output:** `mc_rows[-1][1]` is already `balance_real` (`round(total / cum_infl[years], 2)`). Checking nominal `balance` instead of `balance_real`, or ignoring `has_shortfall` when `min_legacy_real > 0`, would misclassify paths that dipped into shortfall mid-plan or violate today's-dollars semantics.
- **Mutating shared `people` dicts or dropping `rsu_vests`:** Modifying `projection_kwargs["people"]` in place during age binary searches will corrupt later searches or the LRU cache key. Copy person dicts per candidate and pass `rsu_vests` untouched.
- **Early-termination off-by-one against `round(100.0 * s / runs, 1)`:** For `runs = 1000` and integer `target_success_pct`, `needed` is exact (`target_success_pct * 10`), but computing `needed` via float truncation without verifying `round(100.0 * needed / runs, 1) >= target_success_pct` can disagree with full evaluation by one path.
- **Stale async UI updates & unintended auto-save:** Rapidly changing target odds or legacy floor without a sequence guard (`solverFetchSeq`) can render an older slow response over a newer one. Clicking **Apply to Plan** must never call `submitRetirement()` or `POST /api/retirement`.
- **Person-index mapping on Apply to Plan:** `#ret-p{i}-retirement_age` depends on the current DOM order of `#ret-people .ret-person`. Match by `card.dataset.name` (falling back to index) so applying an individual age always targets the right person even if people are reordered.
