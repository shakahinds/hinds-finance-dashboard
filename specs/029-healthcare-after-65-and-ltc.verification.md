# 029: Healthcare after 65 and long-term care — Verification Report

- **Issue:** #29
- **PR:** https://github.com/shakahinds/hinds-finance-dashboard/pull/79
- **Branch:** `feat/029-healthcare-after-65-and-ltc`
- **Commit verified:** `92d7354` (`Add Stage 5 reviewer regression tests for healthcare smile and 1-year LTC (#29)`)
- **Verifier model:** Gemini 4 Neon (Medium)
- **Date:** 2026-12-28 (`Y = 2026` UTC)
- **Environment:** Isolated worktree (`/Users/shakahinds/bot-repos/hinds-finance-dashboard-029-healthcare-after-65-and-ltc`), seeded demo DB via `scripts/seed_demo_db.py` (`shaka` / `demo`), FastAPI/Uvicorn on `http://127.0.0.1:8129`, Chromium headless Playwright (`1280×800` desktop and `390×844` mobile).
- **Test suite:** `.venv/bin/python -m pytest -q` → **639 passed** in 70.82s.

## Summary

- **PASS:** 14 / 14
- **FAIL:** 0 / 14
- **Not checked:** 0 / 14

## Acceptance criteria verdicts

1. **PASS** — Auth, defaults, custom persistence, and validation (`400`) all match the spec.
   - Unauthenticated `GET /api/retirement` and `GET /api/retirement/stress-tests` both returned `401` on `http://127.0.0.1:8129` and isolated `TestClient`.
   - Omitting `medicare_monthly`, `ltc_enabled`, `ltc_annual_cost`, and `ltc_duration_years` on `POST /api/retirement` returned and persisted `medicare_monthly == 0.0`, `ltc_enabled == false`, `ltc_annual_cost == 85000.0`, `ltc_duration_years == 2`, all four new row fields (`healthcare_pre_medicare`, `healthcare_medicare`, `healthcare_ltc`, `healthcare_real`) as `0.0` on row `0`, and all four `summary.lifetime_*_real` fields as `0.0`.
   - Saving `medicare_monthly: 500`, `ltc_enabled: true`, `ltc_annual_cost: 90000`, `ltc_duration_years: 3` returned those exact values from `GET /api/retirement` and `GET /api/report/plan`.
   - Invalid values (`medicare_monthly: -1`, `ltc_annual_cost: -100`, `ltc_duration_years: 0`, `ltc_duration_years: 11`) each returned `400`.
2. **PASS** — Per-person pre-Medicare (`< 65`) vs. post-65 Medicare (`>= 65`), healthcare inflation compounding, and deceased-spouse cutoff match exact spec values.
   - Verified on isolated 2-person `$1,000,000` taxable household (`healthcare_inflation_pct: 10.0`): row `1` (`phase == "accumulation"`) had `healthcare == 0.0`; row `2` had `healthcare_pre_medicare == 23760.0`, `healthcare_medicare == 0.0`; row `3` had `healthcare_pre_medicare == 11616.0`, `healthcare_medicare == 7260.0`, `healthcare == 18876.0`; row `5` had `healthcare_medicare == 15812.28`; row `6` (Shaka past `life_expectancy: 67`) had `healthcare_medicare == 7730.45`.
   - Re-saving with `medicare_monthly: 0` for both yielded `healthcare_medicare == 0.0` and `healthcare == 0.0` on rows `5`–`8`.
3. **PASS** — Independent per-spouse final-`N`-years LTC window, flags, real lifetime summary, and simultaneous-spouse LTC match exact spec values.
   - With `ltc_enabled: false`: every row had `healthcare_ltc == 0.0`, `summary.lifetime_ltc_real == 0.0`, and no `LTC:` flags.
   - With `ltc_enabled: true`, `ltc_annual_cost: 85000.0`, `ltc_duration_years: 2`: rows `1`–`3` had `healthcare_ltc == 0.0`; row `4` (`13891.5` / `98398.13` / `112289.63`, `"LTC: Alex"`), row `5` (`14586.08` / `103318.03` / `117904.11`, `"LTC: Alex"`), row `6` (`7657.69` / `108483.93` / `116141.62`, `"LTC: Sam"`), row `7` (`8040.57` / `113908.13` / `121948.7`, `"LTC: Sam"`).
   - Summary totals matched: `lifetime_medicare_real == 82005.84`, `lifetime_ltc_real == 424108.22`, `lifetime_healthcare_real == 506114.06`.
   - Simultaneous spouses (`birth_year: Y - 90`, `life_expectancy: 95`) produced row `4` `healthcare_ltc == 196796.25` and flag `"LTC: Alex, Sam"`.
