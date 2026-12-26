# 019: Transaction search, filters, and CSV export

Issue: #19 · Status: Draft · Planner model: Gemini (Google)

## Goal

The Spending tab's Transactions section becomes a searchable, filterable,
sortable ledger with one-click CSV export, modeled on Empower. The household
can find any charge or deposit by keyword, account, category, date range,
transaction type (spending, income, transfers), or dollar magnitude, sort by
any column, see the matching count and net total immediately, and export the
full matching result to a spreadsheet-safe CSV.

## Non-goals

- No new top-level tab; this upgrades the existing Transactions card on the
  **Spending** tab.
- No change to `classify_transaction` itself or to the responses of
  `GET /api/home`, `GET /api/spending/summary`, `GET /api/spending/baseline`,
  `GET /api/cashflow`, or `GET /api/cashflow/transactions`.
- No bulk editing, bulk delete, tagging, transaction notes, split transactions,
  or saved filter presets. Inline category editing stays per-row as today.
- No server-side pagination (`limit`/`offset`) on `GET /api/transactions`; the
  API returns all matching rows, and the UI paginates client-side for large
  result sets so `GET /api/transactions` stays backwards-compatible.
- No PDF or XLSX export; export is RFC-4180 CSV only.
- No database schema changes, new tables, or migrations, and no changes to
  `scripts/seed_demo_db.py`.
- No changes to other tabs (Home, Budget, Net Worth, Investments, Rental,
  Retirement) or to the Cash Flow and By Account cards on Spending.
- No browser test tooling.

## Acceptance criteria

Terms used below:

- `C` is the calendar month of the server's local date (`date.today()`), as
  `YYYY-MM`. `L` is the month before `C`.
- **Derived type** of a transaction is `income`, `spending`, `transfer`, or
  unclassified (`null` / empty in CSV), defined under "API and data changes".
- **Net total** in the UI summary bar is the sum over all matching transactions
  of `-amount` for `credit` accounts and `+amount` for every other account
  type, rounded to cents (positive = money in, negative = money out).

"API and data changes" has the exact parameter rules, sorting rules, response
shapes, and CSV format. "Test setup" defines the **Search household** used in
criteria 2–10.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an empty database (no accounts), **when** a signed-in client
   requests `GET /api/transactions`, **then** the response is 200 and `[]`.
   **When** it requests `GET /api/transactions/export`, **then** the response
   is 200, `Content-Type` starts with `text/csv`, `Content-Disposition` starts
   with `attachment;`, and the body contains only the header row
   `date,description,account_name,account_type,category,type,amount` with 0
   data rows. **When** the session cookie is cleared, **then** both
   `GET /api/transactions` and `GET /api/transactions/export` return 401.
2. **Given** the Search household, **when** `GET /api/transactions` is
   requested with no parameters, **then** the response is 200 with all 24
   transactions ordered by `date DESC, id DESC`, and each item includes `id`,
   `account_id`, `account_name`, `date`, `description`, `amount`, `category`,
   and `import_batch_id`. **When** filtered by `month=2026-03`, **then**
   exactly the 22 March transactions are returned. **When** filtered by
   `account_id=<card_id>`, **then** only the 8 `Card` transactions are
   returned. **When** filtered by `category=Groceries`, **then** only the 4
   `Groceries` transactions are returned. **When** filtered by
   `category=Uncategorized` (after also setting one transaction's category to
   `""` via `PATCH`), **then** every transaction whose stored category is
   `"Uncategorized"`, `null`, or `""` is returned and no others. **When**
   `month=2026-03`, `account_id=<checking_id>`, and `category=Groceries` are
   combined, **then** only `DEBIT FRESH MARKET` is returned.
3. **Given** the Search household, **when** `GET /api/transactions` is
   requested with `q=fresh`, **then** exactly the 4 transactions whose
   description contains `"fresh"` regardless of case (`FRESH MARKET` in Feb,
   `FRESH MARKET` in Mar, `DEBIT FRESH MARKET`, `FRESH MARKET REFUND`) are
   returned. **When** requested with `q=  fresh  `, **then** the same 4 rows
   are returned; with `q=   ` (whitespace only), all 24 rows are returned.
   **When** requested with `q=groceries`, **then** `[]` is returned (category
   is not matched by `q`); with `q=savings`, only `TRANSFER TO SAVINGS` is
   returned (account name `Savings` is not matched by `q`). **When** requested
   with `q=%`, **then** only `50% OFF OUTLET` is returned; with `q=_`, only
   `CLUB_CAFE` is returned (SQL `LIKE` wildcards match literally). **When**
   requested with `q=' OR '1'='1`, **then** the response is 200 and `[]`.
4. **Given** the Search household, **when** `GET /api/transactions` is
   requested with `start_date=2026-03-04&end_date=2026-03-12`, **then**
   exactly the 8 transactions dated between `2026-03-04` and `2026-03-12`
   inclusive (`FRESH MARKET` on `03-04` through `TRANSFER FROM CHECKING` on
   `03-12`) are returned. **When** requested with only `start_date=2026-03-27`,
   **then** exactly the 5 transactions on or after `2026-03-27` are returned.
   **When** requested with only `end_date=2026-02-28`, **then** exactly the 2
   February transactions are returned. **When** requested with
   `month=2026-03&start_date=2026-03-28`, **then** both filters apply and only
   the 4 transactions from `2026-03-28` through `2026-03-30` are returned.
