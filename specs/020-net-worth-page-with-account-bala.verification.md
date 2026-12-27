# Verification Report: 020 — Net worth page with account balances and change

- **Issue:** #20
- **PR:** #54
- **Branch:** `feat/020-net-worth-page-with-account-bala`
- **Commit verified:** `c6dbb1a` (`c6dbb1a85f10cc1b8ee5a33377931d3b81a9a2d7`)
- **Spec:** `specs/020-net-worth-page-with-account-bala.md`
- **Verifier model:** Gemini Neon Medium (Google / `gemini-4-neon-medium`)
- **Date:** 2026-12-27
- **Environment:** Worktree `/Users/shakahinds/bot-repos/wt-020-net-worth-page-with-account-bala`, uvicorn on `127.0.0.1:8120`, seeded demo DB (`shaka` / `demo`, `C=2026-12`, `L=2026-11`), headless Chromium (`1280×800` desktop and `390×844` mobile), full pytest suite (`308 passed in 27.11s`).

## Summary

- **PASS:** 20
- **FAIL:** 0
- **Not checked:** 0

## Acceptance Criteria Verdicts

### API Criteria (1–11)

1. **PASS** — Empty database responses and unauthenticated 401 guard.
   - `GET /api/networth` and `GET /api/networth?start_month=2025-01&end_month=2025-12` both returned HTTP 200 with `totals == {"assets": 0.0, "liabilities": 0.0, "net_worth": 0.0}`, empty lists for `accounts`, `asset_groups`, `net_worth_by_month`, `snapshots`, `by_type`, and all `change` baseline/delta/as_of fields `null`. Clearing cookies returned HTTP 401.
2. **PASS** — Invalid query parameters rejected with HTTP 422.
   - All five invalid queries (`start_month=2026-13`, `end_month=March`, `month=2026-1`, `start_month=2026-06&end_month=2026-01`, `month=2026-03&start_month=2026-01`) returned HTTP 422.
3. **PASS** — Balances household totals, change summary, Home parity, and carry-forward chart series.
   - `GET /api/networth?start_month=2025-12&end_month=2026-02` returned `totals == {"assets": 588500.0, "liabilities": 21000.0, "net_worth": 567500.0}` matching `GET /api/home` `net_worth.total` (`567500.0`), exact `change` block (`+23500.0 / +4.2%`, `-1000.0 / -4.5%`, `+24500.0 / +4.5%`), and 3-point carry-forward `net_worth_by_month` (`543000.0`, `556500.0`, `567500.0`) with no cliff.
4. **PASS** — Balances household `asset_groups` order, totals, changes, and asset sum parity.
   - `asset_groups` returned `cash` (`17000.0`, `+2000.0`, `13.3%`, 2), `investments` (`53000.0`, `+3000.0`, `6.0%`, 2), `retirement` (`108000.0`, `+8000.0`, `8.0%`, 1), `property` (`400000.0`, `0.0`, `0.0%`, 1), and `other` (`10500.0`, `+10500.0`, `null`, 2) in exact order; sum equals `588500.0`.
5. **PASS** — Balances household per-account fields, staleness boundary, unfunded handling, and debt sign normalization.
   - All 10 accounts matched exact expected fields: `Savings` (`2025-12`, 59 days old on `2026-02-28`) had `is_stale: false`; `Home` (`2025-06`, 243 days old) had `is_stale: true`; `Unfunded Brokerage` had `needs_snapshot: true`, `is_stale: false`, `balance: null`; `Kids 529` had null start/change; `Whole Life` had `change_amount: 2500.0`, `change_pct: null`; `Card` normalized `-2000` -> `2000.0` owed with `change_amount: -500.0`, `change_pct: -25.0`; `Car Loan` had `change_amount: -500.0`, `change_pct: -2.5`.
6. **PASS** — Carry-forward range anchor when `start_month` has no fresh snapshot.
   - `GET /api/networth?start_month=2025-10&end_month=2026-02` anchored `net_worth_by_month[0]` at `{"month": "2025-10", "net_worth": 400000.0}`, ended at `{"month": "2026-02", "net_worth": 567500.0}`, with `start_net_worth: 400000.0`, `net_worth_change: 167500.0`, `net_worth_change_pct: 41.9`.
