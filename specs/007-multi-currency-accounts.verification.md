# Verification Report — Spec 007: Multi-currency accounts

- **Issue:** #7
- **PR:** #68
- **Branch:** `feat/007-multi-currency-accounts`
- **Commit verified:** `0ff5cea` (re-verified after merging `origin/main` in `c04f07a`, Monthly Check-In & Recurring Charges FX fix `a864839`, and Stage 5 re-review `0ff5cea`; originally verified at `c5b436f`)
- **Verifier model:** `Google / google-vertex/gemini-4-neon, medium`
- **Date:** 2026-12-28
- **Environment:** Worktree `/Users/shakahinds/bot-repos/hinds-finance-dashboard-007-multi-currency-accounts`, FastAPI + uvicorn on `127.0.0.1:8107`, demo DB seeded via `scripts/seed_demo_db.py` (`shaka` / `demo`), headless Chromium via Playwright (`1280×900` / `1280×1200`), full pytest suite (`530 passed in 39.68s`), offline test (`tests/test_page_works_offline.py`: `2 passed`).

## Summary

- **Passed:** 13 / 13
- **Failed:** 0 / 13

## Acceptance Criteria Verdicts

### API

1. **PASS** — Unauthenticated requests to `GET /api/fx-rates`, `PUT /api/fx-rates/HKD`, `DELETE /api/fx-rates/HKD`, and `POST /api/fx-rates/fetch` all return `401`; signed-in `GET /api/fx-rates` on a fresh database returns `200` with `base_currency: "USD"`, `builtin_currencies` in exact canonical order `["USD", "HKD", "EUR", "GBP", "CAD", "AUD", "JPY", "SGD", "CHF"]`, all 9 rates positive (`USD` at `1.0`), `source: "default"`, `is_builtin: true`, `account_count: 0`, and UTC ISO-8601 `updated_at`.
   - Verified via HTTP API on an isolated fresh database (`unauth statuses=[401, 401, 401, 401]`).

2. **PASS** — `PUT /api/fx-rates/{currency}` and `DELETE /api/fx-rates/{currency}` handle normalization, persistence, custom currency ordering, and validation (`PUT hkd -> 200 HKD manual`; `PUT twd -> 200 TWD manual` appended after built-ins; `PUT USD`, `US`, `EURO`, `12A` -> `400`; `PUT HKD` with `0` or `-0.5` -> `422`; `DELETE USD`/`HKD` -> `400`; `DELETE TWD` -> `200` when unused, `404` when absent, `400` when referenced by an account).
   - Verified via HTTP API on an isolated database.

3. **PASS** — `POST /api/fx-rates/fetch` updates tracked non-USD currencies (`HKD`, `EUR`, `TWD`) with `source: "fetched"` and fresh UTC `updated_at`, preserves `USD` at `1.0` (`source: "default"`), ignores untracked remote currency `BRL`, reports `updated` and `skipped` accurately, and returns `503` with a clear `detail` while leaving `fx_rates` unchanged when `_fetch_remote_fx_rates` raises `URLError`.
   - Verified via HTTP API with monkeypatched `_fetch_remote_fx_rates` on an isolated database (and live online fetch on port 8107 returned `200` and updated all 8 non-USD built-ins).

4. **PASS** — `POST /api/accounts` and `PATCH /api/accounts/{id}` default omitted currency to `"USD"` (reflected on `GET /api/accounts` and `GET /api/accounts/missing-snapshot`), normalize `"hkd"` to `"HKD"`, reject unconfigured custom currency `"TWD"` with `400` until configured via `PUT /api/fx-rates/TWD`, reject invalid codes (`"US"`, `"EURO"`, `"123"`, `""`, `null` on `PATCH`) with `400`, preserve currency when omitted on `PATCH`, and update `account_count` in `GET /api/fx-rates`.
   - Verified via HTTP API on an isolated database.

5. **PASS** — On the Multi-Currency Household fixture, `GET /api/networth?start_month=2026-01&end_month=2026-02` returns `totals: {"assets": 81280.0, "liabilities": 5840.0, "net_worth": 75440.0}`, asset groups summing to `81280.0` (`cash: 19680.0`, `investments: 27500.0`, `retirement: 34100.0`), exact `change` and `net_worth_by_month` values, native + USD fields on `HK Savings`, `HK Credit Card`, and `JP Loan`, and exact cent parity with `GET /api/home` (`75440.0`, `change_1m: 13820.0`); updating `HKD` to `0.13` preserves native balances and recalculates both `GET /api/networth` (`81400.0 / 5850.0 / 75550.0`) and `GET /api/home` (`75550.0`).
   - Verified via HTTP API on an isolated Multi-Currency Household database.

6. **PASS** — `GET /api/transactions` returns `currency`, `fx_rate_to_usd`, native `amount`, and `amount_usd` (`Wellcome HK`: `HKD`, `1000.0`, `128.0`, `0.128`); `min_amount=150&max_amount=1500` filters by USD magnitude (`{"US Market", "HK Bonus", "PAYMENT THANK YOU"}`); `sort_by=amount&sort_dir=desc` orders by `amount_usd` (`Payroll` before `HK Bonus`); `GET /api/transactions/export` returns the exact 7 CSV headers with native 2-decimal amounts (`Wellcome HK` -> `1000.00`).
   - Verified via HTTP API on the isolated Multi-Currency Household database.

