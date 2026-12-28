# 021: Reading layout: accounts sidebar and a separate data-entry page

Issue: #21 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

Turn the dashboard into a clean, read-first workspace modeled on Empower and
Boldin: keep total net worth and every account visible in a collapsible desktop
left sidebar with 1-click filtered navigation, consolidate all data-entry and
settings workflows (imports, bulk monthly balance snapshots, account CRUD, FX
rates, category management, backup/restore, and printable plan report) into a
single **Data & Settings** tab so Home, Spending, Net Worth, and Investments
stay focused on reading, and standardize money formatting and tabular numerals
across every view.

## Non-goals

- Do **not** add automatic bank linking, Plaid/aggregator sync, or live market
  price feeds; the dashboard stays 100% offline-first.
- Do **not** replace or regress the `#8` mobile layout (`< 640px`): the fixed
  5-button bottom tab bar, More sheet, stacked mobile card tables, chart scroll
  wrappers, and 44px touch targets remain intact, and the desktop accounts
  sidebar stays hidden below `1024px`.
- Do **not** add a 9th top-level tab; top-level desktop navigation stays at 8
  tabs by merging Manage Data with Backup & Report into **Data & Settings**.
- Do **not** change the underlying tax, retirement, cash-flow, recurring-charge,
  or net-worth calculation math; this spec restructures layout, adds atomic
  bulk balance snapshot entry, and unifies number presentation.
- Do **not** remove inline reading/triage controls that belong inside a reading
  view: per-row category dropdowns, the `+ New Category` modal trigger, and the
  `Category Rules` modal button stay on Spending/Budget; Emergency Fund
  spending override and Debt Paydown APR/payment overrides stay with their
  trackers on Net Worth; Rental Config and Rent/Expense logging stay on Rental;
  and Retirement plan assumption controls stay on Retirement.
- Do **not** change the dark color palette or add a light-mode theme switcher
  (print mode remains light for the Plan Summary Report only).

### Overlap with other merged features

| Feature | Integration requirement in this spec |
|---|---|
| #7 Multi-currency accounts | Sidebar account balances roll up to USD in whole dollars, display non-USD currency badges (`HKD`, `CAD`, etc.), and surface native amounts on hover/subtext; Exchange Rates (`#fx-rates-card`) moves into **Data & Settings**; bulk balance entry labels each account's input with its native currency and returns `balance_usd`. |
| #8 Mobile-friendly layout | Sidebar and collapse toggle are hidden below `1024px` (`@media (max-width: 1023px)`). Desktop `<nav class="tabs">` keeps all 8 `.tab-btn` buttons with `data-tab` in exact order (`home`, `spending`, `budget`, `networth`, `investments`, `rental`, `retirement`, `backup`). `#mobile-more-sheet` keeps all 4 `.mobile-sheet-item` buttons with `data-mobile-tab="backup"` displaying **Data & Settings** alongside subtext containing `Backup & Report` so existing mobile acceptance tests remain green. All 5 `.mobile-cards-table` tables (`#transactions-table`, `#budget-table`, `.nw-acct-table`, `#manage-accounts-table`, `#inv-accounts-table`) and scroll wrappers (`#csv-review`, `#hold-review`, `#equity-comp-card`) preserve their IDs, classes, and `data-label`s. |
| #14 Home overview | Home "Needs attention" links for `accounts_without_balance` and `stale_balances` jump directly to **Data & Settings** (`backup`) scrolled to the Bulk Balance Entry card; `uncategorized_transactions` continues jumping to Spending. |
| #18 Monthly Check-In | 1-click jump buttons stay 1-click: `Import CSV` (`checkinImportCsv`) opens **Data & Settings** scrolled to `#import-transactions-card` and focuses `#csv-file`; `Update Balance` (`checkinUpdateBalance`) opens **Data & Settings** scrolled to `#bulk-balance-card`, selects the target month, and focuses that account's balance input (`#bulk-bal-input-<id>`); `Review month` / `Review all` (`checkinJumpUncategorized`) still opens Spending scrolled to `#transactions-card`. |
| #19 Transaction search & filters | Clicking a `checking`, `savings`, or `credit` account in the desktop sidebar navigates to Spending, sets `#tx-account` to that account, enables `#tx-all-dates`, clears conflicting filters, reloads transactions, and scrolls to `#transactions-card`. |
| #20 Net Worth page | Net Worth becomes purely read-focused (range picker, KPI cards, trend chart, grouped Accounts table, Emergency Fund & Debt Paydown trackers, Insurance). Clicking `real_estate`, `loan`, or `insurance` accounts in the sidebar jumps to Net Worth, expands the account's group, and highlights/scrolls to that row. |
| #26 Category Rules & #63 Manage Categories | Quick `+ New Category` modal triggers on Spending (`#tx-new-category-btn`) and Budget (`#budget-new-category-btn`), inline `+ New category…` dropdown option, and the `Category Rules` modal button (`#tx-rules-btn`) stay where users triage transactions. `#manage-categories-card` moves into **Data & Settings** alongside Manage Accounts and Exchange Rates (with a button to open the Category Rules modal from there too). |
| #27 Recurring Charges | Stays directly below `#cashflow-card` and above `By Account` on `#tab-spending`; its KPI cards switch to whole dollars while its per-merchant table stays in exact cents with tabular numerals. |
| #28 Emergency Fund & Debt Paydown | Stay on `#tab-networth`; KPI cards (`Emergency Cash`, `Baseline Monthly Spending`, `3-Month Target`, `6-Month Target`, Debt total header) switch to whole dollars while per-account balance lists and monthly pace/interest details stay in exact cents with tabular numerals. |
| #30 Backup, Restore & Printable Plan Report | `#plan-report-card`, `#backup-card`, and `#restore-card` remain inside `<section id="tab-backup">` (the consolidated **Data & Settings** tab). All data-entry cards added to `#tab-backup` carry class `no-print`, and `@media print` hides `#accounts-sidebar` and `#sidebar-toggle-btn`, so `window.print()` still prints **only** `#plan-report-card`. |

## Acceptance criteria

### API contract (stage 3 tests via FastAPI `client`)

