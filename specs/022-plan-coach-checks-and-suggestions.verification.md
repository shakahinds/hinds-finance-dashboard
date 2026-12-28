# Verification Report — 022: Plan coach: automatic checks and suggestions

- **Issue:** #22
- **PR:** #76
- **Branch:** `feat/022-plan-coach-checks-and-suggestions`
- **Commit verified:** `bfd95d0`
- **Verifier model:** Gemini 4 Neon (Medium)
- **Date:** 2026-12-28
- **Environment:** macOS arm64, Python 3.9.6, Uvicorn on `http://127.0.0.1:8122` with fresh seeded demo DB (`scripts/seed_demo_db.py`, login `shaka` / `demo`), Playwright Chromium (`1440×900` desktop and `393×852` mobile).
- **Test suite:** `.venv/bin/python -m pytest -q` → **596 passed** (including all 16 acceptance tests in `tests/acceptance/test_022_plan_coach_checks_and_suggestions.py` and 2 reviewer tests in `tests/test_plan_coach_review.py`).

## Summary

- **PASS:** 17
- **FAIL:** 0
- **Not checked:** 0

## Acceptance Criteria Verdicts

1. **PASS** — Authentication, input validation, and 404 handling on `/api/plan-coach` endpoints.
   - Live server (`127.0.0.1:8122`): unauthenticated `GET /api/plan-coach`, `PUT /api/plan-coach/rules/cash_drag`, and `DELETE /api/plan-coach/rules/cash_drag` all returned `401`.
   - Authenticated invalid requests (`GET /api/plan-coach?as_of=2026-02-30`, `?as_of=bad-date`, `PUT .../cash_drag` with `action: "invalid"`, `PUT .../BAD_KEY`, `PUT .../bad%20key`) all returned `422`.
   - `DELETE /api/plan-coach/rules/nonexistent_rule` returned `404`. Verified also by `test_ac01_auth_validation_and_not_found`.
2. **PASS** — Empty database baseline returns all 8 rule families as passing with `has_data: false`.
   - Verified via `test_ac02_empty_database_baseline`: `GET /api/plan-coach` returns `200`, `active: []`, `dismissed: []`, `passing_count: 8` with all 8 rule families having `state: "passing"` and `has_data: false`, and `as_of` matching today's ISO date.
3. **PASS** — Unused 401(k) / IRA contribution room rule (`retirement_contrib_room`) respects 2026 IRS age caps and thresholds.
   - Live demo DB (`GET /api/plan-coach?as_of=2026-12-28`): triggers `retirement_contrib_room:alex` (`opportunity`, `impact_usd: 8500.0`, age 50, `$24,000/yr` vs `$32,500` 2026 401(k) limit, jump `retirement` / `ret-people`) and marks `retirement_contrib_room:sam` as passing (`has_data: true`).
   - Full age bands (`<50`, `50–59`/`64+`, `60–63`), IRA caps, `$500` threshold, and retired-person exclusion verified by `test_ac03_retirement_contribution_room_401k_ira_and_age_caps`.
4. **PASS** — Roth conversion window rule (`roth_conversion_window`) detects pre-RMD windows and clears when conversions are enabled.
   - Live demo DB (`GET /api/plan-coach?as_of=2026-12-28`): triggers `roth_conversion_window` (`opportunity`, `impact_usd: 42200.0`, `$675,200` pre-tax, 16-year window ages 59–75 before RMD age 75, jump `retirement` / `ret-conv-strategy`).
   - `fill_bracket`, `fixed > 0`, `<$100k`, and `<2 years` passing boundaries verified by `test_ac04_roth_conversion_window`.
5. **PASS** — Asset location rule (`asset_location`) evaluates latest holdings in USD, flags tax-inefficient holdings in taxable accounts, and excludes munis/index funds.
   - Live seeded demo DB: importing `BND` (`$36,000`) into `Joint Brokerage` triggered `asset_location` (`opportunity`, jump `investments` / `account_id: 5`).
   - Multi-currency FX conversion, latest `as_of_date` deduplication, municipal bond/index exclusions, and `$0` tax-advantaged space verified by `test_ac05_asset_location_trigger_dedup_fx_and_exclusions` and `test_ac05_asset_location_munis_index_and_zero_tax_adv_do_not_trigger`.
6. **PASS** — Single-stock concentration rule (`single_stock_concentration`) enforces strict `> 15.0%` threshold and excludes broad ETFs/funds.
   - Live seeded demo DB: importing `NVDA` (`$450,000`) into `Joint Brokerage` triggered `single_stock_concentration:nvda` (`action`, `32.5%` of invested portfolio, jump `investments` / `account_id: 5`).
   - Cross-account aggregation, exact `15.0%` boundary, FX conversion, and 100% ETF exclusion verified by `test_ac06_single_stock_concentration_aggregation_boundary_and_etf_exclusion` and `test_ac06_etfs_at_100_pct_pass_with_has_data_true`.
