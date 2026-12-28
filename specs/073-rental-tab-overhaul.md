# 073: Rental Tab overhaul: auto-linked income, PM statement imports, property expenses, and Schedule E dashboard

Issue: #73 · Status: Draft · Planner model: Gemini 4 Neon (google-vertex/gemini-4-neon, high)

## Goal

The household can analyze and manage real rental properties end to end while
honoring `#21`'s read-first layout: the **Rental** tab (`#tab-rental`) is a
pure reading and analysis dashboard (landlord KPIs, P&L and expense charts,
read-only Property Manager statement and Scheduled Fixed Cost summaries, the
Rental Transactions ledger, and a Year-End IRS Schedule E report), while all
rental data-entry workflows (Property Manager PDF/CSV statement import and
line-item editing, Rental Property Config, Recurring & Annual Fixed Costs CRUD,
and Direct Rental Entry logging) live in the consolidated **Data & Settings**
tab (`#tab-backup`). Rent deposits and property expenses categorized on
Checking, Savings, and Credit Card accounts flow into the property automatically
alongside direct entries, monthly Property Manager statements (with a manual
line-item fallback) reconcile against Checking owner draws without
double-counting, recurring and annual fixed costs smooth monthly cash flow and
yields between bills, and the Year-End IRS Schedule E summary exports cleanly to
CSV or print for tax prep. This also exposes clean, USD-converted monthly NOI
and net rental cash flow so Issue #5 (*Count net rental income as retirement
income*) can consume it directly.

## Non-goals

- No changes to `database.DEFAULT_CATEGORIES` (preserves the exact 15 default
  categories verified by Spec 063 acceptance tests; users create custom rental
  categories such as `Rental Income` and `Property Tax` via existing
  `POST /api/categories` or inline category entry).
- No changes to `scripts/seed_demo_db.py` (preserves exact demo income,
  spending, and net worth figures verified by Specs 014, 015, and 020).
- No changes to `classify_transaction`, `/api/spending/baseline`,
  `/api/cashflow`, or `/api/home` (see "Planner's choices the owner can
  change").
- No changes to the Retirement projection engine (`Issue #5` handles automatic
  retirement integration next); only the existing frontend `useRentalIncome()`
  button is updated to read the new `monthly_net_cash_flow_usd` field instead of
  the undefined `summary.net_profit` field.
- No IRS Form 1040 Schedule E e-filing, MACRS depreciation calculator (Line 18),
  passive-activity loss limits (Form 8582), or multi-unit sub-ledgers within a
  single `real_estate` account.
- No external OCR, cloud PDF API, or CDN scripts (offline-first `pdfplumber`
  extraction plus manual line-item fallback).
- No changes to `.github/` or `scripts/check_pipeline.py`.

### Overlap with `#21` (Reading layout & Data & Settings)

Issue #73 builds directly on Issue #21 (*Reading layout: accounts sidebar and a
separate data-entry page*) and follows its UI architecture and sequencing:

- **Sequencing:** Merge `#21` into `main` first (and bring
  `feat/073-rental-tab-overhaul` up to date with `main`) before Stage 4 Build
  so `#73` extends `#21`'s existing `#tab-backup`, `#data-settings-nav`,
  `openDataSettingsSection`, `loadAccountsSidebar`, `formatWholeMoney`,
  `formatExactMoney`, and `tabular-nums` CSS directly without merge conflicts.
- **Read-first separation:** `#tab-rental` contains **only** reading and
  analysis surfaces (with lightweight inline reading/triage controls matching
  `#21`'s pattern on Spending: the per-month `Gross Statement` ↔ `Net Bank`
  mode toggle, direct-entry Delete, and multi-property Assign Property
  dropdown). All rental data-entry forms (`#rental-pm-import-card`,
  `#rental-config-card`, `#rental-fixed-costs-card`, `#rental-direct-entry-card`)
  live inside `#tab-backup` (**Data & Settings**), reachable in 1 click via the
  **Rental** pill in `#data-settings-nav` or from **Manage Rental Data &
  Statements →** and section links on `#tab-rental`.
- **Print isolation (`#30` & `#21`):** Every rental card placed inside
  `#tab-backup` carries `class="no-print"` so default `window.print()` still
  prints **only** `#plan-report-card` with zero form leakage. Clicking **Print
  Schedule E** on `#tab-rental` toggles `body.printing-schedule-e` around
  `window.print()` to print only `#rental-schedule-e-card` cleanly in light
  mode while keeping `#accounts-sidebar`, `#sidebar-toggle-btn`, `#tab-backup`,
  and Spec 008 mobile navigation hidden.
- **Unified number formatting (`#21`):** Rental KPI cards and chart y-axis
  ticks/tooltips use `#21`'s `formatWholeMoney` (and dual native/USD
  `formatDualNativePrimary(..., { decimals: 0 })` for non-USD properties).
  Rental Transactions ledger rows, PM statement line-item amounts, Fixed Costs
  tables, and IRS Schedule E rows use `#21`'s `formatExactMoney` with
  `font-variant-numeric: tabular-nums`. Negative values everywhere place
  ASCII `-` before the currency symbol (`-$1,234` / `-$1,234.56`, never
  `$-1,234` and never Unicode minus `−$1,234`).
- **Sidebar & state freshness (`#21`):** Saving any rental config, PM
  statement, fixed cost, or direct entry inside `#tab-backup` refreshes Rental
  tab state cleanly and calls `loadAccountsSidebar()` when applicable so the
  desktop sidebar and Rental dashboard never display stale data.

## Acceptance criteria

"API and data changes" specifies the exact schema, validation rules, HTTP status
codes, category-recognition sets, reconciliation rules, KPI formulas, and
response shapes. Every `/api/rental/*` endpoint requires an authenticated
session (`401` when signed out).

### API (stage 3 writes the acceptance tests for these)

1. **Given** an authenticated client with a `real_estate` account (`"Austin Rental"`),
   a `checking` account, a `savings` account, and a `credit` account, **when**
   the database holds transactions in `2026` consisting of:
   - a `checking` deposit of `+$2,200.00` (`"Rental Income"`),
   - a `savings` deposit of `+$100.00` (`"Rent Income"`),
   - a `checking` outflow of `-$300.00` (`"Property Tax"`),
   - a `checking` outflow of `-$150.00` (`"HOA"`),
   - a `checking` outflow of `-$1,200.00` (`"Rental Mortgage"`),
   - a `credit` charge of `+$250.00` (`"Repairs & Maintenance"`) and a `credit`
     refund of `-$50.00` (`"Repairs & Maintenance"`),
   - a direct entry on `"Austin Rental"` of `-$75.00` (`"Insurance"`),
   - household transactions on `checking`/`credit` categorized as `"Income"`
     (`+$6,000.00`), `"Utilities"` (`-$200.00`), `"Insurance"` (`-$180.00`),
     `"Rent/Mortgage"` (`-$2,400.00`), and `"Groceries"` (`+$120.00`),
   **then** `GET /api/rental/summary?account_id={rental_id}&year=2026` returns
   200 with:
   - `ytd_income == 2300.0` (only the checking + savings rental income),
   - `actual_operating_expenses == 725.0` (`300 + 150 + 200 + 75`; credit card
     charge minus refund nets to `200.0`, direct entry `75.0` included once),
   - `actual_mortgage_payments == 1200.0`,
   - `ytd_expenses == 1925.0` and `ytd_net_profit == 375.0`,
   - none of the five household transactions appear in `transactions`, and
   - every auto-linked item in `transactions` carries `source == "auto_linked"`,
     `account_name`, `account_type`, `schedule_e_line`, and signed
     `rental_impact` (`+` income, `-` expense), while direct entries carry
     `source == "direct"`.
   **When** the session cookie is cleared, **then** all `/api/rental/*`
   endpoints return `401`.

2. **Given** an authenticated client with two `real_estate` accounts
   (`"Home"` and `"Austin Rental"`) and a `checking` account with two
   `2026-03` transactions (`+$2,400.00` `"Rental Income"` and `-$400.00`
   `"Custom Landscaping"`), **when** the client posts `/api/rental/config` for
   `"Home"` with `auto_link_transactions: false` and for `"Austin Rental"` with
   `auto_link_transactions: true`, `cash_invested: 90000.0`, and
   `property_address: "123 Oak Ln, Austin, TX"`, **then**:
   - `GET /api/rental/config?account_id={austin_id}` returns the saved
     `cash_invested`, `auto_link_transactions is True`, and `property_address`,
   - `GET /api/rental/summary?account_id={home_id}&year=2026` returns
     `ytd_income == 0.0` (does not auto-pull the checking deposit),
   - `GET /api/rental/summary?account_id={austin_id}&year=2026` returns
     `ytd_income == 2400.0` (auto-pulls the unassigned deposit) and excludes
     `"Custom Landscaping"`,
   - **when** the client calls `PUT /api/rental/transactions/{landscaping_tx_id}/property`
     with `{"property_account_id": home_id}`, **then** `"Custom Landscaping"`
     appears in `"Home"`'s summary (`actual_operating_expenses == 400.0`, even
     though `"Home"` has `auto_link_transactions: false`) and not in `"Austin Rental"`,
   - **when** the client assigns the `+$2,400.00` `"Rental Income"` deposit to
     `"Home"` via `PUT /api/rental/transactions/{rent_tx_id}/property`, **then**
     it moves out of `"Austin Rental"` (`ytd_income == 0.0`) and into `"Home"`
     (`ytd_income == 2400.0`); calling with `{"property_account_id": null}`
     unassigns it back to automatic matching, and
   - calling `PUT /api/rental/transactions/999999/property` returns `404`,
     assigning to a non-existent `property_account_id` returns `404`, and
     assigning to a `checking` account ID returns `400`.