5. **Given** the Search household, **when** `GET /api/transactions` is
   requested with:
   - `type=income`: returns exactly the 3 income transactions (`ACME PAYROLL`
     Feb, `ACME PAYROLL` Mar, `INTEREST PAID` on Savings) — excluding
     `rent - March` on `Rental House`, `HEALTH PLAN CLAIM`, and
     `MYSTERY DEPOSIT`;
   - `type=spending`: returns exactly the 15 spending transactions (checking
     outflows, card charges, `FRESH MARKET REFUND`, `ZELLE PAYMENT TO JORDAN`,
     `HEALTH PLAN CLAIM`, `HARDWARE STORE`, `PLUMBER FOR RENTAL`, `ZERO VOID`,
     etc.) — excluding all transfers, card payments, `MYSTERY DEPOSIT`, and
     `Rental House` entries;
   - `type=transfer`: returns exactly the 4 transfer transactions — both legs
     of the savings transfer (`TRANSFER TO SAVINGS` on Checking and
     `TRANSFER FROM CHECKING` on Savings) and both legs of the card payment
     (`PAYMENT TO CARD ENDING 1234` on Checking even though categorized
     `Uncategorized`, and `PAYMENT THANK YOU` on Card) — excluding
     `ZELLE PAYMENT TO JORDAN`;
   - `type=all`: returns all 24 transactions (including `MYSTERY DEPOSIT` and
     `rent - March`).

   The `income`, `spending`, and `transfer` result sets are pairwise disjoint.
6. **Given** the Search household, **when** `GET /api/transactions` is
   requested with `min_amount=100&max_amount=300`, **then** exactly the 6
   transactions with `100 <= abs(amount) <= 300` are returned (including
   negative checking amounts `-100.0`, `-200.0`, `-300.0` and positive amounts
   `150.0`, `210.5`, `300.0`). **When** requested with
   `min_amount=0&max_amount=0`, **then** only `ZERO VOID` (`0.0`) is returned.
   **When** requested with only `min_amount=1000`, **then** exactly the 4
   transactions with `abs(amount) >= 1000` (`-2000.0`, `1800.0`, `4800.0`,
   `5000.0`) are returned. **When** requested with only `max_amount=50`,
   **then** exactly the 8 transactions with `abs(amount) <= 50` (including
   `-25.5` and `-40.0`) are returned.
7. **Given** the Search household, **when** `GET /api/transactions` is
   requested with each whitelisted `sort_by` and `sort_dir`, **then**:
   - `sort_by=date&sort_dir=asc` is the exact reverse of the default
     (`date DESC, id DESC`);
   - `sort_by=description&sort_dir=asc` orders case-insensitively by
     `description` (`50% OFF OUTLET` first, `rent - March` between
     `PLUMBER FOR RENTAL` and `TRANSFER FROM CHECKING`, `ZERO VOID` last, ties
     broken by `id ASC`), and `sort_dir=desc` is the exact reverse;
   - `sort_by=account&sort_dir=asc` orders case-insensitively by
     `account_name` (`Card`, then `Checking`, then `Rental House`, then
     `Savings`, ties broken by `id ASC`), and `sort_dir=desc` is the exact
     reverse;
   - `sort_by=category&sort_dir=asc` orders case-insensitively by category
     treating `null` and `""` as `"Uncategorized"` (`Dining` first,
     `Uncategorized` and `null` grouped together at the end, ties broken by
     `id ASC`), and `sort_dir=desc` is the exact reverse;
   - `sort_by=amount&sort_dir=asc` orders numerically by signed `amount`
     (`-2000.0`, `-900.0`, `-900.0`, …, `4800.0`, `5000.0`, ties broken by
     `id ASC`), and `sort_dir=desc` is the exact reverse.
8. **Given** the Search household, **when** `GET /api/transactions` is
   requested with combined filters
   `q=fresh&type=spending&start_date=2026-03-01&end_date=2026-03-31&min_amount=50&max_amount=400&sort_by=amount&sort_dir=asc`,
   **then** exactly 2 rows are returned in order: `DEBIT FRESH MARKET`
   (`-100.0`), then `FRESH MARKET` (`300.0`).
9. **When** either `GET /api/transactions` or `GET /api/transactions/export`
   is requested with any of the following invalid parameters, **then** the
   response is 422:
   - `month=2026-13`, `month=2026-3`, `month=March`;
   - `start_date=2026-02-30`, `start_date=2026-3-01`, `end_date=not-a-date`;
   - `start_date=2026-03-15&end_date=2026-03-01` (inverted date range);
   - `type=refund`, `type=expense`;
   - `min_amount=-1`, `max_amount=-0.01`;
   - `min_amount=500&max_amount=100` (inverted amount range);
   - `sort_by=balance`, `sort_by=id; DROP TABLE transactions`;
   - `sort_dir=up`, `sort_dir=descending`.