4. **PASS** — Guardrails cut only `living_spending`, healthcare is never double-counted in `need`/`total_outflow`, and start-of-year real deflation matches exact spec values.
   - Verified row `1` (`living_spending: 24000.0`, `healthcare: 6000.0`, `healthcare_real: 6000.0`, `need: 30000.0`, `taxes: 3333.33`, `capital_gains_tax: 3333.33`, `total_outflow: 33333.33`), row `2` (`living_spending: 18900.0`, `healthcare_medicare: 6300.0`, `healthcare_ltc: 89250.0`, `healthcare: 95550.0`, `healthcare_real: 91000.0`, `need: 114450.0`, `taxes: 12716.67`, `total_outflow: 127166.67`), row `3` (`living_spending: 19845.0`, `healthcare_medicare: 6615.0`, `healthcare_ltc: 93712.5`, `healthcare: 100327.5`, `healthcare_real: 91000.0`, `need: 120172.5`, `total_outflow: 133525.0`), and summary (`lifetime_medicare_real: 18000.0`, `lifetime_ltc_real: 170000.0`, `lifetime_healthcare_real: 188000.0`).
5. **PASS** — Unconfigured spending (`retirement_spending_monthly: null`) and zero-drawdown-years plans return zero healthcare and `200` on stress tests without error.
   - With `retirement_spending_monthly: null`: all healthcare row fields and `summary.lifetime_healthcare_real` were `0.0`, and `GET /api/retirement/stress-tests` returned `drawdown_configured: false`, `scenarios: []`, `ltc_in_base_plan: true`, `ltc_scenario: null`.
   - With zero drawdown years (`birth_year: Y - 60`, `retirement_age: 65`, `life_expectancy: 65`): all rows had `healthcare == 0.0` and `GET /api/retirement/stress-tests` returned `200`.
6. **PASS** — `GET /api/retirement/stress-tests` preserves the 5 existing scenarios, evaluates `ltc_scenario`, falls back to `$85,000/yr` when `ltc_annual_cost == 0`, and stays deterministic when LTC is already in Base Plan.
   - Verified 5 scenarios in exact order `["year1_crash", "lost_decade", "high_inflation", "ss_cut", "longevity_shock"]`.
   - `ltc_scenario` had `id: "ltc_shock"`, `name: "Long-Term Care Shock"`, `status: "shortfall"`, `depletion_year: 2031` (`Y + 5`), `depletion_ages: {"Shaka": 65}`, `ending_balance_real: 0.0`, `ending_balance_delta_real: -134000.0`, `mc_success_pct: 0.0`, `mc_success_delta_pct: -100.0`.
   - With `ltc_annual_cost: 0.0`: `ltc_annual_cost_tested == 85000.0` and `ending_balance_delta_real == -134000.0`.
   - With `$300,000` balance, `ltc_enabled: true`, `return_volatility_pct: 12.0`, `annual_return_pct: 6.0`: repeated calls returned identical JSON with `ltc_in_base_plan: true`, `base.mc_success_pct == 98.0` matching `GET /api/retirement["monte_carlo"]["success_pct"]`, and `0.0` balance/MC deltas.
7. **PASS** — Seeded demo database (`scripts/seed_demo_db.py`) baseline and `$500/mo` Medicare update match exact `Y = 2026` expectations.
   - Live server (`http://127.0.0.1:8129`): both Alex and Sam had `medicare_monthly == 0.0`; `ltc_enabled == false`, `ltc_annual_cost == 85000.0`, `ltc_duration_years == 2`; `summary.lifetime_pre_medicare_real == 187379.47`, `summary.lifetime_medicare_real == 0.0`, `summary.lifetime_ltc_real == 0.0`, `summary.lifetime_healthcare_real == 187379.47`.
   - `GET /api/retirement/stress-tests` returned 5 scenarios plus `ltc_scenario` (`id: "ltc_shock"`, `ltc_in_base_plan: false`, `ending_balance_delta_real: -778040.53`, MC `53.6% -> 39.3%`).
   - Re-saving demo plan with `medicare_monthly: 500.0` for Alex and Sam produced `healthcare_medicare > 0` on every drawdown row with a living spouse `>= 65`, `summary.lifetime_medicare_real == 794444.25`, and `summary.lifetime_healthcare_real == 981823.71`.
