# 030: Backup, restore, and printable plan report

Issue: #30 · Status: Draft · Planner model: Gemini 4 Neon (High) (Google)

## Goal

The household can download a consistent, single-file `.db` backup of the entire
finance database at any time, restore from a backup file with strict safety
guardrails (PIN re-entry, integrity and schema validation in a temporary path,
and an automatic timestamped pre-restore safety copy), and print or save a
clean PDF financial plan summary covering net worth, account balances,
retirement plan summary, and plan assumptions — all offline on Mac and iPhone
with no extra server dependencies.

## Non-goals

- No scheduled or automatic cloud backups (iCloud, S3, cron jobs). Backup is an
  on-demand download the household saves wherever they choose.
- No UI to list, download, or delete files inside `data/backups/`. Safety
  copies stay on disk on the host Mac so they cannot be accidentally deleted
  from the browser.
- No JSON/CSV full-database export or selective per-table restore. Backup and
  restore operate on the whole SQLite `.db` file via SQLite's online backup
  API.
- No server-side PDF rendering libraries (WeasyPrint, ReportLab, Playwright PDF
  generator). The printable report uses pure HTML and `@media print` CSS with
  the browser's native Print / Save as PDF dialog.
- No embedded Chart.js canvases or full year-by-year retirement projection
  table in the printable report; it is a concise 2–3 page executive summary of
  the four required sections.
- No changes to existing endpoints (`GET /api/networth`, `GET /api/retirement`,
  `GET /api/home`, `GET /api/accounts`, `GET /api/cashflow`), database schema,
  or `scripts/seed_demo_db.py`.
- No browser test tooling added to pytest.

## Acceptance criteria

### API (stage 3 writes the acceptance tests for these)

1. **Given** a signed-out client (session cookie cleared), **when** it requests
   `GET /api/backup`, `POST /api/restore` (with a file and `pin`), or
   `GET /api/report/plan`, **then** every response is `401`, the active
   database is unchanged, and no files are created in `<DB_DIR>/backups/`.
2. **Given** a signed-in client with accounts, transactions, and net worth
   snapshots in the active database, **when** `GET /api/backup` is requested,
   **then** the response is `200` with:
   - `Content-Type` starting with `application/x-sqlite3`;
   - `Cache-Control` containing `no-store`;
   - `Content-Disposition` matching
     `^attachment; filename="hinds-finance-backup-\d{8}-\d{6}Z\.db"$`;
   - body bytes starting with `b"SQLite format 3\x00"` that, when written to a
     temporary file and opened with `sqlite3`, return `[("ok",)]` from
     `PRAGMA integrity_check` and contain all accounts, transactions, and net
     worth snapshots from the active database.
3. **Given** a signed-in client with an initial database state (for example an
   account `"Original Checking"` with a `$5,000.00` net worth snapshot),
   **when** the client downloads a backup via `GET /api/backup`, then mutates
   the active database (for example adds `"After Backup Card"` and a
   transaction on it), and then uploads the downloaded backup to
   `POST /api/restore` with the signed-in user's valid PIN (`test-pin-1234`),
   **then**:
   - the response is `200` with `status == "restored"`,
     `session_preserved == true`,
     `counts == {"accounts": 1, "transactions": 0, "net_worth_snapshots": 1}`
     (matching the restored database), and `safety_backup` matching
     `^pre-restore-\d{8}-\d{6}(?:-\d+)?Z\.db$`;
   - `<DB_DIR>/backups/<safety_backup>` exists, passes
     `PRAGMA integrity_check` (`ok`), and contains `"After Backup Card"` (the
     pre-restore database state);
   - immediately afterward without signing in again, `GET /api/accounts`
     returns only `"Original Checking"` (not `"After Backup Card"`), and
     `GET /api/networth` reports `totals.net_worth == 5000.0`.
4. **Given** a signed-in client and a valid backup file, **when**
   `POST /api/restore` is called with a wrong PIN (`"wrong-pin"`) or an empty
   PIN (`""`), **then** the response is `403`, the active database is
   unchanged, no file is created in `<DB_DIR>/backups/`, and the current
   session stays valid (`GET /api/auth/me` still returns `200`). **When**
   either `file` or `pin` is omitted from the multipart form, **then**
   `POST /api/restore` returns `422`.
