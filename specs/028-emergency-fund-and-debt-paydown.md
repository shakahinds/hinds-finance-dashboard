# 028: Emergency fund and debt paydown trackers

Issue: #28 · Status: Draft · Planner model: Gemini Neon (High)

## Goal

The Net Worth tab shows two goal-oriented trackers modeled on Empower: an
**Emergency Fund Tracker** that charts liquid cash (checking + savings, with
per-account exclude toggles) against 3-month and 6-month spending target bands
derived from the trailing 6-month counted spending average (with an optional
persisted manual spending override), and a **Debt Paydown Tracker** that charts
each tracked debt's balance history and projects its payoff date from observed
recent snapshot pace (defaulting to loans, with an optional toggle to include
credit cards, and optional per-debt APR % and target monthly payment overrides
for exact amortization).

## Non-goals

- No new top-level navigation tab; both trackers live in a dedicated
  **Emergency Fund & Debt Paydown** section on the existing **Net Worth** tab
  right below the Net Worth chart and Accounts card.
- No changes to `GET /api/networth`, `POST /api/networth`, `GET /api/home`,
  `GET /api/spending/baseline`, `GET /api/accounts`, or
  `DELETE /api/accounts/{account_id}`. Existing Net Worth, Home, and Spending
  Baseline behavior and totals remain untouched.
- No changes to `_REQUIRED_RESTORE_SCHEMA` in `backend/main.py` (backups taken
  before this feature still restore cleanly, and `init_db(seed_users=False)`
  creates the new tables empty on restore).
- No changes to `scripts/seed_demo_db.py` (existing acceptance tests assert
  exact balances from the demo household).
- No debt snowball / avalanche multi-debt payment optimizer, no refinance
  calculator, and no automatic interest-rate inference from transactions.
- No investment, brokerage, retirement, 529, real estate, or insurance accounts
  in the emergency cash pool (only `checking` and `savings` accounts).
- No modification to the Net Worth tab's date-range selector behavior: the
  Emergency Fund and Debt Paydown trackers always evaluate current balances,
  full snapshot history, and trailing 6 complete months of spending
  independently of the Net Worth historical range picker.

## Acceptance criteria

Terms used below:

- `C` is the calendar month of the server's local date (`date.today()`), as
  `YYYY-MM`. `L` is the month before `C` (`_shift_month(C, -1)`).
- `_cents(v)` rounds to two decimal places with `+ 0.0` so `-0.0` never
  appears.
- **Emergency cash accounts** are accounts with `type` in `{"checking",
  "savings"}`. Each may be individually excluded via persisted settings.
- **Trailing 6-month spending window** covers the 6 complete calendar months
  before `C`: `window_start = _shift_month(C, -6)` through
  `window_end = _shift_month(C, -1)` inclusive (`date >= "{window_start}-01"`
  and `date < "{C}-01"`). Spending uses `spending_by_month(conn, ...,
  count_rental_costs=False)`, excluding income, transfers, credit card
  payments, rental property expenses, and the incomplete current month `C`.
- **Debt display balance** normalizes every `loan` or `credit` snapshot via
  `_cents(abs(balance))` (amount owed, always `>= 0`), matching
  `GET /api/networth`.
- **Recent pace window** for a debt with `>= 2` snapshots: all snapshots with
  `month >= _shift_month(latest_month, -6)`, falling back to the 2 most recent
  snapshots (`history[-2:]`) if fewer than 2 snapshots fall inside that 6-month
  span. `observed_monthly_reduction = _cents((recent[0].balance -
  recent[-1].balance) / pace_months_span)`.
- **Maximum payoff horizon**: `1200` months (100 years). Any positive paydown
  pace or valid amortization requiring more than `1200` months reports
  `status: "over_100_years"` with `months_to_payoff: null` and
  `estimated_payoff_month: null`.

"API and data changes" has the exact request/response schemas and formulas.
"Test setup" has the fixtures and helpers for the test author.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an empty database (no accounts, transactions, or snapshots),
   **when** a signed-in client requests `GET /api/networth/trackers`, **then**
   it returns 200 with:
   - `emergency_fund` having `cash_balance: 0.0`, `auto_months_used: 0`,
     `auto_monthly_spending: null`, `manual_monthly_spending: null`,
     `effective_monthly_spending: null`, `spending_source: "none"`,
     `target_3m: null`, `target_6m: null`, `months_of_runway: null`,
     `gap_3m: null`, `gap_6m: null`, `status: "no_baseline"`, `accounts: []`,
     `history: []`;
   - `debt_paydown` having `include_credit_cards: false`, `total_debt: 0.0`,
     `credit_card_count: 0`, `debts: []`.
   **When** the session cookie is cleared, **then**
   `GET /api/networth/trackers`, `PATCH /api/networth/trackers/settings`, and
   `PUT /api/networth/trackers/debts/1` each return 401.
2. **Given** three cash accounts (`Main Checking` type `checking` with
   snapshots `M-3: 10000`, `M-1: 12000`; `HYSA` type `savings` with snapshot
   `M-2: 8000`; `Empty Savings` type `savings` with no snapshots) and one
   non-cash account (`Brokerage` type `investment` with snapshot `M-1: 50000`),
   **when** `GET /api/networth/trackers` is requested, **then**:
   - `emergency_fund.accounts` contains only the 3 checking/savings accounts
     ordered alphabetically (`Empty Savings`, `HYSA`, `Main Checking`), with
     `Empty Savings` marked `needs_snapshot: true`, `balance: null`,
     `month: null`, `excluded: false`, and `Brokerage` omitted;
   - `emergency_fund.cash_balance` is `20000.0`;
   - `emergency_fund.history` carries forward skipped snapshots with no cliff:
     `[{"month": M-3, "cash_balance": 10000.0}, {"month": M-2, "cash_balance": 18000.0}, {"month": M-1, "cash_balance": 20000.0}]`.
   **When** `PATCH /api/networth/trackers/settings` is sent with
   `{"excluded_cash_account_ids": [<HYSA id>]}`, **then** it returns 200 with
   `excluded_cash_account_ids == [<HYSA id>]`, and subsequent
   `GET /api/networth/trackers` reports `cash_balance == 12000.0`, `HYSA` with
   `excluded: true`, and `history == [{"month": M-3, "cash_balance": 10000.0}, {"month": M-1, "cash_balance": 12000.0}]`.
   **When** `PATCH /api/networth/trackers/settings` is sent with
   `{"excluded_cash_account_ids": []}`, **then** `cash_balance` returns to
   `20000.0`.
