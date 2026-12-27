# Verification Report: 019 — Transaction search, filters, and CSV export

- **Issue:** #19
- **PR:** #53
- **Branch:** `feat/019-transaction-search-filters-and-c`
- **Commit verified:** `7ea3955` (`7ea3955d4ac2`)
- **Spec:** `specs/019-transaction-search-filters-and-c.md`
- **Verifier model:** Gemini Neon Medium (Google / `gemini-4-neon-medium`)
- **Date:** 2026-12-27
- **Environment:** Worktree `/Users/shakahinds/bot-repos/wt-019-transaction-search-filters-and-c`, uvicorn on `127.0.0.1:8119`, seeded demo DB (`shaka` / `demo`, `C=2026-12`, `L=2026-11`), headless Chromium (`1280×800` desktop and `390×844` mobile), full pytest suite (`371 passed in 30.94s`).

## Summary

- **PASS:** 21
- **FAIL:** 0
- **Not checked:** 0

## Acceptance Criteria Verdicts

### API Criteria (1–12)

1. **PASS** — Empty database responses and unauthenticated 401 guard.
   - `GET /api/transactions` returned HTTP 200 with `[]`.
   - `GET /api/transactions/export` returned HTTP 200 with `Content-Type: text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="transactions.csv"`, and body `date,description,account_name,account_type,category,type,amount\r\n` (0 data rows).
   - Clearing session cookies caused both `GET /api/transactions` and `GET /api/transactions/export` to return HTTP 401.
2. **PASS** — Search household default listing, month/account/category filters, and combined filtering.
   - `GET /api/transactions` returned all 24 rows ordered `date DESC, id DESC`, each containing `id`, `account_id`, `account_name`, `date`, `description`, `amount`, `category`, and `import_batch_id`.
   - `month=2026-03` returned 22 rows; `account_id=<card_id>` returned 8 rows; `category=Groceries` returned 4 rows.
   - After `PATCH`ing `ZERO VOID` to `category=""`, `category=Uncategorized` returned exactly the 5 rows with `Uncategorized`, `null`, or `""` (`UNKNOWN MERCHANT`, `PAYMENT TO CARD ENDING 1234`, `MYSTERY DEPOSIT`, `HARDWARE STORE`, `ZERO VOID`).
   - Combining `month=2026-03`, `account_id=<checking_id>`, and `category=Groceries` returned only `DEBIT FRESH MARKET`.
3. **PASS** — Description search `q`, whitespace trimming, scope isolation, SQL wildcard escaping, and SQL injection safety.
   - `q=fresh` and `q=  fresh  ` both returned the exact 4 `FRESH MARKET` / `DEBIT FRESH MARKET` / `FRESH MARKET REFUND` rows; `q=   ` returned all 24 rows.
   - `q=groceries` returned `[]`; `q=savings` returned only `TRANSFER TO SAVINGS`.
   - `q=%` returned only `50% OFF OUTLET`; `q=_` returned only `CLUB_CAFE`; `q=' OR '1'='1` returned HTTP 200 with `[]`.
4. **PASS** — Date range filtering (`start_date`, `end_date`) and composition with `month`.
   - `start_date=2026-03-04&end_date=2026-03-12` returned exactly 8 rows (`FRESH MARKET` on `2026-03-04` through `TRANSFER FROM CHECKING` on `2026-03-12`).
   - `start_date=2026-03-27` returned 5 rows; `end_date=2026-02-28` returned 2 rows; `month=2026-03&start_date=2026-03-28` returned 4 rows.
5. **PASS** — Derived `type` filtering (`income`, `spending`, `transfer`, `all`) and pairwise disjointness.
   - `type=income` returned 3 rows (`ACME PAYROLL` Feb/Mar, `INTEREST PAID`); `type=spending` returned 15 rows; `type=transfer` returned 4 rows (both legs of savings transfer and both legs of card payment, excluding `ZELLE PAYMENT TO JORDAN`); `type=all` returned all 24 rows.
   - Verified `income`, `spending`, and `transfer` ID sets are pairwise disjoint.