5. **Given** a signed-in client with the valid PIN, **when**
   `POST /api/restore` is called with any of these invalid uploads:
   - a plain-text CSV file (does not begin with the SQLite header);
   - an empty 0-byte file;
   - a corrupted SQLite file (valid 16-byte `SQLite format 3\x00` header
     followed by corrupted bytes);
   - a valid SQLite database missing required core tables (e.g., containing
     only `CREATE TABLE notes (id INTEGER PRIMARY KEY, body TEXT)`);
   - a valid SQLite database containing all required core table names where
     `accounts` is missing the required `type` column;
   - a valid SQLite database with all required core tables and columns but zero
     rows in `users`;
   **then** every request returns `400`, leaves the active database completely
   unchanged, creates no file in `<DB_DIR>/backups/`, and leaves no leftover
   temporary files in `<DB_DIR>`.
6. **Given** a signed-in client with the valid PIN:
   - **when** it restores a valid SQLite backup that has all required core
     tables/columns and the `shaka` user row, but omits a newer optional table
     and column (`equity_grants` absent and `sessions.last_active_at` absent),
     **then** `POST /api/restore` returns `200`, runs schema migrations on the
     restored database, `GET /api/equity-grants` returns `200`, and
     `GET /api/auth/me` returns `200`;
   - **when** a second valid restore runs immediately afterward (including
     within the same UTC second), **then** `POST /api/restore` returns `200`
     and creates a second distinct `pre-restore-*.db` file in
     `<DB_DIR>/backups/` without overwriting the first;
   - **when** `shaka` restores a valid backup whose `users` table contains only
     a different username (`candy`, no `shaka` row), **then**
     `POST /api/restore` returns `200` with `session_preserved == false` and a
     subsequent `GET /api/auth/me` returns `401`.
7. **Given** a fresh database with no accounts, no snapshots, and no saved
   retirement plan, **when** a signed-in client requests
   `GET /api/report/plan`, **then** the response is `200` with an ISO-8601 UTC
   `generated_at` string ending in `Z`,
   `net_worth == {"assets": 0.0, "liabilities": 0.0, "net_worth": 0.0, "as_of_month": null, "unvested_equity_value": 0.0, "by_type": []}`,
   `accounts == []`, and `retirement` equal to `null`.
8. **Given** a database filled by the demo seed (`scripts/seed_demo_db.py`),
   **when** `GET /api/report/plan` is requested, **then**:
   - `net_worth.assets == 2165650.0`, `net_worth.liabilities == 311800.0`,
     `net_worth.net_worth == 1853850.0`,
     `net_worth.unvested_equity_value == 70000.0`, `net_worth.as_of_month`
     equals `GET /api/home`'s `net_worth.as_of_month`, and `net_worth.by_type`
     equals `GET /api/networth`'s `by_type`;
   - `accounts` has 8 entries ordered alphabetically by `name`, including
     `Demo Credit Card` (`is_liability == true`,
     `net_worth_contribution == -1800.0`), `Mortgage` (`is_liability == true`,
     `net_worth_contribution == -310000.0`), and `Alex RSU Plan`
     (`balance == null`, `net_worth_contribution == null`,
     `needs_snapshot == true`);
   - `retirement` is non-null with
     `balances == {"current_balance": 1297650.0, "balance_derived": true, "pretax_total": 675200.0, "roth_total": 221550.0, "taxable_investable_total": 400900.0}`,
     `summary` matching `GET /api/retirement`'s `summary` and
     `monte_carlo.success_pct` / `monte_carlo.runs`, `assumptions` containing
     `annual_return_pct == 6.0`, `inflation_pct == 2.5`,
     `return_volatility_pct == 14.0`, and
     `retirement_spending_monthly == 9000.0`, and `people` containing Alex
     (retires at 58) and Sam (retires at 56) with their contributions, Social
     Security, and pre-Medicare healthcare values;
   - **when** a `529` account with `beneficiary: "Caylee"` and a `credit`
     account whose snapshot is saved as `-250.0` are added, **then**
     `GET /api/report/plan` lists `beneficiary == "Caylee"` on the 529 account
     and `net_worth_contribution == -250.0` (not `+250.0`) on the credit
     account, and `net_worth.liabilities` increases by `250.0`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on
port `8130`, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a
criterion says otherwise.