3. **Given** a `checking` account (latest balance `16000.0`) and a `credit`
   account with transactions:
   - counted spending totaling `$3,000` in `C-4`, `$4,000` in `C-3`, `$5,000`
     in `C-2`, and `$4,000` in `C-1` (checking negative outflows and credit
     positive charges; no spending in `C-6` or `C-5`);
   - in `C-1`: a `$6,000` `Income` deposit on checking, a `-$2,000` `Transfer`
     card payment on checking, a `-$2,000` `PAYMENT THANK YOU` (`Transfer`) on
     credit, and a `-$500` `Rental Property Expenses` outflow on checking;
   - in current incomplete month `C`: a `-$10,000` `Shopping` purchase on
     checking;
   - in `C-7` (older than the 6-month window): a `-$9,000` `Shopping` purchase
     on checking;
   **when** `GET /api/networth/trackers` is requested, **then**
   `emergency_fund` returns `window_start == C-6`, `window_end == C-1`,
   `auto_months_used == 4`, `auto_monthly_spending == 4000.0`,
   `manual_monthly_spending == null`, `effective_monthly_spending == 4000.0`,
   `spending_source == "auto"`, `target_3m == 12000.0`,
   `target_6m == 24000.0`, `months_of_runway == 4.0`, `gap_3m == 4000.0`,
   `gap_6m == -8000.0`, and `status == "on_track"`.
4. **Given** a household with `cash_balance == 18000.0` and
   `auto_monthly_spending == 4000.0` (`status == "on_track"`,
   `months_of_runway == 4.5`), **when**:
   - `PATCH /api/networth/trackers/settings` sets
     `{"monthly_spending_override": 2500}`, **then**
     `GET /api/networth/trackers` returns `spending_source == "manual"`,
     `manual_monthly_spending == 2500.0`, `auto_monthly_spending == 4000.0`,
     `effective_monthly_spending == 2500.0`, `target_3m == 7500.0`,
     `target_6m == 15000.0`, `months_of_runway == 7.2`, `gap_3m == 10500.0`,
     `gap_6m == 3000.0`, and `status == "funded"`;
   - `PATCH /api/networth/trackers/settings` sets
     `{"monthly_spending_override": 7000}`, **then**
     `GET /api/networth/trackers` returns `target_3m == 21000.0`,
     `target_6m == 42000.0`, `months_of_runway == 2.6`, `gap_3m == -3000.0`,
     `gap_6m == -24000.0`, and `status == "under_target"`;
   - `PATCH /api/networth/trackers/settings` sends
     `{"monthly_spending_override": null}`, **then**
     `GET /api/networth/trackers` reverts to `spending_source == "auto"`,
     `manual_monthly_spending == null`, `effective_monthly_spending == 4000.0`,
     `months_of_runway == 4.5`, and `status == "on_track"`.
5. **Given** one loan account (`Auto Loan`, type `loan`, balance `15000`) and
   one credit card account (`Rewards Card`, type `credit`, balance `2500`),
   **when**:
   - `GET /api/networth/trackers` is requested by default, **then**
     `debt_paydown` has `include_credit_cards == false`,
     `credit_card_count == 1`, `total_debt == 15000.0`, and `debts` contains
     only `Auto Loan`;
   - `GET /api/networth/trackers?include_credit_cards=true` is requested,
     **then** `debt_paydown` has `include_credit_cards == true`,
     `total_debt == 17500.0`, and `debts` contains both `Auto Loan` and
     `Rewards Card`, while a subsequent default `GET /api/networth/trackers`
     still returns `include_credit_cards == false`;
   - `PATCH /api/networth/trackers/settings` sets
     `{"include_credit_cards": true}`, **then** subsequent default
     `GET /api/networth/trackers` returns `include_credit_cards == true`,
     `total_debt == 17500.0`, and both debts, while
     `GET /api/networth/trackers?include_credit_cards=false` returns only
     `Auto Loan` for that request.
6. **Given** two declining loan accounts:
   - `Car Loan` with snapshots `2025-07: -20000`, `2025-10: -20000`,
     `2025-11: 19500`, `2025-12: -19000`, `2026-01: 18500`, `2026-02: -18000`,
     `2026-03: 17500`, `2026-04: 17000` (mixed signs, flat prior period before
     the trailing 6-month window);
   - `Skipped Loan` with only 2 widely spaced snapshots `2025-04: 12000` and
     `2026-04: 9000` (12 months apart, testing the 2-snapshot fallback);
   **when** `GET /api/networth/trackers` is requested, **then**:
   - `Car Loan` has all `history` balances positive (`20000.0` down to
     `17000.0`), `current_balance == 17000.0`, `latest_month == "2026-04"`,
     `pace_months_span == 6`, `observed_monthly_reduction == 500.0`,
     `projection_mode == "pace"`, `status == "paydown"`,
     `months_to_payoff == 34`, `estimated_payoff_month == "2029-02"`,
     `estimated_total_interest == null`;
   - `Skipped Loan` has `current_balance == 9000.0`, `pace_months_span == 12`,
     `observed_monthly_reduction == 250.0`, `projection_mode == "pace"`,
     `status == "paydown"`, `months_to_payoff == 36`, and
     `estimated_payoff_month == "2029-04"`.
