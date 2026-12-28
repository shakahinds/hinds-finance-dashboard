# 027: Recurring charges and subscriptions

Issue: #27 · Status: Draft · Planner model: Gemini 4 Neon (High) (Google)

## Goal

The Spending tab gains a dedicated **Recurring & Subscriptions** card that automatically detects monthly and yearly recurring charges across imported checking and credit card spending, reports total monthly equivalent and total yearly cost, distinguishes fixed subscriptions from variable recurring bills, and flags newly emerging series and meaningful price increases. The household can dismiss false positives (such as a frequent restaurant) and view or restore dismissed merchants at any time, persisted in SQLite.

## Non-goals

- No new top-level navigation tab; this adds a section inside the existing **Spending** tab (`#tab-spending`).
- No changes to `classify_transaction`, `GET /api/home`, `GET /api/spending/summary`, `GET /api/spending/baseline`, `GET /api/cashflow`, `GET /api/cashflow/transactions`, `GET /api/transactions`, or `GET /api/transactions/export`.
- No changes to `scripts/seed_demo_db.py` (existing acceptance tests assert exact transaction counts on the demo seed, and the demo seed already produces realistic recurring fixed/variable series, price changes, weekly non-recurring groceries, and excluded transfers/income).
- No weekly, biweekly, or quarterly cadence detection in v1 (`monthly` and `yearly` only).
- No manual creation of custom recurring reminders, predicted upcoming-bill calendars, push/email alerts, or automatic cancellation links.
- No flagging of price decreases as `Price Change` (increases only).
- No changes to other tabs (Home, Budget, Net Worth, Investments, Rental, Retirement, Backup/Plan Report) or browser test tooling.

## Acceptance criteria

Terms used below:

- **Counted spending charge**: a transaction on a `checking`, `savings`, or `credit` account for which `classify_transaction(..., count_rental_costs=True)` returns `Counted(kind="spending", category=..., amount=spent)` with `spent > 0` (thus excluding income, transfers, card payments, savings/investment/loan/property accounts, credit card refunds, reimbursements, and `$0` voids).
- **`as_of_date`**: the latest ISO date (`YYYY-MM-DD`) among all counted spending charges in the database (`null` when there are none). Anchoring recency to `as_of_date` instead of `date.today()` keeps offline monthly statement imports consistent regardless of the day of the month.

"API and data changes" specifies the exact merchant normalization pipeline, cadence rules, `Fixed`/`Variable` spread formula, `New` and `Price Change` rules, response shapes, and SQLite schema. "Test setup" shows how to construct each test dataset through the HTTP API.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated client (session cookies cleared), **when** it calls `GET /api/spending/recurring`, `POST /api/spending/recurring/dismiss`, or `DELETE /api/spending/recurring/dismiss?merchant_key=streamflix`, **then** every request returns `401`. **Given** a signed-in client on an empty database (no accounts or transactions), **when** it calls `GET /api/spending/recurring`, **then** it returns `200` with `as_of_date == null`, `total_monthly_equivalent == 0.0`, `total_yearly_cost == 0.0`, `active_count == 0`, `fixed_count == 0`, `variable_count == 0`, `new_count == 0`, `price_change_count == 0`, `dismissed_count == 0`, `series == []`, and `dismissed == []`.
2. **Given** a household with `Checking` (`checking`), `Card` (`credit`), `Savings` (`savings`), and `Brokerage` (`investment`) accounts containing four monthly transactions (`2026-01`, `2026-02`, `2026-03`, `2026-04`) for each of:
   - `GYM MEMBERSHIP` on `Checking` (`-45.00`, `Subscriptions`, day 10),
   - `CLOUD STORAGE` on `Card` (`9.99`, `Subscriptions`, day 12) **plus** one credit card refund `CLOUD STORAGE` (`-9.99`, `Subscriptions`, `2026-03-15`),
   - `ZELLE PAYMENT TO CLEANER` on `Checking` (`-120.00`, `Transfer`, day 14 — P2P payment counted as spending by `classify_transaction`),
   - `ACME PAYROLL` on `Checking` (`5000.00`, `Income`, day 1),
   - `TRANSFER TO SAVINGS` on `Checking` (`-500.00`, `Transfer`, day 5),
   - `PAYMENT TO METRO CARD` on `Checking` (`-800.00`, `Uncategorized`, day 20) and `PAYMENT THANK YOU` on `Card` (`-800.00`, `Transfer`, day 20),
   - `SAVINGS FEE` on `Savings` (`-10.00`, `Fees/Interest`, day 8),
   - `ADVISORY FEE` on `Brokerage` (`-25.00`, `Fees/Interest`, day 9),
   - `MYSTERY DEPOSIT` on `Checking` (`100.00`, `Uncategorized`, day 16),
   - `ZERO VOID` on `Card` (`0.00`, `Shopping`, day 18),
   **when** `GET /api/spending/recurring` is requested, **then** it returns `200` with `as_of_date == "2026-04-14"`, `active_count == 3`, `total_yearly_cost == 2099.88`, `total_monthly_equivalent == 174.99`, and `series` containing **only** `[zelle payment to cleaner, gym membership, cloud storage]` in that order (by `annualized_cost DESC`):
   - `zelle payment to cleaner`: `latest_amount == 120.0`, `annualized_cost == 1440.0`, `category == "Transfer"`, `account_name == "Checking"`;
   - `gym membership`: `latest_amount == 45.0`, `annualized_cost == 540.0`, `category == "Subscriptions"`, `account_name == "Checking"`;
   - `cloud storage`: `latest_amount == 9.99`, `annualized_cost == 119.88`, `occurrence_count == 4` (the `-9.99` refund is ignored and does not break the monthly cadence).
