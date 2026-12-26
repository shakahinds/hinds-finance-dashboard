# 020: Net worth page with account balances and change

Issue: #20 · Status: Draft · Planner model: Gemini Neon (High) (gemini-4-neon-high)

## Goal

The Net Worth tab shows the household's complete balance sheet the way Empower
does: every account listed under Assets (in collapsible type sub-groups with
subtotals) and Debts / Liabilities, each with its latest balance, last-updated
month (flagging stale balances over 60 days old), and dollar/percent change over
the chosen date range. Carry-forward snapshot math eliminates artificial chart
cliffs when an account skips a month and guarantees that Net Worth and Home
totals agree to the cent, while the chart starts its Y-axis at `$0` by default
with an optional "Zoom to range" toggle.

## Non-goals

- No database schema changes and no migrations. Snapshots continue to be stored
  by `YYYY-MM` in `net_worth_snapshots`; staleness is computed from snapshot
  month without adding a timestamp column.
- No new tabs and no changes to Home, Spending, Budget, Investments, Rental, or
  Retirement. `GET /api/home` is untouched; `GET /api/networth` continues to
  agree with it to the cent.
- No changes to the Insurance card, Update Account Balance form, or Manage
  Accounts table on the Net Worth tab (other than their vertical position below
  the new Accounts card).
- No changes to `POST /api/networth`, `GET /api/accounts`, or
  `GET /api/accounts/missing-snapshot`.
- No inline editing of account balances inside the Accounts list rows (balances
  are still saved through the Update Account Balance form).
- No per-account sparklines, net worth asset/liability stacked area chart, or
  multi-series overlay on the chart.
- No global money-format overhaul across other tabs (#21 owns unified
  formatting and layout).
- No changes to `scripts/seed_demo_db.py` or browser test tooling.

## Acceptance criteria

Terms used below:

- `C` is the calendar month of the server's local date (`date.today()`), as
  `YYYY-MM`. `L` is the month before `C`.
- `month_end(m)` is the last calendar day of `YYYY-MM` month `m` (e.g.,
  `2026-02-28`, `2026-11-30`).
- **Liabilities** are accounts with `type` in `{"credit", "loan"}`. Every other
  account type (`checking`, `savings`, `investment`, `retirement`,
  `real_estate`, `529`, `insurance`) is an **asset**.
- **Display balance** of a snapshot `s`: for an asset, `round(s.balance, 2)`;
  for a liability, `round(abs(s.balance), 2)` (amount owed, always `>= 0`). A
  liability always lowers net worth by `abs(s.balance)`, regardless of the sign
  saved in `net_worth_snapshots`.
- **Carry-forward at month `m`**: for each account, its latest snapshot with
  `snapshot.month <= m`. Accounts with no snapshot `<= m` are omitted from the
  sum at `m`. Totals use `net_worth_totals` in `ORDER BY n.month, a.name` order
  so `GET /api/networth` and `GET /api/home` agree to the cent.
- **Staleness reference date** `ref_date`: `date.today()` when `end_month` is
  omitted, or `min(date.today(), month_end(end_month))` when `end_month` is
  provided. A snapshot in month `m` is stale (`is_stale: true`) iff
  `(ref_date - month_end(m)).days > 60`. An account with `needs_snapshot: true`
  always has `is_stale: false`.

"API and data changes" has the exact response shape and rules. "Test setup" has
the households the criteria name.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an empty database (no accounts, no snapshots), **when** a
   signed-in client requests `GET /api/networth` and
   `GET /api/networth?start_month=2025-01&end_month=2025-12`, **then** both
   return 200 with `totals == {"assets": 0.0, "liabilities": 0.0,
   "net_worth": 0.0}`, `accounts == []`, `asset_groups == []`,
   `net_worth_by_month == []`, `snapshots == []`, `by_type == []`, and
   `change` having `start_assets`, `start_liabilities`, `start_net_worth`,
   `assets_change`, `assets_change_pct`, `liabilities_change`,
   `liabilities_change_pct`, `net_worth_change`, `net_worth_change_pct`, and
   `as_of_month` all `null`. **When** the session cookie is cleared, **then**
   `GET /api/networth` returns 401.
2. **Given** invalid query parameters on `GET /api/networth` —
   `start_month=2026-13`, `end_month=March`, `month=2026-1`,
   `start_month=2026-06&end_month=2026-01`, or
   `month=2026-03&start_month=2026-01` — **then** each request returns 422.
3. **Given** the Balances household, **when**
   `GET /api/networth?start_month=2025-12&end_month=2026-02` is requested,
   **then**:
   - `totals` is `{"assets": 588500.0, "liabilities": 21000.0,
     "net_worth": 567500.0}`, and `totals.net_worth` equals
     `GET /api/home` `net_worth.total`;
   - `change` is:

     ```json
     {
       "start_month": "2025-12",
       "end_month": "2026-02",
       "as_of_month": "2026-02",
       "start_assets": 565000.0,
       "start_liabilities": 22000.0,
       "start_net_worth": 543000.0,
       "assets_change": 23500.0,
       "assets_change_pct": 4.2,
       "liabilities_change": -1000.0,
       "liabilities_change_pct": -4.5,
       "net_worth_change": 24500.0,
       "net_worth_change_pct": 4.5
     }
     ```

   - `net_worth_by_month` carries forward skipped accounts with no artificial
     cliff and equals:

     ```json
     [
       {"month": "2025-12", "net_worth": 543000.0},
       {"month": "2026-01", "net_worth": 556500.0},
       {"month": "2026-02", "net_worth": 567500.0}
     ]
     ```

