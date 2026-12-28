# 009: Envelope budgeting with rollover

Issue: #9 · Status: Draft · Planner model: Gemini 4 Neon (google-vertex/gemini-4-neon, high)

## Goal

The household can opt individual budget categories (such as Travel, Gifts, or
Auto) into month-to-month envelope rollover so both unspent surpluses (`+`) and
overspending deficits (`-`) carry into the next month's Available balance, with
a per-category "Reset rollover" action when starting fresh. Viewing a new month
automatically inherits the previous month's budget targets (alongside an
explicit "Copy from previous month" action), and a Budget Totals row summarizes
Budgeted, Rollover, Available, Actual, and Remaining across categories.

## Non-goals

- No changes to the response shapes or existing behavior of `GET /api/categories`,
  `POST /api/categories`, `PATCH /api/categories/{id}`, `DELETE /api/categories/{id}`,
  `GET /api/budgets`, `GET /api/spending/summary`, or `GET /api/home` (keeps all
  existing frozen acceptance tests for #7, #14, and #63 passing unchanged).
- No rollover on income categories (`is_income = 1`), no automatic fund
  transfers between envelopes (rebalancing money from one category to another),
  no rollover caps/ceilings, and no per-category currency (all budget amounts
  and rollover balances are in USD, matching the rest of the dashboard).
- No changes to `scripts/seed_demo_db.py`, `DEFAULT_CATEGORIES`, or the Home
  tab's budget summary card.
- No new top-level navigation tab; all new controls live on the existing
  **Budget** tab (`#tab-budget`).
- No browser test tooling added to the repository.

## Acceptance criteria

"API and data changes" defines the exact validation rules, rollover math,
status codes, response shapes, and database migration. All `/api/budgets*`
endpoints require an authenticated session (`401` when unauthenticated).

### API (stage 3 writes the acceptance tests for these)

1. **Given** an authenticated client on a freshly initialized database, **when**
   it requests `GET /api/budgets/summary?month=2026-03`, **then** the response
   is 200 with `month == "2026-03"`, `previous_month == "2026-02"`,
   `has_saved_budgets is False`, `inherited_from_month is None`,
   `can_copy_from_previous is False`, `copy_source_month is None`, `categories`
   containing all 14 non-income `DEFAULT_CATEGORIES` ordered case-insensitively
   by `category_name` (`COLLATE NOCASE`, tie-broken by `category_name`) and
   excluding `Income`, each item having `rollover_enabled is False`,
   `budgeted == 0.0`, `is_inherited is False`, `inherited_from_month is None`,
   `rollover == 0.0`, `rollover_reset is False`, `available == 0.0`,
   `actual == 0.0`, `remaining == 0.0`, `over is False`, and
   `progress_pct == 0.0`, and `totals` with all numeric fields equal to `0.0`
   and `over is False`. **When** `month` is missing or malformed (`"2026-13"`,
   `"2026-3"`, `"March"`), **then** `GET /api/budgets/summary` returns 422.
   **When** the session cookie is cleared, **then** `GET /api/budgets/summary`,
   `PATCH /api/budgets/rollover/{id}`, `POST /api/budgets/rollover/reset`, and
   `POST /api/budgets/copy-previous` all return 401.

2. **Given** an authenticated client, a default expense category (`"Travel"`),
   a custom expense category (`"Gifts"`, `is_income: false`), the default
   `"Income"` category, and a custom income category (`"Rental Income"`,
   `is_income: true`), **when** it calls
   `PATCH /api/budgets/rollover/{id}` with `{"rollover_enabled": true}` on
   `"Travel"` and `"Gifts"`, **then** both return 200 with
   `rollover_enabled is True`, subsequent `GET /api/budgets/summary?month=2026-03`
   reports `rollover_enabled is True` for both (and `False` for all other
   categories), and toggling `"Travel"` back to `{"rollover_enabled": false}`
   returns 200 and persists `False`. **When** it calls
   `PATCH /api/budgets/rollover/{id}` on `"Income"` or `"Rental Income"`,
   **then** each returns 400 with
   `detail == "Income categories cannot use budget rollover"`. **When** `id`
   does not exist, **then** it returns 404. **When** `rollover_enabled` is
   omitted or `null`, **then** it returns 422. Throughout,
   `GET /api/categories` still returns items with exact keys
   `{"id", "name", "is_income", "is_default"}` and
   `PATCH /api/categories/{travel_id}` still returns 400
   `"Default categories cannot be modified"`.

3. **Given** a household with a checking account and a credit card, `"Travel"`
   and `"Dining"` enabled for rollover (`rollover_enabled: true`), and
   `"Groceries"` left with `rollover_enabled: false`:
   - In `2026-01`, `"Travel"` has a `$200.00` budget and `$50.00` spent (credit
     card charge `+50.00`), `"Dining"` has a `$100.00` budget and `$160.00`
     spent (`-160.00` checking outflow), and `"Groceries"` has a `$300.00`
     budget and `$200.00` spent.
   - In `2026-02`, `"Travel"` has a `$200.00` budget and `$280.00` spent,
     `"Dining"` has a `$100.00` budget and `$30.00` spent, and `"Groceries"`
     has a `$300.00` budget and `$320.00` spent.
   - In `2026-03`, `"Travel"` has a `$0.00` budget (explicit pause) and
     `$50.00` spent, while `"Dining"` has a `$100.00` budget and `$25.00` spent.
   **When** the client queries `GET /api/budgets/summary` for each month,
   **then**:
   - In `2026-01`, `"Travel"` has `rollover == 0.0`, `available == 200.0`,
     `actual == 50.0`, `remaining == 150.0`, `over is False`; `"Dining"` has
     `rollover == 0.0`, `available == 100.0`, `actual == 160.0`,
     `remaining == -60.0`, `over is True`, `progress_pct == 100.0`.
   - In `2026-02`, `"Travel"` carries surplus: `rollover == 150.0`,
     `available == 350.0`, `actual == 280.0`, `remaining == 70.0`,
     `over is False` (even though `actual > budgeted`),
     `progress_pct == 80.0`; `"Dining"` carries overspending:
     `rollover == -60.0`, `available == 40.0`, `actual == 30.0`,
     `remaining == 10.0`, `over is False`, `progress_pct == 75.0`;
     `"Groceries"` (`rollover_enabled: false`) has `rollover == 0.0`,
     `available == 300.0`, `actual == 320.0`, `remaining == -20.0`,
     `over is True`.
   - In `2026-03`, `"Travel"` still carries `rollover == 70.0` despite its
     `$0.00` budget (`available == 70.0`, `actual == 50.0`,
     `remaining == 20.0`, `over is False`); `"Dining"` carries
     `rollover == 10.0` (`available == 110.0`, `actual == 25.0`,
     `remaining == 85.0`).
   - **When** `"Travel"` also had `$500.00` of spending in `2025-12` (before
     its first positive budget in `2026-01`), **then** `2026-01` still reports
     `rollover == 0.0` (pre-budget spending does not leak into rollover).
   - **When** a rollover category's prior overspending exceeds the current
     month's budget so `available < 0` (e.g. `budgeted == 100.0`,
     `rollover == -150.0`, `available == -50.0`, `actual == 0.0`), **then**
     `remaining == -50.0`, `over is True`, and `progress_pct == 100.0` (never
     negative).
   - **When** the client later updates `2026-01`'s `"Travel"` budget from
     `$200.00` to `$250.00`, **then** `GET /api/budgets/summary?month=2026-02`
     immediately reflects `rollover == 200.0` and `available == 400.0`.