9. **Given** the user signs in on demo data and clicks the `Backup & Report`
   tab (or clicks `Print Plan Report` on the Retirement tab), **then** the Plan
   Summary Report renders all four required sections with real demo figures:
   - **Net Worth Summary**: Assets `$2,165,650.00`, Liabilities `$311,800.00`,
     Net Worth `$1,853,850.00`, unvested equity note `$70,000.00`, and the
     Breakdown by Account Type table;
   - **Account Balances**: all 8 accounts ordered by name (`-$1,800.00` for
     Demo Credit Card, `-$310,000.00` for Mortgage, `No snapshot` for Alex RSU
     Plan);
   - **Retirement Plan Summary**: Money lasts, Chance of success, Balance at
     retirement, End-of-plan balance and after-tax wealth, and Starting
     Portfolio by Tax Bucket (`$675,200` Pre-tax, `$221,550` Roth, `$400,900`
     Taxable);
   - **Plan Assumptions**: Household Members table (Alex and Sam with ages,
     retirement ages 58 and 56, monthly contributions, Social Security, and
     pre-Medicare healthcare) and Return, Spending & Tax Assumptions (`6.0%`
     return, `14.0%` volatility, `2.5%` inflation, `$9,000/mo` spending, tax
     rates, and Roth conversion strategy).
10. **Given** the `Backup & Report` tab is open, **when** print media
    (`@media print`) is emulated (and/or exported via browser print-to-PDF),
    **then** the header navigation bar, Backup card, Restore card, and
    Print/Refresh buttons are hidden; the report renders on a clean white
    background with dark readable text, crisp borders, and all four sections
    legible with no clipped tables or dark-theme background blocks.
11. **Given** the `Backup & Report` tab is open, **when** the user clicks
    `Download Backup (.db)`, **then** the browser downloads a file matching
    `hinds-finance-backup-*.db` that passes `PRAGMA integrity_check` (`ok`),
    and the Backup card displays a success message naming the downloaded file
    and its size.
12. **Given** the downloaded `.db` backup from criterion 11:
    - **when** the user uploads it with a wrong PIN (`"wrong"`) and clicks
      `Restore Database`, **then** an inline error (`Invalid PIN`) appears, the
      user remains signed in, and the database is unchanged;
    - **when** the user uploads a plain-text file with PIN `"demo"`, **then**
      an inline validation error appears and the database is unchanged;
    - **when** the user creates a temporary account (`"Before Restore Test"`),
      then restores the downloaded `.db` backup with PIN `"demo"`, **then** an
      inline success message names the `pre-restore-*.db` safety backup,
      `"Before Restore Test"` disappears from the reloaded Plan Summary Report
      and Accounts list, and `data/backups/pre-restore-*.db` exists on disk
      containing `"Before Restore Test"`.
13. **Given** a server started on an empty database (`FINANCE_PIN_SHAKA=demo`),
    **when** the user signs in and opens `Backup & Report`, **then** the report
    shows `$0.00` Net Worth, `No accounts yet.`, and
    `No retirement plan saved yet.` with no `NaN`, `null`, or `undefined`.
    **Given** the demo database in a 390 px wide viewport, **when**
    `Backup & Report` is open, **then** the Backup card, Restore card, and Plan
    Summary Report fit within the viewport (tables may scroll horizontally
    inside their own containers) and the page does not scroll sideways.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides:
  - `test_db`: creates an isolated temp database at `tmp_path / "data" / "finance.db"`,
    monkeypatches `backend.database.DB_DIR` and `backend.database.DB_PATH`,
    seeds user `shaka` with password `test-pin-1234`, and returns `str(db_path)`.
  - `client`: an authenticated FastAPI `TestClient` signed in as `shaka` /
    `test-pin-1234` against `test_db`.
  - Do not import from `backend.main` at module level.
- `GET /api/backup`, `POST /api/restore`, and `GET /api/report/plan` do not
  exist yet and return `404`. Assert the status code first so every test fails
  on an assertion.
- For criterion 1 (401 checks), clear cookies with `client.cookies.clear()`.
  For `POST /api/restore` multipart uploads in `TestClient`, pass
  `files={"file": ("backup.db", raw_bytes, "application/x-sqlite3")}` and
  `data={"pin": "test-pin-1234"}`.
- To inspect `<DB_DIR>` and `<DB_DIR>/backups/` in tests, derive
  `db_dir = Path(test_db).parent` and `backups_dir = db_dir / "backups"`.
- After `POST /api/restore` swaps `test_db` via `os.replace`, do **not** reuse
  a pre-existing `db_conn` fixture (which still points at the unlinked pre-swap
  inode). Either query through `client` or open a fresh `sqlite3.connect(test_db)`.
- To create accounts and snapshots via the API:
  - `client.post("/api/accounts", json={"name": "Original Checking", "type": "checking"})`
  - `client.post("/api/networth", json={"month": "2026-11", "account_id": acct_id, "balance": 5000})`
  - `client.post("/api/transactions", json={"account_id": acct_id, "date": "2026-11-05", "description": "TEST", "amount": -25.0})`
