# 018: Monthly check-in checklist

Issue: #18 · Status: Draft · Planner model: Google / google-vertex/gemini-4-neon (high)

## Goal

Right after signing in, the household sees a collapsible **Monthly Check-In**
card at the top of the **Home** tab that substitutes for automatic bank sync:
it picks the right target check-in month automatically (last month on days 1–7,
current month from day 8 onward, with a quick This Month / Last Month toggle),
tracks a completion progress bar across bank/card statements, account balance
snapshots (with color-coded balance age), and uncategorized transactions, lets
rarely-changing accounts be skipped from monthly checks, auto-collapses to a
compact green **"All caught up"** pill when complete, supports a persisted
**"Dismiss for this month"** action, and provides 1-click links to import CSVs,
update missing balances, or review uncategorized transactions.

## Non-goals

- No automatic bank, brokerage, or Zillow account linking (this app is
  intentionally offline/local-only).
- No new top-level navigation tab; the checklist lives at the top of the
  existing **Home** tab above `#home-grid`.
- No changes to the response schema or behavior of `GET /api/home`,
  `GET /api/accounts`, `GET /api/networth`, `GET /api/transactions`, or
  `DELETE /api/accounts/{account_id}`. The five existing Home overview cards
  (`Net worth`, `Income and spending`, `Budget`, `Chance of success`, and
  `Needs attention`) stay intact below the Monthly Check-In card.
- No changes to `scripts/seed_demo_db.py` (existing acceptance tests assert
  exact figures from the demo household).
- No changes to `_REQUIRED_RESTORE_SCHEMA` in `backend/main.py` (backups taken
  before this feature still restore cleanly, and `init_db(seed_users=False)`
  creates the new tables empty on restore).
- No custom free-form checklist items, email/push reminders, or per-user
  separate dismissal state (the household shares one database and one monthly
  check-in state).
- No sub-month (`YYYY-MM-DD`) balance snapshot timestamp migration: balance
  snapshots continue to use monthly `YYYY-MM` granularity in
  `net_worth_snapshots`, and balance age is measured from `_month_end(month)`
  just like `GET /api/networth`.

## Acceptance criteria

Terms used below:

- `today` is the reference calendar date: the validated `?as_of=YYYY-MM-DD`
  query parameter when provided, otherwise the server's local `date.today()`.
- `C` (`current_month`) is `f"{today.year:04d}-{today.month:02d}"`. `L`
  (`last_month`) is `_shift_month(C, -1)`.
- **Smart default target month** (`default_month`): `L` when `today.day <= 7`,
  and `C` when `today.day >= 8`. `target_month` is `?month=YYYY-MM` when
  provided, otherwise `default_month`.
- **Statement accounts** (`requires_statement == true`): accounts with
  `type` in `{"checking", "savings", "credit"}` (`_BANK_TYPES`). An account
  has `has_statement == true` for `target_month` when it has at least one row
  in `transactions` with `date` in `_month_range(target_month)`. Non-bank
  accounts have `requires_statement == false` and `has_statement == null`.
- **Balance snapshot check** (`has_balance`): `true` when the account has a row
  in `net_worth_snapshots` with `month == target_month`.
- **Latest balance & balance age**: `latest_balance_month` is the account's
  `MAX(month)` across all rows in `net_worth_snapshots` (or `null` if none).
  `latest_balance` is that snapshot's display balance (`_cents(abs(balance))`
  for `credit` and `loan`, `_cents(balance)` for all other types, or `null` if
  none). When `latest_balance_month` is present:
  `balance_age_days = max(0, (today - _month_end(latest_balance_month)).days)`.
  `balance_age_status` is:
  - `"missing"` when `balance_age_days is None`,
  - `"fresh"` when `balance_age_days <= 30`,
  - `"aging"` when `31 <= balance_age_days <= 60`,
  - `"stale"` when `balance_age_days > 60`.
- **Uncategorized transactions**: rows in `transactions` (across all accounts,
  matching `GET /api/transactions?category=Uncategorized`) where
  `COALESCE(category, '') IN ('', 'Uncategorized')`. `target_month_count`
  restricts `date` to `_month_range(target_month)`; `overall_count` counts all
  dates.