3. **Given** a `Card` (`credit`) account with noisy merchant descriptions across consecutive monthly dates:
   - `"NETFLIX.COM #884210 01/15"`, `"Netflix.com #119900 02/15"`, `"NETFLIX.COM #550012 03/15"`, `"netflix.com #778899 04/15"` (`15.99` on the 15th of Jan–Apr 2026),
   - `"SPOTIFY USA *4A91B2 CARD 4821"`, `"SPOTIFY USA *8C32F1 XXXX4821"`, `"SPOTIFY USA *9D10E4 **4821"`, `"SPOTIFY USA *2F77A1 X4821"` (`11.99` on the 16th of Jan–Apr 2026),
   - `"T-MOBILE BILL STORE 0412 2026-01-20"`, `"T-MOBILE BILL REF 991204 2026-02-20"`, `"T-MOBILE BILL INV 332100 2026-03-20"`, `"T-MOBILE BILL - 00841299 2026-04-20"` (`85.00` on the 20th of Jan–Apr 2026),
   - `"MICROSOFT 365"` (`9.99` on `2026-02-10`, `2026-03-10`, `2026-04-10`),
   - `"1PASSWORD"` (`4.99` on `2026-02-11`, `2026-03-11`, `2026-04-11`),
   **when** `GET /api/spending/recurring` is requested, **then** it returns `200` with `active_count == 5`, and `series` contains merged entries with exact keys and display names:
   - `t-mobile bill` / `"T-mobile Bill"` (`occurrence_count == 4`, `annualized_cost == 1020.0`),
   - `netflix.com` / `"Netflix.com"` (`occurrence_count == 4`, `annualized_cost == 191.88`),
   - `spotify usa` / `"Spotify Usa"` (`occurrence_count == 4`, `annualized_cost == 143.88`),
   - `microsoft 365` / `"Microsoft 365"` (`occurrence_count == 3`, `annualized_cost == 119.88` — trailing 3-digit brand number preserved),
   - `1password` / `"1password"` (`occurrence_count == 3`, `annualized_cost == 59.88` — leading brand digit preserved).
4. **Given** a `Card` (`credit`) account anchored at `as_of_date = 2026-04-25` (via a one-off `"ONE OFF SHOP"`, `30.00`, `2026-04-25`) containing:
   - `"INTERNET CO"` (`70.00` on `2026-01-20`, `2026-02-20`, `2026-03-20`, `2026-04-20` — 4 monthly charges, 2nd charge 64 days before `as_of_date`),
   - `"NEW MUSIC APP"` (`10.99` on `2026-03-18`, `2026-04-18` — 2 recent monthly charges),
   - `"NEW CLOUD BACKUP"` (`5.00` on `2026-02-24`, `2026-03-24`, `2026-04-24` — 3 monthly charges, 2nd charge 32 days before `as_of_date`),
   - `"DOMAIN REGISTRAR"` (`120.00` on `2024-01-15`, `2025-01-15`, `2026-01-15` — 3 yearly charges, 2nd charge 465 days before `as_of_date`),
   - `"ANNUAL WAREHOUSE CLUB"` (`65.00` on `2025-04-10`, `2026-04-10` — 2 yearly charges, 2nd charge 15 days before `as_of_date`),
   - `"REJOINED STREAMING"` (`14.00` on `2024-06-01`, then `2026-02-15`, `2026-03-15`, `2026-04-15` — stray old purchase before active 3-month run),
   - `"WEEKLY GROCER"` (`100.00` every 7 days: `2026-03-28`, `2026-04-04`, `2026-04-11`, `2026-04-18`, `2026-04-25`),
   - `"BIWEEKLY LAWN"` (`60.00` every 14 days: `2026-03-14`, `2026-03-28`, `2026-04-11`, `2026-04-25`),
   - `"RANDOM CAFE"` (`12.00` on `2026-02-01`, `2026-03-03`, `2026-03-10` — latest gap 7 days),
   - `"OLD GYM"` (`50.00` on `2025-11-10`, `2025-12-10`, `2026-01-10`, `2026-02-10` — stale monthly, last charge 74 days before `as_of_date` > 45),
   - `"OLD MAGAZINE"` (`40.00` on `2024-02-01`, `2025-02-01` — stale yearly, last charge 448 days before `as_of_date` > 400),
   **when** `GET /api/spending/recurring` is requested, **then** it returns `200` with `as_of_date == "2026-04-25"`, `active_count == 6`, `new_count == 4`, `total_yearly_cost == 1384.88`, `total_monthly_equivalent == 115.41`, excluding `one off shop`, `weekly grocer`, `biweekly lawn`, `random cafe`, `old gym`, and `old magazine`, and returning these exact 6 series:
   - `internet co`: `cadence == "monthly"`, `occurrence_count == 4`, `is_new == false`, `monthly_equivalent == 70.0`, `annualized_cost == 840.0`;
   - `rejoined streaming`: `cadence == "monthly"`, `occurrence_count == 3`, `first_charge_date == "2026-02-15"`, `is_new == true`, `monthly_equivalent == 14.0`, `annualized_cost == 168.0`;
   - `new music app`: `cadence == "monthly"`, `occurrence_count == 2`, `is_new == true`, `monthly_equivalent == 10.99`, `annualized_cost == 131.88`;
   - `domain registrar`: `cadence == "yearly"`, `occurrence_count == 3`, `is_new == false`, `monthly_equivalent == 10.0`, `annualized_cost == 120.0`;
   - `annual warehouse club`: `cadence == "yearly"`, `occurrence_count == 2`, `is_new == true`, `monthly_equivalent == 5.42`, `annualized_cost == 65.0`;
   - `new cloud backup`: `cadence == "monthly"`, `occurrence_count == 3`, `is_new == true`, `monthly_equivalent == 5.0`, `annualized_cost == 60.0`.
