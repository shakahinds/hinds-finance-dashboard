# Verification Report — Spec 003: Portfolio Analysis

- **Issue:** #3
- **PR:** https://github.com/shakahinds/hinds-finance-dashboard/pull/77
- **Branch:** `feat/003-portfolio-analysis`
- **Commit verified:** `a8aa5c0` (`a8aa5c01d8fbc37b056f12a613176b64ac3d7424`; post-merge of `origin/main` `dd0826e` / `#5` via `4e21ca3`, originally verified at `464d7ca`)
- **Verifier model:** Gemini 4 Neon (Medium)
- **Date:** 2026-12-28
- **Environment:** macOS arm64, Python `.venv`, FastAPI + Uvicorn on `127.0.0.1:8103` (fresh demo DB seeded via `scripts/seed_demo_db.py`, login `shaka` / `demo`), headless Chromium via Playwright (`1440×900` desktop and `393×852` mobile), isolated temporary SQLite databases via FastAPI `TestClient` for custom-fixture criteria.

## Summary

- **PASS:** 14
- **FAIL:** 0
- **Not checked:** 0
- **Full test suite (`.venv/bin/python -m pytest -q`):** `642 passed in 70.12s` (post-merge head `a8aa5c0`; pre-merge `464d7ca` was `626 passed`)

## Acceptance Criteria Verdicts

1. **PASS** — Schema columns, idempotent `init_db()`, offline fund lookup catalog, and `401` auth enforcement verified.
   - Repeated `init_db()` calls succeed without error; `holdings` contains `asset_class` and `expense_ratio`, and `portfolio_target_allocation` exists.
   - Live server `GET /api/holdings/lookup?symbol=voo` returned `200` with `{"symbol": "VOO", "found": true, "name": "Vanguard S&P 500 ETF", "asset_class": "us_stocks", "expense_ratio": 0.03}`; `VTI`, `VXUS`, `BND`, `QQQ`, and `SCHD` each returned `200` with `found: true` and documented defaults; `ZZZZZ` returned `found: false` with null metadata; bare `GET /api/holdings/lookup` returned 92 sorted entries (`>= 50`).
   - Unauthenticated requests to `GET /api/holdings/lookup`, `POST /api/holdings`, `PATCH /api/holdings/1`, `DELETE /api/holdings/1`, `GET /api/portfolio/analysis`, and `PUT /api/portfolio/targets` all returned `401`.
2. **PASS** — Holdings CRUD (`POST`, `GET`, `PATCH`, `DELETE`), CSV import auto-fill, explicit override preservation, and `422`/`404` validation verified.
   - `POST /api/holdings` normalized `"voo"` to `"VOO"`, computed `value: 5000.0`, and auto-filled `asset_class: "us_stocks"`, `expense_ratio: 0.03`, and `description: "Vanguard S&P 500 ETF"`; explicit `expense_ratio: 0.05` and `asset_class: null` were preserved without lookup overwrite.
   - `POST /api/import/holdings` auto-filled `VTI` (`us_stocks`, `0.03`) and `BND` (`bonds`, `0.03`) while leaving unknown `ACME` null.
   - `GET /api/holdings` worked both with `?account_id=` and across all accounts; partial `PATCH` updates preserved untouched fields, accepted `expense_ratio: 0.0`, and cleared `asset_class: null`; invalid `asset_class` (`"crypto"`, `"unclassified"`) and out-of-range `expense_ratio` (`-0.01`, `10.01`) returned `422`; unknown IDs returned `404`; `DELETE` returned `{"deleted": true, "id": id}` and removed the row.
3. **PASS** — Empty-database defaults and per-account `MAX(as_of_date)` latest-snapshot filtering verified.
   - Empty DB `GET /api/portfolio/analysis` returned `200` with `total_holdings_value_usd: 0.0`, `holdings_count: 0`, `accounts_with_holdings: 0`, `accounts_without_holdings: []`, `has_targets: false`, `allocation: []`, `fees.weighted_expense_ratio_pct: null`, `fees.assumed_return_pct: 7.0`, zeroed concentration/asset-location totals.
   - Multi-date fixture (Account A `2026-01-31` `$50k` superseded by `2026-02-28` `$60k` + closed `$0` row; Account B `2026-01-15` `$40k`) returned `total_holdings_value_usd: 100000.0`, `holdings_count: 2`, and `accounts_with_holdings: 2`.