3. **Given** an authenticated client with a `real_estate` account and a
   `checking` account holding a `2026-03-10` `"Rental Income"` deposit of
   `+$2,400.00`:
   - **when** the client uploads a PDF Property Manager statement via
     `POST /api/rental/pm-statements/parse?account_id={rental_id}` whose text
     declares `"Statement Period: March 2026"`, `"Monthly Rent $2,800.00"`,
     `"Pet Rent $50.00"`, `"Management Fee (10%) -$285.00"`,
     `"Plumbing Repair -$165.00"`, and `"Owner Draw $2,400.00"`, **then** the
     response is `200`, writes no database rows, detects `month == "2026-03"`,
     returns `gross_rent == 2850.0`, `total_expenses == 450.0`,
     `owner_draw == 2400.0`, classifies the fee as `schedule_e_line == "management_fees"`
     and the plumbing line as `schedule_e_line == "repairs"` (never including
     `Owner Draw` as an expense line), and lists the `$2,400.00` checking
     deposit in `candidate_bank_transactions` with `exact_amount_match is True`;
   - **when** the client uploads a CSV PM statement with columns
     `Date,Description,Type,Amount` containing rent, management fee, repair, and
     owner draw rows, **then** `POST /api/rental/pm-statements/parse` returns
     `200` with the same normalized preview structure;
   - **when** the client uploads a valid PDF whose layout yields zero
     recognized line items, **then** `POST /api/rental/pm-statements/parse`
     still returns `200` with `lines == []` and a non-empty `warnings` list
     directing manual entry;
   - **when** the client uploads corrupt non-PDF bytes as `.pdf` or an
     unsupported extension such as `.txt`, **then** the endpoint returns `400`.

4. **Given** an authenticated client and a `real_estate` account, **when** it
   submits a manual PM statement via `POST /api/rental/pm-statements` for
   `month: "2026-03"` with income and expense lines (`gross_rent == 2850.0`,
   `total_expenses == 450.0`), **then**:
   - the response is `200` with a positive `id`, `accounting_mode == "gross_statement"`,
     `gross_rent == 2850.0`, `total_expenses == 450.0`, and
     `net_owner_draw == 2400.0`,
   - `GET /api/rental/pm-statements?account_id={rental_id}&year=2026` returns
     the statement with its lines,
   - posting another statement for the same `(account_id, "2026-03")` without
     `replace: true` returns `409`, whereas posting with `replace: true` returns
     `200` and atomically replaces the prior statement and its lines,
   - `PATCH /api/rental/pm-statements/{id}` updates `notes`, `owner_draw`, or
     `lines` and persists the change,
   - `DELETE /api/rental/pm-statements/{id}` returns `200` `{"status": "ok"}`
     and removes both the statement and its lines, and
   - invalid inputs (malformed `month`, empty `lines`, negative line `amount`,
     or unknown `schedule_e_line`) return `422`.

5. **Given** an authenticated client with a `real_estate` account and a
   `checking` account containing a `+$2,400.00` `"Rental Income"` deposit on
   `2026-04-02` (cross-month ACH payout for March) plus a `-$150.00` `"HOA"`
   payment on `2026-03-05`:
   - **when** the client creates a `2026-03` PM statement via
     `POST /api/rental/pm-statements` with `gross_rent: 2850.0` (income line),
     `management_fees: 285.0`, `repairs: 165.0`, and `owner_draw: 2400.0`
     (leaving `reconciled_transaction_id` omitted so `auto_reconcile` runs),
     **then** the saved statement auto-links `reconciled_transaction_id` to the
     `2026-04-02` checking deposit;
   - **when** the client requests `GET /api/rental/summary?account_id={rental_id}&year=2026`,
     **then** in default `gross_statement` mode: `ytd_income == 2850.0` (not
     `5250.0`), `actual_operating_expenses == 600.0` (`285 + 165 + 150` direct
     HOA), `ytd_net_profit == 2250.0`, and the `2026-04-02` checking deposit
     appears in `transactions` with `excluded_from_totals is True` and
     `reconciled_by_pm_statement_id == statement.id`;
   - **when** another `+$2,400.00` `"Rental Income"` checking deposit exists in
     `2026-03` and `reconciled_transaction_id` is explicitly cleared to `null`
     while `accounting_mode` stays `"gross_statement"`, **then** that same-month
     checking deposit is still suppressed (`excluded_from_totals is True`,
     `exclusion_reason == "superseded_by_pm_statement"`) so rent is never
     double-counted;
   - **when** the client calls `PATCH /api/rental/pm-statements/{id}` with
     `{"accounting_mode": "net_bank"}`, **then** `GET /api/rental/summary`
     counts the reconciled checking deposit as income (`ytd_income` includes
     `$2,400.00`), excludes the PM statement's income and expense lines, and
     still counts the direct `-$150.00` HOA payment.

6. **Given** an authenticated client and a `real_estate` account, **when** it
   creates four fixed costs via `POST /api/rental/fixed-costs`:
   - `"County Property Tax"`: `$3,600.00`, `frequency: "annual"`,
     `category: "Property Tax"`, `schedule_e_line: "taxes"`, `is_mortgage: false`,
   - `"Landlord Insurance"`: `$600.00`, `frequency: "semi_annual"`,
     `category: "Property Insurance"`, `schedule_e_line: "insurance"`,
     `is_mortgage: false`,
   - `"Quarterly Water"`: `$150.00`, `frequency: "quarterly"`,
     `category: "Rental Utilities"`, `schedule_e_line: "utilities"`,
     `is_mortgage: false`,
   - `"Rental Mortgage P&I"`: `$1,400.00`, `frequency: "monthly"`,
     `category: "Rental Mortgage"`, `schedule_e_line: "mortgage_interest"`,
     `is_mortgage: true`, `interest_portion: 1050.0`,
   **then**:
   - `GET /api/rental/fixed-costs?account_id={rental_id}` returns all four with
     exact `monthly_equivalent` (`300.0`, `100.0`, `50.0`, `1400.0`) and
     `annual_amount` (`3600.0`, `1200.0`, `600.0`, `16800.0`),
   - `PATCH /api/rental/fixed-costs/{id}` updates `amount`, `active`, or
     `interest_portion` and recomputes `monthly_equivalent` / `annual_amount`,
   - `DELETE /api/rental/fixed-costs/{id}` removes the row (`200` `{"status": "ok"}`),
   - invalid requests (`amount <= 0`, `interest_portion < 0`,
     `interest_portion > amount`, invalid `frequency`, invalid `schedule_e_line`,
     or `effective_end < effective_start`) return `422`.

7. **Given** an authenticated client with a `real_estate` account valued at
   `$400,000.00` (latest net worth snapshot), `cash_invested: 80000.0`, three
   months (`2026-01`, `2026-02`, `2026-03`) of `+$2,500.00` checking
   `"Rental Income"`, `-$250.00/mo` `"Property Management Fee"`, one `-$300.00`
   `"Repairs & Maintenance"` charge in `2026-02`, and active fixed costs of
   Property Tax `$3,600/annual`, Property Insurance `$1,200/annual`, HOA
   `$150/monthly`, and Mortgage P&I `$1,400/monthly` (`is_mortgage: true`,
   `interest_portion: 1050.0`):
   - **when** the client calls `GET /api/rental/summary?account_id={rental_id}&year=2026`,
     **then**:
     - `ytd_income == 7500.0`, `actual_operating_expenses == 1050.0`,
       `actual_mortgage_payments == 0.0`, `ytd_expenses == 1050.0`,
     - `annualized_gross_rent == 30000.0`,
     - `annualized_operating_expenses == 10800.0` (`3000` PM fee + `1200`
       repairs annualized + `6600` scheduled operating fixed costs),
     - `annualized_noi == 19200.0` (`30000 - 10800`; mortgage excluded from NOI),
     - `annualized_mortgage == 16800.0`,
     - `annualized_net_cash_flow == 2400.0` (`19200 - 16800`),
     - `monthly_noi == 1600.0` and `monthly_net_cash_flow == 200.0`,
     - `cap_rate_pct == 4.8` (`19200 / 400000 * 100`),
     - `cash_on_cash_return_pct == 3.0` (`2400 / 80000 * 100`),
     - `monthly_cashflow` has 3 entries (`2026-01`, `2026-02`, `2026-03`), each
       including `income`, `operating_expenses`, `mortgage`, `expenses`, `noi`,
       `net`, `scheduled_operating`, `scheduled_mortgage`, `normalized_expenses`,
       and `normalized_net`;
   - **when** an actual `-$3,600.00` checking `"Property Tax"` bill is logged on
     `2026-03-15`, **then** `actual_operating_expenses` rises to `4650.0`, while
     `annualized_operating_expenses` stays `10800.0`, `annualized_noi` stays
     `19200.0`, and `cap_rate_pct` stays `4.8` (no double-counting of Property
     Tax against its fixed-cost schedule);
   - **when** `cash_invested` is cleared to `null`, **then**
     `cash_on_cash_return_pct is None`.

8. **Given** an authenticated client with a `EUR` FX rate of `1.10`, a `EUR`
   `real_estate` account (`"EU Rental Flat"`, snapshot `€300,000.00`), and a
   `USD` `checking` account, **when** `"EU Rental Flat"` has direct `2026-02`
   entries of `+€2,000.00` (`"Rental Income"`) and `-€500.00`
   (`"Rental Property Expenses"`), **then** `GET /api/rental/summary` returns
   exact Spec 007 backward-compatible figures (`currency == "EUR"`,
   `fx_rate_to_usd == 1.1`, `ytd_income == 2000.0`, `ytd_income_usd == 2200.0`,
   `ytd_expenses == 500.0`, `ytd_expenses_usd == 550.0`,
   `ytd_net_profit == 1500.0`, `ytd_net_profit_usd == 1650.0`,
   `gross_rental_yield_pct == 8.0`, `net_rental_yield_pct == 6.0`,
   `cap_rate_pct == 6.0`). **When** an auto-linked `USD` checking expense of
   `-$110.00` (`"Property Tax"`) is added in `2026-02`, **then** it converts to
   `€100.00` in property currency (`ytd_expenses == 600.0`,
   `ytd_expenses_usd == 660.0`), and `GET /api/rental/schedule-e` reports
   Line 16 Taxes `actual == 100.0` and `actual_usd == 110.0`.