- To build custom SQLite test payloads for criteria 5 and 6, create a temporary
  `sqlite3` database file in `tmp_path`, commit and close it, and read its
  bytes. For criterion 6's older-schema backup, copy bytes from `GET /api/backup`
  to a temp file, open it with `sqlite3`, drop `equity_grants`, rebuild
  `sessions` without `last_active_at`, close it, and upload those bytes. For
  the different-user backup, replace `users` rows with a single user
  `("candy", "Candy", ...)` (and clear `sessions`).
- For criterion 8, fill the test database with
  `from scripts.seed_demo_db import seed` and `seed(client)`, imported inside
  the test function.

## API and data changes

No database schema changes and no migrations are needed. Existing endpoints and
`scripts/seed_demo_db.py` are untouched.

Both backup and restore MUST resolve the active database path dynamically from
`backend.database.DB_PATH` (never cached at module import time) and derive the
safety backup directory as `Path(backend.database.DB_PATH).resolve().parent / "backups"`.
This guarantees that `tests/conftest.py`'s monkeypatching of `database.DB_PATH`
and `database.DB_DIR` keeps all test operations strictly inside `tmp_path` and
never touches live `data/finance.db` or `data/backups/`.

A module-level `threading.Lock` serializes backup and restore operations so a
concurrent backup cannot read mid-swap and two restores cannot race.

### `GET /api/backup`

New. Requires an authenticated session (`401` otherwise). Does not take
`Depends(get_db)` (manages its own connection lifecycle).

1. Under the maintenance lock, opens a read connection to `database.DB_PATH`
   and writes an atomic online snapshot to a temporary `.db` file using
   Python's stdlib `src_conn.backup(dst_conn)` API.
2. Closes both connections, reads the snapshot bytes, and deletes the temporary
   file in a `finally` block.
3. Returns `200 OK`:
   - `Content-Type: application/x-sqlite3`
   - `Content-Disposition: attachment; filename="hinds-finance-backup-YYYYMMDD-HHMMSSZ.db"` (UTC)
   - `Cache-Control: no-store`

### `POST /api/restore`

New. Requires an authenticated session (`401` otherwise via `require_session`,
which sets `request.state.username` and closes its DB connection before
invoking the handler). Does **not** take `Depends(get_db)` so no SQLite
connection is held open across the atomic file swap.

Request: `multipart/form-data` with:
- `file: UploadFile` (required; missing -> `422`)
- `pin: str = Form(...)` (required; missing -> `422`)

Execution order (fail closed — no side effects on any failure):
1. **Verify PIN first**: Open a short-lived connection to the active DB, call
   `authenticate(conn, request.state.username, pin)`, and close the connection.
   If `False` (including empty string), return `403` with
   `{"detail": "Invalid PIN"}`. Do not touch disk or create a safety backup.
2. **Read & size-check upload**: Read uploaded bytes up to
   `MAX_RESTORE_BYTES + 1` where `MAX_RESTORE_BYTES = 100 * 1024 * 1024`
   (100 MB). If larger, return `413` with
   `{"detail": "Uploaded file exceeds 100 MB limit"}`.
3. **Header check**: If the payload is empty or does not start with
   `b"SQLite format 3\x00"`, return `400` with
   `{"detail": "Uploaded file is not a valid SQLite database"}`.
4. **Stage and validate in a temporary path**: Write the bytes to a temporary
   file in `DB_DIR` (same directory/filesystem as `database.DB_PATH` so
   `os.replace` is atomic). Always unlink this temp file in `finally` if it was
   not swapped in. Open the temp file with `sqlite3.connect(...)` and verify:
   - `PRAGMA integrity_check` returns `[("ok",)]`; on `sqlite3.DatabaseError`
     or any other result, return `400`
     (`"Uploaded database failed integrity check"`).
   - All required core tables exist in `sqlite_master` (`type = 'table'`):
     `accounts`, `categories`, `transactions`, `budgets`,
     `net_worth_snapshots`, `retirement_assumptions`, `users`, `sessions`. If
     any are missing, return `400` naming the missing tables.
   - Required columns exist on each core table (`PRAGMA table_info(...)`):
     - `accounts`: `id`, `name`, `type`
     - `categories`: `id`, `name`, `is_income`
     - `transactions`: `id`, `account_id`, `date`, `description`, `amount`
     - `budgets`: `id`, `category_id`, `month`, `amount`
     - `net_worth_snapshots`: `id`, `month`, `account_id`, `balance`
     - `retirement_assumptions`: `id`, `annual_return_pct`
     - `users`: `id`, `username`, `password_hash`, `salt`
     - `sessions`: `token`, `username`, `expires_at`
     If any required column is missing, return `400` naming the table and
     missing columns.
   - At least one row exists in `users` (`SELECT COUNT(*) FROM users >= 1`);
     otherwise return `400` (`"Uploaded database contains no user accounts"`).
   - Close the temp connection cleanly.
