# 015: Cash flow view: income, spending, and savings by month — verification

- Issue: #15 · PR: #41 · Branch: `feat/015-cash-flow-view-income-spending-a` · Commit verified: `906200d` (implementer `4f8a540`)
- Verifier model: Gemini 4 Neon (High) (Google) via agy
- Date: 2026-12-25 (`C = 2026-12`, `L = 2026-11`)
- Environment: fresh demo database built via `scripts/seed_demo_db.py`, live uvicorn server on `http://127.0.0.1:8115` (plus isolated temporary databases for API criteria 1–10 and empty-checkout uvicorn run on `127.0.0.1:8115` with `FINANCE_PIN_SHAKA=demo` for criterion 20; all temporary servers stopped and temporary `data/finance.db` deleted before commit), headless Chromium `161.0.8219.4` via Playwright, zero browser console errors.

## Summary

- **PASS:** 22 / 22
- **FAIL:** 0
- **Not checked:** 0
- **Test suite health:** `.venv/bin/python -m pytest -q` → `249 passed in 77.84s`.

## API acceptance criteria (1–11)

Criteria 1–10 were verified against `backend.main:app` on isolated temporary databases matching the spec's households; criterion 11 was verified directly over HTTP against the live uvicorn server at `http://127.0.0.1:8115` seeded with `scripts/seed_demo_db.py`.

1. **PASS** — Empty database response and 401 authentication enforcement.
   - Authenticated `GET /api/cashflow` on a database with no accounts returned `200` with exact payload:
     ```json
     {"month": null, "months": [], "totals": null, "categories": null}
     ```
   - After clearing the session cookie, both `GET /api/cashflow` and `GET /api/cashflow/transactions?month=2026-03&kind=spending&category=Groceries` returned `401`.

2. **PASS** — March household 12-month window (`2025-04` through `2026-03`), February/March entries, and `totals`.
   - `GET /api/cashflow?month=2026-03` returned `month: "2026-03"` and 12 entries from `2025-04` to `2026-03` in order.
   - First 10 entries each matched `{"month": <m>, "income": 0.0, "spending": 0.0, "net": 0.0, "savings_rate": null, "has_transactions": false}`.
   - Last two entries and `totals`:
     ```json
     {"month": "2026-02", "income": 6600.0, "spending": 2875.25, "net": 3724.75, "savings_rate": 56.4, "has_transactions": true}
     {"month": "2026-03", "income": 6812.5, "spending": 2864.49, "net": 3948.01, "savings_rate": 58.0, "has_transactions": true}
     {"income": 13412.5, "spending": 5739.74, "net": 7672.76, "savings_rate": 57.2}
     ```

3. **PASS** — March household `categories` breakdown, ordering, exclusion of `Medical Claim Reimbursement`, and sum agreement.
   - `GET /api/cashflow?month=2026-03` returned exact `categories`:
     ```json
     {
       "income": [
         {"category": "Income", "amount": 5012.5, "count": 2},
         {"category": "Rental Income", "amount": 1800.0, "count": 1}
       ],
       "spending": [
         {"category": "Rent/Mortgage", "amount": 2000.0, "count": 1},
         {"category": "Groceries", "amount": 374.5, "count": 3},
         {"category": "Rental Property Expenses", "amount": 300.0, "count": 1},
         {"category": "Transfer", "amount": 80.0, "count": 1},
         {"category": "Uncategorized", "amount": 59.99, "count": 2},
         {"category": "Healthcare", "amount": 50.0, "count": 2}
       ]
     }
     ```
   - `Medical Claim Reimbursement` appeared in neither list; spending categories summed to `2864.49` (`months[11].spending`) and income categories summed to `6812.5` (`months[11].income`).

4. **PASS** — March household `GET /api/cashflow/transactions` for `kind=spending` (`Healthcare`, `Groceries`, `Transfer`, `Uncategorized`).
   - `Healthcare`: `total = 50.0`, 2 transactions newest first: `(2026-03-25, HEALTH PLAN CLAIM, Checking, 150.0, Medical Claim Reimbursement, -150.0)`, `(2026-03-18, CLINIC, Checking, -200.0, Healthcare, 200.0)`.
   - `Groceries`: `total = 374.5`, 3 transactions newest first: `(2026-03-10, FRESH MARKET REFUND, Card, -25.5, Groceries, -25.5)`, `(2026-03-06, DEBIT FRESH MARKET, Checking, -100.0, Groceries, 100.0)`, `(2026-03-04, FRESH MARKET, Card, 300.0, Groceries, 300.0)`.
   - `Transfer`: `total = 80.0`, 1 transaction: `(2026-03-15, ZELLE PAYMENT TO JORDAN, Checking, -80.0, Transfer, 80.0)` (internal transfers and both sides of card payment excluded).
   - `Uncategorized`: `total = 59.99`, 2 transactions newest first: `(2026-03-26, HARDWARE STORE, Checking, -40.0, null, 40.0)`, `(2026-03-11, UNKNOWN MERCHANT, Card, 19.99, Uncategorized, 19.99)` (`MYSTERY DEPOSIT` and `Property tax Q1` excluded).