9. **Given** an authenticated client with a `real_estate` account having
   `2026` income and expenses across direct entries, auto-linked checking/credit
   entries, a `gross_statement` PM statement (with a reconciled checking deposit
   that must not be double-counted), a `-$1,400.00` checking `"Rental Mortgage"`
   payment, and an active mortgage fixed cost (`amount: 1400.0`,
   `interest_portion: 1050.0`) plus an annual `"Property Insurance"` fixed cost
   (`$1,200.00`, with `$0` actual paid yet):
   - **when** the client calls
     `GET /api/rental/schedule-e?account_id={rental_id}&year=2026`, **then**
     the response is `200` with `rents_received` (Line 3) matching reconciled
     gross rent, `lines` containing all 13 standard IRS Schedule E expense lines
     in official order (`advertising` Line 5 through `other` Line 19),
     Line 12 (`mortgage_interest`) prorated to `actual == 1050.0` (not `1400.0`),
     Line 9 (`insurance`) having `actual == 0.0`, `scheduled_annual == 1200.0`,
     and `effective == 0.0`, `total_expenses == sum(effective)`, and
     `net_rental_income == round(rents_received - total_expenses, 2)`;
   - **when** the client calls the same endpoint with
     `include_scheduled_fallback=true`, **then** Line 9 (`insurance`) reports
     `effective == 1200.0` (while lines with `actual > 0` keep their `actual`
     value) and `total_expenses` / `net_rental_income` reflect the fallback;
   - **when** the mortgage fixed cost has `interest_portion: null` (or is
     deleted), **then** Line 12 reports `actual == 1400.0` and `warnings`
     includes an advisory referencing Form 1098 / interest portion.

10. **Given** the same property and `2026` Schedule E data, **when** the client
    calls `GET /api/rental/schedule-e/export?account_id={rental_id}&year=2026`,
    **then** the response is `200` with `Content-Type: text/csv; charset=utf-8`
    and a `Content-Disposition` attachment filename matching
    `schedule-e-.*-2026\.csv`, its parsed CSV rows include Line 3
    (`Rents received`), all 13 expense lines (Line 5 through Line 19), Line 20
    (`Total expenses`), and Line 21 (`Net rental income / (loss) before depreciation`)
    with amounts matching `GET /api/rental/schedule-e`, and if the property name
    or notes contain a spreadsheet formula prefix (`=`, `+`, `-`, `@`), the
    exported cell is prefixed with `'` via `_sanitize_csv_cell`.

### Document, stylesheet & script contract (stage 3 tests via `GET /`)

11. **Given** `GET /` returns 200 HTML, **when** `#tab-rental`, `#tab-backup`,
    the inline `<style>`, and the inline `<script>` are inspected, **then**:
    - `#tab-rental` contains `#rental-account`, `#rental-year`, a 1-click jump
      button `#rental-manage-data-btn` (labeled `Manage Rental Data & Statements →`
      calling `openRentalDataSettings`), the landlord KPI elements
      (`#rental-income`, `#rental-opex`, `#rental-noi`, `#rental-net-cashflow`,
      `#rental-value`, `#rental-cap-rate`, `#rental-coc-return`,
      `#rental-gross-yield`, `#rental-net-yield`), `#rental-expense-chart` and
      `#rental-cashflow-chart` inside `.chart-scroll-wrap > .chart-scroll-inner`,
      read-only summary cards `#rental-pm-summary-card` and
      `#rental-fixed-costs-summary-card`, the Rental Transactions ledger
      (`#rental-txn-tbody`), and `#rental-schedule-e-card`;
    - `#tab-rental` does **not** contain `#rental-config-form`,
      `#rental-txn-form`, `#rental-pm-import-card`, `#rental-pm-editor`,
      `#rental-fixed-costs-card`, or `#rental-fixed-cost-form`;
    - `#tab-backup` (**Data & Settings**) contains:
      - `#data-settings-nav` with a **Rental** pill button jumping to the
        Rental data-entry section;
      - `#rental-data-selector-card` (class `no-print`, containing
        `#rental-data-account`),
      - `#rental-pm-import-card` (class `no-print`, containing PM PDF/CSV
        upload, Parse PM Statement, Manual PM Entry, `#rental-pm-editor`,
        Checking deposit reconciliation selector, and saved statements list),
      - `#rental-config-card` (class `no-print`, containing `#rental-config-form`),
      - `#rental-fixed-costs-card` (class `no-print`, containing
        `#rental-fixed-cost-form` and the fixed-costs management table),
      - `#rental-direct-entry-card` (class `no-print`, containing
        `#rental-txn-form` with a recognized rental category `<datalist>`);
      - `#plan-report-card` still does **not** carry class `no-print` and has
        no `no-print` ancestor inside `#tab-backup`;
    - the inline `<script>` defines `openRentalDataSettings` (delegating to
      `#21`'s `openDataSettingsSection`), keeps `#rental-account` and
      `#rental-data-account` synchronized, uses `formatWholeMoney` (never
      `$-...`) for rental KPIs and chart axes/tooltips, uses `formatExactMoney`
      for rental transactions, fixed-cost tables, PM line items, and Schedule E
      rows, and refreshes rental state (and `loadAccountsSidebar()` where
      applicable) after saving rental data;
    - the inline `<style>` scopes `@media print` for `body.printing-schedule-e`
      so only `#rental-schedule-e-card` prints when invoked, while default
      `@media print` continues hiding `.no-print` cards and `#accounts-sidebar`
      and printing only `#plan-report-card`.

### UI (stage 6 verifies these against the running app on demo data)

12. **Given** an authenticated user on the **Rental** tab (`#tab-rental`) with
    a `real_estate` account selected, **when** the page loads, **then**:
    - the top bar displays the property selector (`#rental-account`), year
      picker (`#rental-year`), and 1-click **"Manage Rental Data & Statements →"**
      button (`#rental-manage-data-btn`), and `#tab-rental` contains **zero**
      data-entry forms (no `#rental-config-form`, `#rental-txn-form`, PM
      statement upload/editor, or fixed-cost add/edit form);
    - the landlord KPI cards display **Gross Rent**, **Operating Expenses**,
      **NOI**, **Net Cash Flow (after mortgage)**, **Property Value**,
      **Cap Rate**, **Cash-on-Cash Return**, and **Gross/Net Yield** formatted
      in whole dollars via `formatWholeMoney` with ASCII `-` before `$` (never
      `$-1,234`, and dual native/USD display for non-USD properties);
    - `#rental-expense-chart` and `#rental-cashflow-chart` remain inside their
      Spec 008 `.chart-scroll-wrap > .chart-scroll-inner` wrappers and render
      the expense breakdown and Monthly P&L (with whole-dollar y-axis ticks /
      tooltips and an **Actual / Normalized** toggle when fixed costs exist);
    - read-only **Property Manager Statements** (`#rental-pm-summary-card`) and
      **Scheduled Fixed Costs** (`#rental-fixed-costs-summary-card`) summaries
      each provide a 1-click link into the matching section of **Data &
      Settings** (`#tab-backup`);
    - clicking **"Use net rental income"** on the **Retirement** tab populates
      `#ret-other-income` with the rounded `monthly_net_cash_flow_usd` integer
      (never `NaN`).

13. **Given** an authenticated user clicking **"Manage Rental Data &
    Statements →"** on `#tab-rental` (or the **Rental** pill in
    `#data-settings-nav` on **Data & Settings**), **when** they open
    `#rental-pm-import-card` in `#tab-backup` (with `#rental-data-account`
    pre-selected to the active property) and upload a PM statement PDF or CSV
    (or click **Manual PM Entry**), **then**:
    - `#rental-pm-editor` opens pre-populated with parsed lines (or blank
      starter rows in manual mode), allows adding/editing/removing income and
      expense lines and selecting a matching Checking deposit to reconcile,
      saves via `POST /api/rental/pm-statements`, and lists the saved statement
      with Edit and Delete actions inside `#rental-pm-import-card`;
    - returning to `#tab-rental` immediately shows the saved statement in the
      read-only **Property Manager Statements** summary
      (`#rental-pm-summary-card`) with its linked deposit badge and a working
      per-month **Gross Statement / Net Bank** toggle that refreshes KPIs,
      charts, and Schedule E without reloading the page.

14. **Given** an authenticated user in **Data & Settings** (`#tab-backup`),
    **when** they switch properties via `#rental-data-account`, save
    `#rental-config-form` inside `#rental-config-card` (Monthly Rent, Purchase
    Price, Cash Invested, Property Address, Auto-link toggle, Notes), add /
    edit / pause / delete recurring or annual fixed costs in
    `#rental-fixed-costs-card`, or log a direct rental entry via
    `#rental-txn-form` in `#rental-direct-entry-card`, **then**:
    - `#rental-data-account` and `#rental-account` remain synchronized across
      multi-property households;
    - `#rental-fixed-costs-card` displays billing amount, frequency, monthly
      accrual, and annual total in exact cents with `tabular-nums`, and saving
      any config, fixed cost, or direct entry updates `#tab-rental`'s KPIs,
      Monthly P&L chart, read-only **Scheduled Fixed Costs** summary
      (`#rental-fixed-costs-summary-card`), transactions ledger, and Schedule E
      cleanly (and refreshes `#accounts-sidebar` via `loadAccountsSidebar()`
      when applicable) without reloading the page.