7. **PASS** — Cash drag rule (`cash_drag`) handles baseline tiers (`opportunity` vs `info`), no-baseline fallback, and passing thresholds.
   - Live default demo DB: `cash_drag` appears in `passing` (`has_data: true`, `$18,000` cash / `1.4%` vs `$20,929` 6-month target).
   - Both baseline tiers (`>= $25k` or `>= 20%` → `opportunity`; `$10k–$24,999` and `< 20%` → `info`), no-baseline fallback, `cash_equivalent` brokerage holdings, exclusions, and FX verified by `test_ac07_cash_drag_baseline_tiers_no_baseline_and_passing`.
8. **PASS** — Consecutive over-budget streak rule (`budget_overrun`) detects `>= 3` consecutive complete months ending at `anchor_month`.
   - Live seeded demo DB: seeding 3 consecutive over-budget months (`2026-09` to `2026-11`) in `Dining` triggered `budget_overrun:dining` (`action`, jump `budget` / `month: "2026-11"`).
   - Current-month exclusion, broken streaks, missing budget month, exact tie, and 2-month non-trigger verified by `test_ac08_budget_overrun_streak_and_edge_cases`.
9. **PASS** — Emergency fund runway rule (`emergency_fund_low`) triggers strictly below `target_3m` and passes at or above `target_3m`.
   - Live default demo DB: `emergency_fund_low` passes (`has_data: true`, `~5.2 months` runway). Setting `monthly_spending_override: 25000` triggered `emergency_fund_low` (`action`, `0.7 mo`, jump `networth` / `nw-emergency-fund-card`).
   - Auto baseline, override, exclusions, and FX verified by `test_ac09_emergency_fund_low_auto_and_override_with_fx_and_exclusions`.
10. **PASS** — High-APR debt rule (`high_apr_debt`) triggers strictly above `7.0%` APR and handles `has_data` states.
    - Live default demo DB: `high_apr_debt` appears in `passing` with `has_data: false` (`Needs data`). Setting `apr_pct: 19.99` on `Demo Credit Card` (`id: 2`) triggered `high_apr_debt:2` (`action`, jump `networth` / `nw-debt-paydown-card` / `account_id: 2`).
    - Exact `7.0%` boundary, zero balance, negative snapshot sign, FX, and zero-debt passing verified by `test_ac10_high_apr_debt_triggers_boundaries_and_passing` and `test_ac10_zero_active_debt_passes_with_has_data_true`.
11. **PASS** — Dismiss, 90-day snooze (read-only expiry comparison), and restore persistence via `plan_coach_rule_states`.
    - Live server (`127.0.0.1:8122`): `PUT .../roth_conversion_window` with `{"action": "dismiss"}` persisted `status: "dismissed"`, `snoozed_until: null`; `{"action": "snooze", "as_of": "2026-12-28"}` returned `snoozed_until: "2027-03-28"`; `GET ?as_of=2027-03-27` kept it in `dismissed` (`state: "snoozed"`), `GET ?as_of=2027-03-28` returned it in `active`, and a subsequent `GET ?as_of=2027-03-27` still saw it snoozed (confirming `GET` does not delete rows); `DELETE` returned `200` and restored it immediately.
    - Also verified by `test_ac11_dismiss_snooze_readonly_expiry_and_restore`.
12. **PASS** — Deterministic sorting `(severity_rank, -impact_usd, rule_key)` and exact `summary` counts.
    - Live seeded demo DB (`7` active alerts): sorted with all 4 `action` alerts before all 3 `opportunity` alerts, descending by `impact_usd` within each severity, and exact summary counts (`4 Action, 3 Opportunity, 0 Info, 2 Passing`).
    - Full 3-severity tie-breaking and count checks verified by `test_ac12_deterministic_sorting_and_summary_counts`.
13. **PASS** — Frontend HTML, CSS, and JS contract via `GET /`.
    - Live `GET http://127.0.0.1:8122/` returned `200`: `#home-coach` sits below `#home-grid` (preserving `#home-checkin` and `#home-error`); `#tab-retirement` contains `#ret-coach-card`, `#ret-coach-active`, `#ret-coach-filters`, and `<details id="ret-coach-secondary">` with `#ret-coach-dismissed` and `#ret-coach-passing`; desktop `<nav class="tabs">` has exactly 8 `.tab-btn` elements and `#mobile-more-sheet` has exactly 4 `.mobile-sheet-item` buttons; zero external asset URLs; `.coach-badge-*` classes and `font-variant-numeric: tabular-nums` defined; all 7 required Plan Coach JS functions present using canonical money helpers.
    - Also verified by `test_ac13_frontend_html_css_and_js_contract`.
