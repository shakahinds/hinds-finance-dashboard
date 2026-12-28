# 016: Life events in the retirement plan

Issue: #16 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

The household can add dated one-time or multi-year life events (such as college tuition, a home sale, an inheritance, part-time work, a pension, or a major expense) to the retirement plan, configure each event's inflation basis, tax treatment, and 529-first funding, toggle events on or off for fast what-if testing, and see labeled markers and immediate updates to the projection chart and chance of success.

## Non-goals

- No changes to `scripts/seed_demo_db.py` (the demo database stays unchanged so all existing demo-based acceptance tests remain exact; the Life Events section starts empty on a fresh demo DB).
- No ongoing monthly 529 contributions on `retirement_people` or per-child beneficiary matching; all `type = '529'` accounts form one household 529 education pool that compounds with portfolio returns and pays eligible outflows tax-free before falling back to normal drawdown.
- No non-qualified 529 withdrawal penalty modeling or 529-to-Roth rollover rules; unused 529 funds stay in `education_529_balance` and are excluded from general retirement `balance` and `after_tax_wealth_at_plan_end_real`.
- No per-scenario life-event overrides on `retirement_scenarios`; enabled household life events flow uniformly into the Base Plan, Scenario Comparison presets and custom scenarios, Stress Tests, Home overview, and Printable Plan Report.
- No changes to existing Plan Coach rules (`#22`) or to how unvested RSUs, Social Security, or net rental income are modeled.
- No custom growth rate per life event beyond the two inflation modes (today's dollars tracking plan inflation vs. fixed nominal with no inflation) and no partial-year / monthly proration (all flows are annual start-of-year, matching `compute_projection`).
- No automatic home-equity balance deduction when modeling a Home Sale inflow (real estate accounts stay manual in Net Worth).
- No browser test runner added to pytest; page criteria are verified in Stage 6 on demo data with screenshots.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`), which is the year of `projection[0]`. Projection row `i` (`i >= 1`) is calendar year `Y + i`, with start-of-year cumulative inflation factor `t = (1 + inflation_pct / 100) ** (i - 1)`.

### API (stage 3 writes `tests/acceptance/test_016_life_events_in_retirement_plan.py` for these)

1. **Given** an unauthenticated client and an authenticated client on an empty database, **when** unauthenticated requests hit `GET /api/retirement/life-events`, `POST /api/retirement/life-events`, `PATCH /api/retirement/life-events/1`, and `DELETE /api/retirement/life-events/1`, **then** all four return `401`; **when** the authenticated client calls `GET /api/retirement/life-events`, **then** it returns `200` and `[]`; and **when** a basic retirement plan is saved via `POST /api/retirement` and read via `GET /api/retirement` with no life events and no 529 accounts, **then** both responses include `life_events == []`, `education_529_total == 0.0`, and every projection row (including row `0`) has `life_event_inflow == 0.0`, `life_event_outflow == 0.0`, `withdrawal_529 == 0.0`, `education_529_balance == 0.0`, and `life_events == []`.

2. **Given** an authenticated client, **when** it creates a one-time event omitting `end_year` (`start_year = Y + 5`) and a multi-year event (`start_year = Y + 2`, `end_year = Y + 5`), **then** `POST /api/retirement/life-events` returns `200` with `end_year == start_year` on the one-time event, `GET /api/retirement/life-events` returns them ordered by `(start_year ASC, end_year ASC, id ASC)`, `PATCH /api/retirement/life-events/{id}` updates partial fields (including toggling `enabled` and auto-clearing `tax_mode`/`tax_rate_override_pct` when switching `direction` to `"outflow"` without explicit conflicting fields, or clearing `use_529_first` when switching to `"inflow"`), `DELETE /api/retirement/life-events/{id}` returns `200` with `{"deleted": true, "id": id}`, missing IDs return `404` on `PATCH`/`DELETE`, and invalid payloads return `422` (blank/whitespace `name`, `amount <= 0`, `end_year < start_year`, `direction == "outflow"` with `tax_mode != "tax_free"` or non-null `tax_rate_override_pct`, `direction == "inflow"` with `use_529_first == true`, `tax_mode == "tax_free"` with non-null `tax_rate_override_pct`, or `tax_rate_override_pct < 0` or `> 100`).

3. **Given** a one-person household (`birth_year = Y - 50`, `retirement_age = 60`, `life_expectancy = 65`) with `$100,000` in a linked Taxable investment account, `annual_return_pct = 0`, `inflation_pct = 10`, `state_tax_rate_pct = 0`, `capital_gains_tax_rate_pct = 0`, `taxable_cost_basis_pct = 100`, `return_volatility_pct = 0`, and `retirement_spending_monthly = null`, **when** a tax-free inflow of `$10,000` for `Y + 1` to `Y + 3` is created with `inflation_adjusted: true`, **then** `GET /api/retirement` reports `life_event_inflow` of `10000.0`, `11000.0`, and `12100.0` in `Y + 1`, `Y + 2`, and `Y + 3` and `taxable_balance == 133100.0` (with `taxable_basis == 133100.0`) at `Y + 3`; and **when** that event is patched to `inflation_adjusted: false` (fixed nominal), **then** `life_event_inflow` is `10000.0` in each of `Y + 1`, `Y + 2`, and `Y + 3`, `taxable_balance == 130000.0` at `Y + 3`, and `total_spendable_income_real` in `Y + 3` is `8264.46` (within `$0.02`).

4. **Given** a retired single-person household (`birth_year = Y - 65`, `retirement_age = 60`, `life_expectancy = 68`) with `$100,000` in a Taxable investment account, `annual_return_pct = 0`, `inflation_pct = 0`, `state_tax_rate_pct = 5`, `capital_gains_tax_rate_pct = 20`, `taxable_cost_basis_pct = 50` (starting basis `$50,000`), `return_volatility_pct = 0`, and `retirement_spending_monthly = null`, **when** tested one event at a time in `Y + 1`, **then**:
   - a `$100,000` `tax_free` inflow yields `taxes == 0.0`, `capital_gains_tax == 0.0`, `taxable_balance == 200000.0`, and `taxable_basis == 150000.0`;
   - a `$100,000` `capital_gains` inflow with `tax_rate_override_pct = null` yields `taxes == 20000.0`, `capital_gains_tax == 20000.0`, `taxable_balance == 180000.0`, and `taxable_basis == 130000.0`;
   - patching that `capital_gains` inflow to `tax_rate_override_pct = 10.0` yields `taxes == 10000.0`, `capital_gains_tax == 10000.0`, `taxable_balance == 190000.0`, and `taxable_basis == 140000.0`;
   - a `$50,000` `ordinary_income` inflow with `tax_rate_override_pct = null` yields `ordinary_income == 50000.0`, `taxes == 6320.0` (`$3,820` federal single 2026 brackets + `$2,500` state), `capital_gains_tax == 0.0`, `taxable_balance == 143680.0`, and `taxable_basis == 93680.0` (and with a `$100,000` Traditional IRA and `roth_conversion_strategy = "fill_bracket"` at `12%`, `roth_conversion` in `Y + 1` is reduced to `16500.0`);
   - patching that `ordinary_income` inflow to `tax_rate_override_pct = 25.0` yields flat `taxes == 12500.0`, `ordinary_income == 0.0`, `taxable_balance == 137500.0`, and `taxable_basis == 87500.0`.

5. **Given** a retired single-person household (`birth_year = Y - 65`, `retirement_age = 60`, `life_expectancy = 68`) with `annual_return_pct = 0`, `inflation_pct = 0`, `state_tax_rate_pct = 0`, `capital_gains_tax_rate_pct = 0`, `taxable_cost_basis_pct = 100`, `return_volatility_pct = 0`, `$20,000` Taxable, `$30,000` Pre-tax, and `$15,000` Roth, and `retirement_spending_monthly = 1000` (`$12,000/yr`), **when** a `$40,000` `outflow` event (`use_529_first = false`) is active in `Y + 1`, **then**:
   - under `withdrawal_order = "roth_first"`, `Y + 1` draws `withdrawal_taxable == 20000.0`, `withdrawal_roth == 15000.0`, and the remainder from `withdrawal_pretax` (`> 17000.0`, grossed up for federal tax above the `$16,100` deduction) with `living_spending == 12000.0`, `need == 12000.0`, `life_event_outflow == 40000.0`, and `total_outflow == need + life_event_outflow + taxes + penalties == total_spendable_income` (within `$0.02`);
   - under `withdrawal_order = "pretax_first"`, `Y + 1` draws `withdrawal_taxable == 20000.0`, then Pre-tax before Roth;
   - when the outflow is increased to `$80,000` in `Y + 1` so all accounts exhaust, `shortfall > 0`, `summary.depletion_year == Y + 1`, and `total_outflow - total_spendable_income == shortfall` (within `$0.02`).

6. **Given** a retired single-person household (`birth_year = Y - 65`, `retirement_age = 60`, `life_expectancy = 68`) with `annual_return_pct = 0`, `inflation_pct = 0`, `state_tax_rate_pct = 0`, `capital_gains_tax_rate_pct = 0`, `taxable_cost_basis_pct = 100`, `return_volatility_pct = 0`, `retirement_spending_monthly = null`, a `529` account with balance `$50,000`, a Taxable account with `$30,000`, and a Roth IRA with `$40,000`, **when** `GET /api/retirement/accounts` and `GET /api/retirement` are read, **then** both report `education_529_total == 50000.0` while `current_balance == 70000.0` (529 kept separate from retirement portfolio); **when** a College outflow (`preset = "college"`, `$40,000/yr`, `Y + 1` to `Y + 2`, `use_529_first = true`) is added, **then**:
   - row `0` (`Y`) has `education_529_balance == 50000.0`, `withdrawal_529 == 0.0`, and `balance == 70000.0`;
   - row `1` (`Y + 1`) has `withdrawal_529 == 40000.0`, `education_529_balance == 10000.0`, `withdrawal_taxable == 0.0`, `taxes == 0.0`, `balance == 70000.0`, and `total_spendable_income == total_outflow == 40000.0`;
   - row `2` (`Y + 2`) has `withdrawal_529 == 10000.0`, `education_529_balance == 0.0`, `withdrawal_taxable == 30000.0`, `withdrawal_roth == 0.0`, `balance == 40000.0`, and `total_spendable_income == total_outflow == 40000.0`;
   - patching that event to `use_529_first = false` leaves `education_529_balance == 50000.0` and `withdrawal_529 == 0.0` in all rows while drawing `Y + 1` from Taxable (`30000.0`) and Roth (`10000.0`);
   - re-enabling `use_529_first = true`, moving the College outflow to one-time `$60,000` in `Y + 2`, and setting `annual_return_pct = 12.0` compounds the 529 pool to `56341.25` at end of `Y + 1` and draws `withdrawal_529 == 56341.25` plus `withdrawal_taxable == 3658.75` in `Y + 2` (within `$0.02`);
   - adding a non-USD `529` account converts its latest snapshot to USD via `fx_rates` in `education_529_total`.

7. **Given** a household with a saved retirement plan including `retirement_spending_monthly = 6000`, `annual_return_pct = 6.0`, `return_volatility_pct = 14.0`, `$100,000` Taxable, and `$500,000` Pre-tax, **when** baseline `GET /api/retirement`, `GET /api/retirement/scenarios`, `GET /api/retirement/stress-tests`, `GET /api/home`, and `GET /api/report/plan` are recorded, then a `$300,000` outflow in `Y + 2` (`enabled: true`) is created, **then** all five endpoints reflect the lower ending balance and lower `monte_carlo.success_pct` (and `GET /api/report/plan` includes the saved `life_events` list under `retirement`); and **when** the event is patched to `{"enabled": false}`, **then** all five endpoints return the exact baseline ending balance and `monte_carlo.success_pct` while `GET /api/retirement` still lists the event with `enabled == false`.

8. **Given** a one-person accumulation-phase household (`birth_year = Y - 50`, `retirement_age = 60`, `life_expectancy = 65`, `$100,000` Taxable, `0%` return/inflation/taxes), **when** four events are created—a `$10,000` inflow in `Y - 1` (past), a `$10,000` inflow in `Y` (current year), a `$20,000` inflow spanning `Y` through `Y + 2` (partial overlap), and a `$10,000` inflow in `Y + 20` (after `plan_end_year = Y + 15`), **then** row `0` (`Y`) has `life_event_inflow == 0.0` and `life_events == []`, only rows `Y + 1` and `Y + 2` apply the `$20,000` inflow (`life_event_inflow == 20000.0`, `taxable_balance == 140000.0` at `Y + 2`), and the past, current-year, and post-plan events have zero effect on every projection row; and **given** a freshly seeded demo database (`scripts/seed_demo_db.py`), **when** `GET /api/retirement` is called, **then** `life_events == []`, `education_529_total == 0.0`, and existing demo RSU/projection numbers remain unchanged.

### Document, stylesheet & script contract (stage 3 tests via `GET /`)

9. **Given** `GET /` returning `frontend/index.html`, **then**:
   - `#tab-retirement` contains `#ret-life-events-card` with collapsible `<details id="ret-life-events-details">` placed after `#retirement-form` and before `#retirement-line-chart`;
   - `#ret-le-presets` contains quick-fill preset buttons for all six presets (`data-preset="college"`, `home_sale`, `inheritance`, `part_time_work`, `pension`, `major_expense`) alongside `#ret-le-add-btn`;
   - `#ret-le-form` includes `#ret-le-name`, `#ret-le-direction`, `#ret-le-amount`, `#ret-le-shape`, `#ret-le-start-year`, `#ret-le-end-year`, `#ret-le-fixed-nominal` ("Fixed nominal (no inflation)"), `#ret-le-tax-mode` (`tax_free`, `ordinary_income`, `capital_gains`), `#ret-le-tax-override`, `#ret-le-use-529` ("Draw from 529 accounts first"), and `#ret-le-notes`;
   - CSS applies `font-variant-numeric: tabular-nums` to life-event numeric amounts/badges and `@media (max-width: 639px)` rules enforce single-column form stacking and `min-height: 44px` touch targets;
   - JS uses `formatWholeMoney` and `formatCompactMoney` (never raw `$-` or ad-hoc `toLocaleString` currency concatenation) for life-event amounts and chart markers, draws life-event markers in `renderRetirementProjection` via `retMarkers`, and renders optional `'Life event inflows'` and `'529 withdrawals'` bars in `renderRetirementIncomeTaxChart`.

### Page (stage 6 verifies these on the demo data, with screenshots)

10. **Given** a fresh demo database logged in on desktop (`1440×900`) on the Retirement tab, **when** the user expands/collapses the **Life Events** section and creates events using quick-fill presets—a 4-year **College** outflow (`$40,000/yr`, today's $, `529 first`), a one-time **Home Sale** inflow (`$400,000`, capital gains), and a multi-year **Pension** inflow (`$24,000/yr`, Fixed nominal, ordinary income)—**then** each preset pre-fills its documented defaults, saving each event immediately refreshes the saved list (formatted with `formatWholeMoney`, ASCII `-` before `$`, `tabular-nums`), headline `Chance of success` and `Money lasts`, Projection chart, Lifetime Income & Taxes chart (showing `'Life event inflows'`), and Year-by-year detail table.

11. **Given** the active life events from criterion 10 on the Retirement tab, **when** viewing the **Projection** chart (`#retirement-line-chart`), **then** each active event displays a dashed vertical labeled marker in distinct inflow (`#ffd60a`) / outflow (`#ff9f0a`) colors (one-time as `{Name} +$…` / `-$…`, multi-year at its first active projected year as `{Name} +$…/yr (Ny)` / `-$…/yr (Ny)`) with no overlapping labels against Retire, RMD, RSU, or Money-runs-out markers, and toggling **"Show nominal dollars"** updates inflation-adjusted marker labels to nominal values and fixed-nominal marker labels to their exact un-deflated amount.

12. **Given** the saved life events on the Retirement tab, **when** the user unchecks the **Enable / Disable** toggle on the Home Sale event, **then** its row dims, its chart marker disappears, and the Projection chart and `Chance of success` immediately update to the without-Home-Sale result without deleting the event; re-checking restores both; and clicking **Delete** opens the inline confirmation bar and removes the event on confirm.

13. **Given** the demo database with a newly added `529` account (`"Demo 529"`, balance `$80,000` in Net Worth) and a 4-year **College** outflow (`$30,000/yr`, `use_529_first: true`), **when** the Retirement tab is opened, **then** the Retirement Accounts card and Life Events header show the `$80,000` 529 pool, the Lifetime Income & Taxes chart renders a `'529 withdrawals'` bar for the College years, the Year-by-year detail table shows 529 draws covering the first years before falling back to normal drawdown, and editing the event to uncheck **"Draw from 529 accounts first"** removes the `'529 withdrawals'` bar and lowers the projected retirement portfolio balance.

14. **Given** the Retirement tab with saved life events at mobile width (`390×844`), **then** the collapsible Life Events card, wrapped preset strip, add/edit form, and stacked event rows fit within `390px` with zero horizontal page overflow (`document.documentElement.scrollWidth <= window.innerWidth`), all interactive buttons/toggles/inputs meet `>= 44px` tap-target height, and money values remain legible with `tabular-nums`.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client` (authenticated FastAPI `TestClient` on a fresh temporary SQLite DB) and `db_conn` (`sqlite3.Connection` to that same DB). Do not import `backend.main` at module level.
- Compute `Y = datetime.now(timezone.utc).year`.
- Create accounts via `POST /api/accounts` (`{"name": ..., "type": "investment"|"retirement"|"529", "owner": "Shaka", "tax_treatment": "taxable"|"pretax"|"roth"|"n/a", "currency": "USD"}`) and record balances via `POST /api/networth` (`{"month": f"{Y}-11", "account_id": acct_id, "balance": amount}`).
- For non-USD 529 testing in criterion 6, create a `529` account with `"currency": "EUR"` (default built-in `fx_rates` includes `EUR -> 1.08`, or set an exact rate via `PUT /api/fx-rates/EUR` with `{"rate_to_usd": 1.2}`) and post its native balance snapshot; verify `education_529_total` reflects the USD-converted sum.
- Save retirement plans via `POST /api/retirement` with `"people": [{"name": "Shaka", "birth_year": ..., "retirement_age": ..., "life_expectancy": ...}]` and household assumption fields.
- For criterion 8's demo check, import `from scripts.seed_demo_db import seed` inside the test function and call `seed(client)`.
- For criterion 9, call `client.get("/")` and assert against `resp.text` (HTML, CSS, and inline JS).
- Do not assert exact `KeyError`s; read new keys with `.get(...)` where appropriate so missing features fail on clear assertions rather than setup errors.

## API and data changes

### 1. Database schema & migration (`backend/database.py`)

Add the `retirement_life_events` table and index directly to `SCHEMA` in `backend/database.py`. Because `init_db()` runs `conn.executescript(SCHEMA)` on every startup and every `/api/restore`, `CREATE TABLE IF NOT EXISTS` and `CREATE INDEX IF NOT EXISTS` safely migrate existing live databases and older backups with zero risk to existing tables.

```sql
CREATE TABLE IF NOT EXISTS retirement_life_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    preset TEXT DEFAULT NULL
        CHECK (preset IS NULL OR preset IN (
            'college', 'home_sale', 'inheritance', 'part_time_work', 'pension', 'major_expense'
        )),
    direction TEXT NOT NULL CHECK (direction IN ('inflow', 'outflow')),
    amount REAL NOT NULL CHECK (amount > 0),
    start_year INTEGER NOT NULL,
    end_year INTEGER NOT NULL,
    inflation_adjusted INTEGER NOT NULL DEFAULT 1,
    tax_mode TEXT NOT NULL DEFAULT 'tax_free'
        CHECK (tax_mode IN ('tax_free', 'ordinary_income', 'capital_gains')),
    tax_rate_override_pct REAL DEFAULT NULL,
    use_529_first INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (end_year >= start_year)
);
CREATE INDEX IF NOT EXISTS idx_retirement_life_events_years
    ON retirement_life_events (start_year, end_year);
```

### 2. New Pydantic models & CRUD endpoints (`backend/main.py`)

Allowed constants:
- `LIFE_EVENT_PRESETS = {"college", "home_sale", "inheritance", "part_time_work", "pension", "major_expense"}`
- `LIFE_EVENT_DIRECTIONS = {"inflow", "outflow"}`
- `LIFE_EVENT_TAX_MODES = {"tax_free", "ordinary_income", "capital_gains"}`

Models:
- `RetirementLifeEventIn(BaseModel)`:
  - `name: str`
  - `preset: Optional[Literal["college", "home_sale", "inheritance", "part_time_work", "pension", "major_expense"]] = None`
  - `direction: Literal["inflow", "outflow"]`
  - `amount: float`
  - `start_year: int`
  - `end_year: Optional[int] = None` (defaults to `start_year` when omitted or `None`)
  - `inflation_adjusted: bool = True`
  - `tax_mode: Literal["tax_free", "ordinary_income", "capital_gains"] = "tax_free"`
  - `tax_rate_override_pct: Optional[float] = None`
  - `use_529_first: bool = False`
  - `enabled: bool = True`
  - `notes: str = ""`
- `RetirementLifeEventPatch(BaseModel)`: all fields above as `Optional[...] = None`, inspected via `payload.model_fields_set` so explicit `null` clears nullable fields (`preset`, `tax_rate_override_pct`, or `end_year` which resets to `start_year`).
- `RetirementLifeEventOut(BaseModel)`: `id: int`, `name: str`, `preset: Optional[str]`, `direction: Literal["inflow", "outflow"]`, `amount: float`, `start_year: int`, `end_year: int`, `inflation_adjusted: bool`, `tax_mode: Literal["tax_free", "ordinary_income", "capital_gains"]`, `tax_rate_override_pct: Optional[float]`, `use_529_first: bool`, `enabled: bool`, `notes: str`, `created_at: str`, `updated_at: str`.
- `RetirementProjectionLifeEvent(BaseModel)`:
  - `id: int`
  - `name: str`
  - `preset: Optional[str] = None`
  - `direction: Literal["inflow", "outflow"]`
  - `gross_amount: float` (nominal dollars applied in this year)
  - `net_amount: float` (nominal dollars after event tax; equals `gross_amount - tax` for inflows and `gross_amount` for outflows)
  - `tax: float = 0.0` (nominal tax attributable to this inflow event; `0.0` for outflows and `tax_free`)
  - `withdrawal_529: float = 0.0` (nominal 529 dollars drawn for this outflow event)

Validation (`_validate_life_event`, returning HTTP `422` on any violation):
- `name = name.strip()`: must be `1 <= len(name) <= 80`.
- `notes = (notes or "").strip()`: must be `len(notes) <= 300`.
- `amount`: must be finite (`math.isfinite`), `amount > 0`, and `amount <= 1_000_000_000.0`; stored rounded to 2 decimal places.
- `start_year`: integer in `[1900, 2200]`.
- `end_year`: defaults to `start_year` if `None`; integer in `[start_year, 2200]`.
- `tax_rate_override_pct`: if not `None`, must be finite and `0.0 <= tax_rate_override_pct <= 100.0`; stored rounded to 2 decimal places.
- If `direction == "outflow"`:
  - `tax_mode` must be `"tax_free"`.
  - `tax_rate_override_pct` must be `None`.
- If `direction == "inflow"`:
  - `use_529_first` must be `False`.
  - If `tax_mode == "tax_free"`, `tax_rate_override_pct` must be `None`.

PATCH merge semantics (`PATCH /api/retirement/life-events/{event_id}`):
- Load existing row (`404` if missing).
- Apply only keys in `payload.model_fields_set` (if `"end_year"` is set to `None`, set `end_year = merged_start_year`).
- Auto-reset non-applicable fields when switching modes **unless** the caller explicitly passed a conflicting value in the same PATCH (in which case `_validate_life_event` returns `422`):
  - Switching `direction` to `"outflow"`: if `"tax_mode"` not in `model_fields_set`, reset to `"tax_free"`; if `"tax_rate_override_pct"` not in `model_fields_set`, reset to `None`.
  - Switching `direction` to `"inflow"`: if `"use_529_first"` not in `model_fields_set`, reset to `False`.
  - Switching `tax_mode` to `"tax_free"`: if `"tax_rate_override_pct"` not in `model_fields_set`, reset to `None`.
- Validate merged state with `_validate_life_event`, update `updated_at` (UTC ISO-8601 `YYYY-MM-DDTHH:MM:SSZ`), commit, and return `RetirementLifeEventOut`.

Endpoints (all protected by the global auth middleware — `401` when unauthenticated):
- `GET /api/retirement/life-events` -> `list[RetirementLifeEventOut]` ordered by `start_year ASC, end_year ASC, id ASC`.
- `POST /api/retirement/life-events` -> `200`, `RetirementLifeEventOut`.
- `PATCH /api/retirement/life-events/{event_id}` -> `200`, `RetirementLifeEventOut` (`404` if not found).
- `DELETE /api/retirement/life-events/{event_id}` -> `200`, `{"deleted": True, "id": event_id}` (`404` if not found).

### 3. 529 Education Pool Helper & Projection Engine Changes (`backend/main.py`)

**529 pool loader (`_retirement_529_total(conn)`):**
- Queries all `accounts` with `type = '529'` and their latest `net_worth_snapshots` balance (same subquery pattern as `_retirement_buckets`), converts each non-null balance to USD via `_fx_rate_map(conn)` and `_convert_usd(balance, currency, rates)`, clamps the total at `max(0.0, total)`, and rounds to cents (`_cents`).
- Exposed as `education_529_total: float = 0.0` on both `RetirementAccountsOut` (`GET /api/retirement/accounts`) and `RetirementAssumptionsOut` (`GET/POST /api/retirement`).
- Does **not** alter `current_balance`, `pretax_total`, `roth_total`, `taxable_investable_total`, or `has_linked_accounts`.

**`compute_projection` new optional parameters (defaulting to empty/`0.0` so all existing callers stay backwards-compatible):**
- `life_events: Optional[list[dict]] = None` (already filtered to enabled events when passed from `_prepare_retirement_projection_inputs`, and `compute_projection` also skips any entry with `not ev.get("enabled", True)` defensively).
- `education_529_total: float = 0.0`.

**Row 0 (`year = this_year`):**
- `education_529_balance = round(education_529, 2)` (equals `education_529_total`).
- `life_event_inflow = 0.0`, `life_event_outflow = 0.0`, `withdrawal_529 = 0.0`, `life_events = []`.

**Each projected year `i` (`1..years`, calendar year `yr = this_year + i`, `t = cum_infl[i - 1]`):**
1. Select active enabled events where `ev["start_year"] <= yr <= ev["end_year"]` (ordered by `(start_year, end_year, id)`).
2. For each active event, compute nominal gross amount:
   `gross = float(ev["amount"]) * (t if ev["inflation_adjusted"] else 1.0)`.
3. Accumulate inflows and outflows:
   - Inflows:
     - `life_event_inflow += gross`
     - `tax_mode == "tax_free"`: tax `0.0`.
     - `tax_mode == "ordinary_income"` and `tax_rate_override_pct is None`: add `gross` to `life_event_ordinary_income`.
     - `tax_mode == "ordinary_income"` and `tax_rate_override_pct is not None`: add `gross * (tax_rate_override_pct / 100.0)` to `life_event_flat_tax`.
     - `tax_mode == "capital_gains"`: rate = `(tax_rate_override_pct / 100.0)` if override is not `None` else `cg_tax_rate`; add `gross * rate` to `life_event_cg_tax`.
   - Outflows:
     - `life_event_outflow += gross`
     - If `ev["use_529_first"]`: add `gross` to `life_event_529_eligible`.
4. Base income & taxes:
   - `base_non_event_income = rmd_total + other + taxable_rental + SS_TAXABLE_SHARE * ss`
   - `income = base_non_event_income + life_event_ordinary_income`
   - `prog_event_tax = (federal_tax(income, status, scale) - federal_tax(base_non_event_income, status, scale)) + state * life_event_ordinary_income` (used for per-event attribution on `RetirementProjectionLifeEvent` when `not mc_only`)
   - `taxes = federal_tax(income, status, scale) + state * (rmd_total + other + taxable_rental + life_event_ordinary_income) + life_event_flat_tax + life_event_cg_tax`
   - `cg_tax = life_event_cg_tax`
5. 529 drawdown (before retirement portfolio drawdown, tax-free and penalty-free):
   - `wd_529 = min(education_529, life_event_529_eligible)` if `life_event_529_eligible > 0 and education_529 > 0` else `0.0`
   - `education_529 -= wd_529`
   - When `not mc_only`, attribute `wd_529` sequentially across active `use_529_first` outflow events in `(start_year, end_year, id)` order.
6. Start-of-year cash gap and portfolio routing:
   - `gap = need + life_event_outflow - wd_529 + taxes - ss - other - rental - rmd_total - life_event_inflow`
   - `taxes += rsu_tax` (unchanged; RSU sell-to-cover tax was already withheld from `rsu_vest`)
   - If `gap < 0`: surplus `-gap` is added directly to `taxable` and `basis` (`taxable += -gap; basis += -gap; gap = 0.0`). Thus inflow events cover same-year cash needs/taxes first and route all net surplus into Taxable with full cost basis.
   - If `gap > 0`: draw through the existing retirement drawdown sequence (`draw_taxable`, then `draw_pretax`/`draw_roth` per `withdrawal_order`), leaving any uncovered balance as `shortfall`.
7. Roth conversions run unchanged using the updated `income` (so progressive `ordinary_income` life events reduce `bracket_room` accurately).
8. Year-end growth: compound `pretax`, `roth`, `taxable`, `pending_rsus`, and `education_529 *= growth`.
9. Flow totals (preserving Spec 023 invariants):
   - `total_spendable_income = ss + other + rental + rmd_total + (rsu_vest - rsu_tax) + life_event_inflow + wd_529 + wd_taxable + wd_pretax + wd_roth`
   - `total_outflow = need + life_event_outflow + taxes + penalties`
   - `total_spendable_income_real = total_spendable_income / t`
   - `total_outflow_real = total_outflow / t`
10. Populate new `RetirementProjectionYear` fields:
   - `life_event_inflow: float = 0.0`
   - `life_event_outflow: float = 0.0`
   - `withdrawal_529: float = 0.0`
   - `education_529_balance: float = 0.0`
   - `life_events: list[RetirementProjectionLifeEvent] = []`

**Monte Carlo caching (`_run_monte_carlo_cached`):**
- Reconstruct `life_events` from `frozen_kwargs` (`elif k == "life_events" and v is not None: kwargs[k] = [dict(ev) for ev in v]`) so cache keys reflect every change to enabled events and `education_529_total`.
- `mc_only=True` executes the exact same numeric math as `mc_only=False` (skipping only `RetirementProjectionLifeEvent` dict assembly) so `test_mc_only_projection_matches_full_projection_exactly` holds to the cent.

**Automatic propagation across endpoints:**
- `_prepare_retirement_projection_inputs` loads all saved life events (`_load_life_events(conn)`) and `education_529_total = _retirement_529_total(conn)`, placing `life_events=[e for e in all_events if e["enabled"]]` and `education_529_total=education_529_total` into `projection_kwargs`.
- Because `_build_retirement_out`, `GET /api/retirement/scenarios`, `GET /api/retirement/stress-tests`, `GET /api/home`, and `GET /api/report/plan` all share `_prepare_retirement_projection_inputs`, every one reflects enabled life events and 529 balances automatically.
- `RetirementAssumptionsOut` adds `life_events: list[RetirementLifeEventOut] = []` (all saved events, enabled and disabled) and `education_529_total: float = 0.0`.
- `GET /api/report/plan` adds `"life_events": ret_data["life_events"]` and `"education_529_total": ret_data["education_529_total"]` under `report["retirement"]`.

## UI changes

All changes live in `frontend/index.html` on the **Retirement** tab (`#tab-retirement`), adhering to `#21` (read-first layout, `formatWholeMoney` / `formatExactMoney` / `formatCompactMoney`, ASCII `-` before `$`, `tabular-nums`) and `#8` (`< 640px` mobile stacking and `>= 44px` tap targets).

### 1. Collapsible Life Events Card (`#ret-life-events-card`)

Placed directly after the `🏖️ Retirement Plan` assumptions card (`#retirement-form`) and directly before `#ret-compare-card` / `📈 Projection` (`#retirement-line-chart`):

- Wrapped in `<details id="ret-life-events-details" class="ret-le-details" open>` with `<summary id="ret-le-summary" class="ret-le-summary">` showing:
  - Heading `🎯 Life Events`
  - Count pill `#ret-le-count-badge` (e.g. `2 active`, `2 active · 1 disabled`, or `No events`)
  - 529 pool pill `#ret-le-529-badge` (hidden when `education_529_total <= 0`, otherwise `529 pool: $80,000` via `formatWholeMoney`, `tabular-nums`).
- **Quick-fill presets bar (`#ret-le-presets`)** + **`+ Add Life Event` (`#ret-le-add-btn`)**:
  Six buttons (`data-preset`):
  - `college`: **College** — `outflow`, `$40,000/yr`, multi-year `Y + 4`–`Y + 7`, today's $, `tax_free`, `use_529_first: true`
  - `home_sale`: **Home Sale** — `inflow`, `$400,000`, one-time `Y + 5`, today's $, `capital_gains`, `tax_rate_override_pct: null`
  - `inheritance`: **Inheritance** — `inflow`, `$200,000`, one-time `Y + 10`, today's $, `tax_free`
  - `part_time_work`: **Part-Time Work** — `inflow`, `$30,000/yr`, multi-year `first_retirement_year + 1` to `+ 3` (fallback `Y + 5`–`Y + 7`), today's $, `ordinary_income`
  - `pension`: **Pension** — `inflow`, `$24,000/yr`, multi-year primary person's age-65 year (fallback `Y + 10`) to `plan_end_year` (fallback `Y + 30`), **Fixed nominal** (`inflation_adjusted: false`), `ordinary_income`
  - `major_expense`: **Major Expense** — `outflow`, `$50,000`, one-time `Y + 3`, today's $, `tax_free`, `use_529_first: false`
- **Inline Add/Edit Editor (`#ret-le-editor`, `hidden` when closed)** containing `#ret-le-form`:
  - `#ret-le-name` (text), `#ret-le-direction` (`outflow` / `inflow`), `#ret-le-amount` (number, label switches between `Amount ($)` and `Annual amount ($/yr)`).
  - `#ret-le-shape` (`one_time` / `multi_year`), `#ret-le-start-year`, `#ret-le-end-year` (shown only when `multi_year`).
  - `#ret-le-fixed-nominal` checkbox labeled **"Fixed nominal (no inflation)"** (unchecked = today's dollars; checked = `inflation_adjusted: false`).
  - `#ret-le-tax-wrap` (visible only for `inflow`): `#ret-le-tax-mode` (`tax_free`, `ordinary_income`, `capital_gains`) and `#ret-le-tax-override` (visible when `tax_mode !== 'tax_free'`, optional custom rate % with hint noting home-sale exclusion / plan default).
  - `#ret-le-529-wrap` (visible only for `outflow`): `#ret-le-use-529` checkbox labeled **"Draw from 529 accounts first"** with live `#ret-le-529-hint` showing the current 529 balance.
  - `#ret-le-notes` (optional text), inline `#ret-le-form-error` (`role="alert"`), `#ret-le-save-btn`, and `#ret-le-cancel-btn`.
- **Inline Delete Confirmation Bar (`#ret-le-confirm-bar`, `hidden` by default)**: mirrors `#ret-scen-confirm-bar` (no `window.confirm()`).
- **Saved Events List (`#ret-le-list`) & Empty State (`#ret-le-empty`)**:
  - Each `.ret-le-item` row displays an **Enable / Disable** toggle checkbox (`class="ret-le-toggle"`), event name, preset/timing/status pills (`Past` / `After plan` when outside `Y + 1..plan_end_year`), signed amount formatted via `formatWholeMoney` (`+$400,000`, `-$40,000/yr`, ASCII `-` before `$`, `tabular-nums`), basis & tax/529 chips (`Today's $` or `Fixed nominal`, tax mode + optional custom %, `529 first`), and `Edit` / `Delete` buttons.
  - Disabled events render dimmed (`.is-disabled`) and stay in place for instant toggling.
  - Every create, edit, toggle, and delete persists via `/api/retirement/life-events` and immediately calls `refreshRetirementAfterLifeEventChange()` to reload `GET /api/retirement`, re-render headline KPIs, warnings, Projection chart + markers, Lifetime Income & Taxes chart, Year-by-year table, conversion/pattern comparisons, Scenario Comparison, and Stress Tests.

### 2. Retirement Accounts Card, Projection Chart Markers, Lifetime Income & Taxes Chart, Year-by-Year Table, and Plan Report

- **Retirement Accounts card (`renderRetirementAccounts`)**: when `accountsData.education_529_total > 0`, show a muted summary line beneath Taxable investable assets displaying the 529 education savings total (`formatWholeMoney`) and noting it is available tax-free for 529-eligible life events and tracked separately from the retirement portfolio.
- **Projection chart (`renderRetirementProjection` / `retMarkersPlugin`)**:
  - Build markers from `data.projection` rows `i >= 1` (never directly from raw `data.life_events`), so disabled, past (`<= Y`), and post-plan (`> plan_end_year`) events never appear.
  - For each distinct active event ID across `projection.slice(1)`, place one dashed vertical marker at its **first active projected row `i`**:
    - Display amount = `(ev.direction === 'inflow' ? ev.net_amount : -ev.gross_amount) * flowScale(i)` where `flowScale(i) = nominal ? 1 : 1 / Math.pow(infl, Math.max(0, i - 1))`.
    - Compact signed label via `formatCompactMoney(displayAmt, 'USD', { showPlus: true })`.
    - One-time (`start_year === end_year`): `${shortName} ${signedCompact}` (truncating names over 20 chars with `…`).
    - Multi-year (`end_year > start_year`): `${shortName} ${signedCompact}/yr (${activeYears}y)`.
    - Distinct colors: `#ffd60a` for inflows, `#ff9f0a` for outflows.
  - When at least one life-event marker is drawn, append `" Life event markers show after-tax inflows (+) and outflows (-)."` to `#ret-chart-note`.
- **Lifetime Income & Taxes chart (`renderRetirementIncomeTaxChart`)**:
  - Conditionally include `'Life event inflows'` bar (`#ffd60a` when no rental collision, or `#ff9f0a`/`#30d158` — specifically `#30d158` emerald for `'Life event inflows'` and `#5e5ce6` indigo for `'529 withdrawals'`, distinct from Social Security `#64d2ff`, Net rental `#ffd60a`, Other/RSUs `#1abc9c`, RMDs `#9b59b6`, Taxable `#3498db`, Pre-tax `#f39c12`, Roth `#2ecc71`) whenever `allRows` has any non-zero `life_event_inflow` or `withdrawal_529`.
  - In the tooltip, show `Life event inflows` and `529 withdrawals` under sources when `>= 0.5`, and `Life event outflows` under `Total outflow` when `>= 0.5`.
- **Year-by-year detail table (`renderRetirementYearTable`)**:
  - Append concise color-coded life-event summaries from `p.life_events` to the Notes cell (e.g., `Home Sale +$320K`, `College -$40K (529: $30K)`), leaving `p.flags` reserved for warnings/RSUs/guardrails.
- **Printable Plan Report (`renderPlanReport`)**:
  - When `report.retirement.life_events` has enabled entries, render a compact **Life Events** summary table (Name, Years, Amount, Basis, Tax / Routing) formatted with `formatWholeMoney` and `tabular-nums`.

## Planner's choices the owner can change

1. **529 balance kept as a dedicated side-pool (`education_529_total` / `education_529_balance`) instead of merged into `balance`.** The alternative—folding 529 balances into the general retirement portfolio total—would overstate spendable retirement wealth when 529 funds exceed college expenses and would shift existing retirement balances for households with 529 accounts even without life events.
2. **Inflows cover same-year cash needs before routing surplus to Taxable.** The alternative—depositing inflows into Taxable first and immediately withdrawing from Taxable to pay living expenses—would trigger spurious capital gains tax on existing brokerage appreciation when spending a pension or part-time paycheck.
3. **One chart marker per multi-year event at its first active projected year (with `/yr (Ny)`).** The alternative—drawing a vertical dashed line for every year of a 10–25 year pension or college range—would crowd the Projection chart into overlapping vertical stripes.
4. **Inflow markers show after-tax net amounts (`net_amount`).** This matches how RSU markers (`#1`) show `rsu_vest_after_tax` and matches the visible step in the stacked Taxable band. The alternative is showing gross amounts before tax.
5. **Life events apply in both accumulation (pre-retirement) and drawdown years starting `Y + 1`.** This allows modeling pre-retirement college tuition, home sales, or inheritances; the alternative (drawdown years only) would silently ignore pre-retirement events.
6. **Life-event outflows are excluded from the spending smile and guardrail cut.** College tuition and major one-time expenses do not shrink automatically with retirement-age spending curves or portfolio guardrails; the alternative would apply `smile * cut` to them.
7. **Demo seed (`scripts/seed_demo_db.py`) is left untouched.** Adding sample events or a 529 account to the seed would alter baseline numbers checked by existing acceptance tests for specs `#1`, `#2`, `#5`, `#20`, `#23`, `#25`, and `#30`.

## Risks for the reviewer

- **Start-of-year inflation exponent (`i - 1` vs `i`).** `compute_projection` scales every start-of-year flow by `t = cum_infl[i - 1]`. Both the backend inflation-adjusted life-event calculation AND the frontend chart-marker `flowScale(i)` must use `i - 1` (not `i`); otherwise a `$50,000` today's-dollar event in `Y + 5` will display as `$48.8K` instead of `$50K` and break Spec 023's `total_outflow_real == total_outflow / t` identity.
- **Double taxation on custom `ordinary_income` override.** When `tax_mode == "ordinary_income"` and `tax_rate_override_pct` is set, the flat override tax must replace progressive federal + state tax for that event—do not also add its gross amount to `income`, or it will be taxed twice and distort `bracket_room` for Roth conversions.
- **Average-cost basis update on Taxable surplus.** Net inflow surplus routed to Taxable must increase BOTH `taxable` and `basis` by `-gap` (and `tax_free` inflows by 100% of gross, taxed inflows by `gross - event_tax`), preventing double taxation when those funds are later withdrawn.
- **529 pool leakage or wrong growth timing.** Verify `education_529` is never drawn for general living spending, healthcare, conversion taxes, or outflows with `use_529_first == False`, and compounds at `growth = g ** 12` at year-end (after start-of-year draws, matching all other buckets) in BOTH deterministic and `mc_only=True` paths.
- **Monte Carlo cache invalidation & `mc_only` parity.** `_run_monte_carlo_cached` must reconstruct `life_events` from `frozen_kwargs` (list of dicts) and include `education_529_total` in `projection_kwargs`; otherwise toggling or editing a life event could serve stale Monte Carlo odds or crash unfreezing tuples.
- **Do not push life-event text into `row.flags`.** `renderRetirementYearTable` styles unrecognized `flags` entries in red (`var(--bad)`); keep life-event details in the dedicated `row.life_events` list.
- **Money formatting & negative signs (`#21`).** Outflow rows and chart markers must format negatives via `formatWholeMoney(-amount, 'USD')` and `formatCompactMoney(-amount, 'USD', { showPlus: true })` so the ASCII minus sign precedes `$` (`-$40,000`, `-$40K`), never `$-40,000`.
- **Year boundaries and past/post-plan events.** Row `0` (`Y`) must always keep all flows at `0.0`. Events with `end_year <= Y` or `start_year > plan_end_year` must remain editable in the list without generating phantom flows or chart markers.
- **Live database migration safety.** `retirement_life_events` is added via `CREATE TABLE IF NOT EXISTS` in `SCHEMA`; verify `init_db()` is idempotent on existing databases and restored backups without touching any existing table.
