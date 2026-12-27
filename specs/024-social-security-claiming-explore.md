# 024: Social Security claiming explorer

Issue: #24 · Status: Draft · Planner model: Gemini 4 Neon (High) (Google)

## Goal

The Retirement tab gains a Boldin-style **Social Security Claiming Explorer** that evaluates every claiming-age combination from 62 to 70 across both people (an interactive 9×9 heatmap for couples, or 1×9 strip for a single-person plan) using each person's manual `ssa.gov` benefit estimates for ages 62, 67 (FRA), and 70, SSA-rule intermediate interpolation, 50% spousal top-ups, and survivor benefits. It surfaces Top Recommended Pairs (Best for Chance of Success, Best for Lifetime Income, Best for Survivor Benefit), Lifetime SS Income in today's or nominal dollars, Break-Even Age against claiming at 62, a cumulative SS income comparison chart, Monte Carlo Chance of Success per pair, and a one-click **Apply Pair to Plan** button — while also upgrading the main retirement projection (`compute_projection`) to include the same survivor benefit and 50% spousal top-up rules.

## Non-goals

- No modeling of birth-year Full Retirement Ages other than 67 (born 1960 or later, matching the household cohort and SECURE 2.0 RMD rules).
- No Earnings Test (working-while-claiming benefit withholding before FRA), Windfall Elimination Provision (WEP), Government Pension Offset (GPO), divorced-spouse benefits, or child/dependent benefits.
- No automatic scraping or API connection to `ssa.gov`; the household enters the three `ssa.gov` monthly estimates manually.
- No changes to the Social Security taxability rule (`SS_TAXABLE_SHARE = 0.85` federally, exempt from state tax), tax brackets, RMD schedule, Roth conversion rules, withdrawal order, spending smile, or guardrails.
- No changes to `/api/report/plan` (the printable plan report keeps its existing schema and automatically displays the synced `ss_claim_age` and `ss_monthly_benefit`).
- No multiple-scenario persistence (`#2`); **Apply Pair to Plan** pre-fills the existing Retirement Plan form for the user to review and click **Save & Project**.
- No browser test tooling.

## Acceptance criteria

`Y` is the current year in UTC (`datetime.now(timezone.utc).year`), which is the year of `projection[0]`. Projection row `i` (`i >= 1`) is calendar year `Y + i`, whose start-of-year inflation factor is `t = (1 + inflation_pct / 100) ** (i - 1)`.

"API and data changes" specifies the exact SSA formulas, tie-breakers, and response fields. "Test setup" shows how to build each plan below.

### API (stage 3 writes the acceptance tests for these)

1. **Given** an unauthenticated request (cleared session cookies), **when** `GET /api/retirement/ss-explorer` is called, **then** it returns `401`. **Given** a signed-in user on a fresh database with no saved retirement plan, **when** `GET /api/retirement/ss-explorer` is called, **then** it returns `200` with JSON `null`. **When** a plan is saved via `POST /api/retirement` with per-person `ss_benefit_62`, `ss_benefit_67`, and `ss_benefit_70`, **then** both `POST /api/retirement` and `GET /api/retirement` persist and return those exact values on `people[]`; and `POST /api/retirement` rejects negative benefits or out-of-order estimates (`ss_benefit_62 > ss_benefit_67`, `ss_benefit_67 > ss_benefit_70`, or `ss_benefit_62 > ss_benefit_70`) with `400`.
2. **Given** a two-person plan (`annual_return_pct: 0`, `inflation_pct: 0`, `return_volatility_pct: 0`) where:
   - `Alex` (age 55, retires 60, life expectancy 90) has manual `ssa.gov` estimates `ss_benefit_62: 2100`, `ss_benefit_67: 3200`, `ss_benefit_70: 4100` (non-standard ratios simulating continued work), and
   - `Sam` (age 55, retires 60, life expectancy 90) has only legacy `ss_claim_age: 67`, `ss_monthly_benefit: 2000` (all three `ss_benefit_*` omitted),
   **when** saved and `GET /api/retirement/ss-explorer` is requested, **then**:
   - `missing_estimates_people == ["Sam"]`;
   - Alex has `has_complete_estimates is True`, `used_fallback is False`, `pia_67 == 3200.0`, and `monthly_by_age` equal to `{62: 2100.0, 63: 2283.33, 64: 2466.67, 65: 2711.11, 66: 2955.56, 67: 3200.0, 68: 3500.0, 69: 3800.0, 70: 4100.0}` (keys serialized as `"62"`..`"70"` in JSON);
   - Sam has `has_complete_estimates is False`, `used_fallback is True`, `pia_67 == 2000.0`, and `monthly_by_age` equal to `{62: 1400.0, 63: 1500.0, 64: 1600.0, 65: 1733.33, 66: 1866.67, 67: 2000.0, 68: 2160.0, 69: 2320.0, 70: 2480.0}`.
   **Given** a separate legacy plan with one person having only `ss_claim_age: 65`, `ss_monthly_benefit: 1000` (no `ss_benefit_*`, `0%` inflation), **when** saved via `POST /api/retirement`, **then** `projection` at age 65 still reports `ss_income == 12000.0`.