4. **Given** a rollover-enabled category `"Travel"` that carried `+$150.00`
   into `2026-02` (with `$200.00` budget and `$100.00` spent in `2026-02`, so
   `2026-03` initially has `rollover == 250.0`, `budgeted == 200.0`,
   `available == 450.0`), **when** the client calls
   `POST /api/budgets/rollover/reset` with
   `{"category_id": travel_id, "month": "2026-03"}`, **then**:
   - The response is 200 with
     `{"category_id": travel_id, "category_name": "Travel", "month": "2026-03", "rollover_reset": true}`.
   - `GET /api/budgets/summary?month=2026-03` reports `"Travel"` with
     `rollover == 0.0`, `rollover_reset is True`, `available == 200.0`; with
     `$120.00` spent in `2026-03`, `remaining == 80.0`.
   - `GET /api/budgets/summary?month=2026-04` (with `$200.00` budget) reports
     `"Travel"` with `rollover == 80.0`, `rollover_reset is False`, and
     `available == 280.0` (rolling forward fresh from `2026-03`, not restoring
     the wiped `$250.00`).
   - `GET /api/budgets/summary?month=2026-02` still reports historical
     `rollover == 150.0` and `rollover_reset is False`.
   - Calling `POST /api/budgets/rollover/reset` a second time for
     `(travel_id, "2026-03")` returns 200 idempotently.
   - Calling `POST /api/budgets/rollover/reset` with an unknown `category_id`
     returns 404, with an income category returns 400, and with an invalid
     `month` returns 422.

5. **Given** saved budgets in `2026-11` (`Groceries: $600`, `Dining: $200`,
   `Utilities: $300`) and no saved budgets in `2026-12` or `2027-01`, **when**
   the client requests `GET /api/budgets/summary?month=2026-12`, **then**:
   - `has_saved_budgets is False`, `inherited_from_month == "2026-11"`,
     `can_copy_from_previous is True`, `copy_source_month == "2026-11"`.
   - `Groceries`, `Dining`, and `Utilities` report `budgeted` of `600.0`,
     `200.0`, and `300.0` respectively with `is_inherited is True` and
     `inherited_from_month == "2026-11"`, while unbudgeted categories report
     `budgeted == 0.0` and `is_inherited is False`.
   - `GET /api/budgets?month=2026-12` still returns `[]` (no rows written on
     `GET`) and `GET /api/home?month=2026-12` still reports `budgeted == 0`
     (unchanged).
   - **When** the client saves `Groceries: $650` in `2026-12` via
     `POST /api/budgets`, **then** `GET /api/budgets/summary?month=2026-12`
     reports `has_saved_budgets is True`, `Groceries` with `budgeted == 650.0`
     and `is_inherited is False`, and `Dining` (`200.0`) and `Utilities`
     (`300.0`) still inheriting (`is_inherited is True`).
   - **When** the client saves `Dining: $0` in `2026-12`, **then** `Dining`
     reports `budgeted == 0.0` and `is_inherited is False` in both `2026-12`
     and `2027-01` (explicit zero stops inheritance).
   - **When** the client requests `GET /api/budgets/summary?month=2026-10`
     (earlier than any saved budget), **then** every category reports
     `budgeted == 0.0` and `is_inherited is False`.