4. **PASS** — Multi-currency FX conversion, unclassified aggregation, canonical ordering, and `accounts_without_holdings` filtering verified.
   - With `EUR = 1.10`, `$60k` `VTI`, `$20k` unclassified `MYSTERY`, and `€10k` `VWCE` (`$11,000` USD) totaled `91000.0` with canonical order `us_stocks` (`65.93%`), `intl_stocks` (`12.09%`), and `unclassified` (`21.98%`).
   - `accounts_without_holdings` listed `["College 529"]` and omitted accounts with holdings as well as `checking` and `loan` accounts.
5. **PASS** — Target allocation persistence, drift calculations, `422` validation, and target clearing verified.
   - `PUT /api/portfolio/targets` with `{"us_stocks": 60, "intl_stocks": 20, "bonds": 20}` returned `200` and produced exact actual/target/drift percentages and dollars for `us_stocks` (`+10.0%` / `+$10,000`), `intl_stocks` (`-20.0%` / `-$20,000`), `bonds` (`0.0%` / `$0`), and `unclassified` (`+10.0%` / `+$10,000`).
   - Invalid sums (`95`, `105`), `"unclassified"`, unknown classes (`"crypto"`), and negative/`>100` values returned `422` without modifying saved targets; `{"targets": {}}` cleared targets and nulled `target_pct`/`drift_pct`/`drift_usd`.
6. **PASS** — Weighted expense ratio, annual fee cost, coverage stats, retirement return sourcing, and 10-year compounded fee drag verified.
   - Default `assumed_return_pct` was `7.0` with no retirement assumptions row; after saving `annual_return_pct = 6.0`, `fees` reported `rated_value_usd: 900000.0`, `unrated_value_usd: 100000.0`, `rated_holdings_count: 3`, `unrated_holdings_count: 1`, `coverage_pct: 90.0`, `annual_fee_cost_usd: 2400.0`, `weighted_expense_ratio_pct: 0.2667`, `fee_drag_10yr_usd: 40224.2`, and `fees.holdings` sorted descending (`ACTIVE` `$2,250.0`, `VTI` `$150.0`, `AAPL` `$0.0`).
7. **PASS** — Single-stock concentration aggregation across accounts, ETF exclusion, and strict `>10%` / `>20%` boundary thresholds verified.
   - `VOO` (`us_stocks`, 40%) was excluded from `concentration.positions`; `WARNCO` combined across Brokerage and Roth IRA (`$20,000`, `20.0%`, `"warning"`); `OKCO` at exact `10.0%` was `"ok"`; `HIGHCO` at `30.0%` was `"high"`; boundary checks at `$10,001 / $100,000` (`"warning"`) and `$20,001 / $100,000` (`"high"`) matched spec; `alerts_count == warning_count + high_alert_count`.
8. **PASS** — Unvested RSU concentration toggle (`include_unvested_rsu`) and same-account single-stock merging verified.
   - With `include_unvested_rsu=false`, `denominator_usd` was `100000.0`, `unvested_rsu_value_usd` was `30000.0`, and `positions` was `[]`.
   - With `include_unvested_rsu=true`, `denominator_usd` rose to `130000.0`, unvested RSU appeared at `23.08%` (`"high"`, `source: "unvested_rsu"`), while `allocation`, `fees`, and `asset_location` remained identical.
   - Adding a `$10,000` `single_stock` holding `ACME` on `Alex RSU Plan` merged the `$30,000` unvested RSUs into `ACME` (`value_usd: 40000.0`, `source: "holdings_and_rsu"`).
9. **PASS** — Asset Location Matrix tax-bucket mapping, proportional 401(k) contribution-source splitting, and `529` -> Roth mapping verified.
   - `us_stocks`: `$100,000` taxable / `$60,000` tax-deferred / `$30,000` roth (`$190,000` total); `intl_stocks`: `$50,000` roth; `bonds`: `$20,000` taxable / `$30,000` tax-deferred / `$10,000` roth (`$60,000` total).
   - `bucket_totals`: `$120,000` taxable (`40.0%`), `$90,000` tax-deferred (`30.0%`), `$90,000` roth (`30.0%`), `$300,000` total.
10. **PASS** — Pre-003 SQLite backup restore migration/backfill and seeded demo database metrics verified.
    - Restoring a pre-003 SQLite DB lacking `holdings.asset_class`, `holdings.expense_ratio`, and `portfolio_target_allocation` via `POST /api/restore` returned `200`, backfilled `VOO` to `us_stocks` / `0.03`, and returned `200` on `GET /api/portfolio/analysis` (`total_holdings_value_usd: 25000.0`).
    - On the freshly seeded demo DB on port `8103`, `GET /api/portfolio/analysis` returned `total_holdings_value_usd: 1297650.0`, `accounts_with_holdings: 3`, `has_targets: true`, `weighted_expense_ratio_pct: 0.0465`, `warning_count: 1` (`ACME` 12.33%), and positive totals across all three tax buckets (`$400,900` / `$675,200` / `$221,550`), while `GET /api/networth` preserved `net_worth: 1853850.0` and `unvested_equity_value: 70000.0`.