8. **PASS** — `GET /` HTML, `<style>`, and `<script>` contain all required Retirement tab elements, defaults, mobile wrappers, and ASCII money formatting.
   - Verified `.ret-kpi-row`, `#ret-lifetime-healthcare`, `#ret-lifetime-healthcare-sub`, `medicare_monthly` in `PERSON_FIELDS` (default `500` for unconfigured cards), `#ret-ltc-enabled`, `#ret-ltc-annual-cost` (`value="85000"`), `#ret-ltc-duration-years` (`value="2"`), `<th>Living spending</th>` and `<th>Healthcare</th>` (replacing `Health ins. (in spending)`), `#ret-stress-ltc-card`, `.chart-scroll-wrap` / `.chart-scroll-inner`, and absence of Unicode minus `−$`.
9. **PASS** — Initial Retirement tab on seeded demo data (`1280×800`) displays 4-column KPI row, person Medicare inputs, warning banner with quick-apply button, and Household LTC controls.
   - `#ret-lifetime-healthcare` showed `$187.4K` (`Pre-65 $187.4K`, `font-variant-numeric: tabular-nums`) in a 4-column grid; Alex and Sam cards displayed `Post-65 Medicare ($/mo)` (`0`) beside `Health insurance $/mo until 65` (`900`); `#ret-warnings` showed the non-blocking Medicare notice with `Apply $500/mo Medicare baseline`; Household form showed `Healthcare inflation (%/yr)` (`5`), `Include Long-Term Care` unchecked, `85000`, and `2`.
   - Screenshots: [09a-demo-kpi-warnings-desktop.png](029-healthcare-after-65-and-ltc.verification/09a-demo-kpi-warnings-desktop.png), [09b-demo-people-ltc-form-desktop.png](029-healthcare-after-65-and-ltc.verification/09b-demo-people-ltc-form-desktop.png).
10. **PASS** — Clicking `Apply $500/mo Medicare baseline` and `Save & Project` clears the warning, updates KPI to `$981.8K`, plots coral Healthcare line with exact 2051 tooltip, and shows Living spending & Healthcare columns in Year-by-year detail.
    - Warning cleared; `#ret-lifetime-healthcare` updated to `$981.8K` (`Pre-65 $187.4K · Medicare $794.4K`).
    - Hovering year `2051` on `#retirement-income-tax-chart` displayed `Healthcare: $21,397` with indented `Medicare (65+): $21,397`.
    - `Year-by-year detail` showed `Living spending` (`$195.3K` in 2051) and `Healthcare` (`$38.7K`, tooltip `$38,701 (Medicare: $38,701)`).
    - Screenshots: [10a-medicare-chart-tooltip-2051.png](029-healthcare-after-65-and-ltc.verification/10a-medicare-chart-tooltip-2051.png), [10b-medicare-year-table.png](029-healthcare-after-65-and-ltc.verification/10b-medicare-year-table.png).
11. **PASS** — Enabling `Include Long-Term Care` (`$85,000` / `2` yrs) and saving updates KPI to `$1.99M`, plots late-life spikes in 2070–2071 & 2073–2074, shows LTC schedule rows/notes, and marks `#ret-stress-ltc-card` as `Already included in Base Plan`.
    - `#ret-lifetime-healthcare` updated to `$1.99M` (`Pre-65 $187.4K · Medicare $794.4K · LTC $1.01M`).
    - Hovering `2071` on `#retirement-income-tax-chart` displayed `Healthcare: $280,060` with `Medicare (65+): $34,647` and `Long-term care: $245,413`, with distinct late-life spikes in `2070`–`2071` and `2073`–`2074`.
    - `Year-by-year detail` rows `2070` (`$790.5K`, `LTC: Alex`), `2071` (`$830.0K`, `LTC: Alex`), `2073` (`$858.5K`, `LTC: Sam`), and `2074` (`$901.4K`, `LTC: Sam`) rendered elevated Healthcare cells and LTC notes.
    - `#ret-stress-ltc-card` showed `Already included in Base Plan` badge with `—` and `0.0 pp` delta.
    - Screenshots: [11a-ltc-chart-tooltip-2071.png](029-healthcare-after-65-and-ltc.verification/11a-ltc-chart-tooltip-2071.png), [11b-ltc-year-table-2070-2074.png](029-healthcare-after-65-and-ltc.verification/11b-ltc-year-table-2070-2074.png), [11c-ltc-stress-already-included.png](029-healthcare-after-65-and-ltc.verification/11c-ltc-stress-already-included.png).