6. **Given** saved budgets in `2026-11` (`Groceries: $600`, `Dining: $200`,
   `Income: $5000`, `Utilities: $0`), **when** the client calls
   `POST /api/budgets/copy-previous` with `{"month": "2026-12"}`, **then**:
   - The response is 200 with
     `{"month": "2026-12", "source_month": "2026-11", "copied_count": 2, "overwrite": true}`
     (excluding `Income` and `$0` `Utilities`).
   - `GET /api/budgets?month=2026-12` returns the saved `Groceries` (`600.0`)
     and `Dining` (`200.0`) rows, and `GET /api/budgets/summary?month=2026-12`
     reports `has_saved_budgets is True` and `is_inherited is False` on both.
   - **When** `2026-12` already has `Groceries: $750` saved and the client
     calls `POST /api/budgets/copy-previous` with
     `{"month": "2026-12", "overwrite": false}` (while `Dining` is unsaved in
     `2026-12`), **then** `copied_count == 1`, `Groceries` remains `$750.0`,
     and `Dining` is saved as `$200.0`; calling again with
     `{"month": "2026-12", "overwrite": true}` updates `Groceries` to `$600.0`
     with `copied_count == 2`.
   - **When** no month before `month` has any positive non-income budget
     (e.g. `{"month": "2026-10"}`), **then** `POST /api/budgets/copy-previous`
     returns 400 with `detail == "No previous month budgets found to copy"`.
   - **When** `month` is malformed, **then** it returns 422.

7. **Given** a multi-currency household (#7) with `HKD` rate `0.128` via
   `PUT /api/fx-rates/HKD`, a USD checking account, an HKD credit card, a
   custom expense category `"Gifts"` (#63, `is_income: false`,
   `rollover_enabled: true`, `$400.00` budget in `2026-02`), and an unbudgeted
   category `"Subscriptions"` with a `$15.99` USD charge in `2026-02`:
   - In `2026-02`, `"Gifts"` has a `1,000 HKD` credit card charge (`$128.00`
     USD), a `-250 HKD` credit card refund (`-$32.00` USD), and a `-$200.00`
     USD checking outflow (`+$200.00` USD), totaling `$296.00` USD spent.
   **When** the client queries `GET /api/budgets/summary?month=2026-02` and
   `2026-03`, **then**:
   - In `2026-02`, `"Gifts"` reports `actual == 296.0`, `remaining == 104.0`,
     matching `GET /api/spending/summary?month=2026-02`, and `totals` equals
     the exact sum of every category row (`totals.budgeted == 400.0`,
     `totals.rollover == 0.0`, `totals.available == 400.0`,
     `totals.actual == 311.99`, `totals.remaining == 88.01`).
   - In `2026-03`, `"Gifts"` inherits `budgeted == 400.0`, carries
     `rollover == 104.0`, and reports `available == 504.0` (and
     `totals.available == totals.budgeted + totals.rollover == 504.0`).
   - **When** `HKD` is updated to `0.13` via `PUT /api/fx-rates/HKD`, **then**
     `2026-02` `"Gifts"` `actual` immediately updates to `297.5`
     (`130.0 - 32.5 + 200.0`) and `2026-03` `"Gifts"` `rollover` updates to
     `102.5`.
   - **When** `"Gifts"` is renamed to `"Holiday Gifts"` via
     `PATCH /api/categories/{id}`, **then** `GET /api/budgets/summary?month=2026-03`
     immediately reports `"Holiday Gifts"` with `rollover_enabled is True`,
     `budgeted == 400.0`, and `rollover == 102.5`.
   - **When** `"Holiday Gifts"` is toggled to `is_income: true` via
     `PATCH /api/categories/{id}`, **then** it is excluded from
     `GET /api/budgets/summary`'s `categories` and `totals`.
   - **When** a second unused custom expense category `"Temp Envelope"` has
     `rollover_enabled: true` and a reset recorded in `2026-03` (and no
     transactions, positive budgets, or rules), **then**
     `DELETE /api/categories/{id}` returns 200 `{"status": "ok"}` and cascades
     out its reset rows cleanly.

8. **Given** an older pre-009 SQLite database file whose `categories` table has
   only `(id, name, is_income)` and which lacks `budget_rollover_resets`,
   **when** `init_db(seed_users=False)` runs (directly or via
   `POST /api/backup/restore`), **then** `categories.rollover_enabled` is added
   with default `0` for all existing categories, `budget_rollover_resets` is
   created, existing budgets and categories remain intact, and
   `GET /api/budgets/summary` succeeds (200); and downloading a backup via
   `GET /api/backup` and restoring it via `POST /api/backup/restore` preserves
   all saved `rollover_enabled` flags and `budget_rollover_resets` rows.

### UI (verified in stage 6 on the running app with demo data)

9. **Given** a signed-in user on the **Budget** tab (`#tab-budget`) viewing a
   demo month that has no saved budgets yet (the current month after
   `seed_demo_db.py`, e.g. `2026-12`, following `2026-11`), **then** without
   retyping any amounts:
   - The table auto-populates the 5 inherited targets from the previous month
     (`Groceries $600`, `Dining $200`, `Utilities $300`, `Transportation $150`,
     `Rent/Mortgage $2,400`), shows the inheritance status banner
     (`#budget-inherit-banner`) naming the source month, and enables the
     `Copy from previous month` button (`#budget-copy-prev-btn`).
   - The **Budget Totals row** (`#budget-totals-row` inside `#budget-tfoot`)
     displays accurate column sums for **Budgeted** (`$3,650.00`),
     **Rollover** (`$0.00`), **Available** (`$3,650.00`), **Actual**, and
     **Remaining**, plus an overall progress bar.

10. **Given** the signed-in user on the **Budget** tab viewing that inherited
    month (`2026-12`), **when** the user toggles **Rollover** ON for `Dining`
    (unspent surplus in `2026-11`) and ON for `Groceries` (overspent by
    `$13.56` in `2026-11`), **then** immediately without a page reload:
    - `Dining` displays a positive green Rollover (`+$...`), increases its
      `Available` and `Remaining`, and reveals its `Reset` button.
    - `Groceries` displays a negative red Rollover (`-$13.56`), lowers its
      `Available` to `$586.44`, and reveals its `Reset` button.
    - The **Budget Totals row** immediately updates `Rollover`, `Available`,
      and `Remaining` to match the new column sums.
    - Reloading the page preserves both enabled Rollover toggles and carried
      balances.

11. **Given** `Dining` (or `Groceries`) showing a non-zero carried Rollover
    balance in `2026-12`, **when** the user clicks its `Reset` button and
    confirms, **then** without reloading the page:
    - That category's `Rollover` immediately becomes `$0.00`, its `Available`
      equals its `Budgeted` amount, a `Reset` indicator appears for that month,
      and the **Budget Totals row** updates to match.
    - Reloading the page preserves the reset in `2026-12`, and switching the
      month picker back to `2026-11` shows `2026-11` unaffected.

12. **Given** the signed-in user on the **Budget** tab viewing `2026-12`,
    **when** the user clicks `Copy from previous month`, **then** the 5
    inherited targets are persisted for `2026-12`, a confirmation toast
    appears, the inheritance banner disappears, and the saved targets persist
    across reload. **When** the user edits a category's budget input (or sets
    it to `0`), **then** it saves via `POST /api/budgets` and immediately
    recalculates `Available`, `Remaining`, `Progress`, and the Totals row.
    **When** the user clicks `+ New Category` and adds a custom expense
    category (e.g. `"Gifts"`), **then** `"Gifts"` immediately appears in the
    Budget table with an editable budget input and a working Rollover toggle.