7. **Given** six loan accounts covering non-declining and edge states:
   - `Flat Loan`: `2026-02: 10000`, `2026-04: 10000`;
   - `Growing Loan`: `2026-02: 10000`, `2026-04: 10600`;
   - `New Loan`: `2026-04: 8000` (single snapshot);
   - `Unfunded Loan`: no snapshots;
   - `Paid Off Loan`: `2026-03: 500`, `2026-04: 0`;
   - `Tiny Pace Loan`: `2026-03: 500000`, `2026-04: 499999` (`$1/mo` pace,
     exceeding 1,200 months);
   **when** `GET /api/networth/trackers` is requested, **then**:
   - `Flat Loan` has `observed_monthly_reduction == 0.0`,
     `status == "flat_or_growing"`, `months_to_payoff == null`,
     `estimated_payoff_month == null`;
   - `Growing Loan` has `observed_monthly_reduction == -300.0`,
     `status == "flat_or_growing"`, `months_to_payoff == null`,
     `estimated_payoff_month == null`;
   - `New Loan` has `observed_monthly_reduction == null`,
     `pace_months_span == null`, `status == "insufficient_data"`,
     `months_to_payoff == null`, `estimated_payoff_month == null`;
   - `Unfunded Loan` has `needs_snapshot == true`, `current_balance == null`,
     `latest_month == null`, `history == []`, `status == "insufficient_data"`,
     and appears after funded debts;
   - `Paid Off Loan` has `current_balance == 0.0`, `status == "paid_off"`,
     `months_to_payoff == 0`, `estimated_payoff_month == "2026-04"`;
   - `Tiny Pace Loan` has `observed_monthly_reduction == 1.0`,
     `status == "over_100_years"`, `months_to_payoff == null`,
     `estimated_payoff_month == null`.
8. **Given** a loan account (`Personal Loan`) with a single snapshot
   `2026-04: 10000.0`, **when**:
   - `PUT /api/networth/trackers/debts/{id}` saves
     `{"apr_pct": 6.0, "monthly_payment": 500.0}`, **then**
     `GET /api/networth/trackers` returns `projection_mode == "amortization"`,
     `override == {"apr_pct": 6.0, "monthly_payment": 500.0}`,
     `status == "paydown"`, `months_to_payoff == 22`,
     `estimated_payoff_month == "2028-02"`,
     `estimated_total_interest == 562.51`, and `min_monthly_interest == 50.0`
     (working even with only 1 snapshot);
   - `PUT /api/networth/trackers/debts/{id}` updates to
     `{"apr_pct": 0.0, "monthly_payment": 500.0}`, **then**
     `GET /api/networth/trackers` returns `status == "paydown"`,
     `months_to_payoff == 20`, `estimated_payoff_month == "2027-12"`,
     `estimated_total_interest == 0.0`, and `min_monthly_interest == 0.0`;
   - `PUT /api/networth/trackers/debts/{id}` updates to
     `{"apr_pct": 6.0, "monthly_payment": 50.0}` (payment equals first month's
     interest, never amortizing), **then** `GET /api/networth/trackers` returns
     `status == "payment_too_low"`, `months_to_payoff == null`,
     `estimated_payoff_month == null`, `estimated_total_interest == null`, and
     `min_monthly_interest == 50.0`;
   - `PUT /api/networth/trackers/debts/{id}` clears with
     `{"apr_pct": null, "monthly_payment": null}`, **then**
     `GET /api/networth/trackers` reverts to `projection_mode == "pace"`,
     `override == {"apr_pct": null, "monthly_payment": null}`,
     `status == "insufficient_data"`, `estimated_total_interest == null`, and
     `min_monthly_interest == null`.
9. **Given** invalid inputs on settings and debt override endpoints:
   - `PATCH /api/networth/trackers/settings` returns 422 for
     `{"monthly_spending_override": 0}`, `{"monthly_spending_override": -250}`,
     `{"include_credit_cards": null}`, or `excluded_cash_account_ids`
     containing a `loan` or `investment` account ID; and 404 for
     `excluded_cash_account_ids` containing a non-existent account ID;
   - `PUT /api/networth/trackers/debts/{account_id}` returns 404 for a
     non-existent account ID, and 422 for a `checking` account ID, for
     providing only one of `apr_pct` or `monthly_payment` (`{"apr_pct": 5.0}`
     or `{"monthly_payment": 400.0}`), for `apr_pct < 0` or `apr_pct > 100`, or
     for `monthly_payment <= 0`.
10. **Given** a database populated by `scripts/seed_demo_db.py`, **when**
    `GET /api/networth/trackers` is requested, **then**:
    - `emergency_fund` has `cash_balance == 18000.0`, `auto_months_used == 6`,
      `auto_monthly_spending == 3488.21`, `manual_monthly_spending == null`,
      `effective_monthly_spending == 3488.21`, `spending_source == "auto"`,
      `target_3m == 10464.63`, `target_6m == 20929.26`,
      `months_of_runway == 5.2`, `gap_3m == 7535.37`, `gap_6m == -2929.26`,
      `status == "on_track"`, 1 account (`Demo Checking`), and 13 entries in
      `history`;
    - `debt_paydown` has `include_credit_cards == false`,
      `total_debt == 310000.0`, `credit_card_count == 1`, and 1 debt
      (`Mortgage`) with `current_balance == 310000.0`,
      `observed_monthly_reduction == 0.0`, `pace_months_span == 6`,
      `status == "flat_or_growing"`, `months_to_payoff == null`,
      `estimated_payoff_month == null`, and 13 entries in `history`.
    **When** `PUT /api/networth/trackers/debts/{mortgage_id}` sets
    `{"apr_pct": 6.0, "monthly_payment": 2400.0}`, **then**
    `GET /api/networth/trackers` reports `Mortgage` with
    `projection_mode == "amortization"`, `status == "paydown"`,
    `months_to_payoff == 209`, `estimated_payoff_month == _shift_month(L, 209)`,
    `estimated_total_interest == 189479.24`, and
    `min_monthly_interest == 1550.0`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on
port 8128, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a
criterion says otherwise.

