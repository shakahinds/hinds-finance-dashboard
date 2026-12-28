# 021 Verification Report: Reading layout, accounts sidebar, and Data & Settings

- **Issue:** #21
- **PR:** https://github.com/shakahinds/hinds-finance-dashboard/pull/72
- **Branch:** `feat/021-reading-layout-sidebar-and-data-entry`
- **Commit verified:** `6e9c6e3` (after last implementer commit `7cfef6a`)
- **Verifier model:** Gemini 4 Neon (Medium)
- **Date:** 2026-12-28
- **Environment:** Isolated worktree on macOS arm64, seeded demo database (`scripts/seed_demo_db.py`, login `shaka` / `demo`), FastAPI / Uvicorn on `http://127.0.0.1:8121`, headless Chromium (Playwright) at `1440×900`, `1280×800`, `393×852`, and `@media print`.
- **Full pytest suite:** `551 passed in 47.04s` (`tests/acceptance/test_021_reading_layout_sidebar_and_data_entry.py`: `21 passed`).

## Summary

- **PASS:** 18 / 18
- **FAIL:** 0 / 18
- **Not checked:** 0 / 18
- **Browser page errors:** 0

## Acceptance Criteria Verdicts

1. **PASS** — `POST /api/networth/bulk` saves multi-currency snapshots in request order, converts FX accurately, upserts in place, and updates `GET /api/networth`.
   - Live check against `http://127.0.0.1:8121` with USD `529` account (`balance: 12500.5`) and `HKD` savings account (`rate_to_usd: 0.128`, `balance: 78000.0`) returned `200 OK` with `month: "2026-12"`, `saved_count: 2`, and `snapshots` in request order with `balance_usd: 12500.5` and `balance_usd: 9984.0`.
   - Re-posting `month: "2026-12"` with updated USD balance `13000.25` returned `200 OK` with identical snapshot `id`s (`[92, 93]`), confirming in-place upsert with no duplicate rows, and subsequent `GET /api/networth` returned both updated balances.

2. **PASS** — `POST /api/networth/bulk` validates inputs before writing and enforces atomic all-or-nothing transactions.
   - Live HTTP responses on `http://127.0.0.1:8121`: `422` for `month: "2026-13"` and `"2026-1"`, `422` for `entries: []`, `422` for duplicate `account_id`, `422` for non-finite balances (`NaN`, `Infinity`, `-Infinity`).
   - Posting `month: "2026-11"` with `[valid_account_id, 999999]` returned `404` (`account_id not found: 999999`), and subsequent `GET /api/networth` confirmed `[]` snapshots for `valid_account_id` in `2026-11` (zero partial writes).

3. **PASS** — Unauthenticated `POST /api/networth/bulk` returns `401` and writes no rows.
   - Unauthenticated `POST http://127.0.0.1:8121/api/networth/bulk` returned `401 {"detail": "Not authenticated"}`.

4. **PASS** — `GET /api/networth` exposes `beneficiary` on `accounts[]` for `529` accounts and `null` for others.
   - Created temporary `529` account with `beneficiary: "Caylee"` on the live server; `GET /api/networth` returned `"beneficiary": "Caylee"` for that account and `"beneficiary": None` for all 8 other demo accounts.

5. **PASS** — Desktop accounts sidebar markup, responsive/print CSS, and script contract pass in `GET /`.
   - Verified via `test_ac5_desktop_accounts_sidebar_markup_css_and_script` (PASS) and live DOM inspection: `#app-shell`, `#accounts-sidebar` (`aria-label="Accounts summary"`), `#sidebar-toggle-btn` (`aria-controls="accounts-sidebar"`, `aria-expanded`), `#sidebar-networth`, `#sidebar-accounts-list`, `@media (min-width: 1024px)` (`280px` sticky sidebar + `.sidebar-collapsed`), `@media (max-width: 1023px)` and `@media print` hiding rules, and `loadAccountsSidebar`, `toggleAccountsSidebar`, `navigateToSidebarAccount`, `hfd_sidebar_collapsed`, and 4 buckets (`Cash`, `Investments`, `Property`, `Debts`).

6. **PASS** — Top-level desktop nav (8 tabs), mobile More sheet (4 items), and consolidated `#tab-backup` (Data & Settings) match contract with zero external asset URLs.
   - Verified via `test_ac6_navigation_and_consolidated_data_settings_tab` (PASS) and live browser inspection: 8 `.tab-btn` elements in exact order with `backup` labeled `Data & Settings`; mobile More sheet `backup` button displays `Data & Settings` + `Imports, Accounts, Backup & Report`; `#tab-backup` contains `#data-settings-nav` and all 9 cards with `.no-print` on every data-entry/backup/restore card and omitted on `#plan-report-card`; zero external URLs.

7. **PASS** — Reading tabs (`#tab-spending`, `#tab-networth`, `#tab-investments`) omit moved data-entry forms while preserving all reading cards and tables.
   - Verified via `test_ac7_reading_tabs_cleaned_of_data_entry_forms` (PASS) and live DOM checks across all three tabs.