6. **PASS** — Magnitude filtering (`min_amount`, `max_amount`) over `ABS(amount)`.
   - `min_amount=100&max_amount=300` returned 6 rows (`-300.0`, `-200.0`, `-100.0`, `150.0`, `210.5`, `300.0`).
   - `min_amount=0&max_amount=0` returned only `ZERO VOID`; `min_amount=1000` returned 4 rows (`-2000.0`, `1800.0`, `4800.0`, `5000.0`); `max_amount=50` returned 8 rows.
7. **PASS** — Whitelisted sorting (`date`, `description`, `account`, `category`, `amount`) and deterministic tie-breaking.
   - `sort_by=date&sort_dir=asc` is the exact reverse of default; `description`, `account`, `category` (coalescing `null`/`""` to `Uncategorized`), and signed `amount` all matched exact expected ordering and exact reversal on `desc`.
8. **PASS** — Combined multi-filter and sort query.
   - `q=fresh&type=spending&start_date=2026-03-01&end_date=2026-03-31&min_amount=50&max_amount=400&sort_by=amount&sort_dir=asc` returned `[("DEBIT FRESH MARKET", -100.0), ("FRESH MARKET", 300.0)]`.
9. **PASS** — Invalid query parameter validation (HTTP 422 on both endpoints).
   - All 16 invalid parameter combinations (`month=2026-13`, `2026-3`, `March`; `start_date=2026-02-30`, `2026-3-01`, `end_date=not-a-date`, inverted date range; `type=refund`, `expense`; negative `min_amount`/`max_amount`, inverted amount range; invalid/injected `sort_by`; invalid `sort_dir`) returned HTTP 422 on both `/api/transactions` and `/api/transactions/export`.
10. **PASS** — CSV export format, headers, parity with JSON, RFC-4180 quoting, and dynamic filenames.
    - `GET /api/transactions/export?type=spending&sort_by=amount&sort_dir=asc` returned HTTP 200, `Content-Type: text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="transactions.csv"`, no UTF-8 BOM, CRLF line endings, exact 7-column header, and the exact 15 rows in the same order as JSON (`ACME, "DELI" & CO` round-tripped cleanly; `HARDWARE STORE` had `category=""`, `type="spending"`; amounts formatted to 2 decimals `-2000.00`, `0.00`).
    - Filenames verified: `transactions-2026-03.csv` for `month=2026-03` and `transactions-2026-03-01-to-2026-03-31.csv` for `start_date=2026-03-01&end_date=2026-03-31`.
11. **PASS** — CSV formula-injection protection without corrupting numeric amounts.
    - `account_name` (`'=EVIL_ACCT`), `category` (`'@BADCAT`), and all formula-prefixed descriptions (`'=SUM(A1:A10)`, `'+CMD|' /C calc'!A0`, `'-2+3`, `'@SUM(1+1)`, `'\t=1+1`, `'\r=1+1`, `'  =1+1`) were prefixed with `'`; `FRESH MARKET` was unprefixed; numeric `amount` remained `-125.50`.
12. **PASS** — Seeded demo database verified live on `http://127.0.0.1:8119` (`L=2026-11`).
    - Unfiltered JSON and CSV both returned 156 rows; `month=2026-11` returned `all=13`, `income=2`, `spending=9`, `transfer=2`; `q=fresh` returned 48 `FRESH MARKET` rows in both JSON and CSV; `month=2026-11&min_amount=100&max_amount=300` returned 6 rows (4 `FRESH MARKET`, 1 `CORNER BISTRO`, 1 `CITY POWER & WATER`).

### Page Criteria (13–21)

13. **PASS** — Spending tab Transactions card default state (`L=2026-11`, `1280×800`).
    - Verified all 11 unified filter bar controls, clickable sortable headers with `Date` marked descending (`▼`, `aria-sort="descending"`), summary `13 transactions · Net $8,921.84`, and 13 rows for `2026-11`.
    - Screenshot: [13-spending-default.png](019-transaction-search-filters-and-c.verification/13-spending-default.png)
14. **PASS** — Search input, Type + amount range filters, and Account filter composition.
    - Typing `fresh` updated table to 4 `FRESH MARKET` rows (`4 transactions · Net -$613.56`).
    - Clearing search and setting `Type = Spending`, `Min $ = 100`, `Max $ = 300` showed 6 rows including `CITY POWER & WATER` at `-$244.24` on `Demo Checking` (`6 transactions · Net -$976.26`).
    - Selecting `Account = Demo Checking` narrowed to `CITY POWER & WATER` (`1 transaction · Net -$244.24`).
    - Screenshot: [14-search-and-filters.png](019-transaction-search-filters-and-c.verification/14-search-and-filters.png)