11. **Given** the demo database, **when** the user opens the **Net Worth** tab,
    **then** no new top-level navigation tab is added, and a dedicated
    **Emergency Fund & Debt Paydown** section appears directly below the Net
    Worth chart and Accounts card (and above Insurance / Update Account
    Balance). Its **Emergency Fund** card displays Emergency Cash `$18,000.00`,
    Runway `5.2 months`, Baseline Monthly Spending `$3,488.21` (trailing
    6-month average), 3-Month Target `$10,464.63` (`+$7,535.37` surplus in
    green), 6-Month Target `$20,929.26` (`-$2,929.26` gap in red/amber), a
    cash-balance history chart with horizontal 3-month and 6-month target
    lines, and the cash account toggle list showing `Demo Checking`
    (`$18,000.00`) checked/included.
12. **When** the user saves a manual monthly spending override of `$2,500` in
    the Emergency Fund card, **then** the card immediately updates to Baseline
    `$2,500.00` (marked as manual override), Runway `7.2 months`, 3-Month
    Target `$7,500.00` (`+$10,500.00`), 6-Month Target `$15,000.00`
    (`+$3,000.00`), and redrawn target lines on the chart, and the override
    persists after reloading the page. **When** the user clears the manual
    override, **then** the card reverts to `$3,488.21` (`5.2 months`). **When**
    the user unchecks `Demo Checking` to exclude it from emergency cash,
    **then** Emergency Cash updates to `$0.00` (`0.0 months`) and persists
    across page reload; re-checking restores `$18,000.00` (`5.2 months`).
13. **Given** the demo database on the Net Worth tab, **then** the **Debt
    Paydown** card has `"Include credit cards"` unchecked by default, displays
    `Mortgage` (`$310,000.00`) with its balance history chart and the label
    `"Flat / growing — no payoff date at current pace"`, and omits
    `Demo Credit Card`. **When** the user checks `"Include credit cards"`,
    **then** `Demo Credit Card` (`$1,800.00`) appears with its own balance
    history chart and `"Flat / growing — no payoff date at current pace"`, and
    the toggle state persists across page reload. Unchecking `"Include credit
    cards"` hides `Demo Credit Card` again.
14. **When** the user creates a new loan account (`Auto Loan`, type `loan`) and
    saves three monthly balances `L-2: $16,000`, `L-1: $15,500`, and
    `L: $15,000`, **then** the Debt Paydown section immediately shows
    `Auto Loan` (`$15,000.00`) with a declining balance history chart, observed
    pace `-$500.00/mo`, and estimated payoff in `30 months` (`_shift_month(L,
    30)` formatted as `Mon YYYY`).
15. **When** the user opens `Mortgage`'s APR & payment override controls and
    saves `APR: 6` and `Monthly Payment: 2400`, **then** `Mortgage` switches to
    Amortization mode showing `209 months` (with the projected `Mon YYYY`
    payoff date) and estimated interest `$189,479.24`, persisting across page
    reload. **When** the user updates `Monthly Payment` to `1500` (below
    `$1,550.00` monthly interest), **then** `Mortgage` displays an inline
    warning that the payment does not cover monthly interest (`> $1,550.00/mo`)
    with no payoff date. **When** the user clears the override, **then**
    `Mortgage` reverts to `"Flat / growing — no payoff date at current pace"`.
16. **Given** a server started on a fresh empty database (with
    `FINANCE_PIN_SHAKA=demo`), **when** the user opens the Net Worth tab,
    **then** the Emergency Fund card displays `$0.00` cash with a clean
    no-spending-baseline empty state and the Debt Paydown card displays a clean
    empty state (`No debt accounts tracked`), with no `NaN`, `undefined`, or
    console errors.
17. **Given** the demo database in a 390 px wide viewport, **when** the user
    views the Net Worth tab, **then** the Emergency Fund & Debt Paydown cards,
    charts, target summary stats, account checkboxes, and per-debt override
    controls render cleanly without horizontal page overflow.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a
  fresh temporary database. Everything goes through `client`; do not import
  from `backend.main` at module level. For the 401 check in criterion 1, call
  `client.cookies.clear()` and test all three endpoints.
- Compute `C`, `L`, and relative months (`C-7`, `C-6`, …, `C-1`, `M-3`, `M-2`,
  `M-1`) from `datetime.date.today()` using integer month arithmetic
  (`year * 12 + (month - 1) + delta`) so year boundaries work on any run date.
- Create an account: `client.post("/api/accounts", json={"name": "...",
  "type": "..."})` returns 200 with `id`. Valid types include `checking`,
  `savings`, `credit`, `investment`, `loan`.
- Save a balance snapshot: `client.post("/api/networth", json={"month":
  "2026-04", "account_id": id, "balance": 10000})` returns 200. Debts accept
  either positive or negative numbers.
- Save a transaction: `client.post("/api/transactions", json={"account_id": id,
  "date": "YYYY-MM-DD", "description": "...", "amount": -1000, "category":
  "Groceries"})` returns 200. Checking spending uses negative amounts; credit
  card charges use positive amounts; checking income uses positive amounts with
  category `"Income"`.
- For criterion 3's `Rental Property Expenses` transaction, create that
  category first if needed (`client.post("/api/categories", json={"name":
  "Rental Property Expenses", "is_income": False})`) before posting the
  transaction.
- For criterion 10, import `from scripts.seed_demo_db import seed` inside the
  test function and call `seed(client)`.

## API and data changes

### Database schema (`backend/database.py`)

Add three tables to `SCHEMA` using `CREATE TABLE IF NOT EXISTS` (no `ALTER
TABLE` and no changes to `_REQUIRED_RESTORE_SCHEMA`):

```sql
CREATE TABLE IF NOT EXISTS tracker_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    monthly_spending_override REAL DEFAULT NULL,
    include_credit_cards INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS emergency_fund_exclusions (
    account_id INTEGER PRIMARY KEY,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS debt_paydown_config (
    account_id INTEGER PRIMARY KEY,
    apr_pct REAL DEFAULT NULL,
    monthly_payment REAL DEFAULT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);
```

