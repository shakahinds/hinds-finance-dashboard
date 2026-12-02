# Hinds Family Finance Dashboard

An **offline-first**, local-only finance dashboard for the Hinds family, inspired by
Empower (net worth + cash flow + budgeting) and Boldin (retirement/investment outlook).

No bank linking, no cloud sync, no external APIs. All data stays on this machine.
Monthly workflow: export CSVs from bank/credit card portals, upload them here, review.

## Stack (matches hinds-family-hub conventions)

- Backend: FastAPI + SQLite (`backend/main.py`, `backend/database.py`)
- Frontend: Single-page `index.html` (vanilla JS + Chart.js, no build step)
- Runs locally: `uvicorn backend.main:app --reload` on port 8010 (hinds-family-hub uses 8000)
- Access: PIN-gated for Shaka and Candy only (reuse the PIN-gate pattern from hinds-family-hub)

## Core Features

### 1. CSV Import
- Upload monthly bank/credit card CSV exports (one or more files per month)
- Flexible column mapping (date, description, amount, [category]) — bank exports vary
- Store raw transactions in SQLite, tagged with source account + import batch + month
- Auto-categorize by merchant/description keyword rules (editable rule list)
- Manual re-categorization of any transaction after import

### 2. Spending Dashboard (Empower-style Cash Flow)
- Spending by category (pie/bar chart), current month vs. previous month
- Spending by account/card
- Month-over-month trend line (last 12 months)
- Transaction list with search/filter by category, account, date range

### 3. Budget vs Actual
- Set a monthly budget per category
- Progress bars / over-budget alerts per category
- Rolling comparison: budgeted vs actual, last N months

### 4. Net Worth Tracker
- Manual entry of account balances (checking, savings, investment, retirement, debt) per month
- Net worth = assets − liabilities, tracked over time
- Net worth trend chart

### 5. Retirement & Investment Outlook (Boldin-style, simplified)
- Manual inputs: current retirement/investment balances, monthly contribution,
  expected annual return (%), target retirement age, current age
- Simple compound-growth projection chart to retirement age
- "Financial Health Score" style snapshot: savings rate, projected balance at retirement
- Not a full Monte Carlo simulator — a clear, understandable projection, editable assumptions

## Data Model (SQLite)

- `accounts` — id, name, type (checking/savings/credit/investment/retirement/loan), owner
- `transactions` — id, account_id, date, description, amount, category, import_batch_id
- `categories` — id, name, is_income (bool)
- `category_rules` — id, keyword, category_id (auto-categorization)
- `budgets` — id, category_id, month, amount
- `net_worth_snapshots` — id, month, account_id, balance
- `retirement_assumptions` — id, current_balance, monthly_contribution, annual_return_pct,
  current_age, retirement_age, updated_at

## Non-goals (v1)
- No bank API linking (Plaid, etc.) — CSV import only
- No multi-currency
- No tax calculations
- No Monte Carlo — single deterministic projection line is enough for v1
- No live Zillow API integration — Zillow has no public free API; Zestimate values
  are entered manually by the user (typed in from the Zillow website periodically)

## v2 Features (in progress)

### Dark theme
Site-wide dark color palette (replaces the current light Apple-style theme).

### Net Worth tab — overhauled
- Date-range selector: This Month, Last Month, 90 Days, 1 Year, YTD, Last Year, Custom
- Trend chart respects the selected range
- Prominent Assets total / Liabilities total / Net Worth summary cards
- Breakdown list grouped by account type

### Investments tab (new)
- Lists investment/retirement/real-estate accounts with current value
- Brokerage/IRA holdings import: CSV upload (symbol, shares, price columns — flexible
  mapping like the transaction importer), stored per account + as-of date
- Real estate: manual value entry (no live Zillow API — see non-goals), tracked as
  a net worth snapshot like any other asset account
- `accounts.type` gains a new value: `real_estate` (counts as an asset, like `investment`)

## Data Model additions (v2)
- `holdings` — id, account_id, symbol, description, shares, price, value, as_of_date, import_batch_id

## Status
Scaffolding in progress — see git log for build history.
