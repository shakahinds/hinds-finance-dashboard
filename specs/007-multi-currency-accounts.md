# 007: Multi-currency accounts

Issue: #7 · Status: Draft · Planner model: Google / google-vertex/gemini-4-neon (high)

## Goal

The household can assign a currency to every account (from 9 built-in common
currencies or any custom 3-letter ISO code), manage offline-first manual FX
rates to USD with an optional user-triggered "Fetch latest rates" button, and
see every financial view—Net Worth, Home, Spending / Cash Flow, Budget,
Investments, Retirement, Insurance, Rental, and the Printable Plan Report—roll
up cleanly into USD while displaying both native currency and USD-converted
amounts on foreign-currency accounts, transactions, and holdings.

## Non-goals

- No historical date-indexed FX rate table (no per-month or per-transaction
  historical exchange rates). One current configured `rate_to_usd` per currency
  is applied across all snapshots, transactions, holdings, and views.
- No selectable base reporting currency other than `USD`. All household totals,
  budgets, and retirement plan assumptions remain denominated in `USD`.
- No automatic background FX rate polling, scheduled fetches, or external
  network calls on page load or server startup. The app stays offline-first;
  remote fetching runs only when the user clicks "Fetch latest rates" (or calls
  `POST /api/fx-rates/fetch`).
- No per-transaction or per-holding currency override. Every transaction,
  snapshot, holding, equity grant, insurance policy, contribution source, and
  rental config inherits the currency of its parent `account_id`.
- No changes to the CSV column layout of `GET /api/transactions/export`, the
  response keys of `GET /api/home` or `GET /api/cashflow/transactions`, or the
  seeded demo accounts in `scripts/seed_demo_db.py` (all existing demo accounts
  default to `USD` so existing acceptance tests remain unchanged).
- No currency auto-detection during CSV/XLSX/PDF statement import. Imported
  rows are stored in the confirmed account's native currency as entered on the
  statement.

## Acceptance criteria

Terms used below:

- **Base reporting currency**: `USD`, with fixed `rate_to_usd = 1.0`.
- **Built-in currencies** (exact order): `USD`, `HKD`, `EUR`, `GBP`, `CAD`,
  `AUD`, `JPY`, `SGD`, `CHF`.
- **Currency code**: 3 ASCII uppercase letters (`^[A-Z]{3}$`), normalized on
  input via `strip().upper()`.
- **`rate_to_usd`**: positive finite float expressing how many USD equal 1 unit
  of the foreign currency (e.g., `0.128` means `1 HKD = $0.128 USD`).
- **USD conversion rule** (`_convert_usd(value, currency, rates)`):
  - When `currency == "USD"`, returns `value` unchanged (no floating-point
    drift on USD accounts).
  - When `currency != "USD"`, returns `round(value * rates[currency], 2) + 0.0`
    (cents-rounded, never `-0.0`).
  - Rounding each account snapshot, transaction, holding, or grant to USD cents
    at the conversion boundary guarantees that per-account/per-row USD figures
    sum exactly to group totals, Net Worth totals, Home totals, Cash Flow
    totals, Retirement buckets, and Plan Report totals with zero 1-cent drift.

"API and data changes" defines every schema, endpoint, status code, and field.
"Test setup" defines the **Multi-Currency Household** fixture referenced below.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated client, **when** it requests
   `GET /api/fx-rates`, `PUT /api/fx-rates/HKD`, `DELETE /api/fx-rates/HKD`, or
   `POST /api/fx-rates/fetch`, **then** every request returns `401`. **When** a
   signed-in client requests `GET /api/fx-rates` on a fresh database, **then**
   it returns `200` with `base_currency == "USD"`,
   `builtin_currencies == ["USD", "HKD", "EUR", "GBP", "CAD", "AUD", "JPY", "SGD", "CHF"]`,
   and `rates` containing all 9 built-in currencies in that exact order, each
   with `rate_to_usd > 0`, `USD` having `rate_to_usd == 1.0`,
   `source == "default"`, `is_builtin == true`, `account_count == 0`, and a
   UTC ISO-8601 `updated_at` timestamp.

2. **Given** a signed-in client, **when** it manages FX rates via
   `PUT /api/fx-rates/{currency}` and `DELETE /api/fx-rates/{currency}`,
   **then**:
   - `PUT /api/fx-rates/hkd` with `{"rate_to_usd": 0.13}` returns `200` with
     `currency == "HKD"`, `rate_to_usd == 0.13`, `source == "manual"`,
     `is_builtin == true`, and persists on subsequent `GET /api/fx-rates`;
   - `PUT /api/fx-rates/twd` with `{"rate_to_usd": 0.031}` returns `200` with
     `currency == "TWD"`, `rate_to_usd == 0.031`, `source == "manual"`,
     `is_builtin == false`, and appears after the 9 built-in currencies in
     `GET /api/fx-rates`;
   - `PUT /api/fx-rates/USD` with `{"rate_to_usd": 1.5}` returns `400`;
   - `PUT /api/fx-rates/US`, `PUT /api/fx-rates/EURO`, and
     `PUT /api/fx-rates/12A` return `400`;
   - `PUT /api/fx-rates/HKD` with `{"rate_to_usd": 0}` or
     `{"rate_to_usd": -0.5}` returns `422`;
   - `DELETE /api/fx-rates/USD` and `DELETE /api/fx-rates/HKD` return `400`;
   - `DELETE /api/fx-rates/TWD` returns `200` with
     `{"status": "ok", "currency": "TWD"}` when no account uses `TWD`, returns
     `404` when `TWD` is not in `fx_rates`, and returns `400` if at least one
     account has `currency == "TWD"`.