3. **Given** two same-age spouses (both age 60, retire 60, life expectancy 70, `0%` return, `0%` inflation, `0%` state tax, no spending goal) where `Alex` has `ss_benefit_62: 2800`, `ss_benefit_67: 4000`, `ss_benefit_70: 4960` and `Sam` has `ss_benefit_62: 700`, `ss_benefit_67: 1000`, `ss_benefit_70: 1240` (unreduced spousal excess `0.5 * 4000 - 1000 = 1000`), **when** saved and inspected across both `POST /api/retirement` (`compute_projection`) and `GET /api/retirement/ss-explorer`, **then**:
   - With `ss_claim_age` `(67, 67)`: at age 67 `compute_projection` reports `ss_income == 72000.0` (`(4000 + 1000 + 1000) * 12`), and explorer cell `[67, 67]` reports `spousal_topup_monthly == [0.0, 1000.0]` and `spousal_topup_start_year == Y + 7`;
   - With `ss_claim_age` `(62, 62)`: at age 62 `compute_projection` reports `ss_income == 49800.0` (`(2800 + 700 + 650) * 12`, using the `0.65` early spousal factor at age 62), and explorer cell `[62, 62]` reports `spousal_topup_monthly == [0.0, 650.0]` and `spousal_topup_start_year == Y + 2`;
   - With `ss_claim_age` `(67, 62)` (Sam claims early, Alex waits until 67): in `compute_projection`, ages 62–66 have `ss_income == 8400.0` (`700 * 12`, no spousal top-up before Alex claims) and ages 67–70 have `ss_income == 68400.0` (`(4000 + 700 + 1000) * 12`, full unreduced spousal top-up because Sam is 67 when it starts); explorer cell `[67, 62]` reports `spousal_topup_monthly == [0.0, 1000.0]` and `spousal_topup_start_year == Y + 7`;
   - Explorer cell `[70, 70]` reports `spousal_topup_monthly == [0.0, 1000.0]` (delayed credits do not increase the 50% spousal top-up).
4. **Given** two spouses (`0%` return, `0%` inflation, `0%` state tax, no spending goal) where `Alex` is age 60 (retires 60, `life_expectancy: 72`, `ss_claim_age: 70`, `ss_benefit_62: 2800`, `ss_benefit_67: 4000`, `ss_benefit_70: 4960`) and `Sam` is age 60 (retires 60, `life_expectancy: 80`, `ss_claim_age: 62`, `ss_benefit_62: 1400`, `ss_benefit_67: 2000`, `ss_benefit_70: 2480`), **when** saved via `POST /api/retirement` and queried via `GET /api/retirement/ss-explorer`, **then**:
   - In `compute_projection` (`projection`): ages 62–69 (`i = 2..9`) have `ss_income == 16800.0`, ages 70–72 (`i = 10..12`) have `ss_income == 76320.0`, and survivor years ages 73–80 (`i = 13..20`, after Alex passes at 72) have `ss_income == 59520.0` (`max(1400, 4960) * 12`);
   - In `GET /api/retirement/ss-explorer`: cell `[70, 62]` has `survivor_monthly_real == 4960.0`, `survivor_years == 8`, and `lifetime_ss_real == 839520.0` (matching `sum(r["ss_income"] for r in projection)`), and `recommendations["best_survivor_benefit"][0] == 70`.
5. **Given** two same-age spouses (`Alex` age 60, life expectancy 90, `ss_benefit_62: 2100`, `ss_benefit_67: 3000`, `ss_benefit_70: 3720`, `ss_claim_age: 67`; `Sam` age 60, life expectancy 90, `ss_benefit_62: 1400`, `ss_benefit_67: 2000`, `ss_benefit_70: 2480`, `ss_claim_age: 67`) with `inflation_pct: 3.0`, `annual_return_pct: 0.0`, and `retirement_spending_monthly: None`, **when** `GET /api/retirement/ss-explorer` is called, **then**:
   - `ages == [62, 63, 64, 65, 66, 67, 68, 69, 70]`, `len(cells) == 81`, `drawdown_configured is False`, `mc_runs == 0`, `current_claim_ages == [67, 67]`, `recommendations["best_success"] is None`, `recommendations["best_lifetime_income"] == [70, 70]`, and every cell has `success_pct is None`;
   - Cell `[62, 62]` has `lifetime_ss_real == 1218000.0`, `lifetime_ss_nominal == 1956167.46` (within `$0.02`), `breakeven_year is None`, `breakeven_ages is None`, `breakeven_year_nominal is None`;
   - Cell `[67, 67]` has `is_current_plan is True`, `lifetime_ss_real == 1440000.0`, `lifetime_ss_nominal == 2466420.35` (within `$0.02`), `breakeven_year == Y + 18`, `breakeven_ages == {"Alex": 78, "Sam": 78}`, `breakeven_year_nominal == Y + 16`, `breakeven_ages_nominal == {"Alex": 76, "Sam": 76}`;
   - Cell `[70, 70]` has `lifetime_ss_real == 1562400.0`, `lifetime_ss_nominal == 2783773.43` (within `$0.02`), `breakeven_year == Y + 20`, `breakeven_ages == {"Alex": 80, "Sam": 80}`, `breakeven_year_nominal == Y + 18`, `breakeven_ages_nominal == {"Alex": 78, "Sam": 78}`;
   - `curves` contains entries whose `roles` collectively include `"baseline_62"`, `"current_plan"`, `"best_lifetime_income"`, and `"best_survivor_benefit"`, each with `len(cumulative_real) == len(cumulative_nominal) == len(years) == 30`, and each curve's final `cumulative_real[-1]` and `cumulative_nominal[-1]` equal its matching cell's `lifetime_ss_real` and `lifetime_ss_nominal` (within `$0.02`).
6. **Given** two separate scenarios with `annual_return_pct: 0.0`, `inflation_pct: 0.0`, `state_tax_rate_pct: 0.0`, `capital_gains_tax_rate_pct: 0.0`, `taxable_cost_basis_pct: 100.0`, `return_volatility_pct: 0.0`:
   - **Portfolio bridge trade-off (2 people)**: `Alex` and `Sam` both age 61, retire 61, life expectancy 85 (`Alex`: `2100/3000/3720`, `Sam`: `1400/2000/2480`), `$150,000` taxable brokerage, `retirement_spending_monthly: 3000`, **when** `GET /api/retirement/ss-explorer` is called, **then** `drawdown_configured is True`, `mc_runs == 1`, cell `[70, 70]` has `lifetime_ss_real == 1190400.0` and `success_pct == 0.0`, cell `[62, 62]` has `success_pct == 100.0`, `recommendations["best_lifetime_income"] == [70, 70]`, and `recommendations["best_success"] == [66, 68]` (the `100.0%`-success pair with the highest `lifetime_ss_real == 1138560.0`);
   - **Single-person household (1 person)**: `Alex` alone (age 61, retires 61, life expectancy 85, `2100/3000/3720`, `$150,000` taxable brokerage, `retirement_spending_monthly: 2000`), **when** `GET /api/retirement/ss-explorer` is called, **then** `len(cells) == 9`, every cell has `len(claim_ages) == 1`, `spousal_topup_monthly == [0.0]`, `survivor_monthly_real is None`, `survivor_years == 0`, and `recommendations["best_survivor_benefit"] is None`.