5. **Given** a `Card` (`credit`) account containing monthly series on `2026-01-10`, `2026-02-10`, `2026-03-10`, `2026-04-10` plus one yearly series on `2025-04-05`, `2026-04-05`:
   - `"FIXED SUB"`: `[15.99, 15.99, 15.99, 15.99]`,
   - `"SLIGHT VARIANCE PHONE"`: `[100.00, 102.00, 104.00, 106.00]` (`+3.9%` over prior median `102.00`, spread `5.8% <= 10%`),
   - `"TINY APP"`: `[4.00, 4.00, 4.00, 4.99]` (`+$0.99`, `< $1.00` despite `+24.8%`),
   - `"EXACT BOUNDARY"`: `[21.00, 21.00, 21.00, 22.05]` (exact `+5.0%` and `+$1.05 >= $1.00`),
   - `"HIKED SUB"`: `[15.99, 15.99, 15.99, 19.99]` (`+$4.00`, `+25.0%` hike on a fixed subscription),
   - `"ELECTRIC CO"`: `[180.00, 240.00, 195.00, 290.00]` (variable utility spiking over prior median `195.00`),
   - `"DISCOUNTED SUB"`: `[20.00, 20.00, 20.00, 15.00]` (price decrease),
   - `"ANNUAL MEMBERSHIP"`: `[119.00, 139.00]` on `2025-04-05`, `2026-04-05`,
   **when** `GET /api/spending/recurring` is requested, **then** it returns `200` with `price_change_count == 4`, `fixed_count == 4`, `variable_count == 4`, and:
   - `fixed sub`: `amount_type == "fixed"`, `price_change == null`;
   - `slight variance phone`: `amount_type == "fixed"`, `price_change == null`;
   - `tiny app`: `amount_type == "variable"`, `price_change == null`;
   - `exact boundary`: `amount_type == "fixed"`, `price_change == {"prior_amount": 21.0, "current_amount": 22.05, "delta_amount": 1.05, "delta_pct": 5.0, "annual_impact": 12.6}`;
   - `hiked sub`: `amount_type == "fixed"` (prior baseline spread `0% <= 10%`), `price_change == {"prior_amount": 15.99, "current_amount": 19.99, "delta_amount": 4.0, "delta_pct": 25.0, "annual_impact": 48.0}`;
   - `electric co`: `amount_type == "variable"`, `price_change == {"prior_amount": 195.0, "current_amount": 290.0, "delta_amount": 95.0, "delta_pct": 48.7, "annual_impact": 1140.0}`;
   - `discounted sub`: `amount_type == "variable"`, `price_change == null`;
   - `annual membership`: `cadence == "yearly"`, `amount_type == "variable"`, `price_change == {"prior_amount": 119.0, "current_amount": 139.0, "delta_amount": 20.0, "delta_pct": 16.8, "annual_impact": 20.0}`.
6. **Given** a `Card` (`credit`) account with two active monthly series (`"APPLE.COM/BILL"`, `12.99`, and `"STREAMFLIX"`, `15.99`, on `2026-01-10`, `2026-02-10`, `2026-03-10`, `2026-04-10`):
   - **When** `POST /api/spending/recurring/dismiss` is called with `{"merchant_key": "apple.com/bill", "merchant_name": "Apple.com/bill"}`, **then** it returns `200` with `merchant_key == "apple.com/bill"`, `merchant_name == "Apple.com/bill"`, and non-empty `dismissed_at`; and `GET /api/spending/recurring` returns `active_count == 1`, `total_yearly_cost == 191.88`, `total_monthly_equivalent == 15.99`, `dismissed_count == 1`, `series` containing only `streamflix`, and `dismissed` containing `apple.com/bill` with `cadence == "monthly"`, `latest_amount == 12.99`, `annualized_cost == 155.88`, `last_charge_date == "2026-04-10"`.
   - **When** `POST /api/spending/recurring/dismiss` is called a second time with `{"merchant_key": "  APPLE.COM/BILL  "}` (idempotent, omitted `merchant_name`), **then** it returns `200` and `dismissed_count` stays `1`.
   - **When** `POST /api/spending/recurring/dismiss` is called with `{"merchant_key": "   "}`, **then** it returns `422`.
   - **When** `POST /api/spending/recurring/dismiss` is called for a merchant with no active transactions (`{"merchant_key": "old cafe", "merchant_name": "Old Cafe"}`), **then** `GET /api/spending/recurring` includes `"old cafe"` in `dismissed` with `cadence == null`, `latest_amount == null`, `annualized_cost == null`, `last_charge_date == null`.
   - **When** `DELETE /api/spending/recurring/dismiss` is called with query param `merchant_key=apple.com/bill`, **then** it returns `200` with `{"status": "ok", "merchant_key": "apple.com/bill"}`, and `GET /api/spending/recurring` restores `apple.com/bill` to `series` (`active_count == 2`, `total_yearly_cost == 347.76`, `total_monthly_equivalent == 28.98`).
   - **When** `DELETE /api/spending/recurring/dismiss?merchant_key=nonexistent` is called, **then** it returns `404`.