3. **Given** a signed-in client with custom currency `TWD` in `fx_rates` and a
   monkeypatched `_fetch_remote_fx_rates` helper, **when**
   `POST /api/fx-rates/fetch` is called:
   - with remote rates `{"HKD": 0.129, "EUR": 1.1, "TWD": 0.032, "BRL": 0.2}`,
     **then** it returns `200`, updates `HKD`, `EUR`, and `TWD` with
     `source == "fetched"` and a fresh UTC `updated_at`, keeps `USD` at `1.0`
     (`source == "default"`), does not insert untracked currency `BRL`, lists
     updated codes in `updated`, and lists tracked currencies missing from the
     remote payload in `skipped`;
   - with `_fetch_remote_fx_rates` raising a network error (e.g., `URLError` or
     `OSError`, simulating offline operation), **then** it returns `503` with a
     clear error `detail` and leaves every existing row in `fx_rates` unchanged.

4. **Given** a signed-in client creating and updating accounts via
   `POST /api/accounts` and `PATCH /api/accounts/{id}`, **then**:
   - omitting `currency` on `POST /api/accounts` defaults `currency` to `"USD"`
     on the returned account, `GET /api/accounts`, and
     `GET /api/accounts/missing-snapshot`;
   - passing `currency: "hkd"` normalizes and stores `"HKD"`;
   - passing a custom 3-letter currency `"TWD"` returns `400` before `TWD` has
     a row in `fx_rates`, and returns `200` with `currency == "TWD"` after
     `PUT /api/fx-rates/TWD`;
   - passing invalid codes (`"US"`, `"EURO"`, `"123"`, `""`) on `POST` or
     `PATCH`, or `currency: null` on `PATCH`, returns `400`;
   - `PATCH /api/accounts/{id}` without `currency` leaves the account's
     currency unchanged, and with a valid configured `currency` updates it and
     updates `account_count` in `GET /api/fx-rates`.

5. **Given** the Multi-Currency Household, **when**
   `GET /api/networth?start_month=2026-01&end_month=2026-02` and
   `GET /api/home` are requested, **then**:
   - `GET /api/networth` returns USD-converted `totals == {"assets": 81280.0,
     "liabilities": 5840.0, "net_worth": 75440.0}` and
     `sum(g["total"] for g in asset_groups) == 81280.0` (with `cash: 19680.0`,
     `investments: 27500.0`, `retirement: 34100.0`);
   - `change` reports `start_assets == 69400.0`, `start_liabilities == 7780.0`,
     `start_net_worth == 61620.0`, `assets_change == 11880.0`,
     `liabilities_change == -1940.0`, and `net_worth_change == 13820.0`;
   - `net_worth_by_month` is
     `[{"month": "2026-01", "net_worth": 61620.0}, {"month": "2026-02", "net_worth": 75440.0}]`;
   - each account row includes `currency`, `fx_rate_to_usd`, `native_balance`,
     `native_start_balance`, and `native_change_amount` alongside USD
     `balance`, `start_balance`, and `change_amount`—specifically `HK Savings`
     has `currency == "HKD"`, `native_balance == 60000.0`, `balance == 7680.0`,
     `native_change_amount == 10000.0`, `change_amount == 1280.0`, while
     `HK Credit Card` (saved as `-5000.0`) has `native_balance == 5000.0` and
     `balance == 640.0`, and `JP Loan` (saved as `800000.0`) has
     `native_balance == 800000.0` and `balance == 5200.0`;
   - `GET /api/home` `net_worth` has `total == 75440.0` (matching
     `GET /api/networth` `totals.net_worth` to the cent) and
     `change_1m == 13820.0`;
   - **when** `PUT /api/fx-rates/HKD` updates `rate_to_usd` to `0.13`, **then**
     stored native snapshot balances stay unchanged, `GET /api/networth`
     returns `totals == {"assets": 81400.0, "liabilities": 5850.0,
     "net_worth": 75550.0}`, and `GET /api/home` `net_worth.total == 75550.0`.

6. **Given** the Multi-Currency Household's `2026-02` transactions, **when**
   `GET /api/transactions` and `GET /api/transactions/export` are requested,
   **then**:
   - every row returned by `GET /api/transactions` includes `currency`,
     `fx_rate_to_usd`, native `amount`, and USD-converted `amount_usd` (e.g.,
     the `1000.0` HKD `Wellcome HK` charge has `currency == "HKD"`,
     `amount == 1000.0`, `amount_usd == 128.0`, `fx_rate_to_usd == 0.128`);
   - `GET /api/transactions?month=2026-02&min_amount=150&max_amount=1500`
     filters by USD magnitude (`abs(amount_usd)`), returning `US Market`
     (`$200.00`), `HK Bonus` (`$1,280.00`), and `PAYMENT THANK YOU`
     (`$160.00`), and excluding `Wellcome HK` (`$128.00`), `HK Cafe`
     (`$64.00`), `Wellcome Refund` (`$32.00`), and `Payroll` (`$5,000.00`);
   - `GET /api/transactions?month=2026-02&sort_by=amount&sort_dir=desc` orders
     rows by `amount_usd` descending (`Payroll` `$5,000.00` before `HK Bonus`
     `$1,280.00`, even though `10000 > 5000` in native units);
   - `GET /api/transactions/export?month=2026-02` returns the exact 7 CSV
     headers `["date", "description", "account_name", "account_type",
     "category", "type", "amount"]` with `amount` equal to each row's native
     `amount` formatted to 2 decimals.

