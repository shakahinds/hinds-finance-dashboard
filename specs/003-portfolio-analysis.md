# 003: Portfolio analysis: asset allocation, fees, concentration, and asset location

Issue: #3 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

Give the household an offline-first **Portfolio Analysis** dashboard inside the
existing **Investments** tab so they can see their true asset allocation (with
optional target mix vs. actual drift), weighted fund expense ratio and 10-year
projected fee drag, single-stock concentration warnings (including an optional
toggle for unvested employer RSUs), and an **Asset Location matrix** across
Taxable, Tax-Deferred, and Roth tax buckets—backed by editable per-holding
`asset_class` and `expense_ratio` metadata and a built-in offline lookup
dictionary for common ETFs and index funds.

## Non-goals

- Do **not** add live market data, live ticker price feeds, brokerage syncing, or
  remote fund-expense lookups; the lookup dictionary is 100% built-in and
  offline.
- Do **not** add a new top-level navigation tab; Portfolio Analysis lives
  inside `<section id="tab-investments">` alongside Investment Accounts,
  Holdings, and Equity Compensation.
- Do **not** move bulk brokerage file imports (`#import-holdings-card`,
  `#holdings-import-form`) or real estate entry (`#realestate-form`) back onto
  `#tab-investments`; bulk data ingestion remains in **Data & Settings**
  (`#tab-backup`) per `#21`.
- Do **not** build multi-class look-through decomposition for balanced or
  target-date funds (each holding has one `asset_class` value), tax-loss
  harvesting recommendations, trade-order rebalancing generators, or per-lot
  cost-basis tracking (`#6` / Phase 4).
- Do **not** include unvested employer RSUs in Net Worth, Asset Allocation,
  Fund Fees, or Asset Location; unvested RSUs are evaluated solely inside the
  Single-Stock Concentration card when the user turns on the **Include unvested
  RSUs** toggle.
- Do **not** modify `_REQUIRED_RESTORE_SCHEMA` in `backend/main.py`, so
  backups created before this feature still restore cleanly and migrate
  forward via `init_db(seed_users=False)`.
- Do **not** change existing accounts, transactions, budgets, net worth
  snapshots, retirement assumptions, or equity grants in
  `scripts/seed_demo_db.py`; only add demo holdings on the three existing
  investment/retirement accounts (`Alex 401(k)`, `Sam Roth IRA`, `Joint
  Brokerage`) and default demo targets.

### Overlap with other merged features

| Feature | Integration requirement in this spec |
|---|---|
| #1 RSU vesting markers & `equity_grants` | Unvested RSU values for the concentration toggle reuse `_grant_split_values` and FX conversion to USD (`_convert_usd`) from `backend/main.py`, preserving `GET /api/equity-grants` and `GET /api/networth` unchanged. |
| #7 Multi-currency accounts | All Portfolio Analysis totals (allocation, fees, concentration, asset location) normalize every holding and unvested RSU to USD via `_fx_rate_map` and `_convert_usd`. Per-holding price and value cells in `#holdings-tbody` keep `formatDualNativePrimary`. |
| #8 Mobile-friendly layout | Preserve `#inv-accounts-table` with `class="mobile-cards-table"`, all 8 desktop `.tab-btn` buttons, and all 4 `.mobile-sheet-item` buttons. Wrap new wide tables (Allocation breakdown, Asset Location matrix, Holdings) in `.table-scroll` / `.mobile-scroll-wrap`, stack the donut chart above the breakdown table below `768px`, and maintain zero horizontal page overflow at `393 × 852`. |
| #21 Reading layout & money formatting | Keep `#tab-investments` read-first: no `#holdings-import-form` or `#realestate-form` inside `#tab-investments`; preserve `#inv-accounts-table`, `#holdings-card`, `#holdings-table-wrap`, and `#equity-comp-card`. Inline editing of `asset_class` and `expense_ratio` stays on `#holdings-tbody` rows; manual single-holding entry uses a compact `+ Add Holding` modal (`#add-holding-modal`), and target mix editing uses a collapsible editor (`#portfolio-targets-editor`). Use `formatWholeMoney` for KPI/summary/allocation/matrix/concentration dollar values, `formatExactMoney` / `formatDualNativePrimary` for per-holding price/value/fee rows, ASCII `-` before `$` and `%`, `.tabular-nums` on every numeric value, and zero `` `$${...toLocaleString(...)}` `` or `` `$${...toFixed(2)}` `` templates. |
| #30 Backup, restore & printable plan report | Leave `_REQUIRED_RESTORE_SCHEMA` untouched so pre-003 `.db` backups restore and auto-migrate via `init_db(seed_users=False)`. Keep `@media print` scoped to `#plan-report-card`. |

## Acceptance criteria

Terms used below:

- `_cents(v)` rounds `v` to two decimal places with `+ 0.0` so `-0.0` never
  appears.
