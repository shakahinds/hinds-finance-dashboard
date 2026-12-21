# 014: Home overview page — verification

- Issue: #14 · PR: #33 · Branch: `feat/014-home-overview` · Commit verified: `e20e7d8`
- Verifier model: Gemini 4 Neon (Google)
- Date: 2026-12-21 (`C = 2026-12`, `L = 2026-11`)
- Environment: fresh demo database built via `scripts/seed_demo_db.py`, uvicorn servers on ports 8124–8126 (all stopped on completion), headless Chromium 148.0.7778.96 via Playwright 1.60.0.

## Summary

- **PASS:** 25 / 25
- **FAIL:** 0
- **Not checked:** 0

## API acceptance criteria (1–13)

All API criteria were verified directly against `backend.main:app` on isolated temporary databases for criteria 1–12 and against the live uvicorn server on port 8124 seeded with `scripts/seed_demo_db.py` for criterion 13. Full pytest suite also passed (`146 passed in 50.50s`).

1. **PASS** — Empty database & authentication.
   - Authenticated `GET /api/home` returned `200` with exact keys `month`, `net_worth`, `cash_flow`, `budget`, `retirement`, `attention`:
     ```json
     {"month": null, "net_worth": null, "cash_flow": null, "budget": null, "retirement": null, "attention": []}
     ```
   - Repeating `GET /api/home` after clearing cookies returned `401` (`{"detail":"Not authenticated"}`).

2. **PASS** — Balances household net worth and agreement with `GET /api/networth`.
   - `GET /api/home` returned `net_worth`:
     ```json
     {"as_of_month": "2026-01", "total": 41500.0, "change_1m": 3500.0, "change_12m": 37500.0}
     ```
   - `GET /api/networth` returned `totals.net_worth = 41500.0`.

3. **PASS** — Missing 12-month history and single-balance household.
   - Balances household without the `2024-11` balance returned:
     ```json
     {"as_of_month": "2026-01", "total": 41500.0, "change_1m": 3500.0, "change_12m": null}
     ```
   - Single checking account with one balance (`12345.67` in `2026-01`) returned:
     ```json
     {"as_of_month": "2026-01", "total": 12345.67, "change_1m": null, "change_12m": null}
     ```

4. **PASS** — March household `cash_flow` rules including rental rent/costs on bank accounts and excluding real estate account entries.
   - `GET /api/home?month=2026-03` returned `month: "2026-03"` and:
     ```json
     {"income": 6812.5, "spending": 2864.49, "previous": {"month": "2026-02", "income": 6600.0, "spending": 2875.25}}
     ```

5. **PASS** — March household without February transactions.
   - `GET /api/home?month=2026-03` returned:
     ```json
     {"income": 6812.5, "spending": 2864.49, "previous": null}
     ```

6. **PASS** — Default report month `M` ignores current calendar month `C` (`2026-12`).
   - With transactions in `2026-10` and `2026-12-01`, `GET /api/home` returned `month: "2026-10"`.
   - After adding a transaction in `2026-11`, `GET /api/home` returned `month: "2026-11"`.

7. **PASS** — Empty explicit month and invalid month validation.
   - `GET /api/home?month=2026-07` on the March household returned `200` with `month: "2026-07"`, `cash_flow: {"income": 0, "spending": 0, "previous": null}`, and `budget: {"budgeted": 0, "spent": 0, "over_count": 0, "categories": []}`.
   - `GET /api/home?month=2026-13`, `2026-3`, and `March` each returned `422`.

8. **PASS** — March household budgets, ordering, over-budget flags, and exclusion of zero/income/other-month budgets.
   - `GET /api/home?month=2026-03` returned `budget`:
     ```json
     {
       "budgeted": 3250.0,
       "spent": 2724.5,
       "over_count": 2,
       "categories": [
         {"category": "Rental Property Expenses", "budget": 250.0, "spent": 300.0, "over": true},
         {"category": "Groceries", "budget": 350.0, "spent": 374.5, "over": true},
         {"category": "Healthcare", "budget": 50.0, "spent": 50.0, "over": false},
         {"category": "Rent/Mortgage", "budget": 2500.0, "spent": 2000.0, "over": false},
         {"category": "Dining", "budget": 100.0, "spent": 0.0, "over": false}
       ]
     }
     ```

9. **PASS** — March household with no budgets.
   - `GET /api/home?month=2026-03` returned:
     ```json
     {"budgeted": 0, "spent": 0, "over_count": 0, "categories": []}
     ```