7. **Given** the Multi-Currency Household's `2026-02` transactions and a
   `$250.00` USD `Groceries` budget for `2026-02`, **when** Cash Flow, Spending
   Summary, Home, and Spending Baseline endpoints are requested, **then**:
   - `GET /api/cashflow?month=2026-02` reports `2026-02` `income == 6280.0`,
     `spending == 360.0`, `net == 5920.0`, `savings_rate == 94.3`,
     `categories.income == [{"category": "Income", "amount": 6280.0, "count": 2}]`,
     and `categories.spending == [{"category": "Groceries", "amount": 296.0, "count": 3}, {"category": "Dining", "amount": 64.0, "count": 1}]`;
   - `GET /api/cashflow/transactions?month=2026-02&kind=spending&category=Groceries`
     returns `total == 296.0`, exact transaction keys
     `{"id", "date", "description", "account_name", "amount", "category", "counted"}`,
     with `Wellcome HK` having native `amount == 1000.0` and USD
     `counted == 128.0`, and `Wellcome Refund` having native `amount == -250.0`
     and USD `counted == -32.0`;
   - `GET /api/spending/summary?month=2026-02` returns `by_category` with
     `Groceries` `spent == 296.0` and `Dining` `spent == 64.0` (USD), and
     `by_account` entries carrying `currency`, USD `total`, and `native_total`
     (e.g., `HK Credit Card` has `currency == "HKD"`, `native_total == 0.0`,
     `total == 0.0`; `HK Savings` has `currency == "HKD"`,
     `native_total == 10000.0`, `total == 1280.0`);
   - `GET /api/home?month=2026-02` reports `cash_flow.income == 6280.0`,
     `cash_flow.spending == 360.0`, and `budget` with `budgeted == 250.0`,
     `spent == 296.0`, `over_count == 1`, and `Groceries` `over == true`;
   - `GET /api/spending/baseline` converts foreign-currency spending transactions
     AND foreign-currency emergency savings balances (an `HK Emergency Savings`
     account with `50000.0` HKD at `0.128` -> `$6,400.00` USD) into USD when
     computing monthly spending averages, medians, `emergency_fund.balance`,
     and `emergency_fund.months_covered`.

8. **Given** foreign-currency holdings on `EU Brokerage` (`EUR`, `1.10`) and
   unvested equity grants on an `HKD` (`0.128`) investment account, **when**
   `GET /api/holdings?account_id=...` and `GET /api/equity-grants` are
   requested, **then**:
   - `GET /api/holdings` returns each holding with `currency == "EUR"`,
     `fx_rate_to_usd == 1.1`, native `price` and `value`, and USD-converted
     `price_usd` and `value_usd` (e.g., `100` shares at `€50.00` / `€5,000.00`
     returns `price == 50.0`, `value == 5000.0`, `price_usd == 55.0`,
     `value_usd == 5500.0`);
   - `GET /api/equity-grants` returns `currency == "HKD"` and
     `fx_rate_to_usd == 0.128` on the account, native `grant_price` /
     `current_value` / `vested_value` / `unvested_value` plus
     `current_value_usd` / `vested_value_usd` / `unvested_value_usd` on each
     grant, and USD totals in `summary` (`total_vested_value`,
     `total_unvested_value`) matching `GET /api/networth`
     `unvested_equity_value`.

9. **Given** the Multi-Currency Household's `TW Retirement` (`TWD`, `0.031`,
   `1,100,000 TWD` = `$34,100.00` pretax), `EU Brokerage` (`EUR`, `1.10`,
   `25,000 EUR` = `$27,500.00` taxable), a `GBP` (`1.25`) retirement account
   with `retirement_contribution_sources` rows (`8,000 GBP` pretax =
   `$10,000.00`, `2,000 GBP` roth = `$2,500.00`), and an `HKD` (`0.128`)
   unvested equity grant worth `100,000 HKD` (`$12,800.00`) vesting next year,
   **when** `GET /api/retirement/accounts`, `POST /api/retirement`,
   `GET /api/retirement`, and `GET /api/retirement/stress-tests` are called,
   **then**:
   - `GET /api/retirement/accounts` returns `pretax_total == 44100.0`,
     `roth_total == 2500.0`, `taxable_investable_total == 27500.0`, with each
     account entry carrying `currency`, `fx_rate_to_usd`, `native_balance`
     (`1100000.0` for `TW Retirement`, `10000.0` for the `GBP` account), and
     USD `balance`, `pretax_balance`, `roth_balance`, plus `native_balance` on
     each `sources` entry;
   - `POST /api/retirement` and `GET /api/retirement` derive
     `current_balance == 74100.0`, `pretax_total == 44100.0`,
     `roth_total == 2500.0`, `taxable_investable_total == 27500.0`, and
     `rsu_vests` containing `12800.0` USD;
   - `GET /api/retirement/stress-tests` runs on those same USD-converted
     starting balances and RSU vests without error.

