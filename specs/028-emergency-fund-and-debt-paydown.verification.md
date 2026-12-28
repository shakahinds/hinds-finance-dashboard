# Verification Report — Spec 028: Emergency Fund & Debt Paydown Trackers

- **Issue:** #28
- **PR:** #64
- **Branch:** `feat/028-emergency-fund-and-debt-paydown`
- **Commit verified:** `53518f7`
- **Verifier model:** `Google / google-vertex/gemini-4-neon, medium`
- **Date:** 2026-12-28
- **Environment:** Worktree `/Users/shakahinds/bot-repos/wt-028-emergency-fund-and-debt-paydown`, FastAPI + uvicorn on `127.0.0.1:8128`, demo DB seeded via `scripts/seed_demo_db.py` (`shaka` / `demo`), headless Chromium via Playwright (`1280×800` desktop and `390px` mobile), full pytest suite (`437 passed in 31.64s`).

## Summary

- **Passed:** 16 / 17
- **Failed:** 1 / 17 (Criterion 11 — 3-Month Target surplus and 6-Month Target gap sublabels render in muted gray `#8e8e93` instead of green and red/amber due to CSS cascade order in `frontend/index.html`)

## Acceptance Criteria Verdicts

### API

1. **PASS** — Empty database returns zeroed/null `emergency_fund` (`status: "no_baseline"`, `accounts: []`, `history: []`) and `debt_paydown` (`include_credit_cards: false`, `total_debt: 0.0`, `credit_card_count: 0`, `debts: []`) with HTTP 200; clearing the session cookie returns HTTP 401 on `GET /api/networth/trackers`, `PATCH /api/networth/trackers/settings`, and `PUT /api/networth/trackers/debts/1`.
   - Verified via HTTP API on an isolated empty database (`unauth statuses=(401, 401, 401)`).

2. **PASS** — Cash account filtering (`checking` + `savings` only, omitting `Brokerage`), alphabetical ordering (`Empty Savings`, `HYSA`, `Main Checking`), `needs_snapshot: true` on `Empty Savings`, carry-forward cash history without cliffs (`10000.0 -> 18000.0 -> 20000.0`), and `PATCH /api/networth/trackers/settings` exclusion/re-inclusion (`20000.0 -> 12000.0 -> 20000.0`) all match the spec.
   - Verified via HTTP API on an isolated database (`M-3..M-1` relative to `2026-12`).

3. **PASS** — Trailing 6-month spending window (`2026-06` through `2026-11`) excludes income, transfers, credit card payments, `Rental Property Expenses`, current incomplete month `C`, and `C-7`, returning `auto_months_used: 4`, `auto_monthly_spending: 4000.0`, `target_3m: 12000.0`, `target_6m: 24000.0`, `months_of_runway: 4.0`, `gap_3m: 4000.0`, `gap_6m: -8000.0`, and `status: "on_track"`.
   - Verified via HTTP API on an isolated database.

4. **PASS** — Manual monthly spending override updates baseline, targets, runway, gaps, and status (`2500 -> funded, 7.2 mo`; `7000 -> under_target, 2.6 mo`; `null -> auto, 4.5 mo, on_track`).
   - Verified via HTTP API on an isolated database.

5. **PASS** — `include_credit_cards` defaults to `false` (showing only `Auto Loan`, `total_debt: 15000.0`, `credit_card_count: 1`), query override `?include_credit_cards=true` is non-persisted (`total_debt: 17500.0`), `PATCH` persists `include_credit_cards: true`, and `?include_credit_cards=false` overrides the persisted setting for that request.
   - Verified via HTTP API on an isolated database.

6. **PASS** — Mixed-sign debt snapshots normalize to positive balances (`20000.0` down to `17000.0`); `Car Loan` computes `pace_months_span: 6`, `observed_monthly_reduction: 500.0`, `months_to_payoff: 34`, `estimated_payoff_month: "2029-02"`; `Skipped Loan` uses the 2-snapshot fallback (`pace_months_span: 12`, `observed_monthly_reduction: 250.0`, `months_to_payoff: 36`, `estimated_payoff_month: "2029-04"`).
   - Verified via HTTP API on an isolated database.

7. **PASS** — All six edge-state loans match expected values (`Flat Loan` and `Growing Loan` -> `flat_or_growing`, `New Loan` and `Unfunded Loan` -> `insufficient_data` with `Unfunded Loan` sorted last, `Paid Off Loan` -> `paid_off` / `0` months, `Tiny Pace Loan` -> `over_100_years`).
   - Verified via HTTP API on an isolated database.

8. **PASS** — Amortization override lifecycle works with a single snapshot: `6.0% / $500` -> `22` months (`2028-02`), `$562.51` interest, `$50.0` min interest; `0.0% / $500` -> `20` months (`2027-12`), `$0.0` interest; `6.0% / $50` -> `payment_too_low`; clearing with `null / null` reverts to `pace` / `insufficient_data`.
   - Verified via HTTP API on an isolated database.

9. **PASS** — Invalid inputs return expected HTTP status codes: `422` for `monthly_spending_override <= 0`, `include_credit_cards: null`, non-cash account IDs in `excluded_cash_account_ids`, non-debt account IDs or partial/out-of-range APR/payment on `PUT /api/networth/trackers/debts/{account_id}`; `404` for non-existent account IDs on both endpoints.
   - Verified via HTTP API on an isolated database.