Because `init_db()` executes `SCHEMA` on every startup and `POST /api/restore`
calls `database.init_db(seed_users=False)`, both fresh and existing databases
(and restored older backups) get these tables automatically. `ON DELETE
CASCADE` ensures deleting an unused account via `DELETE /api/accounts/{id}`
removes its exclusion or debt config row cleanly.

### `GET /api/networth/trackers`

Requires an authenticated session (401 otherwise).

**Query parameters:**

- `include_credit_cards: Optional[bool] = Query(None)` — optional non-persisted
  override for this response only. When omitted, uses
  `bool(tracker_settings.include_credit_cards)` (default `False`).

**Emergency Fund computation:**

1. Load `tracker_settings` row (`id = 1`, if present) and
   `emergency_fund_exclusions` account IDs (filtered to accounts still having
   `type IN ('checking', 'savings')`).
2. Load all `accounts` with `type IN ('checking', 'savings')` ordered by
   `name ASC`, and all `net_worth_snapshots` for those accounts ordered by
   `n.month ASC, a.name ASC`.
3. For each cash account, determine its latest snapshot (`balance =
   _cents(snap["balance"])` if present else `None`, `month`, `needs_snapshot`,
   `excluded = account_id in excluded_ids`).
4. `cash_balance = _cents(sum(a["balance"] for a in cash_accounts if not
   a["excluded"] and a["balance"] is not None))`.
5. **Cash history (`history`)**:
   - Filter snapshots to included cash accounts (`account_id not in
     excluded_ids`), preserving `ORDER BY n.month ASC, a.name ASC`.
   - For each sorted distinct snapshot month `m` in that filtered set, carry
     forward each included account's latest snapshot with `snap["month"] <= m`
     and append `{"month": m, "cash_balance": _cents(sum(s["balance"] for s in
     running_latest.values()))}`.
   - If no included cash account has a snapshot, `history = []`.
6. **Trailing 6-month spending baseline**:
   - `today = date.today()`; `current_month = f"{today.year:04d}-{today.month:02d}"`.
   - `window_start = _shift_month(current_month, -6)`;
     `window_end = _shift_month(current_month, -1)`.
   - Call `by_month, _ = spending_by_month(conn, f"{window_start}-01",
     f"{current_month}-01", count_rental_costs=False)`.
   - `auto_months_used = len(by_month)`.
   - If `auto_months_used > 0`:
     `raw_avg = sum(sum(cats.values()) for cats in by_month.values()) / auto_months_used`.
     `auto_monthly_spending = _cents(raw_avg)` if `raw_avg > 0` else `None`.
   - Else: `auto_monthly_spending = None`.
7. **Effective baseline, targets, runway, gaps, status**:
   - `manual_monthly_spending = _cents(settings.monthly_spending_override)` if
     set else `None`.
   - If `manual_monthly_spending is not None`:
     `spending_source = "manual"`,
     `effective_monthly_spending = manual_monthly_spending`.
   - Else if `auto_monthly_spending is not None`:
     `spending_source = "auto"`,
     `effective_monthly_spending = auto_monthly_spending`.
   - Else:
     `spending_source = "none"`, `effective_monthly_spending = None`.
   - When `effective_monthly_spending is not None`:
     - `target_3m = _cents(effective_monthly_spending * 3)`
     - `target_6m = _cents(effective_monthly_spending * 6)`
     - `months_of_runway = round(max(0.0, cash_balance) / effective_monthly_spending, 1) + 0.0`
     - `gap_3m = _cents(cash_balance - target_3m)`
     - `gap_6m = _cents(cash_balance - target_6m)`
     - `status = "funded"` if `cash_balance >= target_6m` else (`"on_track"` if
       `cash_balance >= target_3m` else `"under_target"`).
   - When `effective_monthly_spending is None`:
     - `target_3m = target_6m = months_of_runway = gap_3m = gap_6m = None`,
       `status = "no_baseline"`.

**Debt Paydown computation:**

1. Determine `effective_include_cc = include_credit_cards if
   include_credit_cards is not None else persisted_include_credit_cards`.
2. Count all accounts with `type = 'credit'` as `credit_card_count`.
3. Select tracked debt accounts: `type = 'loan'` when `effective_include_cc` is
   false, or `type IN ('loan', 'credit')` when true. Load all rows from
   `debt_paydown_config` keyed by `account_id`, and all `net_worth_snapshots`
   for tracked debt accounts ordered by `month ASC`.