10. **Given** a foreign-currency insurance account (`HKD`, `0.128`, with a
    whole-life policy `face_amount = 1,000,000 HKD`, `annual_premium = 10,000 HKD`,
    and snapshot cash value `100,000 HKD`) and a foreign-currency rental
    property (`EUR`, `1.10`, snapshot `300,000 EUR`, rent `+2,000 EUR`,
    expense `-500 EUR`), **when** `GET /api/insurance-policies`,
    `GET /api/rental/summary`, and `GET /api/report/plan` are requested,
    **then**:
    - `GET /api/insurance-policies` returns `currency == "HKD"`,
      `fx_rate_to_usd == 0.128`, `native_cash_value == 100000.0`, USD
      `cash_value == 12800.0`, policy `face_amount_usd == 128000.0`,
      `annual_premium_usd == 1280.0`, and USD summary totals
      (`total_whole_life_coverage == 128000.0`,
      `total_whole_life_cash_value == 12800.0`);
    - `GET /api/rental/summary` returns `currency == "EUR"`,
      `fx_rate_to_usd == 1.1`, native `property_value == 300000.0` /
      `ytd_income == 2000.0` / `ytd_expenses == 500.0` / `ytd_net_profit == 1500.0`,
      USD equivalents (`property_value_usd == 330000.0`,
      `ytd_income_usd == 2200.0`, `ytd_expenses_usd == 550.0`,
      `ytd_net_profit_usd == 1650.0`), and unchanged yield percentages;
    - `GET /api/report/plan` returns USD-converted `net_worth` matching
      `GET /api/networth` and `GET /api/home` to the cent, USD
      `retirement.balances`, and `currency` + `native_balance` on every row in
      `accounts`.

11. **Given** a legacy pre-#7 SQLite database (with no `accounts.currency`
    column and no `fx_rates` table, including a pre-529 `accounts` table),
    **when** `init_db()` runs (directly or via `POST /api/restore`), **then**
    `accounts.currency` is added with `'USD'` for all existing rows, `fx_rates`
    is created and seeded with the 9 built-in currencies, and running
    `init_db()` again after a manual rate edit preserves the manual rate
    without overwriting it.

### UI (stage 6 verifies these on the running app)

12. **Given** the running dashboard on demo data, **when** the user opens the
    **Net Worth** tab, **then**:
    - the **Exchange Rates (to USD)** card displays `USD` (fixed at `1.0`) and
      the other 8 built-in currencies with editable `Rate to USD` inputs,
      inverse rate readouts (`1 USD = ...`), account counts, source/updated
      info, an **Add custom currency** form, and a **Fetch latest rates**
      button;
    - editing a currency's rate and clicking **Save** persists the rate and
      immediately recalculates Net Worth totals; adding and deleting an unused
      custom 3-letter currency works inline; clicking **Fetch latest rates**
      updates rates when online or shows a non-destructive offline error
      without losing manual rates;
    - the inline **+ Create a new account** forms (Net Worth, Spending, and
      Investments Real Estate) and the **Manage Accounts** table let the user
      choose any built-in or custom 3-letter currency (prompting for a rate
      when entering a new custom code), and the **Update Account Balance** form
      labels its balance input with the selected account's currency (e.g.,
      `Balance (HKD)`).

13. **Given** at least one foreign-currency account with a balance snapshot,
    transactions, and holdings on the running dashboard, **when** the user
    views **Net Worth**, **Home**, **Spending**, **Budget**, **Investments**,
    **Retirement**, and **Backup & Report**, **then**:
    - foreign-currency accounts, transactions, holdings, equity grants,
      retirement accounts, and plan-report account rows display BOTH native
      currency and USD-converted amounts (e.g., `HK$60,000.00` and `$7,680.00`),
      while USD accounts display clean USD amounts without duplicate native
      labels;
    - totals across Home, Net Worth, Cash Flow, Budget vs Actual, Investments,
      and Retirement roll up cleanly in USD;
    - the page loads zero external scripts, stylesheets, or network requests on
      initial load (`tests/test_page_works_offline.py` passes).

## Test setup

The **Multi-Currency Household** referenced in criteria 5–9 is created through
the HTTP API on an isolated test database:

- **FX rates** (set via `PUT /api/fx-rates/{currency}`):
  - `HKD`: `0.128`
  - `EUR`: `1.10`
  - `JPY`: `0.0065`
  - `TWD` (custom): `0.031`
- **Accounts** (created via `POST /api/accounts`, owner `"Alex"`):
  - `US Checking`: `checking`, `USD`, `tax_treatment: "n/a"`
  - `HK Savings`: `savings`, `HKD`, `tax_treatment: "n/a"`
  - `EU Brokerage`: `investment`, `EUR`, `tax_treatment: "taxable"`
  - `TW Retirement`: `retirement`, `TWD`, `tax_treatment: "pretax"`
  - `HK Credit Card`: `credit`, `HKD`, `tax_treatment: "n/a"`
  - `JP Loan`: `loan`, `JPY`, `tax_treatment: "n/a"`
