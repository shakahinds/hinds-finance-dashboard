# Hinds Finance Dashboard — Roadmap / Backlog

Lightweight backlog alongside GitHub Issues (the **Hinds Dashboard SDLC** board).
v2 (dark theme, net worth ranges, investments tab) has shipped; items below reflect
what is done versus still open in GitHub.

## Shipped (closed GitHub issues & completed milestones)

- [x] **Monte Carlo retirement projection** (shipped with the drawdown work —
  see `DESIGN_retirement_drawdown_and_household.md`)
- [x] **Tax-bracket-aware retirement projection & Roth conversions** (federal brackets,
  state tax, capital gains tax rate on aggregate cost basis, Roth bracket-fill)
- [x] **Automated bank-statement PDF parsing** (`/api/import/pdf` via `pdfplumber`)
- [x] **RSU vesting markers on the retirement chart** (#1, `specs/001-rsu-markers.md`)
- [x] **Empower & Boldin feature gap analysis** (#11 — spawned #14–#30)
- [x] **iPhone app spec** (#12, `specs/012-iphone-app.md` — spec merged; implementation pending)
- [x] **Home overview page** (#14, `specs/014-home-overview.md`)
- [x] **Cash flow view: income, spending, and savings by month** (#15,
  `specs/015-cash-flow-view-income-spending-a.md`)
- [x] **Offline/accuracy bug fixes**: negative debt balance sign (#31), local Chart.js
  bundle (#32), Budget Actual across checking + credit cards (#35)

## Phase 3 (next up / active GitHub issues)

- [ ] **Multi-currency support** (#7)
  - Store a `currency` field per account (default USD)
  - FX rate table (manual entry or a free FX API) to normalize net worth totals
    across currencies into one reporting currency
  - Display both native + converted amounts on transactions/holdings

- [ ] **Remaining tax planning** (#6)
  - More retirement tax detail: NIIT, IRMAA, senior deduction, yearly dividend tax (#6)
  - Federal + state income tax estimate based on income transactions/categories
  - Per-lot capital gains cost-basis tracking on investment holdings (currently modeled
    via aggregate `taxable_cost_basis_pct` in retirement projections)

- [ ] **Empower / Boldin parity features** (in progress / open issues)
  - In review / open PRs: Transaction search & CSV export (#19), Net worth page (#20),
    Lifetime income & tax chart (#23), Backup, restore & printable plan report (#30)
  - Backlog: Life events (#16), Safe spending & earliest retirement date (#17),
    Monthly check-in (#18), Reading layout (#21), Plan coach (#22),
    Stress tests (#25), Category rules editor (#26), Recurring charges (#27),
    Emergency fund & debt paydown (#28), Healthcare & LTC (#29),
    Portfolio analysis (#3), Bond-tent setting (#4), Net rental income in retirement (#5)

## Phase 4 (further out / unscoped ideas)

- [ ] Social Security claiming-age optimizer (#24)
- [ ] Multiple retirement scenarios side-by-side (#2)
- [ ] Cost-basis tracking for investment holdings (purchase lots for real capital gains tax)
- [ ] Mobile-friendly layout pass (#8)
- [ ] Budget rollover / "envelope" style budgeting (#9)

## Explicitly NOT planned (ongoing non-goals, revisit only if priorities change)

- Live bank/brokerage API linking (Plaid, etc.) — this app is intentionally
  offline/local-only; CSV/PDF import stays the ingestion method
- Live Zillow API — no public API exists; real estate values stay manual entry