7. **Given** a database filled by the demo seed (`scripts/seed_demo_db.py`), **when** `GET /api/retirement` and `GET /api/retirement/ss-explorer` are requested, **then**:
   - In `GET /api/retirement`, Alex has `ss_benefit_62 == 2240.0`, `ss_benefit_67 == 3200.0`, `ss_benefit_70 == 3968.0`, Sam has `ss_benefit_62 == 1470.0`, `ss_benefit_67 == 2100.0`, `ss_benefit_70 == 2604.0`, and in survivor rows `i in (46, 47, 48)` (Sam ages 93–95 after Alex passes at 95), `abs(projection[i]["ss_income"] / (1.025 ** (i - 1)) - 38400.0) <= 0.02`;
   - In `GET /api/retirement/ss-explorer`, `len(cells) == 81`, `has_ss_benefits is True`, `missing_estimates_people == []`, `drawdown_configured is True`, `mc_runs == 200`, `current_claim_ages == [67, 67]`;
   - Exact cell metrics:
     - `[62, 62]`: `lifetime_ss_real == 1541400.0`, `lifetime_ss_nominal == 3253300.23` (within `$0.05`), `survivor_monthly_real == 2240.0`, `survivor_years == 3`, `breakeven_year is None`, `success_pct == 51.5`;
     - `[67, 67]`: `is_current_plan is True`, `lifetime_ss_real == 1884000.0`, `lifetime_ss_nominal == 4195574.45` (within `$0.05`), `survivor_monthly_real == 3200.0`, `breakeven_ages == {"Alex": 79, "Sam": 76}`, `breakeven_ages_nominal == {"Alex": 77, "Sam": 74}`, `success_pct == 54.5`;
     - `[70, 68]`: `lifetime_ss_real == 2061264.0`, `lifetime_ss_nominal == 4709476.41` (within `$0.05`), `survivor_monthly_real == 3968.0`, `breakeven_ages == {"Alex": 80, "Sam": 77}`, `success_pct == 55.0`;
     - `[70, 70]`: `lifetime_ss_real == 2099568.0`, `lifetime_ss_nominal == 4831466.33` (within `$0.05`), `survivor_monthly_real == 3968.0`, `breakeven_ages == {"Alex": 81, "Sam": 78}`, `success_pct == 54.5`;
   - `recommendations == {"best_success": [70, 68], "best_lifetime_income": [70, 70], "best_survivor_benefit": [70, 68]}`.

### Page (stage 6 verifies these on the demo data, with screenshots)

Use a fresh demo database built by `scripts/seed_demo_db.py`, the server on port `8124`, signed in as `shaka` / `demo`, in a 1280 × 800 window unless a criterion says otherwise. The years in parentheses are for a database seeded in 2026 (`Y = 2026`).

8. **Given** the user has signed in on the demo database, **when** they open the Retirement tab, **then**:
   - Inside the `🏖️ Retirement Plan` People section, both Alex and Sam show inputs for `SSA est. $/mo at 62`, `SSA est. $/mo at 67 (FRA)`, and `SSA est. $/mo at 70` pre-filled with `2240 / 3200 / 3968` (Alex) and `1470 / 2100 / 2604` (Sam);
   - Directly below `💵 Lifetime Income & Taxes` and above `Year-by-year detail` appears the `🏛️ Social Security Claiming Explorer` card (`#ret-ss-explorer-card`) with no missing-estimates warning banner, `Today's $` and `Lifetime SS` active by default, the 3-card Top Recommended Pairs strip showing `Best for Chance of Success` (`Alex 70 / Sam 68`, `55.0%`), `Best for Lifetime Income` (`Alex 70 / Sam 70`, `$2,099,568`), and `Best for Survivor Benefit` (`Alex 70 / Sam 68`, `$3,968/mo`), the interactive 9×9 heatmap matrix (`81` clickable cells with `67 / 67` badged as current plan), the selected-pair inspector panel (`#ret-ss-detail`) with an `Apply Pair to Plan` button, and the cumulative SS income chart (`#ret-ss-cumulative-chart`) comparing baseline `62 / 62`, current plan `67 / 67`, and the top recommended pairs.
9. **Given** the Retirement tab on the demo database, **when** the user toggles the Explorer from `Today's $` to `Nominal $`, **then** `Nominal $` becomes active, the recommendation cards, heatmap cells (`$1.54M`–`$2.10M` → `$3.25M`–`$4.83M`), selected-pair inspector (`$4,709,476` for `70/68`; `$4,831,466` for `70/70`), break-even ages, and cumulative SS chart curves all switch to nominal dollars; toggling back restores today's dollars. **When** the user toggles the Heatmap metric from `Lifetime SS` to `Chance of success`, **then** `Chance of success` becomes active and all 81 heatmap cells display Monte Carlo percentages (`51.0%`–`55.0%`) with the `55.0%` top cells highlighted; toggling back restores Lifetime SS dollar amounts.
10. **Given** the Retirement tab on the demo database (`Today's $`, `Lifetime SS`), **when** the user clicks cell `Alex 64 / Sam 66` (`data-ages="64,66"`) in the 9×9 heatmap, **then** that cell receives the selected highlight, `#ret-ss-detail` updates to show Alex at `64` (`$2,560/mo`), Sam at `66` (`$1,960/mo`), survivor benefit `$2,560/mo`, Chance of success `53.0%`, and break-even age vs. both at 62, and `#ret-ss-cumulative-chart` adds a `Selected (64 / 66)` dashed comparison curve.
11. **Given** the Retirement tab on the demo database, **when** the user clicks `Apply Pair to Plan` for `Alex 70 / Sam 70` (either on the `Best for Lifetime Income` card or in `#ret-ss-detail` after selecting `70 / 70`), **then** `#retirement-form` is pre-filled with Alex `ss_claim_age = 70`, `ss_monthly_benefit = 3968`, Sam `ss_claim_age = 70`, `ss_monthly_benefit = 2604`, a toast/status message instructs the user to click `Save & Project`, and the saved plan is NOT modified yet. **When** the user then clicks `Save & Project`, **then** the plan saves cleanly, the headline projection updates, and the Explorer moves the `Current plan` badge to cell `70 / 70`.
12. **Given** the Retirement tab on the demo database, **when** the user clears Sam's `SSA est. $/mo at 62` and `SSA est. $/mo at 70`, sets Sam's `SSA est. $/mo at 67 (FRA)` to `1000` (and claim age `67`), and clicks `Save & Project`, **then** the Explorer displays the amber missing-estimates prompt naming `Sam` (explaining that standard SSA FRA-67 factors are used as fallback) AND selecting cell `67 / 67` shows Sam's `+$600/mo` 50% spousal top-up in `#ret-ss-detail`.
13. **Given** a server started on a checkout with no database (`FINANCE_PIN_SHAKA=demo`, no saved retirement plan), **when** the user signs in and opens the Retirement tab, **then** `#ret-ss-explorer-card` displays `Save a retirement plan above to explore Social Security claiming strategies.` with no `$0`, `NaN`, `null`, or `undefined`, and no broken heatmap table or empty chart canvas visible.
14. **Given** the demo database in a 390 px wide window, **when** the Retirement tab is open, **then** the Explorer header toggles wrap cleanly, the recommendation cards stack cleanly without overlap, the 9×9 heatmap scrolls horizontally only inside its own wrapper (`.ret-ss-heatmap-wrap`), the cumulative chart fits inside its card, and the page itself does not scroll sideways.