4. For each tracked debt account:
   - `history = [{"month": s["month"], "balance": _cents(abs(s["balance"]))}
     for s in account_snaps]`.
   - `needs_snapshot = len(history) == 0`;
     `current_balance = history[-1]["balance"] if history else None`;
     `latest_month = history[-1]["month"] if history else None`.
   - **Observed historical pace** (computed whenever `len(history) >= 2`, even
     if an amortization override is active):
     - `cutoff = _shift_month(latest_month, -6)`
     - `recent = [p for p in history if p["month"] >= cutoff]`
     - If `len(recent) < 2`: `recent = history[-2:]`
     - `pace_months_span = _month_index(recent[-1]["month"]) -
       _month_index(recent[0]["month"])` (where `_month_index("YYYY-MM") =
       year * 12 + (month - 1)`).
     - `raw_reduction = (recent[0]["balance"] - recent[-1]["balance"]) /
       pace_months_span`
     - `observed_monthly_reduction = _cents(raw_reduction)`
     - If `len(history) < 2`: `observed_monthly_reduction = None`,
       `pace_months_span = None`.
   - **Active projection** (`MAX_PAYOFF_MONTHS = 1200`):
     - `override = {"apr_pct": cfg_apr, "monthly_payment": cfg_pmt}` (both
       `None` if unconfigured).
     - `has_override = cfg_apr is not None and cfg_pmt is not None`.
     - `projection_mode = "amortization" if has_override else "pace"`.
     - If `needs_snapshot`:
       `status = "insufficient_data"`, `months_to_payoff = None`,
       `estimated_payoff_month = None`, `estimated_total_interest = None`,
       `min_monthly_interest = None`.
     - Else if `current_balance == 0.0`:
       `status = "paid_off"`, `months_to_payoff = 0`,
       `estimated_payoff_month = latest_month`,
       `estimated_total_interest = 0.0 if has_override else None`,
       `min_monthly_interest = 0.0 if has_override else None`.
     - Else if `has_override`:
       - `r = (cfg_apr / 100.0) / 12.0`
       - `min_monthly_interest = _cents(current_balance * r)`
       - If `r > 0 and cfg_pmt <= current_balance * r`:
         `status = "payment_too_low"`, `months_to_payoff = None`,
         `estimated_payoff_month = None`, `estimated_total_interest = None`.
       - Else simulate month-by-month up to `MAX_PAYOFF_MONTHS`:
         starting with `bal = current_balance`, `tot_interest = 0.0`,
         `months = 0`, each month compute `interest = bal * r`,
         `principal = cfg_pmt - interest`; if `principal >= bal - 1e-9`, add
         `interest` to `tot_interest`, set `bal = 0.0`, increment `months`,
         break; else add `interest` to `tot_interest`, subtract `principal`
         from `bal`, increment `months`.
         - If `bal > 1e-9` (exceeded 1,200 months):
           `status = "over_100_years"`, `months_to_payoff = None`,
           `estimated_payoff_month = None`, `estimated_total_interest = None`.
         - Else:
           `status = "paydown"`, `months_to_payoff = months`,
           `estimated_payoff_month = _shift_month(latest_month, months)`,
           `estimated_total_interest = _cents(tot_interest)`.
     - Else (pace mode, `current_balance > 0`):
       - `min_monthly_interest = None`, `estimated_total_interest = None`.
       - If `len(history) < 2`:
         `status = "insufficient_data"`, `months_to_payoff = None`,
         `estimated_payoff_month = None`.
       - Else if `raw_reduction <= 0` or `observed_monthly_reduction <= 0`:
         `status = "flat_or_growing"`, `months_to_payoff = None`,
         `estimated_payoff_month = None`.
       - Else:
         `months = max(1, int(math.ceil(current_balance / raw_reduction - 1e-9)))`
         - If `months > MAX_PAYOFF_MONTHS`:
           `status = "over_100_years"`, `months_to_payoff = None`,
           `estimated_payoff_month = None`.
         - Else:
           `status = "paydown"`, `months_to_payoff = months`,
           `estimated_payoff_month = _shift_month(latest_month, months)`.
5. Sort `debts` by `(needs_snapshot, -(current_balance or 0.0),
   account_name.lower())` (funded debts largest-first, unfunded debts last).
6. `total_debt = _cents(sum(d["current_balance"] for d in debts if
   d["current_balance"] is not None))`.

### `PATCH /api/networth/trackers/settings`

Requires an authenticated session (401 otherwise). Uses `exclude_unset=True` so
only fields present in the JSON body are modified.

**Request body:**

```json
{
  "monthly_spending_override": 2500.0,
  "excluded_cash_account_ids": [2],
  "include_credit_cards": true
}
```

- `monthly_spending_override`: optional `float | null`. When provided as a
  number, must be finite and `> 0` (422 otherwise); stored as `_cents(val)`.
  When provided as explicit `null`, clears the override.
- `excluded_cash_account_ids`: optional `list[int]`. When provided (must not be
  `null` — 422 if explicit `null`), deduplicated; every ID must exist in
  `accounts` (404 if missing) and have `type IN ('checking', 'savings')` (422
  otherwise). Replaces all rows in `emergency_fund_exclusions`.
- `include_credit_cards`: optional `bool`. When provided as explicit `null`,
  returns 422.

**Response (200 OK):**

```json
{
  "monthly_spending_override": 2500.0,
  "excluded_cash_account_ids": [2],
  "include_credit_cards": true
}
```

(`excluded_cash_account_ids` sorted ascending, filtered to accounts whose
current type is `checking` or `savings`.)

### `PUT /api/networth/trackers/debts/{account_id}`

Requires an authenticated session (401 otherwise).

- Validates `account_id` exists (404 if not) and has `type IN ('loan',
  'credit')` (422 if not).
- Request body: `{"apr_pct": Optional[float] = None, "monthly_payment":
  Optional[float] = None}`.
  - Both `null`: deletes any row for `account_id` in `debt_paydown_config` and
    returns `{"account_id": account_id, "apr_pct": null, "monthly_payment":
    null}`.
  - Exactly one `null`: returns 422.
  - Otherwise validates `apr_pct` is finite and `0 <= apr_pct <= 100`, and
    `monthly_payment` is finite and `> 0` (422 on violation), upserts
    `round(apr_pct, 4) + 0.0` and `_cents(monthly_payment)`, and returns
    `{"account_id": account_id, "apr_pct": ..., "monthly_payment": ...}`.

## UI changes

All UI changes live on the **Net Worth** tab (`#tab-networth`) in
`frontend/index.html`. No top-level tab is added and no existing Net Worth
element IDs or cards are removed.

**Placement in `#tab-networth`:**