13. **Given** the signed-in user on the **Budget** tab at mobile viewports
    `393 × 852` and `375 × 812`, **then** `#budget-table thead` is hidden,
    every category renders as a stacked card with clear field labels
    (`Budget`, `Rollover`, `Available`, `Actual`, `Remaining`, `Progress`),
    the **Total** footer (`#budget-totals-row`) renders as a readable stacked
    summary card, over-budget cards keep red styling, all visible inputs and
    action buttons have mobile touch height `>= 44px` and input font size
    `>= 16px`, and `document.documentElement.scrollWidth <= document.documentElement.clientWidth`
    (zero horizontal page overflow). At desktop viewport `1280 × 800`,
    `#budget-table` renders as a multi-column table with visible `<thead>` and
    aligned `<tfoot>` Totals row with zero horizontal page overflow.

## API and data changes

### Database schema and migration (`backend/database.py`)

1. **`categories` table**: add `rollover_enabled INTEGER NOT NULL DEFAULT 0`
   to `SCHEMA`:
   ```sql
   CREATE TABLE IF NOT EXISTS categories (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       name TEXT NOT NULL UNIQUE,
       is_income INTEGER NOT NULL DEFAULT 0,
       rollover_enabled INTEGER NOT NULL DEFAULT 0
   );
   ```
   Add idempotent migration `_migrate_categories_rollover(conn)` called inside
   `init_db(seed_users=...)`:
   ```python
   def _migrate_categories_rollover(conn: sqlite3.Connection) -> None:
       columns = {row["name"] for row in conn.execute("PRAGMA table_info(categories)")}
       if "rollover_enabled" not in columns:
           conn.execute(
               "ALTER TABLE categories ADD COLUMN rollover_enabled INTEGER NOT NULL DEFAULT 0"
           )
   ```
   Keep `_REQUIRED_RESTORE_SCHEMA["categories"]` as `("id", "name", "is_income")`
   in `backend/main.py` so restoring pre-009 backups succeeds and
   `database.init_db(seed_users=False)` runs `_migrate_categories_rollover`
   automatically.

2. **`budget_rollover_resets` table**: add to `SCHEMA` (created automatically
   by `CREATE TABLE IF NOT EXISTS` on both fresh and migrated databases):
   ```sql
   CREATE TABLE IF NOT EXISTS budget_rollover_resets (
       id INTEGER PRIMARY KEY AUTOINCREMENT,
       category_id INTEGER NOT NULL,
       month TEXT NOT NULL,
       reset_at TEXT NOT NULL,
       FOREIGN KEY (category_id) REFERENCES categories (id) ON DELETE CASCADE,
       UNIQUE (category_id, month)
   );
   CREATE INDEX IF NOT EXISTS idx_budget_rollover_resets_cat_month
       ON budget_rollover_resets (category_id, month);
   ```