7. **PASS** — Range starting before any snapshot yields null baselines and changes.
   - `GET /api/networth?start_month=2025-01&end_month=2026-02` returned `totals.net_worth: 567500.0`, `null` for `start_net_worth`/`net_worth_change`/`net_worth_change_pct` and every account's `start_balance`/`change_amount`/`change_pct`, and `net_worth_by_month[0] == {"month": "2025-06", "net_worth": 400000.0}`.
8. **PASS** — Zero starting net worth and negative starting net worth percent-change rules.
   - Zero start (`0.0` -> `3000.0`) returned `net_worth_change: 3000.0`, `net_worth_change_pct: null`. Negative start (`-10000.0` -> `-5000.0`) returned `net_worth_change: 5000.0`, `net_worth_change_pct: 50.0`.
9. **PASS** — Single-snapshot account / zero-length range returns null changes.
   - Both `GET /api/networth` and `GET /api/networth?start_month=2026-05&end_month=2026-05` returned `totals.net_worth: 10000.0` with `null` for `change` baseline/deltas and per-account `change_amount`/`change_pct`.
10. **PASS** — Legacy exact-month `?month=2025-06` preserves non-carry-forward behavior.
    - Account with only a `2024-01` snapshot returned `balance: null`, `month: null`, `needs_snapshot: true`, `is_stale: false`, and `totals.net_worth: 0.0`.
11. **PASS** — Seeded demo database verified live on `127.0.0.1:8120` across All Time, 1 Year, and Last Month.
    - All Time: `totals == {"assets": 2165650.0, "liabilities": 311800.0, "net_worth": 1853850.0}` (matches `/api/home`), `change.net_worth_change == 73800.0` (`+4.1%`, matches `change_12m`), 4 non-empty `asset_groups` (`cash`, `investments`, `retirement`, `property`) summing to `2165650.0`, `unvested_equity_value == 70000.0`, `Alex RSU Plan` flagged `needs_snapshot: true`, all 7 funded accounts `is_stale: false`.
    - 1 Year (`2025-12`..`2026-12`): `net_worth_change == 67650.0` (`+3.8%`), 12 entries from `2025-12` (`1786200.0`) to `2026-11` (`1853850.0`).
    - Last Month (`2026-10`..`2026-11`): `net_worth_change == 6150.0` (`+0.3%`, matches `change_1m`).

### Page Criteria (12–20)

12. **PASS** — Default `1 Year` range and summary header figures, colors, Home parity, and unvested note.
    - Range selector defaults to `1 Year`. Summary displays Total Assets `$2,165,650.00` with `+$67,650.00 (+3.2%)` in green (`rgb(48, 209, 88)`), Total Liabilities `$311,800.00` with `$0.00 (0.0%)` muted, Net Worth `$1,853,850.00` (matches Home `$1,853,850`) with `+$67,650.00 (+3.8%)` in green, and `+ $70,000.00 in unvested equity comp (not included)`.
    - Screenshot: [12-networth-default-1y.png](020-net-worth-page-with-account-bala.verification/12-networth-default-1y.png)
13. **PASS** — Net Worth Over Time chart `$0` Y-axis default and `"Zoom to range"` toggle.
    - Default state has `"Zoom to range"` unchecked, `beginAtZero: true`, Y-axis `$0`–`$2,000,000`. Checking `"Zoom to range"` redraws Y-axis to `$1,780,000`–`$1,860,000` (`beginAtZero: false`). Unchecking returns Y-axis to `$0`–`$2,000,000`.
    - Screenshots: [13a-chart-zero-baseline.png](020-net-worth-page-with-account-bala.verification/13a-chart-zero-baseline.png), [13b-chart-zoomed.png](020-net-worth-page-with-account-bala.verification/13b-chart-zoomed.png)