### Test setup (for the test author, who does not see the code)

- `tests/conftest.py` provides `client` (a signed-in FastAPI `TestClient` on a fresh temporary database) and `db_conn` (a `sqlite3` connection to that same database). Test through the HTTP API with `client`; do not import from `backend.main` at module level.
- For the `401` check in criterion 1, call `client.cookies.clear()` and then `client.get("/api/retirement/ss-explorer")` (do this in its own test function so clearing cookies does not affect other tests).
- Compute `Y = datetime.now(timezone.utc).year`.
- Create an account with balance for criterion 6:
  - `acct = client.post("/api/accounts", json={"name": "Brokerage", "type": "investment", "tax_treatment": "taxable", "owner": "Alex"}).json()`
  - `client.post("/api/networth", json={"month": "2026-11", "account_id": acct["id"], "balance": 150000.0})`
- Save a retirement plan with `POST /api/retirement`:
  ```python
  client.post(
      "/api/retirement",
      json={
          "annual_return_pct": 0.0,
          "inflation_pct": 0.0,
          "state_tax_rate_pct": 0.0,
          "capital_gains_tax_rate_pct": 0.0,
          "taxable_cost_basis_pct": 100.0,
          "healthcare_inflation_pct": 0.0,
          "return_volatility_pct": 0.0,
          "retirement_spending_monthly": None,
          "other_income_monthly": 0.0,
          "people": [
              {
                  "name": "Alex",
                  "birth_year": Y - 60,
                  "retirement_age": 60,
                  "life_expectancy": 90,
                  "ss_claim_age": 67,
                  "ss_benefit_62": 2100.0,
                  "ss_benefit_67": 3000.0,
                  "ss_benefit_70": 3720.0,
              }
          ],
      },
  )
  ```
- For criterion 7, fill the test database with `from scripts.seed_demo_db import seed` and `seed(client)` imported inside the test function.
- Helper to find a cell in `GET /api/retirement/ss-explorer`: `{tuple(c["claim_ages"]): c for c in data["cells"]}`.
- `GET /api/retirement/ss-explorer` and `ss_benefit_62` / `ss_benefit_67` / `ss_benefit_70` do not exist yet; assert `resp.status_code == 200` and check key presence / `.get(...)` so tests fail on assertions rather than `KeyError`.

## API and data changes

### Database schema & migration (`backend/database.py`)

Add three nullable `REAL` columns to `retirement_people` in `SCHEMA`:
- `ss_benefit_62 REAL`
- `ss_benefit_67 REAL`
- `ss_benefit_70 REAL`

Add an idempotent migration `_migrate_retirement_ss_estimates(conn: sqlite3.Connection) -> None` invoked in `init_db()` immediately after `_migrate_retirement_drawdown_columns(conn)`: inspect `PRAGMA table_info(retirement_people)` and run `ALTER TABLE retirement_people ADD COLUMN <col> REAL` for any of the three columns not already present.

Update `scripts/seed_demo_db.py` so the demo household includes the three SSA estimates alongside its existing `ss_claim_age` / `ss_monthly_benefit`:
- `Alex`: `ss_claim_age: 67, ss_monthly_benefit: 3200, ss_benefit_62: 2240, ss_benefit_67: 3200, ss_benefit_70: 3968`
- `Sam`: `ss_claim_age: 67, ss_monthly_benefit: 2100, ss_benefit_62: 1470, ss_benefit_67: 2100, ss_benefit_70: 2604`

### Shared SSA benefit math (`backend/main.py`)

All SSA calculations use FRA = 67 factors and are shared between `compute_projection` and `GET /api/retirement/ss-explorer`:

1. **Standard SSA FRA-67 own-benefit factors (`SSA_FRA67_FACTORS`)**:
   - `62: 0.70`, `63: 0.75`, `64: 0.80`, `65: 13/15`, `66: 14/15`, `67: 1.00`, `68: 1.08`, `69: 1.16`, `70: 1.24`.
2. **Standard SSA FRA-67 spousal-benefit factors (`SSA_SPOUSAL_FRA67_FACTORS`)**:
   - `62: 0.65`, `63: 0.70`, `64: 0.75`, `65: 5/6`, `66: 11/12`, `67: 1.00`, `68: 1.00`, `69: 1.00`, `70: 1.00` (first 36 months early reduce by `25/36%`/mo = `8.33%`/yr; months 37–60 reduce by `5/12%`/mo = `5%`/yr; no delayed retirement credits past 67).