- **Net worth snapshots** (native currency, via `POST /api/networth`):
  - `2026-01`: `US Checking` `10000.0`, `HK Savings` `50000.0`, `EU Brokerage`
    `20000.0`, `TW Retirement` `1000000.0`, `HK Credit Card` `-10000.0`,
    `JP Loan` `1000000.0`
  - `2026-02`: `US Checking` `12000.0`, `HK Savings` `60000.0`, `EU Brokerage`
    `25000.0`, `TW Retirement` `1100000.0`, `HK Credit Card` `-5000.0`,
    `JP Loan` `800000.0`
- **Transactions in `2026-02`** (native currency, via `POST /api/transactions`):
  - `US Checking` (`USD`): `2026-02-01` `"Payroll"` `+5000.0` `"Income"`,
    `2026-02-05` `"US Market"` `-200.0` `"Groceries"`
  - `HK Savings` (`HKD`): `2026-02-02` `"HK Bonus"` `+10000.0` `"Income"`
  - `HK Credit Card` (`HKD`): `2026-02-06` `"Wellcome HK"` `+1000.0`
    `"Groceries"`, `2026-02-10` `"HK Cafe"` `+500.0` `"Dining"`,
    `2026-02-12` `"Wellcome Refund"` `-250.0` `"Groceries"`,
    `2026-02-15` `"PAYMENT THANK YOU"` `-1250.0` `"Transfer"`
- **Budget in `2026-02`** (USD, via `POST /api/budgets`):
  - `Groceries`: `250.0`

## API and data changes

### Database schema and migrations (`backend/database.py`)

1. **`accounts.currency` column**:
   - Add `currency TEXT NOT NULL DEFAULT 'USD'` to `CREATE TABLE IF NOT EXISTS accounts` in `SCHEMA`.
   - Add `_migrate_accounts_currency(conn: sqlite3.Connection) -> None`: checks
     `PRAGMA table_info(accounts)`; if `"currency"` is absent, runs
     `ALTER TABLE accounts ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD'`,
     and backfills any null/blank value to `'USD'`.
   - Call `_migrate_accounts_currency(conn)` in `init_db()` **after**
     `_migrate_accounts_type_check_529(conn)` so legacy table rebuilds can never
     drop the `currency` column.
   - Do **not** add `accounts.currency` or `fx_rates` to
     `_REQUIRED_RESTORE_SCHEMA` in `backend/main.py` so backups created before
     Feature #7 restore and migrate forward cleanly.

2. **`fx_rates` table and offline defaults**:
   - Add to `SCHEMA`:

     ```sql
     CREATE TABLE IF NOT EXISTS fx_rates (
         currency TEXT PRIMARY KEY,
         rate_to_usd REAL NOT NULL CHECK (rate_to_usd > 0),
         source TEXT NOT NULL DEFAULT 'default',
         updated_at TEXT NOT NULL
     );
     ```

   - Define canonical built-in list and offline baseline rates in
     `backend/database.py`:

     ```python
     BUILTIN_CURRENCIES: tuple[str, ...] = (
         "USD",
         "HKD",
         "EUR",
         "GBP",
         "CAD",
         "AUD",
         "JPY",
         "SGD",
         "CHF",
     )
     DEFAULT_FX_RATES: list[tuple[str, float]] = [
         ("USD", 1.0),
         ("HKD", 0.128205),
         ("EUR", 1.08),
         ("GBP", 1.27),
         ("CAD", 0.73),
         ("AUD", 0.65),
         ("JPY", 0.0067),
         ("SGD", 0.74),
         ("CHF", 1.13),
     ]
     ```

   - In `init_db()`, seed `DEFAULT_FX_RATES` with `INSERT OR IGNORE`
     (`source = 'default'`, UTC ISO-8601 `updated_at`), so fresh and migrated
     databases work offline immediately while manual or fetched rates are never
     overwritten.

### Conversion and validation helpers (`backend/main.py`)

- `_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")`
- `_normalize_currency(raw: str) -> str`: strips and uppercases; raises `400`
  if not matching `_CURRENCY_RE`.
- `_ensure_currency_configured(conn, currency: str) -> None`: verifies
  `SELECT 1 FROM fx_rates WHERE currency = ?` exists; otherwise raises `400`
  with detail `f"No FX rate configured for currency '{currency}'. Add an FX rate first."`.
- `_fx_rate_map(conn) -> dict[str, float]`: returns `{currency: rate_to_usd}`
  from `fx_rates`, always containing `"USD": 1.0`.
- `_convert_usd(value: float, currency: str, rates: dict[str, float]) -> float`:
  returns `value` when `currency == "USD"`, else
  `_cents(value * rates.get(currency, 1.0))`.
- `_fetch_remote_fx_rates(timeout: float = 10.0) -> dict[str, float]`: fetches
  `https://open.er-api.com/v6/latest/USD` using Python stdlib `urllib.request`,
  validates `result == "success"` and positive finite rates, and returns
  `{code: round(1.0 / foreign_per_usd, 8)}` for valid 3-letter codes (`USD`
  always `1.0`). Zero new runtime packages in `requirements.txt`.

### New endpoints (`backend/main.py`)

All new endpoints require an authenticated session (`require_session`
middleware; none are auth-exempt).

