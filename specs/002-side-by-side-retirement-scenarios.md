# 002: Side-by-side retirement scenarios

Issue: #2 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

The Retirement tab gains a **Scenario Comparison** workspace that lets the household compare its saved retirement plan side by side across **three ready-made built-in market presets** (**Optimistic**, **Average (Base Plan)**, **Pessimistic**) plus **saved custom scenarios** persisted in SQLite. Users can clone the current Base Plan, name a scenario, tweak key planning levers (per-person retirement age, annual retirement spending, per-person Social Security claiming age with automatic SSA FRA-67 scaling or manual override, expected return, inflation, and Roth conversion strategy), overlay selected scenario balance trajectories on a shared multi-line chart, compare outcomes in a side-by-side summary table (retirement age, Monte Carlo success %, age-90 / final balance, lifetime taxes, and first shortfall age), and **Promote to Base Plan** in one confirmed action.

## Non-goals

- No changes to the underlying retirement projection math (`compute_projection`, `summarize_projection`, `run_monte_carlo`, tax brackets, RMD schedule, withdrawal order, spending smile, guardrails, or RSU vesting logic) or to existing fields on `GET /api/retirement`, `POST /api/retirement`, and `GET /api/retirement/stress-tests`.
- No full-snapshot archiving of historical account balances, tax rates, or person lists inside scenarios: custom scenarios store only the named planning levers and project dynamically against the household's live account balances, RSUs, tax assumptions, volatility, withdrawal order, spending pattern, and guardrails.
- No 9×9 Social Security claiming heatmap, spousal top-up, or survivor benefit overhaul (those belong to `#24`); this feature uses the existing `compute_projection` Social Security model plus statutory SSA FRA-67 scaling when a scenario changes `ss_claim_age` without a manual `ss_monthly_benefit` override.
- No new top-level navigation tab, no changes to `#tab-backup` (Data & Settings) or `/api/report/plan`, no changes to `scripts/seed_demo_db.py`, and no changes to the `#21` desktop sidebar or `#8` mobile navigation shell.
- No browser test tooling.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`). "API and data changes" defines the exact endpoint contracts, preset offsets, SSA FRA-67 scaling table, and database schema. "Test setup" shows how to build the plans below.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated request (session cookies cleared), **when** `GET /api/retirement/scenarios`, `POST /api/retirement/scenarios`, `PATCH /api/retirement/scenarios/1`, `DELETE /api/retirement/scenarios/1`, or `POST /api/retirement/scenarios/1/promote` is called, **then** every endpoint returns `401`. **Given** a signed-in session on a fresh database with no saved retirement plan, **when** `GET /api/retirement/scenarios` is called, **then** it returns `200` with JSON `null`, and `POST /api/retirement/scenarios` returns `400`.
2. **Given** a saved Base Plan with `retirement_spending_monthly` set and `return_volatility_pct: 12.0`, **when** `GET /api/retirement/scenarios` is called twice, **then** both responses return `200` with identical `mc_success_pct` values (deterministic seeded Monte Carlo), `base_drawdown_configured == true`, and `scenarios` containing the 3 built-in presets in exact order `["preset_optimistic", "preset_average", "preset_pessimistic"]` (each with `kind == "builtin"` and `custom_id == null`), where:
   - `preset_average` has `is_base_plan == true`, matches `GET /api/retirement` (`ending_balance_real == summary.balance_at_plan_end_real`, `lifetime_taxes_real == summary.lifetime_taxes_real`, `depletion_year == summary.depletion_year`, `mc_success_pct == monte_carlo.success_pct`), and reports `ending_balance_delta_real == 0.0`, `lifetime_taxes_delta_real == 0.0`, and `mc_success_delta_pct == 0.0`;
   - `preset_optimistic` uses `annual_return_pct == round(base.annual_return_pct + 1.5, 4)` and `inflation_pct == round(max(0.0, base.inflation_pct - 0.5), 4)` (verified on a Base Plan with `inflation_pct: 0.2`, where `preset_optimistic.inflation_pct == 0.0`);
   - `preset_pessimistic` uses `annual_return_pct == round(base.annual_return_pct - 1.5, 4)` and `inflation_pct == round(base.inflation_pct + 1.0, 4)`;
   - `preset_optimistic.mc_success_pct >= preset_average.mc_success_pct >= preset_pessimistic.mc_success_pct` and `preset_optimistic.ending_balance_real >= preset_average.ending_balance_real >= preset_pessimistic.ending_balance_real`.
   **Given** a saved Base Plan with `retirement_spending_monthly: null`, **when** `GET /api/retirement/scenarios` is called, **then** it returns `200` with `base_drawdown_configured == false` and all 3 built-in presets populated with `drawdown_configured == false`, `mc_success_pct == null`, `mc_success_delta_pct == null`, and non-empty `trajectory` lists.
3. **Given** a saved Base Plan, **when** `POST /api/retirement/scenarios` is called with only `{"name": "Base Clone"}` (omitting all lever fields), **then** it returns `200` with `kind == "custom"`, `custom_id` as a positive integer, `id == f"custom_{custom_id}"`, `is_base_plan == false`, all household and per-person levers cloned from the current Base Plan, and `ending_balance_delta_real == 0.0`, `lifetime_taxes_delta_real == 0.0`, `mc_success_delta_pct == 0.0`. **When** additional custom scenarios are created overriding retirement age, `retirement_spending_monthly`, `annual_return_pct` / `inflation_pct`, and `roth_conversion_strategy` (`"fill_bracket"` or `"fixed"`), **then** each returns `200` with its evaluated `retirement_ages`, `ss_claim_ages`, `balance_at_age_90_real`, `ending_balance_real`, `lifetime_taxes_real`, `depletion_year`, `depletion_ages`, `mc_success_pct`, `trajectory`, and deltas vs. `preset_average`, and `GET /api/retirement/scenarios` lists all 3 built-in presets followed by the saved custom scenarios ordered by `custom_id ASC`.
4. **Given** a deterministic single-person Base Plan (`Shaka` born `Y - 60`, `retirement_age: 62`, `life_expectancy: 92`, `ss_claim_age: 67`, `ss_monthly_benefit: 2000.0`, `$600,000` taxable brokerage with `taxable_cost_basis_pct: 100`, `annual_return_pct: 6.0`, `inflation_pct: 2.0`, `return_volatility_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `heir_tax_rate_pct: 0.0`, `healthcare_inflation_pct: 0.0`, `retirement_spending_monthly: 3000.0`, `other_income_monthly: 0.0`), **when** custom scenarios are created via `POST /api/retirement/scenarios`:
   - `"SS at 70"` with `people: [{"name": "Shaka", "retirement_age": 62, "ss_claim_age": 70}]` (omitting `ss_monthly_benefit`) reports `people[0].ss_monthly_benefit == null`, `people[0].effective_ss_monthly_benefit == 2480.0`, `people[0].ss_benefit_auto_scaled == true`, and when `Y == 2026` (within `$0.05`): `balance_at_age_90_real == 1067481.88`, `ending_balance_real == 1141359.65`, `lifetime_taxes_real == 20010.0`;
   - `"SS at 62"` with `people: [{"name": "Shaka", "retirement_age": 62, "ss_claim_age": 62}]` (omitting `ss_monthly_benefit`) reports `people[0].effective_ss_monthly_benefit == 1400.0`, `people[0].ss_benefit_auto_scaled == true`, and when `Y == 2026` (within `$0.05`): `ending_balance_real == 1082352.22`, `lifetime_taxes_real == 0.0`;
   - `"SS at 70 Custom"` with `people: [{"name": "Shaka", "retirement_age": 62, "ss_claim_age": 70, "ss_monthly_benefit": 2600.0}]` reports `people[0].ss_monthly_benefit == 2600.0`, `people[0].effective_ss_monthly_benefit == 2600.0`, `people[0].ss_benefit_auto_scaled == false`, and `ending_balance_real > ss_at_70["ending_balance_real"]`;
   - `"Retire at 60"` with `people: [{"name": "Shaka", "retirement_age": 60, "ss_claim_age": 67}]` reports `retirement_ages == {"Shaka": 60}` and when `Y == 2026` (within `$0.05`): `balance_at_age_90_real == 833711.91`, `ending_balance_real == 876899.76`.
