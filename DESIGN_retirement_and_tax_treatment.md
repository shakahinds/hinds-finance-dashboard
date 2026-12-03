# Retirement Tax-Treatment & Net Worth Completeness — Design Brief

## Why

Shaka flagged three real problems after using the dashboard:
1. Retirement accounts (Summit IRAs, Acme 401k) show as raw
   balances with no distinction between pre-tax and Roth money — but
   withdrawal age, RMDs, and tax treatment are completely different between
   them, and that matters for "can we actually retire" math.
2. Net worth silently excludes any account with no `net_worth_snapshots`
   row (checking, both credit cards, mortgage, Northstar brokerage, all 6
   Harbor savings accounts currently have ZERO snapshots and are invisible
   on the Net Worth tab even though their transactions are correctly filed).
3. The Retirement tab is a single manual-entry calculator, disconnected
   from the actual linked retirement accounts.

Before redesigning, we researched how Empower and Boldin actually handle
this (real review, not assumption):

### Empower (empower.com/tools)
- Dashboard aggregates ALL linked accounts (checking, savings, credit,
  loan, investment, 401k/IRA, mortgage) into one net worth number — no
  account type is excluded from net worth once connected.
- Separate tools: Net Worth, Retirement Planner, Budgeting & Cash Flow,
  Portfolio Analysis, Savings Planner, Debt Paydown, Emergency Fund,
  Transactions (auto-categorized).
- Retirement Planner: "Retirement Score" (% likelihood money lasts),
  editable assumptions (tax rate, inflation, life expectancy), spending
  goals, multiple comparable scenarios.
- Savings Planner ties Retirement Savings + Emergency Fund + Debt Paydown
  into one place, linked back to the Retirement Planner.

### Boldin (boldin.com)
- 15 account types, explicitly split by tax treatment:
  - **Pre-tax / tax-deferred**: Traditional 401(k)/403(b)/457(b),
    Traditional IRA, Rollover IRA, Inherited Traditional IRA. Contributions
    reduce taxable income; growth deferred; ALL distributions taxed as
    ordinary income; subject to RMDs (age 73, moving to 75).
  - **Roth**: Roth 401(k)/403(b)/457(b), Roth IRA, Inherited Roth IRA.
    Contributions are after-tax; growth and qualified withdrawals are
    tax-free; Roth IRAs and (since 2024) Roth 401(k)s have NO RMDs.
  - **Taxable**: brokerage/checking/savings/CD/money market. Dividends
    taxed yearly, gains taxed on sale.
  - HSA, 529 as their own types (tax-free for qualified use).
- Default withdrawal order: Taxable → Tax-Deferred → Roth → HSA (lowest
  growth rate within each bucket drawn first) — but user-customizable.
- RMDs computed automatically per IRS rules for tax-deferred + inherited
  accounts.
- Reports: Net Worth, Lifetime Cash Flow, Retirement Withdrawals, Required
  Distributions — all keyed off each account's tax treatment.

## What we're building (scoped to this family's actual accounts)

Not building Boldin's full 15-type system or Monte Carlo — scoping to what
Shaka/Candy actually hold: Traditional 401(k), Traditional/Rollover IRA,
Roth IRA (if any later), taxable brokerage, real estate, standard
cash/credit/loan accounts.

### 1. Schema: `accounts.tax_treatment`
Add a nullable column, one of: `pretax`, `roth`, `taxable`, `n/a`.
- `pretax` → Traditional 401(k), Traditional IRA, Rollover IRA. RMD age 73.
  Withdrawals taxed as ordinary income. Early withdrawal before 59½ is a
  10% penalty + ordinary income tax (barring exceptions).
- `roth` → Roth IRA, Roth 401(k). No RMDs. Qualified withdrawals tax-free
  (account open 5+ years AND owner 59½+).
- `taxable` → brokerage, savings, checking. No special withdrawal rules;
  capital gains/dividends taxed as realized.
- `n/a` → real estate, credit, loan (not a "withdrawable" retirement asset).

Backfill existing accounts:
- Acme 401(k) → `pretax`
- Summit Traditional IRA ...0101 → `pretax`
- Summit Rollover IRA ...0202 → `pretax` (rollover from a prior 401k is
  still pre-tax money unless explicitly converted)
- Everything else → `n/a` or `taxable` per existing `type`.

### 2. Net worth: never silently drop an account
Current bug: the Net Worth endpoint only shows accounts with a
`net_worth_snapshots` row for the queried month. Fix:
- `GET /api/networth` must also return accounts with ZERO snapshots, with
  `balance: null` and a `needs_snapshot: true` flag, so the UI can show
  "⚠️ no balance on file" instead of just omitting them.
- Add a lightweight `GET /api/accounts/missing-snapshot` helper the
  frontend can poll to drive a "complete your net worth" nudge banner.

### 3. Retirement tab rebuild
Replace the single manual-balance calculator with:
- A list of actual accounts where `type = 'retirement'`, grouped by
  `tax_treatment` (Pre-Tax vs Roth), each showing its current balance from
  the latest net worth snapshot.
- Combined totals per bucket (Total Pre-Tax, Total Roth, Total Taxable
  investable) feeding the retirement projection, instead of one manual
  number.
- Projection math becomes tax-aware at a basic level: pre-tax withdrawals
  reduce by an assumed effective tax rate (user-editable, Empower-style),
  Roth withdrawals don't. Keep it simple — not full Boldin-grade bracket
  modeling — but the distinction has to be real, not cosmetic.
- Surface RMD age (73) as an informational note once the user is within
  ~10 years of it, for any `pretax` account.

### 4. Also fix while touching this code (already identified, separate bugs)
- Seed `category_rules` from the real transaction merchant data already in
  the DB (currently zero rules exist — see
  `references/transaction-reconciliation.md` for merchant patterns found).
- PDF importer: `default_year = datetime.now().year` is wrong — it must
  parse the statement's actual date range from the PDF text (several
  statements print a literal "MMM D, YYYY to MMM D, YYYY" header) and
  assign year per-line from that range, handling the Dec→Jan boundary.

## Out of scope for this pass
Monte Carlo simulation, Roth Conversion Explorer, Social Security
optimizer, IRMAA, multi-state tax — these are on the existing ROADMAP.md
as future phases. This pass only fixes: tax-treatment modeling, net worth
completeness, category rules, and the date bug.