5. **PASS** — March household `GET /api/cashflow/transactions` for `kind=income` and zero-match categories.
   - `kind=income&category=Income`: `total = 5012.5` with `(2026-03-28, INTEREST PAID, Savings, 12.5, Income, 12.5)` and `(2026-03-01, ACME PAYROLL, Checking, 5000.0, Income, 5000.0)`.
   - `kind=income&category=Rental Income`: `total = 1800.0` with only `(2026-03-02, RENT FROM TENANT, Checking, 1800.0, Rental Income, 1800.0)` (Rental House entry excluded).
   - `kind=income&category=Medical Claim Reimbursement` and `kind=spending&category=Dining` both returned `200` with `total: 0.0` and `transactions: []`.

6. **PASS** — Full click-through consistency across all 8 March categories (2 income + 6 spending).
   - For every entry in `categories.income` and `categories.spending` of `GET /api/cashflow?month=2026-03`, `GET /api/cashflow/transactions` returned `total == entry.amount`, `len(transactions) == entry.count`, and `round(sum(counted), 2) == total`.

7. **PASS** — Edge months (`2025-11` real-estate only, `2025-12` negative savings rate, `2026-01` zero income) and updated window totals.
   - `2025-11`: `{"month": "2025-11", "income": 0.0, "spending": 0.0, "net": 0.0, "savings_rate": null, "has_transactions": false}`.
   - `2025-12`: `{"month": "2025-12", "income": 1000.0, "spending": 2000.0, "net": -1000.0, "savings_rate": -100.0, "has_transactions": true}`.
   - `2026-01`: `{"month": "2026-01", "income": 0.0, "spending": 100.0, "net": -100.0, "savings_rate": null, "has_transactions": true}`.
   - `2026-02` and `2026-03` remained unchanged; `totals` was `{"income": 14412.5, "spending": 7839.74, "net": 6572.76, "savings_rate": 45.6}`.

8. **PASS** — Default month `M` ignores current calendar month `C` (`2026-12`) and supports explicit `month=<C>`.
   - With `ACME PAYROLL` ($100) on `2026-10-10` and `2026-12-01`, `GET /api/cashflow` returned `month: "2026-10"` (matching `GET /api/home`), with last entry `2026-10` (`income: 100.0`).
   - After adding `2026-11-10`, `GET /api/cashflow` returned `month: "2026-11"`.
   - Explicit `GET /api/cashflow?month=2026-12` ended with `{"month": "2026-12", "income": 100.0, "spending": 0.0, "net": 100.0, "savings_rate": 100.0, "has_transactions": true}`.

9. **PASS** — Agreement between `GET /api/cashflow?month=2026-03` and `GET /api/home?month=2026-03`.
   - `months[11]` (`income: 6812.5`, `spending: 2864.49`) matched `home.cash_flow`, and `months[10]` (`income: 6600.0`, `spending: 2875.25`) matched `home.cash_flow.previous`.

10. **PASS** — Query parameter validation (`422` responses).
    - `GET /api/cashflow` with `month=2026-13`, `2026-3`, and `March` all returned `422`.
    - `GET /api/cashflow/transactions` with missing `month`, missing `kind`, missing `category`, `kind=transfer`, `category=` (empty), and `month=2026-13` all returned `422`.

11. **PASS** — Demo database verification against live uvicorn server (`http://127.0.0.1:8115`).
    - `GET /api/cashflow` returned `month: "2026-11"` (`L`), with all 12 `months` matching `GET /api/spending/baseline` in order, every month having `income: 12400.0`, `has_transactions: true`, and `spending == baseline.months[i].total`.
    - Last entry: `{"month": "2026-11", "income": 12400.0, "spending": 3478.16, "net": 8921.84, "savings_rate": 72.0, "has_transactions": true}`, matching `GET /api/home` `cash_flow.spending` (`3478.16`).
    - `totals`: `{"income": 148800.0, "spending": 42071.54, "net": 106728.46, "savings_rate": 71.7}`.
    - `categories` matched exact spec values for `Income` (2 txns, `12400.0`) and all 6 spending categories (`Rent/Mortgage` `2400.0`, `Groceries` `613.56`, `Utilities` `244.24`, `Dining` `118.46`, `Transportation` `85.91`, `Subscriptions` `15.99`).
    - `GET /api/cashflow/transactions?month=2026-11&kind=spending&category=Groceries` returned 4 `FRESH MARKET` transactions on `Demo Credit Card` (`total: 613.56`). Across all 7 categories of `2026-11` (both kinds), zero returned descriptions contained `PAYMENT`.