15. **Given** an authenticated user on `#tab-rental` with auto-linked
    bank/card transactions, direct entries, and a reconciled PM statement,
    **then**:
    - the **Rental Transactions** table shows source account badges (`Direct`,
      `Checking`, `Credit`, etc.), Schedule E line tags, `Reconciled (Excluded)`
      / `Superseded by PM` badges on excluded bank deposits, a Delete action for
      direct entries, a Property selector when two or more `real_estate`
      accounts exist, and exact-cent amounts formatted via `formatExactMoney`
      with `tabular-nums` (ASCII `-` before `$`);
    - the **Year-End IRS Schedule E** card (`#rental-schedule-e-card`) renders
      Line 3, all 13 expense lines (Lines 5–19), Line 20, and Line 21 with
      Actual and Scheduled columns in exact cents (`formatExactMoney`,
      `tabular-nums`), a checkbox for `Include scheduled fixed costs for lines
      with $0 actuals`, a working **Download Schedule E CSV** button, and a
      **Print Schedule E** button whose `@media print` styling
      (`body.printing-schedule-e`) prints only `#rental-schedule-e-card` in
      clean light mode;
    - default `@media print` on `#tab-backup` hides every `.no-print` rental
      data-entry card (plus `#accounts-sidebar` and `#sidebar-toggle-btn`) so
      only Spec 030's `#plan-report-card` prints, while preserving Spec 008's
      hidden mobile navigation rules.

## API and data changes

### Database schema & migrations (`backend/database.py`)

Add the following new columns and tables to `SCHEMA` and run idempotent
migrations inside `init_db()` (checking `PRAGMA table_info` before
`ALTER TABLE`, matching existing `_migrate_*` helpers):

1. **Extend `rental_config`** (idempotent migration `_migrate_rental_config_columns`):
   - `cash_invested REAL DEFAULT NULL` — total cash invested (down payment +
     closing costs + initial rehab), denominator for Cash-on-Cash Return.
   - `auto_link_transactions INTEGER NOT NULL DEFAULT 1` — `1` to automatically
     include unassigned checking/savings/credit transactions with recognized
     rental categories; `0` to include only direct entries, PM statements, and
     explicitly assigned transactions.
   - `property_address TEXT DEFAULT NULL` — optional street address printed on
     the Year-End IRS Schedule E summary.

2. **New table `rental_transaction_assignments`**:
   ```sql
   CREATE TABLE IF NOT EXISTS rental_transaction_assignments (
       transaction_id INTEGER PRIMARY KEY,
       property_account_id INTEGER NOT NULL,
       FOREIGN KEY (transaction_id) REFERENCES transactions (id) ON DELETE CASCADE,
       FOREIGN KEY (property_account_id) REFERENCES accounts (id) ON DELETE CASCADE
   );
   CREATE INDEX IF NOT EXISTS idx_rental_tx_assign_property
       ON rental_transaction_assignments (property_account_id);
   ```
   Explicitly assigns any `checking`, `savings`, or `credit` transaction to a
   specific `real_estate` account. Once assigned, the transaction appears only
   in that property's summary (never in other properties).

3. **New table `rental_fixed_costs`**:
   ```sql
   CREATE TABLE IF NOT EXISTS rental_fixed_costs (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       account_id INTEGER NOT NULL,
       name TEXT NOT NULL,
       category TEXT NOT NULL,
       schedule_e_line TEXT NOT NULL,
       amount REAL NOT NULL CHECK (amount > 0),
       frequency TEXT NOT NULL CHECK (frequency IN ('monthly', 'quarterly', 'semi_annual', 'annual')),
       is_mortgage INTEGER NOT NULL DEFAULT 0,
       interest_portion REAL DEFAULT NULL,
       effective_start TEXT DEFAULT NULL,
       effective_end TEXT DEFAULT NULL,
       active INTEGER NOT NULL DEFAULT 1,
       notes TEXT DEFAULT NULL,
       created_at TEXT NOT NULL,
       FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
   );
   CREATE INDEX IF NOT EXISTS idx_rental_fixed_costs_account
       ON rental_fixed_costs (account_id);
   ```

4. **New tables `rental_pm_statements` and `rental_pm_statement_lines`**:
   ```sql
   CREATE TABLE IF NOT EXISTS rental_pm_statements (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       account_id INTEGER NOT NULL,
       month TEXT NOT NULL,
       manager_name TEXT DEFAULT NULL,
       source_filename TEXT DEFAULT NULL,
       accounting_mode TEXT NOT NULL DEFAULT 'gross_statement'
           CHECK (accounting_mode IN ('gross_statement', 'net_bank')),
       owner_draw REAL DEFAULT NULL,
       reconciled_transaction_id INTEGER DEFAULT NULL,
       notes TEXT DEFAULT NULL,
       created_at TEXT NOT NULL,
       FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE,
       FOREIGN KEY (reconciled_transaction_id) REFERENCES transactions (id) ON DELETE SET NULL,
       UNIQUE (account_id, month)
   );
   CREATE INDEX IF NOT EXISTS idx_rental_pm_statements_account_month
       ON rental_pm_statements (account_id, month);

   CREATE TABLE IF NOT EXISTS rental_pm_statement_lines (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       statement_id INTEGER NOT NULL,
       line_type TEXT NOT NULL CHECK (line_type IN ('income', 'expense')),
       date TEXT DEFAULT NULL,
       description TEXT NOT NULL,
       category TEXT NOT NULL,
       schedule_e_line TEXT DEFAULT NULL,
       amount REAL NOT NULL CHECK (amount >= 0),
       FOREIGN KEY (statement_id) REFERENCES rental_pm_statements (id) ON DELETE CASCADE
   );
   CREATE INDEX IF NOT EXISTS idx_rental_pm_lines_statement
       ON rental_pm_statement_lines (statement_id);
   ```

No changes to `DEFAULT_CATEGORIES`, `accounts`, or `transactions`.

### Canonical category recognition & IRS Schedule E mapping (`backend/main.py`)

Define these exact constants and helpers in `backend/main.py`:

1. **13 IRS Schedule E expense lines** (`SCHEDULE_E_LINES`, ordered):
   | `key` | `irs_line` | `label` |
   |---|---|---|
   | `advertising` | `Line 5` | `Advertising` |
   | `auto_travel` | `Line 6` | `Auto and travel` |
   | `cleaning_maintenance` | `Line 7` | `Cleaning and maintenance` |
   | `commissions` | `Line 8` | `Commissions` |
   | `insurance` | `Line 9` | `Insurance` |
   | `legal_professional` | `Line 10` | `Legal and other professional fees` |
   | `management_fees` | `Line 11` | `Management fees` |
   | `mortgage_interest` | `Line 12` | `Mortgage interest paid to banks, etc.` |
   | `repairs` | `Line 14` | `Repairs` |
   | `supplies` | `Line 15` | `Supplies` |
   | `taxes` | `Line 16` | `Taxes` |
   | `utilities` | `Line 17` | `Utilities` |
   | `other` | `Line 19` | `Other` |

2. **Recognized auto-link categories on `checking`, `savings`, and `credit`
   accounts** (matched case-insensitively on `category.strip().lower()`):
   - **Rental income** (checking & savings only; ignored on credit):
     `rental income`, `rent income`, `property rent`
   - **Rental operating expenses** (checking, savings, credit):
     - `rental property`, `rental property expenses`, `rental expense`, `rental expenses` -> `other` (group `rental_other`)
     - `property tax`, `property taxes`, `rental property tax` -> `taxes` (group `property_tax`)
     - `property insurance`, `rental insurance`, `landlord insurance` -> `insurance` (group `property_insurance`)
     - `hoa`, `hoa dues`, `hoa fees`, `rental hoa` -> `other` (group `hoa`)
     - `repairs & maintenance`, `repairs and maintenance`, `rental repairs` -> `repairs` (group `repairs`)
     - `cleaning & maintenance`, `cleaning and maintenance`, `rental cleaning` -> `cleaning_maintenance` (group `cleaning`)
     - `property management fee`, `property management`, `management fee`, `management fees`, `pm fee` -> `management_fees` (group `management_fee`)
     - `rental advertising` -> `advertising` (group `advertising`)
     - `rental auto & travel`, `rental auto/travel` -> `auto_travel` (group `auto_travel`)
     - `rental commissions`, `leasing commission` -> `commissions` (group `commissions`)
     - `rental legal & professional`, `rental legal` -> `legal_professional` (group `legal`)
     - `rental supplies` -> `supplies` (group `supplies`)
     - `rental utilities` -> `utilities` (group `utilities`)
   - **Rental debt service / mortgage** (`is_mortgage = True`):
     - `rental mortgage` -> `mortgage_interest` (group `mortgage`; full P&I, prorated on Schedule E if `interest_portion` is configured)
     - `rental mortgage interest` -> `mortgage_interest` (group `mortgage`; 100% deductible interest on Schedule E)
   - Household categories (`Income`, `Utilities`, `Insurance`, `Rent/Mortgage`,
     `Travel`, `Groceries`, `Fees/Interest`, `Transfer`, `Uncategorized`, etc.)
     are **never** auto-linked from bank/card accounts.

3. **Direct entries on the `real_estate` account** (`t.account_id == account_id`):
   - Always included (positive = income, negative = expense).
   - Map expense categories to Schedule E lines using the full map above PLUS
     short property-scoped aliases: `insurance` -> `insurance`, `taxes`/`tax` ->
     `taxes`, `utilities` -> `utilities`, `repairs`/`maintenance` -> `repairs`,
     `cleaning` -> `cleaning_maintenance`, `advertising` -> `advertising`,
     `auto/travel`/`auto & travel` -> `auto_travel`, `commissions` ->
     `commissions`, `legal`/`legal/professional`/`legal & professional` ->
     `legal_professional`, `supplies` -> `supplies`, `mortgage`/`rent/mortgage`
     -> `mortgage_interest` (`is_mortgage = True`), `mortgage interest` ->
     `mortgage_interest` (`is_mortgage = True`, 100% interest), anything else ->
     `other`.