- **Progress & `all_caught_up`**:
  - Skipped accounts (`skipped == true`) are excluded from `statements_total`,
    `statements_done`, `balances_total`, `balances_done`, `total_items`, and
    `completed_items`.
  - `categorization_active` is `true` when at least one transaction exists in
    `target_month` across any account; `categorization_done` is `true` when
    `uncategorized.target_month_count == 0`.
  - `total_items = statements_total + balances_total + (1 if categorization_active else 0)`.
  - `completed_items = statements_done + balances_done + (1 if (categorization_active and categorization_done) else 0)`.
  - `completion_pct`: `0` when `accounts` is empty; `100` when `accounts` is
    non-empty and `completed_items == total_items` (including when all accounts
    are skipped and `total_items == 0`); otherwise
    `min(99, int(round(100 * completed_items / total_items)))`.
  - `all_caught_up`: `len(accounts) > 0 and completed_items == total_items`.

"API and data changes" has the exact request/response schemas and SQL tables.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an empty database (no accounts, transactions, or snapshots),
   **when** a signed-in client requests `GET /api/checkin?as_of=2026-05-15`,
   **then** it returns 200 with `as_of_date == "2026-05-15"`,
   `current_month == "2026-05"`, `last_month == "2026-04"`,
   `default_month == "2026-05"`, `target_month == "2026-05"`,
   `dismissed == false`, `all_caught_up == false`,
   `summary == {"completed_items": 0, "total_items": 0, "completion_pct": 0, "statements_done": 0, "statements_total": 0, "balances_done": 0, "balances_total": 0, "skipped_accounts_count": 0, "categorization_active": false, "categorization_done": true}`,
   `uncategorized == {"target_month_count": 0, "overall_count": 0}`, and
   `accounts == []`.
   **When** the session cookie is cleared, **then** `GET /api/checkin`,
   `PUT /api/checkin/skips/1`, and `PUT /api/checkin/dismissal` each return
   401.

2. **Given** an authenticated client, **when** requesting `GET /api/checkin`
   across smart-month boundaries:
   - `as_of=2026-05-01` and `as_of=2026-05-07` each return
     `current_month == "2026-05"`, `last_month == "2026-04"`,
     `default_month == "2026-04"`, and `target_month == "2026-04"`;
   - `as_of=2026-05-08` and `as_of=2026-05-31` each return
     `default_month == "2026-05"` and `target_month == "2026-05"`;
   - `as_of=2026-01-03` (year boundary) returns `current_month == "2026-01"`,
     `last_month == "2025-12"`, `default_month == "2025-12"`, and
     `target_month == "2025-12"`;
   - `as_of=2026-05-15&month=2026-04` returns `default_month == "2026-05"` and
     `target_month == "2026-04"`;
   - invalid `month` (`2026-13`, `2026-3`, `May`) or invalid `as_of`
     (`2026-02-30`, `2026-5-1`, `today`) returns 422.

3. **Given** five accounts (`Checking` type `checking`, `Savings` type
   `savings`, `Card` type `credit`, `Brokerage` type `investment`, `Home` type
   `real_estate`), where `Checking` has two transactions in `2026-05`, `Card`
   has one transaction in `2026-05`, `Savings` has one transaction in `2026-04`
   only, and `Brokerage` and `Home` have no transactions, **when**
   `GET /api/checkin?month=2026-05&as_of=2026-05-15` is requested, **then**:
   - `Checking` has `requires_statement == true`, `has_statement == true`,
     `transaction_count == 2`;
   - `Card` has `requires_statement == true`, `has_statement == true`,
     `transaction_count == 1`;
   - `Savings` has `requires_statement == true`, `has_statement == false`,
     `transaction_count == 0`;
   - `Brokerage` and `Home` each have `requires_statement == false`,
     `has_statement == null`, `transaction_count == 0`;
   - `summary.statements_done == 2` and `summary.statements_total == 3`.

4. **Given** six accounts with latest balance snapshots:
   - `CurrentChecking` (`checking`): `2026-05` balance `1000.0`;
   - `FreshSavings` (`savings`): `2026-04` balance `2000.0`;
   - `AgingBrokerage` (`investment`): `2026-03` balance `3000.0`;
   - `Stale401k` (`retirement`): `2026-02` balance `4000.0`;
   - `NegCard` (`credit`): `2026-04` balance `-1500.0`;
   - `NoBalHome` (`real_estate`): no snapshots;
   **when** `GET /api/checkin?month=2026-05&as_of=2026-05-30` is requested,
   **then**:
   - `CurrentChecking` has `has_balance == true`, `latest_balance_month == "2026-05"`,
     `latest_balance == 1000.0`, `balance_age_days == 0`,
     `balance_age_status == "fresh"`;
   - `FreshSavings` has `has_balance == false`, `latest_balance_month == "2026-04"`,
     `balance_age_days == 30`, `balance_age_status == "fresh"`;
   - `AgingBrokerage` has `latest_balance_month == "2026-03"`,
     `balance_age_days == 60`, `balance_age_status == "aging"`;
   - `Stale401k` has `latest_balance_month == "2026-02"`,
     `balance_age_days == 91`, `balance_age_status == "stale"`;
   - `NegCard` has `latest_balance == 1500.0` (normalized positive debt),
     `balance_age_days == 30`, `balance_age_status == "fresh"`;
   - `NoBalHome` has `has_balance == false`, `latest_balance_month == null`,
     `latest_balance == null`, `balance_age_days == null`,
     `balance_age_status == "missing"`.
   **When** `as_of` advances one day to `2026-05-31`, **then** `FreshSavings`
   transitions to `balance_age_days == 31`, `balance_age_status == "aging"`,
   and `AgingBrokerage` transitions to `balance_age_days == 61`,
   `balance_age_status == "stale"`.