### Existing endpoints (unchanged contracts)

- `GET /api/categories`, `POST /api/categories`, `PATCH /api/categories/{id}`,
  `DELETE /api/categories/{id}`: **unchanged**. `_category_out` continues to
  emit only `id`, `name`, `is_income`, `is_default`. `DELETE /api/categories/{id}`
  does not treat `rollover_enabled` or `budget_rollover_resets` as deletion
  blockers; `ON DELETE CASCADE` cleans up `budget_rollover_resets` rows.
- `GET /api/budgets`: **unchanged** (returns raw rows from `budgets`).
- `POST /api/budgets`: keep response model `BudgetOut` and HTTP `200` status
  unchanged; guard `amount` on `BudgetIn` with
  `Field(..., ge=0, allow_inf_nan=False)`.
- `GET /api/home` and `GET /api/spending/summary`: **unchanged**.

### New Pydantic models (`backend/main.py`)

- `BudgetRolloverPatch(BaseModel)`:
  - `rollover_enabled: bool`
- `BudgetRolloverOut(BaseModel)`:
  - `category_id: int`
  - `category_name: str`
  - `rollover_enabled: bool`
- `BudgetRolloverResetIn(BaseModel)`:
  - `category_id: int`
  - `month: str = Field(..., pattern=_MONTH_PATTERN, description="YYYY-MM")`
- `BudgetRolloverResetOut(BaseModel)`:
  - `category_id: int`
  - `category_name: str`
  - `month: str`
  - `rollover_reset: bool`
- `BudgetCopyPreviousIn(BaseModel)`:
  - `month: str = Field(..., pattern=_MONTH_PATTERN, description="YYYY-MM")`
  - `overwrite: bool = True`
- `BudgetCopyPreviousOut(BaseModel)`:
  - `month: str`
  - `source_month: str`
  - `copied_count: int`
  - `overwrite: bool`
- `BudgetEnvelopeCategoryOut(BaseModel)`:
  - `category_id: int`
  - `category_name: str`
  - `rollover_enabled: bool`
  - `budgeted: float`
  - `is_inherited: bool`
  - `inherited_from_month: Optional[str] = None`
  - `rollover: float`
  - `rollover_reset: bool`
  - `available: float`
  - `actual: float`
  - `remaining: float`
  - `over: bool`
  - `progress_pct: float`
- `BudgetEnvelopeTotalsOut(BaseModel)`:
  - `budgeted: float`
  - `rollover: float`
  - `available: float`
  - `actual: float`
  - `remaining: float`
  - `over: bool`
  - `progress_pct: float`
- `BudgetSummaryOut(BaseModel)`:
  - `month: str`
  - `previous_month: str`
  - `has_saved_budgets: bool`
  - `inherited_from_month: Optional[str] = None`
  - `can_copy_from_previous: bool`
  - `copy_source_month: Optional[str] = None`
  - `categories: list[BudgetEnvelopeCategoryOut]`
  - `totals: BudgetEnvelopeTotalsOut`

### Core computation rules (`backend/main.py`)

Let `month` be the requested `YYYY-MM` and `prev_month = _shift_month(month, -1)`.

1. **Categories queried**:
   `SELECT id, name, rollover_enabled FROM categories WHERE is_income = 0 ORDER BY name COLLATE NOCASE, name`.
2. **Effective budget lookup** `_effective_budget(saved_by_cat, cat_id, m) -> tuple[float, bool, Optional[str]]`:
   - `saved_by_cat[cat_id]` holds sorted `(saved_month, _cents(amount))` pairs
     from `budgets WHERE month <= month`.
   - If an entry exists with `saved_month == m`: return
     `(amount, False, None)`.
   - Otherwise find the latest entry with `saved_month < m`:
     - If found and `amount > 0`: return `(amount, True, saved_month)`.
     - Otherwise return `(0.0, False, None)`.
3. **USD spending per `(month_str, category_name)`**:
   - Determine the earliest month `earliest_needed` across all rollover-enabled
     categories' start months (or `month` if no rollover-enabled category needs
     earlier history).
   - Run **one** query over `transactions t JOIN accounts a ON a.id = t.account_id`
     for `t.date >= f"{earliest_needed}-01" AND t.date < f"{month}-32"`, load
     `rates = _fx_rate_map(conn)`, and accumulate per `(t.date[:7], t.category)`:
     ```python
     cur = r["currency"] or "USD"
     amt_usd = _convert_usd(r["amount"], cur, rates)
     spent_usd = amt_usd if r["account_type"] == "credit" else -amt_usd
     ```
   - Round each `(m, cat_name)` bucket with `_cents(...)`. This matches
     `GET /api/spending/summary`'s `spent` formula identically for USD and
     non-USD accounts.
