# 014: Home overview page

Issue: #14 · Status: Draft · Planner model: Claude Fable 5.2

## Goal

After signing in, the household lands on a Home tab that answers "how are we
doing" on one screen: net worth and its change, the last full month's income
and spending against the month before, budget progress, the chance the
retirement plan works, and what needs updating. Each block opens the tab that
holds its detail. Today sign-in lands on the import form, above a current
month that is empty until statements arrive.

## Non-goals

- No charts on Home. Every block is text and one progress bar, so Home also
  works when Chart.js cannot load (#32).
- No month picker on Home, and no net figure or savings rate.
- No change to the Spending, Budget, Net Worth, Investments, Rental, or
  Retirement tabs, except that Home's links set the month on the first two.
  The import form stays at the top of the Spending tab.
- No change to `GET /api/networth`, `GET /api/spending/summary`,
  `GET /api/spending/baseline`, or `GET /api/retirement` responses.
- Home's money format is not applied to the other tabs (#21).
- No database columns and no migration.
- No browser test tooling.

Home overlaps other issues on the board. Each keeps what is listed here, and
this spec does not build it:

| Issue | It owns | Home's part |
|---|---|---|
| #15 Cash flow view | The 12-month trend, savings rate, category breakdown, click-through to transactions, and replacing the pie | One month's income and spending totals and the month before. The rules for those totals are set here, in one backend function that #15 reuses |
| #18 Monthly check-in | The per-account checklist: which accounts lack a statement or balance, the age of each balance, the list of uncategorized transactions | Three counts, each linking to the tab where it is fixed. #18 may replace or feed the block |
| #20 Net worth page | Balances per account, change over a chosen range, the chart axis | One total and its change over 1 and 12 months |
| #21 Reading layout | The sidebar, the separate data-entry page, one money format everywhere | Home is a seventh tab in the existing tab bar and formats only its own numbers |
| #22 Plan coach | Rule-based suggestions about the plan, taxes, and budgets. The Retirement tab's warnings stay on that tab | Nothing |
| #9 Envelope budgeting | Carrying budgets forward and rollover | Home says so when the month has no budgets |
| #31 Negative debt balances | How a debt entered as a negative number counts. The owner merges it before this reaches Verify | Home reports the same total as `GET /api/networth`, so it changes when #31 does |
| #35 Budget tab Actual (closed by #38) | The Budget tab's Actual column, which now reads `spent` from `GET /api/spending/summary`: card charges plus money out of every other account, per category | Home's budget block uses the spending rules set here. The two agree on the demo data and differ where the rules do: reimbursements, deposits to checking, transfers, and accounts other than checking and cards |
| #8 and #12 Phone layout | The header and tab strip on a phone. Spec 012 counts six tabs | Home's blocks stack in one column on a narrow screen; whichever of 012 and 014 merges second updates the tab count |

Emergency fund and debt payoff (#28) and safe spending (#17) do not appear on
Home.

## Acceptance criteria

Terms used below:

- `C` is the calendar month of the server's local date (`date.today()`), as
  `YYYY-MM`. `L` is the month before `C`: the last full month.
- `M`, the **report month**, is the month the income, spending, and budget
  figures describe. By default it is the latest month, not later than `L`,
  that has at least one transaction on a checking, savings, or credit account.
  `GET /api/home?month=YYYY-MM` uses that month instead, whatever it holds.
- `NW(m)` is net worth at the end of month `m`: each account's latest balance
  dated `m` or earlier, with credit and loan accounts subtracted. An account
  with no balance by then counts as zero.

"API and data changes" has the response shape and the exact rules for income
and spending. "Test setup" has the three households the criteria name.

### API (stage 3 writes the acceptance tests for these)

1. **Given** a database with no accounts, **when** a signed-in client requests
   `GET /api/home`, **then** the response is 200 with exactly the keys `month`,
   `net_worth`, `cash_flow`, `budget`, `retirement`, and `attention`, where the
   first five are `null` and `attention` is `[]`. The same request without a
   session cookie returns 401.
2. **Given** the balances household, **then** `net_worth` is
   `{"as_of_month": "2026-01", "total": 41500.0, "change_1m": 3500.0,
   "change_12m": 37500.0}`, and `total` equals `totals.net_worth` from
   `GET /api/networth`.
3. **Given** the balances household without its 2024-11 balance, **then**
   `change_12m` is `null` and the other three values are unchanged. **Given**
   one account with one balance, **then** `change_1m` and `change_12m` are both
   `null` and `total` is that balance.
4. **Given** the March household, **when** `GET /api/home?month=2026-03` is
   requested, **then** `month` is `"2026-03"` and `cash_flow` is
   `{"income": 6812.5, "spending": 2864.49, "previous": {"month": "2026-02",
   "income": 6600.0, "spending": 2875.25}}`. Both income figures include the
   1,800 of rent deposited to Checking that month, and both spending figures
   include that month's rental property cost paid from Checking (300 and
   450). None includes the entries on the Rental House account.
5. **Given** the March household without its six February transactions,
   **then** `cash_flow.previous` is `null` and `income` and `spending` are
   unchanged.
6. **Given** one checking account with a transaction in the month before `L`
   and one dated the first day of `C`, **when** `GET /api/home` is requested
   with no parameters, **then** `month` is the month before `L`. **When** a
   transaction dated in `L` is added, **then** `month` is `L`.
7. **Given** the March household, **when** `month=2026-07` is requested (a
   month with no transactions), **then** `month` is `"2026-07"`, `cash_flow` is
   `{"income": 0.0, "spending": 0.0, "previous": null}`, and
   `budget.categories` is `[]`. **When** `month` is `2026-13`, `2026-3`, or
   `March`, **then** the response is 422.
8. **Given** the March household with the budgets in "Test setup", **when**
   `month=2026-03` is requested, **then** `budget` is

   ```json
   {"budgeted": 3250.0, "spent": 2724.5, "over_count": 2, "categories": [
     {"category": "Rental Property Expenses", "budget": 250.0, "spent": 300.0, "over": true},
     {"category": "Groceries", "budget": 350.0, "spent": 374.5, "over": true},
     {"category": "Healthcare", "budget": 50.0, "spent": 50.0, "over": false},
     {"category": "Rent/Mortgage", "budget": 2500.0, "spent": 2000.0, "over": false},
     {"category": "Dining", "budget": 100.0, "spent": 0.0, "over": false}]}
   ```

9. **Given** the March household with no budgets, **then** `budget` is
   `{"budgeted": 0.0, "spent": 0.0, "over_count": 0, "categories": []}`.
10. **Given** the plan household with a spending goal, **then** `retirement`
    has `success_pct` equal to `monte_carlo.success_pct` from
    `GET /api/retirement` (strictly between 0 and 100), `runs` equal to
    `monte_carlo.runs`, and `plan_end_year` equal to `summary.plan_end_year`.
    **Given** the same plan saved without a spending goal, **then**
    `success_pct` and `runs` are `null` and `plan_end_year` is unchanged.
11. **Given** accounts A, B, C, and D, where A's latest balance is dated `L`,
    B's the month before `L`, C's three months before `L`, and D has none,
    **then** `attention` is `[{"kind": "accounts_without_balance", "count": 1,
    "month": null}, {"kind": "stale_balances", "count": 2, "month": L}]`.
    **When** B gets a balance dated `C`, **then** the second item is
    `{"kind": "stale_balances", "count": 2, "month": C}` (A and C are now the
    stale ones). **Given** only A, B, and C, each with one balance dated three
    months before `L`, **then** the only item is
    `{"kind": "stale_balances", "count": 3, "month": L}`.
12. **Given** the March household, whose four accounts have no balances,
    **when** `month=2026-03` is requested, **then** `attention` is
    `[{"kind": "accounts_without_balance", "count": 4, "month": null},
    {"kind": "uncategorized_transactions", "count": 3, "month": "2026-03"}]`,
    in that order. **When** each account gets a balance dated `L`, **then**
    only the second item remains.
13. **Given** a database filled by the demo seed (`scripts/seed_demo_db.py`),
    **when** `GET /api/home` is requested, **then**:
    - `month` is `L`, and `cash_flow` is `{"income": 12400.0,
      "spending": 3478.16, "previous": {"month": <month before L>,
      "income": 12400.0, "spending": 3570.61}}`;
    - `budget` has `budgeted` 3650.0, `spent` 3462.17, and `over_count` 1; its
      first category is `{"category": "Groceries", "budget": 600.0,
      "spent": 613.56, "over": true}`, and Rent/Mortgage has `spent` 2400.0 and
      `over` false;
    - `net_worth` has `as_of_month` `L`, `change_1m` 6150.0, `change_12m`
      73800.0, and `total` equal to `totals.net_worth` from `GET /api/networth`;
    - `retirement.success_pct` equals `monte_carlo.success_pct` from
      `GET /api/retirement`;
    - `attention` is `[{"kind": "accounts_without_balance", "count": 1,
      "month": null}]`;
    - for the oldest and the newest month in `months` from
      `GET /api/spending/baseline`, `GET /api/home?month=<that month>` reports
      `cash_flow.spending` equal to that month's `total`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by this branch's seed script, the server on
port 8114, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a
criterion says otherwise. The texts in parentheses are for a database seeded in
December 2026, where `M` is November 2026.

14. **Given** the login screen, **when** the user signs in, **then** the Home
    tab is selected and its five blocks are all visible without scrolling. The
    tab bar reads Home, Spending, Budget, Net Worth, Investments, Rental,
    Retirement on one row beside the title, in a header as tall as on `main`.
15. **Then** the net worth block shows the same figure as the "Net Worth" box
    on the Net Worth tab, in whole dollars, with `as of November 2026`,
    `+$6,150 in 1 month`, and `+$73,800 in 12 months`, both in green. (#31
    merges before this reaches Verify, and the demo's figure is then
    $1,853,850. On `main` today it is $2,477,450.)
16. **Then** the income and spending block is headed `November 2026` and shows
    Income `$12,400` with `same as October`, and Spending `$3,478` with
    `$92 less than October` in green.
17. **Then** the budget block shows `$3,462 of $3,650 budgeted`, `95%`, a
    progress bar filled to match, `1 of 5 categories over budget`, and
    `Groceries: $14 over`. Rent/Mortgage, spent exactly to its budget, is not
    listed as over.
18. **Then** the chance of success block shows the same rounded percentage as
    "Chance of success" on the Retirement tab, in the same color (`54%`, red),
    with `of 1,000 simulated markets last through 2074`.
19. **Then** the needs-attention block lists exactly one item,
    `1 account has no balance on file`.
20. **When** the user follows each block's link, **then** `Open Net Worth`,
    `Open Spending`, `Open Budget`, and `Open Retirement` select those tabs;
    the Spending and Budget tabs open with their month picker set to
    November 2026 and show that month's data; and the attention item opens the
    Net Worth tab. Clicking Home returns to the overview.
21. **When** the user changes the STREAMFLIX transaction in November to
    Uncategorized on the Spending tab and returns to Home, **then** the list
    adds `1 transaction in November 2026 has no category`, which opens the
    Spending tab on November, and Spending still reads `$3,478`. **When** the
    user then saves a balance of 18,500 for Demo Checking for the current month
    on the Net Worth tab and returns, **then** the net worth block reads
    `as of December 2026`, `+$500 in 1 month`, and `+$68,150 in 12 months`, and
    the list adds `6 balances are older than December 2026`.
22. **Given** a server started on a checkout with no database (with
    `FINANCE_PIN_SHAKA=demo` set, so the login exists), **when** the user signs
    in, **then** Home shows `No balances on file yet.`,
    `No full month of transactions yet.` in both the income and spending block
    and the budget block, `No retirement plan saved yet.`, and
    `Nothing needs attention.`, with no `$0`, `NaN`, or `undefined` anywhere.
23. **Given** the demo database in a 390 px wide window, **then** the five
    blocks stack in one column and the page does not scroll sideways.
24. **Given** the demo database with requests to `cdn.jsdelivr.net` blocked,
    **when** the user signs in, **then** all five blocks show the same content
    as in criteria 15 to 19.
25. **Given** Home is open and the server is then stopped, **when** the user
    clicks the Home tab, **then** the blocks are replaced by
    `Could not load the overview.` and a Retry control, and no earlier figures
    stay on screen.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a
  fresh temporary database. Everything below goes through it; do not import
  from `backend.main` at module level. For the 401 in criterion 1, call
  `client.cookies.clear()` and repeat the request.
- `GET /api/home` does not exist yet and returns 404. Assert the status code
  first, so each test fails on an assertion.
- Compute `C` and `L` from `datetime.date.today()`. Month arithmetic must
  cross year ends (the month before `2027-01` is `2026-12`).
- Create an account: `client.post("/api/accounts", json={"name": "Checking",
  "type": "checking"})` returns 200 and a body with `id`. Types used here:
  `checking`, `savings`, `credit`, `investment`, `loan`, `retirement`, and
  `real_estate`.
- Save a balance: `client.post("/api/networth", json={"month": "2026-01",
  "account_id": id, "balance": 53000})`. Debts are saved as positive numbers.
- Add a transaction: `client.post("/api/transactions", json={"account_id": id,
  "date": "2026-03-04", "description": "FRESH MARKET", "amount": 300,
  "category": "Groceries"})`. Leave `category` out for a transaction with no
  category. A category is free text and need not be in the category list.
  Checking and savings record money in as positive; credit cards record
  charges as positive.
- A fresh database has the categories Income (income-flagged), Groceries,
  Dining, Utilities, Rent/Mortgage, Transportation, Insurance, Entertainment,
  Healthcare, Subscriptions, Shopping, Travel, Transfer, Fees/Interest, and
  Uncategorized. `GET /api/categories` lists them with `id`. Add one with
  `client.post("/api/categories", json={"name": "...", "is_income": true})`,
  or `false` for a spending category.
- Save a budget: `client.post("/api/budgets", json={"category_id": id,
  "month": "2026-03", "amount": 350})`.
- For criterion 13, fill the test database with
  `from scripts.seed_demo_db import seed` and `seed(client)`, imported inside
  the test function.

**Balances household** (criteria 2 and 3): Checking (`checking`), Brokerage
(`investment`), Card (`credit`), and Car Loan (`loan`), with these balances:

| Month | Checking | Brokerage | Card | Car Loan |
|---|---|---|---|---|
| 2024-11 | 4,000 | | | |
| 2025-12 | 10,000 | 50,000 | 2,000 | 20,000 |
| 2026-01 | | 53,000 | 1,500 | |

`NW(2026-01)` is 10,000 + 53,000 − 1,500 − 20,000 = 41,500, `NW(2025-12)` is
38,000, and `NW(2025-01)` is the 4,000 carried from 2024-11.

**March household** (criteria 4, 5, 7, 8, 9, and 12): Checking (`checking`),
Savings (`savings`), Card (`credit`), and Rental House (`real_estate`), no
balances, and three added categories: `Medical Claim Reimbursement` and
`Rental Income`, both income-flagged, and `Rental Property Expenses`, which is
not. Transactions:

| Account | Date | Description | Amount | Category | Counts as |
|---|---|---|---|---|---|
| Checking | 2026-03-01 | ACME PAYROLL | 5000 | Income | income 5,000 |
| Savings | 2026-03-28 | INTEREST PAID | 12.50 | Income | income 12.50 |
| Checking | 2026-03-02 | RENT FROM TENANT | 1800 | Rental Income | income 1,800 |
| Rental House | 2026-03-02 | Rent - March | 1800 | Rental Income | nothing: not a checking or savings account |
| Rental House | 2026-03-09 | Property tax Q1 | -600 | (none) | nothing: not a checking or credit account; not counted as uncategorized |
| Checking | 2026-03-03 | MORTGAGE CO | -2000 | Rent/Mortgage | spending 2,000 |
| Card | 2026-03-04 | FRESH MARKET | 300 | Groceries | spending 300 |
| Checking | 2026-03-06 | DEBIT FRESH MARKET | -100 | Groceries | spending 100 |
| Card | 2026-03-10 | FRESH MARKET REFUND | -25.50 | Groceries | spending −25.50 |
| Card | 2026-03-11 | UNKNOWN MERCHANT | 19.99 | Uncategorized | spending 19.99; uncategorized |
| Checking | 2026-03-12 | TRANSFER TO SAVINGS | -500 | Transfer | nothing |
| Savings | 2026-03-12 | TRANSFER FROM CHECKING | 500 | Transfer | nothing |
| Checking | 2026-03-15 | ZELLE PAYMENT TO JORDAN | -80 | Transfer | spending 80 |
| Checking | 2026-03-18 | CLINIC | -200 | Healthcare | spending 200 |
| Checking | 2026-03-20 | PAYMENT TO CARD ENDING 1234 | -900 | Transfer | nothing |
| Card | 2026-03-20 | PAYMENT THANK YOU | -900 | Transfer | nothing |
| Checking | 2026-03-22 | MYSTERY DEPOSIT | 75 | (none) | nothing; uncategorized |
| Checking | 2026-03-25 | HEALTH PLAN CLAIM | 150 | Medical Claim Reimbursement | spending −150, against Healthcare |
| Checking | 2026-03-26 | HARDWARE STORE | -40 | (none) | spending 40; uncategorized |
| Checking | 2026-03-27 | PLUMBER FOR RENTAL | -300 | Rental Property Expenses | spending 300 |
| Checking | 2026-02-01 | ACME PAYROLL | 4800 | Income | income 4,800 |
| Checking | 2026-02-02 | RENT FROM TENANT | 1800 | Rental Income | income 1,800 |
| Checking | 2026-02-03 | MORTGAGE CO | -2000 | Rent/Mortgage | spending 2,000 |
| Card | 2026-02-05 | FRESH MARKET | 410.25 | Groceries | spending 410.25 |
| Checking | 2026-02-09 | CORNER SHOP | -15 | (none) | spending 15 |
| Checking | 2026-02-20 | ROOF REPAIR FOR RENTAL | -450 | Rental Property Expenses | spending 450 |

March spending by category is Rent/Mortgage 2,000.00, Groceries 374.50,
Rental Property Expenses 300.00, Transfer 80.00, Uncategorized 59.99, and
Healthcare 50.00, which total 2,864.49. February's total is 2,875.25.

Budgets for criterion 8: for 2026-03, Groceries 350, Healthcare 50,
Rent/Mortgage 2500, Dining 100, Rental Property Expenses 250, Utilities 0,
and Income 4000; for 2026-02,
Groceries 999. The last three are not budgets for March: a zero amount, an
income category, and another month.

**Plan household** (criterion 10): one account, `{"name": "Shaka 401(k)",
"type": "retirement", "owner": "Shaka", "tax_treatment": "pretax"}`, with a
balance of 1,500,000 for 2026-01, and this plan, where `Y` is
`datetime.utcnow().year`. `POST /api/retirement` returns the same body as
`GET /api/retirement`. Drop `retirement_spending_monthly` for the plan without
a spending goal.

```python
client.post(
    "/api/retirement",
    json={
        "annual_return_pct": 6.0,
        "inflation_pct": 2.5,
        "return_volatility_pct": 14.0,
        "retirement_spending_monthly": 6000,
        "people": [{"name": "Shaka", "birth_year": Y - 55, "retirement_age": 60}],
    },
)
```

## API and data changes

### `GET /api/home`

New. Takes one optional query parameter, `month` (`YYYY-MM`, month 01 to 12;
anything else is a 422), and needs a session like every `/api/` path. Money is
in dollars rounded to cents, and sums are rounded after adding. The response
for the demo data seeded in December 2026:

```json
{
  "month": "2026-11",
  "net_worth": {"as_of_month": "2026-11", "total": 2477450.0,
                "change_1m": 6150.0, "change_12m": 73800.0},
  "cash_flow": {"income": 12400.0, "spending": 3478.16,
                "previous": {"month": "2026-10", "income": 12400.0, "spending": 3570.61}},
  "budget": {"budgeted": 3650.0, "spent": 3462.17, "over_count": 1,
             "categories": [{"category": "Groceries", "budget": 600.0,
                             "spent": 613.56, "over": true}]},
  "retirement": {"success_pct": 53.6, "runs": 1000, "plan_end_year": 2074},
  "attention": [{"kind": "accounts_without_balance", "count": 1, "month": null}]
}
```

(`categories` is cut to its first item here.)

**`month`** is the report month `M`, or `null` when no parameter is given and
no checking, savings, or credit account has a transaction dated `L` or
earlier. `cash_flow` and `budget` are `null` exactly when `month` is.

**`net_worth`** is `null` when no balance is on file. Otherwise:

- `as_of_month` is the latest month that has any balance.
- `total` is `NW(as_of_month)`. It must equal `totals.net_worth` from
  `GET /api/networth` for any data, including debts saved as negative numbers,
  so the two share one way of signing a balance (#31 changes it for both).
- `change_1m` is `total` minus `NW` of the month before `as_of_month`, and
  `change_12m` is `total` minus `NW` of the month 12 before it. Each is `null`
  when no account has a balance dated that early.

**`cash_flow`** describes `M`:

- `spending` follows the rules `GET /api/spending/baseline` already applies to
  each month in its window, with one difference: Home counts the rental
  property's costs and the baseline does not. Move the rules into one
  function that both endpoints call, with that difference as its only
  switch. A transaction dated in `M` on a checking or credit account takes
  the first rule that fits:

  | # | Transaction | Effect on spending |
  |---|---|---|
  | 1 | Its category is a reimbursement category (today only `Medical Claim Reimbursement`, which pays back `Healthcare`) | Lowers the paid-back category by the amount received |
  | 2 | Its category is income-flagged | None |
  | 3 | A deposit to checking (amount above zero) | None |
  | 4 | A card payment: the description contains `payment thank you`, `autopay`, `automatic payment`, `card ending`, or `payment to metro card` | None |
  | 5 | Its category is `Transfer`, unless the description contains `payment to `, `zelle`, `apple cash sent`, `cash app`, or `venmo` | None |
  | 6 | Anything else | Adds to its category: the amount with its sign flipped on checking, and as it is on a card, so a card refund lowers spending. No category counts as `Uncategorized` |

  Descriptions match without regard to case. Transactions on savings,
  investment, loan, real estate, and other accounts are never spending.
- The rental property's costs are the transactions in the
  `Rental Property Expenses` category. On Home they are spending like any
  other category, under rules 3 to 6. `GET /api/spending/baseline` keeps
  leaving that category out, because it feeds the Retirement tab's spending
  goal and its response does not change. For a month with rental costs,
  Home's `spending` is therefore higher than the baseline's `total` for that
  month by those costs, and equal to it otherwise.
- `income` is the sum of `amount` over transactions dated in `M` on checking
  and savings accounts whose category is income-flagged and is not a
  reimbursement category.
- Rent received is income like any other: it counts when it lands in checking
  or savings under an income-flagged category. Entries logged on the Rental
  tab sit on the real estate account and count toward neither total, whether
  they are rent or costs. The Rental tab is the property's own record, and
  money that also passed through a bank account would otherwise count twice.
  Those entries also never set the default report month or count as
  uncategorized.
- `previous` holds the same two totals for the month before `M`, or is `null`
  when that month has no transaction on a checking, savings, or credit account.

**`budget`** describes `M`. A budget counts when its amount is above zero and
its category is not income-flagged, as on the Budget tab. For each one,
`spent` is that category's spending under the rules above (0.0 when it has
none), so a budget for `Rental Property Expenses` counts like any other, and
`over` is true when `spent`, rounded to cents, is greater than
`budget`. `categories` is ordered by `spent / budget`, largest first, then by
name. `budgeted` and `spent` are the sums over `categories`, and `over_count`
counts the ones that are over.

**`retirement`** is `null` when `GET /api/retirement` would return `null`.
Otherwise `success_pct` and `runs` are that endpoint's `monte_carlo` values
(`null` when the plan has no spending goal) and `plan_end_year` is its
`summary.plan_end_year`. Use the existing plan code with the saved inputs and
run the simulation once: Home does not need the comparison runs
`GET /api/retirement` adds.

**`attention`** lists the items below whose count is above zero, in this order:

| `kind` | `count` | `month` |
|---|---|---|
| `accounts_without_balance` | Accounts with no balance at all (what `GET /api/accounts/missing-snapshot` lists) | `null` |
| `stale_balances` | Accounts that have a balance, but none dated `R` or later, where `R` is the later of `net_worth.as_of_month` and `L` (`L` when no balance is on file) | `R` |
| `uncategorized_transactions` | Transactions dated in `M` on checking, savings, and credit accounts whose category is missing, empty, or `Uncategorized`; none when `month` is `null` | `M` |

### Demo seed

`scripts/seed_demo_db.py` gains two things, both through the API the script
already uses. Everything else in the demo data stays as it is, and
`seed(client)` keeps that signature.

- Balances for one more month, the 13th before the seed date's month, for the
  seven accounts that have balances, using the existing growth formula one
  step earlier: Alex 401(k) 636,800, Sam Roth IRA 208,950, Joint Brokerage
  378,100, and the other four at their starting amounts. No transactions are
  added for that month. This gives the demo a 12-month change.
- Budgets for the newest seeded month: Groceries 600, Dining 200, Utilities
  300, Transportation 150, and Rent/Mortgage 2,400.

No database columns and no migration.

## UI changes

A new **Home** tab, first in the tab bar and selected after every sign-in
(today that is Spending). Opening the tab requests `GET /api/home` with no
parameters and redraws, as the other tabs reload on opening. Home has no
inputs and no charts.

Money on Home is whole dollars with thousands separators and the minus sign
before the dollar sign (`$2,477,450`, `-$1,200`). A change always carries its
sign (`+$6,150`, `-$1,200`). Months are written out (`November 2026`).

The five blocks, in this order, laid out so that all five fit a 1280 × 800
window and stack in one column on a narrow one:

1. **Net worth.** `total`, then `as of {as_of_month}`, then a line for each
   change that is not `null`: `{change_1m} in 1 month` and
   `{change_12m} in 12 months`, green when zero or more and red when negative.
   Link: `Open Net Worth`. When `net_worth` is `null`:
   `No balances on file yet.`
2. **Income and spending**, headed with `M`. Income and Spending each show
   their total and a comparison with the month before: `$N more than {Month}`,
   `$N less than {Month}`, or `same as {Month}` when the difference rounds to
   zero, where `{Month}` is the earlier month's name without the year. Color
   follows what is good for the household: more income and less spending are
   green, less income and more spending are red, and `same as` is muted. When
   `previous` is `null`: `no {Month} transactions to compare`. Link:
   `Open Spending`, which sets the Spending tab's month picker to `M` before
   opening it. When `month` is `null`: `No full month of transactions yet.`
3. **Budget**, headed with `M`. `{spent} of {budgeted} budgeted`, the
   percentage `spent / budgeted` rounded to a whole number, and a progress bar
   filled to that percentage (full and red above 100). Then
   `{over_count} of {n} categories over budget` and one line per over-budget
   category, `{category}: {spent − budget} over`, in the order the API gives;
   or `All {n} categories within budget` when none is over. With no
   categories: `No budgets set for {M}.` Link: `Open Budget`, which sets the
   Budget tab's month picker to `M`. When `month` is `null`:
   `No full month of transactions yet.`
4. **Chance of success.** `success_pct` rounded to a whole percent, colored as
   on the Retirement tab (green from 85, amber from 70, red below), and
   `of {runs} simulated markets last through {plan_end_year}`. With no
   spending goal: `Set a spending goal on the Retirement tab to see this.`
   With no plan: `No retirement plan saved yet.` Link: `Open Retirement`.
5. **Needs attention.** One line per item, each a link:

   | `kind` | Text (singular / plural) | Opens |
   |---|---|---|
   | `accounts_without_balance` | `1 account has no balance on file` / `N accounts have no balance on file` | Net Worth |
   | `stale_balances` | `1 balance is older than {month}` / `N balances are older than {month}` | Net Worth |
   | `uncategorized_transactions` | `1 transaction in {month} has no category` / `N transactions in {month} have no category` | Spending, with its month picker set to `month` |

   With no items: `Nothing needs attention.`

While the request is in flight each block shows `Loading…`. If it fails, the
blocks are replaced by `Could not load the overview.` and a Retry control that
requests again; figures from an earlier load do not stay on screen. A 401
returns to the login screen, as everywhere else.

## Risks for the reviewer

- **Carried-forward balances.** `NW(m)` uses each account's latest balance at
  or before `m`. Summing only the balances saved in `m`, as
  `net_worth_by_month` in `GET /api/networth` does, makes the change jump
  whenever one account is updated before the others. The balances household
  separates the two: 3,500 against 13,500.
- **Debt signs.** The demo saves its debts as negative numbers, and
  `GET /api/networth` then adds them (#31). Home must not carry its own sign
  rule: whatever #31 does to the Net Worth tab has to reach Home's total and
  both changes without another edit. The demo's changes do not depend on the
  sign, because its debts never move. The owner merges #31 before this
  reaches Verify, so the verifier sees the corrected total.
- **One set of spending rules.** A second copy of the baseline's rules will
  drift. The two endpoints must differ in the rental category and nothing
  else. Criterion 13 compares them, but only on the demo data, which has no
  rental costs, reimbursements, refunds, or payments to people.
- **The baseline must not move.** Counting `Rental Property Expenses` on Home
  must not leak into `GET /api/spending/baseline`, which sets the Retirement
  tab's spending goal. `tests/test_spending_baseline.py` leaves a 1,320 rental
  cost out and must pass unchanged. The reverse mistake is taking the month
  before `M` from the baseline: February in the March household would read
  2,425.25, not 2,875.25.
- **Signs and the Budget tab.** Checking records a purchase as negative and a
  card records it as positive, so a category bought both ways must add up,
  not cancel. `GET /api/spending/summary` now reports that per category as
  `spent` (#38), and the Budget tab shows it. Home's budget block must not
  read `spent`: it follows other rules for reimbursements, deposits,
  transfers, and other accounts, and would give 200.00 for Healthcare in the
  March household where Home's rules give 50.00.
- **The rental property.** Rent counts as income and `Rental Property Expenses`
  counts as spending, but only on bank accounts: income on checking and
  savings, spending on checking and cards. Entries on the real estate account
  must count toward neither, or money that is also logged on the Rental tab
  counts twice. Counting them would report March income of 8,612.50, not
  6,812.50, and spending of 3,464.49, not 2,864.49. The demo household has no
  rental property, so criteria 4, 5, and 8 cover these rules and the
  verifier's page checks do not.
- **Months and dates.** `L` comes from the server's local date, as the
  spending baseline and the seed script do; the plan's year comes from UTC.
  Month arithmetic must cross year ends in both directions. Transaction dates
  are ISO strings, so a month is a string prefix, not a date range in local
  time.
- **A month in progress.** A transaction dated in `C` must never set the
  default report month, or a card statement that closes on the 5th would make
  Home compare five days with a full month.
- **Cents.** Decide `over` on amounts rounded to cents, so a budget spent
  exactly (the demo's mortgage, 2,400.00 of 2,400) is not over by a float
  error. Add before rounding.
- **Chance of success.** The number must be identical to the Retirement tab's
  for the same data: same code, same inputs, same fixed seed. On the demo
  data one simulation takes about 0.6 seconds on this Mac, and
  `GET /api/retirement` runs it twice or three times. Home is loaded at every
  sign-in, so it should run it once.
- **Names in HTML.** Category names are typed by the household and go into the
  budget block. Escape them, as `escapeHtml` already does elsewhere.
- **Sign-in path.** Home must be the selected tab after a first sign-in, after
  an idle sign-out, and after a session expires, and the tab highlight must
  match the page shown.
- **Seed.** The new balances and budgets must not change the order of the
  seed's random draws, or the transaction amounts in criterion 13 move. The
  script must keep refusing to write over an existing file, and
  `tests/acceptance/test_001_rsu_markers.py` must still pass.
- **Live data.** There is no migration and Home only reads. On the family's
  data the first load will show whatever the rules make of real categories:
  an account that has never had a balance (an RSU plan, a term policy) stays
  in the attention list, and an account first tracked within the last year
  adds its whole balance to the 12-month change.
- **Spec 012.** Its criteria count six tab buttons and a 69 px header at
  1280 × 800. Seven tabs must still fit one row there, and the second of the
  two specs to merge has to update the other's count.

## Decisions by the owner

The owner answered this spec's five open questions
[on PR #33](https://github.com/shakahinds/hinds-finance-dashboard/pull/33#issuecomment-7902031387),
and a sixth that the answer to the third raised. The sections above reflect
the answers.

1. **Which month.** Home reports the last full month that has transactions
   against the month before it, not the month in progress. The budget block
   uses the same month.
2. **Net worth change.** Home shows the change over 1 month and over 12
   months, counting an account with no newer balance at its last known one.
3. **What counts as income.** Rent received counts as income, since mortgage
   payments count as spending. The definition is unchanged: income-flagged
   categories that land in checking or savings count, and reimbursements
   lower spending.
4. **Needs attention.** The three counts are enough until #18 and #22 ship.
5. **Defects next to this work.** #31 merges before this reaches Verify. The
   Budget tab defect was filed as #35 with the `no-spec` label, not as part
   of #9, and #38 has since fixed it.
6. **The rental property's costs.** They count as spending on Home, alongside
   the rent counting as income. The owner answered this
   [in a later comment](https://github.com/shakahinds/hinds-finance-dashboard/pull/33#issuecomment-7903047204).
   The Retirement tab's spending baseline was not part of the answer and
   keeps leaving them out.

## Planner's choices the owner can change

The owner's answers left three things open. The spec settles them as follows,
and none needs an answer before approval.

1. **Entries logged only on the Rental tab count toward neither total.** Home
   reads income from checking and savings and spending from checking and
   cards. Rent or a cost that is entered on the Rental tab and never passes
   through one of those accounts does not appear on Home. Counting the Rental
   tab too would count twice whatever is in both places, and agents may not
   read the family's data to see which case applies.
2. **The budget block treats the rental category like any other.** A budget
   for `Rental Property Expenses` appears in the block, and its spending
   counts toward the block's total.
3. **Home and the Retirement tab can show different spending for one month.**
   Home counts the rental property's costs and the Retirement tab's baseline
   does not, so the retirement spending goal it suggests stays free of them.
   Home's budget block can also differ from the Budget tab's Actual column
   for a category with reimbursements, deposits to a bank account, or
   transfers, because the two follow different rules for those.