5. **Given** a `checking` account and a `real_estate` account that both have
   balance snapshots in `2026-05`, plus transactions:
   - in `2026-05` on `checking`: one `"Groceries"`, one `"Uncategorized"`, and
     one with omitted/`null` category;
   - in `2026-05` on `real_estate`: one with `category: ""`;
   - in `2026-03` on `checking`: two with `category: "Uncategorized"`;
   **when** `GET /api/checkin?month=2026-05&as_of=2026-05-15` is requested,
   **then** `uncategorized == {"target_month_count": 3, "overall_count": 5}`,
   `summary.categorization_active == true`,
   `summary.categorization_done == false`, and `all_caught_up == false`.
   **When** the three `2026-05` uncategorized transactions are updated to valid
   categories via `PATCH /api/transactions/{id}`, **then**
   `GET /api/checkin?month=2026-05&as_of=2026-05-15` returns
   `uncategorized == {"target_month_count": 0, "overall_count": 2}`,
   `summary.categorization_done == true`, `summary.completion_pct == 100`, and
   `all_caught_up == true`.

6. **Given** two accounts (`Checking` type `checking`, `Home` type
   `real_estate`) with no statements or balances in `2026-05`, **when** items
   are completed step by step and `GET /api/checkin?month=2026-05&as_of=2026-05-15`
   is requested after each step, **then**:
   - initially: `total_items == 3`, `completed_items == 0`,
     `completion_pct == 0`, `categorization_active == false`,
     `all_caught_up == false`;
   - after adding one categorized transaction on `Checking` in `2026-05`:
     `total_items == 4`, `completed_items == 2`, `completion_pct == 50`,
     `categorization_active == true`, `all_caught_up == false`;
   - after adding a `2026-05` balance snapshot for `Checking`:
     `total_items == 4`, `completed_items == 3`, `completion_pct == 75`,
     `all_caught_up == false`;
   - after adding a `2026-05` balance snapshot for `Home`:
     `total_items == 4`, `completed_items == 4`, `completion_pct == 100`,
     `all_caught_up == true`.

7. **Given** `Checking` (with a categorized `2026-05` transaction and a
   `2026-05` balance snapshot), `Home` (`real_estate`, no snapshot), and
   `Policy` (`insurance`, no snapshot), **when**:
   - `GET /api/checkin?month=2026-05&as_of=2026-05-15` is requested initially,
     **then** `all_caught_up == false`, `summary.balances_done == 1`,
     `summary.balances_total == 3`, `summary.skipped_accounts_count == 0`;
   - `PUT /api/checkin/skips/{Home}` and `PUT /api/checkin/skips/{Policy}` are
     sent with `{"skipped": true}`, **then** each returns 200 with
     `{"account_id": <id>, "skipped": true}`, and subsequent
     `GET /api/checkin?month=2026-05&as_of=2026-05-15` still lists `Home` and
     `Policy` in `accounts` with `skipped == true` while reporting
     `summary.balances_done == 1`, `summary.balances_total == 1`,
     `summary.skipped_accounts_count == 2`, `summary.completion_pct == 100`,
     and `all_caught_up == true`;
   - `PUT /api/checkin/skips/{Home}` is sent with `{"skipped": false}`,
     **then** `Home` returns to `skipped == false` and `all_caught_up` becomes
     `false`;
   - `PUT /api/checkin/skips/999999` with `{"skipped": true}` returns 404.

8. **Given** a single account with no transactions, snapshots, or holdings
   marked `skipped: true`, **when** `GET /api/checkin?month=2026-05&as_of=2026-05-15`
   is requested, **then** `total_items == 0`, `completed_items == 0`,
   `completion_pct == 100`, and `all_caught_up == true`. **When**
   `DELETE /api/accounts/{id}` is called, **then** it returns 200 (not blocked
   by `checkin_skips`) and subsequent `GET /api/checkin` returns `accounts == []`
   and `all_caught_up == false`.

