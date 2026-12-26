# 023: Lifetime income and tax chart

Issue: #23 · Status: Draft · Planner model: Gemini 4 Neon (High) (Google)

## Goal

The Retirement tab gains a Boldin-style **Lifetime Income & Taxes** chart that plots each projected year's spendable cash inflows stacked by source against a single total outflow line (living spending, healthcare, taxes, and early-withdrawal penalties), with separate optional hatched bars for non-spendable Roth conversions and clear visual highlighting on any shortfall year. This turns the numbers already buried inside the collapsed year-by-year table into an immediate visual check of how retirement spending and taxes are funded across the household's lifespan, in today's dollars or nominal dollars, across all plan years or retirement years only.

## Non-goals

- No change to the retirement projection math, tax brackets, RMD schedule, withdrawal order, Roth conversion rules, RSU vesting logic, or Monte Carlo engine. Existing fields on `RetirementProjectionYear`, `RetirementSummary`, and `MonteCarloResult` keep their exact current values.
- No modeling of pre-retirement work salaries or working-year living expenses. The retirement engine deliberately does not model salaries (while anyone is working, their paycheck is assumed to cover living costs and employer health coverage). Accumulation years show only the flows the engine actually models: after-tax RSU vests, early Social Security or RMDs if triggered while a spouse works, and their taxes.
- No new database tables, columns, migrations, or changes to `scripts/seed_demo_db.py`.
- No new API endpoints; the chart reads from the existing `GET /api/retirement` and `POST /api/retirement` responses.
- No changes to the existing `Projection` stacked-area balance chart (`#retirement-line-chart`), the collapsed `Year-by-year detail` table, the headline stat boxes, or any other tab.
- No browser test tooling.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`), which is the year of `projection[0]`. Projection row `i` (`i >= 1`) is year `Y + i`, whose start-of-year inflation factor is `t = (1 + inflation_pct / 100) ** (i - 1)`.

"API and data changes" specifies the exact field formulas. "Test setup" shows how to build the plans named below.

### API (stage 3 writes the acceptance tests for these)

1. **Given** a one-person plan (Shaka, age 50, retires at 60, life expectancy 65, 0% return, 0% inflation, 0% state tax, no spending goal, and no linked accounts / `$0` manual balance), **when** saved with `POST /api/retirement` and read with `GET /api/retirement`, **then** in both responses every row of `projection` contains the keys `living_spending`, `total_spendable_income`, `total_outflow`, `total_spendable_income_real`, and `total_outflow_real`, and row `0` (`year == Y`) has all five equal to `0.0`. **When** the session cookie is cleared, **then** `GET /api/retirement` returns `401`.
2. **Given** Shaka (age 60, retires at 60, life expectancy 65, `pre_medicare_health_monthly: 500`, no SS), a taxable brokerage account with `$200,000` (`taxable_cost_basis_pct: 50`, `capital_gains_tax_rate_pct: 20`, `healthcare_inflation_pct: 0`, 0% return, 0% inflation, 0% state tax), and `retirement_spending_monthly: 2000`, **when** the plan is saved and read, **then** row `1` (`year == Y + 1`, `phase == "drawdown"`) has `living_spending == 24000.0`, `healthcare == 6000.0`, `need == 30000.0`, `taxes == 3333.33`, `capital_gains_tax == 3333.33`, `total_outflow == 33333.33`, `total_spendable_income == 33333.33`, `total_outflow_real == 33333.33`, and `total_spendable_income_real == 33333.33` (confirming neither `healthcare` nor `capital_gains_tax` is double-counted in `total_outflow`).
3. **Given** Shaka (age 57, retires at 57, life expectancy 60, no SS), a pre-tax retirement account with `$100,000` (0% return, 0% inflation, 0% state tax), `retirement_spending_monthly: 1500`, and `other_income_monthly: 500`, **when** the plan is saved and read, **then**:
   - row `1` (`year == Y + 1`, age 58, early-withdrawal penalty active) has `living_spending == 18000.0`, `other_income == 6000.0`, `withdrawal_pretax == 13737.5`, `taxes == 363.75`, `penalties == 1373.75`, `total_spendable_income == 19737.5`, and `total_outflow == 19737.5`;
   - row `3` (`year == Y + 3`, age 60, penalty-free) has `penalties == 0.0`, `withdrawal_pretax == 12211.11`, `taxes == 211.11`, `total_spendable_income == 18211.11`, and `total_outflow == 18211.11`.
4. **Given** Shaka (age 64, retires at 64, life expectancy 70, no SS), a pre-tax retirement account with `$200,000` and a taxable brokerage account with `$100,000` (`taxable_cost_basis_pct: 100`, 0% return, 0% inflation, 0% state tax), `retirement_spending_monthly: 1000`, `roth_conversion_strategy: "fixed"`, and `roth_conversion_annual: 50000`, **when** the plan is saved and read, **then** row `1` (`year == Y + 1`) has `roth_conversion == 50000.0`, `withdrawal_taxable == 15820.0`, `taxes == 3820.0`, `living_spending == 12000.0`, `total_spendable_income == 15820.0` (excluding the non-spendable `$50,000` conversion), and `total_outflow == 15820.0`.
5. **Given** two separate scenarios with 0% return, 0% inflation, 0% state tax, and `taxable_cost_basis_pct: 100`:
   - **Shortfall + Roth withdrawal**: Shaka (age 65, retires at 65, life expectancy 68, `ss_claim_age: 65`, `ss_monthly_benefit: 500`), `$10,000` taxable brokerage, `$5,000` Roth IRA, and `retirement_spending_monthly: 2000`, **when** saved and read, **then** row `1` has `ss_income == 6000.0`, `withdrawal_taxable == 10000.0`, `withdrawal_roth == 5000.0`, `shortfall == 3000.0`, `total_spendable_income == 21000.0`, and `total_outflow == 24000.0` (`total_outflow - total_spendable_income == shortfall`); and row `2` has `ss_income == 6000.0`, `shortfall == 18000.0`, `total_spendable_income == 6000.0`, and `total_outflow == 24000.0`.
   - **RMD surplus**: Shaka (age 74, retires at 65, life expectancy 76, no SS), `$246,000` pre-tax IRA, and `retirement_spending_monthly: 500`, **when** saved and read, **then** row `1` (age 75) has `rmd == 10000.0`, `taxes == 0.0`, `living_spending == 6000.0`, `total_spendable_income == 10000.0`, and `total_outflow == 6000.0` (`total_spendable_income > total_outflow` by the `$4,000` reinvested surplus).
6. **Given** Shaka (age 50, retires at 60, life expectancy 65, 0% return, 0% inflation, 0% state tax, `rsu_vest_tax_rate_pct: 40`, no spending goal) and one unvested equity grant of `$10,000` with `next_vest_date` `{Y+1}-03-15`, **when** the plan is saved and read, **then** row `1` (`year == Y + 1`, `phase == "accumulation"`) has `rsu_vest_after_tax == 6000.0`, `taxes == 4000.0`, `living_spending == 0.0`, `total_spendable_income == 6000.0`, `total_outflow == 4000.0`, `total_spendable_income_real == 6000.0`, and `total_outflow_real == 4000.0`; and row `2` has all five new fields equal to `0.0`.
7. **Given** Shaka (age 64, retires at 64, life expectancy 70, `ss_claim_age: 65`, `ss_monthly_benefit: 1000`), `$500,000` taxable brokerage (`taxable_cost_basis_pct: 100`, 0% return, `inflation_pct: 10.0`, 0% state tax, 0% capital gains tax), `retirement_spending_monthly: 2000`, and `other_income_monthly: 500`, **when** the plan is saved and read, **then**:
   - row `1` (`t = 1.0`) has `living_spending == 24000.0`, `total_spendable_income == 24000.0`, `total_outflow == 24000.0`, `total_spendable_income_real == 24000.0`, and `total_outflow_real == 24000.0`;
   - row `3` (`t = 1.1 ** 2 = 1.21`) has `living_spending == 29040.0`, `total_spendable_income == 29040.0`, `total_outflow == 29040.0`, `total_spendable_income_real == 24000.0`, and `total_outflow_real == 24000.0` (deflating start-of-year flows by `infl ** (i - 1)` so today's-dollar amounts round-trip to the entered inputs).
8. **Given** a database filled by the demo seed (`scripts/seed_demo_db.py`), **when** `GET /api/retirement` is requested, **then**:
   - `projection` has 49 rows (`projection[0]` has all five new fields equal to `0.0`; `projection[1:10]` are 9 accumulation years; `projection[10:]` are 39 drawdown years);
   - row `1` (`Y+1`, accumulation) has `total_spendable_income == 18000.0`, `total_outflow == 12000.0`, `total_spendable_income_real == 18000.0`, and `total_outflow_real == 12000.0`;
   - row `10` (`Y+10`, first drawdown year) has `living_spending == 134877.2`, `total_spendable_income == 194828.62`, `total_outflow == 194828.62`, `total_spendable_income_real == 156004.8`, and `total_outflow_real == 156004.8` (each within `$0.01`);
   - every drawdown row `i >= 10` has `abs(total_spendable_income - total_outflow) <= 0.01`, `abs(total_spendable_income_real - total_outflow_real) <= 0.01`, and `abs(living_spending / (1.025 ** (i - 1)) - 108000.0) <= 0.02`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8123`, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a criterion says otherwise. The years in parentheses are for a database seeded in 2026 (`Y = 2026`).