5. **Create timestamped safety copy & atomically swap** (under the maintenance
   lock):
   - Create `backups_dir = DB_DIR / "backups"` (`exist_ok=True`).
   - Pick a unique filename `pre-restore-YYYYMMDD-HHMMSSZ.db` (UTC). If that
     file already exists (e.g., two restores in the same second), append `-1`,
     `-2`, … before `Z.db` (e.g., `pre-restore-20261226-183045-1Z.db`).
   - Snapshot the current active `database.DB_PATH` into a temp file inside
     `backups_dir` via `sqlite3.Connection.backup()`, close both connections,
     and atomically move it into place with `os.replace`.
   - Atomically replace the active database with the validated temp file via
     `os.replace(staged_path, database.DB_PATH)`.
   - Remove any stale sidecar files (`f"{database.DB_PATH}-wal"`,
     `f"{database.DB_PATH}-shm"`) if present.
6. **Migrate & refresh session**:
   - Call `database.init_db()` (explicitly through the `database` module so
     migrations run even when `conftest.py` patches `backend.main.init_db`).
   - Open a connection to the restored DB:
     - Read counts for `accounts`, `transactions`, and `net_worth_snapshots`.
     - If `request.state.username` exists in `users`, call
       `create_session(conn, request.state.username)`, commit, set the
       `session_token` cookie (`httponly=True`, `samesite="lax"`,
       `max_age=60 * 60 * 24 * 14`), and set `session_preserved = True`.
     - Otherwise delete the `session_token` cookie on the response and set
       `session_preserved = False`.
7. Return `200 OK`:

```json
{
  "status": "restored",
  "safety_backup": "pre-restore-20261226-183045Z.db",
  "session_preserved": true,
  "counts": {
    "accounts": 8,
    "transactions": 120,
    "net_worth_snapshots": 91
  }
}
```

### `GET /api/report/plan`

New. Read-only. Requires an authenticated session (`401` otherwise).

Returns a single consistent snapshot of all four printable plan report sections
using all-time latest account balances (never filtered by a date range) and
reusing the existing `net_worth_totals`, `net_worth_value`,
`_total_unvested_equity_value`, and `_saved_retirement(conn, comparisons=False)`
helpers so figures agree to the cent with Home, Net Worth, and Retirement.

```json
{
  "generated_at": "2026-12-26T18:30:00Z",
  "net_worth": {
    "assets": 2165650.0,
    "liabilities": 311800.0,
    "net_worth": 1853850.0,
    "as_of_month": "2026-11",
    "unvested_equity_value": 70000.0,
    "by_type": [
      {"type": "checking", "total": 18000.0},
      {"type": "investment", "total": 400900.0},
      {"type": "real_estate", "total": 850000.0},
      {"type": "retirement", "total": 896750.0},
      {"type": "liabilities", "total": -311800.0}
    ]
  },
  "accounts": [
    {
      "id": 1,
      "name": "Alex 401(k)",
      "type": "retirement",
      "owner": "Alex",
      "beneficiary": null,
      "tax_treatment": "pretax",
      "balance": 675200.0,
      "net_worth_contribution": 675200.0,
      "as_of_month": "2026-11",
      "is_liability": false,
      "needs_snapshot": false
    }
  ],
  "retirement": {
    "updated_at": "2026-12-26T18:00:00",
    "balances": {
      "current_balance": 1297650.0,
      "balance_derived": true,
      "pretax_total": 675200.0,
      "roth_total": 221550.0,
      "taxable_investable_total": 400900.0
    },
    "summary": {
      "drawdown_configured": true,
      "first_retirement_year": 2034,
      "balance_at_first_retirement_real": 1823456.0,
      "depletion_year": null,
      "depletion_ages": null,
      "plan_end_year": 2074,
      "balance_at_plan_end_real": 3456789.0,
      "after_tax_wealth_at_plan_end_real": 2987654.0,
      "income_coverage_pct": 58.9,
      "lifetime_taxes_real": 456789.0,
      "total_rmds_real": 234567.0,
      "peak_rmd_real": 45678.0,
      "total_roth_conversions_real": 0.0,
      "first_penalty_year": null,
      "guardrail_years": 0,
      "monte_carlo_success_pct": 94.2,
      "monte_carlo_runs": 1000
    },
    "assumptions": {
      "annual_return_pct": 6.0,
      "return_volatility_pct": 14.0,
      "inflation_pct": 2.5,
      "healthcare_inflation_pct": 5.0,
      "retirement_spending_monthly": 9000.0,
      "other_income_monthly": 0.0,
      "spending_pattern": "constant",
      "withdrawal_order": "pretax_first",
      "guardrail_trigger_pct": 20.0,
      "guardrail_cut_pct": 0.0,
      "state_tax_rate_pct": 5.5,
      "heir_tax_rate_pct": 24.0,
      "capital_gains_tax_rate_pct": 20.0,
      "taxable_cost_basis_pct": 50.0,
      "rsu_vest_tax_rate_pct": 40.0,
      "roth_conversion_strategy": "none",
      "roth_conversion_bracket_pct": 22.0,
      "roth_conversion_annual": 0.0,
      "roth_conversion_stop_age": null
    },
    "people": [
      {
        "name": "Alex",
        "birth_year": 1976,
        "current_age": 50,
        "retirement_age": 58,
        "life_expectancy": 95,
        "rmd_age": 75,
        "contrib_pretax_monthly": 2000.0,
        "contrib_roth_monthly": 0.0,
        "contrib_taxable_monthly": 0.0,
        "ss_claim_age": 67,
        "ss_monthly_benefit": 3200.0,
        "pre_medicare_health_monthly": 900.0
      }
    ]
  }
}
```