9. **Given** a signed-in client, **when**:
   - `PUT /api/checkin/dismissal` is called with
     `{"month": "2026-05", "dismissed": true}`, **then** it returns 200 with
     `{"month": "2026-05", "dismissed": true}`, and
     `GET /api/checkin?month=2026-05&as_of=2026-05-15` returns
     `dismissed == true` while `GET /api/checkin?month=2026-04&as_of=2026-05-15`
     and `GET /api/checkin?month=2026-06&as_of=2026-06-15` each return
     `dismissed == false`;
   - calling `PUT /api/checkin/dismissal` a second time with
     `{"month": "2026-05", "dismissed": true}` is idempotent (200);
   - calling `PUT /api/checkin/dismissal` with
     `{"month": "2026-05", "dismissed": false}` returns 200 with
     `dismissed == false`, and `GET /api/checkin?month=2026-05&as_of=2026-05-15`
     returns `dismissed == false`;
   - calling `PUT /api/checkin/dismissal` with `{"month": "2026-13", "dismissed": true}`
     returns 422.

10. **Given** a database seeded by `scripts/seed_demo_db.py`, **when**:
    - `GET /api/checkin?month=<L>` is requested (where `L` is `_shift_month(C, -1)`),
      **then** `summary.statements_done == 2`, `summary.statements_total == 2`,
      `summary.balances_done == 7`, `summary.balances_total == 8`,
      `summary.categorization_active == true`,
      `summary.categorization_done == true`, `summary.completed_items == 10`,
      `summary.total_items == 11`, `summary.completion_pct == 91`,
      `all_caught_up == false`, `uncategorized == {"target_month_count": 0, "overall_count": 0}`,
      `Alex RSU Plan` has `has_balance == false` and
      `balance_age_status == "missing"`, and all 7 other accounts have
      `has_balance == true`;
    - `PUT /api/checkin/skips/{rsu_id}` sets `{"skipped": true}`, **then**
      `GET /api/checkin?month=<L>` reports `completed_items == 10`,
      `total_items == 10`, `completion_pct == 100`, and `all_caught_up == true`;
    - `GET /api/home` is requested, **then** its response has the exact keys
      `{"month", "net_worth", "cash_flow", "budget", "retirement", "attention"}`.

11. **Given** a database with one skipped account and one dismissed month
    (`2026-05`), **when** backed up via `GET /api/backup` and restored via
    `POST /api/restore`, **then** both `skipped == true` and `dismissed == true`
    survive the round-trip. **When** a legacy SQLite backup lacking the
    `checkin_skips` and `checkin_dismissals` tables is restored via
    `POST /api/restore`, **then** restore succeeds (200) and `GET /api/checkin`
    returns 200 with empty skip and dismissal state.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on
port 8118, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a
criterion says otherwise.

12. **Given** the login screen, **when** the user signs in, **then** the
    collapsible **Monthly Check-In** card appears at the top of the **Home**
    tab above the five existing Home overview cards (`Net worth`,
    `Income and spending`, `Budget`, `Chance of success`, `Needs attention`),
    showing the smart-default target month, a completion progress bar with
    completed/total item count and percentage, per-account Statement and
    Balance columns, and color-coded balance age pills (including
    `No balance on file` for `Alex RSU Plan`).

13. **Given** the Monthly Check-In card on Home, **when** the user clicks
    **Last Month** and then **This Month** in the toggle pill, **then** the
    active pill state, target month label, progress bar, and account status
    rows update to match each month (`Last Month` shows 10 of 11 complete /
    91% with only `Alex RSU Plan` missing a balance; `This Month` shows 0 of 10
    complete / 0%).

14. **Given** the Monthly Check-In card switched to **Last Month** (91%),
    **when** the user toggles **Skip monthly check** on `Alex RSU Plan`,
    **then** the card immediately reaches 100% and auto-collapses into the
    compact green **"All caught up"** pill. Reloading the page keeps the
    account skipped and the green pill collapsed; clicking **Details** expands
    the checklist showing `Alex RSU Plan` in the skipped section where it can
    be re-included.

15. **Given** the Monthly Check-In card expanded on an incomplete month
    (e.g., **This Month**), **when** the user clicks **"Dismiss for this
    month"**, **then** the card collapses into a compact dismissed bar with a
    **"Show check-in"** button. Reloading the page keeps that month dismissed;
    clicking **"Show check-in"** expands the card again and persists across
    reload.