10. **Given** the Search household, **when** `GET /api/transactions/export` is
    requested with `type=spending&sort_by=amount&sort_dir=asc`, **then**:
    - status is 200, `Content-Type` is `text/csv; charset=utf-8`, and
      `Content-Disposition` is `attachment; filename="transactions.csv"`;
    - the response bytes do not start with a UTF-8 BOM (`\xef\xbb\xbf`) and
      lines end with CRLF (`\r\n`);
    - parsing with `csv.DictReader` yields columns
      `["date", "description", "account_name", "account_type", "category", "type", "amount"]`
      and the exact same 15 rows in the exact same order as
      `GET /api/transactions?type=spending&sort_by=amount&sort_dir=asc`;
    - `ACME, "DELI" & CO` round-trips cleanly through RFC-4180 quoting,
      `HARDWARE STORE` has `category == ""`, `type == "spending"`, and every
      `amount` is formatted to two decimals (e.g. `"-2000.00"`, `"0.00"`).
    **When** requested with `month=2026-03`, **then** `Content-Disposition` is
    `attachment; filename="transactions-2026-03.csv"`. **When** requested with
    `start_date=2026-03-01&end_date=2026-03-31`, **then**
    `Content-Disposition` is
    `attachment; filename="transactions-2026-03-01-to-2026-03-31.csv"`.
11. **Given** an account named `=EVIL_ACCT` (`checking`) and transactions
    whose descriptions start with `=SUM(A1:A10)`, `+CMD|' /C calc'!A0`,
    `-2+3`, `@SUM(1+1)`, `\t=1+1`, `\r=1+1`, `  =1+1`, and `FRESH MARKET`,
    with one transaction having category `@BADCAT` and negative amount
    `-125.50`, **when** `GET /api/transactions/export` is requested, **then**:
    - every exported string cell (`description`, `account_name`, `category`)
      starting with `=`, `+`, `-`, `@`, `\t`, or `\r` (or starting with
      `=`, `+`, `-`, `@` after leading whitespace) is prefixed with `'` (e.g.
      `'=EVIL_ACCT`, `'=SUM(A1:A10)`, `'+CMD|' /C calc'!A0`, `'-2+3`,
      `'@SUM(1+1)`, `'\t=1+1`, `'\r=1+1`, `'  =1+1`, `'@BADCAT`);
    - `FRESH MARKET` is NOT prefixed;
    - the numeric `amount` column remains clean numbers (`-125.50`, NOT
      `'-125.50`).
12. **Given** a database filled by `scripts/seed_demo_db.py`, **when**
    `GET /api/transactions` and `GET /api/transactions/export` are requested:
    - with no parameters: both return all 156 transactions (export has 156
      data rows plus header);
    - with `month=<L>`: `type=all` returns 13 rows, `type=income` returns 2
      rows, `type=spending` returns 9 rows, and `type=transfer` returns 2
      rows;
    - with `q=fresh` (no month): both return 48 `FRESH MARKET` rows;
    - with `month=<L>&min_amount=100&max_amount=300`: returns 6 rows (4
      `FRESH MARKET`, 1 `CORNER BISTRO`, and 1 `CITY POWER & WATER` on Demo
      Checking).

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by this branch's seed script, the server on
port 8119, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a
criterion says otherwise. The figures in parentheses are for a database seeded
in December 2026, where `L` is November 2026 (`2026-11`).

13. **Given** the user has signed in and opened the Spending tab, **then** the
    Transactions card displays the unified filter bar (Search input, Account
    select, Category select, Type select, Start date, End date, All dates
    checkbox, Min $, Max $, Clear filters button, Export CSV button), clickable
    sortable column headers (`Date`, `Description`, `Account`, `Amount`,
    `Category`) with `Date` marked descending (`▼`), the summary reading
    `13 transactions · Net $8,921.84`, and the 13 rows for `L` (`November 2026`).
14. **When** the user types `fresh` into the search input, **then** the table
    updates to 4 `FRESH MARKET` rows and the summary reads
    `4 transactions · Net -$613.56`. **When** they clear search, set
    `Type = Spending`, `Min $ = 100`, and `Max $ = 300`, **then** 6 rows appear
    (including `CITY POWER & WATER` at `-$244.24` on Demo Checking and 5 Demo
    Credit Card rows) and the summary reads `6 transactions · Net -$976.26`.
    **When** they also select `Account = Demo Checking`, **then** only
    `CITY POWER & WATER` remains and the summary reads
    `1 transaction · Net -$244.24`.
15. **When** the user clicks `Clear filters`, **then** all filter controls
    reset and all 13 rows for `L` reappear (`13 transactions · Net $8,921.84`).
    **When** they select `Type = Income`, **then** 2 `ACME CORP PAYROLL` rows
    appear (`2 transactions · Net $12,400.00`). **When** they select
    `Type = Transfers`, **then** `DEMO CREDIT CARD PAYMENT` and
    `PAYMENT THANK YOU` appear (`2 transactions · Net $0.00`).