14. **PASS** — Desktop (`1440×900`) Home `#home-coach` Top-3 Alerts card, overflow link, and Retirement navigation.
    - On default demo data, `#home-coach` renders below `#home-grid` showing both `Opportunity` alerts (`Roth conversion window` and `Alex has $8,500 unused 401(k) room`) with badges, exact dollar numbers, 1-click jump, `Snooze 90d`, and `Dismiss`; clicking `View all checks →` switches to Retirement and scrolls `#ret-coach-card` into view.
    - With 7 active alerts seeded across all 4 domains, `#home-coach` displays exactly 3 `Action` alerts plus `+ 4 more alerts — View all in Retirement →`.
    - Screenshots: [01-home-coach-default-desktop.png](022-plan-coach-checks-and-suggestions.verification/01-home-coach-default-desktop.png), [06-home-coach-top3-overflow-desktop.png](022-plan-coach-checks-and-suggestions.verification/06-home-coach-top3-overflow-desktop.png).
15. **PASS** — Desktop (`1440×900`) Retirement `#ret-coach-card` active list, domain filters, dismiss/snooze SQLite persistence across reload, collapsible secondary section, and restore.
    - All active alerts render untruncated with severity summary counts and working filter pills (`All`, `Retirement & Tax`, `Investments`, `Cash Flow & Budget`, `Debt`).
    - Dismissing one alert and snoozing the second removed both from `#ret-coach-active`, persisted across full page reload (updating `#home-coach` to `All active Plan Coach checks are clear`), appeared under expanded `<details id="ret-coach-secondary">` with `Dismissed` / `Snoozed until Mar 28, 2027` badges and `Restore` buttons alongside `Passing` (`Emergency fund`, `Cash drag`) and `Needs data` checks; clicking `Restore` returned both immediately to `#ret-coach-active`.
    - Screenshots: [02-retirement-coach-default-desktop.png](022-plan-coach-checks-and-suggestions.verification/02-retirement-coach-default-desktop.png), [03-retirement-dismissed-passing-desktop.png](022-plan-coach-checks-and-suggestions.verification/03-retirement-dismissed-passing-desktop.png), [07-retirement-coach-all-domains-desktop.png](022-plan-coach-checks-and-suggestions.verification/07-retirement-coach-all-domains-desktop.png).
16. **PASS** — 1-click jumps across all four domains on seeded demo data.
    - `roth_conversion_window` and `retirement_contrib_room:alex` switch to Retirement and scroll to `#ret-conv-strategy` / `#ret-people`.
    - `asset_location` switches to Investments, highlights `Joint Brokerage`, and loads `BND` and `NVDA` in `#holdings-table-wrap`.
    - `budget_overrun:dining` switches to Budget with `#budget-month` set to `2026-11`.
    - `emergency_fund_low` and `high_apr_debt:2` switch to Net Worth and scroll to `#nw-emergency-fund-card` / `#nw-debt-paydown-card`.
    - Screenshots: [08-jump-investments-holdings-desktop.png](022-plan-coach-checks-and-suggestions.verification/08-jump-investments-holdings-desktop.png), [09-jump-budget-overrun-desktop.png](022-plan-coach-checks-and-suggestions.verification/09-jump-budget-overrun-desktop.png), [10-jump-networth-debt-desktop.png](022-plan-coach-checks-and-suggestions.verification/10-jump-networth-debt-desktop.png).
17. **PASS** — Mobile (`393×852`) responsiveness, intact mobile navigation, and `@media print` preservation on Data & Settings.
    - Zero horizontal overflow on Home (`scrollWidth: 393 <= innerWidth: 393`) and Retirement with `Dismissed & Passing checks` expanded (`scrollWidth: 393 <= innerWidth: 393`); mobile navigation retains 5 bottom nav buttons and 4 More-sheet items.
    - Emulating `@media print` on `#tab-backup` keeps only `#plan-report-card` visible (`display: block`) while hiding `.dash-header`, `#mobile-bottom-nav`, and all 13 sibling `#tab-backup > .card` elements (`display: none`).
    - Screenshots: [04-home-coach-mobile.png](022-plan-coach-checks-and-suggestions.verification/04-home-coach-mobile.png), [05-retirement-coach-mobile.png](022-plan-coach-checks-and-suggestions.verification/05-retirement-coach-mobile.png).

## Notes

- Non-blocking pre-existing observation: immediately clicking Dismiss/Snooze on Retirement while the pre-existing `GET /api/retirement/stress-tests` Monte Carlo request is still executing can trigger SQLite lock contention in `backend/auth.py` (`get_session_user` updating `sessions.last_seen_at`). Once Retirement's initial load settles, all Plan Coach mutations and reloads succeed reliably with `200 OK`.