3. **Resolving a person's `(b62, b67, b70, pia_67, has_complete_estimates)`**:
   - `has_complete_estimates = (ss_benefit_62 is not None and ss_benefit_67 is not None and ss_benefit_70 is not None)`.
   - `pia_67` (FRA-67 monthly benefit in today's $):
     1. `ss_benefit_67` if not `None`, else
     2. `ss_benefit_62 / 0.70` if `ss_benefit_62 is not None`, else
     3. `ss_benefit_70 / 1.24` if `ss_benefit_70 is not None`, else
     4. `ss_monthly_benefit / SSA_FRA67_FACTORS[ss_claim_age]` if both `ss_claim_age is not None` and `ss_monthly_benefit is not None`, else
     5. `0.0`.
   - `b62 = ss_benefit_62 if ss_benefit_62 is not None else pia_67 * 0.70`
   - `b67 = ss_benefit_67 if ss_benefit_67 is not None else pia_67`
   - `b70 = ss_benefit_70 if ss_benefit_70 is not None else pia_67 * 1.24`
   - `used_fallback = (not has_complete_estimates) and (pia_67 > 0)` (note: if a person has no estimates and `ss_claim_age` / `ss_monthly_benefit` are absent so `pia_67 == 0`, `has_complete_estimates` is `False` and `used_fallback` is `False`).
4. **Own monthly benefit interpolation (`ss_own_monthly_benefit(person, age)`) for `age` in `62..70`**:
   - `age == 62` → `b62`; `age == 67` → `b67`; `age == 70` → `b70`.
   - `63 <= age <= 66` → SSA-factor-weighted interpolation preserving the age-64 kink:
     `b62 + ((SSA_FRA67_FACTORS[age] - 0.70) / 0.30) * (b67 - b62)`.
     (When `b62 == 0.70 * b67`, this reproduces `SSA_FRA67_FACTORS[age] * b67` identically.)
   - `68 <= age <= 69` → linear delayed-credit interpolation:
     `b67 + ((age - 67) / 3.0) * (b70 - b67)`.
5. **50% Spousal Top-Up (2-person households, while both spouses are alive)**:
   - Applies to spouse `k` (with partner `j = 1 - k`) only when BOTH `claim_ages[k] is not None` and `claim_ages[j] is not None`, AND `ages[k] >= claim_ages[k]` AND `ages[j] >= claim_ages[j]`, AND `0.5 * pia_67[j] > pia_67[k]`.
   - Calendar year spousal top-up begins: `spousal_start_year = max(birth_year[k] + claim_ages[k], birth_year[j] + claim_ages[j])`.
   - Spouse `k`'s age when top-up becomes payable: `spousal_age_k = spousal_start_year - birth_year[k]`.
   - Monthly top-up (today's $): `(0.5 * pia_67[j] - pia_67[k]) * SSA_SPOUSAL_FRA67_FACTORS[min(max(spousal_age_k, 62), 70)]`.
6. **Survivor Benefit (2-person households, when exactly one spouse `s` is alive and `d = 1 - s` has passed `life_expectancy`)**:
   - Spousal top-up ends; surviving spouse `s` receives `max(own_active_s, survivor_active_d)` monthly (today's $), where:
     - `own_active_s = own_monthly(s, claim_ages[s])` if `claim_ages[s] is not None and ages[s] >= claim_ages[s]` else `0.0`.
     - If `claim_ages[d] is not None and ages[s] >= 60`:
       `deceased_benefit = own_monthly(d, claim_ages[d])` if `life_expectancy[d] >= claim_ages[d]` else `own_monthly(d, max(67, life_expectancy[d]))`;
       else `deceased_benefit = 0.0`.
7. **Annual household SS in year `i` (`i >= 1`, `t = infl ** (i - 1)`)**:
   - `ss_today = household_monthly_ss_today * 12.0`
   - Nominal `ss_income` in `compute_projection` = `ss_today * t`.
   - For 1-person households (or `n > 2`), each alive person `k` with `claim_ages[k] is not None` and `ages[k] >= claim_ages[k]` receives `own_monthly(k, claim_ages[k]) * 12.0 * t`.

### Changes to `GET /api/retirement` and `POST /api/retirement`

- Extend `RetirementPersonIn` (and thus `RetirementPersonOut`) with optional fields:
  - `ss_benefit_62: Optional[float] = None`
  - `ss_benefit_67: Optional[float] = None`
  - `ss_benefit_70: Optional[float] = None`
- Validation in `_validate_retirement`:
  - Reject `< 0` on `ss_monthly_benefit`, `ss_benefit_62`, `ss_benefit_67`, `ss_benefit_70` with `400`.
  - Reject `ss_benefit_62 > ss_benefit_67`, `ss_benefit_67 > ss_benefit_70`, or `ss_benefit_62 > ss_benefit_70` (when both sides of the comparison are not `None`) with `400`.
- Sync in `POST /api/retirement`:
  - When a person has `ss_claim_age is not None` and at least one of `(ss_benefit_62, ss_benefit_67, ss_benefit_70)` is not `None`, set stored `ss_monthly_benefit = round(ss_own_monthly_benefit(person, ss_claim_age), 2)` so `ss_monthly_benefit` never drifts out of sync with the 3-point curve and `ss_claim_age`. When all three `ss_benefit_*` are `None`, keep posted `ss_monthly_benefit` verbatim.
- Update `compute_projection` to use the shared SSA monthly helper (precomputed per-person PIAs and own benefits outside the year loop so `mc_only=True` stays fast and exact). Add an optional `stop_on_shortfall: bool = False` keyword argument to `compute_projection` (default `False`, preserving exact `mc_only=True` behavior and `test_performance_invariants.py`) that returns early inside `mc_only=True` on the first year with `shortfall > 0.005` for fast explorer Monte Carlo checks.

### New endpoint: `GET /api/retirement/ss-explorer`

Requires session authentication (`401` if unauthenticated). Returns `null` (`200 OK`) when no retirement plan is saved.

Response schema (`Optional[SSExplorerOut]`):

- `people: list[SSExplorerPersonOut]`: each has `name`, `birth_year`, `current_age`, `life_expectancy`, `current_claim_age`, `ss_benefit_62`, `ss_benefit_67`, `ss_benefit_70`, `has_complete_estimates`, `used_fallback`, `pia_67` (rounded to 2 dp), `monthly_by_age: dict[int, float]` (`62..70`, rounded to 2 dp).
- `ages: list[int]`: `[62, 63, 64, 65, 66, 67, 68, 69, 70]`.
- `has_ss_benefits: bool`: `True` iff at least one person has `pia_67 > 0`.
- `missing_estimates_people: list[str]`: names of people with `has_complete_estimates is False`, in plan order.
- `inflation_pct: float`, `drawdown_configured: bool`, `mc_runs: int` (`0` if not `drawdown_configured`, `1` if `return_volatility_pct == 0`, else `SS_EXPLORER_MC_RUNS = 200`).
- `current_claim_ages: Optional[list[int]]`: `[p["ss_claim_age"] for p in people]` if every person has `ss_claim_age is not None`, else `None`.
- `cells: list[SSExplorerCellOut]`: `81` entries in row-major order (`p0` in `62..70`, `p1` in `62..70`) for 2-person plans, or `9` entries (`62..70`) for 1-person plans. Each cell has:
  - `claim_ages: list[int]`
  - `own_monthly: list[float]` (today's $, rounded to 2 dp)
  - `spousal_topup_monthly: list[float]` (today's $, rounded to 2 dp; `[0.0]` for 1-person)
  - `spousal_topup_start_year: Optional[int]` (`None` when no person has a positive spousal top-up or top-up never occurs while both are alive)
  - `lifetime_ss_real: float` (`round(sum(ss_today_i), 2)` over `i = 1..years`)
  - `lifetime_ss_nominal: float` (`round(sum(ss_today_i * infl ** (i - 1)), 2)` over `i = 1..years`)
  - `breakeven_year: Optional[int]` and `breakeven_ages: Optional[dict[str, int]]` (first year `Y + i` *after* cumulative real SS falls strictly below baseline `[62, 62]` / `[62]` by more than `1e-6` where cumulative real SS `>=` baseline real SS `- 1e-6`; `None` for baseline or if it never catches up within the plan)
  - `breakeven_year_nominal: Optional[int]` and `breakeven_ages_nominal: Optional[dict[str, int]]` (same rule on cumulative nominal SS)
  - `survivor_monthly_real: Optional[float]` (`None` for 1-person; for 2-person: max monthly SS in today's $ during projected survivor years when `survivor_years > 0`, else `round(max(own_monthly), 2)` when both spouses share the same projected death year)
  - `survivor_years: int` (count of projected years `i = 1..years` with `alive[0] != alive[1]`; `0` for 1-person)
  - `success_pct: Optional[float]` (`None` when `!drawdown_configured`; otherwise Monte Carlo success percentage rounded to 1 decimal using `MONTE_CARLO_SEED = 20261206` with Common Random Numbers — the same `mc_runs` return sequences generated once via `random.Random(MONTE_CARLO_SEED)` and evaluated across every cell with `mc_only=True, stop_on_shortfall=True`)
  - `is_current_plan: bool` (`claim_ages == current_claim_ages`)
- `recommendations: SSExplorerRecommendationsOut`:
  - `best_success: Optional[list[int]]` (`None` if `!drawdown_configured`; else maximizes `(success_pct, lifetime_ss_real, -sum(claim_ages), -claim_ages[0])`)
  - `best_lifetime_income: list[int]` (maximizes `(lifetime_ss_real, success_pct if not None else -1.0, -sum(claim_ages), -claim_ages[0])`)
  - `best_survivor_benefit: Optional[list[int]]` (`None` for 1-person; for 2-person maximizes `(survivor_monthly_real, success_pct if not None else -1.0, lifetime_ss_real, -sum(claim_ages), -claim_ages[0])`)
- `years: list[int]`: `[Y + 1, ..., Y + years]`.
- `ages_by_year: list[dict[str, int]]`: `[{name: (Y + i) - birth_year, ...}]` aligned with `years`.
- `curves: list[SSExplorerCurveOut]`: deduplicated by `claim_ages` in priority order (`baseline_62`, `current_plan`, `best_success`, `best_lifetime_income`, `best_survivor_benefit`), where each entry has `key` (first role), `roles: list[str]` (all roles matching that `claim_ages`), `label: str`, `claim_ages: list[int]`, `cumulative_real: list[float]`, and `cumulative_nominal: list[float]`.

Cache the explorer computation with `@lru_cache(maxsize=32)` keyed on frozen projection inputs + `volatility_pct` so repeated loads of the Retirement tab return in `< 1 ms`.

## UI changes

All changes are on the **Retirement** tab in `frontend/index.html`.

### 1. People form (`#ret-people` inside `#retirement-form`)

Add three numeric inputs to `PERSON_FIELDS` right after `ss_monthly_benefit` (using the existing `ret-p${i}-${key}` ID convention):
- `ss_benefit_62` — `SSA est. $/mo at 62` (`#ret-p{i}-ss_benefit_62`)
- `ss_benefit_67` — `SSA est. $/mo at 67 (FRA)` (`#ret-p{i}-ss_benefit_67`)
- `ss_benefit_70` — `SSA est. $/mo at 70` (`#ret-p{i}-ss_benefit_70`)

Wire `input`/`change` listeners on each person's `ss_claim_age` and `ss_benefit_62/67/70` fields so whenever at least one of the three estimates is filled and `ss_claim_age` is in `62..70`, `#ret-p{i}-ss_monthly_benefit` auto-updates to the SSA-interpolated monthly amount in today's dollars. Update `renderRetirementWarnings` so the "No Social Security entered" warning checks both `ss_monthly_benefit` and the three `ss_benefit_*` fields.

### 2. New card: `🏛️ Social Security Claiming Explorer` (`#ret-ss-explorer-card`)

Placed directly below `💵 Lifetime Income & Taxes` (`#ret-income-tax-card`) and directly above the collapsed `Year-by-year detail` card.

- **Header & controls** (`.ret-ss-header`, wrapping cleanly on narrow viewports):
  - Heading: `🏛️ Social Security Claiming Explorer`
  - **Dollar basis toggle** (`role="group" aria-label="Explorer dollar basis"`): `Today's $` (`#ret-ss-basis-real`, default `aria-pressed="true"`) and `Nominal $` (`#ret-ss-basis-nominal`, `aria-pressed="false"`).
  - **Heatmap metric toggle** (`role="group" aria-label="Heatmap metric"`): `Lifetime SS` (`#ret-ss-metric-lifetime`, default `aria-pressed="true"`) and `Chance of success` (`#ret-ss-metric-success`, `aria-pressed="false"`, disabled when `!drawdown_configured`).
- **Empty / loading / fallback banners**:
  - `#ret-ss-loading`: shown while `GET /api/retirement/ss-explorer` loads (`Analyzing claiming strategies…`).
  - `#ret-ss-empty`: shown (hiding body/chart/heatmap and destroying any Chart.js instance on `#ret-ss-cumulative-chart`) when no plan is saved (`Save a retirement plan above to explore Social Security claiming strategies.`) or when `!has_ss_benefits` (`Enter Social Security benefit estimates (ages 62, 67, and 70 from ssa.gov) in the Retirement Plan form above to explore claiming strategies.`).
  - `#ret-ss-missing-banner` (`.ret-warning`, hidden when `missing_estimates_people.length === 0`): names every person missing any of the three estimates and explains that standard SSA FRA-67 factors are being used as a fallback until all three `ssa.gov` figures are entered.
- **Top Recommended Pairs strip** (`#ret-ss-recommendations`, responsive 3-column grid; 2-column for 1-person plans):
  - `#ret-ss-rec-success` (**Best for Chance of Success**): shows recommended ages, `success_pct`, Lifetime SS (in active dollar basis), break-even age, and an inline `Apply Pair to Plan` button (or a prompt to set a monthly spending goal when `!drawdown_configured`).
  - `#ret-ss-rec-lifetime` (**Best for Lifetime Income**): shows recommended ages, Lifetime SS (in active dollar basis), `success_pct` (when available), break-even age, and an inline `Apply Pair to Plan` button.
  - `#ret-ss-rec-survivor` (**Best for Survivor Benefit**, hidden for 1-person plans): shows recommended ages, survivor monthly benefit (`fmt0(survivor_monthly_real)/mo` today's $), Lifetime SS, `success_pct`, and an inline `Apply Pair to Plan` button.
  - Clicking a recommendation card selects that pair in the heatmap and inspector panel.
- **Interactive 9×9 Heatmap / Matrix** (`#ret-ss-heatmap-wrap` with `overflow-x: auto` containing `#ret-ss-heatmap`):
  - Rows = Person 0 claiming ages `62`–`70`; Columns = Person 1 claiming ages `62`–`70` (or a single 1×9 row for a 1-person plan).
  - Each cell is a `<button type="button" class="ss-heat-cell" data-ages="{c0},{c1}">` displaying `fmtShort(lifetime)` in `Lifetime SS` mode or `${success_pct.toFixed(1)}%` in `Chance of success` mode, shaded on a dark-mode-legible emerald ramp from lowest to highest value across the grid, with distinct visual indicators for `is-current` (saved plan), `is-selected` (currently inspected cell; defaults to `best_success` when available, else `best_lifetime_income`), and `is-best` (top pair for the active metric).
- **Selected Pair Inspector** (`#ret-ss-detail`):
  - Shows the selected pair's title, role badges (`Current plan`, `Best odds`, `Best lifetime`, `Best survivor`), per-person claiming age + own monthly benefit + spousal top-up (when `> 0`, with start year), Lifetime SS (active dollar basis + difference vs. claiming at 62), Break-even age & year vs. claiming at 62 (matching active dollar basis), Survivor monthly benefit (2-person only), Chance of success (when configured), and a primary **`Apply Pair to Plan`** button (`#ret-ss-apply-btn`).
  - Clicking any **`Apply Pair to Plan`** button pre-fills each person's `#ret-p{i}-ss_claim_age` and `#ret-p{i}-ss_monthly_benefit` in `#retirement-form`, scrolls smoothly to `#retirement-form`, and shows a toast (`Applied {label} to the Retirement Plan form — click Save & Project to update your plan.`). It does NOT auto-submit `POST /api/retirement`.
- **Cumulative SS Income Chart** (`#ret-ss-cumulative-chart`, Chart.js v4 line chart via `renderChart`):
  - X-axis starts at the first year where the baseline `[62, 62]` / `[62]` curve is `> 0` (so the chart focuses on claiming years `62+` through plan end) with labels `${year} (${ages})`.
  - Plots every deduplicated strategy in `curves` (`baseline_62` dashed muted gray, `current_plan` blue, `best_success` emerald, `best_lifetime_income` amber, `best_survivor_benefit` purple) plus a dynamic dashed cyan `Selected ({c0} / {c1})` curve computed client-side with the exact same SSA formula whenever the user clicks a cell not already present in `curves`.
  - Updates immediately on `Today's $` / `Nominal $` toggle and cell click.
  - Explanatory note `#ret-ss-note` states the active dollar basis, notes `mc_runs` simulated markets per pair (and that saving runs the full 1,000-run simulation), and mentions survivor benefits and 50% spousal top-ups.
- **Wiring**: `loadRetirementTab()` fetches `GET /api/retirement/ss-explorer` when a saved plan exists (or renders the empty state when `data` is `null`); `submitRetirement()` re-fetches `GET /api/retirement/ss-explorer` after saving so the explorer always reflects the latest saved plan.

## Planner's choices the owner can change

1. **Dedicated `GET /api/retirement/ss-explorer` endpoint with 200 Common-Random-Number Monte Carlo runs per pair (cached).** Running 1,000 Monte Carlo simulations across all 81 claiming pairs would take ~25 seconds cold. Running 200 shared return sequences (`MONTE_CARLO_SEED = 20261206`) with early-exit on shortfall finishes in ~3–4 seconds cold (`< 1 ms` cached) and eliminates run-to-run noise between adjacent cells because all 81 pairs face the exact same 200 market sequences. Raising `SS_EXPLORER_MC_RUNS` to 500 or 1,000 would match the headline card's 1,000-run number more closely at the cost of 2.5×–5× slower cold loads; lowering to 100 would cut cold load to ~1.5s with slightly coarser 1% steps.
2. **SSA-factor-weighted interpolation for ages 63–66.** When a user enters manual `ss_benefit_62` and `ss_benefit_67` that differ from the exact `70%` ratio (because `ssa.gov` assumes continued earnings), interpolating by SSA's own FRA-67 factor weights (`5%/yr` for 62→64, `6.67%/yr` for 64→67) hits both endpoints exactly AND preserves SSA's real age-64 slope kink, while matching exact SSA factors whenever `b62 == 0.70 * b67`. Pure uniform linear interpolation (`(age - 62) / 5`) would be slightly simpler but would overestimate ages 63–64 by ~1% on retired-early plans.
3. **Spousal top-up early reduction uses the lower earner's age when the top-up actually starts.** Per official SSA rules, if a lower earner claims their own benefit at 62 while the higher earner waits until the lower earner is 67+, the spousal top-up cannot start until the higher earner files and is therefore not reduced for age 62. Always reducing the top-up by the lower earner's own claiming age would be simpler but would understate spousal benefits on split-claiming strategies.
4. **Survivor benefit eligibility starts at age 60 and falls back to PIA if the deceased dies before their planned claiming age.** If the first spouse passes before their planned claiming age (e.g., dies at 65 while planning to claim at 70), the survivor receives `100%` of the deceased's PIA (or accrued benefit if dying at 68–69), available once the survivor is at least age 60, matching SSA survivor rules. Requiring `ages[survivor] >= claim_age[survivor]` would delay survivor income unnecessarily when a spouse dies early.
5. **Deterministic tie-breakers on Top Recommended Pairs.** When multiple claiming pairs tie on `Best for Chance of Success`, the explorer picks the highest `lifetime_ss_real` (then earliest claiming); when multiple pairs tie on `Best for Survivor Benefit` (all pairs where the higher earner claims at 70 produce the same survivor floor), it picks the highest `success_pct` then highest `lifetime_ss_real`. Picking earliest claiming first on survivor ties (e.g. `(70, 62)`) would instead favor early partner cash flow over portfolio survival / total lifetime SS.
6. **Heatmap defaults to `Lifetime SS` (Today's $) with one-click toggle to `Chance of success` and `Nominal $`.** `Lifetime SS` works even before a spending goal is set and produces a vivid full-grid gradient; `Chance of success` is one click away in the card header and is always shown on the recommendation cards and selected-pair inspector. Defaulting the heatmap to `Chance of success` whenever a spending goal exists is a one-line swap.
7. **Demo seed (`scripts/seed_demo_db.py`) populates the three SSA estimates for Alex and Sam.** Seeding `2240 / 3200 / 3968` and `1470 / 2100 / 2604` keeps the existing `67 / $3,200` and `67 / $2,100` demo plan intact while demonstrating complete 3-point estimates on first open; leaving them blank in the demo seed would show the missing-estimates fallback banner immediately on demo load instead.

## Risks for the reviewer

- **Break-even false positive when only one spouse delays past 62.** For a staggered couple where the older spouse claims at 62 and the younger spouse delays to 67 (e.g. `(62, 67)`), cumulative SS equals the `(62, 62)` baseline during the years before the younger spouse turns 62, then falls behind at younger spouse age 62, then catches up later. Break-even MUST require `cumulative < baseline` first (`fell_behind = True`) before recording the first year where `cumulative >= baseline`.
- **Spousal top-up double-counting or applying before higher earner claims.** Confirm spousal top-up is `$0` whenever `ages[higher] < claim_age[higher]` OR either spouse has passed `life_expectancy`, and never stacks on top of the survivor benefit after one spouse passes.
- **Spousal top-up wrongly boosted by delayed retirement credits.** Under SSA rules, the 50% spousal benefit is `0.5 * PIA_higher - PIA_lower` (using FRA-67 benefits, capped at factor `1.00` for ages 67–70), NOT `0.5 * benefit_at_70`. Only the survivor benefit inherits delayed retirement credits up to age 70.
- **Zero-own-benefit spouse (`0.0` vs `None` truthiness trap).** A stay-at-home spouse with `ss_benefit_62 = 0, ss_benefit_67 = 0, ss_benefit_70 = 0` must be checked with `is not None`, NOT `if p.get("ss_monthly_benefit"):`, so they still receive spousal top-up and survivor benefits and count as `has_complete_estimates == True`.
- **Backwards compatibility & `test_023` / `test_performance_invariants` parity.** Verify `compute_projection(..., mc_only=True)` (with default `stop_on_shortfall=False`) still matches full `compute_projection` row-for-row, that legacy plans omitting `ss_benefit_62/67/70` reproduce exact prior `ss_income` for single-person and alive-couple years, and that all existing tests (`test_retirement_drawdown.py`, `test_retirement_tax_aware.py`, `test_performance_invariants.py`, `test_023_lifetime_income_and_tax_chart.py`, `test_030_backup_restore_and_printable_plan.py`) pass unchanged.
- **Cache isolation & invalidation on `ss-explorer`.** Because `@lru_cache` holds the explorer output, return fresh dicts/Pydantic instances so callers cannot mutate cached objects, and include every plan parameter (balances, RSU vests, all person fields including `ss_benefit_62/67/70`, and `this_year`) in the cache key.
- **Apply Pair to Plan must not auto-save and must keep form fields in sync.** Verify clicking `Apply Pair to Plan` only populates `#retirement-form` inputs and notifies the user; it must not call `POST /api/retirement` until the user clicks `Save & Project`.
- **Offline compatibility & mobile overflow.** All styling, heatmap rendering, and Chart.js cumulative curves must work completely offline (`tests/test_page_works_offline.py`), and the 9×9 matrix must stay contained inside an `overflow-x: auto` wrapper so 390 px mobile viewports never scroll sideways.