5. **Given** an authenticated household with a saved Base Plan and custom scenarios, **when** `PATCH /api/retirement/scenarios/{id}`, `DELETE /api/retirement/scenarios/{id}`, and invalid requests are sent, **then**:
   - `PATCH` updates only the fields present in the request body (preserving all unspecified levers and `created_at`), updates `updated_at`, and returns the re-evaluated `ScenarioCompareItemOut`;
   - `DELETE` returns `200` with `{"deleted": true, "id": id}`, removes that row from `GET /api/retirement/scenarios`, and leaves the Base Plan and other scenarios untouched;
   - Blank/whitespace-only `name` returns `400`; reserved built-in names (`"Optimistic"`, `"Average"`, `"Average (Base Plan)"`, `"Pessimistic"`, case-insensitive) return `400`; duplicate custom scenario name (case-insensitive) on `POST` or `PATCH` returns `409`;
   - Invalid lever values (`ss_claim_age` outside `62..70`, `retirement_age < 0` or `> life_expectancy`, `retirement_spending_monthly < 0`, `annual_return_pct` outside `-50..50`, `inflation_pct` outside `-10..30`, invalid `roth_conversion_strategy`, invalid `roth_conversion_bracket_pct`, `roth_conversion_annual < 0`, unknown or duplicate person name in `people`) return `400`;
   - Unknown `scenario_id` on `PATCH`, `DELETE`, or `POST .../promote` returns `404`;
   - Attempting to create a 21st custom scenario when 20 already exist returns `400`.