- **`GET /api/fx-rates`**:
  - Returns:

    ```json
    {
      "base_currency": "USD",
      "builtin_currencies": ["USD", "HKD", "EUR", "GBP", "CAD", "AUD", "JPY", "SGD", "CHF"],
      "rates": [
        {
          "currency": "USD",
          "rate_to_usd": 1.0,
          "source": "default",
          "updated_at": "2026-12-28T00:00:00Z",
          "is_builtin": true,
          "account_count": 7
        }
      ]
    }
    ```

  - Ordering: `BUILTIN_CURRENCIES` first in canonical order, then custom
    currencies sorted alphabetically.

- **`PUT /api/fx-rates/{currency}`**:
  - Request body: `{"rate_to_usd": float}` (`Field(..., gt=0, allow_inf_nan=False)` -> `422` for `<= 0`, `NaN`, or `Infinity`).
  - Normalizes `{currency}` (`400` if invalid 3-letter code; `400` if `"USD"`).
  - Upserts row with `source = "manual"` and current UTC ISO-8601 `updated_at`.
  - Returns the saved `FxRateOut` object (`currency`, `rate_to_usd`, `source`,
    `updated_at`, `is_builtin`, `account_count`).

- **`DELETE /api/fx-rates/{currency}`**:
  - Normalizes `{currency}` (`400` if invalid 3-letter code).
  - Returns `400` if in `BUILTIN_CURRENCIES` or referenced by any row in
    `accounts`; returns `404` if not present in `fx_rates`.
  - Deletes the row and returns `{"status": "ok", "currency": currency}`.

- **`POST /api/fx-rates/fetch`**:
  - Calls `_fetch_remote_fx_rates()`. On `URLError`, `TimeoutError`, `OSError`,
    `ValueError`, or invalid response payload, does not modify `fx_rates` and
    raises `HTTPException(status_code=503, detail=...)`.
  - Updates every existing non-USD row in `fx_rates` whose currency appears in
    the fetched map (`source = "fetched"`, fresh UTC `updated_at`). Never adds
    untracked currencies and never alters `USD`.
  - Returns `{"base_currency": "USD", "updated": [...], "skipped": [...], "fetched_at": "...", "rates": [...]}`.

### Changed endpoints (`backend/main.py`)

All existing response keys stay intact so every existing acceptance test
passes unchanged:

- **Accounts (`GET/POST /api/accounts`, `GET /api/accounts/missing-snapshot`, `PATCH /api/accounts/{id}`)**:
  - Add `currency: str = "USD"` to `AccountIn` / `AccountOut` and
    `currency: Optional[str] = None` to `AccountPatch`.
  - Validate and normalize `currency` and enforce `_ensure_currency_configured`
    on `POST` and `PATCH` (`400` on invalid code, `null` on `PATCH`, or
    unconfigured currency).
- **Net Worth (`GET /api/networth`, `POST /api/networth`)**:
  - `POST /api/networth`: stores native `balance`; `NetWorthSnapshotOut` adds
    `currency: str = "USD"` and `balance_usd: Optional[float] = None`.
  - `GET /api/networth`: converts every snapshot balance with `_convert_usd`
    before computing `totals`, `change`, `net_worth_by_month`, `by_type`, and
    `asset_groups` (all exact same keys, in USD). Each `snapshots[i]` adds
    `currency`, `balance_usd`, `fx_rate_to_usd`. Each `accounts[i]` keeps USD
    `balance`, `start_balance`, `change_amount` and adds `currency`,
    `fx_rate_to_usd`, `native_balance`, `native_start_balance`,
    `native_change_amount`. `unvested_equity_value` is USD.
- **Home (`GET /api/home`)**:
  - Exact same response shape; `_home_net_worth`, `_cash_flow_by_month`,
    `_home_budget`, and `_saved_retirement` all operate on USD-converted values
    so `net_worth.total` matches `GET /api/networth` `totals.net_worth` to the
    cent.
- **Transactions (`GET/POST /api/transactions`, `PATCH /api/transactions/{id}`, `GET /api/transactions/export`)**:
  - `TransactionOut` adds `currency: str = "USD"`, `amount_usd: float`, and
    `fx_rate_to_usd: float = 1.0`, while `amount` stays native.
  - `_query_transactions` joins `fx_rates` (`COALESCE(fx.rate_to_usd, 1.0)`) so
    `min_amount`, `max_amount`, and `sort_by=amount` compare in USD.
  - `GET /api/transactions/export` keeps its exact 7 CSV columns with native
    `amount`.
- **Spending & Cash Flow (`GET /api/spending/summary`, `GET /api/spending/baseline`, `GET /api/cashflow`, `GET /api/cashflow/transactions`)**:
  - `counted_transactions` passes `_convert_usd(r["amount"], r["currency"], rates)`
    to `classify_transaction`, converting Cash Flow, Home, and Spending
    Baseline to USD.
  - `GET /api/cashflow/transactions` preserves the exact 7 transaction keys
    (`id`, `date`, `description`, `account_name`, `amount` [native],
    `category`, `counted` [USD]).
  - `GET /api/spending/summary` converts transactions to USD for `by_category`
    (`total`, `spent`) and `by_account` (`total`), and adds `currency` and
    `native_total` to each `by_account` row.
  - `GET /api/spending/baseline` also converts `emergency_fund` savings
    balances to USD.
- **Holdings (`GET /api/holdings`)**:
  - `HoldingOut` adds `currency: str = "USD"`, `fx_rate_to_usd: float = 1.0`,
    `price_usd: Optional[float] = None`, `value_usd: Optional[float] = None`,
    while `price` and `value` stay native.