16. **Given** an incomplete month on the Monthly Check-In card, **when** the
    user clicks **"Import CSV"** on a missing-statement account row (e.g.,
    `Demo Checking`), **then** the app navigates to the **Spending** tab and
    scrolls the Import Transactions card into view. **When** the user returns
    to **Home** and clicks **"Update Balance"** on a missing-balance account
    row (e.g., `Alex RSU Plan`), **then** the app navigates to the **Net Worth**
    tab with `#nw-account` pre-selected to `Alex RSU Plan`, `#nw-month`
    pre-filled to the check-in target month, and the Update Account Balance
    form scrolled into view with `#nw-balance` focused.

17. **Given** one uncategorized transaction added to the target month and one
    uncategorized transaction added to an earlier month via `POST /api/transactions`,
    **when** Home loads, **then** the Monthly Check-In card displays both the
    target-month uncategorized count and the overall uncategorized count with
    1-click jump links: clicking the target-month link opens **Spending** with
    `#spending-month` set to the target month, `#tx-category` set to
    `Uncategorized`, and `#tx-all-dates` unchecked; clicking the overall link
    opens **Spending** with `#tx-category` set to `Uncategorized` and
    `#tx-all-dates` checked, displaying both uncategorized transactions. At a
    390 × 844 mobile viewport, the Monthly Check-In card renders cleanly with
    no horizontal page overflow.

## API and data changes

### Database schema (`backend/database.py`)

Add two tables to `SCHEMA` (no `ALTER TABLE` on existing tables, and no changes
to `_REQUIRED_RESTORE_SCHEMA` in `backend/main.py`):

```sql
CREATE TABLE IF NOT EXISTS checkin_skips (
    account_id INTEGER PRIMARY KEY,
    skipped_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS checkin_dismissals (
    month TEXT PRIMARY KEY,
    dismissed_at TEXT NOT NULL
);
```

Because `init_db()` executes `SCHEMA` with `CREATE TABLE IF NOT EXISTS`, both
existing live databases and restored pre-feature backups receive the tables
automatically without touching any existing table's columns or `CHECK`
constraints.

### Endpoints (`backend/main.py`)

All three endpoints sit behind the existing global `require_session` middleware
and return `401` without a valid session cookie.

#### 1. `GET /api/checkin`

Query parameters:

- `month: Optional[str] = Query(None, pattern=_MONTH_PATTERN)` — optional
  target check-in month (`YYYY-MM`). Invalid format returns `422`.
- `as_of: Optional[str] = Query(None)` — optional ISO date (`YYYY-MM-DD`,
  defaults to server local `date.today()`). Validated with
  `r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"` and `date.fromisoformat(...)`; invalid
  strings or impossible calendar dates (e.g., `2026-02-30`) return `422`.

Response (`200 OK`):

```json
{
  "as_of_date": "2026-05-15",
  "current_month": "2026-05",
  "last_month": "2026-04",
  "default_month": "2026-05",
  "target_month": "2026-05",
  "dismissed": false,
  "all_caught_up": false,
  "summary": {
    "completed_items": 2,
    "total_items": 4,
    "completion_pct": 50,
    "statements_done": 1,
    "statements_total": 1,
    "balances_done": 0,
    "balances_total": 2,
    "skipped_accounts_count": 0,
    "categorization_active": true,
    "categorization_done": true
  },
  "uncategorized": {
    "target_month_count": 0,
    "overall_count": 0
  },
  "accounts": [
    {
      "account_id": 1,
      "account_name": "Checking",
      "account_type": "checking",
      "owner": "Alex",
      "beneficiary": null,
      "skipped": false,
      "requires_statement": true,
      "has_statement": true,
      "transaction_count": 4,
      "has_balance": false,
      "latest_balance_month": "2026-04",
      "latest_balance": 18000.0,
      "balance_age_days": 15,
      "balance_age_status": "fresh"
    }
  ]
}
```

Computation details:

- `accounts` are queried with
  `SELECT id, name, type, owner, beneficiary FROM accounts ORDER BY name, id`.
- Statement counts per account in `target_month` use `_month_range(target_month)`
  (`date >= start AND date < end`) so year `9999-12` never overflows.
- Latest snapshot per account selects the row with the maximum `month` for each
  `account_id` across all `net_worth_snapshots`; `latest_balance` uses
  `_display_balance(snap, is_liability)` (`_cents(abs(balance))` for `credit`
  and `loan`, `_cents(balance)` for assets).
- `balance_age_days` uses `max(0, (today - _month_end(latest_balance_month)).days)`
  so current-month or future snapshots clamp cleanly to `0` (`"fresh"`).
- `uncategorized.target_month_count` and `uncategorized.overall_count` both
  match `COALESCE(category, '') IN ('', 'Uncategorized')` across all accounts,
  matching `GET /api/transactions?category=Uncategorized` identically.