11. **PASS** — HTML document structure, preserved `#tab-investments` elements, `#add-holding-modal`, and zero external CDN links verified against `GET /`.
    - `#tab-investments` contains `#portfolio-analysis-section` with all required card, chart, table, editor, checkbox, and KPI IDs; `#portfolio-location-table` is wrapped in `.table-scroll`.
    - `#inv-accounts-table` (`.mobile-cards-table`), `#holdings-card`, `#holdings-table-wrap`, `#equity-comp-card`, and `#add-holding-btn` are present; `#holdings-import-form` and `#realestate-form` remain absent from `#tab-investments`; `#add-holding-modal` exists with all required fields; zero external `<script>`/`<link>` CDN URLs exist.
12. **PASS** — Inline `<script>` functions, Chart.js doughnut rendering, money-formatting helpers, and responsive CSS rules verified against `GET /`.
    - Defined `loadPortfolioAnalysis`, `savePortfolioTargets`, `updateHoldingMetadata`, `openAddHoldingModal`, `submitAddHolding`, and `lookupHoldingSymbol` calling `/portfolio/analysis`, `/portfolio/targets`, `/holdings/lookup`, and `/holdings`.
    - `loadPortfolioAnalysis` renders `#portfolio-allocation-chart` with `renderChart('portfolio-allocation-chart', ...)` and type `'doughnut'`; `loadInvestmentsTab` calls `loadPortfolioAnalysis()`; zero raw `` `$${...toLocaleString(...)}` `` or `` `$${...toFixed(2)}` `` templates appear; `.portfolio-alloc-grid` and `.tabular-nums` CSS rules are present.
13. **PASS** — Desktop (`1440×900`) rendered browser behavior, interactive controls, and persistence across full page reloads verified on `http://127.0.0.1:8103`.
    - `#portfolio-analysis-section` rendered above Investment Accounts with Asset Allocation doughnut + table, Fund Fees KPIs (`0.05%`, `$604/yr`, `$10,177`), Single-Stock Concentration flagging `ACME` (`$160,000 · 12.33%`, `Warning (>10%)`), and Asset Location Matrix (`$1,297,650`). Screenshot: [desktop-portfolio-analysis.png](003-portfolio-analysis.verification/desktop-portfolio-analysis.png).
    - Checking `#portfolio-include-rsu` dynamically added `Alex RSU Plan (Unvested RSUs)` (`$70,000 · 5.12%`, `Within Limit`) and updated `ACME` to `11.70%` without changing Asset Allocation, Fund Fees, or Asset Location. Screenshot: [desktop-rsu-toggle-on.png](003-portfolio-analysis.verification/desktop-rsu-toggle-on.png).
    - Clicking `Joint Brokerage` opened `#holdings-card` with inline Asset Class dropdowns and Expense Ratio inputs ([desktop-holdings-card.png](003-portfolio-analysis.verification/desktop-holdings-card.png)); editing `BND` ER from `0.03` to `0.05` and adding `QQQ` (`$10,000`) via `+ Add Holding` (auto-filled `Invesco QQQ Trust`, `US Stocks`, `0.2%`, [desktop-add-holding-modal.png](003-portfolio-analysis.verification/desktop-add-holding-modal.png)) persisted across full page reload.
    - Opening `Edit Target Mix` ([desktop-targets-editor.png](003-portfolio-analysis.verification/desktop-targets-editor.png)), saving a 100% target mix (`50/20/15/5/5/5`), and reloading persisted the updated targets and drift (`US Stocks` `50.0%` target, `+$103,825` drift). Zero console or failed-request errors. *(Minor cosmetic note: in `#portfolio-targets-editor`, the `US Stocks (%)` label does not wrap onto two lines like `International Stocks (%)`, causing its input to sit slightly higher in the row.)*
14. **PASS** — Mobile (`393×852`) rendered browser behavior via the mobile More sheet verified on `http://127.0.0.1:8103`.
    - All Portfolio Analysis cards stacked cleanly with the doughnut chart (`bottom: 587px`) above the breakdown table (`top: 607px`), tables scrolled inside `.table-scroll` (`overflow-x: auto`) containers, `document.documentElement.scrollWidth` (`393`) `<= window.innerWidth` (`393`), and zero console or failed-request errors occurred. Screenshot: [mobile-investments.png](003-portfolio-analysis.verification/mobile-investments.png).