16. **When** the user clicks `Clear filters` and enters a 3-month date range
    covering `<L-2>` through `<L>` (for December 2026 seed:
    `Start date = 2026-09-01`, `End date = 2026-11-30`), **then** the single-month
    scope is overridden and the summary shows `39 transactions`. **When** they
    click `Clear filters` and check `All dates`, **then** the summary reads
    `156 transactions · Net $106,728.46`, the table paginates at 100 rows per
    page (`Page 1 of 2`, 100 rows visible), and clicking `Next` displays the
    remaining 56 rows (`Page 2 of 2`).
17. **Given** `L` is shown (after clicking `Clear filters`), **when** the user
    clicks the `Amount` column header, **then** `▼` moves to `Amount`, the
    first row is `$6,200.00` and the last row is `-$2,500.00`; clicking
    `Amount` again toggles to `▲`, reversing the order (`-$2,500.00` first,
    `$6,200.00` last). **When** they click `Description`, `Account`, and
    `Category`, **then** each sorts ascending (`▲`) with the active indicator
    on that column (`ACME CORP PAYROLL` first for Description; `Demo Checking`
    before `Demo Credit Card` for Account; `Dining` first and `Utilities` last
    for Category).
18. **Given** `All dates` is checked (156 matching rows across 2 UI pages,
    viewing Page 1 of 2), **when** the user clicks `Export CSV`, **then** a
    file download (`transactions.csv`) succeeds containing the header row plus
    all 156 data rows (not truncated to the 100 rows on Page 1). **When** they
    filter by `Type = Spending` and `Search = fresh` (with `All dates` checked,
    48 matching rows) and click `Export CSV`, **then** the downloaded CSV has
    the header row plus 48 `FRESH MARKET` rows in the current sort order.
19. **Given** `L` is shown (after `Clear filters`) and `Category = Subscriptions`
    is selected (showing 1 row: `STREAMFLIX`), **when** the user changes
    `STREAMFLIX`'s inline category dropdown to `Uncategorized`, **then** the
    Cash Flow card updates in place (Subscriptions disappears, Uncategorized
    shows `$15.99`, Spending stays `$3,478.16`) and the filtered Transactions
    table updates to `0 transactions · Net $0.00` with
    `No transactions match the current filters.`.
20. **Given** `L` is shown (after `Clear filters`), **when** the user enters
    `Min $ = 500` and `Max $ = 100`, **then** an error message is shown in the
    Transactions card without leaving stale rows in the table. **When** the
    user clears filters, stops the server, and types in the search box,
    **then** the Transactions card shows `Could not load transactions.` and a
    `Retry` button, with no stale rows from the earlier load.
21. **Given** the demo database in a 390 px wide window, **when** the Spending
    tab is open, **then** the Transactions filter bar wraps cleanly, the table
    scrolls inside its own box, and the page does not scroll sideways.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a
  fresh temporary database. Go through `client` for every test; do not import
  from `backend.main` at module level. For the 401 checks in criterion 1, call
  `client.cookies.clear()` and repeat the requests.
- `GET /api/transactions/export` does not exist yet (returns 404), and
  `GET /api/transactions` does not yet support `q`, `start_date`, `end_date`,
  `type`, `min_amount`, `max_amount`, `sort_by`, `sort_dir`, or `account_name`.
  Assert status codes and response contents directly so tests fail on
  assertions against the base branch.
- Compute `L` from `datetime.date.today()` (previous calendar month, crossing
  year boundaries so the month before `2027-01` is `2026-12`).
- Create accounts via `POST /api/accounts` (`{"name": "...", "type": "..."}`),
  categories via `POST /api/categories` (`{"name": "...", "is_income": bool}`),
  and transactions via `POST /api/transactions` (`{"account_id": id, "date":
  "YYYY-MM-DD", "description": "...", "amount": float, "category": "..."}`,
  omitting `category` to store `null`). To set an empty-string category `""`
  in criterion 2, call `PATCH /api/transactions/{id}` with `{"category": ""}`.
- For criterion 12, populate the test DB with
  `from scripts.seed_demo_db import seed` and `seed(client)` imported inside
  the test function.

**Search household** (criteria 2–10):

Accounts: `Checking` (`checking`), `Savings` (`savings`), `Card` (`credit`),
`Rental House` (`real_estate`).
Added categories: `Medical Claim Reimbursement` (`is_income: true`),
`Rental Income` (`is_income: true`), `Rental Property Expenses`
(`is_income: false`).

Transactions (insert in this order so `id` tie-breaking is deterministic):

