# Verification Report — 016: Life events in the retirement plan

- **Issue:** #16
- **PR:** #80
- **Branch:** `feat/016-life-events-in-retirement-plan`
- **Commit verified:** `09dd96b`
- **Verifier model:** `Gemini 4 Neon (Medium)` (Google)
- **Date:** 2026-12-28
- **Environment:** Isolated git worktree (`hinds-finance-dashboard-016-life-events-in-retirement-plan`), freshly seeded demo DB (`scripts/seed_demo_db.py`, login `shaka` / `demo`), uvicorn on `http://127.0.0.1:8116`, Playwright Chromium `161.0.8219.4` at desktop (`1440×900`) and mobile (`390×844`), full pytest suite (`675 passed`).

## Summary

- **PASS:** 14 / 14
- **FAIL:** 0 / 14
- **Full pytest suite:** `675 passed` (`tests/acceptance/test_016_life_events_in_retirement_plan.py`: `10 passed`)

## Acceptance Criteria Verdicts

1. **PASS** — Unauthenticated access returns `401` on all four `/api/retirement/life-events` endpoints; empty defaults are clean.
   - Live server (`http://127.0.0.1:8116`) returned `401` for unauthenticated `GET /api/retirement/life-events`, `POST /api/retirement/life-events`, `PATCH /api/retirement/life-events/1`, and `DELETE /api/retirement/life-events/1`.
   - Authenticated `GET /api/retirement/life-events` returned `200` and `[]`; `GET /api/retirement` returned `life_events == []`, `education_529_total == 0.0`, and every projection row (49 rows including row `0`) had `life_event_inflow == 0.0`, `life_event_outflow == 0.0`, `withdrawal_529 == 0.0`, `education_529_balance == 0.0`, and `life_events == []`.
   - Confirmed on empty DB via `test_criterion_1_auth_and_empty_defaults` (PASSED).

2. **PASS** — Life events CRUD, ordering, partial PATCH with mode auto-clearing, 404, and 422 validation behave as specified.
   - Verified on live server (`POST` defaulting `end_year == start_year`, `PATCH` toggling `enabled`, `DELETE` returning `{"deleted": true, "id": id}`, missing ID returning `404` on `PATCH`/`DELETE`, blank whitespace name returning `422`).
   - Full ordering `(start_year ASC, end_year ASC, id ASC)`, direction/tax-mode auto-clearing on `PATCH`, and all invalid payload cases verified via `test_criterion_2_life_events_crud_ordering_patch_and_validation` (PASSED).

3. **PASS** — Inflation-adjusted vs. fixed-nominal inflows scale accurately using start-of-year cumulative inflation `t = (1 + infl) ** (i - 1)`.
   - Verified `$10,000` inflow across `Y + 1..Y + 3` at `10%` inflation produces `10000.0`, `11000.0`, `12100.0` (`taxable_balance == taxable_basis == 133100.0`), and patching to `inflation_adjusted: false` produces `10000.0` per year (`taxable_balance == 130000.0`, `total_spendable_income_real == 8264.46` within `$0.02`) via `test_criterion_3_inflation_adjusted_vs_fixed_nominal_inflow` (PASSED).

4. **PASS** — All inflow tax modes (`tax_free`, `capital_gains`, `ordinary_income`), custom rate overrides, Taxable cost basis updates, and Roth conversion bracket-room reduction match exact values.
   - Verified all five tax sub-cases (including `ordinary_income` progressive `$6,320.0` tax, Roth conversion reduction to `$16,500.0`, and `25%` flat override yielding `$12,500.0` tax with `ordinary_income == 0.0`) via `test_criterion_4_inflow_tax_modes_basis_and_roth_conversion_interaction` (PASSED).

5. **PASS** — Outflow events follow `withdrawal_order` (`roth_first` and `pretax_first`), gross up Pre-tax withdrawals for tax, preserve flow totals, and report depletion/shortfall on exhaustion.
   - Verified all three sub-cases via `test_criterion_5_outflow_drawdown_order_grossup_and_depletion` (PASSED).