4. **Rollover calculation for category `c` entering `month`**:
   - `rollover_reset = (c.id, month)` exists in `budget_rollover_resets`.
   - If `not c.rollover_enabled` or `rollover_reset`: `rollover = 0.0`.
   - Otherwise:
     - `first_positive_month` = earliest saved month `<= month` for `c.id` with
       `_cents(amount) > 0`. If `None` or `first_positive_month >= month`:
       `rollover = 0.0`.
     - Else find `latest_reset` = latest reset month `<= month` for `c.id`
       (from `budget_rollover_resets`).
     - `start_month = max(first_positive_month, latest_reset)` if
       `latest_reset` is not `None` else `first_positive_month`.
     - Walk `k` from `start_month` up to `_shift_month(month, -1)` inclusive
       starting from `carry = 0.0`:
       - `b_k, _, _ = _effective_budget(saved_by_cat, c.id, k)`
       - `s_k = spent_by_month_cat.get((k, c.name), 0.0)`
       - `carry = _cents(b_k + carry - s_k)`
       - (Optimization for far-future queries: once `k` passes the latest
         budget or transaction month for `c`, `s_k == 0.0` and `b_k` is
         constant, so the remaining `n` months before `month` can be added in
         O(1) as `carry = _cents(carry + n * b_k)`.)
     - `rollover = carry`.
5. **Derived row & totals fields**:
   - `available = _cents(budgeted + rollover)`
   - `actual = spent_by_month_cat.get((month, c.name), 0.0)`
   - `remaining = _cents(available - actual)`
   - `has_envelope = (budgeted > 0) or (rollover != 0)`
   - `over = has_envelope and (remaining < 0)`
   - `progress_pct`:
     - `0.0` if `not has_envelope`
     - `100.0 if remaining < 0 else 0.0` if `available <= 0`
     - `round(max(0.0, min((actual / available) * 100.0, 100.0)), 1)` if
       `available > 0`
   - `totals`: sum `budgeted`, `rollover`, `available`, `actual`, `remaining`
     across all items in `categories` (each wrapped in `_cents(...)`), and
     compute `totals.over` and `totals.progress_pct` with the exact same helper.

### New endpoints (`backend/main.py`)

- **`GET /api/budgets/summary`** (`response_model=BudgetSummaryOut`, status 200):
  - Query param: `month: str = Query(..., pattern=_MONTH_PATTERN)`.
  - Pure read-only (never inserts or modifies rows).
  - Returns `BudgetSummaryOut`.
- **`PATCH /api/budgets/rollover/{category_id}`** (`response_model=BudgetRolloverOut`, status 200):
  - 404 `"Category not found"` if missing; 400
    `"Income categories cannot use budget rollover"` if `is_income == 1`.
  - Persists `categories.rollover_enabled = int(body.rollover_enabled)` and
    returns `BudgetRolloverOut`.
- **`POST /api/budgets/rollover/reset`** (`response_model=BudgetRolloverResetOut`, status 200):
  - 404 `"Category not found"` if missing; 400
    `"Income categories cannot use budget rollover"` if `is_income == 1`;
    422 on invalid `month`.
  - Upserts `(category_id, month, now_utc)` in `budget_rollover_resets` and
    returns `BudgetRolloverResetOut(rollover_reset=True)`.
- **`POST /api/budgets/copy-previous`** (`response_model=BudgetCopyPreviousOut`, status 200):
  - Computes effective budgets in `prev_month = _shift_month(body.month, -1)`
    for all non-income categories (`is_income = 0`).
  - Filters to categories with `effective_budget > 0` and records
    `source_month` as the latest saved month `<= prev_month` among them.
  - If none exist, raises 400 `"No previous month budgets found to copy"`.
  - Inserts into `budgets (category_id, month, amount)` using
    `ON CONFLICT (category_id, month) DO UPDATE SET amount = excluded.amount`
    when `body.overwrite` is `True`, or `ON CONFLICT DO NOTHING` when `False`
    (counting actually written rows in `copied_count`).
  - Returns `BudgetCopyPreviousOut`.

## UI changes

All changes are in `frontend/index.html` inside the **Budget** tab
(`#tab-budget`) and its CSS/JS.

### 1. Controls bar & inheritance banner (`#tab-budget`)

- In `.budget-controls-row`, group the action buttons in `.budget-actions`:
  - `<button type="button" class="btn secondary" id="budget-copy-prev-btn" onclick="copyPreviousMonthBudgets()">Copy from previous month</button>`
    (disabled when `can_copy_from_previous` is `false`).
  - Existing `<button type="button" class="btn secondary" id="budget-new-category-btn">+ New Category</button>`.
- Add `<div id="budget-inherit-banner" class="budget-inherit-banner" hidden></div>`
  immediately below `.budget-controls-row`:
  - When `!data.has_saved_budgets && data.inherited_from_month`: displays
    `Showing auto-inherited budget targets from ${data.inherited_from_month}. Edit any amount or click "Copy from previous month" to save them for ${month}.`
  - When `data.has_saved_budgets && data.inherited_from_month`: displays
    `Unedited categories inherit targets from ${data.inherited_from_month}.`
  - Hidden when `data.inherited_from_month` is `null`.

### 2. Envelope Budget table (`#budget-table`)

- Keep `<table id="budget-table" class="mobile-cards-table">` unchanged in ID
  and class so mobile stacked-card styles and Spec 008 acceptance tests keep
  working.
- Update `<thead>` to 7 columns:
  `Category`, `Budgeted`, `Rollover`, `Available`, `Actual`, `Remaining`,
  `Progress`.