| # | Account | Date | Description | Amount | Category | Derived `type` |
|---|---|---|---|---|---|---|
| 1 | Checking | 2026-02-01 | `ACME PAYROLL` | 4800.00 | Income | `income` |
| 2 | Card | 2026-02-10 | `FRESH MARKET` | 210.50 | Groceries | `spending` |
| 3 | Checking | 2026-03-01 | `ACME PAYROLL` | 5000.00 | Income | `income` |
| 4 | Checking | 2026-03-03 | `MORTGAGE CO` | -2000.00 | Rent/Mortgage | `spending` |
| 5 | Card | 2026-03-04 | `FRESH MARKET` | 300.00 | Groceries | `spending` |
| 6 | Checking | 2026-03-06 | `DEBIT FRESH MARKET` | -100.00 | Groceries | `spending` |
| 7 | Card | 2026-03-08 | `50% OFF OUTLET` | 45.00 | Shopping | `spending` |
| 8 | Card | 2026-03-09 | `CLUB_CAFE` | 22.00 | Dining | `spending` |
| 9 | Card | 2026-03-10 | `FRESH MARKET REFUND` | -25.50 | Groceries | `spending` |
| 10 | Card | 2026-03-11 | `UNKNOWN MERCHANT` | 19.99 | Uncategorized | `spending` |
| 11 | Checking | 2026-03-12 | `TRANSFER TO SAVINGS` | -500.00 | Transfer | `transfer` |
| 12 | Savings | 2026-03-12 | `TRANSFER FROM CHECKING` | 500.00 | Transfer | `transfer` |
| 13 | Checking | 2026-03-15 | `ZELLE PAYMENT TO JORDAN` | -80.00 | Transfer | `spending` |
| 14 | Checking | 2026-03-18 | `CLINIC` | -200.00 | Healthcare | `spending` |
| 15 | Checking | 2026-03-20 | `PAYMENT TO CARD ENDING 1234` | -900.00 | Uncategorized | `transfer` |
| 16 | Card | 2026-03-20 | `PAYMENT THANK YOU` | -900.00 | Transfer | `transfer` |
| 17 | Checking | 2026-03-22 | `MYSTERY DEPOSIT` | 75.00 | (none) | unclassified |
| 18 | Checking | 2026-03-25 | `HEALTH PLAN CLAIM` | 150.00 | Medical Claim Reimbursement | `spending` |
| 19 | Checking | 2026-03-26 | `HARDWARE STORE` | -40.00 | (none) | `spending` |
| 20 | Checking | 2026-03-27 | `PLUMBER FOR RENTAL` | -300.00 | Rental Property Expenses | `spending` |
| 21 | Savings | 2026-03-28 | `INTEREST PAID` | 12.50 | Income | `income` |
| 22 | Rental House | 2026-03-28 | `rent - March` | 1800.00 | Rental Income | unclassified |
| 23 | Card | 2026-03-29 | `ACME, "DELI" & CO` | 35.00 | Dining | `spending` |
| 24 | Checking | 2026-03-30 | `ZERO VOID` | 0.00 | Shopping | `spending` |

## API and data changes

### Shared query, classification, and sort logic

One shared backend helper (e.g. `_query_transactions(conn, ...)`) executes the
filtering, classification, and sorting for **both** `GET /api/transactions` and
`GET /api/transactions/export`, guaranteeing identical matching rows and order.

#### Query parameters (identical on both endpoints)

All parameters are optional; all provided filters are ANDed together.

