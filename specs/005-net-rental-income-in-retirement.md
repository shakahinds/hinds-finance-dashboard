# 005: Count net rental income as retirement income

Issue: #5 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

The household's Rental tab data feeds the Retirement projection live instead of requiring a stale manual copy into "Other income". Both **Configured Run-Rate** (target rent minus active scheduled operating costs and mortgage) and **Trailing 12-Month Actual** net rental cash flow are computed and displayed side by side in USD, with a toggleable **"Include Net Rental Income"** line item (defaulting to configured run-rate and enabled automatically whenever net rental is positive), configurable growth rate (defaulting to plan inflation), ordinary-income tax treatment with an optional **Taxable %** depreciation shield, negative-cash-flow clamping to `$0` with warning badges, optional end age, and a dedicated **Net rental income** series on the **Lifetime Income & Taxes** chart.

## Non-goals

- No modeling of rental property sale proceeds, capital gains / depreciation recapture upon sale, or equity release when `End rental income at age` is reached. Ending rental income simply zeroes out projected net rental cash flow starting at that age.
- No modeling of mortgage payoff mid-retirement (automatic step-up in net rental cash flow when a mortgage ends); the household models that either by adjusting fixed costs or using future life-event features (#16).
- No modeling of IRS passive-activity loss rules, NIIT (3.8%), IRMAA, or actual Schedule E Line 18 depreciation schedules — the depreciation shield is modeled via the user-adjustable `Taxable % of net rental` slider/input (default `100%`).
- No rental income flow or tax modeling during pre-retirement accumulation years (consistent with `other_income_monthly` and Spec 023, working-year salaries and taxes are not modeled).
- No rental data-entry forms (`monthly_rent`, fixed costs, PM statements, direct rental transactions) on `#tab-retirement`; all rental data entry stays in **Data & Settings** (`#tab-backup`, per Spec 021 & Spec 073), reachable via a 1-click jump button.
- No changes to `scripts/seed_demo_db.py`, `DEFAULT_CATEGORIES`, existing Spec 023 / Spec 025 / Spec 030 / Spec 073 acceptance criteria, or non-rental retirement calculation math.

## Acceptance criteria

`Y` is the current calendar year in UTC (`datetime.now(timezone.utc).year`), and `current_ym` is the current month in UTC (`YYYY-MM`, e.g. `2026-12`). The trailing 12-month window covers the 12 consecutive calendar months `[window_start_month .. current_ym]` inclusive, where `window_start_month = _shift_month(current_ym, -11)`. Projection row `i` (`i >= 1`) is year `Y + i`, whose start-of-year inflation factor is `t = (1 + inflation_pct / 100) ** (i - 1)`.

"API and data changes" specifies the exact formulas and field shapes. "Test setup" below shows how to seed each scenario through the HTTP API.

### API (stage 3 writes `tests/acceptance/test_005_net_rental_income_in_retirement.py` for these)

1. **Given** an authenticated user with a `Checking` account (`checking`), a `Credit` account (`credit`), a primary residence `Home` (`real_estate`, no `rental_config`, no fixed costs, no direct transactions), and a rental property `Austin Rental` (`real_estate`, `POST /api/rental/config` with `monthly_rent: 3000.0`, `auto_link_transactions: true`) with:
   - active fixed costs: annual Property Tax `$3,600` (`is_mortgage: false`), monthly Insurance `$100` (`is_mortgage: false`), monthly Mortgage P&I `$1,800` (`is_mortgage: true`);
   - non-active fixed costs that must be ignored: paused HOA `$200/mo` (`active: false`), expired insurance `$150/mo` (`active: true`, `effective_end: "2020-12"`), and future HOA `$250/mo` (`active: true`, `effective_start: "2099-01"`);
   - trailing 12-month transactions in `current_ym` (`Checking` `"Rental Income"` `+3000.0`, `Checking` `"Rental Mortgage"` `-1800.0`, `Credit` `"Repairs & Maintenance"` `+400.0`) and `_shift_month(current_ym, -1)` (`Checking` `"Rental Income"` `+3000.0`, `Checking` `"Rental Mortgage"` `-1800.0`, direct `Austin Rental` `"Insurance"` `-200.0`), plus an out-of-window transaction in `_shift_month(current_ym, -14)` (`Checking` `"Rental Income"` `+5000.0`),
   **when** `GET /api/retirement/rental-summary` is requested, **then**:
   - `window_end_month == current_ym`, `window_start_month == _shift_month(current_ym, -11)`, `property_count == 1`, and `properties` contains only `Austin Rental` (`Home` is omitted and unassigned Checking/Credit transactions are NOT double-counted onto `Home`);
   - `configured_run_rate` has `annual_gross_rent_usd == 36000.0`, `annual_operating_expenses_usd == 4800.0`, `annual_mortgage_usd == 21600.0`, `annual_expenses_usd == 26400.0`, `raw_annual_net_usd == 9600.0`, `raw_monthly_net_usd == 800.0`, `annual_net_cash_flow_usd == 9600.0`, `monthly_net_cash_flow_usd == 800.0`, and `is_clamped is False`;
   - `trailing_12m_actual` has `months_with_activity == 2`, `annual_gross_rent_usd == 6000.0`, `annual_operating_expenses_usd == 600.0`, `annual_mortgage_usd == 3600.0`, `annual_expenses_usd == 4200.0`, `raw_annual_net_usd == 1800.0`, `raw_monthly_net_usd == 150.0`, `annual_net_cash_flow_usd == 1800.0`, `monthly_net_cash_flow_usd == 150.0`, and `is_clamped is False` (credit card charge counted as expense; 14-month-old transaction excluded).
   **When** the session cookie is cleared, **then** `GET /api/retirement/rental-summary` returns `401`.

2. **Given** two configured rental properties — `Austin Rental` (`USD`, `monthly_rent: 3000.0`, active fixed mortgage `$2,000/mo`) and `Lisbon Flat` (`EUR`, FX rate `EUR -> USD = 1.10`, `monthly_rent: 2000.0` EUR, active fixed operating cost `500.0` EUR/mo) — plus on `Austin Rental` for `current_ym` a Checking `"Rental Income"` deposit of `+$2,700.00` reconciled to a saved PM statement (`accounting_mode: "gross_statement"`, income line `$3,000.00`, expense Management Fee `$300.00`), **when** `GET /api/retirement/rental-summary` is called, **then**:
   - `property_count == 2`, `configured_run_rate.annual_net_cash_flow_usd == 31800.0` (`$12,000` + `$19,800`), and `configured_run_rate.monthly_net_cash_flow_usd == 2650.0`;
   - `trailing_12m_actual` does NOT double-count the reconciled `$2,700` bank deposit: `annual_gross_rent_usd == 3000.0`, `annual_operating_expenses_usd == 300.0`, and `annual_net_cash_flow_usd == 2700.0`;
   - **when** that PM statement is switched via `PATCH /api/rental/pm-statements/{id}` to `accounting_mode: "net_bank"`, **then** `trailing_12m_actual` switches to `annual_gross_rent_usd == 2700.0`, `annual_operating_expenses_usd == 0.0`, and `annual_net_cash_flow_usd == 2700.0`.

3. **Given** the `Austin Rental` setup from criterion 1 (`configured_run_rate` = `$9,600/yr`, `trailing_12m_actual` = `$1,800/yr`) and a one-person plan (Shaka, age 60, `retirement_age: 60`, `life_expectancy: 63`, `$200,000` taxable brokerage at `100%` basis, `0%` return, `0%` inflation, `0%` state tax, `0%` capital gains tax, `0%` volatility, `retirement_spending_monthly: 2000.0`, `other_income_monthly: 500.0`), **then**:
   - **when** saved via `POST /api/retirement` omitting `include_rental_income` and `rental_income_source`, **then** `include_rental_income is True`, `rental_income_source == "configured_run_rate"`, `effective_rental_income_annual_usd == 9600.0`, `effective_rental_income_monthly_usd == 800.0`, row `0` has `rental_income == 0.0`, row `1` has `other_income == 6000.0`, `rental_income == 9600.0`, `ordinary_income == 15600.0`, `taxes == 0.0`, `withdrawal_taxable == 8400.0`, `total_spendable_income == 24000.0`, `total_outflow == 24000.0`, and `summary.income_coverage_pct == 65.0`;
   - **when** re-saved with `rental_income_source: "trailing_12m_actual"` and `include_rental_income: true`, **then** `effective_rental_income_annual_usd == 1800.0`, row `1` has `rental_income == 1800.0`, `other_income == 6000.0`, `withdrawal_taxable == 16200.0`, `total_spendable_income == 24000.0`, and `summary.income_coverage_pct == 32.5`;
   - **when** re-saved with `include_rental_income: false`, **then** `GET /api/retirement` returns `include_rental_income is False`, `effective_rental_income_annual_usd == 0.0`, row `1` has `rental_income == 0.0`, `other_income == 6000.0`, `withdrawal_taxable == 18000.0`, and `summary.income_coverage_pct == 25.0`;
   - **when** saved with Shaka at age 55 (`retirement_age: 60`, `include_rental_income: true`), **then** accumulation rows `1..5` (`phase == "accumulation"`) all have `rental_income == 0.0`, and drawdown row `6` (`phase == "drawdown"`, age 61) has `rental_income == 9600.0`.

4. **Given** `Austin Rental` with `configured_run_rate` = `$10,000/yr` (`monthly_rent: 1000.0`, active annual fixed cost `$2,000`) and a one-person plan (Shaka, age 60, retires at 60, life expectancy 64, `$500,000` taxable brokerage at `100%` basis, `0%` return, `0%` state tax, `0%` cg tax, `inflation_pct: 10.0`, `retirement_spending_monthly: 2000.0`, `include_rental_income: true`), **then**:
   - **when** `rental_income_growth_pct` is omitted (`None`, defaulting to plan inflation `10.0%`), **then** row `1` has `rental_income == 10000.0`, row `2` has `rental_income == 11000.0`, row `3` has `rental_income == 12100.0`, and `GET /api/retirement/stress-tests` succeeds (`200`) with `drawdown_configured is True` (High Inflation stress test tracking stressed `cum_infl`);
   - **when** `rental_income_growth_pct: 5.0`, **then** row `1` has `rental_income == 10000.0`, row `2` has `rental_income == 10500.0`, and row `3` has `rental_income == 11025.0`;
   - **when** `rental_income_growth_pct: 0.0`, **then** rows `1`, `2`, and `3` all have `rental_income == 10000.0`.

5. **Given** `Austin Rental` with `configured_run_rate` = `$20,000/yr` (`monthly_rent: 2000.0`, active annual fixed cost `$4,000`) and a one-person plan (Shaka, age 64, retires at 64, life expectancy 67, `$200,000` taxable brokerage at `100%` basis + `$200,000` pre-tax IRA, `0%` return, `0%` inflation, `state_tax_rate_pct: 5.0`, `0%` cg tax, `retirement_spending_monthly: 2000.0`, `other_income_monthly: 0.0`, `include_rental_income: true`), **then**:
   - **when** `rental_taxable_pct` is omitted (default `100.0`), **then** row `1` has `rental_income == 20000.0`, `ordinary_income == 20000.0`, `taxes == 1390.0` (`$390` federal + `$1,000` state), `federal_marginal_rate == 10.0`, `withdrawal_taxable == 5390.0`, `total_spendable_income == 25390.0`, and `total_outflow == 25390.0`;
   - **when** `rental_taxable_pct: 50.0` (50% depreciation shield), **then** row `1` has `rental_income == 20000.0` (full cash received), `ordinary_income == 10000.0`, `taxes == 500.0` (`$0` federal + `$500` state), `federal_marginal_rate == 0.0`, `withdrawal_taxable == 4500.0`, `total_spendable_income == 24500.0`, and `total_outflow == 24500.0`;
   - **when** `rental_taxable_pct: 0.0`, **then** row `1` has `rental_income == 20000.0`, `ordinary_income == 0.0`, `taxes == 0.0`, and `withdrawal_taxable == 4000.0`;
   - **when** `roth_conversion_strategy: "fill_bracket"` and `roth_conversion_bracket_pct: 12` are set, **then** row `1` has `roth_conversion == 46500.0` at `rental_taxable_pct: 100.0` and `roth_conversion == 56500.0` at `rental_taxable_pct: 50.0` (proving only the taxable share consumes federal bracket room).

6. **Given** cash-flow-negative rental properties:
   - **Single negative property**: `Austin Rental` (`monthly_rent: 2000.0`, active fixed mortgage `$2,500/mo` -> raw net `-$6,000/yr`), **when** `GET /api/retirement/rental-summary` is called, **then** `configured_run_rate` has `raw_annual_net_usd == -6000.0`, `raw_monthly_net_usd == -500.0`, `annual_net_cash_flow_usd == 0.0`, `monthly_net_cash_flow_usd == 0.0`, `is_clamped is True`, and `negative_properties_configured == ["Austin Rental"]`. **When** a plan is saved with `retirement_spending_monthly: 2000.0` (`$24,000/yr`) and `include_rental_income: true`, **then** `effective_rental_income_annual_usd == 0.0`, row `1` has `rental_income == 0.0`, and `withdrawal_taxable == 24000.0` (never `$30,000`); **when** saved omitting `include_rental_income`, **then** `include_rental_income` defaults to `False`.
   - **Multi-property positive + negative**: adding `Positive Duplex` (`monthly_rent: 3000.0`, active fixed mortgage `$2,000/mo` -> `+$12,000/yr`) alongside `Negative Condo` (`monthly_rent: 1200.0`, active fixed mortgage `$1,500/mo` -> `-$3,600/yr`), **when** `GET /api/retirement/rental-summary` is called, **then** `configured_run_rate.raw_annual_net_usd == 8400.0`, `annual_net_cash_flow_usd == 8400.0`, `monthly_net_cash_flow_usd == 700.0`, `is_clamped is False`, and `negative_properties_configured == ["Negative Condo"]` (still flagged for the UI warning badge).

7. **Given** `Austin Rental` with `configured_run_rate` = `$12,000/yr` (`monthly_rent: 3000.0`, active fixed mortgage `$2,000/mo`) and a two-person plan (Shaka age 60, retires at 60, life expectancy 68; Candy age 57, retires at 57, life expectancy 68; `$500,000` taxable brokerage at `100%` basis, `0%` return, `0%` inflation, `0%` state tax, `0%` cg tax, `retirement_spending_monthly: 3000.0`, `include_rental_income: true`), **then**:
   - **when** `rental_income_end_age: 64`, **then** rows `1..3` (Shaka ages `61..63`) have `rental_income == 12000.0` and `withdrawal_taxable == 24000.0`, while rows `4..11` (Shaka age `64+`, including surviving-spouse years) all have `rental_income == 0.0` and `withdrawal_taxable == 36000.0`;
   - **when** `rental_income_end_age: null` (lifetime), **then** every drawdown row `1..11` has `rental_income == 12000.0`.

8. **Given** live reactivity, validation, migration, demo-seed compatibility, and Plan Report integration:
   - **Live reactivity**: after saving a plan with `include_rental_income: true` while `Austin Rental` nets `$12,000/yr`, **when** `POST /api/rental/config` updates `monthly_rent` from `3000.0` to `3500.0` (without re-saving `/api/retirement`), **then** the next `GET /api/retirement` immediately reflects `effective_rental_income_annual_usd == 18000.0` and drawdown `rental_income == 18000.0`;
   - **Validation**: `POST /api/retirement` returns `400` for `rental_income_source: "bogus"`, `rental_taxable_pct: -1` or `101`, `rental_income_growth_pct: -15` or `25`, and `rental_income_end_age: 0` or `125`;
   - **Live DB migration safety**: running `init_db(seed_users=False)` on a database whose `retirement_assumptions` table predates the 5 new columns adds all 5 columns idempotently while preserving existing rows and yielding `rental_income_source == "configured_run_rate"`, `rental_taxable_pct == 100.0`, `rental_income_growth_pct is None`, `rental_income_end_age is None`, and `include_rental_income is NULL` (resolving to `True` if net rental `> 0`, else `False`);
   - **Demo seed & Plan Report**: on a fresh `seed(client)` database, `GET /api/retirement` returns `include_rental_income is False`, `effective_rental_income_annual_usd == 0.0`, and every projection row has `rental_income == 0.0` (preserving all Spec 023 / Spec 025 / Spec 030 demo figures), and `GET /api/report/plan` includes `include_rental_income`, `rental_income_source`, `rental_income_growth_pct`, `rental_taxable_pct`, `rental_income_end_age`, and `effective_rental_income_monthly_usd` inside `retirement.assumptions`.

9. **Given** `GET /` (`frontend/index.html`) parsed structurally:
   - `#tab-retirement` contains `#ret-rental-panel` inside `#retirement-form` with `#ret-include-rental`, both source radio inputs (`configured_run_rate` and `trailing_12m_actual`), `#ret-rental-growth`, `#ret-rental-taxable-pct`, `#ret-rental-end-age`, `#ret-rental-warning-banner`, and a 1-click button calling `openRentalDataSettings`;
   - `#tab-retirement` contains **zero** rental data-entry forms (`#rental-config-form`, `#rental-txn-form`, `#rental-fixed-cost-form`, `#rental-pm-editor`) and does **not** render the legacy manual-copy `onclick="useRentalIncome()"` button under `#ret-other-income`;
   - the inline `<script>` fetches `/api/retirement/rental-summary`, plots `'Net rental income'` as its own dataset and tooltip entry in `renderRetirementIncomeTaxChart`, renders a `Net rental` column in `#ret-year-tbody`, preserves `monthly_net_cash_flow_usd` (keeping Spec 073's script contract intact), formats summary currency via `formatWholeMoney` with `tabular-nums`, and never formats negatives as `$-...`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8105`, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a criterion says otherwise.

10. **Given** the fresh demo database (where `Home` has no rental config or activity), **when** the user opens the **Retirement** tab (`#tab-retirement`), **then** `#ret-rental-panel` appears in the Household section of `#retirement-form` alongside `#ret-other-income` (with no legacy `"Use net rental income"` copy button), `#ret-include-rental` is unchecked, both **Configured run-rate** and **Trailing 12-month actual** display `$0/mo`, an empty-state hint points to **Data & Settings → Rental**, and clicking **`Manage Rental Data →`** jumps directly into `#tab-backup`'s rental config section.

11. **Given** the user adds a `real_estate` account `Austin Rental` and configures it via **Data & Settings** (`monthly_rent: $3,200`, active fixed operating cost `$400/mo` and mortgage `$1,800/mo` -> `+$1,000/mo` / `+$12,000/yr` configured run-rate) plus 2 recent months of rental transactions including a `$1,400` repair (so trailing 12-month actual is clearly lower than configured run-rate), **when** the user opens the **Retirement** tab and clicks **Save & Project**, **then**:
    - `#ret-rental-panel` displays both **Configured run-rate** (`$1,000/mo` · `$12,000/yr`, selected by default) and **Trailing 12-month actual** side by side formatted with `formatWholeMoney` and `tabular-nums`, and `#ret-include-rental` is checked by default;
    - the **Lifetime Income & Taxes** chart (`#retirement-income-tax-chart`) displays **`Net rental income`** as its own distinct gold (`#ffd60a`) stacked bar series and legend entry, hovering a drawdown year displays `Net rental income: $12,000` (in `Today's $`) in the tooltip, and the collapsed **Year-by-year detail** table shows the populated `Net rental` column;
    - unchecking `#ret-include-rental` and clicking **Save & Project** removes the `Net rental income` series from the chart and zeroes the `Net rental` column.

12. **Given** `Austin Rental` active (`$1,000/mo` configured run-rate) and `#ret-include-rental` checked on the **Retirement** tab, **when** the user sets **Taxable % of net rental** to `50`, **Net rental growth rate (%/yr)** to `0`, and **End rental income at age** to `70` and clicks **Save & Project**, **then**:
    - hovering drawdown years shows lower taxes than at `100%` taxable while `Net rental income` cash flow stays unreduced by the depreciation shield;
    - under `Today's $`, the `Net rental income` bars visibly decline in real value each year (while switching to `Nominal $` shows flat `$12,000` bars);
    - starting the calendar year Alex turns `70`, `Net rental income` drops to `$0` on both the **Lifetime Income & Taxes** chart and the **Year-by-year detail** table while continuing through age `69`.

13. **Given** `Austin Rental` made cash-flow negative (e.g., increasing mortgage fixed cost to `$3,700/mo` so configured run-rate is `-$500/mo` raw, OR logging a large repair so trailing 12-month actual is negative and selecting that source), **when** viewing `#tab-retirement`, **then**:
    - a prominent cash-flow negative warning badge appears naming `Austin Rental` and `-$500/mo` (ASCII `-` before `$`, never `$-500`), stating that negative net rental income is clamped to `$0/mo` for retirement projections, and the **Lifetime Income & Taxes** chart plots no negative bars;
    - opening **Data & Settings → Printable Financial Plan Report** (`#plan-report-card`) displays the saved Net Rental Income assumptions cleanly (with rental config cards still `.no-print`);
    - resizing to a `390px` mobile viewport shows `#ret-rental-panel` stacking cleanly with zero horizontal page scroll or clipped controls.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client` (signed-in `TestClient` on a fresh temporary DB) and `db_conn` (`sqlite3` connection to the same DB). Test via HTTP endpoints on `client`; do not import from `backend.main` at module level.
- Compute `Y = datetime.now(timezone.utc).year` and `current_ym = datetime.now(timezone.utc).strftime("%Y-%m")`. Helper to shift `YYYY-MM` by `delta` months:
  ```python
  def shift_ym(ym: str, delta: int) -> str:
      idx = int(ym[:4]) * 12 + int(ym[5:7]) - 1 + delta
      return f"{idx // 12:04d}-{idx % 12 + 1:02d}"
  ```
- Create accounts via `POST /api/accounts` (`{"name": ..., "type": ..., "currency": "USD"|"EUR", "tax_treatment": ..., "owner": "Shaka"}`), set FX rates via `POST /api/fx-rates` (`{"currency": "EUR", "rate_to_usd": 1.10}`), set balances via `POST /api/networth` (`{"month": current_ym, "account_id": ..., "balance": ...}`), create transactions via `POST /api/transactions`, configure rental properties via `POST /api/rental/config`, add fixed costs via `POST /api/rental/fixed-costs`, and save PM statements via `POST /api/rental/pm-statements`.
- Save retirement plans via `POST /api/retirement`:
  ```python
  {
      "annual_return_pct": 0.0,
      "inflation_pct": 0.0,
      "state_tax_rate_pct": 0.0,
      "capital_gains_tax_rate_pct": 0.0,
      "taxable_cost_basis_pct": 100.0,
      "healthcare_inflation_pct": 0.0,
      "return_volatility_pct": 0.0,
      "retirement_spending_monthly": 2000.0,
      "other_income_monthly": 0.0,
      "people": [
          {"name": "Shaka", "birth_year": Y - 60, "retirement_age": 60, "life_expectancy": 63}
      ],
  }
  ```
  New optional fields on `POST /api/retirement`: `include_rental_income` (`bool | None`), `rental_income_source` (`"configured_run_rate" | "trailing_12m_actual"`), `rental_income_growth_pct` (`float | None`), `rental_taxable_pct` (`float`), `rental_income_end_age` (`int | None`).
- For criterion 8's migration test, use `db_conn` to rebuild a legacy `retirement_assumptions` table without the 5 new columns, insert a valid row, call `from backend.database import init_db; init_db(seed_users=False)` inside the test function, and verify `PRAGMA table_info(retirement_assumptions)` and `GET /api/retirement`.
- For criterion 8's demo seed check, call `from scripts.seed_demo_db import seed; seed(client)` inside the test function.
- Read new response keys via `.get(...)` or assert key presence first so tests fail on assertions rather than `KeyError`.

## API and data changes

### Database schema & migration (`backend/database.py`)

Add 5 columns to `retirement_assumptions` in `SCHEMA` and in an idempotent migration `_migrate_retirement_rental_columns(conn)` called inside `init_db()` (checking `PRAGMA table_info(retirement_assumptions)` before `ALTER TABLE`, matching `_migrate_retirement_drawdown_columns`):

| Column | DDL | Meaning |
|---|---|---|
| `include_rental_income` | `INTEGER DEFAULT NULL` | `NULL` = auto-default (`True` when selected clamped net rental `> 0`, else `False`); `1` = explicitly enabled; `0` = explicitly disabled |
| `rental_income_source` | `TEXT NOT NULL DEFAULT 'configured_run_rate'` | `'configured_run_rate'` or `'trailing_12m_actual'` |
| `rental_income_growth_pct` | `REAL DEFAULT NULL` | `NULL` = track plan `inflation_pct` (and `annual_inflations` in High Inflation stress test); numeric = fixed annual growth `%` |
| `rental_taxable_pct` | `REAL NOT NULL DEFAULT 100.0` | `0.0`–`100.0`: share of net rental cash flow taxed as federal + state ordinary income (default `100%`; lower to model depreciation shield) |
| `rental_income_end_age` | `INTEGER DEFAULT NULL` | `NULL` = lifetime; integer `1`–`120` = stop rental income starting the year `people[0]` reaches this age (`ages[0] < rental_income_end_age`) |

### New helper & endpoint: `_compute_retirement_rental_summary` and `GET /api/retirement/rental-summary`

Authenticated via the global session middleware (`401` when unauthenticated). Computes **both** sources across all `accounts` with `type = 'real_estate'` (ordered by `name ASC, id ASC`), normalized to `USD` via `_fx_rate_map(conn)` and `_convert_usd`:

1. **Window**:
   - `current_ym = datetime.now(timezone.utc).strftime("%Y-%m")`
   - `window_start_month = _shift_month(current_ym, -11)`
   - `window_end_month = current_ym`
   - Date bounds for transactions: `t.date >= f"{window_start_month}-01"` and `t.date < f"{window_end_month}-32"`.
   - Month bounds for PM statements: `pm.month >= window_start_month` and `pm.month <= window_end_month`.

2. **Configured Run-Rate per `real_estate` property**:
   - Load `rental_config` row (`monthly_rent`, `auto_link_transactions`, default `auto_link_transactions = True`).
   - Load `rental_fixed_costs` for the property and keep only rows currently active in `current_ym` (`_fixed_cost_active_in_month(fc, current_ym)`: `fc.active is True`, `effective_start <= current_ym` if set, `effective_end >= current_ym` if set).
   - `has_configured_rental = (monthly_rent is not None and monthly_rent > 0) or len(current_active_fcs) > 0`.
   - If `has_configured_rental`:
     - `configured_annual_gross_rent = round((monthly_rent or 0.0) * 12, 2)`
     - `configured_annual_operating = round(sum(fc.annual_amount for fc in current_active_fcs if not fc.is_mortgage), 2)`
     - `configured_annual_mortgage = round(sum(fc.annual_amount for fc in current_active_fcs if fc.is_mortgage), 2)`
     - `configured_annual_net = round(configured_annual_gross_rent - configured_annual_operating - configured_annual_mortgage, 2)`
     - Convert each to USD via `_convert_usd(val, prop_cur, rates)` and compute `configured_monthly_net_usd = _cents(configured_annual_net_usd / 12.0)`.
     - `configured_is_negative = configured_annual_net_usd < 0`.
   - Else: all configured USD fields are `0.0`, `configured_is_negative = False`.

3. **Trailing 12-Month Actual per `real_estate` property (zero double-counting)**:
   - Reuse Spec 073's exact category recognition (`RENTAL_INCOME_CATEGORIES`, `RENTAL_EXPENSE_CATEGORY_MAP`, `_classify_rental_expense`), account-type sign normalization (`real_estate`, `checking`/`savings`, `credit`), multi-currency USD conversion (`_convert_usd`), and PM statement reconciliation (`gross_statement` vs `net_bank`, with cross-window `reconciled_transaction_id` lookup across ALL years on `rental_pm_statements WHERE accounting_mode = 'gross_statement' AND reconciled_transaction_id IS NOT NULL`).
   - **Unassigned auto-link attribution across multiple `real_estate` accounts**:
     - Direct entries (`t.account_id == prop_id`), explicitly assigned bank/card transactions (`rental_transaction_assignments.property_account_id == prop_id`), and `gross_statement` PM statement lines belong unambiguously to `prop_id`.
     - Unassigned bank/card transactions (`rta.property_account_id IS NULL`, `a.type IN ('checking', 'savings', 'credit')`) with recognized rental categories must be counted **at most once** in the household total:
       - Eligible auto-link targets are `real_estate` accounts with `auto_link_transactions == True`.
       - If no `real_estate` account has `auto_link_transactions == True`, unassigned bank/card transactions are excluded.
       - Among eligible targets, prefer properties that have rental presence (`has_configured_rental`, direct entries in window, assigned transactions in window, or PM statements in window). Pick the single primary target (if one rental-active property is eligible, that property; otherwise the first eligible property by `id ASC`).
       - If two or more rental-active properties have `auto_link_transactions == True` and unassigned auto-linked transactions exist in the window, append an advisory string to `warnings` recommending assigning transactions or disabling auto-link on non-rental properties.
       - If an unassigned Checking/Savings rental income deposit is in `reconciled_tx_map` (for any property's `gross_statement` PM statement) or its month is in the attributed property's `gross_statement_months`, exclude it from totals.
   - For each property, sum non-excluded TTM income, operating expenses, and mortgage payments in USD over the 12-month window (`trailing_12m_months_with_activity` = count of distinct `YYYY-MM` months with non-excluded activity, `0`..`12`):
     - `has_trailing_12m_activity = trailing_12m_months_with_activity > 0`
     - `trailing_12m_annual_net_usd = _cents(gross_usd - op_usd - mtg_usd)`
     - `trailing_12m_monthly_net_usd = _cents(trailing_12m_annual_net_usd / 12.0)`
     - `trailing_12m_is_negative = has_trailing_12m_activity and trailing_12m_annual_net_usd < 0`.

4. **Household Aggregation & Clamping**:
   - Include a `real_estate` account in `properties` only if `has_configured_rental or has_trailing_12m_activity` (omitting primary residences like `Home` that have no rental data). `property_count = len(properties)`.
   - For each source (`configured_run_rate` and `trailing_12m_actual`):
     - Sum `annual_gross_rent_usd`, `annual_operating_expenses_usd`, `annual_mortgage_usd`, `annual_expenses_usd`, and `raw_annual_net_usd` across `properties`.
     - `raw_monthly_net_usd = _cents(raw_annual_net_usd / 12.0)`
     - `is_clamped = raw_annual_net_usd < 0`
     - `annual_net_cash_flow_usd = max(0.0, raw_annual_net_usd)`
     - `monthly_net_cash_flow_usd = _cents(annual_net_cash_flow_usd / 12.0)`
     - For `trailing_12m_actual`, `months_with_activity` is the count of distinct months across all properties with non-excluded TTM activity (`0`..`12`); for `configured_run_rate`, `months_with_activity` is `None`.
   - `negative_properties_configured = [p.name for p in properties if p.configured_is_negative]`
   - `negative_properties_trailing_12m = [p.name for p in properties if p.trailing_12m_is_negative]`

### Changes to `POST /api/retirement`, `GET /api/retirement`, `GET /api/retirement/stress-tests`, and `GET /api/report/plan`

1. **`RetirementAssumptionsIn` (request body on `POST /api/retirement`)**:
   - `include_rental_income: Optional[bool] = None` (`None` = auto-enable when selected clamped net rental `> 0`)
   - `rental_income_source: str = "configured_run_rate"` (`"configured_run_rate"` or `"trailing_12m_actual"`)
   - `rental_income_growth_pct: Optional[float] = None` (`None` = plan inflation)
   - `rental_taxable_pct: float = 100.0`
   - `rental_income_end_age: Optional[int] = None` (`None` = lifetime)
   - Validation in `_validate_retirement` (raises `HTTPException(status_code=400, ...)`):
     - `rental_income_source` must be in `{"configured_run_rate", "trailing_12m_actual"}`
     - `0.0 <= rental_taxable_pct <= 100.0`
     - if `rental_income_growth_pct is not None`: `-10.0 <= rental_income_growth_pct <= 20.0`
     - if `rental_income_end_age is not None`: `1 <= rental_income_end_age <= 120`

2. **`RetirementAssumptionsOut` (response on `GET`/`POST /api/retirement`)**:
   - Resolves `include_rental_income: bool` (`bool(raw)` if DB value is not `None`, else `selected_source.annual_net_cash_flow_usd > 0`).
   - Adds:
     - `effective_rental_income_annual_usd: float` (`selected_source.annual_net_cash_flow_usd` if `include_rental_income` else `0.0`)
     - `effective_rental_income_monthly_usd: float` (`selected_source.monthly_net_cash_flow_usd` if `include_rental_income` else `0.0`)
     - `rental_income_summary: RetirementRentalSummaryOut`

3. **`RetirementProjectionYear` & `compute_projection` (`backend/main.py`)**:
   - Add `rental_income: float = 0.0` to `RetirementProjectionYear` and `"rental_income"` to `_FLOW_KEYS`.
   - New keyword arguments on `compute_projection`:
     - `rental_income_annual: float = 0.0` (non-negative clamped annual USD in today's dollars; `max(0.0, rental_income_annual)`)
     - `rental_income_growth_pct: Optional[float] = None`
     - `rental_taxable_pct: float = 100.0`
     - `rental_income_end_age: Optional[int] = None`
   - In year `i >= 1`:
     - `rental_active = in_drawdown and (rental_income_end_age is None or ages[0] < rental_income_end_age)`
     - `rental_scale = t if rental_income_growth_pct is None else (1 + rental_income_growth_pct / 100.0) ** (i - 1)`
     - `rental = max(0.0, rental_income_annual) * rental_scale if rental_active else 0.0`
     - `taxable_rental = rental * (rental_taxable_pct / 100.0)`
     - Ordinary income & base taxes:
       ```python
       income = rmd_total + other + taxable_rental + SS_TAXABLE_SHARE * ss
       taxes = federal_tax(income, status, scale) + state * (rmd_total + other + taxable_rental)
       ```
     - Spending withdrawal gap:
       ```python
       gap = need + taxes - ss - other - rental - rmd_total
       ```
     - Spendable income (for Lifetime Income & Taxes chart):
       ```python
       total_spendable_income = (
           ss + other + rental + rmd_total + (rsu_vest - rsu_tax) + wd_taxable + wd_pretax + wd_roth
       )
       ```
   - In `summarize_projection`:
     ```python
     coverage = [
         (r["ss_income"] + r["other_income"] + r["rental_income"]) / r["need"]
         for r in rows
         if r["need"] > 0
     ]
     ```
   - Because `_prepare_retirement_projection_inputs` builds `projection_kwargs` from `_compute_retirement_rental_summary(conn)` and feeds deterministic projection, comparisons, Monte Carlo (`mc_only=True` included), and `GET /api/retirement/stress-tests`, all five stress tests and Monte Carlo automatically incorporate net rental income.

4. **`GET /api/report/plan`**:
   - Add `"include_rental_income"`, `"rental_income_source"`, `"rental_income_growth_pct"`, `"rental_taxable_pct"`, `"rental_income_end_age"`, and `"effective_rental_income_monthly_usd"` to `_PLAN_ASSUMPTION_FIELDS`.

## UI changes

All UI changes live in `frontend/index.html`, strictly adhering to Spec 021 (read-first separation, `formatWholeMoney` / `formatExactMoney`, `tabular-nums`, ASCII `-` before `$`) and Spec 008 (mobile wrapping at `390px`).

### 1. Net Rental Income Panel inside `#retirement-form` (`#tab-retirement`)

- Remove the legacy manual-copy `<button onclick="useRentalIncome()">Use net rental income</button>` from under `#ret-other-income` (preventing double-counting) and clarify `#ret-other-income`'s label/placeholder as non-rental other income (e.g., pension/annuity).
- Directly below the `#ret-spending` / `#ret-other-income` row in `#retirement-form`, add **`#ret-rental-panel`** (styled consistently with `.ret-baseline` / dark card accents, no rental data-entry forms):
  - **Header & Toggle Row**:
    - Checkbox `#ret-include-rental` labeled **Include Net Rental Income** (checked by default when the selected source's net rental `> $0` and no explicit `false` was saved).
    - Live active amount badge (`#ret-rental-active-badge`, `tabular-nums`, `formatWholeMoney`) showing e.g. `+$1,000/mo ($12,000/yr)`, `$0/mo (clamped)`, or `Excluded`.
    - 1-click jump button **`Manage Rental Data →`** calling `openRentalDataSettings('rental-config-card')` so users edit rent, fixed costs, and statements in **Data & Settings** (`#tab-backup`).
  - **Side-by-Side Source Picker (`#ret-rental-sources`)**:
    - Two clickable radio cards (`name="ret-rental-source"`):
      1. **Configured run-rate** (`#ret-rental-source-configured`, value `configured_run_rate`, default): shows monthly & annual net (`formatWholeMoney`, `tabular-nums`) and `Gross rent − Expenses & mortgage` subtitle, plus a red/amber **`Cash-flow negative`** pill if negative/clamped.
      2. **Trailing 12-month actual** (`#ret-rental-source-trailing`, value `trailing_12m_actual`): shows monthly & annual net (`formatWholeMoney`, `tabular-nums`) and `window_start_month`–`window_end_month` + `N of 12 months with activity` subtitle, plus a **`Cash-flow negative`** pill if negative/clamped.
    - Selecting a radio card immediately updates `#ret-rental-active-badge` and `#ret-rental-warning-banner` so the user sees the exact number before clicking **Save & Project**.
  - **Negative Cash Flow Warning Banner (`#ret-rental-warning-banner`)**:
    - Shown whenever any property is cash-flow negative under the selected source (or total is clamped), naming the property and its raw negative monthly cash flow formatted via `formatWholeMoney` (ASCII `-` before `$`, e.g., `-$500/mo`) and explaining that negative net rental income is clamped to `$0/mo` for retirement projections.
    - Also surfaced in `#ret-warnings` when `include_rental_income` is active with a cash-flow-negative property.
  - **Per-Property Breakdown** (collapsible `<details>` when `properties.length >= 1`):
    - Compact read-only list showing each property's Configured Run-Rate and Trailing 12-Month Actual in USD (`formatWholeMoney`, `tabular-nums`) with a `Cash-flow negative` badge on negative properties.
  - **Empty State** (when `property_count === 0`):
    - Concise hint directing the user to **Data & Settings → Rental** to configure monthly rent and fixed costs.
  - **Rental Projection Controls (`.form-row`)**:
    1. `#ret-rental-growth` — `Net rental growth rate (%/yr)` (`step="0.1"`, placeholder dynamically reflects `Plan inflation (${infl}%)`, blank = `null` = plan inflation).
    2. `#ret-rental-taxable-pct` — `Taxable % of net rental` (`step="1"`, `min="0"`, `max="100"`, default `100`, hint: `Lower e.g. to 50% to model a depreciation shield`).
    3. `#ret-rental-end-age` — `End rental income at age` (`step="1"`, `min="1"`, `max="120"`, placeholder `Lifetime`, blank = `null` = lifetime; hint notes primary person's age).
- On `loadRetirementTab()`, fetch `GET /api/retirement/rental-summary` in parallel with `/api/retirement/accounts`, `/api/retirement`, and `/api/spending/baseline` so the panel renders accurately even before a retirement plan is first saved. On `submitRetirement()`, include all 5 new fields in the `POST /api/retirement` payload.

### 2. Lifetime Income & Taxes Chart, Year-by-Year Detail Table, and Plan Report

- **Lifetime Income & Taxes Chart (`#retirement-income-tax-chart`)**:
  - Add **`Net rental income`** as its own dedicated spendable stacked bar series (`#ffd60a`, placed right after `Social Security`) whenever any projected row has `(r.rental_income || 0) > 0`.
  - Add `['Net rental income', r.rental_income || 0]` to the tooltip `sources` array so hovering any drawdown year with rental income lists `Net rental income: $X,XXX` in `Today's $` or `Nominal $`.
- **Year-by-Year Detail Table (`#ret-year-tbody`)**:
  - Add a **`Net rental`** column between `SS + other income` and `RMD`, populated via `cell(p.rental_income)`.
- **Headline Coverage Subtitle & Printable Plan Report (`#plan-report-card`)**:
  - When `effective_rental_income_annual_usd > 0`, show `SS + rental + other income covers X% of spending` in `#ret-at-retirement-sub` and in `#plan-report-card`.
  - Add a **Net rental income** assumption row to `#plan-report-card` summarizing the monthly USD amount, source (`Configured run-rate` / `Trailing 12-month actual`), `Taxable %`, growth rate (`Plan inflation` or `X%`), and duration (`Lifetime` or `Until age X`) — or `Excluded ($0/mo)` when off.

## Planner's choices the owner can change

1. **Multi-property negative cash flow nets across properties before clamping the household total to `$0`**: If Property A nets `+$1,000/mo` and Property B loses `-$300/mo`, household net rental is `$700/mo` (while still showing a warning badge for Property B), and if the combined total is negative it clamps to `$0`. If you prefer clamping each property individually to `$0` before summing (`$1,000 + $0 = $1,000`), clamping moves inside the per-property loop.
2. **Trailing 12-month actual uses the literal 12-month sum ÷ 12 (including the current calendar month) rather than annualizing by `months_with_activity`**: This prevents a single partial-year month with an annual property tax bill or major repair from exploding into a 12× loss, while still including newly logged current-month transactions immediately. If you prefer annualizing partial-year data by `months_with_activity` or excluding the incomplete current month (like `/api/spending/baseline`), the window/divisor is a two-line change.
3. **Unassigned auto-linked bank/card transactions are attributed to one primary rental-active `real_estate` account (never double-counted across properties)**: In a household with both `Home` (primary residence, no rental config) and `Austin Rental` (configured rental), unassigned Checking/Credit rental transactions count once under `Austin Rental`. If you prefer requiring explicit per-property assignment whenever multiple `real_estate` accounts exist, unassigned auto-linking can be disabled for multi-property households.
4. **`End rental income at age` uses the primary person's (`people[0]`) age with exclusive `<` semantics (matching `roth_conversion_stop_age`)**: Setting `75` includes rental income through age `74` and stops it at `$0` starting the year `people[0]` turns `75`. If you prefer inclusive `<=` (stopping at `76`) or using the youngest surviving spouse's age, that is a one-line change in `compute_projection`.
5. **Net rental income flows in drawdown years only (not working/accumulation years), matching `other_income_monthly`**: The retirement engine does not model working-year salaries or taxes, so flowing rental income during working years would apply a standalone standard deduction and distort accumulation taxes. If you want pre-retirement rental surplus modeled as brokerage contributions, that would require modeling working-year tax brackets.
6. **Removed the legacy manual `"Use net rental income"` copy button under `#ret-other-income`**: Leaving it alongside the live, default-on **"Include Net Rental Income"** toggle would invite accidental double-counting. If you want to keep that button as a quick-copy helper for manual overrides, it can be restored behind a confirmation note.
7. **Net rental income is plotted as its own stacked bar series (`#ffd60a`) inside the spendable cash stack on the Lifetime Income & Taxes chart**: Placing it inside the `spendable` stack preserves Spec 023's core visual invariant where the white `Total outflow` line tracks the exact top of the spendable bars in funded years, while keeping `Net rental income` visually distinct from `Social Security` and `Other income / RSUs`. If you prefer an overlay line series instead of a stacked bar segment, its Chart.js dataset type can be switched to `line`.

## Risks for the reviewer

1. **Multi-property auto-link double-counting**: Calling `_compute_rental_summary` independently per `real_estate` account would count unassigned Checking/Credit rental transactions once per property (including onto a primary residence `Home` whose default `auto_link_transactions` is `1`). Verify `_compute_retirement_rental_summary` attributes each unassigned transaction at most once and omits primary residences with no rental config or activity.
2. **Depreciation shield (`rental_taxable_pct < 100`) cash vs. tax separation**: A plausible bug is multiplying `rental` by `rental_taxable_pct / 100` before subtracting from `gap` or adding to `total_spendable_income`. Depreciation is non-cash: **100%** of clamped `rental` reduces `gap` and enters `total_spendable_income`, while **only** `taxable_rental = rental * (rental_taxable_pct / 100)` enters `income` (federal brackets, marginal rate, Roth `fill_bracket` room) and state tax (`state * taxable_rental`).
3. **Negative cash flow leaking into `gap` or `total_spendable_income`**: If unclamped negative rental income reaches `compute_projection`, `gap = need + taxes - ... - rental` silently inflates retirement withdrawals and breaks chart stacking. Verify clamping happens before `compute_projection` AND `compute_projection` itself guards with `max(0.0, rental_income_annual)`.
4. **Rounded monthly × 12 cent drift**: Passing `round(annual / 12, 2) * 12` into `compute_projection` loses up to `$0.06/yr` (e.g., `$10,000 / 12 = 833.33 -> 9999.96`). Pass `rental_income_annual` directly to `compute_projection`.
5. **High Inflation stress test & Monte Carlo cache consistency**: Verify `projection_kwargs` passes all new rental arguments (`rental_income_annual`, `rental_income_growth_pct`, `rental_taxable_pct`, `rental_income_end_age`) through `_freeze_projection_value` into `_run_monte_carlo_cached`, that `mc_only=True` matches full `compute_projection` exactly (`tests/test_performance_invariants.py`), and that `rental_income_growth_pct=None` uses `cum_infl[i - 1]` so High Inflation stress testing escalates rental income with stressed inflation while an explicit `rental_income_growth_pct` holds its fixed rate.
6. **Spec 073 script contract (`monthly_net_cash_flow_usd`) & Spec 023/025/030 demo invariants**: `tests/acceptance/test_073_rental_tab_overhaul.py` asserts `"monthly_net_cash_flow_usd" in scripts_text`; removing `useRentalIncome()` must keep `monthly_net_cash_flow_usd` referenced naturally in the new `#ret-rental-panel` JS. Similarly, on `scripts/seed_demo_db.py`, `Home` has no rental config or activity, so `include_rental_income` must resolve to `False` and `rental_income` to `0.0` across all 49 rows, keeping Spec 023, Spec 025, and Spec 030 demo assertions unchanged.
7. **Live database migration safety & tri-state `include_rental_income`**: Existing rows in `~/hinds-finance-dashboard/data/finance.db` have no rental columns; `_migrate_retirement_rental_columns` must use `PRAGMA table_info(retirement_assumptions)` + `ALTER TABLE ... ADD COLUMN` without rebuilding or truncating rows, leaving `include_rental_income` as `NULL` so existing plans auto-enable when net rental `> $0` while explicit `0` (`False`) stays respected after reload.
8. **PM statement cross-window reconciliation & credit card sign normalization**: A bank deposit inside the trailing 12-month window reconciled to a `gross_statement` PM statement from the month prior to `window_start_month` must still be excluded from TTM totals, and credit card rental charges (`amount > 0`) must count as expenses (`-amount`), matching `_compute_rental_summary`.
9. **Spec 021 & Spec 030 UI/print isolation**: Ensure `#tab-retirement` adds zero rental data-entry forms, all new money displays use `formatWholeMoney` with `tabular-nums` and ASCII `-` before `$` (never `$-500`), `#plan-report-card` still prints cleanly without `.no-print` regressions, and `#ret-rental-panel` wraps cleanly at `390px` viewport width.