7. **Given** a database filled by the demo seed (`scripts/seed_demo_db.py`), **when** `GET /api/spending/recurring` is requested, **then** it returns `200` with:
   - `active_count == 5`, `fixed_count == 2`, `variable_count == 3`, `new_count == 0`, `price_change_count == 3`, `dismissed_count == 0`;
   - `total_yearly_cost == 34375.2`, `total_monthly_equivalent == 2864.6`;
   - `series` in exact order:
     1. `demo mortgage co`: `cadence == "monthly"`, `amount_type == "fixed"`, `latest_amount == 2400.0`, `annualized_cost == 28800.0`, `occurrence_count == 12`, `is_new == false`, `price_change == null`;
     2. `city power & water`: `cadence == "monthly"`, `amount_type == "variable"`, `latest_amount == 244.24`, `annualized_cost == 2930.88`, `occurrence_count == 12`, `is_new == false`, `price_change == {"prior_amount": 209.54, "current_amount": 244.24, "delta_amount": 34.7, "delta_pct": 16.6, "annual_impact": 416.4}`;
     3. `corner bistro`: `cadence == "monthly"`, `amount_type == "variable"`, `latest_amount == 118.46`, `annualized_cost == 1421.52`, `occurrence_count == 12`, `is_new == false`, `price_change == {"prior_amount": 99.56, "current_amount": 118.46, "delta_amount": 18.9, "delta_pct": 19.0, "annual_impact": 226.8}`;
     4. `gas n go`: `cadence == "monthly"`, `amount_type == "variable"`, `latest_amount == 85.91`, `annualized_cost == 1030.92`, `occurrence_count == 12`, `is_new == false`, `price_change == {"prior_amount": 72.28, "current_amount": 85.91, "delta_amount": 13.63, "delta_pct": 18.9, "annual_impact": 163.56}`;
     5. `streamflix`: `cadence == "monthly"`, `amount_type == "fixed"`, `latest_amount == 15.99`, `annualized_cost == 191.88`, `occurrence_count == 12`, `is_new == false`, `price_change == null`;
   - `fresh market`, `acme corp payroll`, `demo credit card payment`, and `payment thank you` are absent from `series`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8127`, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a criterion says otherwise.

8. **Given** the user has signed in on the demo database, **when** they open the **Spending** tab, **then** no new top-level navigation tab has been added, and directly below `💵 Cash Flow` (`#cashflow-card`) and above `📊 By Account` appears the `🔁 Recurring & Subscriptions` card (`#recurring-card`) displaying:
   - Summary KPIs: Monthly equivalent `$2,864.60`, Yearly cost `$34,375.20`, Active series `5` (`2 fixed · 3 variable`), and Alerts `3 price changes`;
   - Table `#recurring-table` listing all 5 active series in descending yearly cost order (`Demo Mortgage Co` `$28,800.00`, `City Power & Water` `$2,930.88`, `Corner Bistro` `$1,421.52`, `Gas N Go` `$1,030.92`, `Streamflix` `$191.88`) with `Monthly` cadence, `Fixed` / `Variable` badges, `Price Change` badges showing prior → current amount and yearly impact (`+$416.40/yr`, `+$226.80/yr`, `+$163.56/yr`), last charge dates, and a `Dismiss` button on every row;
   - No rows for `Fresh Market`, `Acme Corp Payroll`, `Demo Credit Card Payment`, or `Payment Thank You`, and the `Dismissed` toggle button hidden while 0 merchants are dismissed.
9. **Given** the Spending tab on the demo database, **when** the user clicks `Dismiss` on `Corner Bistro`, **then** `Corner Bistro` disappears from `#recurring-table`, Monthly equivalent updates to `$2,746.14`, Yearly cost updates to `$32,953.68`, Active series updates to `4` (`2 fixed · 2 variable`), Alerts updates to `2 price changes`, and a `Dismissed (1)` toggle button appears in the card header. **When** the user reloads the page and reopens the Spending tab, **then** `Corner Bistro` remains hidden and the updated totals and `Dismissed (1)` button persist. **When** the user clicks `Dismissed (1)` and then clicks `Restore` next to `Corner Bistro`, **then** `Corner Bistro` returns to `#recurring-table`, totals return to `$2,864.60` / `$34,375.20`, the dismissed panel and `Dismissed` button hide again, and reloading preserves the restored state.
10. **Given** the demo database with two additional monthly charges (`"NEW STREAMING APP"`, `14.99` on the 5th of the last two seeded months) and two yearly charges (`"ANNUAL CLOUD SUITE"`, `120.00` on the 15th of the last seeded month and the same calendar date one year earlier) added on `Demo Credit Card`, **when** the user opens the Spending tab, **then** `#recurring-table` shows `New Streaming App` (`Monthly`, `Fixed`, `New` badge, `$14.99`, `$179.88`) and `Annual Cloud Suite` (`Yearly`, `Fixed`, `New` badge, `$120.00`, `$120.00`), and the summary strip updates to `$2,889.59` monthly equivalent, `$34,675.08` yearly cost, `7` active series (`4 fixed · 3 variable`), and `2 new · 3 price changes`.
11. **Given** a server started on a checkout with no database (`FINANCE_PIN_SHAKA=demo`, no transactions), **when** the user signs in and opens the Spending tab, **then** `#recurring-card` displays `No recurring charges detected yet. Import at least two months of transactions to spot subscriptions and recurring bills.` with no table rows and no `$NaN`, `null`, or `undefined`.
12. **Given** the demo database in a 390 × 844 mobile viewport, **when** the Spending tab is open, **then** `#recurring-card`'s summary KPI grid stacks cleanly into 2 columns without overlap, `#recurring-table` scrolls horizontally inside `.rec-table-wrap` without causing page-level horizontal overflow (`document.documentElement.scrollWidth <= window.innerWidth`), and dismissing/restoring a merchant works cleanly.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client`, a signed-in FastAPI `TestClient` on a fresh temporary database. Test through the HTTP API with `client`; do not import from `backend.main` at module level.
- Create accounts via `POST /api/accounts` with `{"name": "...", "type": "checking" | "credit" | "savings" | "investment"}` (returns `{"id": ..., ...}`).
- Create transactions via `POST /api/transactions` with `{"account_id": acct_id, "date": "YYYY-MM-DD", "description": "...", "amount": float, "category": "..."}`:
  - On `checking` accounts, spending outflows are **negative** (e.g., `-45.00`) and deposits/income are **positive** (e.g., `5000.00`).
  - On `credit` accounts, charges are **positive** (e.g., `15.99`) and refunds/payments are **negative** (e.g., `-9.99`).
