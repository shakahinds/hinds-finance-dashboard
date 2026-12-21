# 015: Cash flow view: income, spending, and savings by month

Issue: #15 · Status: Draft · Planner model: Claude Opus 5.5 (High) (Anthropic)

## Goal

The Spending tab shows the household's cash flow the way Empower does: twelve
months of income against spending, with transfers between the family's own
accounts and credit card payments left out. It shows what was saved each month
and the savings rate, and a breakdown by category for the chosen month where
a click on any category lists the transactions behind its figure. This
replaces the "By Category" pie, which adds paychecks, card payments, and
transfers into one circle of "spending", and it delivers the 12-month trend
listed in `PROJECT_BRIEF.md` (Spending Dashboard, "Month-over-month trend line
(last 12 months)").

## Non-goals

- No change to the rules for what counts as income or spending. This view uses
  the rules Home already uses (spec 014, `GET /api/home`), including the
  keyword lists for card payments and payments to people. Improving those
  rules is separate work.
- No change to the responses of `GET /api/home`, `GET /api/spending/summary`,
  `GET /api/spending/baseline`, or `GET /api/transactions`. The Budget tab keeps
  reading `GET /api/spending/summary`.
- No date-range selector (Empower's "This month", "Last 90 days", "Custom"…).
  The window is always the 12 months ending at the chosen month.
- No category breakdown for the whole 12-month window: the breakdown is for
  the chosen month only.
- No display of how much was left out as transfers or card payments.
- No editing from the click-through list. Categories are still changed in the
  Transactions table at the bottom of the tab.
- The "By Account" chart is not fixed or removed. It moves into its own card,
  drawn exactly as today.
- No new tab, and no change to Home, Budget, Net Worth, Investments, Rental, or
  Retirement. Home's "Open Spending" link keeps working as it does.
- No change to the import form, which stays at the top of the Spending tab, or
  to the Transactions table.
- No database columns, no migration, and no change to the demo seed script.
- The money format here is not applied elsewhere (#21 owns one format
  everywhere).
- No browser test tooling.

## Acceptance criteria

Terms used below:

- `C` is the calendar month of the server's local date (`date.today()`), as
  `YYYY-MM`. `L` is the month before `C`.
- **Bank accounts** are accounts of type `checking`, `savings`, or `credit`.
- `M`, the **chosen month**, is the `month` query parameter of
  `GET /api/cashflow`. Without it, `M` is the latest month earlier than `C` that
  has a transaction on a bank account: the same default month as
  `GET /api/home`.
- The **window** is the 12 months ending with `M`, oldest first.

"API and data changes" has the response shapes and the rules. "Test setup" has
the households the criteria name.

### API (stage 3 writes the acceptance tests for these)

1. **Given** a database with no accounts, **when** a signed-in client requests
   `GET /api/cashflow`, **then** the response is 200 and exactly
   `{"month": null, "months": [], "totals": null, "categories": null}`.
   **When** the session cookie is cleared, **then** both `GET /api/cashflow`
   and `GET /api/cashflow/transactions?month=2026-03&kind=spending&category=Groceries`
   return 401.
2. **Given** the March household, **when** `GET /api/cashflow?month=2026-03`
   is requested, **then** `month` is `"2026-03"` and `months` has 12 entries
   whose `month` values are `2025-04`, `2025-05`, … `2026-03` in that order.
   Each of the first ten is
   `{"month": <m>, "income": 0.0, "spending": 0.0, "net": 0.0, "savings_rate": null, "has_transactions": false}`,
   and the last two are:

   ```json
   {"month": "2026-02", "income": 6600.0, "spending": 2875.25, "net": 3724.75, "savings_rate": 56.4, "has_transactions": true}
   {"month": "2026-03", "income": 6812.5, "spending": 2864.49, "net": 3948.01, "savings_rate": 58.0, "has_transactions": true}
   ```

   `totals` is
   `{"income": 13412.5, "spending": 5739.74, "net": 7672.76, "savings_rate": 57.2}`.
3. **Given** the March household, **when** `GET /api/cashflow?month=2026-03`
   is requested, **then** `categories` is exactly:

   ```json
   {"income": [
      {"category": "Income", "amount": 5012.5, "count": 2},
      {"category": "Rental Income", "amount": 1800.0, "count": 1}],
    "spending": [
      {"category": "Rent/Mortgage", "amount": 2000.0, "count": 1},
      {"category": "Groceries", "amount": 374.5, "count": 3},
      {"category": "Rental Property Expenses", "amount": 300.0, "count": 1},
      {"category": "Transfer", "amount": 80.0, "count": 1},
      {"category": "Uncategorized", "amount": 59.99, "count": 2},
      {"category": "Healthcare", "amount": 50.0, "count": 2}]}
   ```

   Neither list contains `Medical Claim Reimbursement`, and the spending
   amounts add up to `months[11].spending` and the income amounts to
   `months[11].income`.
4. **Given** the March household, **when**
   `GET /api/cashflow/transactions?month=2026-03&kind=spending&category=<c>`
   is requested, **then** the response has `month` `"2026-03"`, `kind`
   `"spending"`, `category` `<c>`, and the `total` and `transactions` below,
   in this order (newest date first). Each transaction is shown here as
   `(date, description, account_name, amount, category, counted)`; a `null`
   category is a transaction saved without one.
   - `Healthcare`: total 50.0;
     `(2026-03-25, HEALTH PLAN CLAIM, Checking, 150.0, Medical Claim Reimbursement, -150.0)`,
     `(2026-03-18, CLINIC, Checking, -200.0, Healthcare, 200.0)`.
   - `Groceries`: total 374.5;
     `(2026-03-10, FRESH MARKET REFUND, Card, -25.5, Groceries, -25.5)`,
     `(2026-03-06, DEBIT FRESH MARKET, Checking, -100.0, Groceries, 100.0)`,
     `(2026-03-04, FRESH MARKET, Card, 300.0, Groceries, 300.0)`.
   - `Transfer`: total 80.0;
     `(2026-03-15, ZELLE PAYMENT TO JORDAN, Checking, -80.0, Transfer, 80.0)`.
     None of the transfers between Checking and Savings and neither side of
     the card payment appears.
   - `Uncategorized`: total 59.99;
     `(2026-03-26, HARDWARE STORE, Checking, -40.0, null, 40.0)`,
     `(2026-03-11, UNKNOWN MERCHANT, Card, 19.99, Uncategorized, 19.99)`.
     Neither `MYSTERY DEPOSIT` nor `Property tax Q1` appears.
5. **Given** the March household, **when** the same endpoint is requested with
   `kind=income`, **then** for `category=Income` the total is 5012.5 with
   `(2026-03-28, INTEREST PAID, Savings, 12.5, Income, 12.5)` and
   `(2026-03-01, ACME PAYROLL, Checking, 5000.0, Income, 5000.0)`; for
   `category=Rental Income` the total is 1800.0 with only
   `(2026-03-02, RENT FROM TENANT, Checking, 1800.0, Rental Income, 1800.0)`
   (not the Rental House entry); and for `category=Medical Claim Reimbursement`,
   and for `kind=spending&category=Dining`, the response is 200 with `total`
   0.0 and `transactions` `[]`.
6. **Given** the March household, **then** for every entry in
   `categories.income` and `categories.spending` of
   `GET /api/cashflow?month=2026-03`, the transactions endpoint with that
   `kind` and `category` returns a `total` equal to the entry's `amount` and
   exactly `count` transactions, and the `counted` values add up to `total`
   (to the cent).
7. **Given** the March household with the three "edge months" transactions
   added, **when** `GET /api/cashflow?month=2026-03` is requested, **then** the
   entries for:
   - `2025-11` is `{"income": 0.0, "spending": 0.0, "net": 0.0, "savings_rate": null, "has_transactions": false}`
     (its only transaction is on the Rental House account);
   - `2025-12` is `{"income": 1000.0, "spending": 2000.0, "net": -1000.0, "savings_rate": -100.0, "has_transactions": true}`;
   - `2026-01` is `{"income": 0.0, "spending": 100.0, "net": -100.0, "savings_rate": null, "has_transactions": true}`;

   (each with its `month`), February and March are unchanged, and `totals` is
   `{"income": 14412.5, "spending": 7839.74, "net": 6572.76, "savings_rate": 45.6}`.
8. **Given** one checking account with two transactions, each
   `{"description": "ACME PAYROLL", "amount": 100, "category": "Income"}`,
   one dated the 10th of the month before `L` and one dated the first day of
   `C`, **when** `GET /api/cashflow` is requested with no parameters, **then**
   `month` is the month before `L`, it equals `month` from `GET /api/home`, and
   the last entry of `months` is that month with `income` 100.0. **When** a
   third such transaction dated the 10th of `L` is added, **then** `month` is
   `L`. **When** `month=<C>` is requested explicitly, **then** the window ends
   with `C`, and its last entry has `income` 100.0, `spending` 0.0, `net`
   100.0, `savings_rate` 100.0, and `has_transactions` true.
9. **Given** the March household, **then** the last entry of `months` from
   `GET /api/cashflow?month=2026-03` has the same `income` and `spending` as
   `cash_flow` from `GET /api/home?month=2026-03`, and the entry before it has
   the same `income` and `spending` as `cash_flow.previous`.
10. **When** `GET /api/cashflow` is requested with `month` set to `2026-13`,
    `2026-3`, or `March`, **then** the response is 422. **When**
    `GET /api/cashflow/transactions` is requested without `month`, without
    `kind`, without `category`, with `kind=transfer`, with `category=` (empty),
    or with `month=2026-13`, **then** the response is 422.
11. **Given** a database filled by the demo seed (`scripts/seed_demo_db.py`),
    **when** `GET /api/cashflow` is requested, **then**:
    - `month` is `L`, and the `month` values in `months` are, in order, the
      `month` values in `months` from `GET /api/spending/baseline`;
    - every entry has `income` 12400.0 and `has_transactions` true, and its
      `spending` equals that month's `total` in the baseline;
    - the last entry is `{"month": L, "income": 12400.0, "spending": 3478.16, "net": 8921.84, "savings_rate": 72.0, "has_transactions": true}`,
      and its `spending` equals `cash_flow.spending` from `GET /api/home`;
    - `totals` is `{"income": 148800.0, "spending": 42071.54, "net": 106728.46, "savings_rate": 71.7}`;
    - `categories` is `{"income": [{"category": "Income", "amount": 12400.0, "count": 2}], "spending": [{"category": "Rent/Mortgage", "amount": 2400.0, "count": 1}, {"category": "Groceries", "amount": 613.56, "count": 4}, {"category": "Utilities", "amount": 244.24, "count": 1}, {"category": "Dining", "amount": 118.46, "count": 1}, {"category": "Transportation", "amount": 85.91, "count": 1}, {"category": "Subscriptions", "amount": 15.99, "count": 1}]}`;
    - `GET /api/cashflow/transactions?month=<L>&kind=spending&category=Groceries`
      returns four `FRESH MARKET` transactions on `Demo Credit Card` with
      `total` 613.56, and no transaction returned for any category of `L`, of
      either kind, has a description containing `PAYMENT` (the card payments
      `DEMO CREDIT CARD PAYMENT` and `PAYMENT THANK YOU` are left out).

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by this branch's seed script, the server on
port 8115, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a
criterion says otherwise. The texts in parentheses are for a database seeded
in December 2026, where `L` is November 2026.

12. **Given** the user has just signed in, **when** they click the Spending
    tab, **then** the month picker shows `L` (November 2026), not the current
    month; no pie chart appears anywhere on the tab; and a **Cash Flow** card
    below the import form shows, for November 2026, Income `$12,400.00`,
    Spending `$3,478.16`, Net `$8,921.84` in green, and Savings rate `72.0%`.
13. **Then** the card's chart has 12 month groups labeled from `Dec 2025` to
    `Nov 2026`, each with an Income bar and a Spending bar, a legend naming
    the two, and the Income bars all the same height.
14. **Then** the card's 12-month table lists the months `Dec 2025` to
    `Nov 2026`, oldest first, with columns Month, Income, Spending, Net, and
    Savings rate. The `Nov 2026` row reads `$12,400.00`, `$3,478.16`,
    `$8,921.84`, `72.0%`, and the last row, `12 months`, reads `$148,800.00`,
    `$42,071.54`, `$106,728.46`, `71.7%`.
15. **Then** "Spending by category — November 2026" lists, in this order,
    Rent/Mortgage `$2,400.00` `69%`, Groceries `$613.56` `18%`, Utilities
    `$244.24` `7%`, Dining `$118.46` `3%`, Transportation `$85.91` `2%`, and
    Subscriptions `$15.99` `0%`, each with a bar sized to its share; and
    "Income by category — November 2026" lists only Income `$12,400.00`.
    Neither list shows Transfer.
16. **When** the user clicks Groceries, **then** a list opens directly under
    it with four `FRESH MARKET` rows on Demo Credit Card, newest first, dated
    `2026-11-25`, `2026-11-18`, `2026-11-11`, and `2026-11-04`, for
    `$146.27`, `$176.14`, `$144.66`, and `$146.49`, and a line `Total $613.56`.
    **When** they click Groceries again, **then** the list closes. **When**
    they click Income, **then** its list shows the two `ACME CORP PAYROLL`
    rows of `$6,200.00` on Demo Checking and `Total $12,400.00`, and the
    Groceries list is not open at the same time.
17. **When** the user sets the month picker to October 2026, **then** the
    figures read Income `$12,400.00`, Spending `$3,570.61`, Net `$8,829.39`,
    Savings rate `71.2%`; the table's first row is `Nov 2025` with `—` in
    every figure column and its `12 months` row reads `$136,400.00`,
    `$38,593.38`, `$97,806.62`, `71.7%`; the category lists are headed
    October 2026; and the By Account chart and the Transactions table show
    October 2026.
18. **Given** the Home tab, **when** the user follows `Open Spending`, **then**
    the Spending tab opens on November 2026 and the Cash Flow card's Spending
    reads `$3,478.16`, which Home shows rounded as `$3,478`.
19. **When** the user changes the November `STREAMFLIX` transaction to
    Uncategorized in the Transactions table, **then**, without changing the
    month or leaving the tab, the spending list no longer shows Subscriptions,
    shows Uncategorized `$15.99`, and Spending still reads `$3,478.16`.
20. **Given** a server started on a checkout with no database (with
    `FINANCE_PIN_SHAKA=demo` set, so the login exists), **when** the user
    signs in and opens the Spending tab, **then** the Cash Flow card shows
    `No full month of transactions yet.` with no `$0`, `NaN`, `null`, or
    `undefined` in it, and the month picker shows the current month.
21. **Given** the demo database in a 390 px wide window, **when** the Spending
    tab is open, **then** the Cash Flow card's figures, table, and category
    lists fit the width (the table may scroll inside its own box) and the page
    does not scroll sideways.
22. **Given** the Spending tab is open and the server is then stopped, **when**
    the user changes the month picker, **then** the Cash Flow card shows
    `Could not load cash flow.` and a Retry button, and no figures from the
    earlier month stay in the card.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a
  fresh temporary database. Everything below goes through it; do not import
  from `backend.main` at module level. For the 401s in criterion 1, call
  `client.cookies.clear()` and repeat the requests.
- `GET /api/cashflow` and `GET /api/cashflow/transactions` do not exist yet
  and return 404. Assert the status code first, so each test fails on an
  assertion.
- Compute `C` and `L` from `datetime.date.today()`. Month arithmetic must
  cross year ends (the month before `2027-01` is `2026-12`).
- Create an account: `client.post("/api/accounts", json={"name": "Checking",
  "type": "checking"})` returns 200 and a body with `id`.
- Add a transaction: `client.post("/api/transactions", json={"account_id": id,
  "date": "2026-03-04", "description": "FRESH MARKET", "amount": 300,
  "category": "Groceries"})`. Leave `category` out for a transaction with no
  category (it is then stored as `null`, since no category rule matches these
  descriptions in a fresh database). A category is free text and need not be
  in the category list. Checking and savings record money in as positive;
  credit cards record charges as positive.
- A fresh database has the categories Income (income-flagged), Groceries,
  Dining, Utilities, Rent/Mortgage, Transportation, Insurance, Entertainment,
  Healthcare, Subscriptions, Shopping, Travel, Transfer, Fees/Interest, and
  Uncategorized. Add one with
  `client.post("/api/categories", json={"name": "...", "is_income": true})`,
  or `false` for a spending category.
- Pass category names as query parameters (`params={...}`), so names such as
  `Rent/Mortgage` and `Rental Income` are encoded.
- Compare money and `savings_rate` with `==` on the values given here; they
  are rounded by the server (cents, and one decimal for the rate).
- For criterion 11, fill the test database with
  `from scripts.seed_demo_db import seed` and `seed(client)`, imported inside
  the test function. The seed's amounts depend only on each month's position,
  so the newest seeded month (`L`) always has the figures given.

**March household** (criteria 2 to 7 and 9): Checking (`checking`), Savings
(`savings`), Card (`credit`), and Rental House (`real_estate`), and three added
categories: `Medical Claim Reimbursement` and `Rental Income`, both
income-flagged, and `Rental Property Expenses`, which is not. Transactions:

| Account | Date | Description | Amount | Category | Counts as |
|---|---|---|---|---|---|
| Checking | 2026-03-01 | ACME PAYROLL | 5000 | Income | income 5,000 |
| Savings | 2026-03-28 | INTEREST PAID | 12.50 | Income | income 12.50 |
| Checking | 2026-03-02 | RENT FROM TENANT | 1800 | Rental Income | income 1,800 |
| Rental House | 2026-03-02 | Rent - March | 1800 | Rental Income | nothing: not a checking or savings account |
| Rental House | 2026-03-09 | Property tax Q1 | -600 | (none) | nothing: not a checking or credit account |
| Checking | 2026-03-03 | MORTGAGE CO | -2000 | Rent/Mortgage | spending 2,000 |
| Card | 2026-03-04 | FRESH MARKET | 300 | Groceries | spending 300 |
| Checking | 2026-03-06 | DEBIT FRESH MARKET | -100 | Groceries | spending 100 |
| Card | 2026-03-10 | FRESH MARKET REFUND | -25.50 | Groceries | spending −25.50 |
| Card | 2026-03-11 | UNKNOWN MERCHANT | 19.99 | Uncategorized | spending 19.99, as Uncategorized |
| Checking | 2026-03-12 | TRANSFER TO SAVINGS | -500 | Transfer | nothing |
| Savings | 2026-03-12 | TRANSFER FROM CHECKING | 500 | Transfer | nothing |
| Checking | 2026-03-15 | ZELLE PAYMENT TO JORDAN | -80 | Transfer | spending 80, as Transfer |
| Checking | 2026-03-18 | CLINIC | -200 | Healthcare | spending 200 |
| Checking | 2026-03-20 | PAYMENT TO CARD ENDING 1234 | -900 | Transfer | nothing |
| Card | 2026-03-20 | PAYMENT THANK YOU | -900 | Transfer | nothing |
| Checking | 2026-03-22 | MYSTERY DEPOSIT | 75 | (none) | nothing: a deposit to checking |
| Checking | 2026-03-25 | HEALTH PLAN CLAIM | 150 | Medical Claim Reimbursement | spending −150, against Healthcare |
| Checking | 2026-03-26 | HARDWARE STORE | -40 | (none) | spending 40, as Uncategorized |
| Checking | 2026-03-27 | PLUMBER FOR RENTAL | -300 | Rental Property Expenses | spending 300 |
| Checking | 2026-02-01 | ACME PAYROLL | 4800 | Income | income 4,800 |
| Checking | 2026-02-02 | RENT FROM TENANT | 1800 | Rental Income | income 1,800 |
| Checking | 2026-02-03 | MORTGAGE CO | -2000 | Rent/Mortgage | spending 2,000 |
| Card | 2026-02-05 | FRESH MARKET | 410.25 | Groceries | spending 410.25 |
| Checking | 2026-02-09 | CORNER SHOP | -15 | (none) | spending 15 |
| Checking | 2026-02-20 | ROOF REPAIR FOR RENTAL | -450 | Rental Property Expenses | spending 450 |

March spending by category is Rent/Mortgage 2,000.00, Groceries 374.50,
Rental Property Expenses 300.00, Transfer 80.00, Uncategorized 59.99, and
Healthcare 50.00, which total 2,864.49. March income is 6,812.50. February's
income is 6,600.00 and its spending 2,875.25. The savings rates are
100 × 3,948.01 / 6,812.50 = 57.95…, shown as 58.0; 100 × 3,724.75 / 6,600 =
56.43…, shown as 56.4; and over the window 100 × 7,672.76 / 13,412.50 =
57.20…, shown as 57.2.

**Edge months** (criterion 7), added to the March household:

| Account | Date | Description | Amount | Category |
|---|---|---|---|---|
| Rental House | 2025-11-02 | Rent - November | 1800 | Rental Income |
| Checking | 2025-12-01 | ACME PAYROLL | 1000 | Income |
| Checking | 2025-12-03 | MORTGAGE CO | -2000 | Rent/Mortgage |
| Card | 2026-01-10 | FRESH MARKET | 100 | Groceries |

## API and data changes

### Shared rules

Income and spending follow the rules `GET /api/home` uses for its
`cash_flow`, with the rental property's costs counted (spec 014, "API and data
changes"). In short, for a transaction dated in a month:

- **Income** is the `amount` of each transaction on a checking or savings
  account whose category is income-flagged and is not a reimbursement
  category (today only `Medical Claim Reimbursement`). It is listed under its
  own category, and `counted` is its `amount`.
- **Spending** looks only at checking and credit accounts. Each transaction
  takes the first rule that fits:

  | # | Transaction | Spending |
  |---|---|---|
  | 1 | Its category is a reimbursement category | Counts under the category it pays back (`Healthcare`): `counted` is minus the amount received (`-amount` on checking, `amount` on a card) |
  | 2 | Its category is income-flagged | None |
  | 3 | A deposit to checking (amount above zero) | None |
  | 4 | A card payment: the description contains `payment thank you`, `autopay`, `automatic payment`, `card ending`, or `payment to metro card` | None |
  | 5 | Its category is `Transfer`, unless the description contains `payment to `, `zelle`, `apple cash sent`, `cash app`, or `venmo` | None |
  | 6 | Anything else | Counts under its category: `counted` is `-amount` on checking and `amount` on a card, so a card refund lowers spending. A missing or empty category counts as `Uncategorized` |

  Descriptions match without regard to case. `Rental Property Expenses` counts
  like any other category.
- Transactions on savings (for spending), investment, retirement, loan, real
  estate, and every other account type count toward neither.

One backend function must decide, for each transaction, whether it counts,
toward which kind and category, and its `counted` amount. `GET /api/home`,
`GET /api/spending/baseline` (which keeps leaving out `Rental Property
Expenses`), `GET /api/cashflow`, and `GET /api/cashflow/transactions` all take
their figures from it, so a click-through list always adds up to the figure
it explains. The responses of `GET /api/home` and `GET /api/spending/baseline`
do not change.

### `GET /api/cashflow`

New. One optional query parameter, `month` (`YYYY-MM`, month 01 to 12; anything
else is a 422). Needs a session like every `/api/` path. The response for the
demo data seeded in December 2026 (lists cut short):

```json
{
  "month": "2026-11",
  "months": [
    {"month": "2025-12", "income": 12400.0, "spending": 3504.84, "net": 8895.16,
     "savings_rate": 71.7, "has_transactions": true},
    "…",
    {"month": "2026-11", "income": 12400.0, "spending": 3478.16, "net": 8921.84,
     "savings_rate": 72.0, "has_transactions": true}
  ],
  "totals": {"income": 148800.0, "spending": 42071.54, "net": 106728.46, "savings_rate": 71.7},
  "categories": {
    "income": [{"category": "Income", "amount": 12400.0, "count": 2}],
    "spending": [{"category": "Rent/Mortgage", "amount": 2400.0, "count": 1},
                 {"category": "Groceries", "amount": 613.56, "count": 4}, "…"]
  }
}
```

- **`month`** is `M`. With no parameter and no bank-account transaction dated
  before `C`, it is `null`, and the response is
  `{"month": null, "months": [], "totals": null, "categories": null}`.
- **`months`** always has 12 entries, the window's months oldest first, each
  with:
  - `income` and `spending`: that month's totals under the shared rules,
    rounded to cents after adding;
  - `net`: `income − spending` from those rounded values, rounded to cents;
  - `savings_rate`: `100 × net / income`, rounded to one decimal, or `null`
    when `income` is zero or less. It can be negative, or above 100 when
    refunds make spending negative;
  - `has_transactions`: whether any transaction on a bank account is dated in
    that month. A month without one still reports zeros.
- **`totals`** adds the twelve entries' rounded `income` and `spending`
  (rounded to cents after adding), so the table's columns add up; `net` and
  `savings_rate` follow from them by the same formulas.
- **`categories`** describes `M` only. `income` and `spending` each list every
  category with at least one counted transaction in `M`: `category`, `amount`
  (the sum of `counted`, rounded to cents after adding; it can be zero or
  negative), and `count` (the number of counted transactions, including a
  reimbursement counted against its category). Each list is ordered by
  `amount`, largest first, then by `category`. The spending amounts add up to
  that month's `spending`, and the income amounts to its `income`, give or
  take a cent of rounding.

### `GET /api/cashflow/transactions`

New. Lists the transactions behind one category's figure. Query parameters,
all required: `month` (`YYYY-MM` as above), `kind` (`income` or `spending`),
and `category` (non-empty, matched exactly as stored; `Uncategorized` also
matches transactions whose category is missing or empty). Anything missing or
invalid is a 422. Needs a session.

```json
{
  "month": "2026-03",
  "kind": "spending",
  "category": "Healthcare",
  "total": 50.0,
  "transactions": [
    {"id": 18, "date": "2026-03-25", "description": "HEALTH PLAN CLAIM",
     "account_name": "Checking", "amount": 150.0,
     "category": "Medical Claim Reimbursement", "counted": -150.0},
    {"id": 14, "date": "2026-03-18", "description": "CLINIC",
     "account_name": "Checking", "amount": -200.0,
     "category": "Healthcare", "counted": 200.0}
  ]
}
```

- `transactions` holds exactly the transactions the shared rules count toward
  that kind and category in that month, ordered by `date` newest first, then
  by `id` newest first. `amount` and `category` are as stored (`category` may
  be `null`); `counted` is what the transaction adds to the figure.
- `total` is the sum of `counted`, rounded to cents after adding: the same
  value as the category's `amount` in `GET /api/cashflow` for that month.
- A category with nothing counted returns `total` 0.0 and `transactions` `[]`,
  not a 404.

### Data

No database columns and no migration. Both endpoints only read.

## UI changes

All changes are on the **Spending** tab. The import card stays first and the
Transactions card stays last.

**Cash Flow card** (replaces the "Spending Overview" card and its "By
Category" pie). The existing `Month` picker moves into this card's header and
keeps driving the whole tab. Contents, top to bottom:

1. **Figures for the chosen month**, headed with it written out
   (`November 2026`): Income, Spending, Net, and Savings rate. Net is green
   when zero or more and red when negative. A `null` savings rate shows `—`.
2. **Chart**: a Chart.js bar chart of the window, one group per month labeled
   `Mon YYYY` (`Dec 2025`), with an Income bar (green) and a Spending bar
   (red), and a legend. It replaces the pie's canvas; the pie is gone.
3. **12-month table**: columns Month, Income, Spending, Net, Savings rate; one
   row per window month, oldest first, with the chosen month's row
   highlighted; then a `12 months` row from `totals`. A month whose
   `has_transactions` is false shows `—` in every figure column. The table
   sits in a box that scrolls sideways by itself on a narrow screen.
4. **Spending by category — {Month YYYY}**: one row per entry in
   `categories.spending`, in the API's order: the category name, a bar whose
   width is its share of the month's spending (no bar when the amount or the
   month's spending is zero or less), the amount, and the share as a whole
   percent (`69%`; `—` when the month's spending is zero or less). These bars
   are plain HTML, not Chart.js. With no entries: `No spending in {Month YYYY}.`
5. **Income by category — {Month YYYY}**: the same for `categories.income`,
   without the share column. With no entries: `No income in {Month YYYY}.`

Every category row is a button. Clicking one requests
`GET /api/cashflow/transactions` for that month, kind, and category, and opens
a list directly under the row: Date, Description, Account, Amount (as stored),
and Counted, plus the stored category in muted text when it differs from the
row's category (so the health plan claim shows why it is under Healthcare),
then a line `Total {total}`. Clicking the same row again closes it. Opening
one row closes any other. While loading, the list shows `Loading…`; on
failure it shows `Could not load these transactions.`

**Money format in this card**: dollars and cents with thousands separators
and the minus sign before the dollar sign (`$12,400.00`, `-$1,000.00`).
Savings rates have one decimal and a percent sign (`72.0%`).

**Default month.** At sign-in the Spending month picker is left for the tab
to set. When the Spending tab opens and the picker has no month (no month was
chosen since sign-in and no Home link set one), the tab requests
`GET /api/cashflow` without `month` and sets the picker to the returned
`month`; when that is `null`, it sets the picker to the current month. Any
other time, the tab requests `GET /api/cashflow?month=<picker>`. Home's
`Open Spending` link and attention item still set the picker before opening
the tab. The By Account chart and the Transactions table use the same month as
the card, so the tab never shows two months at once.

**Reloading.** The card reloads when the tab opens, when the picker changes,
and after a category is changed in the Transactions table, keeping the same
month. Only the latest request may draw, so a slow earlier response never
replaces newer figures. While loading, the card shows `Loading…` in place of
its figures. If `GET /api/cashflow` fails, the card shows
`Could not load cash flow.` and a Retry button that requests again, and no
earlier figures stay in the card. A 401 returns to the login screen, as
everywhere else. When `month` is `null`, the card shows only
`No full month of transactions yet.`

**By Account card**: the existing "By Account" bar chart moves out of the old
card into its own card, titled `By Account`, between the Cash Flow card and
the Transactions card, and is drawn exactly as today from
`GET /api/spending/summary`.

## Planner's choices the owner can change

1. **Savings rate is what is left of take-home pay.** It is
   (income − spending) / income, where income is the money that lands in
   checking and savings. Empower instead divides money moved into savings and
   retirement by gross pay. The app imports only net paychecks, so it cannot
   see payroll 401(k) contributions; the other choice would need gross pay and
   contributions entered by hand.
2. **The same rules as Home, including the rental property.** Rent that lands
   in checking or savings is income and `Rental Property Expenses` is
   spending, as on Home. Entries logged only on the Rental tab count toward
   neither, so nothing counts twice. Leaving the rental out, as the
   Retirement tab's baseline does, would make this view disagree with Home.
3. **The Spending tab opens on the last full month with transactions**, the
   month Home reports, instead of the current month, which is usually empty
   until statements arrive. The other choice keeps today's default and opens
   on a month in progress, often with an empty card.
4. **The window is always the 12 months ending at the chosen month**, with no
   range selector. Picking an older month moves the whole window back.
   Empower-style ranges (90 days, year to date, custom) would need a second
   control and a different API.
5. **The category breakdown is for the chosen month only.** A breakdown for
   the whole window would answer "where did the year's money go" but would
   need its own click-through rules for 12 months of transactions.
6. **A click shows only the transactions that make up the figure, inside the
   card**, with the amount each one counted. The other choice, filtering the
   Transactions table below by category, would show transfers and deposits
   that do not count and miss the reimbursement that lowers Healthcare, so the
   list would not add up to the figure.
7. **Income categories are listed and clickable too**, not just spending, so
   the household can check which deposits counted as income.
8. **The By Account chart stays as it is**, in its own card. It still adds
   money in and out together, as the pie did; fixing or removing it is not in
   this issue. The other choice drops it now.
9. **Cents in this card**, unlike Home's whole dollars, so a click-through
   list can be checked against its total to the cent.
10. **Months without transactions show `—` and count as zero** in the
    12-month totals. Because the totals are sums, not averages, an empty month
    does not change the window's savings rate.

## Risks for the reviewer

- **One set of rules.** A second copy of the income and spending rules for the
  new endpoints will drift from Home's. Criteria 9 and 11 compare the new
  figures with Home and the baseline; criterion 6 checks that every
  click-through list adds up to its figure. `tests/test_home_overview.py`,
  `tests/test_spending_baseline.py`, and
  `tests/acceptance/test_014_home_overview.py` must pass unchanged, which
  matters if `spending_by_month` is refactored to report per transaction.
- **The baseline must not move.** Counting `Rental Property Expenses` here must
  not leak into `GET /api/spending/baseline`, which sets the Retirement tab's
  spending goal.
- **Signs.** Checking records a purchase as negative and a card as positive.
  `counted` must flip the sign on checking only, a card refund must lower its
  category, and a reimbursement on checking must lower Healthcare by the
  amount received. Rule order matters: a reimbursement is income-flagged and
  must be handled before income categories are skipped, and it must not also
  count as income.
- **Uncategorized.** A missing, empty, or `Uncategorized` category all count as
  `Uncategorized`, and `category=Uncategorized` must list all three. A deposit
  to checking with no category is not spending at all.
- **Cents.** Round each month after adding its transactions, compute `net` and
  `savings_rate` from the rounded values, and build `totals` from the rounded
  months. A rate near a rounding edge (the demo's 71.9503… is shown as 72.0)
  must come out the same as in the criteria.
- **Division by zero.** A month with no income (criterion 7's January) must
  give `savings_rate` `null`, not an error, `Infinity`, or `NaN` on the page.
- **Months and dates.** The window is 12 `YYYY-MM` strings that must cross year
  ends; `_shift_month` in `backend/main.py` already does this. Transaction
  dates are ISO strings, so a month is a string prefix. The default month
  comes from the server's local date and must never be `C`, or a statement
  that closes on the 5th makes the tab open on five days of data.
- **Picker default at sign-in.** Today sign-in sets the Spending picker to the
  current month, and idle sign-out and session expiry re-run that path. Each
  must leave the picker for the tab to set, while Home's links must still win.
- **Names and descriptions in HTML.** Category names and transaction
  descriptions are typed or imported by the household and go into the new
  rows and lists. Escape them with `escapeHtml`, and build query strings with
  `encodeURIComponent` (`Rent/Mortgage`, `Fees/Interest`, and names with `&`).
- **Stale responses.** Changing the picker quickly, or clicking two categories
  in a row, must not let an earlier response draw over a later one, as Home's
  load counter already prevents.
- **Charts.** The old pie canvas must be removed and its Chart.js instance not
  left behind; `renderChart` destroys a chart by canvas id before redrawing.
  The figures, table, and category lists must not depend on Chart.js loading.
- **Live data.** There is no migration and both endpoints only read. On the
  family's data the first load shows whatever the existing keyword rules make
  of real descriptions: a card payment or transfer worded differently from the
  keywords will show as spending, and the click-through is how the household
  finds it.