8. **PASS** — Cross-tab jump functions and `submitBulkBalances` route to `#tab-backup` and refresh `#accounts-sidebar`.
   - Verified via `test_ac8_cross_tab_jump_functions_and_bulk_submit_script` (PASS) and live browser clicks in criteria 15 and 16.

9. **PASS** — Canonical money formatters (`formatWholeMoney`, `formatExactMoney`, `formatCompactMoney`), call sites, and `tabular-nums` CSS pass contract.
   - Verified via `test_ac9_money_formatting_helpers_callsites_and_tabular_nums_css` (PASS) and live computed-style / rendered-text audit in criterion 17.

10. **PASS** — At `1440×900` (and `1280×800`) on Home, `#accounts-sidebar` renders cleanly on the left with matching whole-dollar Net Worth and all 4 account groups.
    - `#accounts-sidebar` rendered at `280px` wide to the left of `.dash-body` with zero horizontal overflow at both `1440×900` (`scrollWidth: 1440`) and `1280×800` (`scrollWidth: 1280`).
    - Sidebar Net Worth `$1,853,850` (`Assets $2,165,650`, `Debts $311,800`, `as of November 2026`) matched Home's Net Worth card (`$1,853,850`) to the dollar, with groups **Cash** (`$18,000`), **Investments** (`$1,297,650`), **Property** (`$850,000`), and **Debts** (`$311,800`).
    - Screenshots: [01-home-desktop-1440.png](021-reading-layout-sidebar-and-data-entry.verification/01-home-desktop-1440.png), [02-home-desktop-1280.png](021-reading-layout-sidebar-and-data-entry.verification/02-home-desktop-1280.png).

11. **PASS** — `#sidebar-toggle-btn` collapses the sidebar, expands `.dash-body` without overflow, persists across reload via `localStorage`, and restores cleanly.
    - Clicking `#sidebar-toggle-btn` set `#accounts-sidebar` to `display: none`, `aria-expanded="false"`, `localStorage.hfd_sidebar_collapsed="true"`, and `.dash-body` width to `1140px` with zero overflow.
    - After full page reload and sign-in, collapsed state persisted (`display: none`, `aria-expanded="false"`). Clicking `#sidebar-toggle-btn` again restored `display: block`, `aria-expanded="true"`, `localStorage.hfd_sidebar_collapsed="false"`.
    - Screenshot: [03-sidebar-collapsed-1440.png](021-reading-layout-sidebar-and-data-entry.verification/03-sidebar-collapsed-1440.png).

12. **PASS** — Clicking accounts across all 4 sidebar groups navigates to the right tab, applies filters/highlights, and scrolls to the target panel/row.
    - **Demo Checking** (Cash) and **Demo Credit Card** (Debts) navigated to Spending, set `#tx-account` to `"1"` / `"2"`, checked `#tx-all-dates`, displayed only that account's rows (`60` Demo Checking rows; `96` Demo Credit Card rows), and scrolled to `#transactions-card`.
    - **Joint Brokerage** and **Alex 401(k)** (Investments) navigated to Investments, applied `sidebar-row-highlight` to their `#inv-accounts-table` row, and opened their holdings panel in `#holdings-table-wrap`.
    - **Home** (Property) and **Mortgage** (Debts) navigated to Net Worth, kept their groups expanded, applied `sidebar-row-highlight` to their `#nw-accounts-card` row, and scrolled each row into view.
    - Screenshots: [04-sidebar-click-checking-spending.png](021-reading-layout-sidebar-and-data-entry.verification/04-sidebar-click-checking-spending.png), [05-sidebar-click-brokerage-investments.png](021-reading-layout-sidebar-and-data-entry.verification/05-sidebar-click-brokerage-investments.png), [06-sidebar-click-home-networth.png](021-reading-layout-sidebar-and-data-entry.verification/06-sidebar-click-home-networth.png).

13. **PASS** — Home, Spending, Net Worth, and Investments render as clean reading views without moved data-entry forms.
    - **Spending** card order: `cashflow-card` → `recurring-card` → `By Account` → `transactions-card`; `#csv-import-form` and `#manage-categories-card` absent.
    - **Net Worth** has `#nw-range`, 3 `.stat-box` KPIs, `#networth-line-chart`, `#nw-accounts-card`, `#nw-trackers-section`, `#insurance-card`; `#networth-form`, `#manage-accounts-table`, and `#fx-rates-card` absent.
    - **Investments** has `#inv-accounts-table`, `#holdings-table-wrap`, `#equity-comp-card`; `#holdings-import-form` and `#realestate-form` absent.
    - Screenshots: [07-spending-clean-1440.png](021-reading-layout-sidebar-and-data-entry.verification/07-spending-clean-1440.png), [08-networth-clean-1440.png](021-reading-layout-sidebar-and-data-entry.verification/08-networth-clean-1440.png), [09-investments-clean-1440.png](021-reading-layout-sidebar-and-data-entry.verification/09-investments-clean-1440.png).