- For criterion 1's `401` checks, call `client.cookies.clear()` inside a dedicated test function (so cleared cookies do not leak to other tests) and assert `401` on `GET /api/spending/recurring`, `POST /api/spending/recurring/dismiss`, and `DELETE /api/spending/recurring/dismiss?merchant_key=streamflix`.
- For criterion 7, import `from scripts.seed_demo_db import seed` inside the test function and call `seed(client)`.
- Helper to index detected series by key: `{s["merchant_key"]: s for s in data["series"]}`.
- Because `/api/spending/recurring` and `/api/spending/recurring/dismiss` do not exist yet, assert `resp.status_code == 200` (or `401` / `404` / `422`) so stage-3 tests fail on status/value assertions rather than import or `KeyError` errors.

## API and data changes

### Database schema (`backend/database.py`)

Add one table to `SCHEMA` in `backend/database.py`:

```sql
CREATE TABLE IF NOT EXISTS recurring_dismissed_merchants (
    merchant_key TEXT PRIMARY KEY,
    merchant_name TEXT NOT NULL,
    dismissed_at TEXT NOT NULL
);
```

Because `init_db()` executes `SCHEMA` on application startup and after database restore (`database.init_db(seed_users=False)`), existing live databases and restored pre-027 backups gain `recurring_dismissed_merchants` automatically without touching existing tables or rows.

### Detection algorithm (`backend/main.py`)

#### 1. Input filtering

Query all transactions on `('checking', 'savings', 'credit')` accounts joined with `accounts` (`t.id, t.date, t.description, t.amount, t.category, a.type AS account_type, a.name AS account_name`). Using `_income_categories(conn)`, pass each row through `classify_transaction(account_type, amount, category, description, income_categories, count_rental_costs=True)`.

Keep only rows where:
- `counted is not None and counted.kind == SPENDING and counted.amount > 0`,
- `t.date[:10]` parses via `date.fromisoformat`, and
- `normalize_merchant_key(t.description)` is non-empty.

If no rows remain, `as_of_date = None` and no series are detected (dismissed rows are still returned from `recurring_dismissed_merchants` with `cadence = None`, `latest_amount = None`, `annualized_cost = None`, `last_charge_date = None`). Otherwise, `as_of_date = max(tx_date for all kept rows)`.

#### 2. Merchant normalization (`normalize_merchant_key` & `format_merchant_name`)

`normalize_merchant_key(description: str) -> str`:
1. Strip whitespace, collapse runs of whitespace to single spaces, and lowercase. Return `""` if blank. Let `raw` be this string.
2. Iteratively (up to 5 passes, stopping when unchanged) replace matches of the following regex patterns with a single space, then collapse whitespace and strip leading/trailing ` -*/,:;#._`:
   - **ISO dates**: `(?:[\s,\-/]+|^)\d{4}[-/]\d{1,2}[-/]\d{1,2}\b`
   - **US dates with year**: `(?:[\s,\-/]+|^)\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b`
   - **Trailing short `MM/DD` date**: `(?:\s+on)?[\s,\-]+\d{1,2}/\d{1,2}$`
   - **Trailing month-name date**: `(?:[\s,\-]+)(?:jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)\.?\s+(?:\d{1,2}(?:,?\s+\d{2,4})?|\d{4})$`
   - **Card / account suffixes**:
     - `\b(?:card|acct|account)\s*(?:no\.?|num\.?|#)?\s*(?:x+|\*+)?\d{4}\b`
     - `\bending\s+(?:in\s+)?\d{4}\b`
     - `(?:\*{2,}|x{2,})\d{3,4}\b`
     - `\bx\d{4}\b`
   - **Asterisk reference codes containing at least one digit** (preserves merchant names like `SQ *BLUE BOTTLE COFFEE` while stripping `SPOTIFY *4A91B2`):
     - `\s*\*[a-z0-9-]*\d[a-z0-9-]*\b`
   - **Labeled store/reference/invoice/order/id numbers**:
     - `\b(?:store|str|loc|location|branch|ref|reference|conf|confirmation|inv|invoice|order|ord|txn|trans|id|no|num)\.?\s*#?\s*[a-z0-9-]*\d[a-z0-9-]*\b`
   - **Hash-prefixed numbers**: `#\s*[a-z0-9-]*\d[a-z0-9-]*\b`
   - **Trailing standalone 4+ digit reference tokens** (preserves 3-digit brand names like `Microsoft 365` and leading digits like `1Password` / `7-Eleven`):
     - `(?:[\s\-/]+)\d{4,}$`
3. If stripping reduces the string to empty (e.g. `"#12345"`), return `raw`.

`format_merchant_name(key: str) -> str`:
- `" ".join(w[0].upper() + w[1:] for w in key.split(" ") if w)` (capitalizes the first character of each space-separated token without uppercasing letters after `.` or `'`, so `netflix.com` → `Netflix.com`, `trader joe's` → `Trader Joe's`, `city power & water` → `City Power & Water`).

#### 3. Cadence & active-window detection

Group kept charges by `merchant_key` and sort each group by `(tx_date ASC, tx_id ASC)`. Skip groups with fewer than 2 charges.

