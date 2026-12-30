# Verification Report — Spec 004: Optional bond-tent setting for the projection

- **Issue:** #4 (`shakahinds/hinds-finance-dashboard#4`)
- **PR:** #83 (`shakahinds/hinds-finance-dashboard#83`)
- **Branch:** `feat/004-optional-bond-tent-setting-for-t`
- **Commit verified:** `1749b12`
- **Verifier:** Antigravity Stage 6 Verifier (`pipeline-verifier`)
- **Date:** 2026-12-30
- **Environment:** Fresh demo database (`scripts/seed_demo_db.py`, login `shaka` / `demo`) on `http://127.0.0.1:8104` (isolated scratch DB; never touched live `data/finance.db` or `:8010`). Headless Google Chrome (`1280 × 800` desktop, `390 × 844` mobile) + `pytest`.

## Summary

- **14 / 14 PASS**, **0 FAIL**, **0 Not checked**
- Spec 004 acceptance tests (`tests/acceptance/test_004_optional_bond_tent_setting_for_t.py`): **28 passed in 46.61s**
- Solver edge-case tests (`tests/test_retirement_solver_edge_cases.py`): **5 passed in 0.65s**
- Live browser verification on `127.0.0.1:8104`: all UI criteria (11–14) verified with 9 screenshots in `specs/004-optional-bond-tent-setting-for-t.verification/`

## Criterion-by-criterion verdicts

1. **PASS** — Auth (`401` unauthenticated), default `bond_tent_*` fields (`false`, `treasury_ladder`, `5/10/40.0/4.0/2.0/2.0`, `state_tax_exempt == true`), `bond_tent_comparison == null`, zero bond-tent row fields, `GET /api/report/plan` exposure, `400` validation on out-of-range inputs, and authoritative `state_tax_exempt` normalization across all 5 sleeves.
   - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`).
2. **PASS** — Deterministic `$100,000` taxable Treasury ladder math (`bond_tent_shift_pct`, `expected_return_pct`, `bond_interest_income`, row `1..7` real balances, `ending_balance_delta_real == -11609.91`, and parity when toggled off).
   - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`).
3. **PASS** — Timing and spending edge cases: pure rising-equity glidepath (`years_before: 0`), already-retired household (partial glide-back only), staggered two-person household (`peak_year == Y + 10`), and accumulation-only plan (`retirement_spending_monthly: null` with null MC deltas).
   - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`).
4. **PASS** — State-tax exemption on taxable Treasury vs. CD vs. `custom`, federal ordinary tax + 3.8% NIIT still applied to Treasury interest (`niit_tax == 2280.0`, `$4,800.00` state-tax delta), and zero bond interest / identical totals for a tax-advantaged-only household.
   - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`).
5. **PASS** — Inflation-linked `tips_ladder` math at `2.5%` and `5.5%` inflation (`4.5%` and `7.5%` effective nominal rates) plus `GET /api/retirement/stress-tests` `high_inflation` showing `tips_ladder` (`81.5%`, `$906,772.20`) outperforming `treasury_ladder` (`77.3%`, `$728,454.85`).
   - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`).
6. **PASS** — Deterministic stochastic Monte Carlo comparison on `$1,000,000` Roth plan (`88.9%` → `91.7%`, `+2.8 pp`, `10th-pct` `$0` → `$64,059.71`, `peak_volatility_pct == 9.04`) and honest negative trade-off at `$4,500/mo` (`59.7%` → `58.0%`, `-1.7 pp`).
   - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`).
7. **PASS** — Cross-endpoint parity across `GET /api/retirement/scenarios` (`preset_average`), `GET /api/retirement/stress-tests` (`base`), `GET /api/retirement/solver`, and scenario promotion preserving all 9 `bond_tent_*` Base Plan settings while shifting `peak_year` forward by 1 year.
   - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`) and `tests/test_retirement_solver_edge_cases.py` (5 passed in 0.65s).
8. **PASS** — Backup/restore round-trip preserves all 9 `bond_tent_*` fields; legacy backup lacking all 9 columns restores (`200`) and migrates non-destructively with safe defaults via `_migrate_retirement_bond_tent_columns`.
   - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`).