- `generated_at`: UTC ISO-8601 timestamp with `Z` suffix (`YYYY-MM-DDTHH:MM:SSZ`).
- `net_worth.as_of_month`: latest `month` across all `net_worth_snapshots`, or
  `null` when none exist.
- `accounts`: every account ordered by `name` ascending. For each account:
  - `balance`: latest snapshot balance rounded to cents, or `null` if none;
  - `net_worth_contribution`: `round(net_worth_value(snap), 2)` (always `<= 0`
    for `credit` and `loan`, regardless of stored sign), or `null` if
    `needs_snapshot` is `true`;
  - `is_liability`: `type in {"credit", "loan"}`.
- `retirement`: `null` when no retirement plan is saved (`_saved_retirement`
  returns `None`); otherwise contains `updated_at`, `balances`, `summary`
  (including `monte_carlo_success_pct` and `monte_carlo_runs`, `null` if
  `monte_carlo` is `None`), `assumptions`, and `people`.

## UI changes

### Navigation & Retirement shortcut

- Add an 8th tab button **`Backup & Report`** (`data-tab="backup"`) to
  `.tabs` in `.dash-header`, opening `<section id="tab-backup" class="tab-page">`.
- On the **Retirement** tab, add a secondary **`🖨️ Print Plan Report`** button
  at the top of the tab that switches to the `Backup & Report` tab so the user
  can preview and print the report right after tuning their plan.

### `Backup & Report` tab (`#tab-backup`)

Contains three cards:

1. **Plan Summary Report card (`#plan-report-card`)**
   - Card header (`.no-print`): title `🖨️ Plan Summary Report`, **`Refresh`**
     button (re-fetches `GET /api/report/plan`), and **`Print / Save as PDF`**
     button (`window.print()`).
   - Dedicated printable report container (`#plan-report-view`):
     - **Header**: `Hinds Family Financial Plan Summary`, generated date/time,
       and `Balances as of {Month YYYY}` (or `No balances recorded yet`).
     - **Section 1 — Net Worth Summary**: 3-column stat row (`Total Assets`,
       `Total Liabilities`, `Net Worth`, formatted to cents with minus before
       `$`), unvested equity callout when `unvested_equity_value > 0`, and
       `Breakdown by Account Type` table.
     - **Section 2 — Account Balances**: table (`Account` using
       `accountDisplayName` so 529 beneficiaries show, `Type`, `Owner`,
       `Tax Treatment`, `As Of`, `Balance` showing `net_worth_contribution` or
       `No snapshot`). Shows `No accounts yet.` when empty.
     - **Section 3 — Retirement Plan Summary**: headline metrics (`Money lasts`,
       `Chance of success`, `Balance at retirement (today's $)`,
       `End-of-plan balance / After-tax wealth (today's $)`), Starting
       Portfolio by Tax Bucket (`Pre-tax`, `Roth`, `Taxable`, `Total`), and
       key plan figures (`Income coverage`, `Lifetime taxes & penalties`,
       `Total RMDs`, `Peak yearly RMD`, `Total Roth conversions`,
       `Early-withdrawal penalty`). Shows
       `No retirement plan saved yet. Configure one on the Retirement tab.`
       when `retirement` is `null`.
     - **Section 4 — Plan Assumptions**: `Household Members` table (`Name`,
       `Age`, `Retire At`, `Life Exp.`, `RMD Age`, `Monthly Contributions`,
       `Social Security`, `Pre-Medicare Health/mo`) and `Return, Spending & Tax
       Assumptions` key-value table covering every assumption field (expected
       return, volatility, inflation, healthcare inflation, monthly spending,
       other monthly income, spending pattern, withdrawal order, guardrails,
       state/heir/capital-gains/RSU tax rates, cost basis, and Roth conversion
       strategy/bracket/amount/stop age).
     - Loading / error states: shows `Loading plan report…` while fetching; on
       failure shows `Could not load the plan report.` with a `Retry` button;
       on `401` returns to the login screen.
     - All tables sit inside `.report-table-wrap { overflow-x: auto; }` on
       screen so 390 px mobile viewports never scroll sideways.