- **Canonical explicit asset classes** (in display order):
  `us_stocks` ("US Stocks"), `intl_stocks` ("International Stocks"),
  `bonds` ("Bonds"), `cash` ("Cash & Money Market"), `real_estate` ("Real
  Estate / REITs"), `single_stock` ("Single Stock"), `other` ("Other").
  Holdings with `asset_class IS NULL` aggregate under `unclassified`
  ("Unclassified") in analysis responses.
- **Expense ratio unit**: percentage points (`0.03` means `0.03%` = 3 basis
  points = `0.0003` decimal; `0.20` means `0.20%`). Valid range: `0.0 <=
  expense_ratio <= 10.0` (finite).
- **Latest holding snapshot per account**: Portfolio Analysis reads only each
  account's rows at `MAX(as_of_date)` for that `account_id`, ignoring older
  historical `as_of_date` rows for the same account and ignoring rows whose
  effective USD value is `<= 0`.
- **Effective holding USD value**: native value is `value` if not `NULL`,
  otherwise `round(shares * price, 2)` if both `shares` and `price` are not
  `NULL`, otherwise `0.0`; then converted to USD with `_convert_usd(native,
  account.currency, rates)`.

### API contract (stage 3 tests via FastAPI `client`)

1. **Given** a freshly initialized database (and re-running `init_db()` a
   second time to verify idempotency), **when** an authenticated client inspects
   the schema and queries `GET /api/holdings/lookup`, **then**:
   - `holdings` contains columns `asset_class` and `expense_ratio`, and
     `portfolio_target_allocation` exists without error on repeated
     `init_db()`;
   - `GET /api/holdings/lookup?symbol=voo` (case-insensitive) returns `200`
     with `{"symbol": "VOO", "found": true, "name": "Vanguard S&P 500 ETF",
     "asset_class": "us_stocks", "expense_ratio": 0.03}`;
   - `GET /api/holdings/lookup?symbol=VTI`, `VXUS`, `BND`, `QQQ`, and `SCHD`
     each return `200` with `found: true` and their documented default
     `asset_class` and `expense_ratio`;
   - `GET /api/holdings/lookup?symbol=ZZZZZ` returns `200` with `found: false`,
     `name: null`, `asset_class: null`, `expense_ratio: null`;
   - `GET /api/holdings/lookup` (no `symbol` parameter) returns `200` with
     `funds` sorted ascending by `symbol` containing at least 50 built-in
     offline entries;
   - when the session cookie is cleared, `GET /api/holdings/lookup`,
     `POST /api/holdings`, `PATCH /api/holdings/1`, `DELETE /api/holdings/1`,
     `GET /api/portfolio/analysis`, and `PUT /api/portfolio/targets` each
     return `401`.
2. **Given** an authenticated client with an investment account, **when**
   holdings are created via `POST /api/holdings`, imported via
   `POST /api/import/holdings`, edited via `PATCH /api/holdings/{id}`, and
   deleted via `DELETE /api/holdings/{id}`, **then**:
   - `POST /api/holdings` with `{"account_id": acct_id, "symbol": "voo",
     "shares": 10, "price": 500.0}` returns `200`, normalizes `symbol` to
     `"VOO"`, computes `value: 5000.0`, auto-fills `asset_class: "us_stocks"`,
     `expense_ratio: 0.03`, and `description: "Vanguard S&P 500 ETF"`;
   - `POST /api/holdings` for `"VOO"` with explicit `expense_ratio: 0.05` and
     explicit `asset_class: null` preserves `expense_ratio: 0.05` and
     `asset_class: null` instead of overwriting them with lookup defaults;
   - `POST /api/import/holdings` with a CSV containing `VTI`, `BND`, and an
     unknown ticker `ACME` auto-fills `asset_class` and `expense_ratio` for
     `VTI` (`us_stocks`, `0.03`) and `BND` (`bonds`, `0.03`), and leaves
     `ACME` with `asset_class: null` and `expense_ratio: null`;
   - `GET /api/holdings` works both with `?account_id=<id>` (returning only
     that account's holdings) and without `account_id` (returning all holdings
     across accounts), with every item carrying `asset_class` and
     `expense_ratio`;
   - `PATCH /api/holdings/{id}` with `{"asset_class": "single_stock"}` updates
     only `asset_class` without clobbering `expense_ratio`; a subsequent
     `PATCH` with `{"expense_ratio": 0.0}` sets `expense_ratio: 0.0`; a
     subsequent `PATCH` with `{"asset_class": null}` clears `asset_class` to
     `null`;
   - invalid `asset_class` (e.g., `"crypto"` or `"unclassified"`), negative
     `expense_ratio` (`-0.01`), `expense_ratio > 10.0`, or non-finite values
     return `422`; unknown `holding_id` on `PATCH` or `DELETE` returns `404`;
   - `DELETE /api/holdings/{id}` returns `200` with `{"deleted": true, "id":
     id}` and removes the row from subsequent `GET /api/holdings`.
3. **Given** an empty database, **when** `GET /api/portfolio/analysis` is
   called, **then** it returns `200` with `total_holdings_value_usd: 0.0`,
   `holdings_count: 0`, `accounts_with_holdings: 0`,
   `accounts_without_holdings: []`, `has_targets: false`, `allocation: []`,
   `fees` having `weighted_expense_ratio_pct: null`, `annual_fee_cost_usd:
   0.0`, `fee_drag_10yr_usd: 0.0`, `rated_value_usd: 0.0`, `unrated_value_usd:
   0.0`, `rated_holdings_count: 0`, `unrated_holdings_count: 0`,
   `coverage_pct: 0.0`, `assumed_return_pct: 7.0`, `holdings: []`,
   `concentration` having `include_unvested_rsu: false`, `denominator_usd:
   0.0`, `unvested_rsu_value_usd: 0.0`, `alerts_count: 0`, `warning_count: 0`,
   `high_alert_count: 0`, `positions: []`, and `asset_location` having
   `rows: []` and all `bucket_totals` equal to `0.0`.
   **When** Account A has holdings imported on `2026-01-31` (`VOO` = `$50,000`)
   and re-imported on `2026-02-28` (`VOO` = `$60,000`, plus a closed row
   `OLD` with `value = 0`), while Account B has holdings only on `2026-01-15`
   (`BND` = `$40,000`), **then** `GET /api/portfolio/analysis` uses only
   `2026-02-28` for Account A and `2026-01-15` for Account B, returning
   `total_holdings_value_usd: 100000.0`, `holdings_count: 2`, and
   `accounts_with_holdings: 2`.
4. **Given** a USD brokerage account holding `VTI` (`$60,000`, `us_stocks`)
   and `MYSTERY` (`$20,000`, `asset_class: null`), a EUR investment account
   (`fx_rates` `EUR = 1.10`) holding `VWCE` (`€10,000` native → `$11,000`
   USD, `intl_stocks`), and a `529` account with no holdings rows, **when**
   `GET /api/portfolio/analysis` is called, **then**:
   - `total_holdings_value_usd` is `91000.0`;
   - `allocation` contains `us_stocks` (`$60,000.0`, `65.93%`), `intl_stocks`
     (`$11,000.0`, `12.09%`), and `unclassified` (`$20,000.0`, `21.98%`) in
     canonical order;
   - `accounts_without_holdings` lists the `529` account's name and omits the
     two accounts that have holdings (and omits non-investment accounts such
     as `checking` or `loan`).
5. **Given** holdings totaling `$100,000` (`us_stocks`: `$70,000`, `bonds`:
   `$20,000`, `unclassified`: `$10,000`), **when** `PUT /api/portfolio/targets`
   is called with `{"targets": {"us_stocks": 60, "intl_stocks": 20, "bonds":
   20}}`, **then**:
   - `PUT` returns `200` with `has_targets: true` and `targets == {"us_stocks":
     60.0, "intl_stocks": 20.0, "bonds": 20.0}`;
   - `GET /api/portfolio/analysis` returns `has_targets: true` and `allocation`
     entries for all four classes:
     - `us_stocks`: `actual_pct: 70.0`, `target_pct: 60.0`, `drift_pct: 10.0`,
       `drift_usd: 10000.0`;
     - `intl_stocks`: `actual_value_usd: 0.0`, `actual_pct: 0.0`,
       `target_pct: 20.0`, `drift_pct: -20.0`, `drift_usd: -20000.0`;
     - `bonds`: `actual_pct: 20.0`, `target_pct: 20.0`, `drift_pct: 0.0`,
       `drift_usd: 0.0`;
     - `unclassified`: `actual_pct: 10.0`, `target_pct: 0.0`,
       `drift_pct: 10.0`, `drift_usd: 10000.0`;
   - `PUT /api/portfolio/targets` returns `422` (without altering saved
     targets) when targets sum to `95` or `105`, include `"unclassified"` or
     an unknown asset class, include a negative or `> 100` value, or include
     non-finite numbers;
   - `PUT /api/portfolio/targets` with `{"targets": {}}` returns `200` with
     `has_targets: false`, `targets: {}`, and subsequent
     `GET /api/portfolio/analysis` reports `has_targets: false` with
     `target_pct: null`, `drift_pct: null`, `drift_usd: null`.
6. **Given** holdings totaling `$1,000,000` across:
   - `VTI`: `$500,000` (`expense_ratio: 0.03`),
   - `ACTIVE`: `$300,000` (`expense_ratio: 0.75`),
   - `AAPL`: `$100,000` (`asset_class: "single_stock"`, `expense_ratio: 0.0`),
   - `UNRATED`: `$100,000` (`expense_ratio: null`),
   and a saved `retirement_assumptions` row with `annual_return_pct = 6.0`,
   **when** `GET /api/portfolio/analysis` is called, **then** `fees` reports:
   - `rated_value_usd: 900000.0`, `unrated_value_usd: 100000.0`,
     `rated_holdings_count: 3`, `unrated_holdings_count: 1`,
     `coverage_pct: 90.0`;
   - `annual_fee_cost_usd: 2400.0` (`$150 + $2,250 + $0`);
   - `weighted_expense_ratio_pct: 0.2667` (`round(2400 / 900000 * 100, 4)`);
   - `assumed_return_pct: 6.0`;
   - `fee_drag_10yr_usd` equal to
     `_cents(900000.0 * (1.06**10 - (1.06 - 2400.0 / 900000.0)**10))`
     (`$40,224.20`, within `$0.01`);
   - `fees.holdings` contains the 3 rated holdings sorted by `annual_fee_usd`
     descending (`ACTIVE` `$2,250.0`, `VTI` `$150.0`, `AAPL` `$0.0`).
   When no `retirement_assumptions` row exists, `assumed_return_pct` defaults
   to `7.0`.
7. **Given** holdings totaling `$100,000`:
   - `VOO` (`us_stocks`, `$40,000` = `40%` — diversified ETF, must **never**
     appear in single-stock concentration),
   - `OKCO` (`single_stock`, `$10,000` = exact `10.0%`),
   - `WARNCO` (`single_stock`, `$12,000` in Brokerage + `$8,000` in Roth IRA =
     `$20,000` = exact `20.0%` combined across two accounts),
   - `HIGHCO` (`single_stock`, `$30,000` = `30.0%`),
   **when** `GET /api/portfolio/analysis` is called, **then**:
   - `VOO` is absent from `concentration.positions`;
   - `WARNCO` is aggregated into a single entry with `value_usd: 20000.0`,
     `pct_of_portfolio: 20.0`, `severity: "warning"`, and both account names
     in `account_names`;
   - `OKCO` at exact `10.0%` has `severity: "ok"` (not `"warning"`);
   - `HIGHCO` at `30.0%` has `severity: "high"`;
   - a boundary test at `$10,001 / $100,000` (`10.001%`) yields
     `severity: "warning"` and `$20,001 / $100,000` (`20.001%`) yields
     `severity: "high"`;
   - `alerts_count` equals `warning_count + high_alert_count`.
8. **Given** a household with `$100,000` in `VOO` (`us_stocks`) plus an
   `equity_grants` row on `Alex RSU Plan` (USD) with `$30,000` unvested value
   (and optionally a second foreign-currency grant in `HKD` converted via
   `fx_rates`), **when**:
   - `GET /api/portfolio/analysis` (default `include_unvested_rsu=false`) is
     called, **then** `concentration.include_unvested_rsu` is `false`,
     `concentration.denominator_usd` is `100000.0`,
     `concentration.unvested_rsu_value_usd` is `30000.0`,
     `concentration.positions` is `[]`, and `alerts_count` is `0`;
   - `GET /api/portfolio/analysis?include_unvested_rsu=true` is called,
     **then** `concentration.include_unvested_rsu` is `true`,
     `concentration.denominator_usd` is `130000.0`, `concentration.positions`
     contains the unvested RSU position (`value_usd: 30000.0`,
     `pct_of_portfolio: 23.08`, `severity: "high"`, `source: "unvested_rsu"`),
     and `allocation`, `fees`, and `asset_location` remain strictly unchanged
     (still summing to `$100,000.0`);
   - if `Alex RSU Plan` itself also holds a single `single_stock` holding
     `ACME` (`$10,000`), calling with `include_unvested_rsu=true` merges the
     `$30,000` unvested RSU into `ACME` (`value_usd: 40000.0`,
     `source: "holdings_and_rsu"`).
9. **Given** holdings across:
   - a `taxable` brokerage account (`VTI` `$100,000`, `BND` `$20,000`),
   - a `pretax` 401(k) account with `retirement_contribution_sources` splitting
     its latest-month balance 75% `pretax` / 25% `roth` (`VTI` `$80,000`,
     `BND` `$40,000`),
   - a `roth` IRA (`VXUS` `$50,000`),
   - a `529` account with `tax_treatment: null` (`VOO` `$10,000`),
   **when** `GET /api/portfolio/analysis` is called, **then**
   `asset_location` reports:
   - `us_stocks` row: `taxable_usd: 100000.0`, `tax_deferred_usd: 60000.0`,
     `roth_usd: 30000.0` (`$20,000` from 401(k) Roth source + `$10,000` from
     `529`), `total_usd: 190000.0`;
   - `intl_stocks` row: `taxable_usd: 0.0`, `tax_deferred_usd: 0.0`,
     `roth_usd: 50000.0`, `total_usd: 50000.0`;
   - `bonds` row: `taxable_usd: 20000.0`, `tax_deferred_usd: 30000.0`,
     `roth_usd: 10000.0`, `total_usd: 60000.0`;
   - `bucket_totals`: `taxable_usd: 120000.0` (`40.0%`),
     `tax_deferred_usd: 90000.0` (`30.0%`), `roth_usd: 90000.0` (`30.0%`),
     `total_usd: 300000.0`.
10. **Given** (a) a pre-003 SQLite backup database lacking
    `holdings.asset_class`, `holdings.expense_ratio`, and
    `portfolio_target_allocation` (containing one `VOO` holding row), and (b)
    a freshly seeded demo database from `scripts/seed_demo_db.py`:
    - **when** the pre-003 backup is restored via `POST /api/restore`, **then**
      restore succeeds (`200`), `init_db(seed_users=False)` migrates `holdings`
      and backfills `VOO` to `asset_class: "us_stocks"` / `expense_ratio:
      0.03`, and `GET /api/portfolio/analysis` returns `200`;
    - **when** `seed(client)` runs on a fresh DB and
      `GET /api/portfolio/analysis` is called, **then**
      `total_holdings_value_usd == 1297650.0`, `accounts_with_holdings == 3`,
      `has_targets` is `true`, `fees.weighted_expense_ratio_pct` is non-null
      and positive, `concentration.warning_count >= 1` (`ACME` > 10%), all
      three `asset_location.bucket_totals` (`taxable_usd`, `tax_deferred_usd`,
      `roth_usd`) are positive, and existing demo figures (`GET /api/networth`
      `net_worth == 1853850.0`, `unvested_equity_value == 70000.0`) remain
      unchanged.

### Document, stylesheet & script contract (stage 3 tests via `GET /`)

11. **Given** `GET /` returns `200` HTML, **when** `#tab-investments` is
    inspected, **then**:
    - `#tab-investments` contains `#portfolio-analysis-section` with:
      - `#portfolio-allocation-card` containing `<canvas
        id="portfolio-allocation-chart">`, `#portfolio-allocation-table`,
        `#portfolio-edit-targets-btn`, and `#portfolio-targets-editor`;
      - `#portfolio-fees-card` containing `#portfolio-weighted-er`,
        `#portfolio-annual-fee`, and `#portfolio-fee-drag-10yr`;
      - `#portfolio-concentration-card` containing `<input type="checkbox"
        id="portfolio-include-rsu">` and `#portfolio-concentration-list`;
      - `#portfolio-location-card` containing `#portfolio-location-table`
        wrapped in `.table-scroll` or `.mobile-scroll-wrap`;
    - `#inv-accounts-table` (with `class="mobile-cards-table"`),
      `#holdings-card`, `#holdings-table-wrap`, and `#equity-comp-card` remain
      preserved inside `#tab-investments`, while `#holdings-import-form` and
      `#realestate-form` remain absent from `#tab-investments`;
    - `#holdings-card` exposes `#add-holding-btn` and `#holdings-table-wrap`
      includes `Asset Class` and `Expense Ratio` table headers;
      `#add-holding-modal` exists with symbol, value/shares/price,
      `asset_class`, and `expense_ratio` inputs;
    - zero external `<script>` or `<link>` CDN URLs are introduced.
12. **Given** `GET /` returns `200` HTML, **when** the inline `<script>` and
    `<style>` are inspected, **then**:
    - `<script>` defines `loadPortfolioAnalysis`, `savePortfolioTargets`,
      `updateHoldingMetadata`, `openAddHoldingModal`, `submitAddHolding`, and
      `lookupHoldingSymbol`, calling `/api/portfolio/analysis`,
      `/api/portfolio/targets`, `/api/holdings/lookup`, and `/api/holdings`;
    - `loadPortfolioAnalysis` renders `#portfolio-allocation-chart` with
      `renderChart('portfolio-allocation-chart', ...)` using Chart.js type
      `'doughnut'`;
    - `loadInvestmentsTab` invokes `loadPortfolioAnalysis()`;
    - Portfolio Analysis dollar KPIs, allocation values, drift dollars,
      concentration values, and asset location matrix cells format via
      `formatWholeMoney`, while per-holding price/value/fee rows format via
      `formatExactMoney` or `formatDualNativePrimary`, with zero occurrences of
      `` `$${...toLocaleString(...)}` `` or `` `$${...toFixed(2)}` ``;
    - `<style>` defines responsive layout rules for `.portfolio-alloc-grid`
      (2-column on desktop, stacked single-column below `768px`) and
      `.tabular-nums` on Portfolio Analysis numeric outputs.

### Rendered browser behavior (stage 6 verifies on demo data, with screenshots)

Run the app on a fresh demo database (`scripts/seed_demo_db.py`, login `shaka`
/ `demo`) on port `8103` and inspect in a real browser.

13. **Given** a `1440 × 900` desktop viewport signed in as `shaka` / `demo`,
    **when** the **Investments** tab is opened, **then**:
    - `#portfolio-analysis-section` renders cleanly above Investment Accounts
      with the Asset Allocation doughnut chart, breakdown table (showing actual
      `%`, target `%`, and signed drift in `%` and `$`), Fund Fees KPIs
      (weighted ER `%`, annual dollar fee, 10-year fee drag), Single-Stock
      Concentration flagging `ACME` (`> 10%` warning badge), and Asset Location
      Matrix populated across Taxable, Tax-Deferred, and Roth;
    - toggling `#portfolio-include-rsu` dynamically updates the Concentration
      card to include `Alex RSU Plan (Unvested RSUs)` and updates the
      percentages without altering Asset Allocation, Fund Fees, or Asset
      Location;
    - clicking `Joint Brokerage` opens `#holdings-card` showing inline
      `Asset Class` dropdowns and `Expense Ratio (%)` inputs; changing a
      holding's metadata and opening `+ Add Holding` to enter `QQQ` (observing
      offline auto-fill of `US Stocks` and `0.20%`, then saving) persists
      across a full page reload and immediately refreshes Portfolio Analysis;
    - opening `Edit Target Mix`, saving a valid 100% target mix, and reloading
      persists the updated targets and drift.