- **Equity Grants (`GET /api/equity-grants`)**:
  - `EquityGrantAccount` adds `currency` and `fx_rate_to_usd`;
    `EquityGrantEntry` adds `current_value_usd`, `vested_value_usd`,
    `unvested_value_usd`; `EquityGrantsSummary` totals and
    `_total_unvested_equity_value` are in USD.
- **Retirement (`GET /api/retirement/accounts`, `GET/POST /api/retirement`, `GET /api/retirement/stress-tests`)**:
  - `_retirement_buckets` converts snapshot balances, contribution source rows,
    and investment balances to USD. `RetirementAccountEntry` keeps USD
    `balance`, `pretax_balance`, `roth_balance` and adds `currency`,
    `fx_rate_to_usd`, `native_balance`. `ContributionSourceEntry` keeps USD
    `balance` and adds `native_balance`. `_prepare_retirement_projection_inputs`
    converts unvested RSU grants to USD.
- **Insurance (`GET /api/insurance-policies`)**:
  - `InsurancePolicyAccount` keeps USD `cash_value` and adds `currency`,
    `fx_rate_to_usd`, `native_cash_value`; `InsurancePolicyEntry` adds
    `face_amount_usd`, `monthly_benefit_usd`, `annual_premium_usd`;
    `InsurancePoliciesSummary` totals are in USD.
- **Rental (`GET /api/rental/summary`)**:
  - Adds `currency`, `fx_rate_to_usd` (on top level and `account`) plus
    `property_value_usd`, `ytd_income_usd`, `ytd_expenses_usd`,
    `ytd_net_profit_usd`.
- **Plan Report (`GET /api/report/plan`)**:
  - Converts `net_worth` and `accounts[i].balance` / `net_worth_contribution`
    to USD, and adds `currency` and `native_balance` on each `accounts[i]` row
    while keeping `net_worth` and `retirement.balances` keys unchanged.

## UI changes

All changes live in `frontend/index.html` with no external scripts or requests:

1. **Shared currency formatting helpers**:
   - Symbol map for built-ins (`USD: "$"`, `HKD: "HK$"`, `EUR: "€"`,
     `GBP: "£"`, `CAD: "CA$"`, `AUD: "A$"`, `JPY: "¥"`, `SGD: "S$"`,
     `CHF: "CHF "`) and `"<CODE> "` fallback for custom 3-letter codes.
   - `formatNativeMoney(amount, currency)`: formats signed native figures
     (`JPY` with 0–2 decimals, other currencies with 2 decimals).
   - `formatDualUsdPrimary(usdAmount, nativeAmount, currency)` and
     `formatDualNativePrimary(nativeAmount, usdAmount, currency)`: for `USD`,
     renders plain USD; for foreign currencies, renders both native and USD
     amounts cleanly (muted secondary figure).

2. **Net Worth tab — `💱 Exchange Rates (to USD)` card**:
   - Placed on the **Net Worth** tab alongside **Manage Accounts**.
   - Shows a **Fetch latest rates** button (`POST /api/fx-rates/fetch`), status
     feedback banner (handles `503` offline errors without clearing rates),
     editable rate table (`Currency`, `Rate to USD`, `Inverse`, `Accounts`,
     `Source / Updated`, `Save` / `Delete`), and an inline **Add custom
     currency** form (`3-letter code`, `Rate to USD`, `Add Rate`).
   - Saving, fetching, or deleting a rate reloads the FX rates card, refreshes
     currency dropdowns, and reloads Net Worth data so totals update immediately.

3. **Account creation & editing controls**:
   - Inline **+ Create a new account** forms on **Net Worth** (`nw-new-account`),
     **Spending** (`csv-new-account`), and **Investments** (`re-new-account`)
     each gain a **Currency** dropdown (built-in currencies + configured custom
     currencies + `"Custom…"` revealing inline 3-letter code and Rate to USD
     inputs).
   - **Manage Accounts** table gains a **Currency** column with an inline
     dropdown (`"Custom…"` supported) saved via `PATCH /api/accounts/{id}`.
   - **Update Account Balance** (Net Worth tab) and **Real Estate Value**
     (Investments tab) dynamically label their balance input with the selected
     account's currency (e.g., `Balance (HKD)`).

4. **Dual native + USD display across all tabs**:
   - **Net Worth**: Accounts table shows currency badge on foreign account
     names and displays USD balance/change with muted native balance/change
     underneath; totals, asset groups, and chart are in USD.
   - **Home**: Net Worth, Cash Flow, Budget progress, and Retirement cards
     display USD-converted totals seamlessly.
   - **Spending**: Transactions ledger shows native amount with muted USD
     equivalent for foreign accounts, and computes the filtered `Net` summary
     using `amount_usd`; Cash Flow category drilldown labels native `Amount`
     with the account's currency and USD `Counted`; By Account bar chart uses
     USD `total` with native total in tooltips.
   - **Budget**: Budget vs Actual compares USD budgets against USD-converted
     `spent` from `GET /api/spending/summary`.
   - **Investments**: Investment Accounts table reads from `GET /api/networth`
     `accounts` to show USD + native balance; Holdings table shows native + USD
     Price and Value on foreign accounts; Equity Grants table shows native +
     USD values with USD summary totals.
   - **Retirement**: Your Retirement Accounts shows currency badge and USD +
     native balance on foreign accounts; totals, projections, and stress tests
     are in USD.
   - **Insurance & Rental**: Insurance rows show native + USD coverage/cash
     value on foreign accounts; Rental summary displays native currency with
     USD equivalents on foreign properties.
   - **Backup & Report**: Plan Summary Report Account Balances shows USD +
     native balance on foreign accounts; summary totals are in USD.