4. **Given** the Balances household, **when**
   `GET /api/networth?start_month=2025-12&end_month=2026-02` is requested,
   **then** `asset_groups` lists the five groups in exact order `cash`,
   `investments`, `retirement`, `property`, `other` with:
   - `{"key": "cash", "label": "Cash", "total": 17000.0, "start_total": 15000.0, "change_amount": 2000.0, "change_pct": 13.3, "account_count": 2}`
   - `{"key": "investments", "label": "Investments / Brokerage", "total": 53000.0, "start_total": 50000.0, "change_amount": 3000.0, "change_pct": 6.0, "account_count": 2}`
   - `{"key": "retirement", "label": "Retirement", "total": 108000.0, "start_total": 100000.0, "change_amount": 8000.0, "change_pct": 8.0, "account_count": 1}`
   - `{"key": "property", "label": "Property / Real Estate", "total": 400000.0, "start_total": 400000.0, "change_amount": 0.0, "change_pct": 0.0, "account_count": 1}`
   - `{"key": "other", "label": "Other", "total": 10500.0, "start_total": 0.0, "change_amount": 10500.0, "change_pct": null, "account_count": 2}`
   and the sum of `total` across `asset_groups` equals `totals.assets`.
5. **Given** the Balances household, **when**
   `GET /api/networth?start_month=2025-12&end_month=2026-02` is requested,
   **then** `accounts` contains all 10 accounts with these exact fields (by
   `account_name`):
   - `Checking`: `is_liability: false`, `asset_group: "cash"`, `balance: 12000.0`, `month: "2026-02"`, `needs_snapshot: false`, `is_stale: false`, `start_balance: 10000.0`, `start_month: "2025-11"`, `change_amount: 2000.0`, `change_pct: 20.0`.
   - `Savings`: `is_liability: false`, `asset_group: "cash"`, `balance: 5000.0`, `month: "2025-12"`, `needs_snapshot: false`, `is_stale: false` (59 days old on 2026-02-28), `start_balance: 5000.0`, `start_month: "2025-12"`, `change_amount: 0.0`, `change_pct: 0.0`.
   - `Brokerage`: `is_liability: false`, `asset_group: "investments"`, `balance: 53000.0`, `month: "2026-02"`, `needs_snapshot: false`, `is_stale: false`, `start_balance: 50000.0`, `start_month: "2025-12"`, `change_amount: 3000.0`, `change_pct: 6.0`.
   - `Unfunded Brokerage`: `is_liability: false`, `asset_group: "investments"`, `balance: null`, `month: null`, `needs_snapshot: true`, `is_stale: false`, `start_balance: null`, `start_month: null`, `change_amount: null`, `change_pct: null`.
   - `401(k)`: `is_liability: false`, `asset_group: "retirement"`, `balance: 108000.0`, `month: "2026-02"`, `needs_snapshot: false`, `is_stale: false`, `start_balance: 100000.0`, `start_month: "2025-12"`, `change_amount: 8000.0`, `change_pct: 8.0`.
   - `Home`: `is_liability: false`, `asset_group: "property"`, `balance: 400000.0`, `month: "2025-06"`, `needs_snapshot: false`, `is_stale: true` (243 days old on 2026-02-28), `start_balance: 400000.0`, `start_month: "2025-06"`, `change_amount: 0.0`, `change_pct: 0.0`.
   - `Kids 529`: `is_liability: false`, `asset_group: "other"`, `balance: 8000.0`, `month: "2026-01"`, `needs_snapshot: false`, `is_stale: false`, `start_balance: null`, `start_month: null`, `change_amount: null`, `change_pct: null` (no snapshot on or before `2025-12`).
   - `Whole Life`: `is_liability: false`, `asset_group: "other"`, `balance: 2500.0`, `month: "2026-02"`, `needs_snapshot: false`, `is_stale: false`, `start_balance: 0.0`, `start_month: "2025-12"`, `change_amount: 2500.0`, `change_pct: null` (start balance is 0).
   - `Card`: `is_liability: true`, `asset_group: null`, `balance: 1500.0`, `month: "2026-02"`, `needs_snapshot: false`, `is_stale: false`, `start_balance: 2000.0`, `start_month: "2025-12"`, `change_amount: -500.0`, `change_pct: -25.0` (normalized from `-2000` to positive owed `2000`, debt fell by `$500`).
   - `Car Loan`: `is_liability: true`, `asset_group: null`, `balance: 19500.0`, `month: "2026-01"`, `needs_snapshot: false`, `is_stale: false`, `start_balance: 20000.0`, `start_month: "2025-12"`, `change_amount: -500.0`, `change_pct: -2.5`.
6. **Given** the Balances household, **when**
   `GET /api/networth?start_month=2025-10&end_month=2026-02` is requested (where
   `2025-10` has no snapshot of its own, only `Home` carried from `2025-06`),
   **then** `net_worth_by_month[0]` is `{"month": "2025-10", "net_worth": 400000.0}`,
   `net_worth_by_month[-1]` is `{"month": "2026-02", "net_worth": 567500.0}`,
   and `change.start_net_worth` is `400000.0`, `change.net_worth_change` is
   `167500.0`, `change.net_worth_change_pct` is `41.9`.
