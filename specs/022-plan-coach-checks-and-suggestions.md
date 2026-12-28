# 022: Plan coach: automatic checks and suggestions

Issue: #22 · Status: Draft · Planner model: Gemini 4 Neon (High)

## Goal

Give the household an always-on, deterministic **Plan Coach** modeled on Boldin that scans existing SQLite data across four financial domains (**Retirement & Tax**, **Investments**, **Cash Flow & Budget**, and **Debt**), surfaces plain-English alerts with exact household dollar and percentage numbers, and lets the user jump straight to the relevant screen or dismiss/snooze individual alerts for 90 days. A compact **Top-3 Alerts** card appears on **Home** and the **full Plan Coach** (including a collapsible **Dismissed & Passing checks** section) lives inside **Retirement** without adding a new top-level navigation tab.

## Non-goals

- **No new top-level navigation tab.** Desktop stays at 8 `.tab-btn` tabs and mobile stays at 5 bottom-nav buttons plus 4 More-sheet items (preserving Specs 008 and 021).
- **No external APIs, market-data lookups, or AI/LLM calls.** Every rule and security classification runs offline and deterministically on local SQLite tables.
- **No Monte Carlo runs inside `GET /api/plan-coach`.** Rules read balances, holdings, budgets, transactions, debt configs, and saved retirement assumptions directly so the endpoint stays fast on every Home and Retirement tab load.
- **No automated trading, tax-return filing, or auto-editing of user assumptions.** Each alert provides a 1-click jump to the existing screen where the user can inspect or adjust their data.
- **No changes to `#21`'s Data & Settings consolidation or money formatting conventions.** Plan Coach adds read-first triage surfaces only (no data-entry forms on Home or Retirement).
- **No per-lot tax-loss harvesting or WASH-sale tracking** (tracked separately under `#6` / Phase 4 cost-basis lots).

## Acceptance criteria

Each criterion is one observable behavior, testable through the HTTP API or the
rendered page. The test author turns criteria 1–13 into tests in
`tests/acceptance/test_022_*.py`, and the verifier checks all 17 criteria on
the demo database (`scripts/seed_demo_db.py`, login `shaka` / `demo`) on port
`8122`.

### API & deterministic rule engine

1. **Given** an unauthenticated request to `GET /api/plan-coach`, `PUT /api/plan-coach/rules/{rule_key}`, or `DELETE /api/plan-coach/rules/{rule_key}`, **when** the request runs without a valid session cookie, **then** every endpoint returns `401` and writes no database rows; **when** an authenticated caller sends an invalid `as_of` date (such as `2026-02-30` or `bad-date`), an invalid `action` (anything other than `dismiss` or `snooze`), or a malformed `rule_key` (such as uppercase/spaces/illegal characters), **then** the endpoint returns `422`; **when** an authenticated caller calls `DELETE /api/plan-coach/rules/{rule_key}` for a rule key with no saved state, **then** the endpoint returns `404`.
2. **Given** an authenticated session on an empty database (no accounts, transactions, holdings, budgets, or retirement plan), **when** `GET /api/plan-coach` is called, **then** it returns `200` with `as_of` set to today's ISO date (`YYYY-MM-DD`), `active: []`, `dismissed: []`, all 8 rule families represented in `passing` (each with `state: "passing"` and `has_data: false`), and `summary` counts matching `active_count: 0`, `action_count: 0`, `opportunity_count: 0`, `info_count: 0`, `dismissed_count: 0`, `snoozed_count: 0`, `passing_count: 8`.
3. **Given** a saved retirement plan with working household members (`as_of.year - birth_year <= retirement_age`), **when** `GET /api/plan-coach?as_of=2026-12-28` runs, **then**:
   - a working person with a 401(k)-class plan (`contrib_pretax_monthly > 0`, or a matched `type='retirement'` account whose name contains `401`, `403`, `457`, or `tsp` case-insensitively, or `retirement_contribution_sources` rows) whose combined annual tax-advantaged contribution `(contrib_pretax_monthly + contrib_roth_monthly) * 12` is at least `$500` below their 2026 IRS age-based cap (`$24,500` for age `< 50`, `$32,500` for ages `50–59` and `64+`, `$35,750` for ages `60–63`) triggers an `opportunity` alert `retirement_contrib_room:<person_slug>` citing their exact age, annual contribution, IRS cap, and unused room, with `jump.tab == "retirement"` and `jump.section_id == "ret-people"`;
   - a working person without a 401(k)-class plan is evaluated against the 2026 IRS IRA cap (`$7,500` for age `< 50`, `$8,600` for age `>= 50`) with the same `$500` threshold;
   - a working person within `< $500` of their cap appears in `passing` with `has_data: true`, and an already-retired person (`as_of.year - birth_year > retirement_age`) does not trigger an active alert.
4. **Given** a saved retirement plan with `>= $100,000` in total pre-tax balance owned by people who have `>= 2` conversion-window years before their SECURE 2.0 RMD age (`rmd_age_for(birth_year) - max(current_age, retirement_age + 1) >= 2`), **when** `roth_conversion_strategy == "none"` (or `"fixed"` with `roth_conversion_annual <= 0`), **then** `GET /api/plan-coach` returns an `opportunity` alert `roth_conversion_window` citing the exact eligible pre-tax dollar balance, window length in years, age range, and RMD age, with `jump.tab == "retirement"` and `jump.section_id == "ret-conv-strategy"`; **when** the plan is updated to `roth_conversion_strategy == "fill_bracket"` (or `"fixed"` with `roth_conversion_annual > 0`), or when eligible pre-tax balance is `< $100,000` or window `< 2` years, **then** `roth_conversion_window` appears in `passing` with `has_data: true`.
5. **Given** investment and retirement accounts with holdings (including multi-currency accounts and accounts with multiple historical `as_of_date` imports), **when** `GET /api/plan-coach` evaluates asset location using only each account's latest `as_of_date` converted to USD via `fx_rates`, **then**:
   - holding `>= $5,000` USD of tax-inefficient securities (bond, REIT, or high-dividend tickers such as `BND`, `AGG`, `VNQ`, `SCHD`, `VYM`, `JEPI`, or matching description keywords) inside a taxable account (`type='investment'` with `tax_treatment` null/`'taxable'`, or any account with `tax_treatment='taxable'`) while household tax-advantaged space (`pretax_total + roth_total` or tax-advantaged holdings value) is `> $0` triggers an `opportunity` alert `asset_location` citing the exact tax-inefficient USD amount, percentage of taxable holdings, flagged ticker symbol(s), and tax-advantaged balance (and noting broad low-turnover index funds such as `VOO`/`VTI` held in tax-advantaged accounts when present), with `jump.tab == "investments"` and `jump.account_id` set to the taxable account with the largest tax-inefficient balance;
   - municipal/tax-exempt bonds (`MUB`, `VTEB`, or `"municipal"`/`"tax-exempt"` descriptions) in taxable accounts, broad index funds (`VOO`, `VTI`, `SPY`) in taxable accounts, tax-inefficient holdings inside retirement (`pretax`/`roth`) accounts, or taxable holdings when tax-advantaged space is `$0` do **not** trigger `asset_location` (it appears in `passing`).