14. **Given** a `393 × 852` mobile viewport signed in as `shaka` / `demo`,
    **when** **Investments** is opened via the mobile More sheet, **then** all
    Portfolio Analysis cards stack cleanly with the doughnut chart above the
    breakdown table, tables scroll inside their horizontal scroll containers,
    `document.documentElement.scrollWidth <= window.innerWidth`, and there are
    zero console or failed-request errors.

## API and data changes

### 1. Database schema & migration (`backend/database.py`)

Add two nullable columns to `holdings` in `SCHEMA`:

```sql
CREATE TABLE IF NOT EXISTS holdings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    description TEXT,
    shares REAL,
    price REAL,
    value REAL,
    as_of_date TEXT NOT NULL,
    import_batch_id TEXT,
    asset_class TEXT DEFAULT NULL,
    expense_ratio REAL DEFAULT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);
```

Add a new table in `SCHEMA`:

```sql
CREATE TABLE IF NOT EXISTS portfolio_target_allocation (
    asset_class TEXT PRIMARY KEY,
    target_pct REAL NOT NULL CHECK (target_pct >= 0 AND target_pct <= 100),
    updated_at TEXT NOT NULL
);
```

Add migration `_migrate_holdings_metadata(conn: sqlite3.Connection) -> None`
called from `init_db`:

- Check `PRAGMA table_info(holdings)`.
- Track whether columns were newly added (`added_asset_class`,
  `added_expense_ratio`).
- If `"asset_class"` is missing:
  `ALTER TABLE holdings ADD COLUMN asset_class TEXT DEFAULT NULL`.
- If `"expense_ratio"` is missing:
  `ALTER TABLE holdings ADD COLUMN expense_ratio REAL DEFAULT NULL`.
- **One-time migration backfill**: only when `added_asset_class` or
  `added_expense_ratio` is `True`, scan existing `holdings` rows whose
  `UPPER(TRIM(symbol))` matches `BUILTIN_FUND_METADATA` and populate `NULL`
  `asset_class` and/or `expense_ratio` from the dictionary. Subsequent calls to
  `init_db()` never overwrite user edits or explicit `NULL`s.
- Keep `_REQUIRED_RESTORE_SCHEMA` in `backend/main.py` unchanged.

### 2. Canonical asset classes & built-in offline lookup dictionary

Define canonical constants in a shared module or `backend/database.py`
(imported by `backend/main.py` and `_migrate_holdings_metadata`):

- `ASSET_CLASS_ORDER`:
  1. `us_stocks` — `"US Stocks"`
  2. `intl_stocks` — `"International Stocks"`
  3. `bonds` — `"Bonds"`
  4. `cash` — `"Cash & Money Market"`
  5. `real_estate` — `"Real Estate / REITs"`
  6. `single_stock` — `"Single Stock"`
  7. `other` — `"Other"`
- `UNCLASSIFIED_ASSET_CLASS = "unclassified"` — `"Unclassified"` (analysis-only
  bucket for `asset_class IS NULL`; never accepted as a stored `asset_class` or
  target key).

`BUILTIN_FUND_METADATA: dict[str, dict[str, object]]` maps uppercase ticker
symbols to `{"name": str, "asset_class": str, "expense_ratio": float}` (92
common ETFs, index mutual funds, money market funds, and REIT ETFs):

| Asset class | Symbols and default `expense_ratio` (%) |
|---|---|
| `us_stocks` | `VOO` (0.03), `VTI` (0.03), `VUG` (0.04), `VTV` (0.04), `VIG` (0.06), `VYM` (0.06), `VB` (0.05), `VO` (0.04), `VXF` (0.06), `VBR` (0.07), `VFIAX` (0.04), `VTSAX` (0.04), `VIGAX` (0.05), `VVIAX` (0.05), `SPY` (0.09), `SPLG` (0.02), `IVV` (0.03), `ITOT` (0.03), `QQQ` (0.20), `QQQM` (0.15), `SCHD` (0.06), `SCHB` (0.03), `SCHX` (0.03), `SCHG` (0.04), `IWM` (0.19), `IWF` (0.19), `IWD` (0.19), `DIA` (0.16), `AVUV` (0.25), `FXAIX` (0.015), `FSKAX` (0.015), `FZROX` (0.00), `FNILX` (0.00), `SWPPX` (0.02), `SWTSX` (0.03) |
| `intl_stocks` | `VXUS` (0.07), `VTIAX` (0.11), `VEA` (0.06), `VWO` (0.08), `VEU` (0.07), `IXUS` (0.07), `IEFA` (0.07), `IEMG` (0.09), `EFA` (0.32), `EEM` (0.70), `SCHF` (0.06), `SCHE` (0.11), `FSPSX` (0.035), `FTIHX` (0.06), `FZILX` (0.00), `SWISX` (0.06), `VWCE` (0.22) |
| `bonds` | `BND` (0.03), `VBTLX` (0.05), `BNDX` (0.07), `BSV` (0.04), `BIV` (0.04), `BLV` (0.04), `VGSH` (0.04), `VGIT` (0.04), `VGLT` (0.04), `VTIP` (0.04), `VCIT` (0.04), `VTEB` (0.05), `AGG` (0.03), `TLT` (0.15), `IEF` (0.15), `SHY` (0.15), `TIP` (0.19), `LQD` (0.14), `HYG` (0.49), `MUB` (0.07), `SCHZ` (0.03), `FXNAX` (0.025), `SWAGX` (0.04) |
| `cash` | `SGOV` (0.09), `BIL` (0.14), `SHV` (0.15), `USFR` (0.15), `VMFXX` (0.11), `VUSXX` (0.09), `SPAXX` (0.42), `FDLXX` (0.42), `SWVXX` (0.34), `SNSXX` (0.34), `SPRXX` (0.42) |
| `real_estate` | `VNQ` (0.13), `VGSLX` (0.13), `VNQI` (0.12), `SCHH` (0.07), `IYR` (0.39), `XLRE` (0.09) |