#### 2. `PUT /api/checkin/skips/{account_id}`

Request body (`CheckinSkipIn`):

```json
{ "skipped": true }
```

- Returns `404` (`"Account not found"`) if `account_id` does not exist in
  `accounts`.
- Upserts `(account_id, now_utc_iso)` into `checkin_skips` when `skipped` is
  `true`; deletes `account_id` from `checkin_skips` when `skipped` is `false`.
- Returns `200 OK`: `{"account_id": account_id, "skipped": bool}`.

#### 3. `PUT /api/checkin/dismissal`

Request body (`CheckinDismissalIn`):

```json
{ "month": "2026-05", "dismissed": true }
```

- `month` is validated with `_MONTH_PATTERN` (`422` if invalid).
- Upserts `(month, now_utc_iso)` into `checkin_dismissals` when `dismissed` is
  `true`; deletes `month` from `checkin_dismissals` when `dismissed` is
  `false`.
- Returns `200 OK`: `{"month": month, "dismissed": bool}`.

## UI changes

All UI changes live in `frontend/index.html` on the **Home** tab (`#tab-home`),
plus lightweight helper navigation functions targeting existing controls on
**Spending** (`#tab-spending`) and **Net Worth** (`#tab-networth`).

1. **Placement on Home (`#tab-home`)**:
   - Insert `<div id="home-checkin" class="card checkin-card"></div>` directly
     above `<div class="home-grid" id="home-grid">`.
   - `loadHomeTab()` invokes `loadCheckinCard()` concurrently with
     `GET /api/home` using its own monotonic request sequence counter
     (`checkinLoadSeq`) and independent error/retry handling so a check-in
     failure never blocks the five Home overview cards.
   - Maintain selected month state (`checkinSelectedMonth`: `null` for smart
     default, or `"this"` / `"last"` when toggled by the user). Switching back
     to Home refreshes the check-in card so newly imported statements, saved
     balances, or categorized transactions immediately update progress.

2. **Collapsed states (auto-collapse & dismissed)**:
   - **All caught up** (`data.all_caught_up === true`, takes precedence over
     `dismissed`): auto-collapsed by default into a compact green pill bar
     (`.checkin-pill-caught-up`) displaying **`✓ All caught up`** + target
     month (e.g., `November 2026`), completion count (`10/10 · 100%`), the
     **"Last Month / This Month"** toggle pill, and a **"Details"** button that
     expands the full checklist body on demand.
   - **Dismissed** (`data.dismissed === true && !data.all_caught_up`):
     collapsed into a compact muted pill bar (`.checkin-pill-dismissed`)
     displaying `Monthly check-in dismissed for {Month Year}` (with remaining
     item count), the **"Last Month / This Month"** toggle pill, and a
     **"Show check-in"** button that calls `PUT /api/checkin/dismissal` with
     `{month: data.target_month, dismissed: false}` and expands the card.
   - **Empty household** (`data.accounts.length === 0`): compact card with
     title, toggle pill, and a muted prompt to add accounts on Net Worth or
     Spending.