1. **Monthly check** (interval window `25 <= gap_days <= 35`):
   - Walk backwards from the latest charge `rows[-1]` collecting the maximal contiguous trailing run `m_run` where every adjacent pair satisfies `25 <= (m_run[i].date - m_run[i - 1].date).days <= 35`.
   - `m_run` qualifies as `cadence = "monthly"` if:
     - `(as_of_date - m_run[-1].date).days <= 45` (active within 45 days of `as_of_date`), AND
     - `len(m_run) >= 3`, OR (`len(m_run) == 2` and `(as_of_date - m_run[1].date).days <= 60`).
2. **Yearly check** (only if monthly did not qualify; interval window `350 <= gap_days <= 380`):
   - Walk backwards from `rows[-1]` collecting the maximal contiguous trailing run `y_run` where every adjacent pair satisfies `350 <= (y_run[i].date - y_run[i - 1].date).days <= 380`.
   - `y_run` qualifies as `cadence = "yearly"` if `len(y_run) >= 2` AND `(as_of_date - y_run[-1].date).days <= 400` (active within 400 days of `as_of_date`).
3. If neither qualifies, the merchant is not detected as recurring.

#### 4. Flags, Fixed vs. Variable, and Cost Math

For each qualifying `(cadence, run)`:

- `latest_amount = round(run[-1].amount, 2)`
- `first_charge_date = run[0].date.isoformat()`
- `last_charge_date = run[-1].date.isoformat()`
- `occurrence_count = len(run)`
- `category = run[-1].category` (from `counted.category`, defaulting `None`/`""` to `"Uncategorized"`)
- `account_name = run[-1].account_name`
- **`is_new`**: `(as_of_date - run[1].date).days <= 60` (first detected on the 2nd charge of the run within the last 60 days — works naturally for both monthly and yearly series).
- **`price_change`**:
  - Let `prior_amounts = [r.amount for r in run[:-1]]` and `prior_amount = round(statistics.median(prior_amounts[-3:]), 2)` (median of the last up to 3 prior charges in the run).
  - Convert to exact integer cents: `latest_cents = round(latest_amount * 100)`, `prior_cents = round(prior_amount * 100)`, `delta_cents = latest_cents - prior_cents`.
  - Triggered when **`delta_cents >= 100` AND `delta_cents * 100 >= prior_cents * 5`** (`>= $1.00` AND `>= 5%` increase, exact integer arithmetic without float drift).
  - When triggered:
    - `delta_amount = round(delta_cents / 100.0, 2)`
    - `delta_pct = round((delta_cents / prior_cents) * 100.0, 1)`
    - `annual_impact = round(delta_amount * 12, 2)` if `cadence == "monthly"` else `delta_amount`
    - `price_change = {"prior_amount": prior_amount, "current_amount": latest_amount, "delta_amount": delta_amount, "delta_pct": delta_pct, "annual_impact": annual_impact}`
  - Otherwise `price_change = None`.
- **`amount_type`** (`"fixed"` | `"variable"`):
  - Let `spread_vals = prior_amounts` if (`price_change is not None and len(run) >= 3`) else `[r.amount for r in run]` (so a fixed subscription that raises its price keeps its `Fixed` label rather than flipping to `Variable`).
  - Let `spread_cents = round(max(spread_vals) * 100) - round(min(spread_vals) * 100)` and `median_half_cents = round(statistics.median(spread_vals) * 200)`.
  - `amount_type = "fixed"` if `spread_cents * 20 <= median_half_cents` (`(max - min) / median <= 10%`, exact integer math), else `"variable"`.
- **Costs**:
  - If `cadence == "monthly"`: `monthly_equivalent = latest_amount`, `annualized_cost = round(latest_amount * 12, 2)`.
  - If `cadence == "yearly"`: `monthly_equivalent = round(latest_amount / 12.0, 2)`, `annualized_cost = latest_amount`.

#### 5. Filtering dismissed merchants & summary totals

Load all rows from `recurring_dismissed_merchants` ordered by `dismissed_at DESC, merchant_key ASC`.
- Partition detected series into:
  - `series`: detected series whose `merchant_key` is **not** in `recurring_dismissed_merchants`, sorted by `(-annualized_cost, merchant_key)`.
  - `dismissed`: every row in `recurring_dismissed_merchants` (in `dismissed_at DESC, merchant_key ASC` order), enriched with `cadence`, `latest_amount`, `annualized_cost`, and `last_charge_date` from the matching detected series if one exists (else `null` for those four fields).
- Summary totals (over active non-dismissed `series` only):
  - `total_yearly_cost = round(sum(s["annualized_cost"] for s in series), 2)`
  - `total_monthly_equivalent = round(total_yearly_cost / 12.0, 2)`
  - `active_count = len(series)`
  - `fixed_count = sum(1 for s in series if s["amount_type"] == "fixed")`
  - `variable_count = sum(1 for s in series if s["amount_type"] == "variable")`
  - `new_count = sum(1 for s in series if s["is_new"])`
  - `price_change_count = sum(1 for s in series if s["price_change"] is not None)`
  - `dismissed_count = len(dismissed)`

### Endpoints (`backend/main.py`)

All three endpoints are protected by the existing session cookie auth middleware (`401` when unauthenticated).