10. **PASS** — Plan household with and without a spending goal.
    - With `retirement_spending_monthly: 6000`, `GET /api/home` returned `retirement: {"success_pct": 43.2, "runs": 1000, "plan_end_year": 2066}`, matching `GET /api/retirement` (`monte_carlo.success_pct = 43.2`, `monte_carlo.runs = 1000`, `summary.plan_end_year = 2066`).
    - Saved without `retirement_spending_monthly`, `GET /api/home` returned `{"success_pct": null, "runs": null, "plan_end_year": 2066}`.

11. **PASS** — Attention list for missing and stale balances.
    - Accounts A (`2026-11`), B (`2026-10`), C (`2026-08`), D (none) returned:
      `[{"kind": "accounts_without_balance", "count": 1, "month": null}, {"kind": "stale_balances", "count": 2, "month": "2026-11"}]`.
    - After giving B a balance in `2026-12`, returned:
      `[{"kind": "accounts_without_balance", "count": 1, "month": null}, {"kind": "stale_balances", "count": 2, "month": "2026-12"}]`.
    - Accounts A, B, C all at `2026-08` returned:
      `[{"kind": "stale_balances", "count": 3, "month": "2026-11"}]`.

12. **PASS** — Attention list ordering and uncategorized count on March household.
    - With no balances, `GET /api/home?month=2026-03` returned:
      `[{"kind": "accounts_without_balance", "count": 4, "month": null}, {"kind": "uncategorized_transactions", "count": 3, "month": "2026-03"}]`.
    - After saving balances dated `2026-11` for all four accounts, returned:
      `[{"kind": "uncategorized_transactions", "count": 3, "month": "2026-03"}]`.

13. **PASS** — Demo seed response against live server (`http://127.0.0.1:8124`).
    - `GET /api/home` returned:
      - `month: "2026-11"`
      - `cash_flow: {"income": 12400.0, "spending": 3478.16, "previous": {"month": "2026-10", "income": 12400.0, "spending": 3570.61}}`
      - `budget`: `budgeted: 3650.0`, `spent: 3462.17`, `over_count: 1`, first category `{"category": "Groceries", "budget": 600.0, "spent": 613.56, "over": true}`, Rent/Mortgage `{"category": "Rent/Mortgage", "budget": 2400.0, "spent": 2400.0, "over": false}`
      - `net_worth: {"as_of_month": "2026-11", "total": 1853850.0, "change_1m": 6150.0, "change_12m": 73800.0}`, matching `GET /api/networth` (`totals.net_worth = 1853850.0`)
      - `retirement: {"success_pct": 53.6, "runs": 1000, "plan_end_year": 2074}`, matching `GET /api/retirement` (`monte_carlo.success_pct = 53.6`)
      - `attention: [{"kind": "accounts_without_balance", "count": 1, "month": null}]`
      - Baseline cross-check: oldest month `2025-12` (`baseline = 3504.84`, `GET /api/home?month=2025-12` `cash_flow.spending = 3504.84`); newest month `2026-11` (`baseline = 3478.16`, `GET /api/home?month=2026-11` `cash_flow.spending = 3478.16`).

## Page acceptance criteria (14–25)

14. **PASS** — Sign-in lands on Home, five blocks fit without scrolling, single-row header matches `main` height.
    - Signed in as `shaka` / `demo` at 1280 × 800. Active tab is `Home`. All five cards render within the viewport (`bottom` max `510.94 px <= 800 px`; `scrollHeight = 800`, `clientHeight = 800`).
    - Tab bar reads `Home`, `Spending`, `Budget`, `Net Worth`, `Investments`, `Rental`, `Retirement` on one row (`top = 16 px`, `height = 36.19 px` for every tab) beside `Hinds Finance`.
    - Header height is `69.1875 px`, identical to `origin/main` (`69.1875 px`).
    - Evidence: ![Home desktop](014-home-overview.verification/home-desktop.png)

15. **PASS** — Net worth block matches Net Worth tab and shows signed green changes.
    - Home displays `$1,853,850`, `as of November 2026`, `+$6,150 in 1 month` (`rgb(48, 209, 88)`), and `+$73,800 in 12 months` (`rgb(48, 209, 88)`).
    - Net Worth tab displays `$1,853,850.00` in its "Net Worth" box.
    - Evidence: ![Home desktop](014-home-overview.verification/home-desktop.png) and ![Net Worth tab](014-home-overview.verification/tab-networth.png)

16. **PASS** — Income and spending block for November 2026.
    - Headed `November 2026`, showing `Income` `$12,400` with `same as October` (muted `rgb(142, 142, 147)`), and `Spending` `$3,478` with `$92 less than October` in green (`rgb(48, 209, 88)`).
    - Evidence: ![Home desktop](014-home-overview.verification/home-desktop.png)