15. **PASS** — `Clear filters` reset and `Type = Income` / `Type = Transfers` filters.
    - `Clear filters` restored all 13 rows (`13 transactions · Net $8,921.84`).
    - `Type = Income` showed 2 `ACME CORP PAYROLL` rows (`2 transactions · Net $12,400.00`).
    - `Type = Transfers` showed `DEMO CREDIT CARD PAYMENT` and `PAYMENT THANK YOU` (`2 transactions · Net $0.00`).
    - Screenshot: [15-type-filters.png](019-transaction-search-filters-and-c.verification/15-type-filters.png)
16. **PASS** — Custom 3-month date range override and `All dates` pagination (`100` rows/page).
    - Setting `Start date = 2026-09-01`, `End date = 2026-11-30` overrode single-month scope and showed `39 transactions · Net $26,639.13`.
    - Clearing filters and checking `All dates` showed `156 transactions · Net $106,728.46`, `Page 1 of 2` with 100 visible rows, and clicking `Next` displayed `Page 2 of 2` with the remaining 56 rows.
    - Screenshot: [16-all-dates-pagination.png](019-transaction-search-filters-and-c.verification/16-all-dates-pagination.png)
17. **PASS** — Interactive column sorting across `Amount`, `Description`, `Account`, and `Category`.
    - Clicking `Amount` sorted descending (`▼`, `$6,200.00` first, `-$2,500.00` last) and clicking again toggled ascending (`▲`, `-$2,500.00` first, `$6,200.00` last).
    - Clicking `Description`, `Account`, and `Category` each sorted ascending (`▲`): `ACME CORP PAYROLL` first for Description; `Demo Checking` before `Demo Credit Card` for Account; `Dining` first and `Utilities` last for Category.
    - Screenshot: [17-column-sorting.png](019-transaction-search-filters-and-c.verification/17-column-sorting.png)
18. **PASS** — `Export CSV` downloads all matching rows across pages and respects active filters.
    - From Page 1 of 2 with `All dates` checked, clicking `Export CSV` downloaded `transactions.csv` with header + all 156 data rows.
    - With `All dates`, `Type = Spending`, and `Search = fresh`, clicking `Export CSV` downloaded `transactions.csv` with header + all 48 `FRESH MARKET` rows.
    - Screenshot: [18-csv-export.png](019-transaction-search-filters-and-c.verification/18-csv-export.png)
19. **PASS** — Inline category edit updates Cash Flow card and re-applies active Transactions filter.
    - Filtered to `Category = Subscriptions` (`STREAMFLIX`) and changed inline category to `Uncategorized`: Cash Flow card updated in place (`Subscriptions` disappeared, `Uncategorized` showed `$15.99`, Spending remained `$3,478.16`) and Transactions updated to `0 transactions · Net $0.00` with `No transactions match the current filters.`.
    - Screenshot: [19-inline-category-edit.png](019-transaction-search-filters-and-c.verification/19-inline-category-edit.png)
20. **PASS** — 422 validation error handling and server-down error + `Retry` state without stale rows.
    - Entering `Min $ = 500`, `Max $ = 100` cleared stale rows, set summary to `—`, and displayed `min_amount must be less than or equal to max_amount`.
    - After clearing filters, stopping the uvicorn server on `:8119`, and typing `fresh` in Search, the card cleared stale rows, set summary to `—`, and displayed `Could not load transactions.` with a `Retry` button.
    - Screenshots: [20a-validation-error.png](019-transaction-search-filters-and-c.verification/20a-validation-error.png), [20b-server-error-retry.png](019-transaction-search-filters-and-c.verification/20b-server-error-retry.png)
21. **PASS** — Mobile responsive layout at `390×844`.
    - Filter bar wrapped cleanly, `.table-scroll` scrolled horizontally inside its container (`overflow-x: auto`, `scrollWidth: 529 > clientWidth: 323`), and the page did not scroll sideways (`documentElement.scrollWidth: 390 === window.innerWidth: 390`).
    - Screenshot: [21-mobile-390px.png](019-transaction-search-filters-and-c.verification/21-mobile-390px.png)