10. **PASS** — Live server on `http://127.0.0.1:8128` seeded with `scripts/seed_demo_db.py` returns exact demo figures (`cash_balance: 18000.0`, `auto_monthly_spending: 3488.21`, `target_3m: 10464.63`, `target_6m: 20929.26`, `months_of_runway: 5.2`, `gap_3m: 7535.37`, `gap_6m: -2929.26`, `status: "on_track"`, 13 history entries; `Mortgage` `$310,000.00`, `flat_or_growing`, 13 history entries), and setting `6.0% / $2,400` on `Mortgage` returns `209` months (`2044-04`), `estimated_total_interest: 189479.24`, and `min_monthly_interest: 1550.0`.
    - Verified directly against `http://127.0.0.1:8128`.

### Page

11. **FAIL** — Emergency Fund 3-Month Target surplus (`+$7,535.37 surplus`) and 6-Month Target gap (`-$2,929.26 needed`) render in muted gray (`rgb(142, 142, 147)` / `#8e8e93`) instead of green (`#30d158`) and red/amber (`#ff453a`).
    - **What passed:** No new top-level navigation tab was added (8 tabs unchanged); `#nw-trackers-section` appears directly below `#nw-accounts-card` and above `#insurance-card`; all numeric KPIs (`$18,000.00`, `5.2 months`, `$3,488.21/mo`, `$10,464.63`, `+$7,535.37 surplus`, `$20,929.26`, `-$2,929.26 needed`), the cash-balance history chart with dashed 3-month and 6-month target lines, and the checked `Demo Checking` (`$18,000.00`) toggle all render properly.
    - **Failure cause:** In `frontend/index.html`, `.nw-good { color: var(--good); }` and `.nw-bad { color: var(--bad); }` are declared at lines 347–348, while `.nw-tracker-kpi-sub { ... color: var(--muted); }` is declared later at lines 431–433 with equal CSS specificity (`0,1,0`). Consequently `.nw-tracker-kpi-sub` overrides `.nw-good` and `.nw-bad`, painting both sublabels `rgb(142, 142, 147)`.
    - **Screenshot:** `specs/028-emergency-fund-and-debt-paydown.verification/11-networth-emergency-fund.png`

12. **PASS** — Saving manual monthly spending override `$2,500` immediately updates Baseline to `$2,500.00/mo` (`Manual override`), Runway to `7.2 months`, 3-Month Target to `$7,500.00` (`+$10,500.00 surplus`), 6-Month Target to `$15,000.00` (`+$3,000.00 surplus`), redraws target lines below `$18,000`, and persists across page reload; clearing reverts to `$3,488.21` (`5.2 months`). Unchecking `Demo Checking` updates Emergency Cash to `$0.00` (`0.0 months`), persists across page reload, and re-checking restores `$18,000.00` (`5.2 months`).
    - **Screenshots:** `specs/028-emergency-fund-and-debt-paydown.verification/12a-ef-manual-override.png`, `specs/028-emergency-fund-and-debt-paydown.verification/12b-ef-excluded-cash.png`

13. **PASS** — Debt Paydown card defaults to `"Include credit cards"` unchecked, displays `Mortgage` (`$310,000.00`) with its balance history chart and `"Flat / growing — no payoff date at current pace"`, and omits `Demo Credit Card`. Checking `"Include credit cards"` adds `Demo Credit Card` (`$1,800.00`) with its own chart and status label, persists across reload, and unchecking hides it again.
    - **Screenshot:** `specs/028-emergency-fund-and-debt-paydown.verification/13-debt-include-credit-cards.png`

14. **PASS** — Creating `Auto Loan` (type `loan`) via the Net Worth UI and saving balances `2026-09: $16,000`, `2026-10: $15,500`, `2026-11: $15,000` immediately displays `Auto Loan` (`$15,000.00`) with a declining balance history chart, observed pace `-$500.00/mo`, and estimated payoff `May 2029 (30 months)`.
    - **Screenshot:** `specs/028-emergency-fund-and-debt-paydown.verification/14-debt-auto-loan-pace.png`

15. **PASS** — Saving `APR: 6` and `Monthly Payment: 2400` on `Mortgage` switches to Amortization mode showing `Est. payoff: Apr 2044 (209 months) · Est. interest: $189,479.24` and persists across reload; updating `Monthly Payment` to `1500` shows the inline red warning `Payment does not cover monthly interest (min > $1,550.00/mo)` with no payoff date; clearing the override reverts to `"Flat / growing — no payoff date at current pace"`.
    - **Screenshots:** `specs/028-emergency-fund-and-debt-paydown.verification/15a-mortgage-amortization.png`, `specs/028-emergency-fund-and-debt-paydown.verification/15b-mortgage-payment-too-low.png`

16. **PASS** — On a fresh empty database (`FINANCE_PIN_SHAKA=demo`), Emergency Fund displays `$0.00` cash with the `No Spending Baseline` empty state and Debt Paydown displays `No debt accounts tracked.`, with no `NaN`, `undefined`, or browser console errors.
    - **Screenshot:** `specs/028-emergency-fund-and-debt-paydown.verification/16-empty-db-state.png`

17. **PASS** — In a `390px` wide viewport on the demo database, Emergency Fund and Debt Paydown cards, KPI stats, charts, account checkboxes, and expanded per-debt APR/payment override controls render cleanly with zero horizontal page overflow (`documentElement.scrollWidth === 390`, `clientWidth === 390`).
    - **Screenshot:** `specs/028-emergency-fund-and-debt-paydown.verification/17-mobile-390px.png`