6. **Given** holdings across one or more `investment`, `retirement`, and `529` accounts (including non-USD accounts), **when** `GET /api/plan-coach` aggregates each individual stock's latest USD market value across all invested accounts divided by the total invested portfolio (`latest holdings sum` per account with holdings, else `latest USD snapshot balance` for invested accounts without holdings), **then**:
   - any single stock whose share is strictly `> 15.0%` triggers an `action` alert `single_stock_concentration:<symbol_lower>` citing the ticker, exact USD value, total invested portfolio, and percentage share, with `jump.tab == "investments"` and `jump.account_id` set to the account holding the largest share of that stock;
   - a single stock at exactly `15.0%` does **not** trigger;
   - broad index/bond/dividend/REIT ETFs and mutual funds (`VTI`, `VOO`, `SPY`, `VXUS`, `BND`, `SCHD`, `VNQ`, or descriptions containing `ETF`, `Index`, `Fund`, `Bond`, `Money Market`) never trigger single-stock concentration even at `100%` of the portfolio;
   - when holdings exist and no single stock exceeds `15%`, `single_stock_concentration` appears in `passing` with `has_data: true`.
7. **Given** checking/savings balances, optional `cash_equivalent` holdings (`VMFXX`, `SPAXX`, `CASH`, etc.) inside brokerage/retirement accounts, and the Emergency Fund 6-month target (respecting `emergency_fund_exclusions`, `tracker_settings.monthly_spending_override`, and FX rates), **when** `GET /api/plan-coach` evaluates cash drag, **then**:
   - with a spending baseline (`target_6m` available), when `excess_cash_usd = total_cash_usd - target_6m >= 10,000` and (`liquid_plus_invested == 0` or `cash_share_pct > 10.0`), `cash_drag` triggers citing exact cash balance, portfolio share %, 6-month target, and excess USD, with severity `opportunity` when `excess_cash_usd >= 25,000` or `cash_share_pct >= 20.0`, and severity `info` when `10,000 <= excess_cash_usd < 25,000` and `cash_share_pct < 20.0`, jumping to `tab: "investments"`;
   - without a spending baseline (`target_6m` is null), `cash_drag` triggers with severity `info` only when `total_cash_usd >= 25,000` and `cash_share_pct > 20.0`;
   - when cash is at or below `target_6m`, excess is `< $10,000`, or `cash_share_pct <= 10.0%` (with investments present), `cash_drag` appears in `passing`.
8. **Given** expense categories (`is_income = 0`) with monthly budgets (`round(amount, 2) > 0`) and counted transactions across complete months strictly before `as_of`'s current month, **when** `GET /api/plan-coach?as_of=...` evaluates consecutive over-budget streaks ending at `anchor_month` (the latest complete month `< current_month` that has a bank transaction or budget row), **then**:
   - each category where `round(spent, 2) > round(budget, 2)` for `>= 3` consecutive calendar months ending at `anchor_month` triggers an `action` alert `budget_overrun:<category_slug>` citing the category name, consecutive month count, month range, average monthly spend, average budget, total overrun dollars, and overrun percentage, with `jump.tab == "budget"` and `jump.month == anchor_month`;
   - transactions in the in-progress current month are ignored, a broken streak (under or equal to budget in `anchor_month`), a missing budget month in the middle, an exact tie (`spent == budget`), or only `2` consecutive months over budget does **not** trigger;
   - when budgets exist and no category has a `>= 3`-month streak, `budget_overrun` appears in `passing` with `has_data: true`.
9. **Given** checking/savings accounts and either a 6-month auto spending baseline or a manual override in `tracker_settings` (respecting `emergency_fund_exclusions` and FX rates), **when** `GET /api/plan-coach?as_of=...` runs, **then** when `cash_balance < target_3m`, `emergency_fund_low` triggers as an `action` alert citing exact cash balance, months of runway, effective monthly spending, 3-month target, and dollar shortfall, with `jump.tab == "networth"` and `jump.section_id == "nw-emergency-fund-card"`; **when** `cash_balance >= target_3m`, `emergency_fund_low` appears in `passing` with `has_data: true` citing the runway and target.
10. **Given** `loan` and `credit` accounts with net worth snapshots (stored as positive or negative balances, USD or foreign currency) and APR overrides in `debt_paydown_config`, **when** `GET /api/plan-coach` runs, **then**:
    - each `loan` or `credit` account with latest USD `abs(balance) > 0` and `apr_pct > 7.0` triggers an `action` alert `high_apr_debt:<account_id>` citing account name, exact USD balance, APR %, and estimated annual interest (`balance_usd * apr_pct / 100`), with `jump.tab == "networth"`, `jump.section_id == "nw-debt-paydown-card"`, and `jump.account_id == <account_id>`;
    - an account with `apr_pct == 7.0`, zero latest balance, or no configured APR does **not** trigger;
    - when no account triggers, `high_apr_debt` appears in `passing` (`has_data: true` when at least one debt has a configured APR `<= 7.0` or total active debt is `$0`, else `has_data: false`).
11. **Given** an active alert with key `K`, **when** the caller sends `PUT /api/plan-coach/rules/K` with `{"action": "dismiss"}`, **then** `plan_coach_rule_states` persists `status="dismissed"` (`snoozed_until: null`) and subsequent `GET /api/plan-coach` calls omit `K` from `active` and include it in `dismissed` with `state: "dismissed"`; **when** the caller sends `PUT /api/plan-coach/rules/K` with `{"action": "snooze", "as_of": "2026-12-28"}`, **then** it returns `200` with `status: "snoozed"` and `snoozed_until: "2027-03-28"`, `GET /api/plan-coach?as_of=2027-03-27` keeps `K` in `dismissed` with `state: "snoozed"` and `snoozed_until: "2027-03-28"`, `GET /api/plan-coach?as_of=2027-03-28` returns `K` in `active` (without deleting the row on `GET`, so a subsequent `GET /api/plan-coach?as_of=2027-03-27` still sees it snoozed); **when** the caller sends `DELETE /api/plan-coach/rules/K`, **then** it returns `200` and `K` immediately reappears in `active`.
12. **Given** household data triggering alerts across all three severities (`action`, `opportunity`, `info`) and multiple dollar impacts, **when** `GET /api/plan-coach` runs, **then** `active` is deterministically sorted by `(severity_rank, -impact_usd, rule_key)` (`action` before `opportunity` before `info`, largest `impact_usd` first within each severity, `rule_key` ascending on ties), and `summary` counts (`active_count`, `action_count`, `opportunity_count`, `info_count`, `dismissed_count`, `snoozed_count`, `passing_count`) match the lengths and severities/states of `active`, `dismissed`, and `passing` exactly.

### Frontend HTML, CSS, and JS contract (verified via `GET /`)