1. Range Toolbar & Summary Stat Row (unchanged)
2. Net Worth Over Time chart card (unchanged)
3. Accounts card (`#nw-accounts-card`, unchanged)
4. **NEW: Emergency Fund & Debt Paydown section** (`#nw-trackers-section`):
   - **Section heading**: `Emergency Fund & Debt Paydown`
   - **Emergency Fund card** (`#nw-emergency-fund-card`):
     - Compact summary KPI grid:
       - **Emergency Cash**: `$18,000.00` (with status badge: `Funded (6+ mo)`
         in green, `On Track (3–6 mo)` in accent/blue, `Below 3-Mo Target` in
         amber/red, or `No Spending Baseline` in muted).
       - **Runway**: `5.2 months` (or `—` when no baseline).
       - **Baseline Monthly Spending**: `$3,488.21/mo` with subtle source label
         (`6-mo avg` or `Manual override`).
       - **3-Month Target**: `$10,464.63` with signed gap/surplus line beneath
         (`+$7,535.37 surplus` in green when `>= 0`, `-$3,000.00 needed` in
         red/amber when `< 0`).
       - **6-Month Target**: `$20,929.26` with signed gap/surplus line beneath
         (`+$3,000.00 surplus` in green when `>= 0`, `-$2,929.26 needed` in
         red/amber when `< 0`).
     - **Cash vs. Target Chart** (`#ef-history-chart`, wrapped in an
       overflow-safe container):
       - Chart.js line chart (`scales.y.beginAtZero: true`, Y-axis ticks via
         `nwAxisTick`, tooltips via `nwMoney`) plotting:
         - `Emergency Cash` (solid line over `history` months),
         - `3-Month Target` (dashed horizontal line across all X labels when
           `target_3m != null`),
         - `6-Month Target` (dashed horizontal line across all X labels when
           `target_6m != null`).
       - If `history` is empty, hide the canvas and show a clean empty state
         message (e.g., `Add a checking or savings balance snapshot to chart
         emergency cash over time.`).
     - **Manual Monthly Spending Override control**:
       - Inline compact form (`#ef-override-form`) with numeric input
         (`#ef-spending-override`, `min="0.01"`, `step="0.01"`, placeholder
         showing the auto 6-month average when available), `Save Override`
         button, and `Clear Override` button (shown/enabled when a manual
         override is active). Shows inline validation error for `<= 0` or
         non-numeric values without breaking the page.
     - **Included Cash Accounts checklist**:
       - Lists each account from `emergency_fund.accounts` with a checkbox
         (checked when `!excluded`), escaped account name, type badge
         (`Checking` / `Savings`), owner, and latest balance (or `No balance on
         file`). Toggling a checkbox calls
         `PATCH /api/networth/trackers/settings` with the updated
         `excluded_cash_account_ids` and reloads trackers.
       - Empty state when no checking/savings accounts exist:
         `No checking or savings accounts yet.`
   - **Debt Paydown card** (`#nw-debt-paydown-card`):
     - Card header with title (`Debt Paydown`), total tracked debt figure, and
       the `"Include credit cards"` checkbox toggle (`#debt-include-credit`,
       labeled `Include credit cards` or `Include credit cards (N)` when
       `credit_card_count > 0`). Toggling persists via
       `PATCH /api/networth/trackers/settings` and reloads trackers.
     - **Per-debt list** (`#nw-debt-list`):
       - When `debts` is empty, shows `No debt accounts tracked.` (and a subtle
         hint to enable `"Include credit cards"` if `credit_card_count > 0` and
         `!include_credit_cards`).
       - For each debt in `debts`, renders a sub-card containing:
         - Header: escaped `account_name`, type pill (`Loan` / `Credit`), owner
           (if set), current balance (`$310,000.00` or `No balance on file`),
           and last-updated month (`Nov 2026` or `—`).
         - Projection summary row:
           - Mode pill (`Observed Pace` or `Amortization`),
           - Observed pace text when `observed_monthly_reduction != null`:
             e.g., `Pace: -$500.00/mo` (green when `> 0`), `Pace: Flat
             ($0.00/mo)`, or `Pace: +$300.00/mo` (red when `< 0`),
           - Payoff status line:
             - `status === "paydown"`: `Est. payoff: Mon YYYY (N months)` plus
               `· Est. interest: $X,XXX.XX` when `estimated_total_interest !=
               null`;
             - `status === "flat_or_growing"`:
               `Flat / growing — no payoff date at current pace`;
             - `status === "payment_too_low"`:
               `Payment does not cover monthly interest (min > $X,XXX.XX/mo)`
               in red/amber;
             - `status === "over_100_years"`:
               `> 100 years — no payoff date within horizon`;
             - `status === "paid_off"`: `Paid off` (green);
             - `status === "insufficient_data"`: `No balance on file` (if
               `needs_snapshot`) or `Need at least 2 snapshots to estimate
               pace`.
         - **Per-debt balance history chart** (`#debt-chart-{account_id}`):
           - Chart.js line chart (`scales.y.beginAtZero: true`) plotting the
             debt's `history` balances from `net_worth_snapshots` (hidden with
             a clean placeholder when `history` is empty).
         - **Per-debt APR & Target Payment override controls**:
           - Collapsible toggle button (`Set APR / payment` or `Edit APR /
             payment` when active; expanded automatically when an override is
             present or toggled open by the user), revealing numeric inputs for
             `APR (%)` and `Target Monthly Payment ($)`, a `Save` button, and a
             `Clear override` button (when an override is active), plus inline
             validation error messaging.
5. Insurance card, Update Account Balance card, and Manage Accounts card remain
   below `#nw-trackers-section` unchanged.

**Lifecycle & resilience:**

- `loadNetWorthTab()` loads `loadNetWorthTrackers()` alongside
  `loadNetWorthData()` and `loadInsurancePolicies()`, so saving a new balance
  or creating/editing/deleting an account immediately refreshes both trackers.
- Destroy any stale `debt-chart-*` Chart.js instances before re-rendering
  `#nw-debt-list`, and wrap all Chart.js rendering in `try / catch`.
- Use a monotonic request sequence counter (`nwTrackersLoadSeq`) so rapid
  toggles never allow an earlier response to overwrite a newer one.

## Planner's choices the owner can change

1. **Trailing 6-month automatic spending baseline uses
   `count_rental_costs=False` and divides by `months_used` (months with counted
   spending in `C-6..C-1`) rather than always dividing by 6.** This matches
   `GET /api/spending/baseline` (rental property costs are offset by rent, and
   new users with only 3–4 months of imported history don't get an artificially
   halved spending target). The other choice always divides by 6 or includes
   rental property expenses (`count_rental_costs=True`).