1. **Given** an authenticated household with multiple accounts including at least
   one USD account and one non-USD account (e.g., `HKD` with an FX rate in
   `fx_rates`), **when** `POST /api/networth/bulk` is called with
   `{"month": "2026-12", "entries": [{"account_id": id1, "balance": 12500.5}, {"account_id": id2, "balance": 78000.0}]}`,
   **then** the response is `200 OK` with `month == "2026-12"`,
   `saved_count == 2`, and `snapshots` containing 2 `NetWorthSnapshotOut` items
   in request order (each with `id`, `month`, `account_id`, `balance`,
   `account_name`, `account_type`, `currency`, and accurately converted
   `balance_usd`). Calling `POST /api/networth/bulk` again for the same
   `month` and `account_id` updates the existing snapshot in place (upsert)
   without creating duplicate rows, and subsequent `GET /api/networth` reflects
   all saved balances.
2. **Given** an authenticated client, **when** `POST /api/networth/bulk` is
   called with invalid input, **then** zero rows are written to
   `net_worth_snapshots` and the API returns:
   - `422` when `month` does not match `YYYY-MM` (e.g., `"2026-13"` or
     `"2026-1"`);
   - `422` when `entries` is empty (`[]`);
   - `422` when `entries` contains duplicate `account_id` values;
   - `422` when any `balance` is non-finite (`NaN`, `Infinity`, `-Infinity`);
   - `404` when any `account_id` in `entries` does not exist — and if an
     earlier entry in the same request referenced a valid existing account,
     that valid account's snapshot is **not** written or modified (atomic
     all-or-nothing transaction).
3. **Given** an unauthenticated request (no session cookie), **when**
   `POST /api/networth/bulk` is called, **then** the response is `401` and no
   rows are written.
4. **Given** a household with a `529` account that has a non-null `beneficiary`
   (e.g., `"Caylee"`), **when** `GET /api/networth` is called, **then** the
   matching item in `accounts[]` includes `"beneficiary": "Caylee"` (and
   `null` for accounts without a beneficiary).

### Document, stylesheet & script contract (stage 3 tests via `GET /`)

Every criterion in this section is verified by requesting `GET /` through the
FastAPI `TestClient` (`client` fixture) and inspecting the returned HTML,
inline `<style>`, and inline `<script>`.

5. **Given** `GET /` returns 200 HTML, **when** the desktop accounts sidebar
   markup and CSS are inspected, **then**:
   - inside `#app`, there is a layout wrapper `#app-shell` (class `app-shell`)
     containing `<aside id="accounts-sidebar" class="accounts-sidebar" aria-label="Accounts summary">`
     and `.dash-body`;
   - `.dash-header` contains `<button type="button" id="sidebar-toggle-btn">`
     with `aria-controls="accounts-sidebar"` and `aria-expanded`;
   - inside `#accounts-sidebar`, there is a Net Worth summary container
     `#sidebar-networth` and an accounts list container `#sidebar-accounts-list`;
   - the inline `<style>` defines:
     - a `@media (min-width: 1024px)` rule enabling the two-column desktop
       layout for `.app-shell` with `#accounts-sidebar` visible (sticky
       sidebar width between `240px` and `320px`) and a `.sidebar-collapsed`
       state that hides `#accounts-sidebar` and expands `.dash-body`;
     - a `@media (max-width: 1023px)` rule (or base rule overridden at
       `min-width: 1024px`) hiding `#accounts-sidebar` and
       `#sidebar-toggle-btn` (`display: none`) so mobile and narrow tablets
       never show the sidebar;
     - `@media print` hiding `#accounts-sidebar` and `#sidebar-toggle-btn`
       (`display: none !important`);
   - the inline `<script>` defines `loadAccountsSidebar`,
     `toggleAccountsSidebar`, and `navigateToSidebarAccount`, persists sidebar
     collapse state in `localStorage` under key `hfd_sidebar_collapsed`, and
     groups accounts into the four buckets `cash`, `investments`, `property`,
     and `debts` (displaying headings **Cash**, **Investments**, **Property**,
     and **Debts**).
6. **Given** `GET /` returns 200 HTML, **when** top-level desktop navigation,
   mobile More sheet, and `#tab-backup` (Data & Settings) are inspected,
   **then**:
   - desktop `<nav class="tabs">` keeps exactly 8 `.tab-btn` buttons with
     `data-tab` in exact order `["home", "spending", "budget", "networth", "investments", "rental", "retirement", "backup"]`, and the `backup` button's
     visible label is `Data & Settings`;
   - `#mobile-more-sheet` keeps all 4 `.mobile-sheet-item` buttons with
     `data-mobile-tab` in exact order `["budget", "investments", "rental", "backup"]`, and the `backup` item's text includes both `Data & Settings`
     and `Backup & Report` (preserving `#8` acceptance test compatibility);
   - `<section id="tab-backup">` contains:
     - an in-page jump bar (`#data-settings-nav`, class `no-print`),
     - `#import-transactions-card` (class `no-print`, containing `#csv-import-form` and `#csv-review`),
     - `#import-holdings-card` (class `no-print`, containing `#holdings-import-form` and `#hold-review`),
     - `#bulk-balance-card` (class `no-print`, containing `#bulk-balance-form`, `#bulk-balance-month`, and `#bulk-balance-tbody`),
     - `#manage-accounts-card` (class `no-print`, containing an add-account form `#add-account-form` and `#manage-accounts-table` with class `mobile-cards-table`),
     - `#fx-rates-card` (class `no-print`, containing `#fx-fetch-btn`, `#fx-rates-table`, and `#fx-add-form`),
     - `#manage-categories-card` (class `no-print`, containing `#add-category-form` and `#manage-categories-table`),
     - `#plan-report-card` (without `no-print`, containing `#plan-report-view`),
     - `#backup-card` (class `no-print`), and `#restore-card` (class `no-print`, containing `#restore-form`);
   - zero `<script>`, `<link>`, or `<img>` elements reference external URLs.
7. **Given** `GET /` returns 200 HTML, **when** the reading tabs are inspected,
   **then**:
   - `#tab-spending` does **not** contain `#csv-import-form` or
     `#manage-categories-card`, and preserves `#cashflow-card`,
     `#recurring-card`, `#account-bar-chart`, and `#transactions-card` (with
     `#cashflow-card` before `#recurring-card` before `#account-bar-chart`);
   - `#tab-networth` does **not** contain `#networth-form`,
     `#manage-accounts-table`, or `#fx-rates-card`, and preserves `#nw-range`,
     the 3 KPI stat boxes, `#networth-line-chart`, `#nw-accounts-card`,
     `#nw-trackers-section`, and `#insurance-card`;
   - `#tab-investments` does **not** contain `#holdings-import-form` or
     `#realestate-form`, and preserves `#inv-accounts-table` (class
     `mobile-cards-table`), `#holdings-table-wrap`, and `#equity-comp-card`.