13. **Given** `GET /` returns `200` HTML, **when** the markup, inline `<style>`, and inline `<script>` are inspected, **then**:
    - `#tab-home` contains `#home-coach` (below `#home-grid`, preserving `#home-checkin`, `#home-grid`'s 5 cards, and `#home-error`);
    - `#tab-retirement` contains `#ret-coach-card` with `#ret-coach-active`, `#ret-coach-filters`, and a collapsible `<details id="ret-coach-secondary">` containing `#ret-coach-dismissed` and `#ret-coach-passing`;
    - desktop `<nav class="tabs">` keeps exactly 8 `.tab-btn` elements and `#mobile-more-sheet` keeps exactly 4 `.mobile-sheet-item` elements (no new top-level tab), with zero external asset URLs;
    - inline `<style>` defines severity badge classes (`.coach-badge-action`, `.coach-badge-opportunity`, `.coach-badge-info`, `.coach-badge-passing`) and applies `font-variant-numeric: tabular-nums` to Plan Coach numeric summary/metric elements;
    - inline `<script>` defines `loadPlanCoach`, `renderHomePlanCoach`, `renderRetirementPlanCoach`, `setPlanCoachRuleState`, `restorePlanCoachRule`, `jumpToPlanCoachTarget`, and `openPlanCoachOnRetirement`, fetches `/api/plan-coach`, uses canonical `#21` money helpers (`formatWholeMoney` / `formatExactMoney`) with zero occurrences of broken `` `$${...toLocaleString(...)}` `` or `` `$${...toFixed(2)}` `` formatting patterns.

### Rendered browser behavior (stage 6 verifies on demo data, with screenshots)

Run the app on the demo database (`scripts/seed_demo_db.py`, login `shaka` / `demo`) on port `8122` and inspect in a real browser at desktop (`1440 × 900`) and mobile (`393 × 852`) viewports.

14. **Given** a `1440 × 900` desktop viewport after signing in as `shaka` / `demo`, **when** **Home** loads, **then** `#home-coach` renders below `#home-grid` showing the **Top-3 Plan Coach Alerts** (on default demo data: Roth conversion window and Alex's unused 401(k) room; when 4+ alerts are active, showing exactly 3 alerts plus a `+ N more alerts` link), each displaying a severity badge (`Action` / `Opportunity` / `Info`), plain-English explanation with exact household dollar/percentage numbers, a 1-click jump button, **Snooze 90d**, and **Dismiss**; clicking **View all checks →** switches to **Retirement** and scrolls `#ret-coach-card` into view.
15. **Given** the **Retirement** tab at `1440 × 900`, **when** `#ret-coach-card` is inspected and interacted with, **then**:
    - all active alerts appear (untruncated) with severity summary counts and working domain filter pills (`All`, `Retirement & Tax`, `Investments`, `Cash Flow & Budget`, `Debt`);
    - clicking **Dismiss** on one alert and **Snooze 90d** on another removes both from `#ret-coach-active` and moves them into `<details id="ret-coach-secondary">` (`Dismissed & Passing checks`);
    - reloading the page preserves both persisted states from SQLite (and `#home-coach` reflects the updated active alerts);
    - expanding **Dismissed & Passing checks** displays both the suppressed alerts (with `Dismissed` / `Snoozed until ...` badges and **Restore** buttons) and the passing checks (including Emergency Fund passing at `~5.2 months` and Cash Drag passing); clicking **Restore** returns an alert to `#ret-coach-active` immediately.
16. **Given** active alerts spanning all four domains (seeded via the app's own API on the demo database: a high-APR debt `> 7%`, a tax-inefficient and concentrated holding in `Joint Brokerage`, and a 3-month over-budget category alongside the default retirement alerts), **when** the user clicks each alert's 1-click jump button, **then**:
    - Retirement & Tax alerts switch to **Retirement** and scroll to `#ret-conv-strategy` or `#ret-people`;
    - Investments / Asset Location alerts switch to **Investments**, highlight the target account row, and load its holdings in `#holdings-table-wrap`;
    - Budget overrun alerts switch to **Budget** with `#budget-month` set to the overrun `anchor_month`;
    - Emergency Fund and High-APR Debt alerts switch to **Net Worth** and scroll to `#nw-emergency-fund-card` or `#nw-debt-paydown-card`.
17. **Given** a `393 × 852` mobile viewport after signing in, **when** **Home** (`#home-coach`) and **More → Retirement** (`#ret-coach-card` with **Dismissed & Passing checks** expanded) are inspected, **then** alert cards, badges, and action buttons wrap cleanly with zero horizontal overflow (`document.documentElement.scrollWidth <= window.innerWidth`), mobile navigation remains intact (5 bottom nav buttons, 4 More sheet items), and `@media print` on **Data & Settings** (`#tab-backup`) still prints only `#plan-report-card`.

### Test setup (for the test author, who does not see the code)

- All tests use the `client` fixture from `tests/conftest.py` (fresh isolated SQLite DB, signed in as authenticated user). Use a fresh unauthenticated `TestClient(app)` (without logging in) for the `401` checks in criterion 1.
- Existing API endpoints used to set up test scenarios:
  - `POST /api/accounts`: `{"name": str, "type": "checking|savings|credit|investment|retirement|loan|real_estate|insurance|529", "owner": str | None, "tax_treatment": "pretax|roth|taxable|n/a" | None, "currency": "USD" | ...}`
  - `PUT /api/fx-rates/{currency}`: `{"rate_to_usd": float}`
  - `POST /api/networth`: `{"month": "YYYY-MM", "account_id": int, "balance": float}`
  - `POST /api/import/holdings?account_id=<id>&as_of_date=YYYY-MM-DD&symbol_column=symbol&description_column=description&shares_column=shares&price_column=price&value_column=value` with multipart CSV file upload (`files={"file": ("holdings.csv", csv_bytes, "text/csv")}`).
  - `POST /api/transactions`: `{"account_id": int, "date": "YYYY-MM-DD", "description": str, "amount": float, "category": str}` (note: checking/savings spending is negative; credit card charges are positive).
  - `GET /api/categories` and `POST /api/budgets`: `{"category_id": int, "month": "YYYY-MM", "amount": float}`.
  - `PATCH /api/networth/trackers/settings`: `{"monthly_spending_override": float | None, "excluded_account_ids": list[int], "include_credit_cards": bool}`.
  - `PUT /api/networth/trackers/debts/{account_id}`: `{"apr_pct": float | None, "monthly_payment": float | None}`.
  - `POST /api/retirement`: `{"annual_return_pct": float, "inflation_pct": float, "retirement_spending_monthly": float, "roth_conversion_strategy": "none|fill_bracket|fixed", "roth_conversion_bracket_pct": float, "roth_conversion_annual": float, "people": [{"name": str, "birth_year": int, "retirement_age": int, "contrib_pretax_monthly": float, "contrib_roth_monthly": float, "contrib_taxable_monthly": float, ...}]}`.
- `GET /` serves `frontend/index.html` with inline `<style>` and `<script>` for criterion 13.

## API and data changes

### 1. Database schema (`backend/database.py`)

Add one new table to `SCHEMA` in `backend/database.py` (created automatically by `init_db()` via `CREATE TABLE IF NOT EXISTS`, requiring no destructive migration on the live database and intentionally omitted from `_REQUIRED_RESTORE_SCHEMA` so older `.db` backups still restore cleanly and get the table via `init_db(seed_users=False)`):

```sql
CREATE TABLE IF NOT EXISTS plan_coach_rule_states (
    rule_key TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK (status IN ('dismissed', 'snoozed')),
    snoozed_until TEXT DEFAULT NULL,
    updated_at TEXT NOT NULL
);
```

- `status = 'dismissed'` stores `snoozed_until = NULL`.
- `status = 'snoozed'` stores `snoozed_until = 'YYYY-MM-DD'` (90 calendar days after the reference date).

### 2. New endpoints (`backend/main.py`)

All three endpoints live under `/api/plan-coach` and require a valid session cookie via the existing `require_session` middleware (not in `_AUTH_EXEMPT_PATHS`).

#### `GET /api/plan-coach`

- **Query params:**
  - `as_of: Optional[str] = Query(None, description="Reference date YYYY-MM-DD; defaults to today")`. Must parse as a real calendar date (`datetime.strptime(val, "%Y-%m-%d").date()` after matching `^[0-9]{4}-[0-9]{2}-[0-9]{2}$`), else raise `422`.
- **Response schema (`200 OK`):**
  ```python
  class PlanCoachJumpOut(BaseModel):
      tab: Literal[
          "home", "spending", "budget", "networth", "investments", "rental", "retirement", "backup"
      ]
      section_id: Optional[str] = None
      label: str
      account_id: Optional[int] = None
      month: Optional[str] = None


  class PlanCoachItemOut(BaseModel):
      rule_key: str
      rule_type: Literal[
          "retirement_contrib_room",
          "roth_conversion_window",
          "asset_location",
          "single_stock_concentration",
          "cash_drag",
          "budget_overrun",
          "emergency_fund_low",
          "high_apr_debt",
      ]
      domain: Literal["retirement_tax", "investments", "cash_flow", "debt"]
      domain_label: str
      severity: Literal["action", "opportunity", "info"]
      severity_label: Literal["Action", "Opportunity", "Info", "Passing"]
      state: Literal["active", "dismissed", "snoozed", "passing"]
      has_data: bool = True
      snoozed_until: Optional[str] = None
      title: str
      explanation: str
      impact_usd: Optional[float] = None
      metrics: dict[str, Any] = Field(default_factory=dict)
      jump: PlanCoachJumpOut


  class PlanCoachSummaryOut(BaseModel):
      active_count: int
      action_count: int
      opportunity_count: int
      info_count: int
      dismissed_count: int
      snoozed_count: int
      passing_count: int


  class PlanCoachOut(BaseModel):
      as_of: str
      summary: PlanCoachSummaryOut
      active: list[PlanCoachItemOut]
      dismissed: list[PlanCoachItemOut]
      passing: list[PlanCoachItemOut]
  ```
- **Suppression & snooze expiry semantics:**
  - Look up `plan_coach_rule_states` for each triggered alert's `rule_key`:
    - `status == "dismissed"` → move to `dismissed` with `state = "dismissed"`, `snoozed_until = None`.
    - `status == "snoozed"` and `snoozed_until is not None` and `as_of_iso < snoozed_until` → move to `dismissed` with `state = "snoozed"`, `snoozed_until = row["snoozed_until"]`.
    - `status == "snoozed"` and (`snoozed_until is None` or `as_of_iso >= snoozed_until`) → expired snooze; keep in `active` with `state = "active"`, `snoozed_until = None`. **Never delete or mutate `plan_coach_rule_states` inside `GET /api/plan-coach`**, so evaluating with a future `?as_of=` never corrupts persisted state.
  - A rule that is currently passing is never placed in `dismissed` even if an old row exists in `plan_coach_rule_states`.
- **Sorting:**
  - `active`: sorted by `(severity_rank, -(impact_usd or 0.0), rule_key)` where `severity_rank = {"action": 0, "opportunity": 1, "info": 2}`.
  - `dismissed`: sorted by `(0 if state == "snoozed" else 1, severity_rank, -(impact_usd or 0.0), rule_key)`.
  - `passing`: sorted by `(0 if has_data else 1, domain_order, rule_key)` where `domain_order = {"retirement_tax": 0, "investments": 1, "cash_flow": 2, "debt": 3}`.

#### `PUT /api/plan-coach/rules/{rule_key}`

- **Path validation:** Strip whitespace; require `^[a-z0-9][a-z0-9_:-]{0,119}$` (lowercase ASCII slug/colon/hyphen/underscore only), else `422`.
- **Request schema:**
  ```python
  class PlanCoachRuleActionIn(BaseModel):
      action: Literal["dismiss", "snooze"]
      as_of: Optional[str] = Field(
          None,
          description="Optional YYYY-MM-DD reference date for computing the 90-day snooze window; defaults to today",
      )
  ```
- **Behavior:**
  - `action == "dismiss"`: upsert `status = 'dismissed'`, `snoozed_until = None`.
  - `action == "snooze"`: validate `as_of` if provided (else `date.today()`), compute `snoozed_until = (ref_date + timedelta(days=90)).strftime("%Y-%m-%d")`, upsert `status = 'snoozed'`, `snoozed_until = snoozed_until`.
  - `updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")`.
- **Response schema (`200 OK`):**
  ```python
  class PlanCoachRuleStateOut(BaseModel):
      rule_key: str
      status: Literal["dismissed", "snoozed"]
      snoozed_until: Optional[str] = None
      updated_at: str
  ```

#### `DELETE /api/plan-coach/rules/{rule_key}`

- Validates `rule_key` with the same regex (`422` if malformed).
- Deletes from `plan_coach_rule_states WHERE rule_key = ?`.
- If `cursor.rowcount == 0`, raises `404` (`"Rule state not found"`).
- Returns `200 OK`: `{"status": "ok", "rule_key": rule_key}`.

### 3. Deterministic Rule Specifications (All 4 Domains, 8 Rule Families)

Helper conventions shared across all rules:
- **Slugification (`_coach_slug(raw: str) -> str`):** Lowercase, replace runs of non-`[a-z0-9]` with `-`, strip leading/trailing `-`.
- **Money formatting inside `explanation`:** Format USD amounts in whole dollars (`$12,345`, `-$1,234`, ASCII `-` before `$`, `'en-US'` grouping commas) so alert prose matches `#21` KPI formatting; format percentages to 1 decimal place (or clean integer when exact, e.g. `15.0%` / `8.5%`).
- **Multi-currency conversion:** Every balance, holding value, and debt balance converts to USD via `_fx_rate_map(conn)` and `_convert_usd(val, currency, rates)`.
- **Latest holdings helper (`_latest_holdings_usd(conn)`):** For every `investment`, `retirement`, and `529` account with rows in `holdings`, selects ONLY rows matching that account's `MAX(as_of_date)`. Computes native market value as `h.value` when not null, else `h.shares * h.price` when both are not null, else `None`; ignores rows with non-positive or missing value; converts to USD via `_convert_usd`.
- **Emergency fund helper update:** Add an optional `as_of: Optional[date] = None` parameter to `_compute_emergency_fund` (defaulting to `date.today()`) so `/api/networth/trackers` behavior is unchanged while `/api/plan-coach?as_of=...` is completely deterministic.

#### Domain `retirement_tax` (`"Retirement & Tax"`)

1. **`retirement_contrib_room` — Unused 401(k) / tax-advantaged contribution room**
   - **2026 IRS constants (matching `TAX_BASE_YEAR = 2026` in `backend/main.py`):**
     - `IRS_401K_LIMIT_2026 = 24_500.0`
     - `IRS_401K_CATCHUP_50_2026 = 8_000.0` (total `$32,500` for ages `50–59` and `64+`)
     - `IRS_401K_CATCHUP_60_63_2026 = 11_250.0` (total `$35,750` for ages `60–63`, SECURE 2.0)
     - `IRS_IRA_LIMIT_2026 = 7_500.0`
     - `IRS_IRA_CATCHUP_50_2026 = 1_100.0` (total `$8,600` for age `50+`)
   - **Plan-type detection per person `p` in `retirement_people`:**
     - `age = as_of.year - p["birth_year"]`. Skip `p` if `age > p["retirement_age"]`.
     - Match `type='retirement'` accounts to `p` via `_match_person(account.owner, names)`.
     - `has_401k_plan = (p["contrib_pretax_monthly"] > 0) or any(re.search(r"401|403|457|\btsp\b", a.name, re.I) or a.has_source_breakdown for a in matched_accounts)`.
     - If `has_401k_plan`: cap is 401(k) limit for `age` (`plan_kind = "401(k)"`); else cap is IRA limit for `age` (`plan_kind = "IRA"`).
     - `annual_contrib = round((p["contrib_pretax_monthly"] + p["contrib_roth_monthly"]) * 12.0, 2)`.
     - `unused_room = round(cap - annual_contrib, 2)`.
   - **Trigger:** `unused_room >= 500.0`.
     - `rule_key = f"retirement_contrib_room:{_coach_slug(p['name'])}"`
     - `severity = "opportunity"`, `impact_usd = unused_room`
     - `jump = {"tab": "retirement", "section_id": "ret-people", "label": "Adjust Contributions"}`
     - `metrics`: `person`, `age`, `plan_kind`, `annual_contrib_usd`, `annual_limit_usd`, `unused_room_usd`
   - **Passing:** Each working person with `unused_room < 500.0` emits a passing check `retirement_contrib_room:{slug}` (`has_data: true`). If `retirement_people` is empty, emit one passing check `retirement_contrib_room` (`has_data: false`). If all people in `retirement_people` are already retired, emit one passing check `retirement_contrib_room` (`has_data: true`).

2. **`roth_conversion_window` — Roth conversion window before RMDs start**
   - **Inputs:** Latest `retirement_assumptions`, `retirement_people`, `_retirement_buckets(conn)`, `_assign_owners(buckets, names)`.
   - If no saved retirement plan or no people, emit `roth_conversion_window` in `passing` (`has_data: false`, jump `retirement` / `retirement-form`).
   - For each person `p` with `pretax_bal = pretax_by[p["name"]]` (or fallback `assumptions["current_balance"]` on first person when `not buckets.has_linked_accounts`):
     - `current_age = as_of.year - p["birth_year"]`
     - `rmd_age = rmd_age_for(p["birth_year"])`
     - `window_start_age = max(current_age, p["retirement_age"] + 1)`
     - `window_years = max(0, rmd_age - window_start_age)`
     - Person is eligible if `pretax_bal > 0` and `window_years >= 2`.
   - `eligible_pretax_usd = round(sum(pretax_bal for eligible people), 2)`, `max_window_years = max((window_years for eligible people), default=0)`.
   - `conversions_enabled = (strategy == "fill_bracket") or (strategy == "fixed" and roth_conversion_annual > 0)`.
   - **Trigger:** `(not conversions_enabled) and eligible_pretax_usd >= 100_000.0 and max_window_years >= 2`.
     - `rule_key = "roth_conversion_window"`
     - `severity = "opportunity"`, `impact_usd = round(eligible_pretax_usd / max_window_years, 2)`
     - `jump = {"tab": "retirement", "section_id": "ret-conv-strategy", "label": "Explore Roth Conversions"}`
     - `metrics`: `eligible_pretax_usd`, `window_years`, `window_start_age`, `rmd_age`, `current_strategy`
   - **Passing:** Emits `roth_conversion_window` (`has_data: true`) explaining that conversions are already enabled, or that pre-tax balance / pre-RMD window is below threshold.

3. **`asset_location` — Asset location / tax-efficiency by bucket**
   - **Holding classification (`_classify_holding_tax_efficiency(symbol, description)`):**
     - `symbol_up = (symbol or "").strip().upper()`, `desc_low = (description or "").strip().lower()`.
     - **Municipal / tax-exempt exception (always `tax_efficient_muni`):** `symbol_up` in `{"MUB", "VTEB", "VTEAX", "TFI", "HYD", "SUB", "VWITX", "VMLTX", "SHM"}` OR `"municipal"` / `"muni "` / `"tax-exempt"` / `"tax exempt"` in `desc_low`.
     - **`cash_equivalent`:** `symbol_up` in `{"VMFXX", "SPAXX", "FDRXX", "SWVXX", "SPRXX", "VUSXX", "FZFXX", "SNSXX", "CORE", "CASH", "USD", "MMF", "FCASH", "QACDS"}` OR any of `("money market", "settlement fund", "cash sweep", "federal money", "treasury money")` in `desc_low`.
     - **`tax_inefficient` (ordinary income / bonds / REITs / high-dividend):** `symbol_up` in:
       - Bonds: `{"BND", "AGG", "VBTLX", "FXNAX", "FTBFX", "SCHZ", "TLT", "IEF", "SHY", "TIP", "VTIP", "SCHP", "LQD", "HYG", "JNK", "VCIT", "VCSH", "BSV", "BIV", "BLV", "BNDX", "PIMIX", "DODIX", "SGOV", "BIL", "USFR"}`
       - REITs: `{"VNQ", "VGSLX", "SCHH", "IYR", "XLRE", "O", "AMT", "PLD", "SPG", "EQIX", "PSA", "DLR", "WELL", "VICI"}`
       - High-dividend / Income: `{"JEPI", "JEPQ", "QYLD", "XYLD", "RYLD", "DIVO", "SCHD", "VYM", "VHYAX", "HDV", "SPYD", "DVY", "SDY", "VIG", "DGRO", "PFF", "PGX", "MAIN", "ARCC"}`
       - OR any of `("bond", "fixed income", "treasury", "corporate debt", "high yield", "reit", "real estate", "high dividend", "dividend yield", "equity premium income", "covered call", "income fund", "preferred stock", "inflation-protected")` in `desc_low`.
     - **`tax_efficient_index` (broad low-turnover equity index):** `symbol_up` in `{"VOO", "SPY", "IVV", "SPLG", "VFIAX", "FXAIX", "SWPPX", "VTI", "VTSAX", "ITOT", "SCHB", "FSKAX", "SWTSX", "VXUS", "VTIAX", "IXUS", "SCHF", "FSPSX", "VEA", "VWO", "IEMG", "VT", "VTWAX", "QQQ", "QQQM", "VUG", "VTV", "SCHX", "SCHG"}` OR any of `("s&p 500", "total stock", "total market", "500 index", "international stock", "developed markets", "emerging markets", "index")` in `desc_low`.
     - **`other_equity`:** all remaining securities.
   - **Account buckets:**
     - **Tax-advantaged:** `account.type == 'retirement'` OR `account.tax_treatment in ('pretax', 'roth')`.
     - **Taxable:** `account.type == 'investment'` and `account.tax_treatment in (None, '', 'taxable')`, OR any account with `account.tax_treatment == 'taxable'`.
     - `tax_advantaged_space_usd = max(buckets.pretax_total + buckets.roth_total, sum of latest USD holdings in tax-advantaged accounts)`.
   - **Trigger:** `tax_inefficient_in_taxable_usd >= 5_000.0` AND `tax_advantaged_space_usd > 0.0`.
     - `rule_key = "asset_location"`
     - `severity = "opportunity"`, `impact_usd = tax_inefficient_in_taxable_usd`
     - `jump = {"tab": "investments", "account_id": largest_taxable_account_id, "label": "Review Holdings"}`
     - Explanation cites exact `tax_inefficient_in_taxable_usd`, its share % of total taxable holdings, top flagged ticker symbols, and `tax_advantaged_space_usd` — and if `tax_efficient_index` holdings also exist in tax-advantaged accounts, explicitly cites that USD amount and ticker(s) as an ideal swap candidate.
     - `metrics`: `tax_inefficient_in_taxable_usd`, `taxable_holdings_total_usd`, `tax_inefficient_share_pct`, `tax_advantaged_space_usd`, `flagged_symbols`, `tax_adv_index_usd`, `tax_adv_index_symbols`
   - **Passing:** If zero taxable holdings exist, `has_data: false` with jump to `backup` / `import-holdings-card`; else `has_data: true`.

#### Domain `investments` (`"Investments"`)

4. **`single_stock_concentration` — Single-stock concentration (`> 15%`)**
   - **Diversified/cash exclusion:** Exclude any holding whose `symbol_up` is in the `cash_equivalent`, `tax_efficient_index`, `tax_efficient_muni`, or diversified ETF/fund subset of `tax_inefficient` (bond/dividend/REIT ETFs and mutual funds: `BND`, `AGG`, `VBTLX`, `FXNAX`, `FTBFX`, `SCHZ`, `TLT`, `IEF`, `SHY`, `TIP`, `VTIP`, `SCHP`, `LQD`, `HYG`, `JNK`, `VCIT`, `VCSH`, `BSV`, `BIV`, `BLV`, `BNDX`, `PIMIX`, `DODIX`, `SGOV`, `BIL`, `USFR`, `VNQ`, `VGSLX`, `SCHH`, `IYR`, `XLRE`, `JEPI`, `JEPQ`, `QYLD`, `XYLD`, `RYLD`, `DIVO`, `SCHD`, `VYM`, `VHYAX`, `HDV`, `SPYD`, `DVY`, `SDY`, `VIG`, `DGRO`, `PFF`, `PGX`) OR whose `desc_low` contains any of `("etf", "index", "fund", "target date", "target retirement", "money market", "settlement", "bond", "treasury", "municipal", "s&p 500", "total stock", "total market")`. All remaining securities are treated as individual stocks.
   - **Denominator (`invested_portfolio_usd`):** Across every account with `type IN ('investment', 'retirement', '529')`: if that account has latest holdings with total USD value `> 0`, add that holdings sum; otherwise add its latest positive USD snapshot balance (or contribution sources sum for retirement accounts with source breakdowns).
   - **Aggregation:** Sum each individual stock's latest USD value across all `investment`, `retirement`, and `529` accounts by `symbol_up`.
   - **Trigger:** `invested_portfolio_usd > 0` and `stock_value_usd / invested_portfolio_usd > 0.15 + 1e-9`.
     - `rule_key = f"single_stock_concentration:{_coach_slug(symbol_up)}"`
     - `severity = "action"`, `impact_usd = round(stock_value_usd - 0.15 * invested_portfolio_usd, 2)`
     - `jump = {"tab": "investments", "account_id": largest_account_id_for_symbol, "label": "Review Holdings"}`
     - `metrics`: `symbol`, `value_usd`, `invested_portfolio_usd`, `share_pct`, `threshold_pct: 15.0`
   - **Passing:** If zero holdings exist across invested accounts, emit `single_stock_concentration` (`has_data: false`, jump `backup` / `import-holdings-card`); if holdings exist and no single stock triggers, emit `single_stock_concentration` (`has_data: true`).

5. **`cash_drag` — Excess idle cash**
   - **Inputs:**
     - `ef = _compute_emergency_fund(conn, manual_override, excluded_ids, as_of=as_of_date)`
     - `brokerage_cash_usd`: sum of latest USD `cash_equivalent` holdings inside `investment`, `retirement`, and `529` accounts.
     - `total_cash_usd = round(ef["cash_balance"] + brokerage_cash_usd, 2)`
     - `liquid_plus_invested_usd = round(ef["cash_balance"] + invested_portfolio_usd, 2)` (no double-counting because `brokerage_cash_usd` is already inside `invested_portfolio_usd`).
     - `cash_share_pct = round(100.0 * total_cash_usd / liquid_plus_invested_usd, 1)` when `liquid_plus_invested_usd > 0` else `0.0`.
   - **Trigger:**
     - **With spending baseline (`ef["target_6m"] is not None`):** `excess_cash_usd = round(total_cash_usd - ef["target_6m"], 2)`. Triggers when `excess_cash_usd >= 10_000.0` AND (`liquid_plus_invested_usd == 0` OR `cash_share_pct > 10.0`).
       - `severity = "opportunity"` if (`excess_cash_usd >= 25_000.0` or `cash_share_pct >= 20.0`), else `"info"`.
       - `impact_usd = excess_cash_usd`.
     - **Without spending baseline (`ef["target_6m"] is None`):** Triggers with `severity = "info"` when `total_cash_usd >= 25_000.0` AND `liquid_plus_invested_usd > 0` AND `cash_share_pct > 20.0`.
       - `impact_usd = total_cash_usd`.
     - `rule_key = "cash_drag"`
     - `jump = {"tab": "investments", "section_id": "inv-accounts-table", "label": "Review Investments"}`
     - `metrics`: `total_cash_usd`, `bank_cash_usd`, `brokerage_cash_usd`, `target_6m_usd`, `excess_cash_usd`, `liquid_plus_invested_usd`, `cash_share_pct`
   - **Passing:** If `liquid_plus_invested_usd == 0` and `total_cash_usd == 0`, emit `cash_drag` with `has_data: false` (jump `backup` / `bulk-balance-card`); else `has_data: true`.

#### Domain `cash_flow` (`"Cash Flow & Budget"`)

6. **`budget_overrun` — `>= 3` consecutive months over budget in a category**
   - **Inputs:**
     - `current_month = f"{as_of.year:04d}-{as_of.month:02d}"`
     - `anchor_month`: latest month `< current_month` that has either a bank transaction (`checking`, `savings`, `credit`) OR a budget row with `round(amount, 2) > 0`. If none exists, emit `budget_overrun` in `passing` (`has_data: false`, jump `budget`).
     - Look back up to `12` consecutive complete calendar months ending at `anchor_month` (`months = [_shift_month(anchor_month, i - 11) for i in range(12)]`).
     - Compute spending per month/category via `_cash_flow_by_month(conn, anchor_month, count=12)` and load `budgets` joined with `categories` (`c.is_income = 0`) for those 12 months.
     - For each expense category that has a positive budget (`round(amount, 2) > 0`) in `anchor_month`, walk backward from `anchor_month` counting consecutive months where both a positive budget exists AND `round(spent, 2) > round(budget, 2)`.
   - **Trigger:** `streak_months >= 3`.
     - `rule_key = f"budget_overrun:{_coach_slug(category_name)}"` (append `-{category_id}` only if two distinct categories share the same slug).
     - `severity = "action"`, `impact_usd = round(sum(spent - budget for streak months), 2)`
     - `jump = {"tab": "budget", "month": anchor_month, "label": "Review Budget"}`
     - `metrics`: `category`, `streak_months`, `start_month`, `end_month`, `avg_spent_usd`, `avg_budget_usd`, `total_overrun_usd`, `overrun_pct`
   - **Passing:** If zero positive expense budgets exist in the 12-month window, emit `budget_overrun` (`has_data: false`, jump `budget`); else if no category has `streak_months >= 3`, emit `budget_overrun` (`has_data: true`).

7. **`emergency_fund_low` — Emergency fund below `3` months of spending**
   - **Inputs:** `ef = _compute_emergency_fund(conn, manual_override, excluded_ids, as_of=as_of_date)`.
   - **Trigger:** `ef["effective_monthly_spending"] is not None` AND `ef["cash_balance"] < ef["target_3m"]`.
     - `rule_key = "emergency_fund_low"`
     - `severity = "action"`, `impact_usd = round(ef["target_3m"] - ef["cash_balance"], 2)`
     - `jump = {"tab": "networth", "section_id": "nw-emergency-fund-card", "label": "Open Emergency Fund"}`
     - `metrics`: `cash_balance_usd`, `monthly_spending_usd`, `months_of_runway`, `target_3m_usd`, `shortfall_usd`
   - **Passing:** If `ef["effective_monthly_spending"] is None`, emit `emergency_fund_low` (`has_data: false`, jump `networth` / `nw-emergency-fund-card`); else emit `emergency_fund_low` (`has_data: true`).

#### Domain `debt` (`"Debt"`)

8. **`high_apr_debt` — High-APR debt (`> 7%` APR)**
   - **Inputs:** All `accounts` with `type IN ('loan', 'credit')`, their latest `net_worth_snapshots` balance converted to USD via `_convert_usd(abs(float(balance)), currency, rates)`, and their `debt_paydown_config.apr_pct`.
   - **Trigger:** Latest USD `balance_usd > 0.0` AND `apr_pct is not None` AND `apr_pct > 7.0`.
     - `rule_key = f"high_apr_debt:{account_id}"`
     - `severity = "action"`, `impact_usd = round(balance_usd * (apr_pct / 100.0), 2)` (estimated annual interest cost)
     - `jump = {"tab": "networth", "section_id": "nw-debt-paydown-card", "account_id": account_id, "label": "Open Debt Paydown"}`
     - `metrics`: `account_id`, `account_name`, `account_type`, `balance_usd`, `apr_pct`, `est_annual_interest_usd`, `threshold_apr_pct: 7.0`
   - **Passing:** If no debt triggers:
     - If at least one debt has `apr_pct <= 7.0` (with `balance_usd > 0`) OR there are zero debts with `balance_usd > 0`, emit `high_apr_debt` with `has_data: true`.
     - If active debts exist with `balance_usd > 0` but none have an APR configured in `debt_paydown_config`, emit `high_apr_debt` with `has_data: false` and jump to `networth` / `nw-debt-paydown-card` so the user can enter APRs.

## UI changes

All UI changes live in `frontend/index.html` (inline HTML, CSS, and JS — zero external assets).

### 1. Home tab (`#tab-home`): Compact Top-3 Plan Coach Alerts card (`#home-coach`)

- Add `<div id="home-coach" class="card coach-home-card"></div>` directly below `#home-grid` inside `#tab-home` (independent of `#home-grid`'s 3-column layout and `/api/home` error state, matching `#home-checkin`).
- `loadHomeTab()` invokes `loadPlanCoach()` alongside `loadCheckinCard()` and `/api/home` (guarded by a sequence counter `planCoachLoadSeq` so stale responses never overwrite newer state).
- Renders:
  - Header with title `Plan Coach`, active alert count pill, and `View all checks →` button calling `openPlanCoachOnRetirement()`.
  - Up to **3** active alert cards (`data.active.slice(0, 3)`), each showing:
    - Severity badge (`Action`, `Opportunity`, or `Info`) with `.coach-badge-*` styling,
    - Domain tag (`Retirement & Tax`, `Investments`, `Cash Flow & Budget`, `Debt`),
    - Title and plain-English explanation with exact household dollar/percentage numbers,
    - Action buttons: 1-click jump button (`jumpToPlanCoachTarget(...)`), **Snooze 90d** (`setPlanCoachRuleState(ruleKey, 'snooze')`), and **Dismiss** (`setPlanCoachRuleState(ruleKey, 'dismiss')`).
  - When `data.active.length > 3`, renders a footer button `+ ${data.active.length - 3} more alerts — View all in Retirement →` calling `openPlanCoachOnRetirement()`.
  - When `data.active.length === 0`, renders a clean green status line (`All active Plan Coach checks are clear`) with passing/dismissed counts and `View all checks →`.

### 2. Retirement tab (`#tab-retirement`): Full Plan Coach section (`#ret-coach-card`)

- Add `<div class="card" id="ret-coach-card" style="margin-top:1.5rem;">...</div>` directly below the top projection KPI `.stat-row` (`#ret-lasts` / `#ret-success` / `#ret-at-retirement`) and above `#ret-pattern-card` / `#retirement-form`.
- `loadRetirementTab()` and `submitRetirement()` call `loadPlanCoach()` so saving retirement assumptions immediately updates Plan Coach alerts.
- Renders:
  - Header with `🧭 Plan Coach`, summary count pills (`.coach-summary-count`, `tabular-nums`: Action / Opportunity / Info / Passing), and domain filter pills (`#ret-coach-filters`: `All`, `Retirement & Tax`, `Investments`, `Cash Flow & Budget`, `Debt`).
  - `#ret-coach-active`: full list of active alerts (filtered by selected domain pill when not `All`), each with severity badge, domain label, title, plain-English explanation, 1-click jump button, **Snooze 90d**, and **Dismiss**.
  - Collapsible `<details id="ret-coach-secondary" class="coach-secondary">` (closed by default):
    - `<summary>` shows counts, e.g. `Dismissed & Passing checks (N dismissed/snoozed · M passing)`.
    - `#ret-coach-dismissed`: dismissed and snoozed alerts with status badge (`Dismissed` or `Snoozed until <Month Day, Year>`), original severity badge, title, explanation, and **Restore** button (`restorePlanCoachRule(ruleKey)`).
    - `#ret-coach-passing`: passing checks with green `Passing` badge (`has_data: true`) or muted `Needs data` badge (`has_data: false`), domain label, title, explanation, and optional 1-click jump button.
- Every Dismiss, Snooze 90d, or Restore action awaits the API call, shows a brief confirmation toast, and reloads `loadPlanCoach()` so both `#home-coach` and `#ret-coach-card` stay synchronized immediately.

### 3. 1-Click Jump Routing (`jumpToPlanCoachTarget(jump)`)

- `retirement`: `await showTab('retirement')`, wait one animation frame, scroll `#<section_id>` (e.g., `#ret-conv-strategy`, `#ret-people`, `#ret-coach-card`) into view, and focus if focusable (`select`/`input`).
- `investments`: `await showTab('investments')`; if `jump.account_id`, call `await loadHoldings(jump.account_id)`, highlight `[data-inv-account-id="${jump.account_id}"]` in `#inv-accounts-table`, and scroll `#holdings-table-wrap` into view; else scroll `#inv-accounts-table` into view.
- `budget`: if `jump.month`, set `#budget-month` to `jump.month`, then `await showTab('budget')`.
- `networth`: `await showTab('networth')`, wait one animation frame, scroll `#<section_id>` (`#nw-emergency-fund-card` or `#nw-debt-paydown-card`) into view.
- `backup`: `openDataSettingsSection(jump.section_id)`.
- `openPlanCoachOnRetirement()`: navigates to `retirement` and scrolls `#ret-coach-card` into view.

### 4. Styling & `#21` Compliance

- Severity badge styles using existing dark-theme CSS tokens (`--bad`, `--accent`, `--warn`, `--good`, `--border`, `--bg`, `--card`):
  - `.coach-badge-action`: red tinted background (`rgba(255, 69, 58, 0.16)`) + `var(--bad)` text.
  - `.coach-badge-opportunity`: blue/accent tinted background (`rgba(10, 132, 255, 0.16)`) + `var(--accent)` text.
  - `.coach-badge-info`: amber/muted tinted background (`rgba(255, 159, 10, 0.16)`) + `var(--warn)` text.
  - `.coach-badge-passing`: green tinted background (`rgba(48, 209, 88, 0.16)`) + `var(--good)` text.
- Apply `font-variant-numeric: tabular-nums` to `.coach-summary-count`, `.coach-alert-body`, and `.coach-meta`.
- Use flex-wrap on `.coach-header`, `.coach-alert-header`, `.coach-alert-actions`, and `#ret-coach-filters` so `393 × 852` mobile viewports render cleanly with zero horizontal scroll.
- Keep `#tab-backup` print rules untouched so `@media print` continues printing only `#plan-report-card`.

## Planner's choices the owner can change

1. **2026 IRS contribution limits and combined pre-tax + Roth comparison for Rule 1:**
   Because `backend/main.py` anchors its tax brackets to `TAX_BASE_YEAR = 2026`, Rule 1 uses official 2026 IRS limits (`$24,500` 401(k) + `$8,000` age-50+ catch-up / `$11,250` ages 60–63; `$7,500` IRA + `$1,100` age-50+ catch-up) and compares `(contrib_pretax_monthly + contrib_roth_monthly) * 12` against the person's cap with a `$500` minimum gap to avoid monthly rounding noise. Note that `retirement_people.contrib_pretax_monthly` currently includes employer match, so flagged unused room is a conservative lower bound.
   *Alternative:* Separate employee deferral vs employer match by adding a new column on `retirement_people`, or add a 2027 IRS limit table (`$25,500` / `$8,500` / `$11,750`) keyed on `as_of.year` — adding a column would change the Retirement form UI, and keying on calendar year would shift alert thresholds automatically each January.
2. **Minimum thresholds for Roth conversion window (`$100,000` pre-tax, `>= 2` years), Asset location (`$5,000` tax-inefficient in taxable), and Cash drag (`$10,000` excess & `> 10%` cash share):**
   Concrete materiality floors prevent nagging over trivial balances (for example, a `$1,000` bond holding or `$20,000` working cash on a `$3M` portfolio) while clearly flagging real opportunities. Cash drag tiers into `Info` (`$10,000–$24,999` excess and `< 20%` share) vs `Opportunity` (`>= $25,000` excess or `>= 20%` share) so all three severity badges (`Action`, `Opportunity`, `Info`) have deterministic meaning.
   *Alternative:* Make every threshold lower or user-configurable in a settings table — configurable thresholds would add settings UI and database complexity beyond an automatic rule coach.
3. **Rule 4 (Single-stock concentration) denominator includes latest balances of invested accounts without imported holdings:**
   If a household imported holdings for their `$400k` brokerage but only has a balance snapshot for their `$640k` 401(k), using `$1.04M` as the invested portfolio denominator prevents false concentration alarms on positions that are small relative to total invested assets.
   *Alternative:* Compute concentration strictly over accounts that have imported holdings — that would make a `$70k` position in a `$400k` brokerage look like `17.5%` even when it is `< 7%` of the household's real invested portfolio.
4. **Rule 6 (Over-budget streak) requires consecutive positive budget rows ending at `anchor_month` and ignores the in-progress current month:**
   An over-budget streak triggers only when the category exceeded its budget in `>= 3` consecutive complete months up through the latest complete month (`anchor_month`), so fixing spending in the most recent month clears the alert immediately and partial-month spending never causes false triggers.
   *Alternative:* Carry forward a category's latest budget into months without an explicit budget row — skipped because Budget in this app is explicitly per-month (`UNIQUE(category_id, month)`), and assuming a budget existed in unbudgeted months could invent false overruns.
5. **Rule 8 (High-APR debt) checks all `loan` and `credit` accounts with configured `apr_pct > 7%` and positive balance, regardless of `tracker_settings.include_credit_cards`:**
   Credit cards paid off monthly without a saved APR in `debt_paydown_config` are never flagged, while any credit card or loan where the user explicitly entered an APR `> 7%` and carries a balance is flagged immediately.
   *Alternative:* Gate credit cards behind `tracker_settings.include_credit_cards` — that would silently hide a `24%` APR credit card the user explicitly entered an APR for unless they also toggled the Debt Paydown checkbox.
6. **Placement of `#home-coach` below `#home-grid` on Home and `#ret-coach-card` below the top KPI row on Retirement:**
   Putting `#home-coach` below `#home-grid` preserves the existing 3-column Home grid (`Net Worth`, `Cash Flow`, `Budget`, `Retirement`, `Attention`) and lets Plan Coach load independently like Monthly Check-In. Putting `#ret-coach-card` right after the Retirement KPI boxes (`Money lasts`, `Chance of success`, `Balance at retirement`) keeps Retirement read-first before the assumptions form.
   *Alternative:* Put `#home-coach` above `#home-grid` (between Monthly Check-In and the 5 KPI cards) or put `#ret-coach-card` at the bottom of Retirement below Stress Tests — placing it above `#home-grid` would push core Home KPIs below the fold, and placing it at the bottom of Retirement would bury it beneath long forms and charts.
7. **Representing unconfigured rules in `passing` with `has_data: false` (`Needs data` badge):**
   Keeping all 8 rule families visible inside the collapsible **Dismissed & Passing checks** section — distinguishing `Passing` (`has_data: true`) from `Needs data` (`has_data: false`, e.g., when no holdings or debt APRs have been entered yet) — makes it transparent which checks are verified versus awaiting inputs without cluttering Active alerts.
   *Alternative:* Hide rules lacking optional inputs completely from `passing` — that would leave the user unsure whether Asset Location or High-APR Debt is actually supported.

## Risks for the reviewer

1. **Mutating `plan_coach_rule_states` inside `GET /api/plan-coach`:**
   If `GET /api/plan-coach?as_of=...` deletes expired snooze rows when `as_of >= snoozed_until`, evaluating a future `as_of` date will destroy a still-active snooze. Snooze expiry must be a pure read-time comparison (`as_of_iso < snoozed_until`).
2. **Double-counting historical `holdings` imports or `brokerage_cash_usd`:**
   `holdings` keeps all historical `as_of_date` snapshots for an account. Querying without filtering to `MAX(as_of_date)` per `account_id` will double-count holdings in Rules 3, 4, and 5. Likewise, in Rule 5 (Cash drag), `brokerage_cash_usd` is already included in `invested_portfolio_usd`, so `liquid_plus_invested_usd` must be `ef["cash_balance"] + invested_portfolio_usd`, NOT `total_cash_usd + invested_portfolio_usd`.
3. **Multi-currency conversion and negative debt snapshot signs:**
   Non-USD holdings (`holdings` joined with `accounts.currency`) and non-USD debt balances (`net_worth_snapshots` joined with `accounts.currency`) must convert to USD via `_fx_rate_map` and `_convert_usd`. Debt balances must use `abs(balance)` so negative-stored legacy debt snapshots are handled identically to positive ones.
4. **Municipal bonds and diversified ETFs misclassified in Rules 3 and 4:**
   Municipal bond ETFs (`MUB`, `VTEB`, `"Municipal"` descriptions) are tax-exempt and belong in taxable accounts — they must never trigger Asset Location (`tax_inefficient`). Broad ETFs and mutual funds (`VTI`, `VOO`, `BND`, `SCHD`, `VNQ`, or descriptions containing `ETF`/`Index`/`Fund`) must never trigger Single-Stock Concentration even at 100% of a portfolio.
5. **Exact boundary comparisons (`> 15%`, `> 7%`, `>= 3` months, `< 3` months):**
   Single-stock concentration must be strictly `> 15%` (`15.0%` passes), high-APR debt strictly `> 7%` (`7.0%` passes), budget overrun `round(spent, 2) > round(budget, 2)` (exact tie passes) for `>= 3` consecutive complete months (ignoring the current in-progress month), and emergency fund must compare exact `cash_balance < target_3m` (not rounded `months_of_runway < 3.0`, which would misclassify `2.96` months rounded to `3.0`).
6. **Breaking `#8` or `#21` frozen acceptance tests:**
   Adding a 9th desktop `.tab-btn`, changing `#mobile-more-sheet` items, or introducing legacy `` `$${...toLocaleString(...)}` `` / `` `$${...toFixed(2)}` `` template strings in `<script>` will fail `test_008` or `test_021` AC 9. Keep navigation at 8 tabs and use only `formatWholeMoney` / `formatExactMoney` (with `tabular-nums`).
7. **Adding `plan_coach_rule_states` to `_REQUIRED_RESTORE_SCHEMA`:**
   Do **not** add `plan_coach_rule_states` to `_REQUIRED_RESTORE_SCHEMA` in `backend/main.py`; doing so would reject valid `.db` backups created before Spec 022. Rely on `init_db(seed_users=False)` creating the table on restore.
8. **Cross-tab jump race conditions:**
   When `jumpToPlanCoachTarget` switches from Home to Investments (with `account_id`) or Budget (with `month`), ensure `showTab` / `loadInvestmentsTab` / `loadBudgetTab` does not overwrite the selected `month` or clear `#holdings-table-wrap` after `loadHoldings(account_id)` starts.