## Page acceptance criteria (12–22)

Verified in headless Chromium `161.0.8219.4` at `1280 × 800` (and `390 × 844` for criterion 21) against the live server at `http://127.0.0.1:8115`, signed in as `shaka` / `demo`.

12. **PASS** — Initial Spending tab load defaults to `2026-11`, removes the pie chart, and displays November 2026 Cash Flow KPIs below the import card.
    - `#spending-month` defaulted to `2026-11` (November 2026), not `2026-12`.
    - No pie/doughnut chart or "By Category" heading exists anywhere on the tab (`canvases`: `#cashflow-bar-chart` `bar`, `#account-bar-chart` `bar`).
    - Card order top to bottom: Import Transactions → Cash Flow → By Account → Transactions.
    - Cash Flow card displayed `November 2026`, Income `$12,400.00`, Spending `$3,478.16`, Net `$8,921.84` in green (`rgb(48, 209, 88)`), and Savings rate `72.0%`.
    - Evidence: ![Cash Flow Nov 2026 viewport](015-cash-flow-view-income-spending-a.verification/spending-cashflow-nov2026-viewport.png) · ![Cash Flow Nov 2026 full card](015-cash-flow-view-income-spending-a.verification/spending-cashflow-nov2026-card.png)

13. **PASS** — 12-month bar chart (`Dec 2025` to `Nov 2026`), Income/Spending legend, and uniform Income bar heights.
    - `#cashflow-bar-chart` is a Chart.js `bar` chart with 12 month labels `Dec 2025` through `Nov 2026`, two datasets (`Income` `#30d158` and `Spending` `#ff453a`), and a visible legend naming `Income` and `Spending`.
    - All 12 rendered Income bars measured identical pixel height (`695.41 px`, spread `0.0 px`).
    - Evidence: ![Cash Flow chart and card](015-cash-flow-view-income-spending-a.verification/spending-cashflow-nov2026-card.png)

14. **PASS** — 12-month table ordering, columns, highlighted chosen month, and `12 months` totals row.
    - Table columns: `Month`, `Income`, `Spending`, `Net`, `Savings rate`.
    - 12 month rows listed `Dec 2025` through `Nov 2026` oldest first; `Nov 2026` row highlighted (`.cf-chosen`) with `$12,400.00`, `$3,478.16`, `$8,921.84`, `72.0%`.
    - Final `12 months` row displayed `$148,800.00`, `$42,071.54`, `$106,728.46`, `71.7%`.
    - Evidence: ![Cash Flow 12-month table](015-cash-flow-view-income-spending-a.verification/spending-cashflow-nov2026-card.png)

15. **PASS** — Spending and Income category lists, ordering, proportional HTML bars, and exclusion of `Transfer`.
    - `Spending by category — November 2026` listed in exact order with proportional HTML `.cf-bar-fill` widths:
      - `Rent/Mortgage` `$2,400.00` `69%` (`69.00%`, `240.0 px`)
      - `Groceries` `$613.56` `18%` (`17.64%`, `62.4 px`)
      - `Utilities` `$244.24` `7%` (`7.02%`, `24.8 px`)
      - `Dining` `$118.46` `3%` (`3.41%`, `12.1 px`)
      - `Transportation` `$85.91` `2%` (`2.47%`, `8.8 px`)
      - `Subscriptions` `$15.99` `0%` (`0.46%`, `1.6 px`)
    - `Income by category — November 2026` listed only `Income` `$12,400.00` without a share column. Neither list showed `Transfer`.
    - Evidence: ![Categories Nov 2026](015-cash-flow-view-income-spending-a.verification/spending-cashflow-nov2026-card.png)