2. **Database Backup card (`#backup-card`, `.no-print`)**
   - Explains that the download is a complete, atomic `.db` copy of the
     household's database suitable for saving to iCloud Drive or an external
     drive.
   - **`Download Backup (.db)`** button: calls `fetch('/api/backup', { credentials: 'include' })`,
     handles `401` via `showLoginScreen()`, extracts the filename from
     `Content-Disposition` (fallback `hinds-finance-backup.db`), triggers a
     browser download via a temporary Blob URL, revokes the URL, and displays
     an inline success status (`Downloaded <filename> (<size>).`) or inline
     error on failure.

3. **Restore Database card (`#restore-card`, `.no-print`)**
   - Warning banner explaining that restoring replaces the active database
     after validating the uploaded file and saving an automatic safety copy in
     `data/backups/pre-restore-<UTC-timestamp>.db`.
   - Form (`#restore-form`):
     - File input (`#restore-file`, `accept=".db,.sqlite,.sqlite3"`, required)
     - Current user PIN input (`#restore-pin`, `type="password"`,
       `autocomplete="current-password"`, required)
     - **`Restore Database`** submit button (disabled while a restore request
       is in flight)
   - Submits `FormData` (`file`, `pin`) via `POST /api/restore` with
     `credentials: 'include'`:
     - `401`: session expired -> `showLoginScreen()` + toast.
     - `403`: invalid PIN -> clears `#restore-pin`, shows inline error
       (`Invalid PIN. Database was not changed.`), keeps the user signed in.
     - `400` / `413` / other error: shows inline error with server `detail`.
     - `200`: clears `#restore-file` and `#restore-pin`, displays inline
       success message with counts and `safety_backup` filename; if
       `session_preserved` is `true`, reloads `loadAccounts()`,
       `loadCategories()`, and `loadPlanReport()`; if `session_preserved` is
       `false`, shows a toast and calls `showLoginScreen()`.

### `@media print` CSS

Add dedicated `@media print` styles in `frontend/index.html`:
- `@page { margin: 0.6in; }`
- Switch `body` to light ink-friendly colors (`background: #ffffff`,
  `color: #111111`, `color-scheme: light`, `-webkit-print-color-adjust: exact`,
  `print-color-adjust: exact`).
- Hide `.dash-header`, `.pin-overlay`, `.toast`, `.idle-warning`, `.no-print`,
  and `.tab-page:not(#tab-backup)`. Do **not** force `#app` visible when the
  user is signed out (`#app` keeps its inline display state).
- Force `#tab-backup` visible, remove `.dash-body` padding/max-width and
  `#plan-report-card` card shadow/padding/dark background.
- Style `#plan-report-view` tables, borders (`#cccccc`), header fills
  (`#f3f4f6`), muted text (`#4b5563`), and stat boxes for crisp print output,
  with `break-inside: avoid` on report subsections, stat rows, and table rows,
  `thead { display: table-header-group; }`, and `overflow: visible` on table
  wrappers so wide tables are never clipped by scrollbars on paper.

## Planner's choices the owner can change

1. **Dedicated `Backup & Report` tab (plus a shortcut on Retirement)** instead
   of placing backup/restore modals in the top header. Keeps destructive
   restore controls out of everyday tabs while giving the printable report a
   full-width on-screen preview before printing. The other choice puts
   Backup/Restore in a header settings modal and launches print directly from
   the Retirement tab.
2. **Wrong PIN on restore returns `403 Forbidden` (not `401`)**, so a mistyped
   PIN stays on the form with an inline error instead of triggering the
   frontend's global `401` session-expiry logout. The other choice returns
   `401` and forces a full re-login after any wrong PIN.
3. **Preserve the current session after a successful restore** when the
   signed-in username exists in the restored database (minting a fresh session
   token and cookie), rather than logging the user out on every restore. If the
   username is absent from the restored database, the cookie is cleared and the
   user signs in with a restored account. The other choice always invalidates
   the session and requires re-login after every restore.