## Planner's choices the owner can change

1. **Require an FX rate before assigning a custom currency to an account.**
   All 9 built-in currencies are pre-seeded, so they work immediately; a custom
   code like `TWD` must have a row in `fx_rates` before `POST`/`PATCH /api/accounts`
   accepts it (and the UI handles adding the rate inline when `"Custom…"` is
   chosen). *The other choice*: allow creating an account with an unrated custom
   currency and exclude it from USD totals with a missing-rate warning banner.
   That would add `null` USD fields and partial-total states across every view.
2. **Place the Exchange Rates card on the Net Worth tab (next to Manage Accounts).**
   Keeps all account and currency settings together without adding a 9th
   top-level tab. *The other choice*: add a dedicated Settings / Currencies tab
   in the top navigation bar.
3. **Use `open.er-api.com/v6/latest/USD` (keyless, stdlib `urllib.request`) for the optional "Fetch latest rates" button.**
   Requires no API key and no new Python package in `requirements.txt`, and
   supports all 9 built-ins plus 150+ custom ISO codes. *The other choice*: use
   ECB/Frankfurter (`api.frankfurter.app`, fewer currencies—no `TWD`/`VND`) or
   require an API key in `.env`.
4. **Filter `min_amount`/`max_amount` and sort `sort_by=amount` on `GET /api/transactions` in USD, while keeping CSV export's `amount` column in native currency.**
   Makes cross-currency filtering and sorting meaningful while keeping
   `GET /api/transactions/export` 100% compatible with Spec 019's 7-column CSV
   contract. *The other choice*: filter/sort by raw native magnitude, or add
   extra `currency`/`amount_usd` columns to CSV export (which would require
   updating Spec 019's acceptance test).
5. **Pre-seed offline baseline rates for the 9 built-in currencies in `init_db()` (`INSERT OR IGNORE`).**
   Ensures foreign accounts in common currencies immediately convert offline on
   day one while never overwriting user-edited or fetched rates. *The other
   choice*: seed only `USD = 1.0` and require manual entry before creating any
   foreign account.

## Risks for the reviewer

- **1-cent rounding drift between views**: Converting each snapshot or
  transaction to USD cents at the conversion boundary (`_convert_usd`) before
  summing prevents `sum(asset_groups) != totals.assets` and keeps
  `GET /api/networth`, `GET /api/home`, and `GET /api/report/plan` equal to the
  cent. Verify that `net_worth_totals`, `_display_balance`, `asset_groups`,
  `_home_net_worth`, and `get_plan_report` all use the exact same `_convert_usd`
  helper.
- **Debt sign normalization with FX**: Foreign liabilities (`credit`, `loan`)
  may be saved as either positive (`800000.0`) or negative (`-5000.0`). Check
  that `abs()` is applied consistently for both `native_balance` and USD
  `balance`, and that `net_worth_value` always subtracts `abs(balance_usd)`.
- **Migration order on live and restored databases**: `_migrate_accounts_currency`
  must run **after** `_migrate_accounts_type_check_529`, because the 529 table
  rebuild copies a fixed column list that predates `currency`. Also verify that
  `_REQUIRED_RESTORE_SCHEMA` does not require `accounts.currency` or `fx_rates`,
  so pre-#7 backups restore cleanly.
- **Existing acceptance test strictness**: `test_014_home_overview.py` asserts
  exact dict equality on `GET /api/home`; `test_015_cash_flow.py` asserts exact
  7 keys on `GET /api/cashflow/transactions` rows; `test_019` asserts exact 7
  CSV headers on `GET /api/transactions/export`; `test_020` asserts exact keys
  on `totals`, `change`, `net_worth_by_month`, and `asset_groups`; `test_030`
  asserts exact demo totals from `scripts/seed_demo_db.py` and exact keys on
  `net_worth` and `retirement.balances`. Verify all 421 existing tests pass
  without modifying any file under `tests/acceptance/`.
- **Rate precision for low-unit currencies**: Never round `rate_to_usd` to 2
  decimal places when storing or fetching (`JPY` `0.0067` or `VND` `0.00004`
  would truncate to `0.00` or lose significant digits). Store full `REAL` in
  SQLite and keep at least 8 decimal places when inverting fetched rates.
- **Retirement contribution source rows & RSU vests**: Foreign retirement
  accounts with `retirement_contribution_sources` rows and foreign `equity_grants`
  feeding `rsu_vests` in `_prepare_retirement_projection_inputs` are easy to
  miss because they bypass `net_worth_snapshots`. Check both query paths join
  `accounts.currency` and convert to USD.
- **Frontend mixed-currency ledger Net & offline safety**: Check that
  `computeTransactionsNet` in `frontend/index.html` sums `amount_usd` (not
  native `amount`) and that `frontend/index.html` contains zero external URLs
  (the Fetch button calls `${API}/fx-rates/fetch` on the local backend).