| Parameter | Type / Format | Semantics | Validation (422 on failure) |
|---|---|---|---|
| `month` | `YYYY-MM` | Matches transactions in that calendar month (`date >= YYYY-MM-01` and `< next month`) | Must match `^[0-9]{4}-(0[1-9]\|1[0-2])$` |
| `start_date` | `YYYY-MM-DD` | Inclusive lower bound: `date >= start_date` | Must be a valid ISO calendar date (`YYYY-MM-DD`, checked via `date.fromisoformat` + exact length 10) |
| `end_date` | `YYYY-MM-DD` | Inclusive upper bound: `date <= end_date` | Must be a valid ISO calendar date; if both `start_date` and `end_date` are given, `start_date <= end_date` |
| `account_id` | `int` | Exact match on `transactions.account_id` | Valid integer (non-existent id returns 200 empty, not 404) |
| `category` | `str` | Exact match on `transactions.category`; `"Uncategorized"` matches `category = 'Uncategorized' OR category IS NULL OR category = ''`; empty string `""` ignored | — |
| `q` | `str` | Case-insensitive substring match on `transactions.description` only; leading/trailing whitespace stripped; empty/whitespace-only ignored; `%`, `_`, and `\` matched literally (escaped in parameterized SQL) | — |
| `type` | `all \| spending \| income \| transfer` | Default `all`. Filters by derived type (rules below) | Must be one of the 4 literal values |
| `min_amount` | `float` | Inclusive lower bound on `ABS(amount) >= min_amount` | Finite number `>= 0` |
| `max_amount` | `float` | Inclusive upper bound on `ABS(amount) <= max_amount` | Finite number `>= 0`; if both `min_amount` and `max_amount` are given, `min_amount <= max_amount` |
| `sort_by` | `date \| description \| account \| category \| amount` | Default `date`. Whitelisted column sort | Must be one of the 5 literal values |
| `sort_dir` | `asc \| desc` | Default `desc`. Sort direction | Must be `asc` or `desc` |

#### Derived `type` classification

Reuse `classify_transaction(account_type, amount, category, description, income_categories, count_rental_costs=True)` without modifying `classify_transaction` itself:

1. If `classify_transaction(...)` returns `Counted(kind, ...)`: the derived
   type is `kind` (`"income"`, `"spending"`, or `"transfer"`).
2. Otherwise (`classify_transaction` returns `None`), if
   `category == "Transfer"`: the derived type is `"transfer"` (this includes
   the receiving leg of bank transfers such as `TRANSFER FROM CHECKING` on a
   `savings` account or `TRANSFER FROM SAVINGS` on `checking`, keeping transfer
   pairs together).
3. Otherwise: the transaction is unclassified (`None`, exported as `""` in the
   CSV `type` column) and appears only when `type=all` (or `type` is omitted).

#### Whitelisted sorting and tie-breakers

Map `sort_by` through a static dictionary to SQL `ORDER BY` expressions — never
interpolate user input into SQL:

- `date`: `t.date`
- `description`: `t.description COLLATE NOCASE`
- `account`: `a.name COLLATE NOCASE`
- `category`: `COALESCE(NULLIF(t.category, ''), 'Uncategorized') COLLATE NOCASE`
- `amount`: `t.amount`

Append deterministic tie-breaking by `t.id`:
- When `sort_dir == "desc"` (default): `ORDER BY <expr> DESC, t.id DESC`
- When `sort_dir == "asc"`: `ORDER BY <expr> ASC, t.id ASC`

Default (`sort_by=date`, `sort_dir=desc`) is `ORDER BY t.date DESC, t.id DESC`,
matching existing behavior.

### `GET /api/transactions`

Extended in place; remains backwards-compatible and returns `list[TransactionOut]`.

`TransactionOut` keeps all 7 existing fields and adds `account_name: Optional[str] = None` (populated via `JOIN accounts a ON a.id = t.account_id`, and similarly populated on `POST /api/transactions` and `PATCH /api/transactions/{id}`):

```json
[
  {
    "id": 12,
    "account_id": 2,
    "account_name": "Demo Credit Card",
    "date": "2026-11-25",
    "description": "FRESH MARKET",
    "amount": 146.27,
    "category": "Groceries",
    "import_batch_id": null
  }
]
```

Auth required (covered by existing `/api/` session middleware -> 401 when
unauthenticated).

### `GET /api/transactions/export`

New endpoint registered alongside `GET /api/transactions` (requiring auth via
existing `/api/` session middleware -> 401 when unauthenticated). Accepts the
exact same query parameters and validation as `GET /api/transactions` and
streams/returns all matching rows from `_query_transactions` (never truncated
to a UI page).

- **Headers**:
  - `Content-Type: text/csv; charset=utf-8`
  - `Content-Disposition: attachment; filename="<name>"`, where `<name>` is:
    - `transactions-{month}.csv` when `month` is provided;
    - `transactions-{start_date}-to-{end_date}.csv` when `month` is omitted and
      both `start_date` and `end_date` are provided;
    - `transactions.csv` otherwise.
    (Because `month`, `start_date`, and `end_date` are strictly validated
    date formats, the filename only ever contains `[a-z0-9.-]`.)
- **Format**: RFC-4180 CSV via Python's `csv.writer(..., lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)`, UTF-8 without BOM.
- **Columns (exact header)**:
  `date,description,account_name,account_type,category,type,amount`
  - `category`: stored category string, or `""` when `NULL`.
  - `type`: derived type (`income`, `spending`, `transfer`), or `""` when
    unclassified.
  - `amount`: clean 2-decimal number `f"{_cents(amount):.2f}"` (never `-0.00`,
    never prefixed with `'`).
- **Formula-injection protection**: Every string cell (`date`, `description`,
  `account_name`, `account_type`, `category`, `type`) passes through a
  sanitizer helper before CSV writing: if non-empty and either `value[0]` is
  in `("=", "+", "-", "@", "\t", "\r")` or `value.lstrip(" \t\r\n")` starts
  with `("=", "+", "-", "@")`, prefix `"'"` (`"'" + value`). Numeric `amount`
  bypasses the sanitizer so negative numbers stay clean numeric values.

### Data

None. No schema changes, new columns, or migrations.

## UI changes

All changes are in the **Transactions** card at the bottom of the **Spending**
tab (`frontend/index.html`).

### Unified filter bar

Placed above the Transactions table inside the Transactions card:

1. **Search** (`<input type="text">`, placeholder `Search description…`):
   filters `q` with a short debounce (~200 ms) so typing does not flood the
   server, and triggers immediately on Enter.
2. **Account** (`<select>`): `All accounts` (`""`) plus every account in
   `accounts` (displayed via `accountDisplayName(a)`), kept up to date when
   accounts are loaded or created inline.
3. **Category** (`<select>`): `All categories` (`""`) plus every category in
   `categories` (populated when `loadCategories()` completes).
4. **Type** (`<select>`): `All` (`all`), `Spending` (`spending`),
   `Income` (`income`), `Transfers` (`transfer`).