- Update `loadBudgetTab()` to fetch a single endpoint:
  `GET /api/budgets/summary?month=${month}`.
- Render each category row `<tr class="${row.over ? 'budget-row over' : 'budget-row'}">`
  in `<tbody id="budget-tbody">` with explicit `data-label` attributes
  (preserving `"Category"`, `"Budget"`, `"Actual"`, and `"Progress"` verbatim
  for Spec 008 compatibility, plus `"Rollover"`, `"Available"`, `"Remaining"`):
  1. `<td data-label="Category">` — `escapeHtml(row.category_name)` (plus a
     subtle muted `Inherited` badge when `row.is_inherited`).
  2. `<td data-label="Budget">` —
     `<input type="number" class="budget-amount-input ${row.is_inherited ? 'inherited' : ''}" step="0.01" min="0" value="${row.budgeted ? row.budgeted.toFixed(2) : ''}" placeholder="0.00" onchange="saveBudget(${row.category_id}, '${month}', this.value)">`.
  3. `<td data-label="Rollover" class="budget-rollover-cell">` — flex container
     with:
     - Checkbox toggle `<input type="checkbox" class="budget-rollover-checkbox" ... onchange="toggleBudgetRollover(${row.category_id}, this.checked)">` with accessible `aria-label`.
     - Signed amount span when `row.rollover_enabled` (`+$73.85` green
       `.budget-val-pos`, `-$13.56` red `.budget-val-neg`, `$0.00` muted) or
       muted `Off` when disabled.
     - When `row.rollover_enabled && row.rollover !== 0`:
       `<button type="button" class="btn-link budget-reset-btn" onclick="resetBudgetRollover(${row.category_id}, '${month}')">Reset</button>`.
     - When `row.rollover_enabled && row.rollover === 0 && row.rollover_reset`:
       muted badge `<span class="budget-reset-badge">Reset</span>`.
  4. `<td data-label="Available">` — formatted USD (red when `row.available < 0`).
  5. `<td data-label="Actual">` — formatted USD (e.g. `$126.15`, `-$20.00` for
     net refund).
  6. `<td data-label="Remaining">` — formatted USD (green when
     `row.remaining > 0 && (row.budgeted > 0 || row.rollover !== 0)`, red when
     `row.over`).
  7. `<td data-label="Progress" class="budget-progress-cell">` — existing
     `.progress-track` / `.progress-fill ${row.over ? 'over' : ''}` using
     `row.progress_pct`.

### 3. Budget Totals footer (`<tfoot id="budget-tfoot">`)

- Add `<tfoot id="budget-tfoot"></tfoot>` inside `#budget-table`.
- Render `<tr id="budget-totals-row" class="budget-totals-row ${totals.over ? 'over' : ''}">`
  summarizing `Total`, `Budgeted` (`data-label="Budgeted"`), `Rollover`
  (`data-label="Rollover"`), `Available` (`data-label="Available"`), `Actual`
  (`data-label="Actual"`), `Remaining` (`data-label="Remaining"`), and
  `Progress` (`data-label="Progress" class="budget-progress-cell"`).
- Clear `#budget-tfoot` when loading, empty, or on error (and update `colspan`
  on empty/loading/error rows from `4` to `7`).

### 4. Client handlers & mobile responsive CSS (`@media (max-width: 639px)`)

- `saveBudget(categoryId, month, amount)`: treat trimmed empty string `""` as
  `0`; reject negative or `NaN` values with a toast and reload to restore;
  POST `/api/budgets` and await `loadBudgetTab()`.
- `toggleBudgetRollover(categoryId, enabled)`: call
  `PATCH /api/budgets/rollover/${categoryId}` with
  `{ rollover_enabled: !!enabled }`, show toast, and await `loadBudgetTab()`.
- `resetBudgetRollover(categoryId, month)`: confirm with user, call
  `POST /api/budgets/rollover/reset` with
  `{ category_id: categoryId, month }`, show toast, and await `loadBudgetTab()`.
- `copyPreviousMonthBudgets()`: if `has_saved_budgets` is `true`, confirm
  before overwriting; call `POST /api/budgets/copy-previous` with
  `{ month, overwrite: true }`, show toast naming count and `source_month`,
  and await `loadBudgetTab()`.
- Inside `@media (max-width: 639px)`:
  - Style `#budget-table tfoot` as `display: block; width: 100%; margin-top: 0.75rem;`
    and `#budget-table tfoot tr` as a stacked summary card matching
    `.mobile-cards-table tbody tr` (with bold header cell `td:first-child` and
    `td[data-label]::before` labels).
  - Ensure `.budget-rollover-toggle` and `.budget-reset-btn` meet `>= 44px`
    touch-target height, `.budget-actions` wraps cleanly with full-width or
    touch-sized buttons, and `.budget-rollover-cell` wraps cleanly at `375px`
    without horizontal overflow.

## Planner's choices the owner can change

1. **Per-category read-only auto-inheritance on `GET` (rather than auto-saving
   rows on view or dropping inheritance after editing one category).** Viewing
   an empty month inherits each category's most recent prior saved target
   without mutating SQLite on `GET`, and editing one category in that month
   keeps the remaining categories' inherited targets visible until saved or
   explicitly zeroed (`$0`). The other choice is auto-inserting copied
   `budgets` rows on `GET`, or clearing all inherited targets the moment any
   single category is edited.