7. **Given** the Balances household, **when**
   `GET /api/networth?start_month=2025-01&end_month=2026-02` is requested (no
   snapshot exists on or before `2025-01`), **then** `totals.net_worth` is
   `567500.0`, `change.start_net_worth`, `change.net_worth_change`, and
   `change.net_worth_change_pct` are all `null`, every account has
   `start_balance: null`, `change_amount: null`, `change_pct: null`, and
   `net_worth_by_month[0]` is `{"month": "2025-06", "net_worth": 400000.0}`.
8. **Given** a household with Checking `5000` and Card `5000` in `2026-01`
   (net worth `0.0`), and Checking `8000` and Card `5000` in `2026-02` (net
   worth `3000.0`), **when**
   `GET /api/networth?start_month=2026-01&end_month=2026-02` is requested,
   **then** `change.start_net_worth` is `0.0`, `change.net_worth_change` is
   `3000.0`, and `change.net_worth_change_pct` is `null`. **Given** a household
   with Checking `5000` and Loan `15000` in `2026-01` (net worth `-10000.0`),
   and Checking `7000` and Loan `12000` in `2026-02` (net worth `-5000.0`),
   **when** `GET /api/networth?start_month=2026-01&end_month=2026-02` is
   requested, **then** `change.start_net_worth` is `-10000.0`,
   `change.net_worth_change` is `5000.0`, and `change.net_worth_change_pct` is
   `50.0` (positive sign matching the improvement).
9. **Given** one account with a single snapshot (`2026-05`: `10000.0`),
   **when** `GET /api/networth` (no params) or
   `GET /api/networth?start_month=2026-05&end_month=2026-05` is requested,
   **then** `totals.net_worth` is `10000.0`, `change.start_net_worth`,
   `change.net_worth_change`, and `change.net_worth_change_pct` are `null`, and
   the account has `change_amount: null` and `change_pct: null`.
10. **Given** one investment account with a single snapshot in `2024-01`
    (`9000.0`), **when** the legacy exact-month parameter
    `GET /api/networth?month=2025-06` is requested, **then** the account still
    has `balance: null`, `month: null`, `needs_snapshot: true`,
    `is_stale: false`, and `totals.net_worth` is `0.0` (preserving exact-month
    query behavior).
11. **Given** a database filled by `scripts/seed_demo_db.py`, **when** queried
    with:
    - no params (All Time): `totals` is `{"assets": 2165650.0,
      "liabilities": 311800.0, "net_worth": 1853850.0}`, matching
      `GET /api/home` `net_worth.total`; `change.net_worth_change` is
      `73800.0` (matching `GET /api/home` `net_worth.change_12m`) and
      `change.net_worth_change_pct` is `4.1`; `asset_groups` contains exactly
      the 4 keys `["cash", "investments", "retirement", "property"]` (no empty
      `other` group) whose totals sum to `2165650.0`; `unvested_equity_value`
      is `70000.0`; `Alex RSU Plan` has `asset_group: "investments"`,
      `needs_snapshot: true`, `balance: null`, `is_stale: false`,
      `change_amount: null`; and all 7 accounts with snapshots have
      `is_stale: false`;
    - `start_month=<C-12>&end_month=<C>` (1 Year): `totals.net_worth` is
      `1853850.0`, `change.net_worth_change` is `67650.0`,
      `change.net_worth_change_pct` is `3.8`, and `net_worth_by_month` has 12
      entries starting at `C-12` (`1786200.0`) and ending at `L` (`1853850.0`);
    - `start_month=<L-1>&end_month=<L>` (Last Month): `totals.net_worth` is
      `1853850.0`, `change.net_worth_change` is `6150.0` (matching
      `GET /api/home` `net_worth.change_1m`), and
      `change.net_worth_change_pct` is `0.3`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on
port 8120, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a
criterion says otherwise.

