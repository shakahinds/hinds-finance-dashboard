# 029: Healthcare after 65 and long-term care

Issue: #29 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

The Retirement tab models full-lifespan healthcare costs—pre-Medicare insurance before 65, per-person post-65 Medicare premiums and out-of-pocket costs from age 65 onward, and an optional late-life long-term care (LTC) cost in each spouse's final years—all compounding at the household's healthcare inflation rate. The household sees these costs through a headline **Lifetime healthcare (today's $)** KPI, a dedicated **Healthcare** series and breakdown on the **Lifetime Income & Taxes** chart, distinct **Living spending** and **Healthcare** columns in the year-by-year schedule, and a built-in **LTC Stress Test** card in the **Stress Tests** section that evaluates late-life LTC impact even when the Base Plan LTC toggle is off.

## Non-goals

- No Medicare IRMAA income-based surcharges, Part B/D tier tables, or itemized medical tax deductions (deferred to #6 tax planning).
- No long-term care insurance (LTCI) policy modeling, elimination periods, daily benefit caps, or Medicaid spend-down rules.
- No per-person LTC cost or duration overrides; LTC uses one household annual cost per person and one duration in years applied independently to each spouse's final `N` years.
- No changes to the five existing Stress Tests presets (`year1_crash`, `lost_decade`, `high_inflation`, `ss_cut`, `longevity_shock`) or their order in `GET /api/retirement/stress-tests`'s `scenarios` array, and no changes to `scripts/seed_demo_db.py` (preserving existing acceptance baselines for #23 and #25).
- No changes to tax brackets, RMD schedule, withdrawal order, Roth conversion rules, RSU vesting logic, Home Overview tab, or Printable Plan Report HTML layout (`GET /api/report/plan` JSON adds the new assumption/person/summary fields automatically).
- No browser test tooling or external CDN assets.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`), which is the year of `projection[0]`. Projection row `i` (`i >= 1`) is year `Y + i`, with start-of-year general inflation factor `t = cum_infl[i - 1]` (equal to `(1 + inflation_pct / 100) ** (i - 1)` in the Base Plan) and start-of-year healthcare inflation factor `h = (1 + healthcare_inflation_pct / 100) ** (i - 1)`.

"API and data changes" specifies every field name, default, validation rule, and formula. "Test setup" shows how to build the plans below through the HTTP API.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated request (session cookie cleared), **when** `GET /api/retirement` or `GET /api/retirement/stress-tests` is called, **then** each returns `401`. **Given** a signed-in session saving a one-person plan via `POST /api/retirement` that omits `medicare_monthly`, `ltc_enabled`, `ltc_annual_cost`, and `ltc_duration_years`, **when** read back from both the `POST` response and `GET /api/retirement`, **then** the person defaults to `medicare_monthly == 0.0`, the household defaults to `ltc_enabled == false`, `ltc_annual_cost == 85000.0`, and `ltc_duration_years == 2`, every `projection` row contains `healthcare_pre_medicare`, `healthcare_medicare`, `healthcare_ltc`, and `healthcare_real` (all `0.0` on row `0`), and `summary` contains `lifetime_healthcare_real`, `lifetime_pre_medicare_real`, `lifetime_medicare_real`, and `lifetime_ltc_real` (all `0.0`). **When** custom values (`medicare_monthly: 500`, `ltc_enabled: true`, `ltc_annual_cost: 90000`, `ltc_duration_years: 3`) are saved via `POST /api/retirement`, **then** `GET /api/retirement` and `GET /api/report/plan` return those exact saved values. **When** `POST /api/retirement` is called with `medicare_monthly < 0`, `ltc_annual_cost < 0`, `ltc_duration_years < 1`, or `ltc_duration_years > 10`, **then** each returns `400`.
2. **Given** a two-person household with `$1,000,000` taxable brokerage (`taxable_cost_basis_pct: 100`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`, `healthcare_inflation_pct: 10.0`, `retirement_spending_monthly: 0.0`, `ltc_enabled: false`) where Shaka is age `62` (`birth_year: Y - 62`, `retirement_age: 62`, `life_expectancy: 67`, `pre_medicare_health_monthly: 1000`, `medicare_monthly: 500`) and Candy is age `60` (`birth_year: Y - 60`, `retirement_age: 61`, `life_expectancy: 68`, `pre_medicare_health_monthly: 800`, `medicare_monthly: 400`), **when** saved via `POST /api/retirement`, **then**:
   - row `1` (`Y+1`, Shaka `63`, Candy `61` still working -> `phase == "accumulation"`): `healthcare == 0.0`, `healthcare_pre_medicare == 0.0`, `healthcare_medicare == 0.0`, `healthcare_ltc == 0.0`;
   - row `2` (`Y+2`, Shaka `64`, Candy `62`, both retired `< 65`): `healthcare_pre_medicare == 23760.0`, `healthcare_medicare == 0.0`, `healthcare == 23760.0`;
   - row `3` (`Y+3`, Shaka `65` on Medicare, Candy `63` pre-Medicare): `healthcare_pre_medicare == 11616.0`, `healthcare_medicare == 7260.0`, `healthcare == 18876.0`;
   - row `5` (`Y+5`, Shaka `67`, Candy `65`, both alive `>= 65`): `healthcare_pre_medicare == 0.0`, `healthcare_medicare == 15812.28`, `healthcare == 15812.28`;
   - row `6` (`Y+6`, Shaka past `life_expectancy: 67`, only Candy `66` alive): `healthcare_pre_medicare == 0.0`, `healthcare_medicare == 7730.45`, `healthcare == 7730.45`;
   - and when re-saved with `medicare_monthly: 0` for both people, rows `5`–`8` all have `healthcare_medicare == 0.0` and `healthcare == 0.0`.
3. **Given** a two-person household with `$5,000,000` taxable brokerage (`taxable_cost_basis_pct: 100`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`, `healthcare_inflation_pct: 5.0`, `retirement_spending_monthly: 1000.0`) where Alex is age `90` (`birth_year: Y - 90`, `retirement_age: 65`, `life_expectancy: 95`, `medicare_monthly: 500`) and Sam is age `88` (`birth_year: Y - 88`, `retirement_age: 65`, `life_expectancy: 95`, `medicare_monthly: 500`), **when** saved with `ltc_enabled: false`, **then** every row has `healthcare_ltc == 0.0`, `summary.lifetime_ltc_real == 0.0`, and no row flag starts with `"LTC:"`. **When** re-saved with `ltc_enabled: true`, `ltc_annual_cost: 85000.0`, and `ltc_duration_years: 2`, **then**:
   - rows `1`–`3` (Alex `91`–`93`, Sam `89`–`91`) have `healthcare_ltc == 0.0`;
   - row `4` (Alex `94`, Sam `92`) has `healthcare_medicare == 13891.5`, `healthcare_ltc == 98398.13`, `healthcare == 112289.63`, and `"LTC: Alex"` in `flags`;
   - row `5` (Alex `95`, Sam `93`) has `healthcare_medicare == 14586.08`, `healthcare_ltc == 103318.03`, `healthcare == 117904.11`, and `"LTC: Alex"` in `flags`;
   - row `6` (Alex deceased at `96`, Sam `94`) has `healthcare_medicare == 7657.69`, `healthcare_ltc == 108483.93`, `healthcare == 116141.62`, and `"LTC: Sam"` in `flags`;
   - row `7` (Alex deceased, Sam `95`) has `healthcare_medicare == 8040.57`, `healthcare_ltc == 113908.13`, `healthcare == 121948.7`, and `"LTC: Sam"` in `flags`;
   - `summary.lifetime_medicare_real == 82005.84`, `summary.lifetime_ltc_real == 424108.22`, and `summary.lifetime_healthcare_real == 506114.06` (each within `$0.02`);
   - and when both spouses share the same `birth_year: Y - 90` and `life_expectancy: 95` with `ltc_duration_years: 2`, row `4` (both age `94`) applies LTC to both simultaneously (`healthcare_ltc == 196796.25` within `$0.02`) and includes `"LTC: Alex, Sam"` in `flags`.
4. **Given** Shaka (age `64`, `birth_year: Y - 64`, `retirement_age: 64`, `life_expectancy: 67`, `medicare_monthly: 500`), `$400,000` taxable brokerage (`taxable_cost_basis_pct: 50`, `capital_gains_tax_rate_pct: 20`, `annual_return_pct: 0.0`, `inflation_pct: 5.0`, `healthcare_inflation_pct: 5.0`, `state_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`), `retirement_spending_monthly: 2000.0`, `guardrail_cut_pct: 25.0`, `guardrail_trigger_pct: 10.0`, `ltc_enabled: true`, `ltc_annual_cost: 85000.0`, and `ltc_duration_years: 2`, **when** saved via `POST /api/retirement`, **then** (all dollar assertions within `$0.02`):
   - row `1` (age `65`, no guardrail): `living_spending == 24000.0`, `healthcare_medicare == 6000.0`, `healthcare_ltc == 0.0`, `healthcare == 6000.0`, `healthcare_real == 6000.0`, `need == 30000.0`, `taxes == 3333.33`, `capital_gains_tax == 3333.33`, and `total_outflow == 33333.33` (confirming neither `healthcare` nor `capital_gains_tax` is double-counted);
   - row `2` (age `66`, guardrail triggers): `living_spending == 18900.0` (cut `25%`), while `healthcare_medicare == 6300.0` and `healthcare_ltc == 89250.0` are uncut, `healthcare == 95550.0`, `healthcare_real == 91000.0`, `need == 114450.0`, `taxes == 12716.67`, and `total_outflow == 127166.67`;
   - row `3` (age `67`, guardrail active): `living_spending == 19845.0`, `healthcare_medicare == 6615.0`, `healthcare_ltc == 93712.5`, `healthcare == 100327.5`, `healthcare_real == 91000.0`, `need == 120172.5`, and `total_outflow == 133525.0`;
   - `summary.lifetime_pre_medicare_real == 0.0`, `summary.lifetime_medicare_real == 18000.0`, `summary.lifetime_ltc_real == 170000.0`, and `summary.lifetime_healthcare_real == 188000.0`.
5. **Given** Shaka (age `64`, `retirement_age: 64`, `life_expectancy: 68`, `medicare_monthly: 500`, `ltc_enabled: true`, `ltc_annual_cost: 85000`, `ltc_duration_years: 2`) with `retirement_spending_monthly: null`, **when** saved via `POST /api/retirement` and queried via `GET /api/retirement/stress-tests`, **then** every projection row has `healthcare == 0.0`, `healthcare_pre_medicare == 0.0`, `healthcare_medicare == 0.0`, `healthcare_ltc == 0.0`, `healthcare_real == 0.0`, `summary.lifetime_healthcare_real == 0.0`, and `GET /api/retirement/stress-tests` returns `drawdown_configured == false`, `scenarios == []`, `ltc_in_base_plan == true`, and `ltc_scenario == null`. **Given** a zero-drawdown-years plan (`birth_year: Y - 60`, `retirement_age: 65`, `life_expectancy: 65`, `retirement_spending_monthly: 1000`, `medicare_monthly: 500`, `ltc_enabled: true`), **when** saved, **then** all projection rows have `healthcare == 0.0` and `GET /api/retirement/stress-tests` returns `200` without error.
6. **Given** Shaka (age `60`, `birth_year: Y - 60`, `retirement_age: 60`, `life_expectancy: 65`, `medicare_monthly: 500`), `$200,000` taxable brokerage (`taxable_cost_basis_pct: 100`, `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `healthcare_inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `return_volatility_pct: 0.0`), `retirement_spending_monthly: 1000.0`, `ltc_enabled: false`, `ltc_annual_cost: 85000.0`, and `ltc_duration_years: 2`, **when** `GET /api/retirement/stress-tests` is called, **then**:
   - `scenarios` still contains exactly the 5 existing scenario IDs in order `["year1_crash", "lost_decade", "high_inflation", "ss_cut", "longevity_shock"]`;
   - `ltc_in_base_plan == false`, `ltc_annual_cost_tested == 85000.0`, `ltc_duration_years_tested == 2`;
   - `base.ending_balance_real == 134000.0`, `base.depletion_year == null`, `base.mc_success_pct == 100.0`;
   - `ltc_scenario` has `id == "ltc_shock"`, `name == "Long-Term Care Shock"`, `status == "shortfall"`, `depletion_year == Y + 5`, `depletion_ages == {"Shaka": 65}`, `ending_balance_real == 0.0`, `ending_balance_delta_real == -134000.0`, `mc_success_pct == 0.0`, and `mc_success_delta_pct == -100.0`.
   - **When** re-saved with `ltc_enabled: false` and `ltc_annual_cost: 0.0`, **then** `ltc_annual_cost_tested == 85000.0` and `ltc_scenario` still models the `$85,000/yr` baseline (`ending_balance_delta_real == -134000.0`).
   - **When** re-saved with `$300,000` taxable balance, `ltc_enabled: true`, `ltc_annual_cost: 85000.0`, `ltc_duration_years: 2`, and `return_volatility_pct: 12.0` (with `annual_return_pct: 6.0`), **then** repeated calls to `GET /api/retirement/stress-tests` return identical JSON with `ltc_in_base_plan == true`, `base.mc_success_pct == GET /api/retirement["monte_carlo"]["success_pct"]`, `ltc_scenario.ending_balance_real == base.ending_balance_real`, `ltc_scenario.ending_balance_delta_real == 0.0`, and `ltc_scenario.mc_success_delta_pct == 0.0`.
7. **Given** a database seeded by `scripts/seed_demo_db.py`, **when** `GET /api/retirement` and `GET /api/retirement/stress-tests` are called, **then**:
   - every person in the seeded plan has `medicare_monthly == 0.0` and the household has `ltc_enabled == false`, `ltc_annual_cost == 85000.0`, `ltc_duration_years == 2`;
   - `summary.lifetime_medicare_real == 0.0`, `summary.lifetime_ltc_real == 0.0`, `summary.lifetime_pre_medicare_real > 0`, and `summary.lifetime_healthcare_real == summary.lifetime_pre_medicare_real` (when `Y == 2026`, `187379.47` within `$0.02`);
   - `GET /api/retirement/stress-tests` keeps the 5 existing `scenarios` intact and returns a non-null `ltc_scenario` with `id == "ltc_shock"`, `ltc_in_base_plan == false`, `ending_balance_delta_real < 0`, and `mc_success_pct < base.mc_success_pct`;
   - **when** the demo plan is re-saved via `POST /api/retirement` with `medicare_monthly: 500.0` for both Alex and Sam (all other fields preserved), **then** every drawdown row where either living spouse has `age >= 65` has `healthcare_medicare > 0`, `summary.lifetime_medicare_real > 0` (`794444.25` within `$0.02` when `Y == 2026`), and `summary.lifetime_healthcare_real == round(summary.lifetime_pre_medicare_real + summary.lifetime_medicare_real, 2)` (within `$0.02`).
8. **Given** `GET /` returns `200` HTML, **when** the Retirement tab markup, `<style>`, and `<script>` are inspected, **then**:
   - the headline KPI row includes `.ret-kpi-row` with `#ret-lifetime-healthcare` and `#ret-lifetime-healthcare-sub` inside a `.stat-box` (inheriting `font-variant-numeric: tabular-nums`);
   - `PERSON_FIELDS` includes `medicare_monthly`, and unconfigured person cards default its input value to `500`;
   - the Household form includes `#ret-ltc-enabled` (checkbox, unchecked by default), `#ret-ltc-annual-cost` (`value="85000"`), and `#ret-ltc-duration-years` (`value="2"`);
   - `.ret-year-table` headers include `Living spending` and `Healthcare` (replacing `Health ins. (in spending)`);
   - `#ret-stress-card` contains `#ret-stress-ltc-card`, and `#retirement-income-tax-chart` / `#retirement-stress-chart` keep their `.chart-scroll-wrap > .chart-scroll-inner` mobile wrappers from `#8`;
   - all new money formatting delegates to `formatWholeMoney` / `formatCompactMoney` (via `fmt0` / `fmtShort` or direct calls) with ASCII `-` before `$`, no legacy `$${...toFixed(2)}` templates, and no Unicode minus `−$`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8129`, signed in as `shaka` / `demo`, in a `1280 × 800` window unless a criterion says otherwise. Years and dollar amounts in parentheses are for `Y = 2026`.

9. **Given** the user has signed in on the demo database, **when** they open the Retirement tab, **then**:
   - the 4-column headline KPI row shows `Money lasts`, `Chance of success`, `Balance at retirement (today's $)`, and `Lifetime healthcare (today's $)` (`$187.4K`, subtext `Pre-65 $187.4K`, with `tabular-nums`);
   - each person card (`Alex`, `Sam`) displays `Post-65 Medicare ($/mo)` (`0`) alongside `Health insurance $/mo until 65` (`900`);
   - `#ret-warnings` shows a non-blocking Medicare baseline notice with a one-click `Apply $500/mo Medicare baseline` button;
   - the Household form shows `Healthcare inflation (%/yr)` (`5`), `Include Long-Term Care` unchecked, `Annual LTC cost ($/yr, today's $)` (`85000`), and `LTC duration (years)` (`2`).
10. **Given** the Retirement tab on the demo database, **when** the user clicks `Apply $500/mo Medicare baseline` (setting both `Alex` and `Sam` to `500`) and clicks `Save & Project`, **then**:
    - the Medicare baseline warning clears and `Lifetime healthcare (today's $)` updates to `~$981.8K` with subtext `Pre-65 $187.4K · Medicare $794.4K`;
    - on `Lifetime Income & Taxes` (`#retirement-income-tax-chart`), the coral `Healthcare` line is plotted across all retirement years alongside `Total outflow` (which continues to track the top of the spendable cash bars in funded years); hovering year `2051` (`Alex 75 / Sam 72`) displays `Healthcare: $21,397` with indented `Medicare (65+): $21,397`;
    - expanding `Year-by-year detail` shows distinct `Living spending` and `Healthcare` columns where post-65 rows display non-zero `Healthcare` amounts and exact whole-dollar breakdown tooltips on hover.
11. **Given** the Retirement tab on the demo database with `$500/mo` Medicare saved, **when** the user checks `Include Long-Term Care` (keeping `$85,000` and `2` years) and clicks `Save & Project`, **then**:
    - `Lifetime healthcare (today's $)` updates to `~$1.99M` with subtext naming `Pre-65`, `Medicare`, and `LTC`;
    - on `Lifetime Income & Taxes`, the coral `Healthcare` line and `Total outflow` line display distinct late-life spikes in `2070`–`2071` (`Alex 94–95`) and `2073`–`2074` (`Sam 94–95`); hovering `2071` displays `Healthcare` broken down into `Medicare (65+)` and `Long-term care`;
    - `Year-by-year detail` rows `2070`–`2071` and `2073`–`2074` show elevated `Healthcare` cells and `LTC: Alex` / `LTC: Sam` notes;
    - `#ret-stress-ltc-card` inside `Stress Tests` shows the `Already included in Base Plan` badge with `—` / `0.0 pp` delta.
12. **Given** the Retirement tab on the demo database with `Include Long-Term Care` unchecked and saved, **when** the user inspects `Stress Tests` (`#ret-stress-card`), **then**:
    - directly below the 5-scenario table and above `#retirement-stress-chart` appears the **LTC Stress Test** card (`#ret-stress-ltc-card`) showing `Long-Term Care Shock`, its `$85,000/yr × 2 yrs` description, status/shortfall year and ages, Ending Balance (today's $), MC Success %, and negative Delta vs. Base Plan formatted with ASCII `-` before `$` and `tabular-nums`;
    - clicking `#ret-stress-ltc-card` sets its `aria-selected="true"`, sets `aria-selected="false"` on all 5 table rows, updates `#ret-stress-chart-title` to `Balance trajectory (today's $): Base Plan vs. Long-Term Care Shock`, and overlays the LTC shock trajectory against Base Plan on `#retirement-stress-chart`;
    - clicking `Year-1 Retirement Crash` in the table sets `#ret-stress-ltc-card` back to `aria-selected="false"` and restores the `Year-1 Retirement Crash` overlay.
13. **Given** a server started on a checkout with no database (`FINANCE_PIN_SHAKA=demo` set, no saved retirement plan), **when** the user signs in and opens the Retirement tab, **then** each unconfigured person card (`Shaka`, `Candy`) pre-fills `Post-65 Medicare ($/mo)` with `500`, `Include Long-Term Care` is unchecked (`85000` / `2`), `Lifetime healthcare (today's $)` shows `—` with no `NaN`/`null`/`undefined`, and `#ret-stress-card` displays its empty-state message with `#ret-stress-ltc-card` hidden.
14. **Given** the demo database in a `390 × 844` mobile viewport, **when** the Retirement tab is open, **then** the 4 KPI boxes stack cleanly in a single column without horizontal page overflow (`scrollWidth <= clientWidth`), person Medicare inputs, LTC inputs/toggle, and the quick-apply button meet `#8`'s `>= 44px` touch target and `16px` input font rules, `#ret-stress-ltc-card` stacks cleanly inside `#ret-stress-card` and updates `#retirement-stress-chart` on tap, and wide charts and tables scroll horizontally inside their own containers.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a fresh temporary database. Test through the HTTP API with `client`; do not import from `backend.main` at module level.
- Compute `Y = datetime.now(timezone.utc).year`.
- Create a taxable brokerage account with balance:
  - `acct = client.post("/api/accounts", json={"name": "Brokerage", "type": "investment", "tax_treatment": "taxable", "owner": "Shaka"}).json()`
  - `client.post("/api/networth", json={"month": f"{Y}-11", "account_id": acct["id"], "balance": 500000.0})`
- Save a retirement plan with `POST /api/retirement` passing `annual_return_pct`, `inflation_pct`, `state_tax_rate_pct`, `capital_gains_tax_rate_pct`, `taxable_cost_basis_pct`, `healthcare_inflation_pct`, `return_volatility_pct`, `retirement_spending_monthly`, `other_income_monthly`, `guardrail_cut_pct`, `guardrail_trigger_pct`, optional `ltc_enabled`, `ltc_annual_cost`, `ltc_duration_years`, and `people` (each with `name`, `birth_year`, `retirement_age`, `life_expectancy`, optional `pre_medicare_health_monthly`, `medicare_monthly`, `ss_claim_age`, `ss_monthly_benefit`).
- For criterion 7, import `from scripts.seed_demo_db import seed` inside the test function and call `seed(client)`.
- For criterion 1's `401` check, call `client.cookies.clear()` and call `client.get("/api/retirement")` and `client.get("/api/retirement/stress-tests")`.
- For criterion 8, inspect `client.get("/").text` (HTML, inline `<style>`, and inline `<script>`).

## API and data changes

### Database schema and migration (`backend/database.py`)

1. Add columns to `SCHEMA`:
   - `retirement_people`:
     - `medicare_monthly REAL NOT NULL DEFAULT 0`
   - `retirement_assumptions`:
     - `ltc_enabled INTEGER NOT NULL DEFAULT 0`
     - `ltc_annual_cost REAL NOT NULL DEFAULT 85000`
     - `ltc_duration_years INTEGER NOT NULL DEFAULT 2`
2. Add an idempotent PRAGMA-checked migration `_migrate_retirement_healthcare_columns(conn)` called from `init_db()` immediately after `_migrate_retirement_drawdown_columns(conn)`:
   - Adds `ltc_enabled`, `ltc_annual_cost`, and `ltc_duration_years` to `retirement_assumptions` if absent (`ALTER TABLE ... ADD COLUMN ...`).
   - Adds `medicare_monthly` to `retirement_people` if absent (`ALTER TABLE retirement_people ADD COLUMN medicare_monthly REAL NOT NULL DEFAULT 0`).
   - Existing rows on the live database migrate cleanly with `medicare_monthly = 0` and `ltc_enabled = 0`, so saved plans do not shift silently on upgrade.
   - Stage 4/5 adds a unit test in `tests/test_retirement_drawdown.py` verifying `_migrate_retirement_healthcare_columns` on an older database missing all four columns.

### Constants and Pydantic models (`backend/main.py`)

Define module constants:

- `DEFAULT_MEDICARE_MONTHLY = 500.0` (2026 per-person baseline covering Part B + Part D + Medigap + out-of-pocket; used by the UI for new plans and quick-apply)
- `DEFAULT_LTC_ANNUAL_COST = 85000.0`
- `DEFAULT_LTC_DURATION_YEARS = 2`

Update Pydantic models:

- `RetirementPersonIn` (inherited by `RetirementPersonOut`):
  - Add `medicare_monthly: float = Field(0.0, description="Today's dollars: post-65 Medicare premiums + out-of-pocket per month")`.
- `RetirementAssumptionsIn` (inherited by `RetirementAssumptionsOut`):
  - Add `ltc_enabled: bool = Field(False, description="Include late-life long-term care costs in the Base Plan.")`
  - Add `ltc_annual_cost: float = Field(DEFAULT_LTC_ANNUAL_COST, description="Today's dollars: annual LTC cost per person.")`
  - Add `ltc_duration_years: int = Field(DEFAULT_LTC_DURATION_YEARS, description="Number of final years of each person's life expectancy with LTC costs (1–10).")`
- `RetirementProjectionYear` (and `_FLOW_KEYS`):
  - Keep `healthcare: float = 0.0` as total nominal start-of-year healthcare (`healthcare_pre_medicare + healthcare_medicare + healthcare_ltc`).
  - Add:
    - `healthcare_pre_medicare: float = 0.0`
    - `healthcare_medicare: float = 0.0`
    - `healthcare_ltc: float = 0.0`
    - `healthcare_real: float = 0.0`
- `RetirementSummary`:
  - Add:
    - `lifetime_healthcare_real: float`
    - `lifetime_pre_medicare_real: float`
    - `lifetime_medicare_real: float`
    - `lifetime_ltc_real: float`
- `RetirementStressTestsOut`:
  - Keep all existing fields and the exact 5-element `scenarios` array unchanged.
  - Add:
    - `ltc_in_base_plan: bool = False`
    - `ltc_annual_cost_tested: float = DEFAULT_LTC_ANNUAL_COST`
    - `ltc_duration_years_tested: int = DEFAULT_LTC_DURATION_YEARS`
    - `ltc_scenario: Optional[StressTestScenarioOut] = None`

### Validation (`_validate_retirement`)

- For each person `p`: if `p.medicare_monthly < 0`, raise `400` (`f"{p.name}: medicare_monthly must be >= 0"`).
- If `assumptions.ltc_annual_cost < 0`, raise `400` (`"ltc_annual_cost must be >= 0"`).
- If not `1 <= assumptions.ltc_duration_years <= 10`, raise `400` (`"ltc_duration_years must be 1–10"`).

### Persistence & report fields (`backend/main.py`)

- `_PERSON_FIELDS` and `_HOUSEHOLD_FIELDS` are derived from `RetirementPersonIn.model_fields` and `RetirementAssumptionsIn.model_fields`, so `create_retirement` and `_prepare_retirement_projection_inputs` pick up all 4 new columns automatically. Ensure `ltc_enabled` is stored as `int(assumptions.ltc_enabled)` (`0`/`1`) in SQLite and converted to `bool` when building `household` / `projection_kwargs` so Pydantic and `@lru_cache` keys always receive a Python `bool`.
- Add `"medicare_monthly"` to `_PLAN_PERSON_FIELDS` and `"ltc_enabled"`, `"ltc_annual_cost"`, `"ltc_duration_years"` to `_PLAN_ASSUMPTION_FIELDS` so `GET /api/report/plan` includes them alongside `summary`'s new lifetime healthcare fields.

### Projection engine (`compute_projection` & `summarize_projection`)

1. Extend `compute_projection` with optional backward-compatible keyword arguments:
   - `ltc_enabled: bool = False`
   - `ltc_annual_cost: float = DEFAULT_LTC_ANNUAL_COST`
   - `ltc_duration_years: int = DEFAULT_LTC_DURATION_YEARS`
2. In each projected year `i` (`1..years`), with `health_factor = health_infl ** (i - 1)`:
   ```python
   healthcare_pre_medicare = sum(
       people[k].get("pre_medicare_health_monthly", 0.0) * 12 * health_factor
       for k in range(n)
       if in_drawdown and retired[k] and ages[k] < MEDICARE_AGE
   )
   healthcare_medicare = sum(
       people[k].get("medicare_monthly", 0.0) * 12 * health_factor
       for k in range(n)
       if in_drawdown and retired[k] and ages[k] >= MEDICARE_AGE
   )
   ltc_people = [
       names[k]
       for k in range(n)
       if in_drawdown
       and ltc_enabled
       and ltc_annual_cost > 0
       and retired[k]
       and ages[k] > people[k]["life_expectancy"] - ltc_duration_years
   ]
   healthcare_ltc = len(ltc_people) * ltc_annual_cost * health_factor
   if ltc_people:
       flags.append(f"LTC: {', '.join(ltc_people)}")
   healthcare = healthcare_pre_medicare + healthcare_medicare + healthcare_ltc
   ```
   - `retired[k]` already requires `alive[k]` (`ages[k] <= people[k]["life_expectancy"]`) and `not working[k]`, and `in_drawdown` requires every surviving person to be retired and `retirement_spending_monthly is not None`.
   - `living_spending` remains unchanged (guardrail cuts and spending smile apply only to `living_spending`, never to `healthcare`).
   - `need = living_spending + healthcare` and `total_outflow = need + taxes + penalties` remain unchanged, ensuring zero double-counting.
   - `healthcare_real = healthcare / t` where `t = cum_infl[i - 1]` (start-of-year deflation, matching `total_outflow_real` and `total_spendable_income_real`).
   - `mc_only=True` executes the exact same healthcare calculation before computing `gap` and `shortfall`, keeping Monte Carlo 100% consistent with the deterministic projection.
3. In `summarize_projection`:
   - Keep existing summary fields untouched (`lifetime_taxes_real` keeps its existing `cum_infl[i]` formula so no prior test shifts).
   - Compute start-of-year real healthcare totals across projected rows `i >= 1` using `t = cum_infl[i - 1]`:
     - `lifetime_pre_medicare_real = round(sum(r["healthcare_pre_medicare"] / cum_infl[i - 1] for i, r in enumerate(rows) if i >= 1), 2)`
     - `lifetime_medicare_real = round(sum(r["healthcare_medicare"] / cum_infl[i - 1] for i, r in enumerate(rows) if i >= 1), 2)`
     - `lifetime_ltc_real = round(sum(r["healthcare_ltc"] / cum_infl[i - 1] for i, r in enumerate(rows) if i >= 1), 2)`
     - `lifetime_healthcare_real = round(sum(r["healthcare"] / cum_infl[i - 1] for i, r in enumerate(rows) if i >= 1), 2)`

### LTC Stress Test (`GET /api/retirement/stress-tests`)

- Compute `ltc_in_base_plan = bool(household["ltc_enabled"])`, `ltc_cost_tested = household["ltc_annual_cost"] if household["ltc_annual_cost"] > 0 else DEFAULT_LTC_ANNUAL_COST`, and `ltc_dur_tested = household["ltc_duration_years"]`.
- When `spending is None`: return `ltc_scenario = None` alongside `scenarios = []` and the three `ltc_*` metadata fields.
- When `spending is not None`: run all 5 existing scenarios unchanged, then build:
  ```python
  ltc_kwargs = {
      **projection_kwargs,
      "ltc_enabled": True,
      "ltc_annual_cost": ltc_cost_tested,
      "ltc_duration_years": ltc_dur_tested,
  }
  unit = "year" if ltc_dur_tested == 1 else "years"
  ltc_desc = (
      f"${round(ltc_cost_tested):,}/yr per person for the final {ltc_dur_tested} {unit} "
      f"of each spouse's plan (inflating at {household['healthcare_inflation_pct']:g}%/yr)."
  )
  ltc_scenario = build_scenario("ltc_shock", "Long-Term Care Shock", ltc_desc, ltc_kwargs)
  ```
- When `ltc_in_base_plan` is `True` and `household["ltc_annual_cost"] > 0`, `ltc_kwargs` matches `projection_kwargs`, hitting the same `@lru_cache` Monte Carlo entry and producing exact `$0.00` / `0.0 pp` deltas.

## UI changes

All changes live in the **Retirement** tab (`#tab-retirement`) of `frontend/index.html`, adhering to `#21`'s read-first layout, canonical money helpers (`formatWholeMoney` / `formatCompactMoney`, ASCII `-` before `$`), and `tabular-nums`, plus `#8`'s mobile layout (`390px` viewport, `>= 44px` touch targets, `16px` inputs, horizontal scroll wrappers).

### 1. Headline KPI row (read-first top summary)

- Add modifier class `ret-kpi-row` to the headline `.stat-row` (`grid-template-columns: repeat(4, minmax(0, 1fr))` on desktop `>= 900px`, `repeat(2, minmax(0, 1fr))` on `701px–899px`, `1fr` on `<= 700px`).
- Add a 4th `.stat-box`:
  - Label: `Lifetime healthcare (today's $)`
  - Value: `<div class="value" id="ret-lifetime-healthcare">—</div>` (inherits `tabular-nums` via `.stat-box .value`)
  - Sub-label: `<div class="label" id="ret-lifetime-healthcare-sub"></div>`
- In `renderRetirementHeadline(data)`:
  - When `!s.drawdown_configured`: value `—`, subtext `Needs a spending goal`.
  - When `s.drawdown_configured`: value `fmtShort(s.lifetime_healthcare_real)` with `title` set to `fmt0(s.lifetime_healthcare_real)`. Subtext joins non-zero components using `fmtShort`: `Pre-65 $...`, `Medicare $...`, `LTC $...` separated by ` · ` (or `No healthcare costs modeled` if all are `$0`).
- When no plan is saved (`loadRetirementTab` `else` branch), reset `#ret-lifetime-healthcare` to `—` and `#ret-lifetime-healthcare-sub` to `''`.

### 2. Per-person Post-65 Medicare input & migrated-plan prompt

- Add `['medicare_monthly', 'Post-65 Medicare ($/mo)', 1]` to `PERSON_FIELDS` right after `pre_medicare_health_monthly` so the two healthcare inputs appear side-by-side in the same `.form-row` on each person card.
- In `renderPeopleForm(people)`:
  - For `key === 'medicare_monthly'`, default `p[key] ?? 500` (so unconfigured `RET_DEFAULT_PEOPLE` pre-fill `500`, while saved rows show their exact saved value including `0`), with `min="0"` and `placeholder="500"`.
- In `readPeopleForm()`:
  - Map blank `medicare_monthly` to `0` (so clearing to `0` or blank disables Medicare cleanly).
- In `renderRetirementWarnings(data)`:
  - If any person has `life_expectancy >= 65` and `!p.medicare_monthly`, show a non-blocking warning banner explaining that post-65 Medicare is currently `$0/mo` (2026 baseline is `~$500/mo` per person for Part B + Part D + Medigap + out-of-pocket) with an inline `<button type="button" class="btn secondary ret-quick-btn" onclick="applyDefaultMedicareBaseline()">Apply $500/mo Medicare baseline</button>`.
  - `applyDefaultMedicareBaseline()` sets every person card's `medicare_monthly` input that is currently `0` or blank to `500` and shows a toast (`Post-65 Medicare set to $500/mo — click Save & Project to apply`).

### 3. Household Long-Term Care controls

- Rename the `#ret-health-inflation` label from `Health insurance cost growth (%/yr)` to `Healthcare inflation (%/yr)`.
- Below the inflation `.form-row` in the Household section, add a clean **Long-Term Care** control group:
  - Toggle checkbox (`#ret-ltc-enabled`, unchecked by default): `Include Long-Term Care in Base Plan` (styled with `min-height: 44px` touch target on mobile, calling `updateLtcInputs()` on change).
  - `.form-row` (`#ret-ltc-fields-wrap`) with:
    - `Annual LTC cost ($/yr, today's $)` (`<input type="number" id="ret-ltc-annual-cost" step="1000" min="0" value="85000">`)
    - `LTC duration (years, final N years per person)` (`<input type="number" id="ret-ltc-duration-years" step="1" min="1" max="10" value="2">`)
  - Helper text: `Applied independently to the final N years of each spouse's plan, inflating at healthcare inflation. Even when off, the LTC Stress Test below evaluates late-life impact.`
  - Dim `#ret-ltc-fields-wrap` visually (e.g., `opacity: 0.65`) when `#ret-ltc-enabled` is unchecked while keeping both inputs editable so users can configure the numbers used by both the Base Plan and the LTC Stress Test.
- Wire `#ret-ltc-enabled`, `#ret-ltc-annual-cost`, and `#ret-ltc-duration-years` in `loadRetirementTab()` and `submitRetirement()`.

### 4. Lifetime Income & Taxes chart (`#retirement-income-tax-chart`)

- Keep all 6 spendable bar series (`stack: 'spendable'`), optional hatched Roth conversions (`stack: 'conversions'`), and the white `Total outflow` line (`stack: 'outflow'`) accurate and unchanged in definition.
- Add a distinct **Healthcare** overlay line dataset (`type: 'line'`, `label: 'Healthcare'`, `stack: 'healthcare'`, `order: 1`, `borderColor: '#ff6b81'`, `backgroundColor: 'rgba(255, 107, 129, 0.14)'`, `borderWidth: 2`, `fill: true`, `tension: 0.15`, `pointRadius: 0`, `pointHoverRadius: 4`) plotting `rows.map(r => nominal ? r.healthcare : r.healthcare_real)`.
- In the chart tooltip (`callbacks.label`), under `Total outflow:` when `r.healthcare * s >= 0.5`:
  - Show `  Healthcare: ${fmt0(r.healthcare * s)}`.
  - Follow with indented non-zero breakdown lines (`>= 0.5`):
    - `    Pre-Medicare: ${fmt0(r.healthcare_pre_medicare * s)}`
    - `    Medicare (65+): ${fmt0(r.healthcare_medicare * s)}`
    - `    Long-term care: ${fmt0(r.healthcare_ltc * s)}`
- Update `#ret-income-chart-note` to mention the coral `Healthcare` line alongside the white `Total outflow` line.

### 5. Stress Tests section — Built-in LTC Stress Test card (`#ret-stress-ltc-card`)

- Inside `#ret-stress-content`, directly below `.ret-stress-table-wrap` and above `#ret-stress-chart-title`, add `<div id="ret-stress-ltc-card" class="ret-stress-ltc-card" hidden></div>`.
- When `data.ltc_scenario` is present, render `#ret-stress-ltc-card` as a clickable/keyboard-accessible card (`role="button"`, `tabindex="0"`, `data-scenario-id="ltc_shock"`, `aria-selected="true"|"false"`, `onclick="selectRetirementStressScenario('ltc_shock')"`, `onkeydown="onStressRowKeydown(event, 'ltc_shock')"`) containing:
  - Title row: `🏥 LTC Stress Test — Long-Term Care Shock` plus a status pill (`Already included in Base Plan` when `data.ltc_in_base_plan` is `true`; `Base Plan LTC: Off` when `false`).
  - Description: `data.ltc_scenario.description`.
  - 4 responsive metrics (grid `repeat(4, minmax(0, 1fr))` on desktop, `repeat(2, minmax(0, 1fr))` on tablet, `1fr` on `<= 639px`), each with `.tabular-nums` and formatted via `fmt0` / `formatStressDelta` (ASCII `-` before `$`):
    - `Status / Shortfall Age` (including guardrail badge if `guardrail_years > 0`)
    - `Ending Balance (today's $)`
    - `MC Success %`
    - `Delta vs. Base Plan`
- Update `selectRetirementStressScenario(scenarioId)` and `renderRetirementStressTests(data)` to search across `[...data.scenarios, ...(data.ltc_scenario ? [data.ltc_scenario] : [])]` and keep `aria-selected` mutually exclusive across the 5 table rows and `#ret-stress-ltc-card`.
- Hide `#ret-stress-ltc-card` in `setRetirementStressEmpty(...)` whenever stress tests are empty or loading.

### 6. Year-by-year detail schedule (`#ret-year-tbody`)

- Replace headers `<th>Spending</th><th>Health ins. (in spending)</th>` with `<th>Living spending</th><th>Healthcare</th>`.
- In `renderRetirementYearTable(data)`:
  - Render `cell(p.living_spending)` in the `Living spending` column.
  - Render `healthCell(p)` in the `Healthcare` column: displays `formatCompactMoney(p.healthcare, 'USD')` (or muted `—` when `0`), with `title` showing `${fmt0(p.healthcare)} (${parts.join('; ')})` where `parts` lists each non-zero component (`Pre-65: ${fmt0(...)}`, `Medicare: ${fmt0(...)}`, `LTC: ${fmt0(...)}`).
  - Update the `Notes` flag formatter so `f.startsWith('LTC:')` renders with a calm amber/coral label (`color:#ff9f0a`) instead of falling into the red early-withdrawal-penalty fallback, and do NOT mark `LTC:` rows with `.flagged` (`.flagged` stays reserved for `shortfall` and `penalty`).

## Planner's choices the owner can change

1. **API & migration default for `medicare_monthly` (`$0/mo`) vs. new-plan UI default (`$500/mo`):** Existing saved plans (including the live database and `scripts/seed_demo_db.py`) and API requests that omit `medicare_monthly` default to `$0/mo` so existing plans and prior acceptance tests (`#23`, `#25`) do not shift silently on upgrade; new/unconfigured person cards in the UI pre-fill `$500/mo`, and migrated plans currently at `$0/mo` get a one-click `Apply $500/mo Medicare baseline` button in `#ret-warnings`.
   - *Other choice:* default `medicare_monthly` to `500.0` in `ALTER TABLE` and `RetirementPersonIn`. That would immediately add `$12,000/yr` (compounding at `5%/yr`) to the live saved plan on restart and would require rewriting pinned expectations in `test_023`, `test_025`, and `test_retirement_drawdown.py`.
2. **Dedicated top-level `ltc_scenario` field on `GET /api/retirement/stress-tests`:** Exposing the LTC Stress Test in `ltc_scenario` (rendered as the dedicated `#ret-stress-ltc-card` inside `#ret-stress-card`) preserves exact 5-scenario backward compatibility on `scenarios` (keeping `#25`'s frozen acceptance tests green) and matches the owner's "LTC Stress Test card" layout.
   - *Other choice:* append `"ltc_shock"` as a 6th item inside `scenarios`. That would break `#25`'s `EXPECTED_SCENARIO_ORDER` assertions.
3. **LTC Stress Test behavior when Base Plan LTC is already enabled:** When `ltc_enabled` is `true` in the Base Plan, `ltc_scenario` evaluates the same configured LTC cost and duration (matching Base Plan with `$0` / `0.0 pp` delta and an `Already included in Base Plan` badge) rather than inventing a separate severe multiplier. When `ltc_enabled` is `false` and `ltc_annual_cost` is `0`, the stress test falls back to `$85,000/yr` so it remains informative.
   - *Other choice:* when Base Plan LTC is already enabled, stress-test an extended shock (e.g., `ltc_duration_years + 2` years).
4. **Start-of-year real deflation for `lifetime_healthcare_real`:** The four new `summary.lifetime_*_real` fields deflate each year `i >= 1` by `cum_infl[i - 1]` (matching `healthcare_real` and `total_outflow_real` on projection rows so `$500/mo` at `healthcare_inflation_pct == inflation_pct` sums to exact `$6,000/yr` in today's dollars), while existing `lifetime_taxes_real` keeps its existing `cum_infl[i]` formula unchanged.
   - *Other choice:* deflate `lifetime_healthcare_real` by end-of-year `cum_infl[i]` to mirror `lifetime_taxes_real` (shifting displayed totals down by one year of inflation).
5. **Healthcare overlay on `Lifetime Income & Taxes`:** Total `Healthcare` renders as a distinct coral line series (`stack: 'healthcare'`) with full Pre-Medicare / Medicare (65+) / Long-term care breakdown in the tooltip, keeping the spendable-inflow bar stack and white `Total outflow` line clean and unambiguous.
   - *Other choice:* add three separate stacked outflow bars beside the spendable stack, which would crowd the 48-year X-axis on laptop and mobile screens.
6. **LTC duration bounds (`1`–`10` years):** Validated `1 <= ltc_duration_years <= 10` (since disabling LTC uses `ltc_enabled: false`).
   - *Other choice:* allow `0`–`20` years.

## Risks for the reviewer

1. **Off-by-one in the LTC final-`N`-years window:** Using `>= life_expectancy - ltc_duration_years` instead of `> life_expectancy - ltc_duration_years` charges `N + 1` years (e.g., ages `93, 94, 95` when `N = 2`). Verify `L = 95, N = 2` triggers strictly at ages `94` and `95`.
2. **Age-65 boundary gap or overlap:** Pre-Medicare must apply strictly for `ages[k] < 65` and post-65 Medicare for `ages[k] >= 65`. Double-check that age `65` switches cleanly without charging both or dropping a year.
3. **Deceased spouse continuing to incur Medicare or LTC:** Ensure both Medicare and LTC check `retired[k]` (which enforces `alive[k]`, i.e., `ages[k] <= life_expectancy`), so when an older spouse passes away, only the surviving spouse's Medicare and LTC apply.
4. **Double-counting healthcare in `need` or `total_outflow`:** `healthcare` is already summed into `need = living_spending + healthcare`, and `total_outflow = need + taxes + penalties`. Adding `healthcare_medicare` or `healthcare_ltc` a second time to `need` or `total_outflow` is a classic regression.
5. **Guardrails or spending smile accidentally scaling healthcare:** Only `living_spending` is multiplied by `smile * cut`. Medicare and LTC must remain unaffected by `guardrail_cut_pct` and `spending_pattern == "smile"`.
6. **SQLite `INTEGER` `0`/`1` vs. Python `bool` in `@lru_cache` keys:** Ensure `ltc_enabled` is coerced with `bool(...)` in `_prepare_retirement_projection_inputs` and `get_retirement_stress_tests` so `Base Plan` and `ltc_scenario` share cache keys cleanly when `ltc_enabled` is `True`, and `mc_only=True` produces identical shortfall outcomes to the full projection.
7. **Live database migration safety:** `_migrate_retirement_healthcare_columns` must check `PRAGMA table_info(...)` before every `ALTER TABLE`, use `DEFAULT 0` for `medicare_monthly` and `ltc_enabled`, and never drop or rebuild tables.
8. **Unrecognized `LTC:` flag styled as a red penalty in `renderRetirementYearTable`:** Without an explicit `f.startsWith('LTC:')` branch in `note`, LTC rows will render in `var(--bad)` red. Verify both `note` styling and that `.flagged` only highlights `shortfall` and `penalty` rows.
9. **Frontend money formatting and mobile layout regressions (`#21` & `#8`):** Check that all new KPI, chart tooltip, schedule, and LTC Stress Test card values use `formatWholeMoney` / `formatCompactMoney` (ASCII `-` before `$`, never `−$` or `$${...toFixed(2)}`), carry `tabular-nums`, and keep `#tab-retirement` free of horizontal page overflow at `390px`.
