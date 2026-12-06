# Hinds Finance Dashboard — Roadmap / Backlog

Lightweight Jira-style backlog for future phases. Not committed to any timeline —
capturing ideas so nothing gets lost, to revisit once the v2 build (dark theme,
net worth ranges, investments tab) ships.

## Phase 3 (next up for consideration)

- [ ] **Multi-currency support**
  - Store a `currency` field per account (default USD)
  - FX rate table (manual entry or a free FX API) to normalize net worth totals
    across currencies into one reporting currency
  - Display both native + converted amounts on transactions/holdings

- [ ] **Tax planning**
  - Federal + state income tax estimate based on income transactions/categories
  - Capital gains tracking on investment holdings (cost basis needed — bigger lift,
    may require tracking purchase lots, not just current holdings snapshots)
  - Simple IRMAA / tax-bracket awareness for the retirement projection (Boldin does
    this — ours is currently a single deterministic growth line with no tax model)

- [x] **Monte Carlo retirement projection** (shipped with the drawdown work —
  see DESIGN_retirement_drawdown_and_household.md)
  - Replace (or offer alongside) the current single deterministic compound-growth
    line with thousands of randomized market-return simulations
  - Show "probability of success" (e.g. "87% chance your balance lasts to age 95")
  - Needs a return-volatility assumption (e.g. historical S&P 500 std dev) in
    addition to the current mean annual_return_pct input

## Phase 4 (further out / unscoped ideas)

- [ ] Social Security claiming-age optimizer (simplified, like Boldin's explorer)
- [ ] Multiple retirement scenarios side-by-side (optimistic/average/pessimistic)
- [ ] Cost-basis tracking for investment holdings (needed for real capital gains tax)
- [ ] Automated bank-statement PDF parsing (today it's CSV-only)
- [ ] Mobile-friendlier layout pass (currently desktop-first, works on mobile but
      not optimized)
- [ ] Budget rollover / "envelope" style budgeting instead of pure month-reset

## Explicitly NOT planned (ongoing non-goals, revisit only if priorities change)

- Live bank/brokerage API linking (Plaid, etc.) — this app is intentionally
  offline/local-only; CSV import stays the ingestion method
- Live Zillow API — no public API exists; real estate values stay manual entry