2. **Manual spending override, cash account exclusions, and the "Include credit
   cards" debt toggle are all persisted in SQLite (`tracker_settings` and
   `emergency_fund_exclusions`), while `GET /api/networth/trackers` also
   accepts `?include_credit_cards=true|false` as a one-off query override.**
   This preserves user preferences across page reloads while still letting
   callers inspect either view. The other choice makes the credit-card toggle
   transient client-only state.
3. **Observed debt pace uses the trailing 6-month snapshot window
   (`month >= _shift_month(latest_month, -6)`), falling back to the 2 most
   recent snapshots if fewer than 2 exist within 6 months, and computes
   endpoint-to-endpoint `(first_balance - last_balance) / months_span`.** This
   reflects recent paydown velocity rather than being skewed by older refis or
   payment changes, handles skipped/quarterly snapshots naturally, and equals
   the exact weighted average of per-month balance reductions. The other choice
   uses all-time snapshots or ordinary least-squares linear regression.
4. **Per-debt amortization override requires BOTH `apr_pct` and
   `monthly_payment` together (422 if only one is sent; both `null` clears).**
   Because historical snapshot reduction is net principal (not total P&I
   payment) and assuming 0% APR when `apr_pct` is omitted would silently
   understate payoff time on an interest-bearing loan, requiring both prevents
   misleading projections (0% loans explicitly send `apr_pct: 0`). The other
   choice defaults omitted `apr_pct` to `0.0`.
5. **Each tracked debt gets its own compact balance-history chart inside its
   debt sub-card rather than one combined multi-line chart.** A `$310,000`
   mortgage and a `$1,800` credit card on one Y-axis would flatten the smaller
   debt into an unreadable bottom line; separate charts keep every debt's trend
   legible. The other choice plots all debts on a single shared canvas.
6. **Trackers stay independent of the Net Worth page's top date-range
   selector.** Emergency runway and debt payoff projections are current-state
   goals anchored to latest balances and trailing 6-month spending/pace; tying
   them to `"Last Month"` would break pace calculation and show stale balances.
   The other choice clips the tracker history charts to the selected Net Worth
   range.
7. **Payoff projections are capped at 1,200 months (100 years) and report
   `status: "over_100_years"` beyond that.** This avoids absurd calendar years
   (like year 27,000 for a `$1/mo` reduction on a `$300,000` loan) and protects
   `_shift_month` formatting. The other choice leaves payoff months uncapped.
8. **Negative checking balances clamp `months_of_runway` to `0.0` while keeping
   `gap_3m` and `gap_6m` exact (`cash_balance - target`).** Runway cannot be
   negative, while the dollar shortfall accurately includes any overdraft. The
   other choice allows negative runway values.

## Risks for the reviewer

- **Debt sign normalization everywhere.** `net_worth_snapshots` allows debt
  balances to be saved as positive or negative (e.g., `-20000` one month and
  `+19500` the next). Both `history` and pace/amortization math must normalize
  every snapshot with `abs(balance)` before subtracting, or a sign flip will
  produce a huge bogus paydown or growth rate.
- **Amortization edge cases (negative amortization, 0% APR, final partial
  payment, floating-point `ceil`).** Verify `P <= B * r` triggers
  `"payment_too_low"` without entering an infinite loop (especially exact
  equality `P == B * r`); verify `apr_pct == 0` works without division by zero;
  verify final-month partial payment computes accurate `estimated_total_interest`
  rather than `months * P - B`; verify exact integer division like `18000 / 600`
  does not `ceil` to `31` due to binary float error (`1e-9` guard); and verify
  `MAX_PAYOFF_MONTHS = 1200` prevents runaway loops and out-of-range years.
- **Cash history carry-forward without cliffs.** If `Checking` has snapshots in
  `M-3` and `M-1` while `HYSA` only has `M-2`, `M-1` must still carry forward
  `HYSA`'s `M-2` balance (and when `HYSA` is excluded, `M-2` must drop out of
  `history` if no other included cash account had a snapshot in `M-2`). Verify
  `history[-1]["cash_balance"] == cash_balance` whenever `history` is non-empty.
- **Spending window boundaries and classification parity.** Confirm the
  trailing 6-month window excludes the current incomplete calendar month `C`,
  crosses year boundaries cleanly (e.g. January `C` uses July–December of
  `C-1`), and delegates directly to `spending_by_month(...,
  count_rental_costs=False)` rather than re-implementing transaction filtering
  SQL (which would risk double-counting credit card payments or counting income
  or transfers).
- **Backup/restore backwards compatibility and account type changes.** Confirm
  `_REQUIRED_RESTORE_SCHEMA` is NOT expanded with the new tables so older
  backups still pass restore validation and get the new tables via
  `init_db(seed_users=False)`. Confirm that if an account's `type` is later
  changed via `PATCH /api/accounts/{id}` (e.g., `savings` → `investment`),
  stale rows in `emergency_fund_exclusions` or `debt_paydown_config` are
  ignored in `GET /api/networth/trackers` and `PATCH` responses.
- **Non-finite float rejection (`NaN`, `Infinity`) and `-0.0` scrubbing.**
  Pydantic `float` accepts `NaN`/`Inf` in some JSON parsers unless guarded with
  `math.isfinite(...)`, and `_cents` / `round(..., 1) + 0.0` must prevent
  `-0.0` in JSON or `-$0.00` in the UI.
- **Chart.js instance cleanup and XSS escaping.** Toggling `"Include credit
  cards"` or deleting accounts removes dynamic `debt-chart-{id}` canvases; any
  removed chart instance must be destroyed from the global `charts` registry to
  prevent leaked listeners. All account names and owners must be escaped with
  `escapeHtml(...)`, and dynamic `onclick` / event handlers must pass numeric
  account IDs rather than interpolated strings.
- **Stale async responses and zero regression on existing Net Worth tests.**
  Use a monotonic sequence counter for tracker fetches; keep `GET /api/networth`
  and `scripts/seed_demo_db.py` untouched so all Spec 014 and Spec 020
  acceptance tests continue to pass unchanged.