4. **Sign normalization & multi-currency conversion**:
   - Let `prop_cur = account["currency"] or "USD"`, `prop_rate = rates.get(prop_cur, 1.0)`.
   - For any transaction on account `src_cur` (`src_rate = rates.get(src_cur, 1.0)`):
     - `raw_usd = _convert_usd(t["amount"], src_cur, rates)`
     - `raw_prop = t["amount"] if src_cur == prop_cur else _cents(raw_usd / prop_rate)`
     - Signed `rental_impact` (positive = income, negative = expense):
       - `real_estate`: `+raw_prop` (income if `> 0`, expense if `< 0`).
       - `checking` / `savings`:
         - Rental income category: `+raw_prop` (adds to gross rent; negative reversal reduces gross rent).
         - Rental expense category (or explicitly assigned non-income category): `+raw_prop` (checking outflow `-300` -> `rental_impact = -300`, expense magnitude `300`; refund `+50` -> `rental_impact = +50`, reduces expense by `50`).
       - `credit`:
         - Rental expense category (or explicitly assigned): `-raw_prop` (credit charge `+250` -> `rental_impact = -250`, expense magnitude `250`; credit refund `-50` -> `rental_impact = +50`, reduces expense by `50`).
     - `rental_impact_usd`: exact `_convert_usd` signed equivalent (`_cents(raw_usd)` or `-_cents(raw_usd)` matching `rental_impact` sign).

### Endpoints (`backend/main.py`)

#### 1. `GET /api/rental/config` and `POST /api/rental/config` (extended)
- `RentalConfigIn` adds optional fields with backward-compatible defaults:
  - `cash_invested: Optional[float] = None` (validated `>= 0` when not None; `422` if negative)
  - `auto_link_transactions: bool = True`
  - `property_address: Optional[str] = None` (trimmed, max 200 chars)
- `RentalConfigOut` includes `id`, `account_id`, `monthly_rent`,
  `purchase_price`, `notes`, `cash_invested`, `auto_link_transactions`,
  `property_address`.
- `GET /api/rental/config?account_id=...` returns defaults (`id=0`,
  `auto_link_transactions=True`, all optional fields `None`) if no row exists;
  returns `404` if `account_id` does not exist? (Preserve existing behavior: if
  `account_id` has no config row, return defaults with `id=0`, matching existing
  endpoint; `POST` checks `account_id` exists and returns `404` if not.)

#### 2. `PUT /api/rental/transactions/{transaction_id}/property` (new)
- Request body: `{"property_account_id": Optional[int]}`
- Validates `transaction_id` exists (`404` if not).
- When `property_account_id` is `None`: deletes any row in
  `rental_transaction_assignments` for `transaction_id`.
- When `property_account_id` is an int: validates account exists (`404` if not)
  and `account["type"] == "real_estate"` (`400` `"Target account must be a real_estate account"`
  if not), then upserts `(transaction_id, property_account_id)`.
- Response `200`: `{"transaction_id": int, "property_account_id": Optional[int]}`.

#### 3. Fixed-cost schedule CRUD (new)
- `GET /api/rental/fixed-costs?account_id={id}` -> `list[RentalFixedCostOut]`
  ordered by `is_mortgage ASC, name COLLATE NOCASE ASC, id ASC`. (`404` if
  `account_id` not found.)
- `POST /api/rental/fixed-costs` -> `RentalFixedCostOut` (`200`).
  - Body (`RentalFixedCostIn`): `account_id`, `name` (1..120 chars),
    `category` (1..80 chars), `schedule_e_line` (must be one of the 13 keys in
    `SCHEDULE_E_LINES`), `amount` (`> 0`), `frequency` (`monthly` | `quarterly`
    | `semi_annual` | `annual`), `is_mortgage: bool = False`,
    `interest_portion: Optional[float] = None` (if set: `0 <= interest_portion <= amount`),
    `effective_start: Optional[str] = None` (`YYYY-MM`),
    `effective_end: Optional[str] = None` (`YYYY-MM`; must be `>= effective_start`
    when both set), `active: bool = True`, `notes: Optional[str] = None`.
  - Validation failures return `422`; unknown `account_id` returns `404`.
  - `RentalFixedCostOut` adds `id`, `monthly_equivalent` (`round(amount * cycles / 12, 2)`),
    `annual_amount` (`round(amount * cycles, 2)`), `created_at`.
- `PATCH /api/rental/fixed-costs/{cost_id}` -> `RentalFixedCostOut` (`200`,
  `404` if not found, `422` on invalid values including merged
  `interest_portion > amount` or `effective_end < effective_start`).
- `DELETE /api/rental/fixed-costs/{cost_id}` -> `{"status": "ok"}` (`200`,
  `404` if not found).

#### 4. Property Manager statement parse & CRUD (new)
- `POST /api/rental/pm-statements/parse?account_id={id}&month={optional YYYY-MM}`
  (multipart `file: UploadFile`):
  - Validates `account_id` exists (`404`).
  - Accepts `.pdf` and `.csv` (case-insensitive extension; returns `400` for
    unsupported extensions or unreadable/corrupt PDF/CSV).
  - **PDF parser** (using `pdfplumber`):
    - Extracts text per page; detects `month` from statement period headers
      (`Statement Period: March 2026`, `03/01/2026 - 03/31/2026`, `2026-03`,
      `Mar 2026`) or first dated line, falling back to query `month` hint.
    - Parses lines matching description + dollar amount (`$1,234.56`,
      `-$123.45`, `($123.45)`), skipping total/subtotal/balance headers while
      extracting explicit `Owner Draw` / `Owner Distribution` / `Net Payout` /
      `ACH Distribution` lines into `owner_draw` (never as an expense line).
    - Classifies remaining lines into `income` or `expense` with suggested
      `category` and `schedule_e_line`.
    - Valid PDF with 0 parsed lines returns `200` with `lines: []` and a clear
      manual-entry fallback warning.
  - **CSV parser**:
    - Decodes UTF-8-SIG / Latin-1, reads with `csv.DictReader`, matches flexible
      case-insensitive header names (`date`/`transaction date`,
      `description`/`memo`/`item`/`line item`/`payee`, optional
      `type`/`line_type`/`kind`, optional `category`/`account`, and either
      `amount` or split `income`/`credit` + `expense`/`debit`).
    - Extracts `owner_draw` rows rather than treating them as expenses.
  - Queries `candidate_bank_transactions`: Checking/Savings transactions with a
    recognized rental income category (not assigned to another property and not
    already reconciled to another PM statement) dated within ±7 calendar days of
    the detected `month` (or all current-year deposits if `month` is `None`),
    marking `exact_amount_match: abs(amount_in_prop_cur - owner_draw) <= 0.05`.
  - Response `200` (`PmStatementParseOut`): `account_id`, `month`,
    `manager_name`, `source_filename`, `lines`, `gross_rent`, `total_expenses`,
    `owner_draw`, `candidate_bank_transactions`, `warnings`.
- `GET /api/rental/pm-statements?account_id={id}&year={optional YYYY}` ->
  `list[PmStatementOut]` ordered by `month ASC`.
- `POST /api/rental/pm-statements` -> `PmStatementOut` (`200`):
  - Body (`PmStatementIn`): `account_id`, `month` (`YYYY-MM`), `manager_name`,
    `source_filename`, `accounting_mode` (`gross_statement` | `net_bank`,
    default `gross_statement`), `owner_draw: Optional[float] = None`,
    `reconciled_transaction_id: Optional[int] = None`,
    `auto_reconcile: bool = True`, `replace: bool = False`, `notes`,
    `lines: list[PmStatementLineIn]` (non-empty; each line validates `line_type`,
    non-empty `description`, `amount >= 0`, valid `schedule_e_line` when
    `line_type == 'expense'`).
  - If a statement already exists for `(account_id, month)` and `replace` is
    `False`, returns `409` `"A PM statement already exists for this month"`.
    When `replace` is `True`, replaces the existing statement and lines in one
    transaction.
  - If `reconciled_transaction_id` is provided, verifies it exists (`404` if
    not). If omitted and `auto_reconcile` is `True`, auto-links when exactly one
    unreconciled candidate Checking/Savings rental income deposit within ±7 days
    of `month` matches `net_owner_draw` within `$0.05`.
  - `PmStatementOut` returns `id`, `account_id`, `month`, `manager_name`,
    `source_filename`, `accounting_mode`, `gross_rent`, `total_expenses`,
    `owner_draw` (explicit or computed `round(gross_rent - total_expenses, 2)`),
    `net_owner_draw`, `reconciled_transaction_id`, `reconciled_transaction`
    (optional summary `{id, date, description, account_name, amount, currency}`),
    `notes`, `created_at`, `lines`.
- `PATCH /api/rental/pm-statements/{statement_id}` -> `PmStatementOut` (`200`,
  `404` if not found, `422` on invalid values). Supports partial updates to
  `accounting_mode`, `reconciled_transaction_id` (including explicit `null` to
  unlink), `owner_draw`, `manager_name`, `notes`, and full `lines` replacement.
- `DELETE /api/rental/pm-statements/{statement_id}` -> `{"status": "ok"}`
  (`200`, `404` if not found).