1. **`GET /api/spending/recurring`** → `200`, `RecurringSpendingOut`:
   - `as_of_date: Optional[str]`
   - `total_monthly_equivalent: float`
   - `total_yearly_cost: float`
   - `active_count: int`
   - `fixed_count: int`
   - `variable_count: int`
   - `new_count: int`
   - `price_change_count: int`
   - `dismissed_count: int`
   - `series: list[RecurringSeriesOut]`
     - `merchant_key: str`
     - `merchant_name: str`
     - `cadence: Literal["monthly", "yearly"]`
     - `amount_type: Literal["fixed", "variable"]`
     - `latest_amount: float`
     - `monthly_equivalent: float`
     - `annualized_cost: float`
     - `first_charge_date: str`
     - `last_charge_date: str`
     - `occurrence_count: int`
     - `category: str`
     - `account_name: str`
     - `is_new: bool`
     - `price_change: Optional[RecurringPriceChangeOut]` (`prior_amount`, `current_amount`, `delta_amount`, `delta_pct`, `annual_impact`)
   - `dismissed: list[RecurringDismissedItemOut]`
     - `merchant_key: str`
     - `merchant_name: str`
     - `dismissed_at: str`
     - `cadence: Optional[str]`
     - `latest_amount: Optional[float]`
     - `annualized_cost: Optional[float]`
     - `last_charge_date: Optional[str]`
2. **`POST /api/spending/recurring/dismiss`** (`RecurringDismissIn`: `merchant_key: str`, `merchant_name: Optional[str] = None`) → `200`, `RecurringDismissedOut`:
   - Normalize `merchant_key` via `normalize_merchant_key(body.merchant_key)`. If empty, raise `HTTPException(status_code=422, detail="merchant_key must not be empty")`.
   - `merchant_name = (body.merchant_name or "").strip() or format_merchant_name(normalized_key)`.
   - `dismissed_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")`.
   - Upsert into `recurring_dismissed_merchants` (`INSERT INTO recurring_dismissed_merchants (merchant_key, merchant_name, dismissed_at) VALUES (?, ?, ?) ON CONFLICT(merchant_key) DO UPDATE SET merchant_name = excluded.merchant_name, dismissed_at = excluded.dismissed_at`).
   - Return `{"merchant_key": normalized_key, "merchant_name": merchant_name, "dismissed_at": dismissed_at}`.
3. **`DELETE /api/spending/recurring/dismiss`** (query parameter `merchant_key: str = Query(...)`) → `200` or `404` / `422`:
   - Uses a query parameter rather than a path parameter so keys containing `/` (like `apple.com/bill`), `&`, or spaces work reliably across URL encoders and ASGI routers.
   - Normalize `merchant_key` via `normalize_merchant_key(merchant_key)`. If empty, raise `422`.
   - Execute `DELETE FROM recurring_dismissed_merchants WHERE merchant_key = ?`. If `cursor.rowcount == 0`, raise `HTTPException(status_code=404, detail="Dismissed merchant not found")`.
   - Return `{"status": "ok", "merchant_key": normalized_key}`.

## UI changes

All UI changes live inside the existing **Spending** tab (`#tab-spending`) in `frontend/index.html`. No new top-level navigation tab is added.

### New card: `🔁 Recurring & Subscriptions` (`#recurring-card`)

Placed directly below `#cashflow-card` (`💵 Cash Flow`) and directly above the `📊 By Account` card inside `#tab-spending`.

- **Header (`.rec-header`)**:
  - `<h2>🔁 Recurring & Subscriptions</h2>`
  - Right-aligned toggle button `#rec-dismissed-toggle` (`type="button"`, `class="btn secondary"`, `aria-expanded="false"`), hidden when `dismissed_count === 0`, showing `Dismissed ({dismissed_count})` when `dismissed_count > 0`.
- **Loading / error / empty message (`#rec-message`, `.cf-message`)**:
  - Loading: `Loading…`
  - Fetch failure: `Could not load recurring charges.` with a `Retry` button calling `loadRecurringCard()`.
  - Empty (`active_count === 0` and `dismissed_count === 0`): `No recurring charges detected yet. Import at least two months of transactions to spot subscriptions and recurring bills.`
  - All dismissed (`active_count === 0` and `dismissed_count > 0`): shows `All detected recurring charges are dismissed.` above the `#rec-dismissed-panel` toggle so the user can restore any merchant.
- **Summary KPI strip (`#rec-summary`, `.rec-figures`)**:
  - Four stat boxes matching `.cf-figures` (4 columns on desktop, collapsing to 2 columns at `max-width: 640px`):
    1. `Monthly equivalent` (`#rec-total-monthly`): `cfMoney(data.total_monthly_equivalent)`
    2. `Yearly cost` (`#rec-total-yearly`): `cfMoney(data.total_yearly_cost)`
    3. `Active series` (`#rec-active-count`): `{active_count}` with muted subline `{fixed_count} fixed · {variable_count} variable`
    4. `Alerts` (`#rec-alerts-count`): concise count of `new_count` and `price_change_count` (e.g., `3 price changes`, `2 new · 3 price changes`, or `None`)
  - Subtitle `#rec-as-of`: `Detected through {as_of_date} across checking and credit card spending (transfers and income excluded).`
- **Active recurring table (`.rec-table-wrap` with `overflow-x: auto` → `<table id="recurring-table" class="rec-table">`)**:
  - Columns: `Merchant`, `Cadence`, `Type & Flags`, `Latest`, `Yearly Cost`, `Last Charge`, `Action`.
  - `Merchant`: escaped `merchant_name` + muted subline `{category} · {account_name}`.
  - `Cadence`: `Monthly` or `Yearly` + muted subline `{occurrence_count} charges`.
  - `Type & Flags`:
    - `Fixed` (`.rec-badge-fixed`) or `Variable` (`.rec-badge-variable`) pill badge;
    - `New` (`.rec-badge-new`) pill badge when `is_new === true`;
    - `Price Change` (`.rec-badge-price-change`) pill badge when `price_change !== null`, with muted subline `Up from {cfMoney(prior_amount)} (+{cfMoney(delta_amount)} / +{delta_pct.toFixed(1)}%, +{cfMoney(annual_impact)}/yr)`.
  - `Latest`: right-aligned `cfMoney(latest_amount)`.
  - `Yearly Cost`: right-aligned bold `cfMoney(annualized_cost)`.
  - `Last Charge`: `last_charge_date` (`white-space: nowrap`).
  - `Action`: `<button type="button" class="btn secondary rec-dismiss-btn" data-merchant-key="..." data-merchant-name="..." title="Dismiss / Not recurring">Dismiss</button>`.