12. **Given** the demo database, **when** the user opens the Net Worth tab,
    **then** the default range `1 Year` is selected in the range control near
    the top of the tab, and the summary header displays Total Assets
    `$2,165,650.00` with `+$67,650.00 (+3.2%)` in green, Total Liabilities
    `$311,800.00` with `$0.00 (0.0%)`, and Net Worth `$1,853,850.00` (matching
    Home's net worth figure) with `+$67,650.00 (+3.8%)` in green and the
    unvested equity comp note `+ $70,000.00 in unvested equity comp (not
    included)`.
13. **Then** the Net Worth Over Time chart Y-axis starts at `$0` by default
    (`scales.y.min === 0` or first tick `$0`) with the `"Zoom to range"`
    toggle unchecked beside the chart controls. **When** the user enables
    `"Zoom to range"`, **then** the chart redraws with the Y-axis zoomed above
    `$0` around the plotted values (around `$1.78M`–`$1.86M`). **When** the
    user disables `"Zoom to range"`, **then** the Y-axis returns to `$0`.
14. **Then** the Accounts card replaces the old flat "Breakdown by Account
    Type" table and shows two top-level sections: **Assets** (`$2,165,650.00`)
    and **Debts / Liabilities** (`$311,800.00`). Under Assets, the four
    non-empty sub-groups (`Cash` `$18,000.00`, `Investments / Brokerage`
    `$400,900.00`, `Retirement` `$896,750.00`, `Property / Real Estate`
    `$850,000.00`) are expanded by default; clicking a sub-group header
    collapses its account rows and clicking it again re-expands them. Under
    `Investments / Brokerage`, `Alex RSU Plan` shows a `"No balance on file"`
    badge and `—` for last updated and change. Under **Debts / Liabilities**,
    `Mortgage` (`$310,000.00`) and `Demo Credit Card` (`$1,800.00`) appear as
    positive amounts owed. Every funded account row displays its balance,
    last-updated month (e.g., `Nov 2026`), and range `$` / `%` change (e.g.,
    `Alex 401(k)` `+$35,200.00 (+5.5%)`).
15. **When** the user switches the range selector to `All Time`, **then** the
    Net Worth summary change updates to `+$73,800.00 (+4.1%)`. **When** the
    user switches to `Last Month`, **then** the summary change updates to
    `+$6,150.00 (+0.3%)`. **When** the user switches to `Custom Range`,
    **then** the start and end month inputs appear and choosing a valid span
    updates the summary, chart, and per-account changes; entering a start month
    later than the end month shows an inline validation message without
    breaking the page.
16. **When** the user creates a new savings account (`Old CD`, type `savings`)
    and saves a single balance of `$25,000` dated 4 months before `L`, **then**
    on the `1 Year` range `Old CD` appears under `Cash` with `$25,000.00`, a
    `"Stale"` badge next to its last-updated month, and `—` for its range
    change (since it has no snapshot on or before `C-12`), while Total Assets
    and Net Worth immediately increase by `$25,000.00` and the Net Worth chart
    carries the `$25,000` balance smoothly through the subsequent months with
    no cliff.
17. **When** the user creates a loan account (`Bridge Loan`, type `loan`) and
    saves a balance of `$3,000,000` for `L` (making net worth negative at
    `-$1,121,150.00`), **then** `Bridge Loan` appears under **Debts /
    Liabilities** as `$3,000,000.00`, Net Worth displays `-$1,121,150.00` in
    red, and the Net Worth Over Time chart (with `"Zoom to range"` unchecked)
    extends smoothly below `$0` while keeping `$0` in the Y-axis range.
18. **Given** a server started on a checkout with no database (with
    `FINANCE_PIN_SHAKA=demo` set), **when** the user opens the Net Worth tab,
    **then** the summary boxes show `$0.00` with `—` for range changes, the
    Accounts card shows clean empty states for Assets and Debts / Liabilities,
    and no `NaN` or `undefined` appears anywhere.
19. **Given** the Net Worth tab is open on the demo database and the server is
    then stopped, **when** the user changes the range selector, **then** after
    the automatic retry fails, the summary boxes show the tappable
    `Error — tap to retry` state and no earlier change figures remain stuck on
    screen.
20. **Given** the demo database in a 390 px wide window, **when** the user
    views the Net Worth tab, **then** the summary boxes, range controls, chart,
    and Accounts card render cleanly without horizontal page overflow (any wide
    table scrolls inside its own container).

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a
  fresh temporary database. Everything goes through `client`; do not import
  from `backend.main` at module level. For the 401 check in criterion 1, call
  `client.cookies.clear()` and repeat `GET /api/networth`.
- `GET /api/networth` already exists and returns 200 on `main`, so assert the
  new response structure and carry-forward values directly (use `.get(...)` or
  key presence assertions so failures are assertion failures, not errors).
- Compute `C` and `L` from `datetime.date.today()`. Month arithmetic must cross
  year ends (e.g., 12 months before `2026-12` is `2025-12`; month before
  `2027-01` is `2026-12`).
- Create an account: `client.post("/api/accounts", json={"name": "...",
  "type": "..."})` returns 200 with `id`. Valid types: `checking`, `savings`,
  `credit`, `investment`, `retirement`, `loan`, `real_estate`, `insurance`,
  `529`.
- Save a balance: `client.post("/api/networth", json={"month": "2026-01",
  "account_id": id, "balance": 53000})` returns 200. Debts accept either
  positive or negative numbers.
- For criterion 11, import `from scripts.seed_demo_db import seed` inside the
  test function and call `seed(client)`.

**Balances household** (criteria 3, 4, 5, 6, and 7): create these 10 accounts
and save these snapshots:

| Account | Type | Snapshots (`month`: `balance`) |
|---|---|---|
| Checking | `checking` | `2025-11`: `10000`, `2026-02`: `12000` |
| Savings | `savings` | `2025-12`: `5000` |
| Brokerage | `investment` | `2025-12`: `50000`, `2026-01`: `55000`, `2026-02`: `53000` |
| Unfunded Brokerage | `investment` | (none) |
| 401(k) | `retirement` | `2025-12`: `100000`, `2026-02`: `108000` |
| Home | `real_estate` | `2025-06`: `400000` |
| Kids 529 | `529` | `2026-01`: `8000` |
| Whole Life | `insurance` | `2025-12`: `0`, `2026-02`: `2500` |
| Card | `credit` | `2025-12`: `-2000`, `2026-02`: `1500` |
| Car Loan | `loan` | `2025-12`: `20000`, `2026-01`: `19500` |

## API and data changes

### `GET /api/networth`

Enhanced in place; requires an authenticated session (401 otherwise).

**Query parameters:**

- `month: Optional[str]` — exact single month `YYYY-MM` (`^[0-9]{4}-(0[1-9]|1[0-2])$`).
  Cannot be combined with `start_month` or `end_month` (422 if combined).
  Preserves legacy exact-month semantics: snapshots strictly with
  `n.month = month`, no carry-forward, `change` deltas/starts all `null`,
  `is_stale: false` for missing accounts.
- `start_month: Optional[str]` — inclusive range start `YYYY-MM`
  (`^[0-9]{4}-(0[1-9]|1[0-2])$`, 422 on invalid format).
- `end_month: Optional[str]` — inclusive range end `YYYY-MM`
  (`^[0-9]{4}-(0[1-9]|1[0-2])$`, 422 on invalid format). If both `start_month`
  and `end_month` are given and `start_month > end_month`, return 422.

**Carry-forward calculation (when `month` is omitted):**

1. Load all `net_worth_snapshots` joined with `accounts`, ordered by
   `n.month ASC, a.name ASC`.
2. Resolve effective bounds:
   - If there are no snapshots in the database: `eff_start = start_month`,
     `eff_end = end_month`.
   - Otherwise:
     - `eff_end = end_month` if provided, else the latest snapshot month in DB.
       (If `start_month` is provided without `end_month` and all snapshots are
       older than `start_month`, set `eff_end = start_month`.)
     - `eff_start = start_month` if provided, else the earliest snapshot month
       `<= eff_end` (or `None` if no snapshot exists `<= eff_end`).
3. **End state** (`latest_at_end`): for each account, the latest snapshot with
   `s["month"] <= eff_end` (in `n.month, a.name` order, matching
   `_home_net_worth`). Compute `assets_total, liabilities_total, asset_totals_by_type = net_worth_totals(list(latest_at_end.values()))`.
   Round with `_cents` (`round(v, 2) + 0.0` so `-0.0` never appears):
   - `end_assets = _cents(assets_total)`
   - `end_liabilities = _cents(liabilities_total)`
   - `end_net_worth = _cents(assets_total - liabilities_total)`
   - `as_of_month = max(s["month"] for s in latest_at_end.values())` if
     `latest_at_end` else `None`.
4. **Start state** (`latest_at_start`): computed only when `eff_start is not
   None`, `eff_end is not None`, and `eff_start < eff_end`. Collect each
   account's latest snapshot with `s["month"] <= eff_start`.
   - If `latest_at_start` is non-empty:
     - `sa, sl, _ = net_worth_totals(list(latest_at_start.values()))`
     - `start_assets = _cents(sa)`, `start_liabilities = _cents(sl)`,
       `start_net_worth = _cents(sa - sl)`
     - `assets_change = _cents(end_assets - start_assets)`
     - `liabilities_change = _cents(end_liabilities - start_liabilities)`
     - `net_worth_change = _cents(end_net_worth - start_net_worth)`
     - Percentage helper `_pct_change(delta, start)`: `None` if `start == 0`
       else `round((delta / abs(start)) * 100.0, 1) + 0.0`.
   - Otherwise (empty `latest_at_start`, `eff_start == eff_end`, or `month=`
     query): all `start_*`, `*_change`, and `*_change_pct` fields in `change`
     are `null`.
5. **Chart series (`net_worth_by_month`)**:
   - Collect all distinct snapshot months `m` where
     `(eff_start is None or m >= eff_start)` and
     `(eff_end is None or m <= eff_end)`.
   - If `start_month` was explicitly provided and at least one snapshot exists
     with `s["month"] <= start_month`, add `start_month` to that set (so the
     chart starts at the range baseline even if `start_month` itself had no
     fresh snapshot).
   - For each `m` in sorted order: take each account's latest snapshot with
     `s["month"] <= m`, call `net_worth_totals(...)`, and append
     `{"month": m, "net_worth": _cents(a - l)}`.
6. **Asset grouping (`ASSET_GROUP_ORDER` and `ASSET_GROUP_BY_TYPE`)**:
   - `("cash", "Cash")`: `checking`, `savings`
   - `("investments", "Investments / Brokerage")`: `investment`
   - `("retirement", "Retirement")`: `retirement`
   - `("property", "Property / Real Estate")`: `real_estate`
   - `("other", "Other")`: `529`, `insurance`
   - Liabilities (`credit`, `loan`): `is_liability = True`, `asset_group = None`.
   - `asset_groups`: emitted in the fixed order above, **omitting** groups with
     `account_count == 0`. For each group with accounts:
     - `total`: `_cents(sum(end_display_balance for funded accounts in group))`
     - If `eff_start is not None and eff_end is not None and eff_start < eff_end`
       and at least one account in the group has a snapshot `<= eff_start`:
       - `start_total`: `_cents(sum(start_display_balance for group accounts in latest_at_start))`
       - `change_amount`: `_cents(total - start_total)`
       - `change_pct`: `_pct_change(change_amount, start_total)`
     - Otherwise: `start_total`, `change_amount`, and `change_pct` are `null`.
7. **Per-account view (`accounts`)**:
   - Covers every account in `accounts` (ordered by `name ASC`, preserving
     existing API order).
   - For each account:
     - `end_snap = latest_at_end.get(a["id"])`
     - `display_balance(snap)` is `_cents(abs(snap["balance"]))` if
       `is_liability` else `_cents(snap["balance"])`.
     - `balance = display_balance(end_snap) if end_snap else None`
     - `month = end_snap["month"] if end_snap else None`
     - `needs_snapshot = end_snap is None`
     - `is_stale = (end_snap is not None) and ((ref_date - month_end(end_snap["month"])).days > 60)`
       where `ref_date = date.today()` if `end_month is None` else
       `min(date.today(), month_end(end_month))`.
     - `start_snap = latest_at_start.get(a["id"])` when `eff_start < eff_end`
       else `None`.
     - `start_balance = display_balance(start_snap) if start_snap else None`
     - `start_month = start_snap["month"] if start_snap else None`
     - If `balance is not None` and `start_balance is not None`:
       - `change_amount = _cents(balance - start_balance)`
       - `change_pct = _pct_change(change_amount, start_balance)`
     - Else: `change_amount = None`, `change_pct = None`.
8. **Preserved existing keys**:
   - `snapshots`: raw snapshots matching the queried window (`n.month = month`
     if `month` set; else filtered by `start_month` / `end_month` if provided;
     all snapshots if no params), ordered by `n.month, a.name`.
   - `by_type`: unchanged format computed from `latest_at_end`.
   - `totals`: `{"assets": end_assets, "liabilities": end_liabilities, "net_worth": end_net_worth}`.
   - `unvested_equity_value`: unchanged (`_total_unvested_equity_value(conn)`).

**Example response shape (`GET /api/networth?start_month=2025-12&end_month=2026-02`):**

```json
{
  "snapshots": [...],
  "accounts": [
    {
      "account_id": 1,
      "account_name": "Checking",
      "account_type": "checking",
      "owner": null,
      "tax_treatment": null,
      "is_liability": false,
      "asset_group": "cash",
      "balance": 12000.0,
      "month": "2026-02",
      "needs_snapshot": false,
      "is_stale": false,
      "start_balance": 10000.0,
      "start_month": "2025-11",
      "change_amount": 2000.0,
      "change_pct": 20.0
    }
  ],
  "asset_groups": [
    {
      "key": "cash",
      "label": "Cash",
      "total": 17000.0,
      "start_total": 15000.0,
      "change_amount": 2000.0,
      "change_pct": 13.3,
      "account_count": 2
    }
  ],
  "net_worth_by_month": [
    {"month": "2025-12", "net_worth": 543000.0},
    {"month": "2026-01", "net_worth": 556500.0},
    {"month": "2026-02", "net_worth": 567500.0}
  ],
  "totals": {
    "assets": 588500.0,
    "liabilities": 21000.0,
    "net_worth": 567500.0
  },
  "change": {
    "start_month": "2025-12",
    "end_month": "2026-02",
    "as_of_month": "2026-02",
    "start_assets": 565000.0,
    "start_liabilities": 22000.0,
    "start_net_worth": 543000.0,
    "assets_change": 23500.0,
    "assets_change_pct": 4.2,
    "liabilities_change": -1000.0,
    "liabilities_change_pct": -4.5,
    "net_worth_change": 24500.0,
    "net_worth_change_pct": 4.5
  },
  "by_type": [...],
  "unvested_equity_value": 0.0
}
```

### Data

No database columns and no migration.

## UI changes

All changes are on the **Net Worth** tab (`#tab-networth`). Existing element
IDs (`#nw-total-assets`, `#nw-total-liabilities`, `#nw-total-net`,
`#nw-unvested-note`, `#networth-line-chart`, `#nw-range`, `#nw-custom-range`,
`#nw-range-start`, `#nw-range-end`, `#networth-form`, `#nw-account`,
`#nw-month`, `#nw-balance`, `#nw-status`, `#insurance-card`,
`#manage-accounts-tbody`) are preserved.

**Card order, top to bottom:**

1. **Range Toolbar & Summary Header**:
   - Move the `#nw-range` selector (`This Month`, `Last Month`, `90 Days`,
     `1 Year` [default], `YTD`, `Last Year`, `All Time`, `Custom Range`) and
     `#nw-custom-range` start/end month pickers to a compact bar above the
     summary boxes so the active range visibly drives the entire page.
   - Range preset month mapping (`C` = current month, `Y` = current year):
     - `this_month`: `start = C - 1`, `end = C`
     - `last_month`: `start = C - 2`, `end = C - 1`
     - `90_days`: `start = C - 3`, `end = C`
     - `1_year` (selected by default): `start = C - 12`, `end = C`
     - `ytd`: `start = (Y - 1)-12`, `end = C`
     - `last_year`: `start = (Y - 2)-12`, `end = (Y - 1)-12`
     - `all`: omits `start_month` and `end_month`
     - `custom`: uses `#nw-range-start` and `#nw-range-end`; if both are set
       and `start > end`, displays an inline error message and does not fetch.
   - Summary stat row (`Total Assets`, `Total Liabilities`, `Net Worth`):
     - Each box shows its dollar total formatted with cents and thousands
       separators, with the minus sign before `$` (e.g., `$1,853,850.00`,
       `-$1,121,150.00`).
     - Directly beneath each value, show its range change as
       `+$67,650.00 (+3.8%)` (or `+$2,500.00 (—)` when `change_pct` is `null`,
       or `—` when `change_amount` is `null`).
     - Color rules for range change:
       - Assets and Net Worth: green (`var(--good)`) when `> 0`, red
         (`var(--bad)`) when `< 0`, muted (`var(--muted)`) when `0` or `null`.
       - Liabilities: green (`var(--good)`) when `< 0` (debt decreased), red
         (`var(--bad)`) when `> 0` (debt increased), muted when `0` or `null`.
     - Net Worth box keeps `#nw-unvested-note` when `unvested_equity_value > 0`.
     - On fetch failure (after the existing single 1.5 s automatic retry),
       clear all three change lines and show `Error — tap to retry` as today.
2. **Net Worth Over Time card**:
   - Card header places the title on the left and a subtle checkbox toggle
     labeled `"Zoom to range"` on the right (unchecked by default).
   - Chart.js line chart (`#networth-line-chart`):
     - `scales.y.beginAtZero: !zoomToRange` (`true` by default, so the Y-axis
       starts at `$0` when all points are non-negative and smoothly extends
       below `$0` when any point is negative; `false` when `"Zoom to range"` is
       checked).
     - Y-axis ticks formatted as dollars (e.g., `$0`, `$1,000,000`, `-$500,000`)
       and tooltips formatted with cents (`$1,853,850.00`).
     - Toggling `"Zoom to range"` re-renders the chart immediately from the
       last fetched payload without another network request.
     - Chart rendering is wrapped in `try / catch` so the summary and Accounts
       card still render if Chart.js is unavailable.
3. **Accounts card** (replaces the old "Breakdown by Account Type" card):
   - Two top-level sections:
     - **Assets** header with total (`totals.assets`) and range change
       (`change.assets_change` / `change.assets_change_pct`).
       - Contains one collapsible sub-group per entry in `asset_groups` (`Cash`,
         `Investments / Brokerage`, `Retirement`, `Property / Real Estate`,
         `Other`), expanded by default (`aria-expanded="true"`).
       - Each sub-group header is a clickable button showing a disclosure
         indicator (`▾` / `▸`), group label, group subtotal (`$X,XXX.XX`), and
         group range change. Clicking toggles visibility of that sub-group's
         account rows.
       - Within each sub-group, accounts are sorted by `balance` descending
         with `needs_snapshot: true` accounts last, ties broken by
         `account_name` ascending.
       - When there are no asset accounts at all, shows `No asset accounts yet.`
     - **Debts / Liabilities** header with total (`totals.liabilities`,
       positive amount owed) and range change (`change.liabilities_change` /
       `change.liabilities_change_pct`).
       - Flat list of all `is_liability: true` accounts, sorted by `balance`
         descending with `needs_snapshot: true` accounts last, ties broken by
         `account_name` ascending.
       - When there are no debt accounts, shows `No debt accounts yet.`
   - **Each account row** (wrapped in an overflow-safe container for 390 px
     viewports) displays:
     - **Account**: `escapeHtml(account_name)` plus owner in muted text when
       set (and account type label in muted text where a group mixes types,
       e.g., `Checking` / `Savings` / `529` / `Insurance` / `Credit` / `Loan`).
     - **Balance**: `$X,XXX.XX` (positive amount owed for debts), or a
       `"No balance on file"` badge when `needs_snapshot: true`.
     - **Updated**: formatted month (`Nov 2026`), or `—` when
       `needs_snapshot: true`, followed by an amber `"Stale"` badge when
       `is_stale: true`.
     - **Range Change**: formatted `$` and `%` delta (e.g.,
       `+$35,200.00 (+5.5%)`, `+$2,500.00 (—)` if `change_pct` is `null`, or
       `—` if `change_amount` is `null`), colored green/red per the Asset vs
       Liability sign rules above.
4. **Insurance card**, **Update Account Balance card**, and **Manage Accounts
   card** remain unchanged below the Accounts card. Saving a balance in Update
   Account Balance reloads the Net Worth tab as today. A monotonic load counter
   prevents slow earlier responses from overwriting newer range selections.

## Planner's choices the owner can change

1. **Staleness (> 60 days) measured from end of snapshot month against
   `min(today, month_end(end_month))`.** Because `net_worth_snapshots` stores
   only `YYYY-MM` (no calendar day), a snapshot for `2026-10` is treated as
   dated `2026-10-31`. Measuring against `min(today, month_end(end_month))`
   (or `today` when no `end_month` is passed) means current-range views flag
   snapshots > 60 days before today, while viewing a historical range like
   `Last Year` does not falsely flag every 2025 balance as stale. The other
   choice compares against `date.today()` even on historical ranges (or adds a
   new `as_of_date` column via a DB migration).
2. **`529` accounts grouped under `Other` (alongside `insurance`).** The five
   owner-specified Asset sub-groups are Cash, Investments / Brokerage,
   Retirement, Property / Real Estate, and Other. Putting `529` and `insurance`
   in `Other` keeps `Investments / Brokerage` strictly `type='investment'`. The
   other choice puts `529` under `Investments / Brokerage` (leaving only
   `insurance` in `Other`).
3. **Range preset start dates for `This Month`, `Last Month`, `YTD`, and
   `Last Year` step back to the prior closing month**, and an `All Time` preset
   is added. Today `this_month` sends `start = C, end = C` and `last_month`
   sends `start = L, end = L`, which under carry-forward would always yield
   `$0.00` change and a 1-point chart. Stepping `start` to `C - 1` (`This
   Month`), `L - 1` (`Last Month`), `(Y - 1)-12` (`YTD`), and `(Y - 2)-12`
   (`Last Year`) makes every preset show its true period change. The other
   choice keeps `start = end` on single-month presets (showing `—` change).
4. **Debt rows show change in amount owed, colored green when negative and red
   when positive.** When a mortgage drops from `$310,000` to `$300,000`, the
   row shows `-$10,000.00 (-3.2%)` in green (debt decreased = good for net
   worth), matching the positive balance column (`end_owed - start_owed`). The
   other choice negates debt deltas to show net-worth impact (`+$10,000.00` in
   green), which can look confusing next to a decreasing debt balance.
5. **Accounts card replaces the old flat "Breakdown by Account Type" table in
   the UI** (while `by_type` stays in `GET /api/networth` for API backwards
   compatibility). The collapsible Asset sub-groups + Debts section already
   show every group subtotal plus every account row. The other choice keeps
   both cards stacked on the page.
6. **Accounts within each group are ordered by balance descending, with
   `needs_snapshot: true` accounts last (ties alphabetical).** Largest balances
   stand out first (matching Empower) and missing-balance rows sit together at
   the bottom of their group. The other choice sorts strictly alphabetically.
7. **Single-month / zero-length ranges (`start_month == end_month`, `month=`,
   or a DB with only one snapshot month) return `null` (`—`) for change**,
   rather than `$0.00 (0.0%)`, because there is no earlier baseline month to
   compare against.
8. **Negative starting balances divide by `abs(start)` for `%` change** so an
   improvement from `-$10,000` to `-$5,000` displays `+$5,000.00 (+50.0%)`
   instead of `+$5,000.00 (-50.0%)`. The other choice omits `%` (`—`) whenever
   the starting balance is negative.
9. **Empty Asset sub-groups are hidden** (e.g., a household with no `529` or
   `insurance` accounts does not see an empty `Other` group). The other choice
   always renders all five Asset sub-groups even at `$0.00`.

## Risks for the reviewer

- **Home vs Net Worth penny parity.** `GET /api/networth` and `GET /api/home`
  (`_home_net_worth`) must feed `net_worth_totals` in the exact same
  `ORDER BY n.month, a.name` order so floating-point addition never drifts by a
  cent. Existing `tests/test_home_overview.py` and
  `tests/acceptance/test_014_home_overview.py` must pass unchanged.
- **Legacy `month=` exact filter.** `tests/test_networth_completeness.py`
  (`test_account_without_snapshot_in_queried_range_flagged`) expects
  `GET /api/networth?month=2025-06` NOT to carry forward a `2024-01` snapshot.
  Carry-forward applies when `month` is omitted (`start_month`/`end_month` or
  all-time), while `month=` keeps its exact-month filter.
- **Debt sign normalization everywhere.** A debt saved as `-2000` in one month
  and `+1500` in the next (as in `tests/test_networth_debt_sign.py` and
  criterion 5) must normalize both `start_balance` and `balance` via `abs()` so
  `change_amount` is `-500.0`, never `+3500.0`, and `net_worth_value` still
  subtracts `abs(balance)`.
- **Chart carry-forward and range start anchor.** Filtering the SQL query with
  `WHERE n.month >= start_month` before building `latest_at_start`,
  `latest_at_end`, or `net_worth_by_month` will silently drop accounts whose
  last snapshot predates `start_month` — the exact bug this spec eliminates.
  Load all snapshots (or snapshots `<= eff_end`), compute carry-forward from
  that full set, and filter `snapshots` separately for the raw list.
- **Division by zero and negative `-0.0`.** Both `start == 0` (account, group,
  or total net worth) and negative `start` must be handled cleanly (`null` for
  zero, `abs(start)` for negative), and `_cents` / `_pct_change` must add `0.0`
  so `-0.0` never leaks into JSON or renders as `-$0.00` / `-0.0%`.
- **Staleness boundary math.** Use `calendar.monthrange(year, month)[1]` for
  `month_end(m)` (not a hardcoded `30` or `28`), and test leap years and the
  59-vs-61 day boundary. Remember `needs_snapshot: true` accounts must have
  `is_stale: false`.
- **Negative money formatting and HTML escaping.** Account names and owners are
  user-entered strings and must be escaped with `escapeHtml(...)` in the new
  Accounts card. Negative totals must render as `-$1,121,150.00` (minus before
  `$`), not `$-1,121,150.00`.
- **Stale async responses and Chart.js resilience.** Changing ranges quickly
  must not allow an earlier response to overwrite a later one (use a monotonic
  request counter). Chart drawing must stay inside `try / catch` and respect
  the `"Zoom to range"` checkbox state across range reloads.
- **Investments tab compatibility.** `loadInvestmentsTab()` in
  `frontend/index.html` calls `GET /api/networth` with no params and reads
  `data.snapshots`; do not remove or alter the `snapshots` field shape.