16. **PASS** — Category click-through drill-down toggle and single-open exclusivity.
    - Clicking `Groceries` opened a drill-down directly underneath it with 4 `FRESH MARKET` rows on `Demo Credit Card`, newest first (`2026-11-25` `$146.27`, `2026-11-18` `$176.14`, `2026-11-11` `$144.66`, `2026-11-04` `$146.49`) and `Total $613.56`.
    - Clicking `Groceries` again closed the list.
    - Re-opening `Groceries` and then clicking `Income` closed `Groceries` and opened `Income` with the 2 `ACME CORP PAYROLL` rows (`2026-11-15` and `2026-11-01`, `$6,200.00`, `Demo Checking`) and `Total $12,400.00`.
    - Evidence: ![Groceries drill-down](015-cash-flow-view-income-spending-a.verification/spending-drilldown-groceries.png) · ![Income drill-down](015-cash-flow-view-income-spending-a.verification/spending-drilldown-income.png)

17. **PASS** — Switching month picker to October 2026 updates figures, 12-month table (`Nov 2025` dashes), category headings, By Account chart, and Transactions table.
    - Figures updated to `October 2026`: Income `$12,400.00`, Spending `$3,570.61`, Net `$8,829.39`, Savings rate `71.2%`.
    - Table first row was `Nov 2025` with `—` in every figure column (`["Nov 2025", "—", "—", "—", "—"]`); `12 months` row read `$136,400.00`, `$38,593.38`, `$97,806.62`, `71.7%`.
    - Category lists were headed `Spending by category — October 2026` and `Income by category — October 2026`.
    - `By Account` chart updated to match `GET /api/spending/summary?month=2026-10` (`Demo Credit Card: 1538.93`, `Demo Checking: 7290.46`, distinct from November's `1666.08` / `7255.76`), and all 13 Transactions table rows were dated `2026-10-*`.
    - Evidence: ![Cash Flow Oct 2026](015-cash-flow-view-income-spending-a.verification/spending-oct2026-card.png)

18. **PASS** — Home `Open Spending` link opens Spending on November 2026 with matching figure.
    - Home tab displayed `$3,478` rounded Spending for November 2026; clicking `Open Spending` switched to Spending with `#spending-month = 2026-11` and Cash Flow Spending `$3,478.16`.
    - Evidence: ![Home Open Spending](015-cash-flow-view-income-spending-a.verification/home-open-spending-nov2026.png)

19. **PASS** — Recategorizing November `STREAMFLIX` to `Uncategorized` refreshes Cash Flow in place.
    - Changing the November `STREAMFLIX` row from `Subscriptions` to `Uncategorized` in the Transactions table reloaded the Cash Flow card without leaving the tab or changing the month (`2026-11`): `Subscriptions` disappeared from `Spending by category — November 2026`, `Uncategorized` `$15.99` appeared, and Spending remained `$3,478.16`.
    - Evidence: ![After recategorizing STREAMFLIX](015-cash-flow-view-income-spending-a.verification/spending-after-recategorize.png)

20. **PASS** — Empty checkout (no database, `FINANCE_PIN_SHAKA=demo`) empty state and current-month picker.
    - Starting uvicorn on `127.0.0.1:8115` with no `data/finance.db` and `FINANCE_PIN_SHAKA=demo`, signing in as `shaka` / `demo`, and opening Spending displayed `No full month of transactions yet.` with none of `$0`, `NaN`, `null`, or `undefined` in the card, and `#spending-month` set to `2026-12` (current month `C`).
    - Evidence: ![Empty DB Cash Flow card](015-cash-flow-view-income-spending-a.verification/spending-empty-db.png)

21. **PASS** — Narrow mobile viewport (`390 × 844`) layout without horizontal page overflow.
    - `document.documentElement.scrollWidth = 390` equals `window.innerWidth = 390` (no horizontal page scrolling).
    - Cash Flow card fit inside the viewport (`left: 32 px`, `right: 358 px`), category rows fit (`max right: 334 px`), and the 12-month table scrolled inside its own container (`overflow-x: auto`, `scrollWidth: 504 px`, `clientWidth: 278 px`, `right: 334 px`).
    - Evidence: ![Mobile 390px viewport](015-cash-flow-view-income-spending-a.verification/spending-mobile-390px-viewport.png) · ![Mobile 390px full card](015-cash-flow-view-income-spending-a.verification/spending-mobile-390px-card.png)

22. **PASS** — Stopped server error state clears previous month's figures and displays Retry.
    - With Spending open on November 2026, stopping the uvicorn server on port `8115` and changing `#spending-month` to `2026-10` replaced the card body with `Could not load cash flow.` and a visible `Retry` button; zero figures, table rows, or charts from November 2026 remained in the card (`visibleTables: 0`, `visibleCanvases: 0`).
    - Evidence: ![Stopped server error state](015-cash-flow-view-income-spending-a.verification/spending-error-stopped-server.png)
