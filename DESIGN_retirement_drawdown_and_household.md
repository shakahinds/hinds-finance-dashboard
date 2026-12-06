# Retirement Drawdown & Two-Person Household — Design Brief

## Why

The Retirement tab can't yet answer "can we retire, and does the money last?"
`compute_projection` (backend/main.py) only grows balances until
`retirement_age` and then stops. Boldin and Empower's Retirement Planner are
built around the years *after* retirement: spending, Social Security,
required distributions, and the age the money runs out.

Today's model also assumes a single person:
- `retirement_assumptions` holds one `current_age` / `retirement_age`
  (currently 44 / 57) for the whole household.
- Every dollar of `monthly_contribution` goes into the pretax bucket. But
  Shaka's Acme 401(k) has a Roth 401(k) source (see
  `retirement_contribution_sources`), and there's a Roth IRA.
- Retirement accounts already have an individual owner (`accounts.owner` is
  `Shaka` or `Candy`). RMDs and the 59½ penalty depend on *that owner's*
  age, not one household age.
- `RMD_AGE = 73` is hard-coded. Under SECURE 2.0, anyone born in 1960 or later
  starts RMDs at **75**, which covers both of them. The number shown today is
  wrong for this family.

This brief covers roadmap items #1 (drawdown phase) and #3 (two people). Both
rewrite the same projection function, so they ship together.

## Goals

1. Project from today until both people reach their life expectancy. That
   means an accumulation phase, then a drawdown phase.
2. Model Shaka and Candy as separate people. Each has their own age,
   retirement age, contributions, Social Security, RMDs and early-withdrawal
   rules.
3. Headline answer: **"Money lasts until 2068 (Shaka 86, Candy 84)"** or
   **"Money lasts through the plan (age 95)"**. Also show the balance at
   retirement and at the end of the plan, both in today's dollars.