- **Dismissed merchants panel (`#rec-dismissed-panel`, hidden by default until `#rec-dismissed-toggle` is clicked)**:
  - Lists each dismissed merchant (`merchant_name`, optional `{cadence} · {cfMoney(latest_amount)} ({cfMoney(annualized_cost)}/yr)` or `No recent charges`), and a `<button type="button" class="btn secondary rec-restore-btn" data-merchant-key="..." data-merchant-name="...">Restore</button>`.
- **Lifecycle & wiring**:
  - `loadSpendingTab()` invokes `loadRecurringCard()` alongside `loadCashflowCard()`, `loadSpendingSummary(month)`, and `loadTransactions()` (independent of `#spending-month`, so changing months does not restrict recurring detection to one month).
  - `patchTransactionCategory()` also refreshes `loadRecurringCard()` since recategorizing a transaction to/from `Transfer` or `Income` can change counted spending.
  - Dismiss/Restore buttons use event delegation reading `dataset.merchantKey` / `dataset.merchantName` (never inline JS string interpolation, preventing apostrophe/XSS issues on names like `Trader Joe's`).
  - Use a monotonic `recurringLoad++` guard so slow responses never overwrite newer state.

## Planner's choices the owner can change

1. **Recency anchor (`as_of_date = max(counted_spending_date)` vs. `date.today()`) and active cutoffs (45 days monthly / 400 days yearly)**: Anchoring to the latest imported spending date avoids hiding active bills (such as a 1st-of-the-month mortgage) when monthly statements are imported a few weeks into the next month, and keeps demo data invariant across days of the month. Anchoring to `date.today()` instead would drop active bills whenever the user falls more than 2–3 weeks behind on importing statements.
2. **`New` flag measured from the 2nd charge (`run[1].date`, when a series first becomes detectable) vs. the 1st charge (`run[0].date`)**: Measuring 60 days from `run[1].date` lets both newly emerging monthly subscriptions (2nd/3rd charge) and newly confirmed yearly subscriptions (2nd annual charge within 60 days) carry the `New` badge. Measuring from `run[0].date` would make it mathematically impossible for any yearly subscription to ever be flagged `New`.
3. **Price Change baseline = median of the last up to 3 prior charges (`prior[-3:]`) and increases-only**: Using the median of up to 3 prior charges prevents a single odd dip month on a variable utility bill from causing a false Price Change alert, while tracking the true recent rate after an earlier hike. Switching to the immediately preceding charge would be noisier on variable bills; flagging decreases as well would add a second badge variant for rate drops.
4. **Fixed vs. Variable spread evaluated on prior charges when a 3+-occurrence series has a Price Change**: A fixed subscription (e.g., `$15.99 → $19.99`, `+25%`) keeps its `Fixed` badge alongside the `Price Change` alert instead of flipping to `Variable`. Evaluating spread across all charges including the hike would re-label hiked fixed subscriptions as `Variable`.
5. **Annualized cost = `latest_amount * 12` for monthly series (run-rate) vs. average of past charges**: Using the latest charge matches the row's displayed `Latest` amount and reflects post-hike run-rate immediately; using historical average would smooth seasonal utility swings at the cost of `Latest × 12 ≠ Yearly Cost` on screen.
6. **Card placement directly below `Cash Flow` and above `By Account`**: Keeps the two primary Spending insights together near the top of the tab. Placing it below `By Account` or below `Transactions` would move it lower on the page.

## Risks for the reviewer

- **Floating-point threshold drift**: Comparing `(latest - prior) / prior >= 0.05` or `(max - min) / median <= 0.10` with binary floats fails on exact boundaries such as `21.00 → 22.05` (`(22.05 - 21.00) / 21.00 == 0.049999999999999996 < 0.05`) and `10.50 → 11.55`. Integer-cent cross-multiplication (`delta_cents * 100 >= prior_cents * 5` and `spread_cents * 20 <= median_half_cents`) eliminates this bug.
- **Sign conventions and refunds**: `checking` spending is negative in SQLite while `credit` charges are positive; credit card refunds (`amount < 0`) and reimbursements produce `counted.amount < 0`. Failing to filter `counted.amount > 0` lets a refund break a monthly cadence run, corrupt the median baseline, or display a negative recurring charge.
- **Greedy subsequence matching turning weekly merchants into monthly ones**: Searching for *any* subsequence ~30 days apart would match day 4 of every month inside a weekly grocery store (`FRESH MARKET` on days 4, 11, 18, 25). Strict contiguous trailing runs on sorted transactions prevent this false positive.
- **Merchant normalization over-stripping**: Stripping any trailing 3-digit number destroys `MICROSOFT 365`; stripping any `*token` destroys `SQ *BLUE BOTTLE COFFEE`; loose month regexes like `may[a-z]*` corrupt `MAYTAG`. Verify the exact regex boundaries and empty-string fallback.
- **Special characters in `merchant_key` (slashes, ampersands, apostrophes)**: Keys like `apple.com/bill`, `city power & water`, and `trader joe's` break path parameters (`DELETE .../dismiss/{key}`) and inline `onclick="..."` HTML handlers. Using a query parameter on `DELETE` and `data-*` attributes + `escapeHtml` on the frontend avoids both bugs.
- **Live database & backup restore compatibility**: `recurring_dismissed_merchants` must be created cleanly by `init_db()` (including `init_db(seed_users=False)` after backup restore) without modifying or rebuilding existing tables.