8. **Given** the inline `<script>` in `GET /`, **when** cross-tab jump
   functions are inspected, **then**:
   - `checkinImportCsv` navigates via `showTab('backup')` and scrolls to
     `#import-transactions-card` (or `#csv-import-form`) rather than
     `showTab('spending')`;
   - `checkinUpdateBalance` navigates via `showTab('backup')`, sets
     `#bulk-balance-month` to the requested month, and scrolls to / focuses
     `#bulk-bal-input-${accountId}` inside `#bulk-balance-card` rather than
     `showTab('networth')`;
   - `checkinJumpUncategorized` continues navigating via `showTab('spending')`
     and scrolling to `#transactions-card`;
   - `renderHomeAttention` routes `accounts_without_balance` and
     `stale_balances` to the `backup` tab (`#bulk-balance-card`) while keeping
     `uncategorized_transactions` routed to `spending`;
   - `submitBulkBalances` posts to `${API}/networth/bulk` and refreshes
     `loadAccountsSidebar()`.
9. **Given** the inline `<script>` and `<style>` in `GET /`, **when** money
   formatting helpers and numeral typography are inspected, **then**:
   - the inline `<script>` defines canonical helpers `formatWholeMoney` and
     `formatExactMoney` (and `formatCompactMoney`) built on `'en-US'` grouping
     commas where:
     - negative values place ASCII `-` before the currency symbol (`-$1,234` /
       `-$1,234.56`, never `$-1,234` and never Unicode minus `−$1,234`),
     - negative zero / near-zero values normalize to `$0` / `$0.00`,
     - `null`, `undefined`, and `NaN` return `'—'`;
   - no legacy formatter or inline template in `<script>` uses the broken
     `` `$${...toLocaleString(...)}` `` or `` `$${...toFixed(2)}` `` pattern
     that places `-` after `$` or omits thousands commas (specifically:
     Budget's `Actual` cell formats with `formatExactMoney`, Rental's
     `fmtMoney` delegates to `formatExactMoney`, Retirement's `fmt0` /
     `fmtShort` and Insurance/Equity `fmt0` delegate to `formatWholeMoney` /
     `formatCompactMoney`, and Net Worth / Cash Flow / Recurring / Plan Report
     KPI cards use `formatWholeMoney`);
   - the inline `<style>` applies `font-variant-numeric: tabular-nums` to
     numeric table cells, KPI stat values, and sidebar amounts (`.tabular-nums`,
     `table td`, `.stat-box .value`, `.home-big`, `.home-amount`,
     `.cf-figure .value`, `.rec-figure .value`, `.nw-tracker-kpi-value`,
     `.sidebar-nw-value`, `.sidebar-group-total`, `.sidebar-acct-bal`).

### Rendered browser behavior (stage 6 verifies on demo data, with screenshots)

Run the app on the demo database (`scripts/seed_demo_db.py`, login `shaka` /
`demo`) on port `8121` and inspect in a real browser at desktop (`1440 × 900`
and `1280 × 800`) and mobile (`393 × 852`) viewports.

10. **Given** a `1440 × 900` desktop viewport after signing in as `shaka` /
    `demo`, **when** Home loads, **then** `#accounts-sidebar` is visible on
    the left side of `#app-shell`, shows the household's total **Net Worth**
    in whole dollars (matching the Home Net Worth card to the dollar) with
    Assets and Debts totals, and lists accounts grouped under **Cash**,
    **Investments**, **Property**, and **Debts** with whole-dollar subtotals
    and per-account balances.
11. **Given** the `1440 × 900` desktop viewport, **when** the user clicks
    `#sidebar-toggle-btn`, **then** `#accounts-sidebar` collapses out of view,
    `aria-expanded` switches to `"false"`, and `.dash-body` expands cleanly
    with no horizontal overflow; **when** the page reloads and signs in again
    (or stays signed in), **then** the collapsed state persists via
    `localStorage`, and clicking `#sidebar-toggle-btn` again restores the
    sidebar (`aria-expanded="true"`).
12. **Given** the expanded desktop sidebar on demo data, **when** the user
    clicks accounts across each of the 4 groups, **then**:
    - clicking **Demo Checking** (Cash) or **Demo Credit Card** (Debts)
      navigates to **Spending**, selects that account in `#tx-account`, checks
      `#tx-all-dates`, displays only that account's transactions, and scrolls
      to `#transactions-card`;
    - clicking **Joint Brokerage** or **Alex 401(k)** (Investments) navigates
      to **Investments**, highlights the account row in `#inv-accounts-table`,
      and opens its holdings view in `#holdings-table-wrap`;
    - clicking **Home** (Property) or **Mortgage** (Debts) navigates to
      **Net Worth**, ensures the account's group is expanded, highlights that
      account row in `#nw-accounts-card`, and scrolls it into view.
13. **Given** the `1440 × 900` desktop viewport, **when** the user visits
    **Home**, **Spending**, **Net Worth**, and **Investments**, **then**:
    - **Spending** opens directly on **Cash Flow** (followed by Recurring &
      Subscriptions, By Account, and Transactions) with no import form or
      Manage Categories card;
    - **Net Worth** opens on the range selector, KPI cards, chart, Accounts
      table, Emergency Fund & Debt Paydown trackers, and Insurance with no
      balance-entry form, Manage Accounts table, or Exchange Rates table;
    - **Investments** shows Investment Accounts, Holdings, and RSUs with no
      holdings-import form or Real Estate Zestimate form.
14. **Given** the **Data & Settings** tab (`#tab-backup`), **when** the user
    opens it on desktop, **then** all consolidated workflows are present and
    accessible via the in-page jump bar (`Imports`, `Balances`, `Accounts`,
    `FX Rates`, `Categories`, `Backup & Report`): Transaction Import,
    Holdings Import, Bulk Monthly Balance Entry, Manage Accounts (with Add
    Account form), Exchange Rates, Manage Categories, Plan Summary Report,
    Database Backup, and Restore Database.