9. **PASS** — Demo seed defaults (`bond_tent_enabled == false`, `treasury_ladder`, `bond_tent_comparison == null`) and `Y == 2026` reference values for `$9,000/mo` Treasury (`52.2%` vs `53.6%`, `-1.4 pp`, `$2,091.41` state tax saved), `$6,500/mo` Treasury (`91.6%` vs `89.3%`, `+2.3 pp`, `$72,567.41` 10th-pct, `$2,313.04` state tax saved), and `$6,500/mo` TIPS (`92.3%`, `+3.0 pp`, `$93,699.39` 10th-pct, `$2,622.31` state tax saved, `high_inflation` `86.2%` / `$2,206,832.71`).
   - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`).
10. **PASS** — HTML, inline `<style>`, and inline `<script>` contract on `GET /`: all required IDs, defaults, min/max bounds, card placement (`#ret-bond-tent-card` directly after `#ret-compare-card`), `onBondTentSleeveTypeChange`, `renderBondTentComparison` (`tabular-nums`, ASCII `-$`), non-`.flagged` year-table notes, Plan Report row, and zero external URLs.
    - Evidence: `tests/acceptance/test_004_optional_bond_tent_setting_for_t.py` (28 passed on `1749b12`).
11. **PASS** — Retirement tab default-off UI on demo database (`1280 × 800`): `#ret-bond-tent-enabled` unchecked, `#ret-bond-tent-fields-wrap` dimmed (`opacity: 0.65`), `#ret-bond-tent-sleeve-type` set to `Short-term Treasury ladder (state-tax exempt)`, `#ret-bond-tent-state-exempt` checked and disabled, defaults `40 / 5 / 10 / 4 / 2`, `#ret-bond-tent-tips-real-yield-wrap` hidden, `#ret-bond-tent-card` hidden, and `#ret-success == "54%"`.
    - Screenshot: `specs/004-optional-bond-tent-setting-for-t.verification/c11-default-off.png`
12. **PASS** — Enabling `treasury_ladder` at `$6,500/mo` persists across reload (`enabledChecked: true`, `fieldsOpacity: 1`, `spending: "6500"`, `retSuccess: "92%"`), displays `Bond tent +2.3 pp` in `#ret-success-sub`, renders `#ret-bond-tent-card` with exact verdict and table (`91.6%` vs `89.3%`, `$72,567` vs `$0`, `$2,627,722` vs `$2,768,089`, `$3,035,253` vs `$3,345,164`, `$2,313` state tax saved), triangular glidepath chart peaking at `40%` in `2036`, shaded `2031–2046` band with `Bond tent peak (40%)` marker on `#retirement-line-chart`, and `14` teal year-detail rows (`2032–2045`) with `0` `.flagged` rows.
    - Screenshots: `specs/004-optional-bond-tent-setting-for-t.verification/c12-treasury-6500-card.png`, `specs/004-optional-bond-tent-setting-for-t.verification/c12-treasury-6500-projection.png`
13. **PASS** — Switching to `TIPS ladder` auto-hides `#ret-bond-tent-bond-return-wrap`, shows `#ret-bond-tent-tips-real-yield-wrap` (`2`), sets `#ret-bond-tent-bond-vol` to `4`, keeps `#ret-bond-tent-state-exempt` checked/disabled, updates card to `TIPS ladder (inflation-linked: 4.5% nominal at 2.5% inflation, state-tax exempt)` (`92.3%` vs `89.3%`, `+3.0 pp`, `$93,699` 10th-pct, `$2,622` state tax saved), appears in **Data & Settings → Plan Report** (`On — TIPS ladder ... +2.0% real yield above inflation, 4.0% vol, state-tax exempt`), switching back to `treasury_ladder` at `$9,000/mo` shows negative trade-off (`-1.4 pp`, `52.2%` vs `53.6%`, `$2,091` saved), and unchecking hides `#ret-bond-tent-card`, returns `#ret-success` to `54%`, and removes the chart band/marker/caption.
    - Screenshots: `specs/004-optional-bond-tent-setting-for-t.verification/c13-tips-6500-card.png`, `specs/004-optional-bond-tent-setting-for-t.verification/c13-plan-report.png`, `specs/004-optional-bond-tent-setting-for-t.verification/c13-treasury-9000-negative.png`, `specs/004-optional-bond-tent-setting-for-t.verification/c13-bond-tent-off.png`
14. **PASS** — Mobile `390 × 844` viewport with bond tent enabled at `$6,500/mo`: zero page horizontal overflow (`scrollWidth: 390 == clientWidth: 390`), all visible controls meet `>= 44px` hit target (`lblH: 44` for both checkboxes, `elH: 44` for select and all numeric inputs) and `16px` font size on `<select>` and numeric inputs, and both `#ret-bond-tent-card` table wrapper (`overflow-x: auto`) and `#retirement-bond-tent-chart` scroll wrapper (`overflow-x: auto`) stay cleanly contained.
    - Screenshots: `specs/004-optional-bond-tent-setting-for-t.verification/c14-mobile-form-390x844.png`, `specs/004-optional-bond-tent-setting-for-t.verification/c14-mobile-card-390x844.png`