14. **PASS** — **Data & Settings** (`#tab-backup`) displays the 6-button in-page jump bar and all 9 consolidated workflows.
    - `#data-settings-nav` rendered `Imports`, `Balances`, `Accounts`, `FX Rates`, `Categories`, `Backup & Report`.
    - All 9 cards (`#import-transactions-card`, `#import-holdings-card`, `#bulk-balance-card`, `#manage-accounts-card` with `#add-account-form`, `#fx-rates-card`, `#manage-categories-card`, `#plan-report-card`, `#backup-card`, `#restore-card`) were present and accessible.
    - Screenshot: [10-data-settings-1440.png](021-reading-layout-sidebar-and-data-entry.verification/10-data-settings-1440.png).

15. **PASS** — Bulk Monthly Balance Entry saves multiple accounts in one `POST /api/networth/bulk` request, leaves blank accounts untouched, and immediately updates table references and `#accounts-sidebar`.
    - Entered `19500` for Demo Checking (`id=1`) and `1500` for Demo Credit Card (`id=2`) for `2026-12` and clicked **Save Balances**.
    - Network monitor confirmed a single `POST /api/networth/bulk` with 2 entries.
    - Inline status displayed `✅ Saved 2 balances for 2026-12.`, table references updated to `Saved for 2026-12: $19,500.00` and `$1,500.00`, untouched Home remained `Latest (2026-11): $850,000.00`, and `#accounts-sidebar` immediately updated Net Worth from `$1,853,850` → `$1,855,650` and both account rows (`$19,500` and `$1,500`).
    - Screenshot: [11-bulk-balance-saved-1440.png](021-reading-layout-sidebar-and-data-entry.verification/11-bulk-balance-saved-1440.png).

16. **PASS** — Monthly Check-In 1-click jump buttons route to the expected tabs, sections, month, and focused inputs.
    - Clicking **Import CSV** switched to Data & Settings, scrolled to `#import-transactions-card`, and focused `#csv-file`.
    - Clicking **Update Balance** (`checkinUpdateBalance(3, '2026-12')`) switched to Data & Settings, set `#bulk-balance-month` to `2026-12`, scrolled to `#bulk-balance-card`, and focused `#bulk-bal-input-3`.
    - With a `2026-11` transaction marked `Uncategorized`, switching Check-In to Last Month and clicking **Review month** switched to Spending (`tab-spending`), set `#tx-category` to `Uncategorized`, displayed the 1 matching transaction, and scrolled to `#transactions-card`.
    - Screenshot: [12-checkin-update-balance-jump.png](021-reading-layout-sidebar-and-data-entry.verification/12-checkin-update-balance-jump.png).

17. **PASS** — Rendered numbers across all 8 tabs follow the whole-dollar KPI/sidebar vs exact-cent table rules with ASCII `-` before `$` and `tabular-nums`.
    - KPI cards across Home (`$1,855,650`), Spending Cash Flow (`$12,400`, `$3,478`, `$8,922`), Recurring (`$2,865`, `$34,375`), Net Worth (`$2,167,150`, `$311,500`, `$1,855,650`, Emergency Fund `$19,500`, `$10,465`, `$20,929`, Debt `$310,000`), Rental (`$850,000`), Retirement (`$675,200`, `$221,550`, `$400,900`, `$2.12M`), Plan Report (`$2,167,150`, `$311,500`, `$1,855,650`), and all sidebar figures displayed whole dollars.
    - Transactions (`-$2,500.00`, `-$244.24`, `$6,200.00`), Budget 2026-11 Actuals (`$2,400.00`, `$613.56`, `$118.46`), Net Worth / Investments / Plan Report account tables (`$19,500.00`, `$400,900.00`, `$675,200.00`, `-$311,500.00`) displayed exact cents with thousands commas.
    - Zero occurrences of broken `$-` or Unicode `−$` across all 8 tabs; computed `font-variant-numeric` returned `tabular-nums` on table cells, KPI stat values, and sidebar balance elements.

18. **PASS** — At `393×852` mobile viewport, sidebar and toggle are hidden, 5-button bottom nav is fixed, More → Data & Settings opens with zero horizontal page overflow, and `@media print` prints only `#plan-report-card`.
    - Mobile Home (`393×852`): `#accounts-sidebar` and `#sidebar-toggle-btn` computed `display: none`; `#mobile-bottom-nav` was `position: fixed` with `5` buttons; `scrollWidth === 393 === innerWidth`.
    - Mobile More → **Data & Settings** (`Imports, Accounts, Backup & Report`): opened `#tab-backup` cleanly with `scrollWidth === 393 === innerWidth` and hidden sidebar.
    - `@media print` emulation on `#tab-backup`: `#accounts-sidebar` and `#sidebar-toggle-btn` computed `display: none`, every `.no-print` element computed `display: none`, and `visibleCards` contained only `["plan-report-card"]`.
    - Screenshots: [13-mobile-home-393.png](021-reading-layout-sidebar-and-data-entry.verification/13-mobile-home-393.png), [14-mobile-data-settings-393.png](021-reading-layout-sidebar-and-data-entry.verification/14-mobile-data-settings-393.png), [15-print-plan-report.png](021-reading-layout-sidebar-and-data-entry.verification/15-print-plan-report.png).