5. **Date range**: `Start date` (`<input type="date">`), `End date`
   (`<input type="date">`), and an `All dates` checkbox (unchecked by default).
   - When `All dates` is unchecked and both `Start date` and `End date` are
     empty, the table scopes to the Spending tab's `#spending-month` picker
     (`month=<spending-month>`), preserving existing month-synchronized
     behavior.
   - When either `Start date` or `End date` is non-empty, or `All dates` is
     checked, `month` is omitted from the request so the user can query across
     months or the full transaction history.
   - Changing `#spending-month` clears `Start date`, `End date`, and `All dates`
     so the Transactions card follows the chosen month (preserving Spec 015
     criterion 17).
6. **Amount magnitude**: `Min $` and `Max $` (`<input type="number" min="0" step="0.01">`), debounced on input.
7. **Actions row / toolbar**:
   - **Summary text**: `{N} transaction{s} · Net {cfMoney(net)}` (e.g.
     `13 transactions · Net $8,921.84`, `1 transaction · Net -$244.24`,
     `0 transactions · Net $0.00`), computed over **all** matching rows (not
     only the current UI page), where `net` sums `-amount` for `credit`
     accounts and `+amount` for all other account types.
   - **Clear filters** button: resets Search, Account, Category, Type (`all`),
     Start date, End date, `All dates` (unchecked), Min $, Max $, and sort
     (`date` descending), then reloads for the selected `#spending-month`.
   - **Export CSV** button: calls `GET /api/transactions/export` with the exact
     same active query parameters (`fetch` with `credentials: 'include'`),
     handles 401 by returning to the login screen, shows an error toast on
     non-200 responses, and triggers a browser file download using the server's
     `Content-Disposition` filename (fallback `transactions.csv`).

### Sortable table, formatting, pagination, and states

- **Sortable headers**: `Date`, `Description`, `Account`, `Amount`, `Category`.
  Each `<th>` carries `aria-sort="none|ascending|descending"` and a `<button>`
  trigger showing the column label and `▲` (asc) or `▼` (desc) on the active
  column. Default sort is `date` `desc` (`▼` on `Date`). Clicking the active
  column toggles `desc` <-> `asc`; clicking a different column sorts `desc`
  first for `date` and `amount`, and `asc` first for `description`, `account`,
  and `category`.
- **Table cells**: Escape `description`, `account_name`, and category option
  names with `escapeHtml`. Format `Amount` with `cfMoney(t.amount)` (minus
  before `$`, thousands separators, 2 decimals, colored with `.amount-neg` /
  `.amount-pos`). For the inline category `<select>`, select `Uncategorized`
  when `t.category` is `null` or `""` (and preserve any custom stored category
  not in `categories`). After a successful `PATCH /api/transactions/{id}`,
  reload both `loadCashflowCard()` and `loadTransactions()` with the current
  filters so the Cash Flow card, summary, and active filters stay in sync.
- **Client-side pagination**: Render up to 100 rows per page. When matching
  rows exceed 100, show a compact pagination bar (`Page X of Y`, `Previous` and
  `Next` buttons) beneath the table; hide it when there is only 1 page. Any
  filter or sort change resets to Page 1.
- **Loading, empty, and error states**:
  - Use a monotonic request counter (`transactionsLoad++`) so a slow earlier
    response never overwrites newer results.
  - On 422 validation errors (e.g. `Min $ > Max $` or `Start date > End date`),
    clear stale rows, set summary to `—`, and display the server's `detail`
    message in the table area (in addition to the toast).
  - On network/server failure, clear stale rows, set summary to `—`, and show
    `Could not load transactions.` with a `Retry` button.
  - When 0 rows match: show `0 transactions · Net $0.00` and
    `No transactions match the current filters.` (or
    `No transactions for this month.` when no filters/overrides are active).
- **Responsive layout**: Filter inputs sit in a responsive CSS grid that wraps
  cleanly down to 390 px width; the table stays inside `.table-scroll`
  (`overflow-x: auto; overflow-y: auto`) so the page never scrolls sideways.

## Planner's choices the owner can change

1. **Both legs of transfers appear under `type=transfer`.**
   `classify_transaction` returns `None` for non-income transactions on
   `savings` accounts and for positive deposits on `checking`, so under
   `classify_transaction` alone only the outgoing leg (`TRANSFER TO SAVINGS`)
   would appear under `type=transfer`. Treating any `None`-classified row whose
   `category == "Transfer"` as `transfer` includes both legs of checking/savings
   transfer pairs while keeping `classify_transaction`, Home, Cash Flow, and
   Spending Baseline untouched. The other choice (strict `classify_transaction`
   output only) hides receiving transfer legs from `type=transfer`.
2. **Summary total uses cash-flow-normalized Net (`-amount` on credit cards,
   `+amount` elsewhere).** Because checking stores outflows negative and credit
   cards store charges positive, a raw sum of `amount` cancels debit and credit
   spending against each other (for example, November demo spending would sum
   to `-$1,810.32` instead of `-$3,478.16`). Normalizing credit cards makes the
   summary reconcile to the cent with the Cash Flow card directly above it
   (`$8,921.84` all, `-$3,478.16` spending, `$12,400.00` income, `$0.00`
   transfers). The other choice is a raw sum of stored `t.amount`, which equals
   Excel's `SUM(amount)` on the exported CSV but mixes opposite sign conventions.