Helper `lookup_fund_metadata(symbol: str) -> Optional[dict]`: strips whitespace,
uppercases `symbol`, and returns the matching dict (or `None`).

### 3. Holdings endpoints (`backend/main.py`)

All endpoints require an authenticated session cookie (existing auth
middleware returns `401` otherwise).

- **Updated `HoldingOut`**: adds `asset_class: Optional[str] = None` and
  `expense_ratio: Optional[float] = None`.
- **`GET /api/holdings/lookup`** (registered **before** any parameterized
  `/api/holdings/{holding_id}` route):
  - Optional query `symbol: Optional[str] = Query(None)`.
  - If `symbol` is provided (non-blank): returns `200` with
    `{"symbol": normalized, "found": bool, "name": str | None, "asset_class":
    str | None, "expense_ratio": float | None}`.
  - If `symbol` is omitted or blank: returns `200` with
    `{"funds": [{"symbol": ..., "name": ..., "asset_class": ...,
    "expense_ratio": ...}, ...]}` sorted by `symbol` ascending.
- **Updated `GET /api/holdings`**:
  - `account_id: Optional[int] = Query(None)` (backward-compatible: when
    supplied, returns holdings for that account ordered by `as_of_date DESC,
    symbol, id`; when omitted, returns all holdings ordered by `account_id,
    as_of_date DESC, symbol, id`).
- **New `POST /api/holdings` (`200 OK`, returns `HoldingOut`)**:
  - Request body `HoldingIn`:
    - `account_id: int` (404 if account does not exist)
    - `symbol: str` (trimmed & uppercased; blank → 422)
    - `description: Optional[str] = None`
    - `shares: Optional[float] = None` (finite, `>= 0`)
    - `price: Optional[float] = None` (finite, `>= 0`)
    - `value: Optional[float] = None` (finite, `>= 0`; if omitted and both
      `shares` and `price` are provided, computed as `round(shares * price,
      2)`)
    - `as_of_date: Optional[str] = None` (normalized `YYYY-MM-DD`, invalid →
      422; defaults to `date.today().isoformat()`)
    - `asset_class: Optional[str] = None` (must be in `ASSET_CLASS_ORDER` or
      `None`, else 422)
    - `expense_ratio: Optional[float] = None` (finite, `0.0 <= v <= 10.0`, or
      `None`, else 422)
  - Auto-fill rule using `body.model_fields_set`:
    - Look up `meta = lookup_fund_metadata(symbol)`.
    - If `"asset_class"` not in `model_fields_set` and `meta`: use
      `meta["asset_class"]`.
    - If `"expense_ratio"` not in `model_fields_set` and `meta`: use
      `meta["expense_ratio"]`.
    - If (`"description"` not in `model_fields_set` or blank) and `meta`: use
      `meta["name"]`.
- **New `PATCH /api/holdings/{holding_id}` (`200 OK`, returns `HoldingOut`)**:
  - Request body `HoldingPatch`: optional `description`, `shares`, `price`,
    `value`, `as_of_date`, `asset_class`, `expense_ratio`.
  - Uses `body.model_fields_set` so only explicitly provided fields are
    updated, and explicit `null` clears nullable fields.
  - Same validation rules as `POST /api/holdings` (422 on invalid values; 404
    if `holding_id` does not exist).
  - If `shares` or `price` is updated while `value` is not in
    `model_fields_set` and the existing `value` was `None`, recompute `value`
    if both `shares` and `price` are now present; otherwise leave `value`
    untouched.
- **New `DELETE /api/holdings/{holding_id}` (`200 OK`)**:
  - Deletes the row and returns `{"deleted": true, "id": holding_id}` (404 if
    not found).