9. **Given** the user has signed in on the demo database, **when** they open the Retirement tab, **then** directly below the `Projection` card and above the collapsed `Year-by-year detail` card appears a **Lifetime Income & Taxes** card with a Chart.js canvas (`#retirement-income-tax-chart`), `Today's $` and `All plan years` active by default, no shortfall callout banner, and no `Show Roth conversions` checkbox (because the demo plan has conversions off). The chart plots all 48 projected years (`2027`–`2074`) with stacked spendable cash bars by source (showing RSU vests in `2027`–`2028`, Taxable withdrawals in early retirement, Pre-tax withdrawals through mid-retirement, Social Security starting at Alex 67 and stepping up at Sam 67, RMDs starting at Alex 75, and Roth withdrawals in later years) against a single high-contrast `Total outflow` line that tracks the top of the spendable bars throughout funded retirement years, plus a legend and explanatory note naming today's dollars, all plan years, and unmodeled pre-retirement salaries.
10. **Given** the Retirement tab on the demo database, **when** the user toggles the Lifetime Income & Taxes card from `Today's $` to `Nominal $`, **then** `Nominal $` becomes active, the bars and `Total outflow` line visibly rise with inflation (the final year `2074` reaches ~$346K instead of ~$108K), and the note updates to `Nominal dollars.` **When** the user toggles back to `Today's $`, **then** the inflation-adjusted view (~$108K in `2074`) returns; toggling this card does not change the `Projection` balance chart's `Show nominal dollars` checkbox.
11. **Given** the Retirement tab on the demo database (`Today's $`), **when** the user toggles from `All plan years` to `Retirement years`, **then** `Retirement years` becomes active and the chart crops to the 39 drawdown years (`2036`–`2074`), removing the `2027`–`2035` accumulation years while keeping each year deflated by its original plan offset (`2036` remains ~$156K in today's dollars, not reset to nominal ~$195K). **When** toggled back to `All plan years`, **then** all 48 years including the `2027`–`2028` RSU bars return.
12. **Given** the Retirement tab on the demo database (`Today's $`), **when** the user hovers year `Y+10` (`2036`, Alex 60 / Sam 57) and year `Y+25` (`2051`, Alex 75 / Sam 72) on the Lifetime Income & Taxes chart, **then** the tooltip shows the year and ages, each non-zero spendable income source plus total spendable income, and the outflow breakdown:
    - for `2036`: `Living spending` `$108,000`, `Healthcare` `$26,831`, `Taxes` `$21,173`, and `Total outflow` `$156,005`;
    - for `2051`: `Living spending` `$108,000`, `Taxes` `$11,864` (`12%` federal bracket), and `Total outflow` `$119,864` (with `Healthcare` omitted because it is `$0`), plus Social Security `$63,600`, RMDs `$25,644`, and Pre-tax withdrawals `$30,621`.
13. **Given** the Retirement tab on the demo database, **when** the user changes Roth conversions Strategy to `Fill up a tax bracket each year` (`22% bracket`) and clicks `Save & Project`, **then** the `Show Roth conversions` checkbox appears in the Lifetime Income & Taxes card (checked by default) and the chart draws Roth conversions as a separate hatched bar series beside the spendable cash stack (not stacked on top of spendable cash, so `Total outflow` still tracks the spendable bar top while stepping up for conversion taxes). **When** the user unchecks `Show Roth conversions`, **then** the hatched conversion bars are hidden while the spendable bars and `Total outflow` line remain; rechecking restores them.
14. **Given** the Retirement tab on the demo database (with Roth conversions set back to `No conversions`), **when** the user sets `Retirement spending per month (today's $)` to `18000` and clicks `Save & Project`, **then** the Lifetime Income & Taxes card shows a red shortfall callout banner naming the count of shortfall years (`31`) and first shortfall year (`2044`), every shortfall year (`2044`–`2074`) is highlighted on the chart with a translucent red vertical band and a red point marker on the `Total outflow` line (which sits above the shorter spendable cash bar), and hovering a shortfall year displays the `Shortfall` amount in the tooltip.
15. **Given** a server started on a checkout with no database (with `FINANCE_PIN_SHAKA=demo` set so login works, and no saved retirement plan), **when** the user signs in and opens the Retirement tab, **then** the Lifetime Income & Taxes card displays `Save a retirement plan above to see lifetime income and taxes.` with no `$0`, `NaN`, `null`, or `undefined`, and no empty/broken chart canvas visible.
16. **Given** the demo database in a 390 px wide window, **when** the Retirement tab is open, **then** the Lifetime Income & Taxes card header toggles wrap cleanly without clipping or overlap, the chart fits inside its card, and the page does not scroll sideways.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a fresh temporary database, and `db_conn`, a `sqlite3` connection to that same database. Go through the HTTP API with `client`; do not import from `backend.main` at module level. For the `401` check in criterion 1, call `client.cookies.clear()` and call `client.get("/api/retirement")`.
- Compute `Y = datetime.now(timezone.utc).year`.
- Create an account with balance:
  - `acct = client.post("/api/accounts", json={"name": "Brokerage", "type": "investment", "tax_treatment": "taxable", "owner": "Shaka"}).json()` (use `type: "retirement"` with `tax_treatment: "pretax"` or `"roth"` for 401(k)/IRA accounts).
  - `client.post("/api/networth", json={"month": "2026-11", "account_id": acct["id"], "balance": 100000.0})`.
- Insert an equity grant for criterion 6 using `db_conn` and commit (no API endpoint creates grants):
  ```sql
  INSERT INTO equity_grants (account_id, award_year, grant_price, vested_quantity,
      unvested_quantity, current_value, next_vest_date, as_of_date)
  VALUES (?, ?, 1, 0, 100, 10000.0, ?, '2026-12-01')
  ```
  passing `(acct["id"], Y - 1, f"{Y + 1}-03-15")`.
- Save a retirement plan with `POST /api/retirement` (returns `200` with the same shape as `GET /api/retirement`):
  ```python
  client.post(
      "/api/retirement",
      json={
          "annual_return_pct": 0.0,
          "inflation_pct": 0.0,
          "state_tax_rate_pct": 0.0,
          "capital_gains_tax_rate_pct": 0.0,
          "taxable_cost_basis_pct": 100.0,
          "healthcare_inflation_pct": 0.0,
          "return_volatility_pct": 0.0,
          "retirement_spending_monthly": None,
          "other_income_monthly": 0.0,
          "people": [
              {"name": "Shaka", "birth_year": Y - 50, "retirement_age": 60, "life_expectancy": 65}
          ],
      },
  )
  ```
  Each person object also accepts `ss_claim_age`, `ss_monthly_benefit`, and `pre_medicare_health_monthly`. Pass `roth_conversion_strategy: "fixed"` and `roth_conversion_annual: 50000` for criterion 4, and `rsu_vest_tax_rate_pct: 40` for criterion 6.
- For criterion 8, fill the test database with `from scripts.seed_demo_db import seed` and `seed(client)` imported inside the test function.
- The five new fields (`living_spending`, `total_spendable_income`, `total_outflow`, `total_spendable_income_real`, `total_outflow_real`) do not exist yet; read them with `row.get(...)` or assert key presence first so tests fail on assertions rather than `KeyError`.

## API and data changes

### `GET /api/retirement` and `POST /api/retirement`

Add five lightweight numeric fields (default `0.0`, rounded to cents from unrounded values inside `compute_projection`) to `RetirementProjectionYear`:

| Field | Meaning | Formula for row `i >= 1` (`t = (1 + inflation_pct / 100) ** (i - 1)`) | Row `0` |
|---|---|---|---|
| `living_spending` | Non-healthcare retirement spending (nominal) | `round(living_spending_raw, 2)` where `living_spending_raw = retirement_spending_monthly * 12 * t * smile * cut` in drawdown, else `0.0` (so `need = living_spending_raw + healthcare`) | `0.0` |
| `total_spendable_income` | Spendable cash inflows for the year (nominal), excluding `roth_conversion` and `contributions` | `round(ss + other + rmd_total + (rsu_vest - rsu_tax) + wd_taxable + wd_pretax + wd_roth, 2)` | `0.0` |
| `total_outflow` | Total spending, healthcare, taxes, and penalties for the year (nominal) | `round(need + taxes + penalties, 2)` (equivalently `living_spending_raw + healthcare + taxes + penalties`; `taxes` already includes `capital_gains_tax`, conversion tax, and `rsu_tax`) | `0.0` |
| `total_spendable_income_real` | `total_spendable_income` in today's dollars | `round(total_spendable_income_raw / t, 2)` | `0.0` |
| `total_outflow_real` | `total_outflow` in today's dollars | `round(total_outflow_raw / t, 2)` | `0.0` |

Notes:
- Compute `living_spending_raw` directly (not by subtracting rounded `healthcare` from rounded `need`), and set `need = living_spending_raw + healthcare` so `living_spending + healthcare == need` without floating-point negative zeros.
- `mc_only=True` in `compute_projection` remains untouched and skips building row dicts, so Monte Carlo performance is unchanged.
- All existing fields on `RetirementProjectionYear`, `RetirementSummary`, and `MonteCarloResult` keep their exact names and values.

### Data

No database tables, no columns, and no migrations.

## UI changes

All changes are on the **Retirement** tab in `frontend/index.html`.

### New card: `💵 Lifetime Income & Taxes`

Placed directly below the `📈 Projection` card and directly above the collapsed `Year-by-year detail` card.

**Header & controls** (flex row, wrapping cleanly on narrow viewports):
- Heading: `💵 Lifetime Income & Taxes`
- **Dollar basis toggle** (`role="group"` segmented buttons): `Today's $` (default, `aria-pressed="true"`) and `Nominal $` (`aria-pressed="false"`). Independent from the balance chart's `#ret-nominal` checkbox.
- **Year range toggle** (`role="group"` segmented buttons): `All plan years` (default, `aria-pressed="true"`) and `Retirement years` (`aria-pressed="false"`).
- **Roth conversions toggle** (checkbox `Show Roth conversions`): hidden when no row in `projection.slice(1)` has `roth_conversion > 0`; shown and checked by default whenever the plan produces any Roth conversion (preserving the user's manual uncheck across dollar/range toggles on the same plan, and resetting to checked when a newly saved plan turns conversions on from zero).

**Shortfall callout banner** (above the canvas, hidden when no displayed row has `shortfall > 0`):
- Red/warning styled banner summarizing shortfall years in the currently displayed range and dollar basis, e.g.:
  `⚠️ Shortfall in {N} years starting {firstYear} — largest yearly gap {fmt0(maxShortfall)} ({basisLabel}).`

**Empty states** (hiding the canvas and destroying any existing Chart.js instance on `#retirement-income-tax-chart`):
- No saved plan (`!data` or `projection.length <= 1`): `Save a retirement plan above to see lifetime income and taxes.`
- `Retirement years` selected when no row in `projection.slice(1)` has `phase === 'drawdown'`: `No retirement years in this plan.`

**Chart (`#retirement-income-tax-chart`, Chart.js v4 mixed bar + line via `renderChart`)**:
- **Rows plotted**: `projection.slice(1)` for `All plan years`, or `projection.slice(1).filter(r => r.phase === 'drawdown')` for `Retirement years`.
- **X-axis labels**: `${row.year} (${rowAges(data, row).join('/')})`, matching the balance chart, with `maxTicksLimit: 12`.
- **Dollar scaling**: `const infl = 1 + data.inflation_pct / 100; const baseYear = data.projection[0].year; const flowScale = row => nominal ? 1 : 1 / Math.pow(infl, Math.max(0, row.year - baseYear - 1));` — anchored to `row.year - baseYear - 1` so filtering to `Retirement years` never shifts the inflation exponent.
- **Spendable cash stacked bar datasets** (all `type: 'bar'`, `stack: 'spendable'`, `order: 2`, sharing the Retirement tab's bucket color language):
  1. `Social Security`: `row.ss_income * flowScale(row)` (`#64d2ff`)
  2. `Other income / RSUs`: `(row.other_income + row.rsu_vest_after_tax) * flowScale(row)` (`#1abc9c`)
  3. `RMDs`: `row.rmd * flowScale(row)` (`#9b59b6`)
  4. `Taxable withdrawals`: `row.withdrawal_taxable * flowScale(row)` (`#3498db`)
  5. `Pre-tax withdrawals`: `row.withdrawal_pretax * flowScale(row)` (`#f39c12`)
  6. `Roth withdrawals`: `row.withdrawal_roth * flowScale(row)` (`#2ecc71`)
- **Separate Roth conversions bar dataset** (included only when the plan has `roth_conversion > 0` AND `Show Roth conversions` is checked):
  - `Roth conversions (non-spendable)`: `type: 'bar'`, `stack: 'conversions'`, `order: 2`, `row.roth_conversion * flowScale(row)`, rendered with a diagonal-hatch `CanvasPattern` (`#bf5af2` stripes over dark transparent background) and `#bf5af2` border so it sits beside the spendable stack rather than stacking on top of spendable cash.
- **Total outflow line dataset** (`type: 'line'`, `stack: 'outflow'`, `order: 1`):
  - `Total outflow`: `(nominal ? row.total_outflow : row.total_outflow_real)`, crisp light stroke (`#f2f2f7`, `borderWidth: 2.5`, `fill: false`, `tension: 0.15`), `pointRadius: row.shortfall > 0 ? 5 : 0`, `pointHoverRadius: 5`, `pointBackgroundColor: '#ff453a'`, `pointBorderColor: '#ffffff'`, `pointBorderWidth: 1.5`.
- **Scales**: `x: { stacked: false, ticks: { maxTicksLimit: 12 } }` and `y: { stacked: true, beginAtZero: true, ticks: { callback: v => fmtShort(v) } }`. Because `x.stacked` is `false` and the three stack IDs (`'spendable'`, `'conversions'`, `'outflow'`) are distinct, spendable sources stack vertically, Roth conversions sit beside them as a separate hatched bar, and the `Total outflow` line plots unstacked at its true y-value.
- **Shortfall background plugin** (inline Chart.js plugin in `beforeDatasetsDraw`): for every displayed row with `row.shortfall > 0`, shades that year's column from `chartArea.top` to `chartArea.bottom` with `rgba(255, 69, 58, 0.16)`.
- **Hover tooltip** (`interaction: { mode: 'index', intersect: false }`):
  - Title: `${row.year} (${livingAges})` (using `rowAges`, matching the balance chart).
  - Body (showing each non-zero spendable source, breaking out `Other income` and `RSUs (after tax)` separately when non-zero, followed by `Total spendable income`; then `Total outflow` and its non-zero components: `Living spending`, `Healthcare`, `Taxes` with `(${row.federal_marginal_rate}% bracket)` in drawdown years when `federal_marginal_rate > 0`, and `Penalties`; plus `⚠️ Shortfall` when `row.shortfall > 0`, `Surplus reinvested` when `row.shortfall === 0 && row.rsu_vest_after_tax === 0 && spendable - outflow >= 0.5`, and `Roth conversion (non-spendable)` when `row.roth_conversion > 0`).
- **Explanatory note (`#ret-income-chart-note`)** below the canvas:
  - Names the age order (`Ages shown as {names}.`), current dollar basis (`Today's dollars (${data.inflation_pct}% inflation).` or `Nominal dollars.`), current range (`All plan years.` or `Retirement years only.`), and brief legend guidance (noting that pre-retirement salaries/living expenses are not modeled when accumulation years are shown, that hatched bars are non-spendable Roth conversions when shown, and prompting to set a monthly spending goal when `!data.summary.drawdown_configured`).
- **Wiring**: `loadRetirementTab()` renders the empty state when `data` is `null`; `renderRetirementProjection(data)` calls `renderRetirementIncomeTaxChart(data)` so saving the form (`submitRetirement`) refreshes both charts immediately.

## Planner's choices the owner can change

1. **Start-of-year deflation (`infl ** (i - 1)`) for Today's Dollars flows.** `compute_projection` inflates every annual flow by `t = infl ** (i - 1)` because flows happen at the start of each projected year, whereas `balance_real` and `summarize_projection` divide by `infl ** i` (end of year). Deflating flows by `infl ** (i - 1)` makes entered monthly spending (`$9,000/mo` = `$108,000/yr`), Social Security, and fixed conversions round-trip to the exact today's-dollar amounts the household entered. Switching to `infl ** i` would match `summarize_projection.lifetime_taxes_real` (2.5% lower at 2.5% inflation) but would show `$108,000/yr` constant spending as `$105,366/yr` in today's dollars.
2. **Independent dollar-basis toggle on the new card.** The Lifetime Income & Taxes card has its own `Today's $` / `Nominal $` toggle rather than sharing the `Projection` balance chart's `Show nominal dollars` checkbox, so the household can toggle directly next to the chart they are reading without scrolling back up. Sharing one page-wide toggle would keep both charts synchronized at all times.
3. **Roth conversions toggle is shown and checked by default only when conversions are active.** When the plan's Roth conversion strategy produces conversions (`roth_conversion > 0`), the separate hatched series appears immediately with a `Show Roth conversions` checkbox to hide/show it; when conversions are off (`strategy == "none"`), the checkbox and empty series are omitted to avoid clutter. The alternative is showing an always-present toggle even when all conversion values are zero, or defaulting it to unchecked when conversions are on.
4. **Other income and RSU after-tax share one stacked bar series (`Other income / RSUs`) and split in the tooltip.** Combining them keeps the bar legend to six clean spendable sources (matching the owner's grouping) while still showing exact separate lines in the hover tooltip when both occur. Giving RSUs a seventh bar series would add another legend entry that is zero in almost all retirement years.
5. **Placed between the `Projection` balance chart and the collapsed `Year-by-year detail` table, skipping row `0`.** Row `0` is today's balance snapshot with zero flows, so starting at `projection[1]` (`Y + 1`) matches the year-by-year table directly below. Including row `0` would add a blank leading bar for the current year.
6. **Card stays lightweight with no extra summary-metric strip.** The card shows the chart, controls, note, and conditional shortfall banner (matching the `Projection` balance chart card) rather than repeating lifetime tax totals that already appear in the comparison cards above. Adding a 4-box total strip would give quick range sums at the cost of extra vertical height and a 2.5% basis difference vs. the end-of-year `lifetime_taxes_real` figure in the comparison tables.

## Risks for the reviewer

- **Healthcare double-counting.** In `compute_projection`, `need` ALREADY includes `healthcare`. Computing `total_outflow` as `need + healthcare + taxes + penalties` would double-count pre-Medicare health insurance. `living_spending` must be `need - healthcare` (computed directly before summing `need = living_spending + healthcare`), and `total_outflow` must be `need + taxes + penalties`.
- **Capital gains tax and RSU tax double-counting.** In `compute_projection`, `taxes` ALREADY includes `capital_gains_tax` (`taxes += w * gain_share * cg_tax_rate`), Roth conversion tax (`taxes += conversion_tax`), and RSU vest sell-to-cover tax (`taxes += rsu_tax`). Adding `capital_gains_tax` on top of `taxes` would double-count it.
- **Roth conversion inflation of spendable cash.** `roth_conversion` is a pre-tax-to-Roth transfer, NOT spendable cash. It must be excluded from `total_spendable_income` AND placed on a separate Chart.js `stack: 'conversions'` (never `stack: 'spendable'`) so spendable cash bars still align 1:1 with `Total outflow` in funded years.
- **Chart.js mixed bar + line stacking trap.** In Chart.js v4, setting `scales.x.stacked = true` causes distinct bar stacks (`'spendable'` and `'conversions'`) to overlap at the same x coordinate, and omitting a distinct `stack` on the `Total outflow` line when `scales.y.stacked = true` can misplace the line. Verify `x.stacked = false`, `y.stacked = true`, and three distinct stack IDs (`'spendable'`, `'conversions'`, `'outflow'`), and visually confirm on the demo data that the white line sits flush on top of the spendable bars in funded years.
- **Inflation exponent drift when filtering to `Retirement years`.** If the frontend deflates row `j` of the filtered array using `Math.pow(infl, j)` instead of `row.year - data.projection[0].year - 1`, toggling to `Retirement years` will shift every real-dollar bar by 9+ years of inflation. Criterion 11 checks this specifically.
- **Canvas hatch pattern memory / dark-mode readability.** Creating a diagonal-hatch `CanvasPattern` via a small offscreen `<canvas>` must work offline with zero external libraries (see `tests/test_page_works_offline.py`), render legibly against `#1c1c1e`, and fall back cleanly to a translucent fill if `createPattern` returns `null`.
- **Monte Carlo performance and `mc_only=True` parity.** `tests/test_performance_invariants.py` checks that `mc_only=True` matches full `compute_projection` and runs fast. Keep the new fields strictly inside the non-`mc_only` row dict construction and do not alter any existing calculation or rounding path.
- **Empty state & Chart.js teardown.** Switching to an empty state (no plan saved, or `Retirement years` on a plan with no drawdown years) must destroy any existing Chart.js instance on `#retirement-income-tax-chart` before hiding the canvas, and must not throw if `Chart` is unavailable.
- **No unintended edits to existing tests or retirement math.** All existing retirement tests (`tests/test_retirement_drawdown.py`, `tests/test_retirement_tax_aware.py`, `tests/test_performance_invariants.py`, `tests/acceptance/test_001_rsu_markers.py`) must continue passing unchanged.