4. Keep the math deterministic and readable. It should be structured so
   Monte Carlo (roadmap item #2) can later run it over a random sequence of
   returns without a rewrite.

## Non-goals (this pass)

- Federal and state tax brackets, IRMAA, Roth conversions, and capital gains
  on taxable withdrawals. We keep the single `effective_tax_rate_pct`.
- Social Security benefit formulas, spousal and survivor benefits, and
  claiming optimization. The user types in the benefit amounts from
  ssa.gov.
- The Rule of 55, 72(t) SEPP, and other penalty exceptions. We only *flag*
  years that would trigger the 10% penalty.
- Salary and pre-retirement spending. Before retirement we assume the
  paycheck covers living costs, as today.
- Selling or downsizing the house, college costs for the 529s, and vesting
  of unvested RSUs (`equity_grants`).

## Data model

### New table `retirement_people`

One row per person, keyed by name so it matches `accounts.owner`.

| column | type | notes |
|---|---|---|
| id | INTEGER PK | |
| name | TEXT UNIQUE NOT NULL | `Shaka`, `Candy`; must equal `accounts.owner` |
| birth_year | INTEGER NOT NULL | Stored instead of age so ages never go stale |
| retirement_age | INTEGER NOT NULL | |
| life_expectancy | INTEGER NOT NULL DEFAULT 95 | Plan end for this person |
| contrib_pretax_monthly | REAL NOT NULL DEFAULT 0 | Includes employer match / profit sharing |
| contrib_roth_monthly | REAL NOT NULL DEFAULT 0 | Roth 401(k) + Roth IRA |
| contrib_taxable_monthly | REAL NOT NULL DEFAULT 0 | Brokerage / Savings Bonds |
| ss_claim_age | INTEGER | 62–70; NULL = no SS modeled |
| ss_monthly_benefit | REAL | Today's dollars, at `ss_claim_age`, from the SSA statement |
| updated_at | TEXT NOT NULL | |

There is no pension column because nobody in the household has one. Add it
if that changes.

### Extend `retirement_assumptions` (household-level)

New columns, added with the existing PRAGMA-check pattern
(`_migrate_retirement_effective_tax_rate`):

| column | default | notes |
|---|---|---|
| inflation_pct | 2.5 | Inflates spending, SS (COLA) and other income |
| retirement_spending_monthly | NULL | Today's dollars. NULL = drawdown not configured; accumulation-only, as today |
| other_income_monthly | 0 | Today's dollars, e.g. net rental income. The UI offers a prefill from `/api/rental/summary` |

Kept: `annual_return_pct` and `effective_tax_rate_pct`. The tax rate now
*actually* applies to pretax withdrawals; it's no longer just a display
figure.

Deprecated but kept for one release: `current_age`, `retirement_age` and
`monthly_contribution`. They're read only by the migration below.
`current_balance` stays as the manual fallback for when no accounts exist.

### Migration

On startup, if `retirement_people` is empty and a `retirement_assumptions`
row exists:
- Create **Shaka** with `birth_year = current_year − current_age`, the
  existing `retirement_age`, and `contrib_pretax_monthly =
  monthly_contribution`. (Open question 1: confirm the existing row is
  Shaka's.)
- Create **Candy** with the same birth year and retirement age and zero
  contributions. The UI marks her row "needs review" until it's saved once.

## Account → person mapping

- `type='retirement'` accounts belong to their `owner` (for example `Candy` →
  Summit IRAs; `Shaka` → Acme 401(k), Northstar Roth/Trad IRA). Pretax and Roth
  balances are tracked **per person**, because RMD age and the 59½ rule are
  per person.
- `type='investment'` accounts (Northstar brokerage, Savings Bonds, Acme Exec
  Comp) make up one **household taxable** bucket, whatever their owner. This
  matches today's `taxable_investable_total`.
- Contribution-source split (`retirement_contribution_sources`) keeps
  working as it does now: the 401(k)'s Roth 401(k) source goes into Shaka's
  Roth bucket.
- A retirement account whose owner matches no person (NULL or `Shaka &
  Candy`) is still counted, never silently dropped. It's assigned to the
  first person and returned with `needs_owner: true` so the UI can warn. This
  follows the net-worth completeness rule from the previous brief.

## Projection algorithm

`compute_projection(household, people, buckets, annual_returns)` returns one
row per calendar year from this year to the year the *last* person reaches
`life_expectancy`.

Growth compounds monthly at `annual_return / 12`, as today. Contributions are
added monthly into each person's three buckets until that person retires.
Withdrawals are worked out once a year and taken in 12 equal monthly
amounts. t = years from now; `infl(t) = (1 + inflation_pct/100)^t`.

For each year:

1. **Ages.** Each person's age = year − birth_year. Someone who has passed
   their life expectancy stops contributing and stops receiving SS. Their
   pretax and Roth balances roll into the surviving spouse's buckets as a
   spousal rollover; survivor SS is out of scope.
2. **Phase.** Drawdown starts in the year the **first** person retires.
   This is deliberately conservative: the working spouse's salary isn't
   modeled, so retirement spending is fully funded from savings once anyone
   retires. A working spouse keeps contributing. (Open question 2.)
3. **Need** = `retirement_spending_monthly × 12 × infl(t)` in drawdown years,
   otherwise 0.
4. **Income** = Σ SS for people at or above `ss_claim_age` (×12 ×
   infl(t)) + `other_income_monthly × 12 × infl(t)`.
5. **RMDs.** For each person at or above their RMD age (born ≤1950: 72;
   1951–1959: 73; 1960+: 75), RMD = their pretax balance on Jan 1 ÷ the IRS
   Uniform Lifetime Table divisor for that age (Pub 590-B, Table III; e.g.
   age 75 → 24.6). Roth buckets have no RMDs. RMDs are taxed at
   `effective_tax_rate_pct`. Net RMD counts toward the need, and any excess
   is reinvested in the taxable bucket.
6. **Gap** = need − income − net RMDs. If gap > 0, withdraw in this order:
   1. **Taxable** (no tax; cost basis isn't tracked, so this is a known
      simplification).
   2. **Pretax**, split across people in proportion to their pretax
      balances, grossed up so that `gross × (1 − tax) = net`. If that person
      is under 59½, also apply the 10% penalty in the gross-up and add an
      `early_withdrawal_penalty` flag for that person and year.
   3. **Roth** (no tax), split in proportion to balances. Pre-59½ Roth
      withdrawals are allowed without a flag in this pass, because
      contributions can come out tax- and penalty-free and earnings basis
      isn't tracked.
7. **Shortfall.** If every bucket hits 0 and the gap isn't covered, record
   `shortfall` = the uncovered amount. The first shortfall year is the
   **depletion year**.
8. **Balances** for the end of the year are reported in nominal dollars and
   in today's dollars (÷ infl(t)).

When `retirement_spending_monthly` is NULL, steps 3–7 are skipped. The
projection then runs to the plan end as accumulation only, and the summary
says "set a retirement spending goal".

### Monte Carlo (built in the same pass)

`annual_returns` is a list with one return per projected year. The
deterministic path passes `[annual_return_pct] × n_years`. `run_monte_carlo`
calls the same function 1,000 times with normally distributed annual returns
(mean `annual_return_pct`, std. dev. `return_volatility_pct`, default 12%)
from a fixed seed, so the odds only change when an input changes. A run
succeeds when it never has a shortfall. It runs only when a spending goal is
set and returns `success_pct` plus 10th/50th/90th-percentile balances per
year in today's dollars.

### Conventions as built

- Ages are calendar-year ages (year − birth_year). "Retire at R" means the
  last working, contributing year is the year the person turns R.
- RMDs, spending, SS and other income, and withdrawals all happen at the
  start of each year, before that year's growth. Flows are inflated from
  today to the start of that year.
- The 10% penalty applies to pretax withdrawals in any year before the one
  the person turns 60 (conservative about the 59½ date).
- With no spending goal, RMDs are still taken, and the after-tax amount is
  reinvested in taxable.

## API

- `POST /api/retirement` takes the household fields plus `people[]`. It
  replaces the set of people (upsert by name, removing anyone not posted)
  and marks them reviewed. The separate per-person endpoints were dropped
  because the form always saves everyone together.
- `GET/POST /api/retirement` responses add:
  - `people`: each person's `current_age`, `rmd_age`, `years_until_rmd`,
    `needs_review`, and pretax/roth totals (replacing the single household
    `rmd_age` / `years_until_rmd`).
  - `summary`: `depletion_year`, `depletion_ages`,
    `balance_at_first_retirement` (and `_real`), `balance_at_plan_end` (and
    `_real`), `first_penalty_year`, `income_coverage_pct`,
    `drawdown_configured`.
  - `projection[]` rows: `year`, `ages{name: age}`, `phase`, per-bucket and
    per-person balances, `balance_real`, the year's flows
    (`contributions`, `need`, `ss_income`, `other_income`, `rmd`,
    `withdrawal_taxable/pretax/roth`, `taxes`, `penalties`, `shortfall`),
    and `flags[]`.
  - `monte_carlo`: `success_pct`, `runs`, `volatility_pct`, and
    `bands_real[]`; null with no spending goal.
- `GET /api/retirement/accounts` adds `needs_owner` per account.

## Added after the first pass

- **Taxes are bracket-based.** The single effective rate was replaced by the
  2026 federal brackets and standard deduction (joint while both are alive,
  single after), indexed to inflation. 85% of SS counts as federal ordinary
  income. A flat `state_tax_rate_pct` applies to everything except SS. Pretax
  withdrawals are grossed up through the brackets (`_gross_for_net`).
  `heir_tax_rate_pct` values any pretax money left at the end. Not modeled:
  the 65+ deductions, NIIT, AMT, IRMAA, and the SS provisional-income formula.
- **Pre-Medicare health insurance.** Per person, `pre_medicare_health_monthly`
  (today's $) is added to the need in retired years before the year they
  turn 65, inflated at `healthcare_inflation_pct` (default 5%).
- **Capital gains on the brokerage.** The taxable bucket tracks cost basis
  (average cost). It starts at `taxable_cost_basis_pct` of today's balance;
  contributions and reinvested surpluses add basis. Withdrawals are grossed
  up for `capital_gains_tax_rate_pct` on their gain share.
- **Roth conversions.** Conversions run in retired years before each
  person's RMD age (or `roth_conversion_stop_age`). `fill_bracket` converts up
  to the top of a federal bracket on top of RMDs, SS and other income.
  `fixed` converts an amount in today's dollars, split by pretax balance.
  The conversion tax is part of that year's need, so it is paid from the
  brokerage first. With conversions on, the response adds
  `without_conversions` (the same plan with no conversions) and its Monte
  Carlo success, and the UI compares after-tax wealth at the end, lifetime
  taxes, RMDs and odds. After-tax wealth is the deciding number: lifetime
  taxes aren't time-adjusted, so early tax paid from the brokerage also
  costs its lost growth.
- **Withdrawal order.** `withdrawal_order` chooses pretax → Roth (default)
  or Roth → pretax for spending once the brokerage is empty. The bracket
  fill is sized after that year's spending withdrawals, and conversion tax
  is paid from taxable, then withheld from the converted money, then pretax.
- **Spending smile.** `spending_pattern="smile"` scales real spending each
  drawdown year by Blanchett (2014):
  0.00008·age² − 0.0125·age − 0.0066·ln(annual spending) + 0.546, capped at
  ±1% a year, using the living people's average age. Held flat before 60,
  outside the research's 60–90 range. Health insurance keeps its own growth.
- **Household retirement starts when everyone has retired** (answers open
  question 2). Spending, pre-Medicare health insurance, and Roth conversions
  wait for the last working person; until then their salary is assumed to
  cover living costs and their employer plan the family's health coverage.
  A person's retirement age still controls when their own contributions
  stop, so a spousal IRA funded by the working spouse continues until that
  spouse retires.
- **Spending guardrail.** With `guardrail_cut_pct` > 0, any drawdown year
  that starts with the portfolio (after inflation) more than
  `guardrail_trigger_pct` below its value at the first drawdown year cuts the
  spending goal by that much; health insurance isn't cut. It's
  path-dependent, so the Monte Carlo odds reflect it.
- **Unvested RSUs.** Unvested `equity_grants` feed the projection, each
  assumed to vest in full on its `next_vest_date`. The value grows at the
  year's return until the vest, then at the start of that year
  `rsu_vest_tax_rate_pct` (default 40%, sell-to-cover on top of salary) is
  withheld and the rest goes into the brokerage with that amount as basis.
  Monte Carlo moves it with the portfolio's returns, which understates the
  risk of holding a single stock.
- **Spending baseline.** `GET /api/spending/baseline` estimates today's
  spending from 12 months of checking and credit card transactions, with
  medical claim reimbursements netted against Healthcare.

## Frontend (Retirement tab)

- **People card**: two side-by-side columns (Shaka, Candy) with birth year,
  retirement age, life expectancy, monthly contributions by bucket (pretax /
  Roth / taxable), and SS claim age plus benefit. The SS benefit gets a hint:
  "from your ssa.gov statement, at the claiming age you chose".
- **Household card**: return %, inflation %, effective tax rate, retirement
  spending/month (today's $), other income/month with a "use net rental
  income" button.
- **Headline stat boxes**: "Money lasts until …", "Balance at retirement
  (today's $)", "SS + other income covers X% of spending at full
  retirement".
- **Chart**: stacked area (Pretax, Roth, Taxable) across the full lifespan,
  shown in today's dollars with a toggle to nominal. Mark each person's
  retirement year, each RMD start, and the depletion year with vertical
  lines.
- **Year-by-year table** (collapsed by default) showing the projection rows,
  with flagged years (penalty, shortfall) highlighted.
- Warnings: a person who still `needs_review`, any account with
  `needs_owner`, and "drawdown not configured".

## Tests

Extend `tests/test_retirement_tax_aware.py` and add
`tests/test_retirement_drawdown.py`. Work out the expected values by hand
with 0% return and 0% inflation, so the arithmetic is obvious:

- **Depletion timing**: taxable $100,000, spending $1,000/mo, no income →
  money runs out partway through year 9 (8 years 4 months), so the
  depletion year = first drawdown year + 8.
- **Withdrawal order**: taxable is emptied before any pretax withdrawal,
  and pretax before any Roth.
- **Gross-up**: a $7,800 net need from pretax at a 22% tax rate withdraws
  $10,000.
- **Penalty**: the same withdrawal at age 58 grosses up at 32% and sets the
  flag; at 60, no flag.
- **RMD age by birth year**: born 1959 → 73, born 1960 → 75.
- **RMD amount**: $246,000 pretax at age 75 → $10,000 RMD. An RMD larger
  than the need puts the after-tax excess into taxable.
- **Two people**: RMDs and penalties use the account owner's age, not the
  other person's. A Candy-owned IRA isn't penalized when Shaka is 58 and
  Candy is 60.
- **SS and inflation**: SS starts exactly at claim age. With 3% inflation,
  year-10 SS = benefit × 1.03^10.
- **Accumulation compatibility**: with drawdown unconfigured and one person,
  balances at retirement match today's projection. Today's
  `test_nominal_projection_math_unchanged_by_tax_rate` stays green.
- **Migration**: an existing `retirement_assumptions` row creates Shaka and
  Candy people rows, and running it a second time is a no-op.
- **Completeness**: an account with an unknown owner is still in the totals
  and has `needs_owner: true`.

`test_years_until_rmd` moves to per-person fields.

## Build order

1. Schema + migration + `/api/retirement/people` (tests first).
2. Per-person buckets and contribution routing in the accumulation phase.
   Results should match today's for the migrated data.
3. Drawdown: spending, income, RMDs, withdrawal order, shortfall, summary.
4. Frontend: People and Household cards, headline stats, chart, year table.
5. Remove the deprecated columns from the UI. The columns stay in the DB
   until a later cleanup.

## Open questions for Shaka & Candy

1. Is the current saved profile (age 44, retire at 57, $1,500/mo) Shaka's?
   What are Candy's birth year, retirement age, and monthly contributions,
   if any?
2. Should retirement spending start when the *first* person retires
   (default, conservative) or when *both* have retired?
3. Target retirement spending per month in today's dollars. Does it include
   the mortgage, or is the mortgage paid off by then?
4. SS estimates from each ssa.gov statement, and the claiming ages to model
   (62 / full retirement age / 70).
5. Should net rental income count as retirement income, and should the Acme
   "Opportunistic Investing" savings account count as taxable investable
   money? It's `type='savings'` today, so it's excluded.
6. Shaka retiring at 55 means a 401(k) withdrawal before 59½ would usually
   be penalized, unless the Rule of 55 applies. Is the bridge expected to
   come from taxable money, or should Rule of 55 support move into scope?