- **Updated `_insert_holding_rows` (used by `POST /api/import/holdings`)**:
  - For each imported row, look up `meta = lookup_fund_metadata(symbol)`.
  - Populate `asset_class = meta["asset_class"]` and `expense_ratio =
    meta["expense_ratio"]` when `meta` is found (and `description =
    meta["name"]` when the imported row's `description` is `None`).

### 4. Portfolio Analysis & Target Mix endpoints (`backend/main.py`)

- **`PUT /api/portfolio/targets` (`200 OK`)**:
  - Request body `PortfolioTargetsIn`: `{"targets": dict[str, float]}`.
  - Validation:
    - Every key must be in `ASSET_CLASS_ORDER` (no `"unclassified"`, no unknown
      keys → `422`).
    - Every value must be finite and `0.0 <= value <= 100.0` → `422`.
    - Drop entries equal to `0.0` when persisting.
    - If `targets` is empty (`{}`) or all values are `0.0`: delete all rows
      from `portfolio_target_allocation` and return `{"has_targets": false,
      "targets": {}, "updated_at": null}`.
    - Otherwise, require `abs(sum(targets.values()) - 100.0) <= 0.01` → `422`
      if not. Atomically replace `portfolio_target_allocation` rows in a single
      transaction and return `{"has_targets": true, "targets": {k: round(v, 2)
      ...}, "updated_at": iso_utc}`.
- **`GET /api/portfolio/analysis` (`200 OK`)**:
  - Query param: `include_unvested_rsu: bool = Query(False)`.
  - Reads:
    1. Latest-snapshot holdings per account:
       ```sql
       SELECT h.*, a.name AS account_name, a.type AS account_type,
              a.tax_treatment AS tax_treatment, a.currency AS currency
       FROM holdings h
       JOIN accounts a ON a.id = h.account_id
       WHERE h.as_of_date = (
           SELECT MAX(h2.as_of_date) FROM holdings h2 WHERE h2.account_id = h.account_id
       )
       ORDER BY a.name, h.symbol, h.id
       ```
       Compute `effective_native` (`value` if not `None` else `round(shares *
       price, 2)` if both present else `0.0`), convert to `value_usd =
       _convert_usd(effective_native, cur, rates)`, and keep rows with
       `value_usd > 0`.
    2. `accounts_without_holdings`: sorted names of accounts with
       `type IN ('investment', 'retirement', '529')` that have zero rows in
       `holdings`.
    3. Saved targets from `portfolio_target_allocation` (`has_targets =
       bool(saved_targets)`).
    4. Latest `retirement_assumptions.annual_return_pct` (fallback `7.0` when
       no row exists).
    5. Latest `retirement_contribution_sources` breakdowns via existing
       `_contribution_source_breakdowns(conn)` for proportional tax-bucket
       splitting.
    6. Unvested `equity_grants` grouped by `account_id`, converted to USD via
       `_grant_split_values(r)[1]` and `_convert_usd(..., cur, rates)`.
  - Response schema `PortfolioAnalysisOut`:
    ```json
    {
      "total_holdings_value_usd": 1297650.0,
      "holdings_count": 10,
      "accounts_with_holdings": 3,
      "accounts_without_holdings": ["Alex RSU Plan"],
      "has_targets": true,
      "targets": {"us_stocks": 55.0, "intl_stocks": 15.0, "bonds": 15.0, "cash": 5.0, "real_estate": 5.0, "single_stock": 5.0},
      "allocation": [
        {
          "asset_class": "us_stocks",
          "label": "US Stocks",
          "actual_value_usd": 747650.0,
          "actual_pct": 57.62,
          "target_pct": 55.0,
          "drift_pct": 2.62,
          "drift_usd": 33942.5,
          "holdings_count": 4
        }
      ],
      "fees": {
        "weighted_expense_ratio_pct": 0.0465,
        "annual_fee_cost_usd": 603.57,
        "fee_drag_10yr_usd": 10164.08,
        "assumed_return_pct": 6.0,
        "rated_value_usd": 1297650.0,
        "unrated_value_usd": 0.0,
        "rated_holdings_count": 10,
        "unrated_holdings_count": 0,
        "coverage_pct": 100.0,
        "holdings": [
          {
            "holding_id": 1,
            "account_id": 3,
            "account_name": "Alex 401(k)",
            "symbol": "VTI",
            "description": "Vanguard Total Stock Market ETF",
            "value_usd": 405200.0,
            "expense_ratio": 0.03,
            "annual_fee_usd": 121.56
          }
        ]
      },
      "concentration": {
        "include_unvested_rsu": false,
        "warning_threshold_pct": 10.0,
        "high_alert_threshold_pct": 20.0,
        "denominator_usd": 1297650.0,
        "unvested_rsu_value_usd": 70000.0,
        "alerts_count": 1,
        "warning_count": 1,
        "high_alert_count": 0,
        "positions": [
          {
            "symbol": "ACME",
            "label": "ACME — Acme Corp Common Stock",
            "value_usd": 160000.0,
            "pct_of_portfolio": 12.33,
            "severity": "warning",
            "source": "holdings",
            "account_names": ["Joint Brokerage"]
          }
        ]
      },
      "asset_location": {
        "buckets": ["taxable", "tax_deferred", "roth"],
        "bucket_totals": {
          "taxable_usd": 400900.0,
          "tax_deferred_usd": 675200.0,
          "roth_usd": 221550.0,
          "total_usd": 1297650.0,
          "taxable_pct": 30.89,
          "tax_deferred_pct": 52.03,
          "roth_pct": 17.07
        },
        "rows": [
          {
            "asset_class": "us_stocks",
            "label": "US Stocks",
            "taxable_usd": 150900.0,
            "tax_deferred_usd": 405200.0,
            "roth_usd": 191550.0,
            "total_usd": 747650.0,
            "taxable_pct": 20.18,
            "tax_deferred_pct": 54.2,
            "roth_pct": 25.62
          }
        ]
      }
    }
    ```
  - **Exact formulas**:
    - **Allocation**: for each class in `ASSET_CLASS_ORDER + ("unclassified",)`
      that has `actual_value_usd > 0` or `(has_targets and target_pct > 0)`:
      - `actual_pct = round(actual_value_usd / total_holdings_value_usd * 100.0,
        2)` (or `0.0` if total is `0`)
      - if `has_targets`: `target_pct = round(saved_targets.get(cls, 0.0), 2)`,
        `drift_pct = round(actual_pct - target_pct, 2)`, `drift_usd =
        _cents(actual_value_usd - total_holdings_value_usd * target_pct /
        100.0)`
      - else: `target_pct = None`, `drift_pct = None`, `drift_usd = None`.
    - **Fund fees**:
      - Rated holdings = active latest-snapshot holdings where
        `expense_ratio IS NOT NULL`.
      - `V_rated = sum(h.value_usd for rated)`, `V_unrated = _cents(V_total -
        V_rated)`.
      - `exact_annual_fee = sum(h.value_usd * (h.expense_ratio / 100.0) for
        rated)`, `annual_fee_cost_usd = _cents(exact_annual_fee)`.
      - If `V_rated > 0`:
        - `f = exact_annual_fee / V_rated` (decimal rate)
        - `weighted_expense_ratio_pct = round(f * 100.0, 4)`
        - `r = assumed_return_pct / 100.0`
        - `net_factor = max(0.0, 1.0 + r - f)`
        - `fee_drag_10yr_usd = _cents(V_rated * ((1.0 + r) ** 10 -
          net_factor ** 10))`
      - Else: `weighted_expense_ratio_pct = None`, `fee_drag_10yr_usd = 0.0`.
      - `coverage_pct = round(V_rated / V_total * 100.0, 2)` if `V_total > 0`
        else `0.0`.
      - `fees.holdings`: rated holdings sorted by `(-annual_fee_usd, symbol,
        holding_id)`.
    - **Single-stock concentration**:
      - Aggregate active latest-snapshot holdings where `asset_class ==
        "single_stock"` by `symbol.upper()`, summing `value_usd` and collecting
        unique sorted `account_names`.
      - Compute per-account `unvested_rsu_by_account` from `equity_grants`
        (converted to USD via `_grant_split_values(r)[1]` and `_convert_usd`),
        keeping accounts with `unvested_usd > 0`, and `unvested_rsu_value_usd =
        _cents(sum(...))`.
      - If `include_unvested_rsu` is `False`:
        - `denominator_usd = total_holdings_value_usd`.
      - If `include_unvested_rsu` is `True`:
        - `denominator_usd = _cents(total_holdings_value_usd +
          unvested_rsu_value_usd)`.
        - For each RSU account with `unvested_usd > 0`:
          - Check whether that exact `account_id` has exactly one distinct
            `single_stock` holding symbol in its latest holdings. If yes, merge
            `unvested_usd` into that symbol's aggregated position and set
            `source = "holdings_and_rsu"`.
          - Otherwise, append a position with `symbol = "RSU"`,
            `label = f"{account_name} (Unvested RSUs)"`,
            `value_usd = unvested_usd`, `source = "unvested_rsu"`,
            `account_names = [account_name]`.
      - For each position (when `denominator_usd > 0`):
        - `raw_pct = (pos.value_usd / denominator_usd) * 100.0`
        - `pct_of_portfolio = round(raw_pct, 2)`
        - `severity = "high"` if `raw_pct > 20.0` else (`"warning"` if
          `raw_pct > 10.0` else `"ok"`).
      - Sort `positions` by `(-value_usd, symbol, label)`.
    - **Asset location matrix**:
      - For each active latest-snapshot holding:
        - Determine `(taxable_share, tax_deferred_share, roth_share)`:
          - If `account_id` has latest-month `retirement_contribution_sources`
            rows with positive total balance `S > 0`: split proportionally
            `(0.0, pretax_sum / S, roth_sum / S)` with cent-rounding remainder
            placed in the larger bucket so `tax_deferred_usd + roth_usd ==
            value_usd`.
          - Else map `accounts.tax_treatment`:
            - `"taxable"` → `(1, 0, 0)`
            - `"pretax"` → `(0, 1, 0)`
            - `"roth"` → `(0, 0, 1)`
            - `None` or `"n/a"` → `retirement` maps to `(0, 1, 0)`, `529` maps
              to `(0, 0, 1)`, all other account types map to `(1, 0, 0)`.
        - Accumulate by `asset_class or "unclassified"`.
      - Emit `rows` in canonical `ASSET_CLASS_ORDER + ("unclassified",)` order
        for classes with `total_usd > 0`, computing each row's `taxable_pct`,
        `tax_deferred_pct`, `roth_pct` as `%` of that row's `total_usd`
        (rounded to 2 decimals), and `bucket_totals` as sums across all rows
        plus `%` of `total_usd`.

### 5. Demo database seed (`scripts/seed_demo_db.py`)

Append holdings via `POST /api/holdings` (using `as_of_date = str(date.today())`)
and demo targets via `PUT /api/portfolio/targets` at the end of `seed(client)`,
matching each account's exact latest balance without altering any existing
accounts, snapshots, transactions, budgets, retirement assumptions, or equity
grants:

- `Alex 401(k)` (`$675,200`): `VTI` `$405,200`, `VXUS` `$135,000`, `BND`
  `$135,000`.
- `Sam Roth IRA` (`$221,550`): `VOO` `$141,550`, `QQQ` `$50,000`, `VNQ`
  `$30,000`.
- `Joint Brokerage` (`$400,900`): `SCHD` `$150,900`, `ACME` (`"Acme Corp Common
  Stock"`, `asset_class="single_stock"`, `expense_ratio=0.0`) `$160,000`,
  `VMFXX` `$60,000`, `BND` `$30,000`.
- Demo target mix: `{"us_stocks": 55, "intl_stocks": 15, "bonds": 15, "cash":
  5, "real_estate": 5, "single_stock": 5}`.

## UI changes

All UI changes live inside `frontend/index.html` on **Investments**
(`<section id="tab-investments">`) plus the lightweight `#add-holding-modal`
dialog. Bulk holdings import (`#import-holdings-card`) stays untouched inside
**Data & Settings** (`#tab-backup`).

### 1. Portfolio Analysis section (`#portfolio-analysis-section`)

Placed at the top of `#tab-investments` (above Investment Accounts so the tab
is read-first), containing:

- **Section header & coverage subtitle** (`#portfolio-coverage-note`): shows
  total analyzed holdings (`formatWholeMoney`), count of covered accounts, and
  (when non-empty) a muted note listing investment/retirement/529 accounts that
  have no holdings imported yet, plus a compact button linking to **Data &
  Settings → Import Holdings** (`showTab('backup')` + scroll to
  `#import-holdings-card`) when holdings are empty or partial.
- **Empty state (`#portfolio-empty-state`)**: shown when `holdings_count === 0`
  with a plain explanation and a button jumping to `#import-holdings-card` in
  **Data & Settings** (still showing the Concentration card if unvested RSUs
  exist).
- **Card 1 — Asset Allocation (`#portfolio-allocation-card`)**:
  - Header with title **Asset Allocation** and a secondary button
    `#portfolio-edit-targets-btn` (**Edit Target Mix** / **Set Target Mix**).
  - Collapsible Target Mix editor (`#portfolio-targets-editor`, hidden by
    default): numeric `%` input for each of the 7 explicit asset classes, live
    sum badge (`Total: 100%`, green when `100%`, warning/red otherwise),
    **Save Targets** button calling `savePortfolioTargets()`, and **Clear
    Targets** button sending `{"targets": {}}`.
  - Two-column `.portfolio-alloc-grid` (stacked single-column below `768px`):
    - Left: Doughnut chart `<canvas id="portfolio-allocation-chart">` rendered
      via `renderChart('portfolio-allocation-chart', { type: 'doughnut', ... })`
      using the local offline Chart.js bundle and `formatWholeMoney` tooltips.
    - Right: `.table-scroll` wrapping `<table id="portfolio-allocation-table">`
      with columns `Asset Class`, `Value` (`formatWholeMoney`, `.tabular-nums`),
      `Actual %`, and—when `has_targets` is true—`Target %` and `Drift` (signed
      `+X.X%` / `-X.X%` with dollar drift in `formatWholeMoney(..., { showPlus:
      true })`, colored subtly with `--warn` when `|drift_pct| >= 5` and
      `--muted` / `--good` when on target).
- **Card 2 — Fund Fees (`#portfolio-fees-card`)**:
  - Three KPI boxes (`.stat-grid` / `.stat-box` with `.tabular-nums`):
    - **Weighted Expense Ratio** (`#portfolio-weighted-er`): e.g. `0.05%` (or
      `—` when no holdings are rated).
    - **Annual Fee Cost** (`#portfolio-annual-fee`): `formatWholeMoney` + `/yr`
      (exact cents tooltip/subtext when `< $100`).
    - **Projected 10-Year Fee Drag** (`#portfolio-fee-drag-10yr`):
      `formatWholeMoney` with subtext naming `assumed_return_pct` (e.g.,
      `At 6.0% annual return, compounded`).
  - Coverage note (`#portfolio-fees-coverage`) whenever
    `unrated_holdings_count > 0` ("Based on $X across N rated holdings; M
    holding(s) missing expense ratio").
  - Compact top-cost funds table (`.table-scroll`, showing holdings with
    `annual_fee_usd > 0` up to top 8, with Symbol, Account, Value in
    `formatWholeMoney`, ER `%`, and Annual Fee in `formatExactMoney`).
- **Card 3 — Single-Stock Concentration (`#portfolio-concentration-card`)**:
  - Header with title **Single-Stock Concentration** and toggle label wrapping
    `<input type="checkbox" id="portfolio-include-rsu">` (**Include unvested
    RSUs**; shows unvested total in `formatWholeMoney` when `> 0`). Toggling
    calls `loadPortfolioAnalysis()`.
  - `#portfolio-concentration-list`:
    - When positions exist: lists each position with symbol/label, account(s),
      dollar value (`formatWholeMoney`, `.tabular-nums`), portfolio share `%`,
      and status badge:
      - `severity === "high"` (`> 20%`): red badge **High Alert (>20%)**
        (`--bad`)
      - `severity === "warning"` (`> 10%`): amber badge **Warning (>10%)**
        (`--warn`)
      - `severity === "ok"` (`<= 10%`): green badge **Within Limit** (`--good`)
    - When no single-stock positions exist: clean confirmation line ("No
      single-stock positions above threshold — mark individual stocks as Single
      Stock in Holdings to track concentration.").
- **Card 4 — Asset Location Matrix (`#portfolio-location-card`)**:
  - `.table-scroll` wrapping `<table id="portfolio-location-table">` with
    columns `Asset Class`, `Taxable`, `Tax-Deferred`, `Roth`, and `Total`.
  - Each cell shows `formatWholeMoney` (`.tabular-nums`) plus muted row share
    `%` (e.g., `$405,200` / `54.2%`, or `—` for `$0`), with a bold footer row
    showing `bucket_totals` and each tax bucket's share of total holdings.

### 2. Editable Holdings card (`#holdings-card`) & Add Holding modal (`#add-holding-modal`)

- Preserve `#inv-accounts-table` (`.mobile-cards-table`), `#holdings-card`,
  `#holdings-table-wrap`, and `#equity-comp-card`.
- In `#holdings-card`:
  - Header row shows `#holdings-table-title` and a compact button
    `<button type="button" class="btn secondary" id="add-holding-btn">+ Add
    Holding</button>` calling `openAddHoldingModal()`.
  - Table columns become: `Symbol`, `Description`, `Asset Class`, `Expense
    Ratio`, `Shares`, `Price`, `Value`, `As of`, and an action delete button
    (`×`).
  - Each row's **Asset Class** cell renders a `<select>` populated with
    Unclassified (`""`) plus the 7 canonical asset classes; changing it calls
    `updateHoldingMetadata(holdingId, { asset_class: val || null })` (`PATCH
    /api/holdings/{id}`) and refreshes `loadPortfolioAnalysis()`.
  - Each row's **Expense Ratio** cell renders a compact numeric `<input
    type="number" step="0.01" min="0" max="10">` (`%`) saving on `change` via
    `updateHoldingMetadata(holdingId, { expense_ratio: raw === '' ? null :
    Number(raw) })` and refreshing `loadPortfolioAnalysis()`.
- **`#add-holding-modal`**:
  - Clean modal overlay (matching `#category-rules-modal` / `#new-category-modal`
    styling) with inputs: Account (pre-selected to the currently selected
    investment account), Symbol (triggers `lookupHoldingSymbol` on `blur` /
    debounced `input` to call `/api/holdings/lookup?symbol=...` and auto-fill
    Description, Asset Class, and Expense Ratio when found, with an inline hint
    showing `"Auto-filled from built-in catalog — editable"` while leaving all
    fields editable), Description, Asset Class (`<select>`), Expense Ratio
    (`%`), Shares, Price, Value (auto-computed preview if Shares & Price
    entered), As-of Date (defaults to today).
  - Submitting calls `submitAddHolding(event)` (`POST /api/holdings`), closes
    the modal, reloads `loadHoldings(accountId)` and `loadPortfolioAnalysis()`,
    and shows a toast confirmation.

## Planner's choices the owner can change

1. **Single-stock detection via `asset_class = "single_stock"` (rather than
   auto-flagging every unclassified ticker):** Only holdings explicitly
   classified as `single_stock` (plus unvested RSUs when toggled on) are
   evaluated for concentration alerts. *Alternative:* automatically treat every
   unclassified holding not in the ETF lookup dictionary as a single stock.
   Changing that would catch newly imported individual stocks before editing,
   but would also falsely trigger High Alert warnings on employer 401(k)
   collective investment trusts and plan-specific funds that are not in the
   public ticker catalog.
2. **10-year fee drag return assumption sourced from Retirement Assumptions
   (fallback `7.0%`):** `fee_drag_10yr_usd` uses the latest
   `retirement_assumptions.annual_return_pct` (falling back to `7.0%` when no
   retirement plan exists) and compounds `V_rated * ((1 + r)^10 - (1 + r -
   f)^10)`. *Alternative:* hardcode a fixed `7.0%` return or add a separate
   return-rate input on the Fund Fees card.
3. **Weighted expense ratio denominator uses rated holdings (`V_rated`) rather
   than total holdings (`V_total`):** Holdings with `expense_ratio IS NULL` are
   excluded from the weighted ER average (and surfaced via `coverage_pct` and
   an explicit missing-fee note), while holdings explicitly set to `0.0%`
   (such as individual stocks or zero-fee Fidelity funds like `FZROX`) ARE
   included in `V_rated`. *Alternative:* treat `NULL` expense ratios as `0.0%`,
   which would understate weighted fees whenever an active mutual fund is not
   yet rated.
4. **Unvested RSU toggle defaults to `off` (`include_unvested_rsu=false`) and
   scopes strictly to Single-Stock Concentration:** Matches the rest of the
   dashboard (`GET /api/networth` excludes unvested RSUs because they are not
   yet owned) and keeps Asset Allocation, Fund Fees, and Tax-Bucket Asset
   Location clean. *Alternative:* default the toggle to `on`, or also add a
   separate unvested slice to Asset Allocation.
5. **529 accounts without explicit `tax_treatment` map to the `roth` (tax-free)
   column in the Asset Location matrix:** Because 529 earnings grow and withdraw
   tax-free for qualified education expenses, they behave closest to Roth.
   *Alternative:* add a 4th `529 / Tax-Free` column or map `529` to `taxable`.
6. **Re-imported holdings auto-fill from `BUILTIN_FUND_METADATA` rather than
   inheriting prior snapshot overrides:** Keeps `POST /api/import/holdings`
   stateless and deterministic. *Alternative:* copy `asset_class` and
   `expense_ratio` from the account's previous latest snapshot for matching
   symbols when re-importing.
7. **Manual single-holding creation lives in a modal triggered from
   `#holdings-card` (`+ Add Holding`), while bulk file imports stay in Data &
   Settings:** Mirrors `#21`'s `+ New Category` modal pattern on Spending and
   Budget so `#tab-investments` stays read-first without forcing users to build
   a CSV just to record one holding. *Alternative:* move manual single-holding
   entry into `#import-holdings-card` on Data & Settings.

## Risks for the reviewer

- **Historical holdings double-counting:** `POST /api/import/holdings` appends
  new rows with a new `as_of_date` without deleting older imports. Forgetting
  the per-account `MAX(as_of_date)` filter (or taking a global `MAX(as_of_date)`
  across all accounts instead of per `account_id`) will either double-count
  re-imported accounts or drop accounts whose last import date is older than
  another account's.
- **FastAPI route ordering for `/api/holdings/lookup`:** Registering
  `/api/holdings/{holding_id}` before `/api/holdings/lookup` causes FastAPI to
  try parsing `"lookup"` as an integer `holding_id` and return `422`. Define
  `/api/holdings/lookup` first.
- **Expense ratio unit confusion (`0.03` vs `0.0003`):** `expense_ratio` is
  stored and returned in **percentage points** (`0.03` = `0.03%`). Dividing by
  `100.0` once (`er / 100.0`) converts to a decimal rate; forgetting to divide
  by `100.0` inflates fees 100×, and dividing twice shrinks them 100×.
- **`0.0` vs `None` falsiness bugs in Python and JS:** An explicit
  `expense_ratio = 0.0` (e.g., `FZROX` or a single stock `AAPL`) is falsy in
  Python and JS. Always check `is not None` (Python) and `!= null` (JS), never
  `if h["expense_ratio"]:`, and use `model_fields_set` in `POST` / `PATCH` so
  explicit `null` overrides auto-fill instead of silently re-applying lookup
  defaults.
- **Concentration threshold off-by-one (`>=` vs `>`):** The spec requires
  strictly `> 10%` for `"warning"` and strictly `> 20%` for `"high"`. Check on
  unrounded `raw_pct = (value_usd / denominator_usd) * 100.0` so `$10,000 /
  $100,000` is `"ok"`, `$10,001 / $100,000` is `"warning"`, `$20,000 /
  $100,000` is `"warning"`, and `$20,001 / $100,000` is `"high"`.
- **Same ticker held across multiple accounts:** Single-stock concentration must
  aggregate `value_usd` across all accounts holding the same `UPPER(symbol)`
  before comparing to the 10% / 20% thresholds; evaluating per-row misses
  split positions.
- **Multi-currency consistency & rounding drift:** Every holding and unvested
  RSU must convert through `_convert_usd(val, currency, rates)`. When splitting
  a mixed-source 401(k) holding via `retirement_contribution_sources`, assign
  any 1-cent rounding remainder to the larger bucket so `taxable_usd +
  tax_deferred_usd + roth_usd == total_usd` exactly.
- **Live database migration & backup restore safety:** `_migrate_holdings_metadata`
  must guard `ALTER TABLE` with `PRAGMA table_info(holdings)` and run the
  one-time lookup backfill only when adding the column(s), never on later
  startups. Do not add new tables/columns to `_REQUIRED_RESTORE_SCHEMA`.
- **`#21` and `#8` regression traps:** Do not leave any `` `$${...toFixed(2)}`
  `` or `` `$${...toLocaleString(...)}` `` template in `frontend/index.html`,
  do not put `#holdings-import-form` inside `#tab-investments`, and preserve
  `#inv-accounts-table.mobile-cards-table` and all existing `#tab-investments`
  IDs.