6. **PASS** — Dedicated 529 education pool tracks separately from `current_balance`, funds `use_529_first` outflows tax-free before falling back to normal drawdown, compounds at year-end, and converts non-USD 529 snapshots via `fx_rates`.
   - Verified all six sub-cases (separation from `current_balance`, sequential 529 draw and fallback, `use_529_first: false` isolation, `12%` compounding to `56341.25`, and EUR->USD FX conversion) via `test_criterion_6_education_529_pool_routing_compounding_and_fx` (PASSED).

7. **PASS** — Enabled life events propagate across all five endpoints and disabling restores exact baseline results.
   - Live server (`http://127.0.0.1:8116`): creating a `$300,000` outflow in `Y + 2` lowered ending balance (`$2,545,351.46 -> $0.00`) and Monte Carlo success across all five endpoints (`/api/retirement`: `53.6% -> 33.6%`, `/api/home`: `53.6% -> 33.6%`, `/api/retirement/scenarios`: `81.1% -> 64.4%`, `/api/retirement/stress-tests`: `53.6% -> 33.6%`, `/api/report/plan`: `53.6% -> 33.6%` with `life_events` included under `retirement`).
   - Patching `{"enabled": false}` restored exact baseline values across all five endpoints. Also verified via `test_criterion_7_cross_endpoint_propagation_and_enable_toggle` (PASSED).

8. **PASS** — Past (`<= Y`) and post-plan (`> plan_end_year`) events have zero effect on projection rows, partial-overlap events apply only from `Y + 1`, and fresh demo seed numbers remain unchanged.
   - Live demo DB verified `life_events == []` and `education_529_total == 0.0` with untouched baseline projection (`end_bal = $2,545,351.46`, `mc = 53.6%`).
   - Boundary and demo checks verified via `test_criterion_8a_year_boundaries_past_current_partial_and_post_plan` and `test_criterion_8b_seeded_demo_database_unchanged` (PASSED).

9. **PASS** — Document, stylesheet, and inline script contract in `GET /` matches every required ID, order, preset, CSS rule, and Chart.js hook.
   - Verified on live server `GET /`: `#ret-life-events-card` with `<details id="ret-life-events-details">` placed after `#retirement-form` and before `#retirement-line-chart`; all 6 `data-preset` buttons and all `#ret-le-*` form controls present; `tabular-nums`, `@media (max-width: 639px)`, `min-height: 44px`, `formatWholeMoney`/`formatCompactMoney`, `retMarkers`, `'Life event inflows'`, and `'529 withdrawals'` present. Also verified via `test_criterion_9_document_stylesheet_and_script_contract` (PASSED).

10. **PASS** — Desktop (`1440×900`) Life Events expand/collapse, preset quick-fills (`College`, `Home Sale`, `Pension`), formatting, and immediate refresh of KPIs, charts, and year-by-year table all work cleanly.
    - Verified collapse/expand on `#ret-life-events-details`.
    - Verified preset defaults on `College` (`outflow`, `$40,000/yr`, `2030–2033`, today's $, `529 first`), `Home Sale` (`inflow`, `$400,000`, one-time `2031`, today's $, `capital_gains`), and `Pension` (`inflow`, `$24,000/yr`, `2041–2074`, `Fixed nominal`, `ordinary_income`).
    - Verified headline `Chance of success` updated on each save (`54% -> 45% -> 60% -> 69%`), saved rows formatted with ASCII `-` before `$` (`-$40,000/yr`, `+$400,000`, `+$24,000/yr`) and `font-variant-numeric: tabular-nums`, Lifetime Income & Taxes chart added `'Life event inflows'`, and Year-by-year detail table listed `College`, `Home Sale`, and `Pension` in Notes (`38` rows matched).
    - Screenshots:
      - ![Desktop Life Events card](016-life-events-in-retirement-plan.verification/c10-desktop-life-events-card.png)
      - ![Desktop Lifetime Income & Taxes chart](016-life-events-in-retirement-plan.verification/c10-desktop-income-tax-chart.png)