3. **Expanded card state (`!all_caught_up && !dismissed`, or manually expanded)**:
   - **Header**: title `Monthly Check-In`, target month label (e.g.
     `December 2026`), segmented **"Last Month / This Month"** toggle pill
     (two buttons with `aria-pressed`), **"Dismiss for this month"** button
     (shown when `!all_caught_up && !dismissed`), and a **"Collapse" /
     "Expand"** button (`aria-expanded`) for in-session manual collapse.
   - **Completion progress bar**: summary text (e.g.,
     `4 of 10 complete (40%)`), breakdown counters (`Statements X/Y`,
     `Balances X/Y`), and a horizontal progress bar track/fill styled to match
     the dark theme (`--accent` while in progress, `--good` at 100%).
   - **Uncategorized transactions strip**:
     - Shows both `target_month_count` (e.g., `3 uncategorized in Dec 2026`)
       with a 1-click **"Review month"** jump button and `overall_count`
       (e.g., `5 uncategorized overall`) with a 1-click **"Review all"** jump
       button whenever either count is `> 0`; shows `✓ No uncategorized transactions`
       when both are `0`.
     - **Target-month jump**: calls `resetTransactionFilterControls()`, sets
       `#spending-month` to `target_month`, sets `#tx-category` to
       `'Uncategorized'`, leaves `#tx-all-dates` unchecked, calls
       `showTab('spending')`, and scrolls `#transactions-card` into view.
     - **Overall jump**: calls `resetTransactionFilterControls()`, sets
       `#spending-month` to `target_month`, sets `#tx-category` to
       `'Uncategorized'`, checks `#tx-all-dates`, calls `showTab('spending')`,
       and scrolls `#transactions-card` into view.
   - **Per-account checklist table** (inside `.table-scroll` for mobile safety):
     - Active (non-skipped) accounts sorted with incomplete accounts first,
       then complete accounts, alphabetically by `account_name` within each
       group.
     - Columns:
       - **Account**: `escapeHtml(accountDisplayName(a))` plus muted account
         type label (`Checking`, `Credit`, `Real Estate`, etc.).
       - **Statement**: for `requires_statement`, green `✓ Imported (N)` or
         amber/red `Missing` + 1-click **"Import CSV"** button; `—` for
         non-bank accounts.
       - **Balance**: green `✓ Updated` (with latest balance) or amber/red
         `Missing` + 1-click **"Update Balance"** button.
       - **Balance Age**: color-coded badge pill:
         - `fresh` (`<= 30d`, green): `Current (Mon YYYY)` if `0` days else
           `{N}d ago (Mon YYYY)`;
         - `aging` (`31–60d`, amber): `{N}d ago (Mon YYYY)`;
         - `stale` (`> 60d`, red): `{N}d ago (Mon YYYY)`;
         - `missing` (red/muted): `No balance on file`.
       - **Skip monthly check**: checkbox / toggle control with accessible
         label `Skip monthly check for <account>` that calls
         `PUT /api/checkin/skips/{account_id}` with `{"skipped": true}` and
         reloads the check-in card.
     - **1-click "Import CSV"**: sets `#spending-month` to `target_month`,
       resets transaction filters, calls `showTab('spending')`, scrolls
       `#csv-import-form` into view, focuses `#csv-file`, and shows a brief
       toast naming the account and month.
     - **1-click "Update Balance"**: sets `#nw-account` to `String(account_id)`
       and `#nw-month` to `target_month`, calls `showTab('networth')`, scrolls
       `#networth-form` into view, and focuses `#nw-balance`.
   - **Skipped accounts sub-section**: rendered below the active table whenever
     `skipped_accounts_count > 0`, listing each skipped account, its
     color-coded balance age badge, and a 1-click **"Include"** / uncheck
     control (`PUT /api/checkin/skips/{account_id}` with `{"skipped": false}`).

## Planner's choices the owner can change

1. **Dedicated `/api/checkin` endpoints and separate `checkin_skips` /
   `checkin_dismissals` tables rather than extending `GET /api/home` or adding
   a column to `accounts`.** `GET /api/home` has strict exact-key acceptance
   tests from Spec 014, and `accounts` has three legacy table-rebuild
   migrations; separate tables keep `GET /api/home`, `GET /api/accounts`, and
   pre-feature restore compatibility untouched. The other choice adds a
   `skip_monthly_checkin` column to `accounts` and embeds check-in data inside
   `GET /api/home`.
2. **All accounts start with `skipped = false` (opt-in skip) rather than
   auto-skipping `real_estate` and `insurance` by default.** This ensures every
   account starts visible in the checklist and matches the owner's rule to
   "check all accounts for a balance snapshot in the target month" while giving
   1-click persisted skipping for rarely-changing assets. The other choice
   pre-skips `real_estate` and `insurance` accounts automatically.
3. **Any transaction in `target_month` (imported via CSV/XLSX/PDF or entered
   via `POST /api/transactions`) satisfies `has_statement`, not only rows with
   non-null `import_batch_id`.** Both manual entries and `scripts/seed_demo_db.py`
   store transactions without an `import_batch_id`; counting any transaction
   avoids false "Missing statement" warnings for seeded or manually logged
   months. The other choice requires `import_batch_id IS NOT NULL`.
4. **Target-month uncategorized count (`target_month_count == 0`) gates
   `all_caught_up`, while `overall_count` is displayed alongside it with its
   own 1-click jump link.** An uncategorized transaction from a prior year
   should not permanently block this month from reaching "All caught up", while
   still remaining visible and 1-click fixable. The other choice blocks
   `all_caught_up` whenever `overall_count > 0`.
5. **Uncategorized counts include all accounts (matching
   `GET /api/transactions?category=Uncategorized`) rather than only
   `checking`/`savings`/`credit`.** This guarantees the count shown on Home
   always equals the exact number of rows shown after clicking the Spending
   jump link. The other choice restricts uncategorized counts to bank/card
   accounts only (requiring Spending to filter by bank types too).