#### 5. `GET /api/rental/summary?account_id={id}&year={YYYY}` (overhauled, backward compatible)
Backed by reusable helper `_compute_rental_summary(conn, account_id, year)` so
Issue #5 can call it directly without HTTP overhead.
- Validates `account_id` exists (`404`) and `year` matches `^\d{4}$` (`422`).
- **Reconciliation & anti-double-counting**:
  1. Load all PM statements for `account_id` across all years where
     `accounting_mode == 'gross_statement'` and `reconciled_transaction_id IS NOT NULL`
     -> `reconciled_tx_map[tx_id] = stmt_id`.
  2. Load `year`'s PM statements for `account_id`:
     - `gross_statement_months = {s["month"]: s["id"] for s in year_stmts if s["accounting_mode"] == "gross_statement"}`.
     - Statements in `gross_statement` mode contribute their `income` and
       `expense` lines to actuals, `expense_by_category`, `monthly_cashflow`,
       and Schedule E.
     - Statements in `net_bank` mode contribute nothing to totals.
  3. For each auto-linked Checking/Savings rental income transaction `t` in `year`:
     - If `t["id"] in reconciled_tx_map`: mark `excluded_from_totals = True`,
       `exclusion_reason = "reconciled_to_pm_statement"`,
       `reconciled_by_pm_statement_id = reconciled_tx_map[t["id"]]`.
     - Else if `t["date"][:7] in gross_statement_months`: mark
       `excluded_from_totals = True`,
       `exclusion_reason = "superseded_by_pm_statement"`,
       `reconciled_by_pm_statement_id = gross_statement_months[t["date"][:7]]`.
     - Otherwise: `excluded_from_totals = False` (counts toward gross rent).
  4. Direct `real_estate` entries and all non-income expense transactions
     (checking/savings/credit) are never suppressed by PM reconciliation.
- **KPI & Fixed-Cost Accrual Math**:
  - `ytd_income` = `gross_rent` = sum of non-excluded income (direct + auto-linked + `gross_statement` PM income lines).
  - `actual_operating_expenses` = sum of non-mortgage expenses (direct + auto-linked + `gross_statement` PM expense lines).
  - `actual_mortgage_payments` = sum of mortgage expenses (`is_mortgage == True`).
  - `ytd_expenses = round(actual_operating_expenses + actual_mortgage_payments, 2)`.
  - `ytd_net_profit = round(ytd_income - ytd_expenses, 2)`.
  - `ytd_noi = round(ytd_income - actual_operating_expenses, 2)`.
  - `months_with_activity` = count of distinct `YYYY-MM` months in `year` that
    have at least one non-excluded transaction or active `gross_statement` PM
    statement.
  - Active fixed costs for `year`: `active == 1` and effective window overlaps
    `year` (`effective_start <= f"{year}-12"` and `effective_end >= f"{year}-01"`).
    - `covered_operating_groups` = set of canonical category groups covered by
      active non-mortgage fixed costs.
    - `has_mortgage_fixed_cost` = `any(fc.is_mortgage for fc in active_fixed_costs)`.
    - `annualized_gross_rent` (= `annualized_income`):
      `round(ytd_income / months_with_activity * 12, 2)` if `months_with_activity > 0`
      else `round((monthly_rent_target or 0.0) * 12, 2)`.
    - `variable_actual_operating` = sum of actual operating expenses whose
      canonical category group is NOT in `covered_operating_groups`.
    - `annualized_variable_operating = round(variable_actual_operating / months_with_activity * 12, 2)` if `months_with_activity > 0` else `0.0`.
    - `annualized_scheduled_operating = round(sum(fc.annual_amount for fc in active_fixed_costs if not fc.is_mortgage), 2)`.
    - `annualized_operating_expenses = round(annualized_variable_operating + annualized_scheduled_operating, 2)`.
    - `annualized_mortgage = round(sum(fc.annual_amount for fc in active_fixed_costs if fc.is_mortgage), 2)` if `has_mortgage_fixed_cost` else (`round(actual_mortgage_payments / months_with_activity * 12, 2)` if `months_with_activity > 0` else `0.0`).
    - `annualized_expenses = round(annualized_operating_expenses + annualized_mortgage, 2)`.
    - `annualized_noi = round(annualized_gross_rent - annualized_operating_expenses, 2)`.
    - `annualized_net_cash_flow = round(annualized_noi - annualized_mortgage, 2)` (= `annualized_net_profit`).
    - `monthly_noi = round(annualized_noi / 12, 2)`, `monthly_net_cash_flow = round(annualized_net_cash_flow / 12, 2)`.
    - `cap_rate_pct = round(annualized_noi / property_value * 100, 2)` if `property_value and property_value > 0` else `None`.
    - `cash_on_cash_return_pct = round(annualized_net_cash_flow / cash_invested * 100, 2)` if `cash_invested and cash_invested > 0` else `None`.
    - `gross_rental_yield_pct = round(annualized_gross_rent / property_value * 100, 2)` if `property_value and property_value > 0` else `None`.
    - `net_rental_yield_pct = round(annualized_net_cash_flow / property_value * 100, 2)` if `property_value and property_value > 0` else `None`.
- **Response fields**: Preserves every existing field (`currency`,
  `fx_rate_to_usd`, `account`, `year`, `property_value`, `property_value_usd`,
  `purchase_price`, `monthly_rent_target`, `ytd_income`, `ytd_income_usd`,
  `ytd_expenses`, `ytd_expenses_usd`, `ytd_net_profit`, `ytd_net_profit_usd`,
  `annualized_income`, `annualized_expenses`, `annualized_net_profit`,
  `gross_rental_yield_pct`, `net_rental_yield_pct`, `expense_by_category`,
  `monthly_cashflow`, `transactions`) AND adds:
  - `cash_invested`, `cash_invested_usd`, `auto_link_transactions`, `property_address`
  - `months_with_activity`
  - `actual_operating_expenses`, `actual_operating_expenses_usd`
  - `actual_mortgage_payments`, `actual_mortgage_payments_usd`
  - `ytd_noi`, `ytd_noi_usd`
  - `annualized_gross_rent`, `annualized_gross_rent_usd`, `annualized_income_usd`
  - `annualized_operating_expenses`, `annualized_operating_expenses_usd`
  - `annualized_mortgage`, `annualized_mortgage_usd`
  - `annualized_expenses_usd`
  - `annualized_noi`, `annualized_noi_usd`
  - `annualized_net_cash_flow`, `annualized_net_cash_flow_usd`, `annualized_net_profit_usd`
  - `monthly_noi`, `monthly_noi_usd`
  - `monthly_net_cash_flow`, `monthly_net_cash_flow_usd`
  - `cap_rate_pct`, `cash_on_cash_return_pct`
  - `fixed_costs_monthly_operating`, `fixed_costs_monthly_mortgage`, `has_fixed_costs`
  - `pm_statements` (list of `PmStatementOut` for `year`)
  - Each `monthly_cashflow` item includes: `month`, `income`,
    `operating_expenses`, `mortgage`, `expenses`, `noi`, `net`,
    `scheduled_operating`, `scheduled_mortgage`, `normalized_expenses`,
    `normalized_net` (where `normalized_expenses` replaces actual expenses in
    fixed-cost-covered groups with `scheduled_operating + scheduled_mortgage`
    for that month).

#### 6. `GET /api/rental/schedule-e` and `GET /api/rental/schedule-e/export` (new)
- `GET /api/rental/schedule-e?account_id={id}&year={YYYY}&include_scheduled_fallback={bool=false}`:
  - Returns `ScheduleEOut`: `account_id`, `property_name`, `property_address`,
    `year`, `currency`, `fx_rate_to_usd`, `include_scheduled_fallback`,
    `rents_received`, `rents_received_usd`, `lines` (all 13 ordered lines with
    `key`, `irs_line`, `label`, `actual`, `actual_usd`, `scheduled_annual`,
    `scheduled_annual_usd`, `effective`, `effective_usd`, `item_count`),
    `total_actual_expenses`, `total_actual_expenses_usd`, `total_expenses`,
    `total_expenses_usd`, `net_rental_income`, `net_rental_income_usd`,
    `warnings`.
  - Mortgage Line 12 handling:
    - `Rental Mortgage Interest` / `Mortgage Interest` transactions count 100%
      toward `mortgage_interest`.
    - `Rental Mortgage` / `Mortgage` P&I transactions: if an active mortgage
      fixed cost for the property sets `interest_portion`, prorate by
      `interest_portion / amount` (using weighted average ratio if multiple
      active mortgage fixed costs exist); otherwise include 100% and append a
      warning instructing verification against Form 1098 or setting
      `interest_portion`.
    - Always append a short CPA footnote in `warnings` reminding that IRS
      Schedule E Line 18 (Depreciation) is non-cash and calculated separately.
- `GET /api/rental/schedule-e/export?account_id={id}&year={YYYY}&include_scheduled_fallback={bool=false}`:
  - Returns UTF-8 CSV (`text/csv; charset=utf-8`),
    `Content-Disposition: attachment; filename="schedule-e-{slug}-{year}.csv"`,
    with header
    `irs_line,category,actual_amount,scheduled_annual,report_amount,currency,report_amount_usd,item_count`
    and rows for Line 3, Lines 5–19 (all 13 lines), Line 20, and Line 21.
  - Passes all string cells through `_sanitize_csv_cell`.

## UI changes

All frontend changes live in `frontend/index.html`, split cleanly between the
read-first **Rental** tab (`#tab-rental`) and the consolidated **Data &
Settings** tab (`#tab-backup`, introduced by `#21`), plus a small fix in
`useRentalIncome()` and scoped `@media print` rules.

### Part A: Read-First `#tab-rental` (Analysis & Reading Surfaces Only)

`#tab-rental` must **not** contain `#rental-config-form`, `#rental-txn-form`,
the PM statement upload/editor form (`#rental-pm-import-card` /
`#rental-pm-editor`), or the fixed-cost add/edit form
(`#rental-fixed-costs-card` / `#rental-fixed-cost-form`). It contains only:

1. **Top Property & Year Bar (`#tab-rental`)**:
   - Keep `#rental-account` property selector and `#rental-year` year picker at
     the top so the tab scales cleanly across multiple properties.
   - Add a 1-click button `#rental-manage-data-btn` labeled
     **"Manage Rental Data & Statements →"** calling
     `openRentalDataSettings('rental-data-selector-card')`, which jumps directly
     to the Rental section of **Data & Settings** (`#tab-backup`) with the
     currently selected property pre-selected in `#rental-data-account`.
   - When no `real_estate` accounts exist, show an empty state with a button
     calling `openDataSettingsSection('manage-accounts-card')`.

2. **Landlord KPI Cards (Whole Dollars via `formatWholeMoney`)**:
   - Replace the old 2x3 basic yield boxes with clear landlord metric rows:
     - Primary P&L row: **Gross Rent (Annualized)**, **Operating Expenses
       (Annualized)**, **NOI (Net Operating Income)**, **Net Cash Flow (After
       Mortgage)** — each showing YTD actual subtitle alongside the annualized
       figure.
     - Valuation & Returns row: **Property Value**, **Cap Rate**, **Cash-on-Cash
       Return** (with subtle hint to set Cash Invested in Data & Settings when
       `—`), and **Gross / Net Yield**.
   - Format all KPI currency values in whole dollars via `#21`'s
     `formatWholeMoney` (and `formatDualNativePrimary(..., { decimals: 0 })`
     for non-USD properties), placing ASCII `-` before `$` (never `$-1,234` or
     Unicode `−$1,234`), with `font-variant-numeric: tabular-nums`.
   - Keep existing element IDs (`#rental-income`, `#rental-expenses`,
     `#rental-profit`, `#rental-value`, `#rental-gross-yield`,
     `#rental-net-yield`) populated or cleanly mapped alongside new KPI IDs
     (`#rental-noi`, `#rental-net-cashflow`, `#rental-cap-rate`,
     `#rental-coc-return`, `#rental-opex`).

3. **Charts (Spec 008 mobile-compatible, whole-dollar axes)**:
   - Keep `#rental-expense-chart` inside `.chart-scroll-wrap > .chart-scroll-inner`
     (donut/pie breakdown of expenses by category, combining actuals + PM
     lines, with `formatWholeMoney` tooltips).
   - Keep `#rental-cashflow-chart` inside
     `.chart-scroll-wrap > .chart-scroll-inner.chart-scroll-wide`, upgraded to a
     Monthly P&L grouped/stacked bar + net line chart (Gross Rent, Operating
     Expenses, Mortgage, Net Cash Flow) with whole-dollar y-axis ticks and
     tooltips (`formatWholeMoney`) and an inline **Actual / Normalized** toggle
     button when fixed costs are configured.