11. **PASS** — Projection chart renders dashed vertical markers in distinct inflow (`#ffd60a`) / outflow (`#ff9f0a`) colors with non-overlapping labels and updates accurately on `"Show nominal dollars"`.
    - Real dollars markers: `College -$40.0K/yr (4y)` (`#ff9f0a`), `Home Sale +$320.0K` (`#ffd60a`), `Pension +$16.1K/yr (34y)` (`#ffd60a`); `#ret-chart-note` includes `"Life event markers show after-tax inflows (+) and outflows (-)."`.
    - Nominal dollars markers: `College -$43.1K/yr (4y)`, `Home Sale +$353.2K`, `Pension +$22.7K/yr (34y)`.
    - Screenshots:
      - ![Projection markers in real dollars](016-life-events-in-retirement-plan.verification/c11-projection-markers-real.png)
      - ![Projection markers in nominal dollars](016-life-events-in-retirement-plan.verification/c11-projection-markers-nominal.png)

12. **PASS** — Enable/Disable toggle dims row, removes/restores chart marker and KPIs immediately without deleting; Delete opens inline confirmation bar and removes event on confirm.
    - Unchecking `Home Sale` applied `.is-disabled`, updated header badge to `2 active · 1 disabled`, removed the `Home Sale` chart marker, and dropped `Chance of success` from `69%` to `54%`.
    - Re-checking restored `.is-disabled == false`, `3 active`, the `Home Sale` marker, and `69%`.
    - Clicking `Delete` opened `#ret-le-confirm-bar` inline (no `window.confirm`) and confirming removed `Home Sale` from the list and database.
    - Screenshots:
      - ![Home Sale disabled](016-life-events-in-retirement-plan.verification/c12-home-sale-disabled.png)
      - ![Inline delete confirmation bar](016-life-events-in-retirement-plan.verification/c12-delete-confirm-bar.png)

13. **PASS** — Adding `"Demo 529"` (`$80,000`) displays the 529 pool in both Retirement Accounts and Life Events header, renders `'529 withdrawals'` bars and table notes for College years, and unchecking `"Draw from 529 accounts first"` removes the bar and lowers ending retirement balance.
    - With `$80,000` 529 pool and 4-year `College` (`$30,000/yr`, `use_529_first: true`): Retirement Accounts card and `#ret-le-529-badge` both showed `$80,000`; Lifetime Income & Taxes chart displayed `'529 withdrawals'` indigo bars in `2030–2032` before falling back to Taxable in `2033`; Year-by-year detail table showed `College -$32.3K (529: $32.3K)`, `-$33.1K (529: $33.1K)`, `-$33.9K (529: $33.9K)`, and `-$34.8K (529: $2.5K)`.
    - Unchecking `"Draw from 529 accounts first"` removed `'529 withdrawals'` from the chart and lowered projected ending balance from `$4,428,105.80` to `$3,085,575.02`.
    - Screenshots:
      - ![Retirement Accounts card with 529 pool](016-life-events-in-retirement-plan.verification/c13-529-accounts-card.png)
      - ![Life Events card with 529 pool pill](016-life-events-in-retirement-plan.verification/c13-529-life-events-card.png)
      - ![Income & Taxes chart with 529 withdrawals](016-life-events-in-retirement-plan.verification/c13-529-income-chart.png)
      - ![Income & Taxes chart after unchecking 529-first](016-life-events-in-retirement-plan.verification/c13-529-unchecked-income-chart.png)

14. **PASS** — Mobile (`390×844`) Life Events card, wrapped presets, add/edit form, and stacked rows fit with zero horizontal overflow, `>= 44px` tap targets, and `tabular-nums` money amounts.
    - Both list view (`14` visible interactive controls) and open editor view (`24` visible interactive controls) measured `scrollWidth == 390 <= innerWidth == 390` (`0px` overflow), `0` controls under `44px` height, and `font-variant-numeric: tabular-nums` on all `.ret-le-amount` values. Zero browser console or page errors.
    - Screenshots:
      - ![Mobile 390px Life Events list](016-life-events-in-retirement-plan.verification/c14-mobile-390-list.png)
      - ![Mobile 390px Add Life Event editor](016-life-events-in-retirement-plan.verification/c14-mobile-390-editor.png)

## Non-blocking Observation

- When two life-event saves are triggered programmatically back-to-back within ~2 seconds while the prior save's background `GET /api/retirement/stress-tests` Monte Carlo computation is still running on single-worker SQLite, `backend/auth.py` (`get_session_user`) can hit `sqlite3.OperationalError: database is locked` (`500`). Waiting for the prior refresh's background requests to finish avoids this completely; no issues occur during normal interactive use.