14. **PASS** — Accounts card replaces old flat table, collapsible Asset sub-groups, unfunded badge, positive debt balances, and per-account details.
    - Old `"Breakdown by Account Type"` heading is absent. Assets (`$2,165,650.00`) shows all 4 non-empty sub-groups (`Cash` `$18,000.00`, `Investments / Brokerage` `$400,900.00`, `Retirement` `$896,750.00`, `Property / Real Estate` `$850,000.00`) expanded (`aria-expanded="true"`). Clicking `Cash` collapses `Demo Checking` (`aria-expanded="false"`, row hidden) and clicking again re-expands it. `Alex RSU Plan` shows `"No balance on file"` and `—` for Updated and Range Change. Debts / Liabilities (`$311,800.00`) lists `Mortgage` (`$310,000.00`) and `Demo Credit Card` (`$1,800.00`) positively. Funded rows show balance, `Nov 2026`, and range change (e.g., `Alex 401(k)` `+$35,200.00 (+5.5%)`).
    - Screenshots: [14a-accounts-expanded.png](020-net-worth-page-with-account-bala.verification/14a-accounts-expanded.png), [14b-accounts-collapsed.png](020-net-worth-page-with-account-bala.verification/14b-accounts-collapsed.png)
15. **PASS** — Range selector switching (`All Time`, `Last Month`, `Custom Range` valid and invalid).
    - `All Time` updates Net Worth change to `+$73,800.00 (+4.1%)`. `Last Month` updates to `+$6,150.00 (+0.3%)`. `Custom Range` reveals start/end month pickers; valid span `2026-05`–`2026-11` updates to `+$36,900.00 (+2.0%)`; invalid span `2026-11`–`2026-05` shows inline message `"Start month must be on or before end month."` without breaking the page.
    - Screenshots: [15a-range-all-time.png](020-net-worth-page-with-account-bala.verification/15a-range-all-time.png), [15b-range-last-month.png](020-net-worth-page-with-account-bala.verification/15b-range-last-month.png), [15c-range-custom-valid.png](020-net-worth-page-with-account-bala.verification/15c-range-custom-valid.png), [15d-range-custom-invalid.png](020-net-worth-page-with-account-bala.verification/15d-range-custom-invalid.png)
16. **PASS** — Stale account (`Old CD`, `$25,000` at `2026-07` = `L-4`) badge, totals increase, and smooth carry-forward chart.
    - `Old CD` appears under `Cash` with `$25,000.00`, `Jul 2026` + amber `"Stale"` badge, and `—` change. Total Assets increases to `$2,190,650.00`, Net Worth to `$1,878,850.00`, and chart smoothly carries the `+$25,000` balance from `2026-07` (`1854250`) through `2026-11` (`1878850`) with no cliff.
    - Screenshot: [16-old-cd-stale-carryforward.png](020-net-worth-page-with-account-bala.verification/16-old-cd-stale-carryforward.png)
17. **PASS** — Negative net worth (`Bridge Loan`, `$3,000,000` at `2026-11`) formatting, color, and Y-axis below `$0`.
    - `Bridge Loan` appears under Debts / Liabilities as `$3,000,000.00`, Net Worth displays `-$1,121,150.00` in red (`rgb(255, 69, 58)`), and chart with `"Zoom to range"` unchecked spans `-$1,500,000` to `$2,000,000` keeping `$0` in the Y-axis range.
    - Screenshot: [17-negative-net-worth.png](020-net-worth-page-with-account-bala.verification/17-negative-net-worth.png)
18. **PASS** — Empty database startup (`FINANCE_PIN_SHAKA=demo`) renders clean zero/empty states with no `NaN` or `undefined`.
    - Summary boxes show `$0.00` with `—` for range changes; Accounts card shows `"No asset accounts yet."` and `"No debt accounts yet."`; no `NaN` or `undefined` anywhere on the tab.
    - Screenshot: [18-empty-db-state.png](020-net-worth-page-with-account-bala.verification/18-empty-db-state.png)
19. **PASS** — Stopped server triggers retry failure and displays tappable `Error — tap to retry` with cleared change lines.
    - After stopping uvicorn and changing range selector to `All Time`, all three summary boxes display `Error — tap to retry` with no stale change figures remaining.
    - Screenshot: [19-error-retry-state.png](020-net-worth-page-with-account-bala.verification/19-error-retry-state.png)
20. **PASS** — Mobile 390 px viewport renders cleanly with zero horizontal page overflow.
    - At `390×844`, `document.documentElement.scrollWidth === 390` (`window.innerWidth === 390`, `overflow: false`); all wide account tables sit inside `overflow-x: auto` containers (`parentW: 323`).
    - Screenshot: [20-mobile-390px.png](020-net-worth-page-with-account-bala.verification/20-mobile-390px.png)