12. **PASS** — With `Include Long-Term Care` unchecked, `#ret-stress-ltc-card` displays the LTC Stress Test metrics with ASCII `-$` delta and `tabular-nums`, toggles chart overlay cleanly, and yields selection back to table rows.
    - Card rendered below the 5-scenario table and above `#retirement-stress-chart` showing `Long-Term Care Shock`, `$85,000/yr per person for the final 2 years`, `Shortfall 2074 / Sam 95`, `$0`, `39.3%`, and `-$778,041` / `-14.3 pp` (`tabular-nums`, ASCII `-` before `$`).
    - Clicking `#ret-stress-ltc-card` set its `aria-selected="true"`, set all 5 scenario rows to `aria-selected="false"`, and updated `#ret-stress-chart-title` to `Balance trajectory (today's $): Base Plan vs. Long-Term Care Shock`.
    - Clicking `Year-1 Retirement Crash` reset `#ret-stress-ltc-card` to `aria-selected="false"` and restored `Balance trajectory (today's $): Base Plan vs. Year-1 Retirement Crash`.
    - Screenshots: [12a-stress-ltc-card-selected.png](029-healthcare-after-65-and-ltc.verification/12a-stress-ltc-card-selected.png), [12b-stress-year1-crash-restored.png](029-healthcare-after-65-and-ltc.verification/12b-stress-year1-crash-restored.png).
13. **PASS** — Fresh server with no database (`FINANCE_PIN_SHAKA=demo`, no saved retirement plan) pre-fills `500` Medicare for `Shaka` and `Candy`, shows `—` for Lifetime healthcare, and hides `#ret-stress-ltc-card`.
    - Verified `Shaka` and `Candy` inputs pre-filled with `500`, `Include Long-Term Care` unchecked (`85000` / `2`), `#ret-lifetime-healthcare` equal to `—` (no `NaN`/`null`/`undefined`), `#ret-stress-empty` visible (`Save a retirement plan above to run stress tests.`), and `#ret-stress-ltc-card` hidden.
    - Screenshots: [13a-empty-no-db-kpi-form.png](029-healthcare-after-65-and-ltc.verification/13a-empty-no-db-kpi-form.png), [13b-empty-no-db-stress.png](029-healthcare-after-65-and-ltc.verification/13b-empty-no-db-stress.png).
14. **PASS** — Mobile viewport (`390×844`) stacks all 4 KPIs in a single column without horizontal page overflow, meets `>= 44px` touch-target and `16px` font rules, and supports tapping `#ret-stress-ltc-card` with contained chart scrolling.
    - Measured `scrollWidth == 390 <= clientWidth == 390`; 4 KPI boxes stacked at `x=14` (`w=361`); Medicare inputs (`44px`, `16px`), LTC cost/duration inputs (`44px`, `16px`), LTC toggle label (`44px`), and quick-apply button (`44px`) all met `#8` rules; all 4 `.chart-scroll-wrap` containers had `overflow-x: auto` (`scrollWidth: 620`, `clientWidth: 329`); tapping `#ret-stress-ltc-card` set `aria-selected="true"` and updated `#ret-stress-chart-title` to `Balance trajectory (today's $): Base Plan vs. Long-Term Care Shock`.
    - Screenshots: [14a-mobile-kpi-warnings.png](029-healthcare-after-65-and-ltc.verification/14a-mobile-kpi-warnings.png), [14b-mobile-inputs-ltc.png](029-healthcare-after-65-and-ltc.verification/14b-mobile-inputs-ltc.png), [14c-mobile-stress-ltc-card.png](029-healthcare-after-65-and-ltc.verification/14c-mobile-stress-ltc-card.png).