17. **PASS** — Budget block progress bar and over-budget listing.
    - Shows `$3,462 of $3,650 budgeted`, `95%`, a green progress bar filled to `94.854%` (`279.48 px / 294.66 px`), `1 of 5 categories over budget`, and `Groceries: $14 over` in red (`rgb(255, 69, 58)`).
    - Rent/Mortgage (`$2,400.00` of `$2,400`) is not listed as over.
    - Evidence: ![Home desktop](014-home-overview.verification/home-desktop.png)

18. **PASS** — Chance of success block matches Retirement tab figure and color.
    - Home shows `54%` in red (`rgb(255, 69, 58)`) with `of 1,000 simulated markets last through 2074`.
    - Retirement tab "Chance of success" box shows `54%` in the same red (`rgb(255, 69, 58)`).
    - Evidence: ![Home desktop](014-home-overview.verification/home-desktop.png) and ![Retirement tab](014-home-overview.verification/tab-retirement.png)

19. **PASS** — Needs-attention block shows single missing-balance item.
    - Lists exactly one item: `1 account has no balance on file`.
    - Evidence: ![Home desktop](014-home-overview.verification/home-desktop.png)

20. **PASS** — Block links navigate to target tabs and set report month.
    - `Open Net Worth` → activates `Net Worth` tab.
    - `Open Spending` → activates `Spending` tab with `#spending-month = "2026-11"` showing November 2026 transactions (`13` rows).
    - `Open Budget` → activates `Budget` tab with `#budget-month = "2026-11"` showing November 2026 budgets and actuals.
    - `Open Retirement` → activates `Retirement` tab.
    - `1 account has no balance on file` → activates `Net Worth` tab.
    - Clicking `Home` returns to the Home overview.
    - Evidence: ![Spending link](014-home-overview.verification/link-spending-nov.png), ![Budget link](014-home-overview.verification/link-budget-nov.png), ![Net Worth tab](014-home-overview.verification/tab-networth.png), ![Retirement tab](014-home-overview.verification/tab-retirement.png)

21. **PASS** — Live updates after categorizing STREAMFLIX as Uncategorized and saving a December checking balance.
    - After changing November's `STREAMFLIX` transaction to `Uncategorized` on the Spending tab and returning to Home: Needs attention adds `1 transaction in November 2026 has no category`, clicking it opens Spending with `#spending-month = "2026-11"`, and Spending still reads `$3,478`.
    - After saving `18500` for `Demo Checking` in `2026-12` on the Net Worth tab and returning to Home: Net worth updates to `$1,854,350`, `as of December 2026`, `+$500 in 1 month`, `+$68,150 in 12 months`, and Needs attention adds `6 balances are older than December 2026`.
    - Evidence: ![Uncategorized update](014-home-overview.verification/c21-uncategorized.png) and ![December balance update](014-home-overview.verification/c21-december-balance.png)

22. **PASS** — Empty database states with `FINANCE_PIN_SHAKA=demo`.
    - Started server on port 8125 with no `data/finance.db` and `FINANCE_PIN_SHAKA=demo`.
    - After sign-in, Home displays: `No balances on file yet.`, `No full month of transactions yet.` in both Income and Spending and Budget, `No retirement plan saved yet.`, and `Nothing needs attention.`. Confirmed no `$0`, `NaN`, or `undefined` anywhere in the Home panel.
    - Evidence: ![Empty database](014-home-overview.verification/c22-empty-db.png)

23. **PASS** — Narrow 390 px viewport stacks blocks in one column with no horizontal scroll.
    - At 390 × 844, `documentElement.scrollWidth = 390`, `clientWidth = 390`, `body.scrollWidth = 390`.
    - All five cards have `x = 32`, `width = 326`, and strictly increasing `top` coordinates (`358.3`, `570.5`, `818.7`, `1048.0`, `1233.6`).
    - Evidence: ![Mobile 390px](014-home-overview.verification/home-mobile-390.png)

24. **PASS** — Home renders identically when `cdn.jsdelivr.net` is blocked.
    - Intercepted and aborted all requests matching `*cdn.jsdelivr.net*`, signed in at 1280 × 800, and compared rendered Home text and layout: identical to criteria 15–19 (`matches_desktop = true`).
    - Evidence: ![CDN blocked](014-home-overview.verification/home-cdn-blocked.png)

25. **PASS** — Stopped server shows error state and Retry without stale figures.
    - Loaded Home on port 8126, stopped the server, and clicked the `Home` tab.
    - All five blocks were hidden and replaced by `Could not load the overview.` and a `Retry` button; none of the prior figures (`$1,853,850`, `$12,400`, `$3,478`, `$3,462`, `54%`, `November 2026`) remained on screen. (The shared `apiFetch` helper also displayed its standard `Failed to fetch` toast at the bottom.)
    - Restarting the server and clicking `Retry` reloaded the overview cleanly.
    - Evidence: ![Server stopped](014-home-overview.verification/c25-server-stopped.png)