2. **Rollover accumulates starting from a category's first positive saved
   budget (`ROUND(amount, 2) > 0`).** Historical spending from months before a
   category was ever budgeted does not create phantom negative rollover when
   rollover is enabled, while setting a later month's budget to `$0` pauses new
   contributions without losing the carried balance. The other choice is
   tracking a `rollover_since_month` column so rollover only starts from the
   month the user flipped the toggle on.
3. **Rollover resets are persisted per `(category_id, month)` in
   `budget_rollover_resets`.** Resetting a category in March zeroes March's
   carried balance and starts April fresh from March's ending balance while
   leaving February's historical rollover intact. The other choice is a single
   `rollover_reset_month` column on `categories`, which would overwrite older
   reset markers if a category is reset in multiple months.
4. **Dedicated `/api/budgets/*` endpoints keep `GET /api/categories`,
   `GET /api/budgets`, and `GET /api/home` unchanged.** This preserves full
   backwards compatibility with #7, #14, and #63 (whose tests assert exact keys
   and dicts on `GET /api/categories` and `GET /api/home`) and lets default
   categories like `Travel` opt in to rollover without relaxing #63's
   read-only guard on `PATCH /api/categories/{id}`. The other choice is
   extending `GET /api/home`'s `budget` payload with rollover-adjusted
   `available` balances and updating the Home overview card and tests.
5. **The Budget Totals row sums all displayed non-income categories (including
   unbudgeted categories that have spending).** Every footer total equals the
   exact sum of the visible column above it (`Available = Budgeted + Rollover`
   and `Remaining = Available - Actual`). The other choice is totaling only
   categories that have a non-zero budget or rollover balance.
6. **`POST /api/budgets/copy-previous` defaults to `overwrite: true` and copies
   the previous month's positive effective targets.** This works even across an
   untouched intermediate month and avoids writing `$0` rows for unbudgeted
   categories. The other choice is defaulting to `overwrite: false` (fill only
   missing categories) or requiring saved rows strictly in `M - 1`.

## Risks for the reviewer

- **Breaking frozen Spec 063, Spec 014, Spec 007, or Spec 008 acceptance tests.**
  `test_063` asserts exact keys `{"id", "name", "is_income", "is_default"}` on
  `GET /api/categories` and `400` on `PATCH /api/categories/{id}` for defaults.
  `test_014` and `test_007` assert exact dict equality on `GET /api/home`'s
  `budget` field. `test_008` statically asserts `#budget-table` has class
  `mobile-cards-table` and `loadBudgetTab` emits `data-label` values
  `"Category"`, `"Budget"`, `"Actual"`, and `"Progress"`. Do not alter
  `CategoryOut`, `GET /api/home`, or those four `data-label` strings.
- **Pre-budget spending leaking into rollover.** Accumulating transactions from
  months before a category's first positive saved budget (`ROUND(amount, 2) > 0`)
  dumps months of unbudgeted spending as huge negative rollover as soon as the
  user turns rollover on. Conversely, once a category has a positive saved
  budget in an earlier month, a later explicit `$0` budget month MUST still
  participate in the rollover chain.
- **Dropping inherited budgets after a single inline edit.** If inheritance is
  only evaluated when the whole month has zero rows in `budgets`, editing one
  category in an inherited month makes every other inherited category vanish to
  `$0`. Compute inheritance per category, with an explicit `$0` row stopping
  inheritance cleanly.
- **Negative `available` progress-bar math and `-0.0` drift.** When prior
  overspending pushes `available <= 0`, dividing `actual / available` produces
  a negative percentage or `ZeroDivisionError`. Guard `available <= 0` so
  `progress_pct` is `100.0` when `remaining < 0` and `0.0` otherwise, and wrap
  every monetary figure with `_cents(...)` to prevent `-0.0` and cent-rounding
  mismatch between row sums and `totals`.
- **Multi-currency sign & FX conversion mismatch.** `actual` in the rollover
  chain MUST apply `_convert_usd(amount, currency, rates)` and the account-type
  sign rule (`amt_usd if account_type == "credit" else -amt_usd`) identically
  to `GET /api/spending/summary` for every historical month in the chain, not
  only the requested month.
- **Foreign-key failure on custom category delete & restore migration safety.**
  `budget_rollover_resets.category_id` MUST declare `ON DELETE CASCADE` so
  `DELETE /api/categories/{id}` succeeds on an unused custom category that was
  toggled or reset. Do not add `rollover_enabled` or `budget_rollover_resets`
  to `_REQUIRED_RESTORE_SCHEMA`, so older backups restore cleanly and migrate
  forward via `init_db(seed_users=False)`.
- **Mobile `<tfoot>` overflow at 375px / 393px.** `.mobile-cards-table` CSS
  currently only converts `tbody` (not `tfoot`) into stacked block cards.
  Without explicit `@media (max-width: 639px)` rules for `#budget-table tfoot`,
  the 7-column totals row overflows horizontally on narrow phones.
- **Far-future month performance.** A naive month-by-month loop from `2026-01`
  to `9999-12` would iterate ~95,000 times per category; fast-forward empty
  months past the latest budget/transaction month in O(1).