3. **`category=Uncategorized` also matches `NULL` and empty `""` categories.**
   Manual transactions created without a category are stored as `NULL`, and
   both Home and Cash Flow treat `NULL`/`""`/`"Uncategorized"` as
   `Uncategorized`. The other choice matches only the literal string
   `"Uncategorized"`, making `NULL`-category rows unreachable from the
   Category dropdown.
4. **Transactions table defaults to the Spending tab's selected month, with
   `Start date` / `End date` and an `All dates` toggle to widen the range.**
   This preserves Spec 015 criterion 17 (changing the Spending month picker
   updates the Transactions table to that month) while letting the household
   search across custom ranges or all history in one click. The other choice is
   opening Transactions on all dates by default, independent of the month
   picker.
5. **Client-side UI pagination at 100 rows per page; API returns all matching
   rows.** Keeps `GET /api/transactions` 100% backwards-compatible as a JSON
   array, lets the UI compute exact count and Net across all matches, avoids
   rendering thousands of inline category `<select>` dropdowns on large live
   databases, and ensures `Export CSV` always exports every matching row. The
   other choice is changing the page size, removing UI pagination, or adding
   server-side `limit`/`offset` with a wrapped response object.
6. **`sort_by=amount` sorts by signed `t.amount`, and `sort_dir` defaults to
   `desc` on the API.** Sorting by the displayed signed value matches what the
   user sees in the Amount column (while `min_amount`/`max_amount` match
   `ABS(amount)` for magnitude filtering). The other choice is sorting by
   `ABS(amount)`.
7. **`q` matches `description` only.** Accounts and categories already have
   dedicated filter dropdowns, matching the owner's specification. The other
   choice also searches `account_name` and `category` in `q`.
8. **Inverted ranges (`start_date > end_date` or `min_amount > max_amount`)
   return 422.** Surfaces user input mistakes explicitly instead of silently
   showing an empty table. The other choice returns 200 `[]`.
9. **CSV columns are `date,description,account_name,account_type,category,type,amount`
   with `amount` formatted to 2 decimal places and UTF-8 without BOM.** Clean
   for both spreadsheet apps and standard CSV parsers (`csv.DictReader`). The
   other choice adds a UTF-8 BOM for legacy Windows Excel or omits
   `account_type`/`type`.

## Risks for the reviewer

- **SQL wildcard & injection bugs in `q` and `sort_by`/`sort_dir`.** Unescaped
  `%` or `_` in SQLite `LIKE` silently turns `q=%` into "match all rows".
  Escape `\`, `%`, and `_` with `ESCAPE '\'` (or `INSTR`) and bind `q` as a
  parameter. `sort_by` and `sort_dir` must come strictly from a static
  whitelist mapping, never interpolated from user input.
- **CSV formula injection vs negative numbers.** Prefixing `'` to `-` is
  required for string fields (`description`, `account_name`, `category`, etc.),
  and MUST NOT run on the numeric `amount` column — otherwise `-2400.00`
  becomes text `'-2400.00` and breaks every spreadsheet formula. Also watch
  leading whitespace before `=`/`+`/`-`/`@` (`"  =1+1"`) and `\t`/`\r`, and
  ensure no UTF-8 BOM corrupts the `"date"` header.
- **Calendar date validation.** A regex alone (`^\d{4}-\d{2}-\d{2}$`) accepts
  impossible dates like `2026-02-30`; validate with `date.fromisoformat` plus
  exact `YYYY-MM-DD` format check, and reject `NaN`/`inf` on `min_amount` /
  `max_amount`.
- **Single source of truth between JSON and CSV.** `GET /api/transactions` and
  `GET /api/transactions/export` must call the same query/filter/sort helper so
  counts, ordering, and `type` classification can never drift between the table
  and exported CSV.
- **Do not break `classify_transaction`, Home, Cash Flow, or Baseline.** Keep
  `classify_transaction` unchanged; handle the `category == "Transfer"`
  fallback for `None`-classified transfer legs in a thin wrapper used only by
  the transactions query/export. Verify `tests/test_home_overview.py`,
  `tests/test_spending_baseline.py`, `tests/test_cashflow.py`, and
  `tests/acceptance/test_014_*.py` / `test_015_*.py` still pass unchanged.
- **XSS and category dropdown bugs in `frontend/index.html`.** The current
  `loadTransactions` interpolates `t.description` and `account.name` unescaped
  and uses `.replace('value="' + t.category + '"', ...)` which breaks on quotes
  and `null` categories. Escape all user/DB strings with `escapeHtml` and match
  selected options safely.
- **Stale responses & export error handling.** Rapid typing in search or
  switching filters must not let an older slow response overwrite newer rows
  (`transactionsLoad++` counter). Export CSV should use `fetch` + Blob (not
  `window.location.href`) so a 401 session timeout or 422 validation error
  stays inside the SPA cleanly.
- **Spec 015 compatibility.** Changing `#spending-month` must still update the
  Transactions table to that month, and editing a transaction's category
  inline must still refresh the Cash Flow card immediately.
