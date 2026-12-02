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

## Status
Scaffolding in progress — see git log for build history.