4. **Read-Only Property Manager Statements Summary (`#rental-pm-summary-card`)**:
   - Compact `.table-scroll` table listing saved statements for the selected
     property and year (`Month`, `Manager`, `Gross Rent`, `PM Expenses`,
     `Owner Draw`, `Linked Bank Deposit` badge, and a lightweight per-month
     **Gross Statement ↔ Net Bank** mode toggle button calling
     `PATCH /api/rental/pm-statements/{id}` and immediately refreshing KPIs,
     charts, and Schedule E).
   - Header/footer 1-click link button (**"Import / Edit Statements in Data &
     Settings →"**) calling `openRentalDataSettings('rental-pm-import-card')`.
   - All money cells use `formatExactMoney` with `tabular-nums`.

5. **Read-Only Scheduled Fixed Costs Summary (`#rental-fixed-costs-summary-card`)**:
   - Compact `.table-scroll` table displaying active scheduled fixed costs
     (Property Tax, Insurance, HOA, Mortgage P&I) with `Name / Category`,
     `Frequency`, `Monthly Accrual`, `Annual Total`, and `Schedule E Line` plus
     operating/mortgage monthly & annual subtotals (exact cents via
     `formatExactMoney`, `tabular-nums`).
   - Header/footer 1-click link button (**"Manage Fixed Costs in Data &
     Settings →"**) calling `openRentalDataSettings('rental-fixed-costs-card')`.

6. **Rental Transactions Ledger**:
   - Upgrade the Rental Transactions table (`.table-scroll`, `#rental-txn-tbody`)
     to display `Date`, `Source` (account badge: `Direct`, `Checking`,
     `Savings`, `Credit`), `Description`, `Category / Schedule E` tag, `Impact`
     (exact cents via `formatExactMoney` with `tabular-nums` and ASCII `-`
     before `$`, muted/strikethrough with `Reconciled (Excluded)` or
     `Superseded by PM` badge when `excluded_from_totals` is true), and `Action`
     (`Delete` for direct entries; `Assign Property` `<select>` for auto-linked
     bank/card entries when two or more `real_estate` accounts exist).
   - Include a subtle 1-click link (**"Log Direct Entry in Data & Settings →"**)
     calling `openRentalDataSettings('rental-direct-entry-card')`.

7. **Year-End IRS Schedule E Tax Summary Card (`#rental-schedule-e-card`)**:
   - Header showing property name, address (if configured), tax year,
     `Include scheduled fixed costs for lines with $0 actuals` checkbox,
     **Download Schedule E CSV** button, and **Print Schedule E** button.
   - Table (wrapped in `.table-scroll`) listing Line 3 (`Rents received`),
     all 13 expense lines (Line 5 through Line 19) with `Actual (YTD)`,
     `Scheduled (Annual)`, and `Tax Summary Amount` columns (all exact cents via
     `formatExactMoney` and `tabular-nums`), Line 20 (`Total expenses`), and
     Line 21 (`Net rental income / (loss) before depreciation`), plus advisory
     warnings and CPA Line 18 depreciation footnote.

### Part B: Rental Data Entry inside `#tab-backup` (Data & Settings)

Every rental data-entry card inside `#tab-backup` **must** carry
`class="card no-print"` (preserving `#30`'s `#plan-report-card` print output).
Place these cards inside `#tab-backup` between `#manage-categories-card` and
`#plan-report-card`:

1. **`#data-settings-nav` Quick-Jump Pill**:
   - Add a **Rental** pill button (`class="data-settings-pill"`,
     `onclick="openDataSettingsSection('rental-data-selector-card')"`) to
     `#21`'s `#data-settings-nav` bar between `Categories` and
     `Backup & Report`.

2. **Rental Property Selector Bar (`#rental-data-selector-card`, `.no-print`)**:
   - Houses `<select id="rental-data-account">` synced bidirectionally with
     `#rental-account` so multi-property households can choose any `real_estate`
     account directly inside Data & Settings.
   - Includes a 1-click **"← View Rental Dashboard"** button calling
     `showTab('rental')`, and an empty-state hint linking to
     `#manage-accounts-card` when no `real_estate` accounts exist.

3. **Import Property Manager Statement (`#rental-pm-import-card`, `.no-print`)**:
   - Upload controls: file input accepting `.pdf,.csv` + **Parse PM Statement**
     button + **Manual PM Entry** button.
   - Collapsible/inline **Statement Review & Line-Item Editor**
     (`#rental-pm-editor`) showing detected `month`, `manager_name`,
     `owner_draw`, warnings banner (including manual fallback prompt when a PDF
     has 0 auto-parsed lines), dynamic rows table (wrapped in `.table-scroll`)
     for `Type (Income/Expense)`, `Date`, `Description`, `Category`,
     `Schedule E Line`, `Amount`, and remove button, `+ Add Income Line` /
     `+ Add Expense Line` buttons, a **Reconcile Checking Deposit** `<select>`
     pre-populated with `candidate_bank_transactions`, and **Save Statement** /
     **Cancel** buttons.
   - **Saved Statements Management Table** (wrapped in `.table-scroll`) listing
     saved statements for the selected property & year with `Month`, `Manager`,
     `Gross Rent`, `PM Expenses`, `Owner Draw`, `Linked Bank Deposit`, `Mode`,
     `Edit`, and `Delete` actions (exact cents via `formatExactMoney`,
     `tabular-nums`).

4. **Rental Property Config (`#rental-config-card`, `.no-print`)**:
   - Hosts `#rental-config-form` with:
     - `Target monthly rent` (`#rental-cfg-rent`)
     - `Purchase price (optional)` (`#rental-cfg-price`)
     - `Total cash invested` (`#rental-cfg-cash-invested`)
     - `Property address (optional, for Schedule E)` (`#rental-cfg-address`)
     - Checkbox `Auto-link rental transactions across Checking, Savings & Credit Cards`
       (`#rental-cfg-auto-link`, checked by default)
     - `Notes` (`#rental-cfg-notes`)
     - Submit button and `#rental-cfg-status`.

5. **Recurring & Annual Fixed Costs (`#rental-fixed-costs-card`, `.no-print`)**:
   - Hosts `#rental-fixed-cost-form` to add or edit a fixed cost (`Name`,
     `Category`, `Schedule E Line`, `Amount`, `Frequency`, `Mortgage P&I`
     checkbox + conditional `Interest Portion` input, optional
     `Effective Start` / `Effective End` months).
   - Management table (wrapped in `.table-scroll`) showing active and paused
     rows with `Billing Amount`, `Frequency`, `Monthly Accrual`, `Annual Total`
     (exact cents via `formatExactMoney`, `tabular-nums`), `Schedule E Line`,
     `Active` toggle, `Edit`, and `Delete`.

6. **Log Direct Rental Entry (`#rental-direct-entry-card`, `.no-print`)**:
   - Hosts `#rental-txn-form` for logging direct income/expense entries on the
     selected `real_estate` account, upgrading `#rental-txn-category` with a
     `<datalist>` of recognized rental categories plus user categories.

7. **Cross-Tab Navigation & State Sync**:
   - `openRentalDataSettings(sectionId = 'rental-data-selector-card')` syncs
     `#rental-data-account` to `#rental-account`'s value, loads the rental
     data-entry state for that property, and delegates to `#21`'s
     `openDataSettingsSection(sectionId)`.
   - Changing `#rental-data-account` updates `#rental-account` (and vice versa)
     and reloads config, fixed costs, PM statements, and summary for that
     property.
   - Saving any PM statement, config, fixed cost, or direct rental entry
     refreshes Rental tab state cleanly (`loadRentalTab()` / summary & Schedule
     E caches) and calls `loadAccountsSidebar()` when applicable.

### Part C: Print CSS (`@media print`) & Retirement Tab Fix

- **Print CSS (`@media print`)**:
  - Default print continues to show `#tab-backup`'s `#plan-report-card` only
    (Spec 030 unchanged), hides `#accounts-sidebar` and `#sidebar-toggle-btn`
    (`#21`), hides all `.no-print` cards including the 5 rental data-entry
    cards, and hides all mobile nav elements (Spec 008 unchanged).
  - Clicking **Print Schedule E** on `#tab-rental` toggles
    `body.printing-schedule-e` around `window.print()`; under `@media print`,
    `body.printing-schedule-e` hides `#tab-backup`, `#accounts-sidebar`,
    `#sidebar-toggle-btn`, and all non-Schedule-E cards in `#tab-rental`,
    printing only `#rental-schedule-e-card` cleanly in light mode.
- **Retirement Tab Integration Fix**:
  - Update `useRentalIncome()` in `frontend/index.html` to fill
    `#ret-other-income` using `Math.round(summary.monthly_net_cash_flow_usd)`
    (and fall back cleanly when `months_with_activity === 0` and no fixed costs
    exist), fixing the existing `summary.net_profit` (`undefined` -> `NaN`)
    bug.

## Planner's choices the owner can change

1. **Cap Rate denominator uses current `property_value` (latest Net Worth
   snapshot, falling back to `purchase_price`)**: Real estate investors track
   current-market Cap Rate (`NOI / Current Value`) to evaluate ongoing equity
   efficiency. If you prefer Purchase Cap Rate (`NOI / purchase_price`), the
   formula swaps to `purchase_price` (with `property_value` as fallback).
2. **Fixed-cost schedule replaces lumpy actuals in the same category for
   normalized/annualized KPIs, while Schedule E stays cash-basis actuals by
   default**: Paying an annual `$3,600` Property Tax bill in October updates
   YTD actuals and Schedule E Line 16 without double-counting against the
   `$300/mo` schedule in Annualized NOI / Cap Rate / Cash-on-Cash Return. If
   you prefer fixed costs to be strictly additive (manual non-overlapping
   entry), removing the category-group override makes them add directly.
3. **One PM statement per `(account_id, month)` with `replace: true` upsert**:
   Property managers issue one monthly owner statement per property, and a
   1-per-month uniqueness constraint makes the per-month `Gross Statement` vs.
   `Net Bank` toggle unambiguous. If you ever receive multiple statements in one
   month for the same property, dropping the `UNIQUE(account_id, month)`
   constraint allows multiple statements per month.
4. **`classify_transaction` and `/api/spending/baseline` are left unchanged**:
   Only `RENTAL_COST_CATEGORY` (`"Rental Property Expenses"`) is currently
   excluded from the household spending baseline. If you want all recognized
   rental expense categories (`Property Tax`, `Property Insurance`, `HOA`,
   `Repairs & Maintenance`, `Property Management Fee`, `Rental Mortgage`, etc.)
   excluded from household spending baseline as well, we can widen
   `RENTAL_COST_CATEGORY` to the rental expense category set in a follow-up or
   during Stage 4.
5. **HOA maps to IRS Schedule E Line 19 (`Other`)**: IRS Schedule E has no
   dedicated HOA line, so CPAs report HOA dues under Line 19 (`Other`) while
   keeping HOA as its own category in the expense breakdown chart and fixed-cost
   schedule. If you prefer mapping HOA to `cleaning_maintenance` (Line 7), it is
   a one-line map change.
6. **Household categories (`Utilities`, `Insurance`, `Rent/Mortgage`) are NOT
   auto-linked from Checking/Credit Cards**: Because the family uses those
   default categories for their primary residence, auto-pulling them would
   contaminate rental P&L. Only rental-scoped names (`Rental Utilities`,
   `Property Insurance`, `Rental Mortgage`, etc.) auto-link from bank/card
   accounts, while short names (`Insurance`, `Utilities`, `Taxes`) still work
   for direct entries on the `real_estate` account or explicitly assigned
   transactions.
7. **Lightweight inline reading/triage controls stay on `#tab-rental`, while
   all rental data-entry forms live in `#tab-backup` (Data & Settings)**:
   Following `#21`'s read-first model (where Spending keeps inline category
   dropdowns while moving CSV import and Manage Categories into `#tab-backup`),
   `#tab-rental` keeps the per-month `Gross Statement` ↔ `Net Bank` toggle,
   direct-entry Delete, and multi-property Assign Property `<select>`, while
   PM statement import/editing, Rental Config, Fixed Costs CRUD, and Direct
   Entry logging all live in `#tab-backup` behind 1-click jump buttons. If you
   prefer moving the `Gross Statement` ↔ `Net Bank` toggle exclusively into
   Data & Settings as well, it can be removed from `#rental-pm-summary-card`.

## Risks for the reviewer

1. **Credit card vs. checking sign inversion**: Checking outflows are negative
   (`-$300`) while credit card charges are positive (`+$250`) and credit card
   refunds are negative (`-$50`). Any bug that treats `amount < 0` uniformly as
   an expense will invert credit card repair charges into income. Verify sign
   normalization and refund netting across all four account types
   (`real_estate`, `checking`, `savings`, `credit`).
2. **Double-counting PM statements across month boundaries**: A March PM
   statement's net owner draw ACH frequently lands in Checking on April 1–5 (or
   December's lands in January). Reconciliation must exclude
   `reconciled_transaction_id` across month and year boundaries whenever the
   linked PM statement is in `gross_statement` mode, while immediately restoring
   it when switched to `net_bank` or deleted.
3. **Owner draw misparsed as an operating expense**: Many PM statements print
   `Owner Draw -$2,400.00` or `Owner Distribution ($2,400.00)` alongside repair
   and fee lines. If the parser classifies it as an expense line, Operating
   Expenses and Schedule E will be wildly inflated. Verify that both PDF and CSV
   parsers extract owner draw into `owner_draw` and never into `lines`.
4. **Fixed-cost double-counting with actual annual bills**: When both an annual
   Property Tax fixed-cost row and an actual October `Property Tax` transaction
   exist, Annualized Operating Expenses / NOI / Cap Rate must NOT sum both,
   while Schedule E Line 16 must still report the real cash-basis actual paid.
5. **Mortgage principal vs. interest on NOI vs. Cash Flow vs. Schedule E**:
   - **NOI & Cap Rate** must exclude ALL mortgage payments (both P and I).
   - **Net Cash Flow & Cash-on-Cash Return** must deduct full mortgage P&I.
   - **Schedule E Line 12** must deduct only mortgage interest (prorating
     `Rental Mortgage` P&I via `interest_portion / amount` when configured, or
     emitting a Form 1098 warning when unconfigured).
6. **Multi-currency cross-account FX conversion**: Converting a USD Checking
   expense into a EUR property's native currency (`amount_usd / prop_rate`) and
   back to USD must not break exact cent values on same-currency EUR properties
   (Spec 007 acceptance test `test_007_criterion_10`).
7. **Live database migration safety**: `rental_config` already exists with rows
   on the live database. `_migrate_rental_config_columns` must use
   `PRAGMA table_info(rental_config)` checks and `ALTER TABLE ... ADD COLUMN`
   with safe defaults (`auto_link_transactions INTEGER NOT NULL DEFAULT 1`)
   without rebuilding or truncating existing `rental_config` rows.
8. **Preserving Spec 008 mobile layout, Spec 021 Data & Settings `.no-print`
   isolation, Spec 030 print CSS, and Spec 063 default categories**: Verify
   `#rental-expense-chart` and `#rental-cashflow-chart` retain their
   `.chart-scroll-wrap > .chart-scroll-inner` structure, all new tables sit
   inside `.table-scroll`, **every** rental data-entry card inside `#tab-backup`
   (`#rental-data-selector-card`, `#rental-pm-import-card`, `#rental-config-card`,
   `#rental-fixed-costs-card`, `#rental-direct-entry-card`) carries
   `class="no-print"` while `#plan-report-card` does not, `@media print` still
   prints only `#plan-report-card` by default (and only `#rental-schedule-e-card`
   when `body.printing-schedule-e` is active, hiding `#accounts-sidebar` and
   mobile nav elements in both cases), and `DEFAULT_CATEGORIES` remains
   untouched (15 items).
9. **CSV formula injection on Schedule E export**: Property names or addresses
   starting with `=`, `+`, `-`, or `@` must pass through `_sanitize_csv_cell`
   in `GET /api/rental/schedule-e/export`.
10. **Cross-tab property selector sync & `#21` money formatting**: Verify
    `#rental-account` and `#rental-data-account` stay synchronized in both
    directions across multi-property households, saving any rental form in
    `#tab-backup` refreshes `#tab-rental` state (and `loadAccountsSidebar()`
    where applicable), KPI cards and chart axes use `formatWholeMoney`, ledgers
    and Schedule E use `formatExactMoney` with `tabular-nums`, and negative
    numbers always render with ASCII `-` before `$` (never `$-1,234` or
    Unicode `−$1,234`).