6. **Given** a saved Base Plan with custom non-lever settings (`state_tax_rate_pct: 6.5`, `heir_tax_rate_pct: 28.0`, `capital_gains_tax_rate_pct: 15.0`, `guardrail_cut_pct: 10.0`, `guardrail_trigger_pct: 25.0`, `spending_pattern: "smile"`, `withdrawal_order: "roth_first"`, `other_income_monthly: 500.0`) and a saved custom scenario that changes `retirement_age`, `retirement_spending_monthly`, `ss_claim_age` (auto-scaled to `70`), `annual_return_pct`, `inflation_pct`, and `roth_conversion_strategy` (`"fill_bracket"`, `22%`), **when** `POST /api/retirement/scenarios/{id}/promote` is called, **then**:
   - It returns `200` `RetirementAssumptionsOut` whose `summary.balance_at_plan_end_real`, `summary.lifetime_taxes_real`, `summary.depletion_year`, and `monte_carlo.success_pct` match the custom scenario's `ending_balance_real`, `lifetime_taxes_real`, `depletion_year`, and `mc_success_pct` identically;
   - A new versioned row is appended to `retirement_assumptions` (the previous row remains in the table) and `retirement_people` is updated with the promoted `retirement_age`, `ss_claim_age`, and resolved `effective_ss_monthly_benefit`;
   - Every non-lever Base Plan setting (`state_tax_rate_pct`, `heir_tax_rate_pct`, `capital_gains_tax_rate_pct`, `guardrail_cut_pct`, `guardrail_trigger_pct`, `spending_pattern`, `withdrawal_order`, `other_income_monthly`, plus each person's `birth_year`, `life_expectancy`, `contrib_*`, and `pre_medicare_health_monthly`) is preserved unchanged;
   - The promoted custom scenario row remains persisted in `retirement_scenarios`, and a subsequent `GET /api/retirement/scenarios` shows `preset_average` matching the promoted Base Plan with `0.0` deltas against that custom scenario.
7. **Given** a Base Plan where the primary person has `life_expectancy: 75` (`< 90`), **when** `GET /api/retirement/scenarios` is called, **then** every scenario has `balance_at_age_90_real == null` and `balance_at_age_90 == null` while `ending_balance_real` is populated. **Given** a database with saved custom scenarios, **when** backed up via `GET /api/backup` and restored via `POST /api/restore`, **then** all saved custom scenarios survive the round-trip; and restoring an older SQLite backup that lacks the `retirement_scenarios` table succeeds (`200`) and creates `retirement_scenarios` cleanly via `init_db(seed_users=False)`.
8. **Given** a database seeded by `scripts/seed_demo_db.py`, **when** `GET /api/retirement/scenarios` is called, **then** `people_names == ["Alex", "Sam"]`, `primary_person == "Alex"`, `base_drawdown_configured == true`, `len(scenarios) == 3`, `preset_optimistic.mc_success_pct > preset_average.mc_success_pct > preset_pessimistic.mc_success_pct`, `preset_pessimistic.status == "shortfall"`, and `preset_optimistic.status == preset_average.status == "funded"`. When `Y == 2026` (within `$0.05` / `0.1` pp):
   - `preset_optimistic` (`7.5%` return, `2.0%` inflation): `mc_success_pct == 81.1`, `balance_at_age_90_real == 5074925.59`, `ending_balance_real == 6926173.91`, `lifetime_taxes_real == 942751.16`, `depletion_year == null`;
   - `preset_average` (`6.0%` return, `2.5%` inflation): `mc_success_pct == 53.6`, `balance_at_age_90_real == 1006731.41`, `ending_balance_real == 778040.53`, `lifetime_taxes_real == 462316.52`, `depletion_year == null`;
   - `preset_pessimistic` (`4.5%` return, `3.5%` inflation): `mc_success_pct == 17.3`, `balance_at_age_90_real == 0.0`, `ending_balance_real == 0.0`, `lifetime_taxes_real == 292447.42`, `depletion_year == 2056`, `depletion_ages == {"Alex": 80, "Sam": 77}`.

### Document, stylesheet & script contract (stage 3 tests via `GET /`)

9. **Given** `GET /` returns `200` HTML, **when** `#tab-retirement`, inline `<style>`, and inline `<script>` are inspected, **then**:
   - Inside `<section id="tab-retirement">`, `#ret-scenarios-card` appears **after** `#retirement-line-chart` and **before** `#ret-income-tax-card` (preserving `#ret-stress-card` directly below `#ret-income-tax-card`);
   - `#ret-scenarios-card` contains `#ret-scen-basis-real`, `#ret-scen-basis-nominal`, `#ret-scen-new-btn`, `#ret-scen-editor` (`hidden`), `#ret-scen-form`, `#ret-scen-confirm-bar` (`hidden`), `#retirement-scenarios-chart` inside `.chart-scroll-wrap`, and `#ret-scenarios-table` inside `.ret-scen-table-wrap`;
   - The scenario rendering JS formats dollar amounts using the `#21` canonical helpers (`formatWholeMoney` / `formatCompactMoney` via `fmt0` / `fmtShort`) with tabular numerals on table cells (`font-variant-numeric: tabular-nums`), adds zero external `<script>`, `<link>`, or `<img>` URLs, and leaves desktop `<nav class="tabs">` (8 tabs) and `#tab-backup` (Data & Settings) untouched.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8102`, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a criterion says otherwise. Years and dollar amounts shown below are for `Y = 2026`.

10. **Given** the user has signed in on the demo database, **when** they open the Retirement tab, **then** directly below `📈 Projection` and above `💵 Lifetime Income & Taxes` appears the `⚖️ Scenario Comparison` card (`#ret-scenarios-card`) with `Today's $` active, all 3 built-in presets (**Optimistic**, **Average (Base Plan)**, **Pessimistic**) checked and overlaid on `#retirement-scenarios-chart` on the same axes, and `#ret-scenarios-table` showing `Retire Age` (`Alex 58 / Sam 56`), `MC Success %` (`81.1%`, `53.6%`, `17.3%`), `Age-90 / Final Balance` (`$6,926,174` / `Age 90: $5,074,926`, `$778,041` / `Age 90: $1,006,731`, `$0` / `Age 90: $0`), `Lifetime Taxes` (`$942,751`, `$462,317`, `$292,447`), and `First Shortfall` (`Funded through 2074`, `Funded through 2074`, `Shortfall 2056` with `Alex 80 / Sam 77`).
11. **Given** the Retirement tab on the demo database, **when** the user clicks `+ New Scenario`, **then** `#ret-scen-editor` opens pre-filled from the Base Plan (`Alex 58`, `Sam 56`, `$108,000` annual spending with `= $9,000/mo` hint, `SS 67 / 67`, `6.0%` return, `2.5%` inflation, Roth `No conversions`). **When** the user enters name `Retire 2 Yrs Later`, changes Alex's retirement age to `60` and Sam's to `58`, and clicks `Save Scenario`, **then** the editor closes, `Retire 2 Yrs Later` appears in `#ret-scenarios-table` (`Alex 60 / Sam 58`, `66.3%` MC success / `+12.7 pp`, `$2,026,120` final balance / `Age 90: $2,039,678`, `$551,154` lifetime taxes, `Funded through 2074`) with its checkbox checked, and its trajectory overlays on `#retirement-scenarios-chart`. Reloading the page preserves `Retire 2 Yrs Later`.
12. **Given** the Retirement tab on the demo database with `Retire 2 Yrs Later` saved, **when** the user unchecks `Optimistic` and `Pessimistic`, **then** `#retirement-scenarios-chart` updates to plot only `Average (Base Plan)` and `Retire 2 Yrs Later`. **When** the user switches from `Today's $` to `Nominal $`, **then** `Nominal $` becomes active and both the chart lines and table balance cells update to nominal dollars; switching back restores `Today's $`. **When** the user hovers year `2055` on `#retirement-scenarios-chart`, **then** the tooltip shows year, living ages, and formatted dollar balances for the plotted scenarios.
13. **Given** the Retirement tab on the demo database with `Retire 2 Yrs Later` saved, **when** the user clicks `Edit` on `Retire 2 Yrs Later`, changes Alex and Sam SS claim ages to `70` (verifying the live SSA auto-scale hints display `$3,968/mo` for Alex and `$2,604/mo` for Sam), sets Roth conversion strategy to `Fill up a tax bracket each year` (`22%` bracket), and clicks `Save Scenario`, **then** the table row and chart update immediately (`SS 70 / 70`, `Roth fill 22%`, updated MC %, balance, and lower lifetime taxes). **When** the user creates a second custom scenario (`Cut Spending`) and clicks `Delete` → `Confirm Delete` on `Cut Spending`, **then** `Cut Spending` disappears from the table and chart while `Retire 2 Yrs Later` and the Base Plan remain intact.
14. **Given** the Retirement tab on the demo database with `Retire 2 Yrs Later` edited as in criterion 13, **when** the user clicks `Promote` on `Retire 2 Yrs Later` and clicks `Confirm Promote` in `#ret-scen-confirm-bar`, **then** `#retirement-form` updates to Alex retire `60`, Sam retire `58`, SS `70 / 70` with `$3,968` / `$2,604`, and Roth conversion `fill_bracket` `22%`, the headline KPIs, Projection chart, Stress Tests card, and Scenario Comparison card all refresh, `Average (Base Plan)` matches `Retire 2 Yrs Later` (`0` deltas), and `Retire 2 Yrs Later` stays saved in the table.
15. **Given** a server started on a checkout with no database (`FINANCE_PIN_SHAKA=demo`, no saved retirement plan), **when** the user signs in and opens the Retirement tab, **then** `#ret-scenarios-card` displays `Save a retirement plan above to compare scenarios.` with `+ New Scenario`, table, editor, and chart hidden and no `NaN`, `null`, `undefined`, or empty canvas visible.
16. **Given** the demo database in a 390 × 844 mobile viewport, **when** the Retirement tab is open, **then** `#ret-scenarios-card` header controls wrap cleanly, `#retirement-scenarios-chart` fits inside its card scroll wrapper, `#ret-scenarios-table` scrolls horizontally inside `.ret-scen-table-wrap` without overflowing the page width, and opening `+ New Scenario` stacks editor inputs cleanly with touch-friendly buttons (`>= 44px` height).

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client` (a signed-in FastAPI `TestClient` on a fresh temporary database) and `db_conn` (a `sqlite3` connection to that same database). Test through the HTTP API with `client`; do not import from `backend.main` at module level.
- Compute `Y = datetime.now(timezone.utc).year`.
- Create an account with balance:
  - `acct = client.post("/api/accounts", json={"name": "Brokerage", "type": "investment", "tax_treatment": "taxable", "owner": "Shaka"}).json()`
  - `client.post("/api/networth", json={"month": f"{Y}-11", "account_id": acct["id"], "balance": 600000.0})`
- Save a Base Plan via `POST /api/retirement` with household fields and `people: [{"name": "Shaka", "birth_year": ..., "retirement_age": ..., "life_expectancy": ..., "ss_claim_age": ..., "ss_monthly_benefit": ...}]`.
- For criterion 1's `401` checks, call `client.cookies.clear()` in a dedicated test function so later tests keep their authenticated session.
- For criterion 7's restore-legacy-DB test, take a backup via `GET /api/backup`, drop `retirement_scenarios` from a copy of the SQLite bytes in Python `sqlite3` using a temp file, and restore that copy via `POST /api/restore` with `pin="test-pin-1234"`.
- For criterion 8, import `from scripts.seed_demo_db import seed` inside the test function and call `seed(client)`.
- Because `/api/retirement/scenarios` does not exist yet, assert `resp.status_code == 200` (or `401` / `400` / `409` / `404`) so stage-3 tests fail on status/value assertions rather than import errors.

## API and data changes

### Database schema & migration (`backend/database.py`)

Add `retirement_scenarios` to `SCHEMA` (`CREATE TABLE IF NOT EXISTS` so fresh databases, existing live databases on startup, and restored older backups via `init_db(seed_users=False)` all receive the table non-destructively without touching `_REQUIRED_RESTORE_SCHEMA`):

```sql
CREATE TABLE IF NOT EXISTS retirement_scenarios (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    notes TEXT NOT NULL DEFAULT '',
    annual_return_pct REAL NOT NULL,
    inflation_pct REAL NOT NULL,
    retirement_spending_monthly REAL,
    roth_conversion_strategy TEXT NOT NULL DEFAULT 'none',
    roth_conversion_bracket_pct REAL NOT NULL DEFAULT 22,
    roth_conversion_annual REAL NOT NULL DEFAULT 0,
    roth_conversion_stop_age INTEGER,
    people_overrides_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
```

`people_overrides_json` stores a JSON list of objects:
`[{"name": "<person name>", "retirement_age": 58, "ss_claim_age": 67, "ss_monthly_benefit": null}, ...]`.

### Built-in presets & SSA FRA-67 auto-scaling (`backend/main.py`)

**Built-in presets** (computed on the fly from the latest `retirement_assumptions` + `retirement_people`, never inserted into `retirement_scenarios`, always returned first in `GET /api/retirement/scenarios`):

| Order | `id` | `name` | `is_base_plan` | `notes` | Lever delta vs. Base Plan |
|---|---|---|---|---|---|
| 1 | `preset_optimistic` | `Optimistic` | `false` | `+1.5% return, -0.5% inflation vs. Base Plan` | `annual_return_pct = round(base + 1.5, 4)`, `inflation_pct = round(max(0.0, base - 0.5), 4)` |
| 2 | `preset_average` | `Average (Base Plan)` | `true` | `Current saved Base Plan assumptions` | Identical to Base Plan |
| 3 | `preset_pessimistic` | `Pessimistic` | `false` | `-1.5% return, +1.0% inflation vs. Base Plan` | `annual_return_pct = round(base - 1.5, 4)`, `inflation_pct = round(base + 1.0, 4)` |

Reserved built-in names rejected (case-insensitively, stripped) for custom scenarios:
`_RESERVED_SCENARIO_NAMES = {"optimistic", "average", "average (base plan)", "pessimistic"}`.
Custom scenario cap: `MAX_CUSTOM_SCENARIOS = 20`.

**SSA FRA-67 adjustment factors** (statutory ratios of Primary Insurance Amount at Full Retirement Age 67, for ages `62..70`):

| Age | Exact factor |
|---|---|
| 62 | `0.70` (`7/10`) |
| 63 | `0.75` (`3/4`) |
| 64 | `0.80` (`4/5`) |
| 65 | `13 / 15` (`0.8666666666666667`) |
| 66 | `14 / 15` (`0.9333333333333333`) |
| 67 | `1.0` |
| 68 | `1.08` |
| 69 | `1.16` |
| 70 | `1.24` |

When resolving person `p` from Base Plan (`base_p`) and a scenario's person override (`ov`):
- `retirement_age = min(ov["retirement_age"], base_p["life_expectancy"])` on `GET` (so lowering `life_expectancy` on Base Plan later never causes a 500); on `POST`/`PATCH`/`promote`, strictly validated `0 <= retirement_age <= base_p["life_expectancy"]`.
- `ss_claim_age = ov["ss_claim_age"]` (`None` or `62..70`).
- If `ov["ss_monthly_benefit"] is not None`:
  `effective_ss_monthly_benefit = ov["ss_monthly_benefit"]`, `ss_benefit_auto_scaled = False`.
- Else (`ov["ss_monthly_benefit"] is None`):
  - If `ss_claim_age is None`: `effective_ss_monthly_benefit = None`, `ss_benefit_auto_scaled = False`.
  - Else if `base_p["ss_monthly_benefit"] is None` or `base_p["ss_monthly_benefit"] <= 0`:
    `effective_ss_monthly_benefit = base_p["ss_monthly_benefit"]`, `ss_benefit_auto_scaled = False`.
  - Else if `base_p["ss_claim_age"] is None` or `ss_claim_age == base_p["ss_claim_age"]`:
    `effective_ss_monthly_benefit = base_p["ss_monthly_benefit"]`, `ss_benefit_auto_scaled = False`.
  - Else:
    `effective_ss_monthly_benefit = round(base_p["ss_monthly_benefit"] * (SSA_FRA67_FACTORS[ss_claim_age] / SSA_FRA67_FACTORS[base_p["ss_claim_age"]]), 2)`, `ss_benefit_auto_scaled = True`.
- Any stored override whose `name` (case-insensitive) no longer exists in `retirement_people` is ignored during evaluation; any person in `retirement_people` missing from `people_overrides_json` inherits their Base Plan `retirement_age`, `ss_claim_age`, and `ss_monthly_benefit`.

**Age-90 balance calculation**:
- Let `primary_name = people[0]["name"]`.
- Find the row in `compute_projection(...)` where `row["ages"][primary_name] == 90`:
  - `balance_at_age_90_real = row["balance_real"]` and `balance_at_age_90 = row["balance"]` if such a row exists, else `None`.

### Endpoints (`backend/main.py`)

All endpoints are protected by the existing session cookie middleware (`401` when unauthenticated).

1. **`GET /api/retirement/scenarios` → `Optional[RetirementScenariosOut]`**
   - Returns `200` with `null` when no saved retirement plan (`retirement_assumptions` or `retirement_people`) exists.
   - Otherwise reuses `_prepare_retirement_projection_inputs`, `compute_projection`, `summarize_projection`, and `run_monte_carlo` (leveraging `@lru_cache(maxsize=256)` on `_run_monte_carlo_cached`, so `preset_average` hits the exact cache key already warmed by `GET /api/retirement`).
   - Response model `RetirementScenariosOut`:
     - `people_names: list[str]`
     - `primary_person: str`
     - `base_drawdown_configured: bool`
     - `base_annual_return_pct: float`
     - `base_inflation_pct: float`
     - `scenarios: list[ScenarioCompareItemOut]` (3 built-ins in canonical order, then custom scenarios ordered by `id ASC`).
   - `ScenarioCompareItemOut`:
     - `id: str` (`"preset_optimistic"` | `"preset_average"` | `"preset_pessimistic"` | `f"custom_{custom_id}"`)
     - `custom_id: Optional[int]`
     - `kind: str` (`"builtin"` | `"custom"`)
     - `is_base_plan: bool`
     - `name: str`
     - `notes: str`
     - `annual_return_pct: float`
     - `inflation_pct: float`
     - `retirement_spending_monthly: Optional[float]`
     - `retirement_spending_annual: Optional[float]` (`round(m * 12, 2)` when not `None`, else `None`)
     - `roth_conversion_strategy: str`
     - `roth_conversion_bracket_pct: float`
     - `roth_conversion_annual: float`
     - `roth_conversion_stop_age: Optional[int]`
     - `people: list[ScenarioPersonLeverOut]` (`name`, `retirement_age`, `ss_claim_age`, `ss_monthly_benefit`, `effective_ss_monthly_benefit`, `ss_benefit_auto_scaled`)
     - `drawdown_configured: bool`
     - `retirement_ages: dict[str, int]`
     - `ss_claim_ages: dict[str, Optional[int]]`
     - `first_retirement_year: Optional[int]`
     - `plan_end_year: int`
     - `status: str` (`"shortfall"` if `depletion_year is not None` else `"funded"`)
     - `depletion_year: Optional[int]`
     - `depletion_ages: Optional[dict[str, int]]`
     - `mc_success_pct: Optional[float]`
     - `mc_runs: Optional[int]`
     - `balance_at_age_90_real: Optional[float]`
     - `balance_at_age_90: Optional[float]`
     - `ending_balance_real: float`
     - `ending_balance: float`
     - `after_tax_ending_balance_real: float`
     - `lifetime_taxes_real: float`
     - `total_roth_conversions_real: float`
     - `ending_balance_delta_real: float`
     - `lifetime_taxes_delta_real: float`
     - `mc_success_delta_pct: Optional[float]`
     - `trajectory: list[ScenarioTrajectoryPoint]` (`year`, `ages`, `balance_real`, `balance`, `shortfall`)
     - `created_at: Optional[str]`
     - `updated_at: Optional[str]`

2. **`POST /api/retirement/scenarios` → `ScenarioCompareItemOut`**
   - Body `RetirementScenarioCreateIn`:
     - `name: str` (required, stripped, 1–80 chars)
     - `notes: str = ""` (stripped, max 300 chars)
     - Optional levers (any field absent from `payload.model_fields_set` is cloned from the current Base Plan; an explicit `null` for `retirement_spending_monthly` or `roth_conversion_stop_age` is respected):
       - `annual_return_pct: Optional[float] = None` (`-50.0 <= v <= 50.0`, finite)
       - `inflation_pct: Optional[float] = None` (`-10.0 <= v <= 30.0`, finite)
       - `retirement_spending_monthly: Optional[float] = None` (`>= 0`, finite)
       - `roth_conversion_strategy: Optional[str] = None` (`"none"` | `"fill_bracket"` | `"fixed"`)
       - `roth_conversion_bracket_pct: Optional[float] = None` (`10`, `12`, `22`, `24`, `32`, `35`)
       - `roth_conversion_annual: Optional[float] = None` (`>= 0`, finite)
       - `roth_conversion_stop_age: Optional[int] = None` (`1 <= v <= 120`)
       - `people: Optional[list[ScenarioPersonLeverIn]] = None` (each item has `name: str`, `retirement_age: int`, `ss_claim_age: Optional[int] = None`, `ss_monthly_benefit: Optional[float] = None`; when omitted, every Base Plan person is cloned with `ss_monthly_benefit: None`; when partially provided, listed people override matching Base Plan people case-insensitively while unlisted Base Plan people inherit Base Plan `retirement_age` and `ss_claim_age` with `ss_monthly_benefit: None`).
   - Validation errors: no Base Plan (`400`), max 20 custom scenarios (`400`), blank/too-long/reserved name (`400`), duplicate name case-insensitively (`409`), out-of-range levers or unknown/duplicate person names (`400`).
   - Inserts into `retirement_scenarios` and returns the evaluated `ScenarioCompareItemOut` (status `200`).

3. **`PATCH /api/retirement/scenarios/{scenario_id}` → `ScenarioCompareItemOut`**
   - `scenario_id: int`. Returns `404` if not found; `400` if no Base Plan exists.
   - Body `RetirementScenarioUpdateIn`: all fields optional (`name`, `notes`, household levers, `people`). Updates only fields present in `payload.model_fields_set`. For `people`, each supplied entry updates the matching person (preserving existing overrides for any Base Plan person not mentioned in the partial list, and rejecting unknown/duplicate names with `400`).
   - Re-validates merged row (same rules as `POST`; duplicate name excluding self → `409`), updates `retirement_scenarios` with new `updated_at`, and returns the re-evaluated `ScenarioCompareItemOut`.

4. **`DELETE /api/retirement/scenarios/{scenario_id}` → `dict`**
   - `scenario_id: int`. Returns `404` if not found.
   - Deletes the row from `retirement_scenarios` and returns `{"deleted": true, "id": scenario_id}`.

5. **`POST /api/retirement/scenarios/{scenario_id}/promote` → `RetirementAssumptionsOut`**
   - `scenario_id: int`. Returns `404` if not found; `400` if no Base Plan exists.
   - Resolves the scenario's levers against the latest Base Plan (`retirement_assumptions` + `retirement_people`), constructs a `RetirementAssumptionsIn` combining the Base Plan's non-lever fields with the scenario's levers (including each person's resolved `retirement_age`, `ss_claim_age`, and `effective_ss_monthly_benefit`), validates with `_validate_retirement`, updates `retirement_people` and appends a new row to `retirement_assumptions` in the same transaction, leaves the custom scenario row untouched in `retirement_scenarios`, and returns `_build_retirement_out(...)`.

## UI changes

All changes are on the **Retirement** tab (`#tab-retirement`) in `frontend/index.html`, adhering to `#21`'s read-first layout, canonical money helpers (`formatWholeMoney` / `formatCompactMoney`), and tabular numerals (`tabular-nums`).

### New card: `⚖️ Scenario Comparison` (`#ret-scenarios-card`)

Placed directly below the `📈 Projection` card (`#retirement-line-chart`) and directly above `#ret-income-tax-card` (`💵 Lifetime Income & Taxes`), keeping `#ret-stress-card` directly below `#ret-income-tax-card`.

**Header & controls**:
- Heading: `⚖️ Scenario Comparison`
- Subtitle (`#ret-scen-subtitle`): `"Compare built-in market presets and custom scenarios side by side. Toggle checkboxes to overlay scenarios on the chart."`
- Right-aligned controls (`.ret-scen-controls`, wrapping cleanly on mobile):
  - Dollar basis toggle (reusing `.ret-seg-group` / `.ret-seg-btn`):
    - `Today's $` (`#ret-scen-basis-real`, `aria-pressed="true"` by default)
    - `Nominal $` (`#ret-scen-basis-nominal`, `aria-pressed="false"`)
  - Primary button: `+ New Scenario` (`#ret-scen-new-btn`) — clones the current Base Plan and opens `#ret-scen-editor`.

**Empty / loading states** (hides `#ret-scen-content`, `#ret-scen-editor`, `#ret-scen-confirm-bar`, and `#ret-scen-new-btn`; destroys `#retirement-scenarios-chart`):
- Loading: `"Loading scenarios…"`
- No saved Base Plan (`null`): `"Save a retirement plan above to compare scenarios."`

**Inline collapsible scenario editor (`#ret-scen-editor`, `hidden` by default)**:
- Heading (`#ret-scen-editor-title`): `"New Scenario (cloned from Base Plan)"` (or `"New Scenario (cloned from {preset})"` / `"Edit Scenario: {name}"`).
- Form `#ret-scen-form` (`novalidate`):
  - `Scenario name` (`#ret-scen-name`, required, max 80 chars) and `Notes (optional)` (`#ret-scen-notes`, max 300 chars).
  - **Per-person levers** (`#ret-scen-people`): one compact row/block per person in the household with:
    - `Retire at (age)` (`#ret-scen-p{i}-retire`, integer)
    - `SS claim age (62–70)` (`#ret-scen-p{i}-ss-age`, optional integer)
    - `SS $/mo override` (`#ret-scen-p{i}-ss-benefit`, optional number, placeholder `"Auto (SSA scale)"`, with live subtext `#ret-scen-p{i}-ss-hint` displaying the computed SSA FRA-67 auto-scaled monthly benefit in whole dollars whenever `ss_claim_age` is set and override is blank, e.g. `"Auto at 70: $3,968/mo"`).
  - **Household levers**:
    - `Annual retirement spending (today's $)` (`#ret-scen-spending-annual`, optional number, step `1000`, pre-filled with `Math.round(monthly * 12)` and displaying live subtext `#ret-scen-spending-monthly-hint`, e.g., `"= $9,000/mo"`). If unmodified from its initial cloned value, submits exact original `retirement_spending_monthly`; if edited, submits `round(annual / 12, 2)` (or `null` when blank).
    - `Expected annual return (%)` (`#ret-scen-return`, required number, step `0.1`)
    - `Inflation (%)` (`#ret-scen-inflation`, required number, step `0.1`)
  - **Roth conversions**:
    - `Roth conversion strategy` (`#ret-scen-conv-strategy`: `none`, `fill_bracket`, `fixed`)
    - Conditional inputs toggling visibility cleanly on strategy change: `Fill up to bracket` (`#ret-scen-conv-bracket`: `10`, `12`, `22`, `24`, `32`, `35`), `Amount per year (today's $)` (`#ret-scen-conv-annual`), and `Stop converting at age` (`#ret-scen-conv-stop`, blank = RMD age).
  - Inline error message (`#ret-scen-form-error`, `role="alert"`, `hidden`) surfacing API `400`/`409` details.
  - Action buttons: `Save Scenario` (`#ret-scen-save-btn`, primary) and `Cancel` (`#ret-scen-cancel-btn`, secondary).

**Inline confirmation bar (`#ret-scen-confirm-bar`, `hidden` by default)**:
- Used for both **Promote to Base Plan** (`Confirm Promote` / `Cancel`) and **Delete** (`Confirm Delete` / `Cancel`) so actions require explicit confirmation without blocking browser `window.confirm()` dialogs.

**Overlay multi-line chart (`#retirement-scenarios-chart` inside `.ret-scen-chart-wrap.chart-scroll-wrap > .chart-scroll-inner.chart-scroll-wide-lg`)**:
- Rendered via `renderChart('retirement-scenarios-chart', ...)` directly above the comparison table inside `#ret-scen-content`.
- Plots every checked scenario on shared axes:
  - X-axis: sorted union of years across all selected scenarios, labeled `${year} (${ages})` (omitting ages past `life_expectancy` as `—`), `maxTicksLimit: 12`.
  - Y-axis: `beginAtZero: true`, ticks formatted via `formatCompactMoney(v, 'USD')` (`fmtShort`).
  - Values: `balance_real` when `Today's $` is active, `balance` when `Nominal $` is active.
  - Visual distinction:
    - `preset_average` (**Average (Base Plan)**): solid `#3498db`, `borderWidth: 3`, light fill `rgba(52, 152, 219, 0.08)`.
    - `preset_optimistic`: dashed `[6, 4]` `#2ecc71`, `borderWidth: 2.2`.
    - `preset_pessimistic`: dashed `[6, 4]` `#ff453a`, `borderWidth: 2.2`.
    - Custom scenarios: solid lines cycling through `#bf5af2`, `#ff9f0a`, `#64d2ff`, `#1abc9c`, `#ff6b9d`, `#ffd60a`, `borderWidth: 2.5`.
  - Selection state: on initial load, all 3 built-in presets plus any existing custom scenarios are checked; newly created scenarios are auto-checked; user checkbox toggles persist across edits, deletes, basis switches, and Base Plan saves. If zero scenarios are checked, destroys the chart and shows an inline prompt `"Select at least one scenario below to plot its trajectory."` (`#ret-scen-chart-empty`).
  - Hover tooltip (`interaction: { mode: 'index', intersect: false }`): shows year & living ages, each selected scenario's balance via `formatWholeMoney(v, 'USD')`, and `Shortfall: $X` when a plotted scenario has a shortfall in that year.

**Side-by-side comparison table (`#ret-scenarios-table` inside `.ret-scen-table-wrap` with `overflow-x: auto; max-width: 100%`)**:
- Columns: `Show` (checkbox + line-color swatch), `Scenario`, `Retire Age`, `MC Success %` (`.ret-scen-num`), `Age-90 / Final Balance` (`.ret-scen-num`, header updates with `(today's $)` / `(nominal $)`), `Lifetime Taxes (today's $)` (`.ret-scen-num`), `First Shortfall`, `Actions`.
- All numeric values use tabular numerals (`tabular-nums` / `table td`) and canonical whole-dollar formatting (`formatWholeMoney(v, 'USD')`).
- Built-in rows show badge (`Base Plan` or `Preset`), assumption subline (`7.5% ret · 2.0% infl`), and a `Clone` button.
- Custom rows show `Custom` badge, concise lever summary (`$96,000/yr · Roth fill 22%` + notes), signed deltas vs. Base Plan on MC Success %, Final Balance, and Lifetime Taxes (with lower taxes colored green and higher taxes colored red), and `Edit`, `Promote`, `Delete` action buttons.
- Mobile (`< 640px`): `.ret-scen-controls` wraps cleanly, `.ret-scen-table-wrap` scrolls horizontally inside its card without page overflow, editor form rows stack to 1 column, and buttons meet `min-height: 44px`.

**Data flow**:
- `loadRetirementTab()` runs `loadRetirementScenarios()` alongside `loadRetirementStressTests()` whenever a saved plan exists (or renders the no-plan empty state immediately when `data` is `null`).
- `submitRetirement()` triggers `loadRetirementScenarios()` after `POST /api/retirement` succeeds.
- Promoting a scenario updates `#retirement-form` inputs from the returned `RetirementAssumptionsOut`, calls `renderPeopleForm`, `renderRetirementProjection`, `loadRetirementStressTests`, `loadRetirementScenarios`, and refreshes `/api/retirement/accounts`.
- Monotonic `scenariosFetchSeq` guards against stale out-of-order responses.

## Planner's choices the owner can change

1. **Built-in presets — relative offsets from Base Plan (`+1.5% / -0.5%`, `Base`, `-1.5% / +1.0%`) with `Average` = Base Plan vs. fixed absolute rates (e.g., 8% / 6% / 4%) separate from Base Plan**: Using relative offsets ensures Optimistic is always strictly better and Pessimistic always strictly worse than any household's saved Base Plan (and avoids a duplicate row when the Base Plan is already `6.0% / 2.5%`). Fixed absolute rates separate from Base Plan would add a 4th row whenever Base Plan differs and could invert if the household sets an expected return above 8%.
2. **Override-based custom scenarios (live balances & inherited tax/guardrail settings) vs. full frozen snapshots**: Custom scenarios persist only the named planning levers and project against today's live account balances, RSUs, tax rates, volatility, withdrawal order, spending pattern, and guardrails so scenarios stay useful as balances grow each month. Freezing a complete snapshot at creation time would let scenarios reflect past balances at the cost of silently going stale.
3. **Automatic SSA FRA-67 benefit scaling when a scenario changes `ss_claim_age`**: Leaving `ss_monthly_benefit` blank when changing `ss_claim_age` scales the Base Plan's monthly benefit by the statutory FRA-67 factor ratio (`0.70` at 62 → `1.00` at 67 → `1.24` at 70), while still permitting an explicit per-person dollar override. Keeping `ss_monthly_benefit` unscaled would misrepresent claiming at 70 vs. 62 unless the user manually typed an `ssa.gov` figure for every scenario.
4. **Promote to Base Plan keeps the custom scenario saved vs. deleting it on promote**: Keeping the custom scenario row in `retirement_scenarios` preserves its name and notes (and shows `0` deltas against Base Plan once promoted). Auto-deleting on promote would keep the table shorter at the risk of discarding notes or history.
5. **Card placement inside `#tab-retirement` & inline editor vs. modal**: Placing `⚖️ Scenario Comparison` directly below `📈 Projection` and above `💵 Lifetime Income & Taxes` keeps side-by-side comparison high in the read-first flow and leaves `#ret-stress-card` directly below `#ret-income-tax-card` (matching `#25`). Using an inline collapsible editor and inline confirm bar keeps the comparison table visible and avoids tall mobile modals or blocking `window.confirm()` dialogs.
6. **Spending input unit — annual spending in UI backed by `retirement_spending_monthly` in SQLite/API**: Storing and accepting `retirement_spending_monthly` preserves exact 1:1 parity with `POST /api/retirement` (avoiding rounding drift on clone and promote) while presenting `Annual retirement spending (today's $)` with a live monthly subtext in the scenario editor UI and returning `retirement_spending_annual` alongside `retirement_spending_monthly` in API responses.
7. **Age-90 balance definition for two-person households**: `balance_at_age_90_real` reports the balance in the year the primary (first) person reaches age 90 (or `null` if their `life_expectancy < 90`), shown as a subline inside the `Age-90 / Final Balance` column. Using the younger spouse's age 90 or splitting into two separate columns would change the reference year or widen the comparison table.

## Risks for the reviewer

- **SSA claiming age without benefit scaling (or double-scaling on Promote)**: Changing `ss_claim_age` from `67` to `70` without applying the `1.24` SSA ratio makes delaying Social Security look artificially worse; conversely, promoting a scenario to Base Plan must write `effective_ss_monthly_benefit` to `retirement_people` AND keep `ss_monthly_benefit` intact (or re-evaluated without double-scaling when the custom scenario is read back against the newly promoted Base Plan!). Check carefully: if a custom scenario stored `ss_claim_age: 70, ss_monthly_benefit: null`, and you promote it so Base Plan now has `ss_claim_age: 70, ss_monthly_benefit: 3968.0`, then on the next `GET /api/retirement/scenarios`, `scen_ss_claim_age == base_ss_claim_age` (`70 == 70`), so the ratio is `1.0` and `effective_ss_monthly_benefit` stays `3968.0` — zero double-scaling! Verify this invariant explicitly!
- **Partial update (`PATCH`) vs. explicit `null` distinction**: Using `if payload.retirement_spending_monthly is not None` instead of checking `payload.model_fields_set` makes it impossible to clear `retirement_spending_monthly` or `roth_conversion_stop_age` to `null` (or clear `ss_monthly_benefit` back to auto-scaling). Verify `model_fields_set` is used for both `POST` cloning and `PATCH` partial updates.
- **Promote transaction atomicity and non-lever field preservation**: Promoting a scenario updates `retirement_people` and inserts a new row into `retirement_assumptions`. Dropping any column from `_HOUSEHOLD_FIELDS` (e.g., `guardrail_cut_pct`, `spending_pattern`, `withdrawal_order`, `rsu_vest_tax_rate_pct`, `other_income_monthly`, `state_tax_rate_pct`, `heir_tax_rate_pct`, `capital_gains_tax_rate_pct`, `taxable_cost_basis_pct`, `healthcare_inflation_pct`, `return_volatility_pct`) or failing to keep both writes in one transaction will silently corrupt the household's Base Plan.
- **Stale person overrides after Base Plan edits**: If the household removes a person, renames a person, or lowers `life_expectancy` on the Base Plan after saving a custom scenario, `GET /api/retirement/scenarios` must never raise `KeyError`, `ValueError`, or `500`. Verify person matching is case-insensitive, unknown stored overrides are ignored gracefully, missing people inherit Base Plan defaults, and `retirement_age` is safely clamped on read.
- **Restore compatibility with older SQLite backups**: Do **not** add `retirement_scenarios` to `_REQUIRED_RESTORE_SCHEMA`; older backups predating Issue #2 must still pass `_validate_staged_sqlite` and get `retirement_scenarios` created automatically by `database.init_db(seed_users=False)`.
- **Inflation floor & negative return edge cases**: `preset_optimistic` must floor `inflation_pct` at `0.0` (`max(0.0, base - 0.5)`) so a low-inflation Base Plan does not become deflationary unexpectedly. Verify `compute_projection` and `summarize_projection` receive each scenario's own `inflation_pct` (not the Base Plan's `inflation_pct`) when computing `balance_real`, `lifetime_taxes_real`, and `after_tax_wealth_at_plan_end_real`.
- **Monte Carlo cache key isolation & performance**: Ensure every scenario passes its own `annual_return_pct` as `mean_return_pct` to `run_monte_carlo` (not the Base Plan's `annual_return_pct`!) and never mutates cached structures; `preset_average` must hit the exact same `_run_monte_carlo_cached` key as `GET /api/retirement`. Verify `tests/test_performance_invariants.py` and existing `#21` / `#23` / `#25` acceptance tests pass unchanged.
- **XSS & stale async race conditions in frontend**: User-supplied scenario `name` and `notes` must be escaped with `escapeHtml(...)` everywhere in table HTML, confirm bar text, and tooltips, and `data-scenario-id` / `onclick` handlers must use integer `custom_id` or escaped preset IDs (never raw user text inside inline JS strings). A monotonic `scenariosFetchSeq` must discard out-of-order `GET /api/retirement/scenarios` responses.