7. **PASS** — Cash Flow (`income: 6280.0`, `spending: 360.0`, `net: 5920.0`, `savings_rate: 94.3`, `Groceries: 296.0`, `Dining: 64.0`), `GET /api/cashflow/transactions` (`total: 296.0`, exact 7 keys, native `amount` + USD `counted`), `GET /api/spending/summary` (USD `by_category`, `currency`/`native_total`/`total` on `by_account`), `GET /api/home` (`cash_flow` + `budget` `250.0 / 296.0 / over_count: 1`), and `GET /api/spending/baseline` (`HK Emergency Savings` `50000 HKD` -> `$6,400.00` USD) all match the spec.
   - Verified via HTTP API on the isolated Multi-Currency Household database.

8. **PASS** — `GET /api/holdings` on `EU Brokerage` (`EUR`, `1.10`) returns native `price: 50.0`, `value: 5000.0` alongside `price_usd: 55.0`, `value_usd: 5500.0`; `GET /api/equity-grants` on `HK Equity` (`HKD`, `0.128`) returns `currency`, `fx_rate_to_usd`, native and USD grant values (`unvested_value: 100000.0`, `unvested_value_usd: 12800.0`), and USD summary totals matching `GET /api/networth` `unvested_equity_value: 12800.0`.
   - Verified via HTTP API on an isolated database.

9. **PASS** — `GET /api/retirement/accounts` returns `pretax_total: 44100.0`, `roth_total: 2500.0`, `taxable_investable_total: 27500.0`, dual USD + native balances on `TW Retirement` (`1100000.0 TWD` -> `34100.0`) and `UK Pension` (`10000.0 GBP` -> `12500.0`, `8000 GBP` pretax / `2000 GBP` roth with `native_balance` on sources); `POST`/`GET /api/retirement` derive `current_balance: 74100.0` and `rsu_vests` containing `12800.0` USD; `GET /api/retirement/stress-tests` returns `200`.
   - Verified via HTTP API on an isolated database.

10. **PASS** — `GET /api/insurance-policies` converts `HK Life` (`100000 HKD` cash value -> `12800.0`, `1M HKD` face -> `128000.0`, `10k HKD` premium -> `1280.0`) and USD totals; `GET /api/rental/summary` converts `Paris Flat` (`300k EUR` -> `330000.0`, `+2000/-500 EUR` -> `2200.0/550.0/1650.0` USD); `GET /api/report/plan` matches `GET /api/networth` and `GET /api/home` net worth to the cent and includes `currency` and `native_balance` on every account row.
    - Verified via HTTP API on an isolated database.

11. **PASS** — Legacy pre-#7 / pre-529 SQLite database without `accounts.currency` or `fx_rates` migrates cleanly via both direct `init_db()` and `POST /api/restore`, backfilling `accounts.currency = 'USD'`, seeding all 9 built-in `fx_rates`, and preserving manual rate edits (`HKD = 0.135`) across subsequent `init_db()` runs.
    - Verified directly against a handcrafted legacy SQLite database and via `POST /api/restore`.

### UI

12. **PASS** — On the running demo dashboard (`http://127.0.0.1:8107`, `shaka` / `demo`), the **Net Worth** tab's **Exchange Rates (to USD)** card displays `USD` fixed at `1.0` and all 8 other built-in currencies (`HKD`, `EUR`, `GBP`, `CAD`, `AUD`, `JPY`, `SGD`, `CHF`) with editable `Rate to USD` inputs, inverse readouts (`1 USD = ...`), account counts, source/updated timestamps, inline **Add custom currency** form, and **Fetch latest rates** button. Adding and deleting unused custom currency `TWD` worked inline; clicking **Fetch latest rates** returned `✅ Updated 8 exchange rates.`; editing `HKD` from `0.128` to `0.13` and clicking **Save** persisted the rate and immediately recalculated Net Worth from `$1,861,530.00` to `$1,861,650.00` (`+$120.00`). Inline **+ Create a new account** forms on Net Worth, Spending, and Investments (Real Estate) and the **Manage Accounts** table all expose the Currency dropdown with `"Custom…"` code + rate fields, and **Update Account Balance** updates its label to `Balance (HKD)` when `HK Savings` is selected.
    - Screenshots:
      - `specs/007-multi-currency-accounts.verification/01-fx-rates-card.png`
      - `specs/007-multi-currency-accounts.verification/02-networth-balance-label.png`
      - `specs/007-multi-currency-accounts.verification/02b-manage-accounts-currency.png`

13. **PASS** — With foreign-currency accounts (`HK Savings` `HKD`, `EU Brokerage` `EUR`, `HK Equity` `HKD`, `UK Pension` `GBP`), transactions, holdings, and equity grants on the running dashboard, **Net Worth**, **Home**, **Spending**, **Budget**, **Investments**, **Retirement**, and **Backup & Report** all display dual native + USD amounts on foreign rows while keeping USD rows clean without duplicate labels, and roll up totals cleanly in USD (`0` console errors; `0` external network requests on initial load and after login; `tests/test_page_works_offline.py` `2 passed`).
    - Screenshots:
      - `specs/007-multi-currency-accounts.verification/03-home-usd-rollup.png`
      - `specs/007-multi-currency-accounts.verification/04-networth-dual-currency.png`
      - `specs/007-multi-currency-accounts.verification/05-spending-dual-currency.png`
      - `specs/007-multi-currency-accounts.verification/06-budget-usd-rollup.png`
      - `specs/007-multi-currency-accounts.verification/07-investments-dual-currency.png`
      - `specs/007-multi-currency-accounts.verification/08-retirement-dual-currency.png`
      - `specs/007-multi-currency-accounts.verification/09-backup-plan-report.png`