15. **Given** the **Bulk Monthly Balance Entry** card on **Data & Settings**,
    **when** the user selects a month, enters updated balances for two
    different accounts (leaving other accounts blank), and clicks **Save
    Balances**, **then** a single `POST /api/networth/bulk` request saves both
    balances without altering untouched accounts, displays a success message
    naming the saved count, updates the reference balances in the table, and
    immediately updates the total Net Worth and both account rows in
    `#accounts-sidebar`.
16. **Given** the **Monthly Check-In** card on **Home**, **when** the user
    clicks **Import CSV** on an account missing a statement, **then** the app
    switches to **Data & Settings** and scrolls to `#import-transactions-card`
    with `#csv-file` focused; **when** the user returns to Home and clicks
    **Update Balance** on an account missing a balance, **then** the app
    switches to **Data & Settings**, selects the check-in target month in
    `#bulk-balance-month`, scrolls to `#bulk-balance-card`, and focuses that
    account's input (`#bulk-bal-input-<id>`); **when** the user clicks
    **Review month** for uncategorized transactions, **then** the app switches
    to **Spending** filtered to `Uncategorized`.
17. **Given** desktop views across Home, Spending, Budget, Net Worth,
    Investments, Rental, Retirement, and Data & Settings, **when** rendered
    numbers are inspected, **then**:
    - KPI cards (Home cards, Net Worth stat boxes, Cash Flow summary figures,
      Recurring monthly/yearly KPIs, Emergency Fund KPIs, Debt Paydown total,
      Plan Summary Report Net Worth stat boxes), chart y-axis ticks, and all
      sidebar figures display whole dollars (`$12,345`, no `.00` decimals);
    - transaction rows, Budget Actual cells, and Net Worth / Investments /
      Report account balance tables display exact cents with thousands commas
      (`$12,345.67`);
    - negative values everywhere render as `-$1,234` or `-$1,234.56` (never
      `$-1,234` or `−$1,234`);
    - computed CSS `font-variant-numeric` includes `tabular-nums` on table
      cells, KPI values, and sidebar balance figures.
18. **Given** a `393 × 852` mobile viewport after signing in, **when** Home
    and **More → Data & Settings** are inspected, **then** `#accounts-sidebar`
    and `#sidebar-toggle-btn` are hidden (`display: none`), `#mobile-bottom-nav`
    remains fixed at the bottom with 5 buttons, `#mobile-more-sheet` opens
    Data & Settings cleanly with zero horizontal page overflow
    (`document.documentElement.scrollWidth <= window.innerWidth`), and
    `@media print` emulation on `#tab-backup` hides `#accounts-sidebar` and
    every `.no-print` data-entry card so only `#plan-report-card` prints.

### Test setup (for the test author, who does not see the code)

- All tests use the existing `client` fixture from `tests/conftest.py`, which
  creates a fresh isolated SQLite database and logs in as an authenticated
  user. Use `signed_out_client` (or a fresh `TestClient(app)` without login)
  for the `401` unauthenticated test on `POST /api/networth/bulk`.
- `POST /api/accounts` accepts `{"name": str, "type": str, "owner": str | None, "currency": str, "beneficiary": str | None}`
  where `type` is one of `checking`, `savings`, `credit`, `investment`,
  `retirement`, `loan`, `real_estate`, `insurance`, `529`. Non-USD built-in
  currencies (`HKD`, `CAD`, `EUR`, `GBP`, `JPY`, `CHF`, `AUD`, `SGD`, `CNY`,
  `MXN`) can have their rate set via `PUT /api/fx-rates/{currency}` with
  `{"rate_to_usd": float}`.
- `GET /` serves `frontend/index.html` with inline `<style>` and inline
  `<script>` (no external build step). Parse the HTML, CSS, and JS returned by
  `client.get("/")` for criteria 5–9, just as
  `tests/acceptance/test_008_mobile_friendly_layout_pass.py` does.

## API and data changes

### 1. New endpoint: `POST /api/networth/bulk`

Add an authenticated bulk snapshot upsert endpoint in `backend/main.py`
(keeping existing single-account `POST /api/networth` unchanged for backwards
compatibility).

- **Auth:** Requires an active session cookie (not in `_AUTH_EXEMPT_PATHS`;
  returns `401` when unauthenticated).
- **Request schema:**
  ```python
  class BulkNetWorthEntryIn(BaseModel):
      account_id: int
      balance: float = Field(..., allow_inf_nan=False)


  class BulkNetWorthIn(BaseModel):
      month: str = Field(..., pattern=_MONTH_PATTERN, description="YYYY-MM")
      entries: list[BulkNetWorthEntryIn] = Field(..., min_length=1)
  ```
- **Validation rules (all checked before mutating SQLite):**
  1. `month` must match `^[0-9]{4}-(0[1-9]|1[0-2])$` (`422` otherwise).
  2. `entries` must contain at least 1 item (`422` otherwise).
  3. Each `balance` must be finite (`allow_inf_nan=False`, `422` otherwise).
  4. All `account_id` values within `entries` must be unique; duplicate IDs
     return `422` with detail naming the duplicate `account_id`.
  5. Every `account_id` in `entries` must exist in `accounts`. Look up all
     distinct `account_id`s up front; if any are missing, raise `404` naming
     the missing ID(s) without executing any `INSERT`/`UPDATE`.
- **Database write:**
  - Execute all upserts inside one transaction (`ON CONFLICT (month, account_id)
    DO UPDATE SET balance = excluded.balance`). Because validation completes
    before any write, a failure on any entry writes zero rows.
- **Response schema (`200 OK`):**
  ```python
  class BulkNetWorthOut(BaseModel):
      month: str
      saved_count: int
      snapshots: list[NetWorthSnapshotOut]
  ```
  - `snapshots` preserves the order of `entries` in the request, each
    populated with `id`, `month`, `account_id`, `balance`, `account_name`,
    `account_type`, `currency`, and `balance_usd` (using `_fx_rate_map(conn)`
    and `_convert_usd`).

### 2. Additive field on `GET /api/networth`

- In `list_networth` (`backend/main.py`), include `beneficiary` in the
  `SELECT` from `accounts` and include `"beneficiary": a["beneficiary"]` on
  each dict in `accounts[]`. No breaking changes to existing fields.

### 3. Database schema changes