6. **The categorization checklist item enters `total_items` only once at least
   one transaction exists in `target_month` (`categorization_active`).** An
   untouched new month with zero imports starts cleanly at `0%` instead of
   `1/N` just because zero transactions have zero uncategorized entries. The
   other choice always counts categorization as 1 item even before any
   statement is imported.
7. **`GET /api/checkin` accepts an optional read-only `?as_of=YYYY-MM-DD` query
   parameter (defaulting to server `date.today()`).** The UI never passes it,
   while HTTP acceptance tests can deterministically verify the day 1–7 vs
   day 8+ rule, January year boundary, and exact 30/31 and 60/61-day balance
   age thresholds on any calendar day. The other choice omits `?as_of` and
   requires test code to monkeypatch `date.today()`.
8. **Balance age is computed from `_month_end(latest_balance_month)` clamped at
   `>= 0` days, matching `GET /api/networth`'s existing `> 60` day staleness
   rule.** Adding a new timestamp column to `net_worth_snapshots` would leave
   all historical snapshots without dates. The other choice adds an
   `updated_at` column to `net_worth_snapshots` and falls back to `_month_end`
   for historical rows.
9. **The existing `Needs attention` card (`#home-attention`) stays in
   `#home-grid` below the Monthly Check-In card rather than being removed.**
   This preserves Spec 014's five-card Home layout and existing Home tests. The
   other choice removes `#home-attention` from `#tab-home` once Monthly
   Check-In ships.

## Risks for the reviewer

- **Smart target month boundaries and year rollover.** Verify `today.day <= 7`
  uses `_shift_month(current_month, -1)` (never `month - 1`), so `2026-01-01`
  through `2026-01-07` select `"2025-12"` and `2026-01-08` selects `"2026-01"`.
  Verify `?as_of=` rejects impossible dates like `2026-02-30` with `422` rather
  than `500`.
- **Balance age clamping and exact threshold boundaries (`30/31` and `60/61`).**
  For a snapshot dated in the current month (e.g., `2026-05` on `2026-05-15`),
  `(today - _month_end("2026-05")).days` is negative (`-16`); confirm it clamps
  to `0` (`"fresh"`). Verify `30` is `"fresh"`, `31` and `60` are `"aging"`,
  and `61` is `"stale"`, and that `latest_balance` normalizes negative debt
  snapshots via `abs(balance)`.
- **Rounding `completion_pct` never fakes 100%.** If a household has many
  accounts and misses 1 item (`completed_items < total_items`), confirm
  `completion_pct` caps at `99` and `all_caught_up` stays `false`. Also confirm
  an empty database (`0` accounts) returns `all_caught_up: false` and
  `completion_pct: 0`, whereas a non-empty household with all accounts skipped
  and 0 uncategorized target-month transactions returns `all_caught_up: true`
  and `completion_pct: 100`.
- **Uncategorized SQL parity and `target_month` date range.** Verify both
  `target_month_count` and `overall_count` count `NULL`, `''`, and
  `'Uncategorized'` identically to `GET /api/transactions?category=Uncategorized`,
  and use `_month_range(target_month)` (`-01` to `-32`) so `9999-12` never
  breaks.
- **1-click Spending and Net Worth navigation state.** Verify the target-month
  uncategorized jump clears stale `#tx-start-date`/`#tx-end-date`/`#tx-all-dates`
  and sets `#spending-month` + `#tx-category = "Uncategorized"` before
  `showTab('spending')` runs `loadSpendingTab()`, and that the overall jump
  checks `#tx-all-dates` so `buildTransactionQueryParams()` omits `month`.
  Verify the "Update Balance" jump sets `#nw-account` and `#nw-month` so
  `loadNetWorthTab()` preserves them without resetting `#nw-month` to
  `currentMonthStr()`.
- **Cascading deletes & backup/restore safety.** Confirm `checkin_skips` has
  `ON DELETE CASCADE` on `accounts(id)` so `DELETE /api/accounts/{id}` still
  succeeds for skipped empty accounts. Confirm `_REQUIRED_RESTORE_SCHEMA` is
  NOT modified so pre-feature backups still restore cleanly and get empty
  `checkin_skips` / `checkin_dismissals` tables via `init_db(seed_users=False)`.
- **Stale async fetches & XSS safety.** Confirm `loadCheckinCard()` guards
  renders with a monotonic sequence counter (`checkinLoadSeq`), escapes every
  account name/owner/beneficiary with `escapeHtml(...)`, and never interpolates
  user-controlled strings into `onclick` handlers.
- **Zero regression on Spec 014 / existing tests.** Confirm `GET /api/home`,
  `GET /api/accounts`, `GET /api/networth`, and `scripts/seed_demo_db.py` are
  untouched so all existing acceptance tests continue to pass unchanged.