4. **Core-table validation plus automatic forward migration (`init_db`) on
   restore**, requiring the 8 core tables, their essential columns, and at
   least one user row rather than an exact match to all 15 current tables. This
   allows restoring older backups from earlier versions of the app and
   migrating them forward automatically. The other choice rejects any backup
   that does not already have every current table and column.
5. **Safety copies in `data/backups/` are local-only with no delete/rollback
   UI**, so the safety net cannot be accidentally wiped from the browser. The
   other choice adds a backup history table with browser-triggered rollback or
   deletion.
6. **Dedicated `GET /api/report/plan` endpoint using all-time latest account
   balances**, rather than fetching `/api/networth` and `/api/retirement`
   separately from JavaScript. This gives a single consistent point-in-time
   snapshot, ensures account balances are never clipped by the Net Worth tab's
   selected date range, skips unused Monte Carlo comparison passes, and makes
   every report number testable through the HTTP API. The other choice
   assembles the report client-side from existing endpoints.
7. **Executive 4-section summary without charts or the 40-year detail table**,
   so printing or saving to PDF on both Mac and iPhone Safari stays clean and
   compact (2–3 pages) without canvas print glitches. The other choice adds
   rasterized charts and a multi-page year-by-year appendix.
8. **100 MB upload limit (`413`) on `POST /api/restore`**, preventing
   accidental huge-file uploads from exhausting memory while comfortably
   covering decades of SQLite history. The other choice raises or removes the
   cap.

## Risks for the reviewer

- **Never cache `DB_PATH` or `DB_DIR` at import time.** `tests/conftest.py`
  monkeypatches `backend.database.DB_PATH` and `backend.database.DB_DIR` per
  test. If `backend/main.py` does `from backend.database import DB_PATH`,
  backup/restore in tests would silently read or overwrite live
  `data/finance.db`! Always access `database.DB_PATH` via the `database`
  module and derive `backups_dir` from `Path(database.DB_PATH).resolve().parent / "backups"`.
- **No open SQLite connection across `os.replace`.** `POST /api/restore` must
  NOT use `Depends(get_db)` (which holds a connection open until after the
  handler returns and commits on exit). Close the PIN-verification connection
  and the temp validation connection before swapping, acquire the maintenance
  lock, and delete any stale `-wal` / `-shm` sidecar files after `os.replace`.
- **Calling `database.init_db()` vs `init_db()` after restore.**
  `tests/conftest.py` patches `backend.main.init_db` to a no-op inside the
  `client` fixture. Calling `database.init_db()` (qualified through `database`)
  ensures older-schema backups actually run migrations during restore in both
  production and tests.
- **Same-filesystem atomic swap and temp-file cleanup.** Staging the uploaded
  file in `tempfile.gettempdir()` (`/tmp`) and calling `os.replace` onto
  `data/finance.db` can fail with `EXDEV` across filesystems or break
  atomicity. Stage the temp file in `DB_DIR` (same directory as
  `database.DB_PATH`), and guarantee cleanup in `finally` on every error path.
- **Same-second restore filename collisions.** Fast automated tests (or rapid
  retries) can run two restores within the same UTC second. Without a
  uniqueness suffix (`-1`, `-2`, …), the second safety backup would silently
  overwrite the first.
- **No side effects on failed restore.** Wrong PIN (`403`), missing fields
  (`422`), oversized upload (`413`), and any validation error (`400`) must
  return BEFORE creating `data/backups/pre-restore-*.db` or modifying the
  active DB.
- **Liability sign handling in the report.** Credit cards and loans can be
  stored as either positive or negative balances in `net_worth_snapshots`.
  `GET /api/report/plan` must use `net_worth_value` and `net_worth_totals` so
  a liability stored as `-250.0` or `250.0` always reports
  `net_worth_contribution == -250.0` and lowers net worth.
- **HTML escaping in the printable report.** Account names, owners, 529
  beneficiaries, and person names are user-entered strings. Escape every one
  with `escapeHtml` when rendering `#plan-report-view`.
- **Offline invariant and print privacy.** `tests/test_page_works_offline.py`
  forbids any external `<link>` / `<script>` URLs — keep all print styles
  inline in `frontend/index.html`. In `@media print`, never force `#app`
  visible when the login overlay is active.
- **Python 3.9 compatibility.** CI runs on `python:3.9`; avoid `X | Y` union
  type annotations and newer stdlib APIs (`sqlite3.Connection.backup` is
  available since Python 3.7 and works on 3.9).