None. `net_worth_snapshots` already enforces `UNIQUE(month, account_id)` and
`accounts` already stores `beneficiary` and `currency`.

## UI changes

All UI changes live in `frontend/index.html` (inline HTML, CSS, and JS — no
new external assets).

### 1. Collapsible Desktop Accounts Sidebar (`>= 1024px`)

- **Shell markup:**
  - Add `<button type="button" id="sidebar-toggle-btn" class="sidebar-toggle-btn" aria-controls="accounts-sidebar" aria-expanded="true" aria-label="Toggle accounts sidebar" onclick="toggleAccountsSidebar()">` inside `.dash-header` (left of `<h1>` or right beside it).
  - Wrap `#accounts-sidebar` and `.dash-body` in `<div id="app-shell" class="app-shell">`.
  - `<aside id="accounts-sidebar" class="accounts-sidebar" aria-label="Accounts summary">` contains:
    - `#sidebar-networth`: clickable summary header (`button` or interactive block calling `showTab('networth')`) displaying `Net Worth`, the total in whole dollars (`.sidebar-nw-value`, green if `>= 0`, red if `< 0`), compact `Assets` and `Debts` whole-dollar totals, and `as of <Month Year>` (or empty-state message when no balances exist).
    - `#sidebar-accounts-list`: up to 4 collapsible groups in fixed order:
      1. **Cash** (`cash`): `checking`, `savings`
      2. **Investments** (`investments`): `investment`, `retirement`, `529`, `insurance`
      3. **Property** (`property`): `real_estate`
      4. **Debts** (`debts`): `credit`, `loan`
    - Groups with zero accounts are omitted. If the household has zero accounts total, show an empty state with a button to open **Data & Settings**.
    - Each group has a toggle button header showing chevron (`▾` / `▸`), group label, and USD subtotal in whole dollars (`.sidebar-group-total`; Debts styled in muted red/debt color as positive amount owed, matching Net Worth's Debts section).
    - Each account row is `<button type="button" class="sidebar-acct-btn" data-account-id="<id>" data-account-type="<type>">` showing:
      - Account display name (`accountDisplayName`, including 529 beneficiary),
      - Currency badge (`currencyBadgeHtml`) when `currency !== 'USD'`,
      - Stale indicator pill/dot when `acct.is_stale` is true (tooltip `"Balance is older than 60 days"`),
      - Whole-dollar USD balance (`.sidebar-acct-bal`, or muted `—` / `No balance` when `acct.needs_snapshot`), with native whole-unit balance in `title` and/or compact muted sub-line for non-USD accounts.
    - Footer action button: `Manage Data & Accounts →` calling `showTab('backup')`.
- **Responsive & collapse behavior:**
  - Base CSS / `@media (max-width: 1023px)`: `#accounts-sidebar` and `#sidebar-toggle-btn` have `display: none`.
  - `@media (min-width: 1024px)`:
    - `#sidebar-toggle-btn` is displayed (`inline-flex`).
    - `.app-shell` is a 2-column CSS grid: `grid-template-columns: 280px minmax(0, 1fr); align-items: start;`.
    - `#accounts-sidebar` is sticky (`position: sticky; top: 68px; max-height: calc(100vh - 68px); overflow-y: auto;`), styled with `var(--card)` background and right border `1px solid var(--border)`.
    - `.app-shell.sidebar-collapsed` switches to `grid-template-columns: minmax(0, 1fr);` and sets `#accounts-sidebar { display: none; }`, letting `.dash-body` center cleanly across the viewport.
    - `.dash-body` uses `width: 100%; max-width: 1140px; margin: 0 auto; min-width: 0;`.
  - `@media print`: `#accounts-sidebar, #sidebar-toggle-btn { display: none !important; }` and `.app-shell { display: block !important; }`.
  - Collapse state persists in `localStorage` under key `hfd_sidebar_collapsed` (`"true"` / `"false"`, wrapped in `try/catch` for restricted storage).
- **Filtered navigation on account click (`navigateToSidebarAccount(accountId, accountType)`):**
  - Marks the clicked account row active (`activeSidebarAccountId = accountId`, `.active` class + `aria-current="true"`).
  - **`checking`, `savings`, `credit`**:
    - Calls `resetTransactionFilterControls()`, sets `#tx-account` to `String(accountId)`, checks `#tx-all-dates`, switches to `showTab('spending')` (ensuring filters are not clobbered by `loadSpendingTab`), triggers `triggerTransactionsReloadNow()`, and scrolls `#transactions-card` into view.
  - **`investment`, `retirement`, `529`**:
    - Add `'529'` to `INVESTMENT_TYPES` (`['investment', 'retirement', '529', 'real_estate']`) so 529 accounts appear in `#inv-accounts-table` alongside brokerage and retirement accounts.
    - Switches to `showTab('investments')`, highlights the matching row in `#inv-accounts-table` (`data-inv-account-id`), calls `loadHoldings(accountId)` to display its holdings panel, and scrolls `#holdings-table-wrap` (or the account row) into view.
    - Also make rows in `#inv-accounts-table` clickable to load that account's holdings directly on Investments.
  - **`real_estate`, `loan`, `insurance`**:
    - Switches to `showTab('networth')`, ensures the account's group (`property` for `real_estate`, `other` for `insurance`; Debts section is always visible for `loan`) is expanded in `nwCollapsedGroups`, highlights the matching row (`data-nw-account-id="<id>"`) in `#nw-accounts-card`, and scrolls it into view.
  - Switching tabs via top `.tab-btn` or clicking `Clear filters` on Transactions clears `activeSidebarAccountId` and row highlights.
- **Data freshness:**
  - `loadAccountsSidebar()` fetches `GET /api/networth` (using a sequence counter so out-of-order responses never overwrite newer state) on `initApp()` and after every mutation that changes accounts, balances, FX rates, or restores the database (`submitBulkBalances`, `submitNetWorth`, `createAccount*`, `saveAccount`, `deleteAccount`, `saveFxRate`, `addCustomFxRate`, `deleteFxRate`, `fetchLatestFxRates`, `submitRestore`).

### 2. Consolidated Data & Settings tab (`#tab-backup`) & Clean Reading Tabs

- **Top-level navigation (stays at 8 tabs):**
  - Desktop `<nav class="tabs">`: keep `data-tab="backup"` and `onclick="showTab('backup')"` on the 8th `.tab-btn`, changing only its visible text from `Backup & Report` to `Data & Settings`.
  - Mobile `#mobile-more-sheet`: keep `data-mobile-tab="backup"` and `onclick="showTab('backup')"` on the 4th `.mobile-sheet-item`, displaying:
    - Primary label: `Data & Settings`
    - Secondary muted subtitle on the same button: `Imports, Accounts, Backup & Report`
    so mobile users see the new unified name while `item.normalized_text` still contains `"Backup & Report"` for `#8`'s test contract.
- **Reading tabs cleaned up:**
  - **Home (`#tab-home`)**: unchanged reading layout (Monthly Check-In + 5 KPI/summary cards). Empty-state copy updates `"Add accounts on Net Worth or Spending…"` → `"Add accounts on Data & Settings…"`. `renderHomeAttention` routes `accounts_without_balance` and `stale_balances` to `openDataSettingsSection('bulk-balance-card')`.
  - **Spending (`#tab-spending`)**: remove `#csv-import-form`'s card and `#manage-categories-card`. Opens immediately on `#cashflow-card`, followed by `#recurring-card`, `By Account`, and `#transactions-card` (keeping inline category pickers, `Category Rules` button, `+ New Category` button, filters, and CSV export).
  - **Net Worth (`#tab-networth`)**: remove `#networth-form`'s card, `Manage Accounts` card, and `#fx-rates-card`. Opens on `#nw-range` toolbar, 3 KPI stat boxes, `Net Worth Over Time` chart, `#nw-accounts-card`, `#nw-trackers-section` (Emergency Fund & Debt Paydown), and `#insurance-card`.
  - **Investments (`#tab-investments`)**: remove `#holdings-import-form`'s card and `#realestate-form`'s card. Move `#holdings-table-wrap` into its own read-only card (`#holdings-card`, initially hidden until an account is selected) right below `Investment Accounts` (`#inv-accounts-table`), followed by `#equity-comp-card`.
  - **Rental (`#tab-rental`)**: empty-state text updates `"Create a real estate account in the Investments tab first."` → `"Create a real estate account in Data & Settings first."`
  - **Retirement (`#tab-retirement`)**: `🖨️ Print Plan Report` button navigates to **Data & Settings** and scrolls directly to `#plan-report-card` (`openDataSettingsSection('plan-report-card')`).
- **Consolidated Data & Settings (`#tab-backup`) contents in order:**
  1. **In-page quick-jump bar (`#data-settings-nav`, `.no-print`)**: compact pill buttons scrolling to `Imports` (`#import-transactions-card`), `Balances` (`#bulk-balance-card`), `Accounts` (`#manage-accounts-card`), `FX Rates` (`#fx-rates-card`), `Categories` (`#manage-categories-card`), and `Backup & Report` (`#plan-report-card`).
  2. **Import Transactions (`#import-transactions-card`, `.no-print`)**: existing CSV/XLSX/PDF transaction import form (`#csv-import-form`, `#csv-review`, `#csv-status`, `#csv-summary`, inline `+ Create a new account`).
  3. **Import Brokerage Holdings (`#import-holdings-card`, `.no-print`)**: existing CSV/XLSX/PDF holdings import form (`#holdings-import-form`, `#hold-review`, `#hold-status`, `#hold-summary`).
  4. **Bulk Monthly Balance Entry (`#bulk-balance-card`, `.no-print`)**:
     - Header with month selector `<input type="month" id="bulk-balance-month">` (defaults to `currentMonthStr()`) and subtitle explaining that blank rows are skipped and existing entries for the chosen month are updated.
     - Table (`#bulk-balance-table` inside `.table-scroll`) listing every household account grouped/sorted by Cash, Investments, Property, Debts:
       - **Account**: display name + type badge + non-USD currency badge
       - **Current / Prior Balance**: exact-cents reference balance in native currency (and USD sub-value if foreign) — showing `"Saved for YYYY-MM: ..."` if a snapshot already exists for `#bulk-balance-month`, else `"Latest (YYYY-MM): ..."` if an earlier snapshot exists, else `"No balance yet"`.
       - **New Balance**: `<input type="number" step="0.01" id="bulk-bal-input-<id>" data-account-id="<id>">` labeled with the account's native currency (`USD`, `HKD`, etc.) and placeholder showing the latest numeric balance for quick reference.
     - Submit button `Save Balances` (`#bulk-balance-save-btn`) calls `submitBulkBalances(event)` → gathers all non-empty inputs (validating finite numbers; showing inline error if zero inputs were filled), sends one `POST /api/networth/bulk`, clears saved inputs, shows `#bulk-balance-status` (`✅ Saved N balance(s) for YYYY-MM.`), and refreshes the bulk table, `#accounts-sidebar`, and Plan Summary Report.
     - Changing `#bulk-balance-month` refreshes the Current / Prior Balance column for the newly selected month.
  5. **Manage Accounts (`#manage-accounts-card`, `.no-print`)**:
     - Collapsible or inline `#add-account-form` at the top of the card (Name, Type, Owner, Currency with custom FX option, Beneficiary when `type === '529'`, Aliases, `Add Account` button calling `POST /api/accounts`) so full Account CRUD lives in one card.
     - Existing `#manage-accounts-table` (preserving `id="manage-accounts-table"`, `class="mobile-cards-table"`, and `renderManageAccounts` with `data-label`s `Name`, `Type`, `Currency`, `Owner`, `Aliases`, `Actions`).
  6. **Exchange Rates (`#fx-rates-card`, `.no-print`)**: existing `#fx-fetch-btn`, `#fx-rates-table`, and `#fx-add-form` moved intact from Net Worth.
  7. **Manage Categories (`#manage-categories-card`, `.no-print`)**: existing `#add-category-form` and `#manage-categories-table` moved intact from Spending, plus a secondary `Category Rules` button opening `#category-rules-modal`.
  8. **Plan Summary Report (`#plan-report-card`, NO `no-print`)**: existing printable report card (`#plan-report-view`, Refresh, Print / Save as PDF).
  9. **Database Backup (`#backup-card`, `.no-print`)** and **Restore Database (`#restore-card`, `.no-print`)**: existing `.db` download and PIN-confirmed restore cards.
- **Monthly Check-In (`#18`) 1-click jump updates:**
  - `checkinImportCsv(accountId, month)` → switches to `showTab('backup')`, scrolls to `#import-transactions-card`, focuses `#csv-file`, shows toast `"Import <Month Year> statement for <Account>"`.
  - `checkinUpdateBalance(accountId, month)` → switches to `showTab('backup')`, sets `#bulk-balance-month` to `month`, awaits `loadBulkBalanceEntry()`, scrolls `#bulk-balance-card` and row `#bulk-bal-row-${accountId}` into view, highlights the row, and focuses `#bulk-bal-input-${accountId}`.
  - `checkinJumpUncategorized(month, allDates)` → unchanged (`showTab('spending')` + `#transactions-card`).

### 3. Unified Money Formatting & Tabular Numerals

- **Canonical JS helpers (defined near top of `<script>` alongside `currencySymbol`):**
  - `formatWholeMoney(amount, currency = 'USD', opts = {})` (and `formatWholeUsd(amount, opts)`):
    - Rounds to whole units (`Math.round`), normalizes `|num| < 0.5` to `0`, puts `-` (or `+` when `opts.showPlus && clean > 0`) **before** the currency symbol, uses `'en-US'` grouping with `0` fraction digits, returns `'—'` for nullish/non-finite input.
  - `formatExactMoney(amount, currency = 'USD', opts = {})` (and `formatExactUsd(amount, opts)`):
    - Formats with exact cents (`2` fraction digits for USD and standard currencies; `0` for `JPY`), normalizes `|num| < 0.005` (or `< 0.5` for `JPY`) to `0`, puts `-` (or `+` when `opts.showPlus && clean > 0`) **before** the currency symbol, uses `'en-US'` grouping, returns `'—'` for nullish/non-finite input.
  - `formatCompactMoney(amount, currency = 'USD', opts = {})`:
    - Formats compact chart/schedule numbers with `-` **before** the currency symbol (`-$1.25M`, `-$450K`, `-$850`, `$1.25M`, `$450K`, `$850`) and normalizes `-0` to `$0`.
  - `formatNativeMoney` / `formatUsdMoney` / `formatDualUsdPrimary` / `formatDualNativePrimary` delegate to these exact rules (`decimals: 0` → whole, default → exact cents).
- **Consistent whole-dollar vs exact-cent application:**
  - **Whole dollars (`formatWholeMoney` / `formatCompactMoney`)**:
    - Desktop Accounts Sidebar: Net Worth, Assets, Debts, group subtotals, account summary balances.
    - Home tab: Net Worth KPI & changes, Cash Flow Income/Spending figures, Budget summary, Monthly Check-In balance badges.
    - Spending tab: Cash Flow 3 top summary figures (`Income`, `Spending`, `Net`), Recurring 2 top KPI figures (`Monthly`, `Yearly`), Cash Flow chart y-axis ticks & tooltips, By Account bar chart y-axis ticks & tooltips.
    - Net Worth tab: top 3 stat boxes (`Total Assets`, `Total Liabilities`, `Net Worth`) + range change amounts + unvested note, Net Worth Over Time chart y-axis & tooltips, Emergency Fund KPI cards (`Emergency Cash`, `Baseline Monthly Spending`, `3-Month Target`, `6-Month Target`, gap/surplus) + chart y-axis & tooltips, Debt Paydown total debt header + sparkline tooltips, Insurance coverage/cash-value summary.
    - Investments tab: Equity Compensation current value & totals.
    - Rental tab: top summary KPI cards (`Gross Rent`, `Expenses`, `Net Cash Flow`) + chart y-axis & tooltips.
    - Retirement tab: all KPI cards, bucket totals, scenario comparisons, stress-test deltas (replacing Unicode `−` with ASCII `-` before `$`), charts, and year-by-year compact schedule cells.
    - Data & Settings → Plan Summary Report: top 3 Net Worth stat boxes (`Total Assets`, `Total Liabilities`, `Net Worth`) and Retirement summary KPIs.
  - **Exact cents (`formatExactMoney`)**:
    - Spending → Transactions ledger rows & net summary (`#transactions-table`, `#tx-summary`), Cash Flow monthly table (`#cf-table-body`), Cash Flow category breakdown (`#cf-spending-list`, `#cf-income-list`), Cash Flow drill-down transactions, Recurring & Subscriptions table rows & price-change subtext.
    - Budget → `#budget-table` `Actual` column (fixes missing thousands commas).
    - Net Worth → `#nw-accounts-card` account rows, group/section totals in the balance table, range change amounts, Emergency Fund included cash account rows, Debt Paydown per-debt balances/pace/interest details.
    - Investments → `#inv-accounts-table` Latest Balance, `#holdings-tbody` Price & Value, Equity Grants Grant Price.
    - Rental → `#rental-txn-tbody` Amount column (fixes `$-1,234.56` on negative amounts).
    - Data & Settings → Bulk Balance Entry reference balances; Plan Summary Report → Account Balances & Net Worth by-type tables.
- **Tabular numerals CSS:**
  - Add `.tabular-nums { font-variant-numeric: tabular-nums; }` and apply `font-variant-numeric: tabular-nums;` across `table td`, `table th`, `.stat-box .value`, `.nw-stat-change`, `.home-big`, `.home-amount`, `.cf-figure .value`, `.rec-figure .value`, `.nw-tracker-kpi-value`, `.nw-debt-total`, `.nw-section-total`, `.nw-group-total`, `.report-metric .value`, `.sidebar-nw-value`, `.sidebar-nw-sub`, `.sidebar-group-total`, `.sidebar-acct-bal`, `.tx-summary`, and `input[type="number"]`.

## Planner's choices the owner can change

1. **Grouping `529` and `insurance` under Investments in the desktop sidebar:**
   The owner asked for 4 sidebar groups (**Cash, Investments, Property, Debts**).
   To avoid hiding `529` college savings or whole-life `insurance` cash value
   accounts, this spec includes `529` and `insurance` inside **Investments**
   (alongside `investment` and `retirement`).
   *Alternative:* Add a 5th collapsible group (**Other**) in the sidebar for
   `529` and `insurance`, matching Net Worth's `ASSET_GROUP_ORDER` — this would
   change the sidebar from 4 groups to 5 when those account types exist.
2. **Moving Manage Categories (`#manage-categories-card`) into Data & Settings:**
   Quick `+ New Category` buttons stay on Spending and Budget, while the full
   Manage Categories CRUD table moves to **Data & Settings** alongside Manage
   Accounts and Exchange Rates so Spending stays focused on reading/triage.
   *Alternative:* Leave `#manage-categories-card` at the bottom of Spending —
   this would keep category CRUD on Spending but add a settings form back onto
   a reading tab.
3. **Retiring the duplicate Real Estate Zestimate form (`#realestate-form`) on Investments:**
   Because `#realestate-form` only wrote a current-month `POST /api/networth`
   snapshot for a `real_estate` account, Bulk Monthly Balance Entry + Manage
   Accounts on **Data & Settings** fully supersede it with month selection and
   atomic multi-account saving, making Investments completely read-focused.
   *Alternative:* Keep `#realestate-form` on Investments (or move it as a
   separate card inside Data & Settings) if you prefer a dedicated Zillow
   reminder prompt.
4. **Sidebar click targets for Property / Loan / Insurance accounts:**
   Clicking `checking`/`savings`/`credit` opens Spending → Transactions filtered
   to that account; clicking `investment`/`retirement`/`529` opens Investments
   with that account's holdings loaded; clicking `real_estate`/`loan`/`insurance`
   opens Net Worth scrolled and highlighted on that account's row.
   *Alternative:* Have `real_estate` accounts open the **Rental** tab
   pre-selected on that property — skipped because a household's primary home
   is also `type = 'real_estate'` and has no rental config.
5. **Keeping `#tab-backup` as the internal tab ID and showing `Backup & Report` as subtitle in the mobile More sheet:**
   Desktop shows **Data & Settings** while keeping `data-tab="backup"` and
   `<section id="tab-backup">`; the mobile More sheet shows **Data & Settings**
   with muted subtext `Imports, Accounts, Backup & Report`. This keeps all
   existing `#8` mobile acceptance tests and `#30` print CSS green without
   modifying frozen acceptance tests.
   *Alternative:* Rename the internal tab key to `data` and update `#8`/`#30`
   tests in a separate owner-approved change — zero visible difference on
   desktop and slightly shorter text in the mobile More sheet.
6. **Whole-dollar vs exact-cent boundary on Net Worth & Cash Flow sub-tables:**
   KPI stat cards, sidebar summaries, and chart axes/tooltips use whole dollars
   (`$12,345`); transaction lists, Cash Flow monthly/category tables, Budget
   Actuals, and Account Balance tables use exact cents (`$12,345.67`).
   *Alternative:* Show whole dollars in the Net Worth Accounts table and Cash
   Flow monthly summary table too — this would round table cells and hide
   cents on account balances.

## Risks for the reviewer

1. **Breaking `#8` mobile acceptance tests (`tests/acceptance/test_008_mobile_friendly_layout_pass.py`):**
   `test_008` strictly asserts: (a) 8 desktop `.tab-btn` elements with exact
   `data-tab` list ending in `"backup"`; (b) 4 `.mobile-sheet-item` elements in
   `#mobile-more-sheet` where item 3 has `data-mobile-tab="backup"` and
   `"Backup & Report" in item.normalized_text`; (c) exact IDs and
   `mobile-cards-table` class on `#transactions-table`, `#budget-table`,
   `.nw-acct-table`, `#manage-accounts-table`, and `#inv-accounts-table` plus
   `data-label`s in their JS renderers; (d) `.mobile-scroll-wrap` /
   `.table-scroll` around tables inside `#csv-review`, `#hold-review`, and
   `#equity-comp-card`. Moving cards to `#tab-backup` must preserve every one
   of those IDs, classes, and wrappers.
2. **Breaking `tests/test_backup_restore_and_plan_report.py` or `@media print`:**
   `test_backup_restore_and_plan_report.py` asserts `#tab-backup`,
   `#plan-report-card`, `#plan-report-view`, `#backup-card`, `#restore-card`,
   `#restore-form`, `Print Plan Report`, `Download Backup (.db)`, and
   `Restore Database` exist. Additionally, because `#tab-backup` now contains
   data-entry cards alongside `#plan-report-card`, forgetting `class="no-print"`
   on any new/moved card inside `#tab-backup` (or forgetting to hide
   `#accounts-sidebar` in `@media print`) will leak forms or the sidebar onto
   printed Plan Summary Reports.
3. **Partial writes on `POST /api/networth/bulk`:**
   If the endpoint inserts rows in a loop before validating every `account_id`
   exists (or commits per row), a bad `account_id` at index 2 will leave index
   0 persisted. Validate all entries and account IDs up front before any write,
   and let the single SQLite transaction commit only once all upserts succeed.
4. **Sidebar click race condition with `loadSpendingTab()`:**
   When clicking a `checking`/`savings`/`credit` account in the sidebar from
   another tab, `showTab('spending')` runs `loadSpendingTab()`, which
   asynchronously initializes `#spending-month` and calls `loadTransactions()`.
   If `loadSpendingTab()` resets `#tx-account` or `#tx-all-dates`, or if its
   earlier request resolves after the sidebar-filtered request, the filtered
   view will be overwritten. Set the filter state cleanly and guard with the
   existing transaction request sequence counter.
5. **Negative zero, minus-sign placement, and multi-currency rounding:**
   Watch for `-0` producing `-$0` or `-$0.00`, `Math.round(-0.1)` edge cases,
   Unicode minus `−` left over in Retirement deltas, `JPY` zero-decimal
   formatting vs 2-decimal `USD`/`HKD`/`EUR` exact-cent formatting, and Chart.js
   y-axis tick callbacks still formatting negative ticks as `-$5,000` (never
   `$-5,000`).
6. **Stale sidebar after mutations:**
   Because the sidebar stays visible across all tabs on desktop, saving bulk
   balances, editing/deleting an account, updating/fetching an FX rate, or
   restoring a database while on **Data & Settings** must immediately call
   `loadAccountsSidebar()` so the sidebar Net Worth never disagrees with the
   just-saved data.
7. **Horizontal overflow or cramped charts at `1024px–1280px`:**
   At `1024px` with a `280px` sidebar, the main column is ~`744px` wide. Ensure
   `.app-shell > *` and `.dash-body` set `min-width: 0` so `.grid-2`, wide
   tables, and Chart.js canvases shrink or scroll cleanly inside their wrappers
   instead of pushing the page wider than the viewport.
