"""Acceptance tests for spec 025: Stress tests for the retirement plan (API criteria 1-9)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

EXPECTED_SCENARIO_ORDER = [
    "year1_crash",
    "lost_decade",
    "high_inflation",
    "ss_cut",
    "longevity_shock",
]

EXPECTED_SCENARIO_NAMES = {
    "year1_crash": "Year-1 Retirement Crash",
    "lost_decade": "Lost Decade",
    "high_inflation": "High Inflation",
    "ss_cut": "Social Security Cut",
    "longevity_shock": "Longevity Shock",
}

TOP_LEVEL_FIELDS = (
    "drawdown_configured",
    "guardrail_configured",
    "guardrail_cut_pct",
    "guardrail_trigger_pct",
    "inflation_pct",
    "annual_return_pct",
    "people_names",
    "base",
    "scenarios",
)

BASE_FIELDS = (
    "ending_balance_real",
    "ending_balance",
    "plan_end_year",
    "first_drawdown_year",
    "depletion_year",
    "depletion_ages",
    "guardrail_years",
    "mc_success_pct",
    "mc_runs",
    "trajectory",
)

SCENARIO_FIELDS = (
    "id",
    "name",
    "description",
    "status",
    "plan_end_year",
    "depletion_year",
    "depletion_ages",
    "ending_balance_real",
    "ending_balance",
    "ending_balance_delta_real",
    "guardrail_years",
    "mc_success_pct",
    "mc_success_delta_pct",
    "trajectory",
)

TRAJECTORY_POINT_FIELDS = (
    "year",
    "ages",
    "balance_real",
    "balance",
    "shortfall",
    "guardrail_triggered",
)


def _current_utc_year() -> int:
    return datetime.now(timezone.utc).year


def _create_taxable_brokerage(
    client,
    *,
    balance: float,
    year: int,
    owner: str = "Shaka",
    name: str = "Brokerage",
) -> dict:
    acct_resp = client.post(
        "/api/accounts",
        json={
            "name": name,
            "type": "investment",
            "tax_treatment": "taxable",
            "owner": owner,
        },
    )
    assert acct_resp.status_code in (200, 201), acct_resp.text
    acct = acct_resp.json()
    nw_resp = client.post(
        "/api/networth",
        json={
            "month": f"{year}-11",
            "account_id": acct["id"],
            "balance": balance,
        },
    )
    assert nw_resp.status_code in (200, 201), nw_resp.text
    return acct


def _save_plan(client, payload: dict) -> dict:
    defaults = {
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "healthcare_inflation_pct": 0.0,
        "return_volatility_pct": 0.0,
        "retirement_spending_monthly": None,
        "other_income_monthly": 0.0,
        "guardrail_cut_pct": 0.0,
        "guardrail_trigger_pct": 20.0,
    }
    resp = client.post("/api/retirement", json={**defaults, **payload})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _scenarios_by_id(data: dict) -> dict[str, dict]:
    return {scenario["id"]: scenario for scenario in data["scenarios"]}


def _trajectory_by_year(entry: dict) -> dict[int, dict]:
    return {pt["year"]: pt for pt in entry["trajectory"]}


def _assert_trajectory_schema(trajectory: list[dict], *, label: str) -> None:
    assert trajectory, f"{label}: expected non-empty trajectory"
    for idx, pt in enumerate(trajectory):
        missing = [field for field in TRAJECTORY_POINT_FIELDS if field not in pt]
        assert not missing, f"{label} trajectory[{idx}] missing fields: {missing}"
        assert isinstance(pt["year"], int), f"{label} trajectory[{idx}].year"
        assert isinstance(pt["ages"], dict), f"{label} trajectory[{idx}].ages"
        assert isinstance(pt["guardrail_triggered"], bool), (
            f"{label} trajectory[{idx}].guardrail_triggered"
        )


def test_025_criterion_1a_unauthenticated_returns_401(client):
    """Criterion 1 (auth): Unauthenticated GET /api/retirement/stress-tests returns 401."""
    client.cookies.clear()
    resp = client.get("/api/retirement/stress-tests")
    assert resp.status_code == 401, resp.text


def test_025_criterion_1b_no_saved_plan_and_no_spending_goal(client):
    """Criterion 1 (empty states): Returns JSON null when no plan exists and empty scenarios when spending is null."""
    y = _current_utc_year()

    empty_resp = client.get("/api/retirement/stress-tests")
    assert empty_resp.status_code == 200, empty_resp.text
    assert empty_resp.json() is None

    _create_taxable_brokerage(client, balance=250000.0, year=y)
    _save_plan(
        client,
        {
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "return_volatility_pct": 12.0,
            "retirement_spending_monthly": None,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 50,
                    "retirement_age": 60,
                    "life_expectancy": 85,
                }
            ],
        },
    )

    no_dd_resp = client.get("/api/retirement/stress-tests")
    assert no_dd_resp.status_code == 200, no_dd_resp.text
    data = no_dd_resp.json()
    assert data is not None
    assert data["drawdown_configured"] is False
    assert data["base"]["mc_success_pct"] is None
    assert data["base"]["mc_runs"] is None
    assert data["scenarios"] == []


def test_025_criterion_2_deterministic_mc_base_parity_and_scenario_schema(client):
    """Criterion 2: Seeded MC is repeatable, base matches GET /api/retirement, and all 5 presets expose full schema."""
    y = _current_utc_year()
    _create_taxable_brokerage(client, balance=500000.0, year=y)
    _save_plan(
        client,
        {
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "return_volatility_pct": 12.0,
            "retirement_spending_monthly": 2500.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 55,
                    "retirement_age": 65,
                    "life_expectancy": 90,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 2000.0,
                }
            ],
        },
    )

    ret_resp = client.get("/api/retirement")
    assert ret_resp.status_code == 200, ret_resp.text
    ret_data = ret_resp.json()

    resp1 = client.get("/api/retirement/stress-tests")
    resp2 = client.get("/api/retirement/stress-tests")
    assert resp1.status_code == 200, resp1.text
    assert resp2.status_code == 200, resp2.text
    d1 = resp1.json()
    d2 = resp2.json()

    missing_top = [field for field in TOP_LEVEL_FIELDS if field not in d1]
    assert not missing_top, f"Missing top-level fields: {missing_top}"
    assert d1["drawdown_configured"] is True

    base = d1["base"]
    missing_base = [field for field in BASE_FIELDS if field not in base]
    assert not missing_base, f"Missing base fields: {missing_base}"
    _assert_trajectory_schema(base["trajectory"], label="base")

    assert base["mc_success_pct"] is not None
    assert base["mc_success_pct"] == d2["base"]["mc_success_pct"]
    assert [s["mc_success_pct"] for s in d1["scenarios"]] == [
        s["mc_success_pct"] for s in d2["scenarios"]
    ]
    assert d1 == d2

    assert base["ending_balance_real"] == ret_data["summary"]["balance_at_plan_end_real"]
    assert base["depletion_year"] == ret_data["summary"]["depletion_year"]
    assert base["guardrail_years"] == ret_data["summary"]["guardrail_years"]
    assert base["mc_success_pct"] == ret_data["monte_carlo"]["success_pct"]

    scenarios = d1["scenarios"]
    assert [s["id"] for s in scenarios] == EXPECTED_SCENARIO_ORDER
    for s in scenarios:
        missing_scen = [field for field in SCENARIO_FIELDS if field not in s]
        assert not missing_scen, f"Scenario {s.get('id')} missing fields: {missing_scen}"
        assert s["name"] == EXPECTED_SCENARIO_NAMES[s["id"]]
        assert isinstance(s["description"], str) and s["description"].strip()
        assert s["status"] in ("funded", "shortfall")
        assert s["mc_success_pct"] is not None
        assert s["mc_success_delta_pct"] == pytest.approx(
            round(s["mc_success_pct"] - base["mc_success_pct"], 1), abs=1e-6
        )
        assert s["ending_balance_delta_real"] == pytest.approx(
            round(s["ending_balance_real"] - base["ending_balance_real"], 2), abs=1e-6
        )
        _assert_trajectory_schema(s["trajectory"], label=s["id"])


def test_025_criterion_3_year1_crash_and_lost_decade_skip_accumulation(client):
    """Criterion 3: Year-1 Crash and Lost Decade leave accumulation year Y+1 untouched and shock starting at Y+2."""
    y = _current_utc_year()
    _create_taxable_brokerage(client, balance=500000.0, year=y)
    _save_plan(
        client,
        {
            "taxable_cost_basis_pct": 100.0,
            "annual_return_pct": 6.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 1000.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 59,
                    "retirement_age": 60,
                    "life_expectancy": 72,
                }
            ],
        },
    )

    resp = client.get("/api/retirement/stress-tests")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    base = data["base"]
    assert base["first_drawdown_year"] == y + 2
    assert base["ending_balance_real"] == pytest.approx(871575.83, abs=0.02)

    by_id = _scenarios_by_id(data)

    year1_crash = by_id["year1_crash"]
    crash_traj = _trajectory_by_year(year1_crash)
    assert crash_traj[y + 1]["balance_real"] == pytest.approx(530838.91, abs=0.02)
    assert crash_traj[y + 2]["balance_real"] == pytest.approx(363721.26, abs=0.02)
    assert year1_crash["ending_balance_real"] == pytest.approx(510135.28, abs=0.02)
    assert year1_crash["ending_balance_delta_real"] == pytest.approx(-361440.55, abs=0.02)
    assert year1_crash["status"] == "funded"
    assert year1_crash["mc_success_pct"] == 100.0

    lost_decade = by_id["lost_decade"]
    ld_traj = _trajectory_by_year(lost_decade)
    assert ld_traj[y + 1]["balance_real"] == pytest.approx(530838.91, abs=0.02)
    assert ld_traj[y + 2]["balance_real"] == pytest.approx(529311.33, abs=0.02)
    assert ld_traj[y + 11]["balance_real"] == pytest.approx(514098.33, abs=0.02)
    assert ld_traj[y + 12]["balance_real"] == pytest.approx(533066.65, abs=0.02)
    assert lost_decade["ending_balance_real"] == pytest.approx(553204.9, abs=0.02)
    assert lost_decade["ending_balance_delta_real"] == pytest.approx(-318370.93, abs=0.02)


def test_025_criterion_4_high_inflation_ten_year_window_and_recovery(client):
    """Criterion 4: High Inflation applies 5.5% for 10 retirement years and reverts to baseline in Y+11..Y+12."""
    y = _current_utc_year()
    _create_taxable_brokerage(client, balance=500000.0, year=y)
    _save_plan(
        client,
        {
            "taxable_cost_basis_pct": 100.0,
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 1000.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 60,
                    "retirement_age": 60,
                    "life_expectancy": 72,
                }
            ],
        },
    )

    resp = client.get("/api/retirement/stress-tests")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["base"]["ending_balance_real"] == pytest.approx(356000.0, abs=0.02)

    high_infl = _scenarios_by_id(data)["high_inflation"]
    hi_traj = _trajectory_by_year(high_infl)
    assert hi_traj[y + 1]["balance_real"] == pytest.approx(462559.24, abs=0.02)
    assert hi_traj[y + 2]["balance_real"] == pytest.approx(427070.37, abs=0.02)
    assert hi_traj[y + 10]["balance_real"] == pytest.approx(202263.78, abs=0.02)
    assert hi_traj[y + 11]["balance_real"] == pytest.approx(190263.78, abs=0.02)
    assert hi_traj[y + 12]["balance_real"] == pytest.approx(178263.78, abs=0.02)
    assert high_infl["ending_balance_real"] == pytest.approx(178263.78, abs=0.02)
    assert high_infl["ending_balance_delta_real"] == pytest.approx(-177736.22, abs=0.02)


def test_025_criterion_5_social_security_cut_starts_in_2034(client):
    """Criterion 5: Social Security Cut leaves years < 2034 unchanged and reduces SS by 23% starting in 2034."""
    y = _current_utc_year()
    birth_year = y - 64
    life_expectancy = max(75, 2037 - birth_year)

    _create_taxable_brokerage(client, balance=100000.0, year=y)
    _save_plan(
        client,
        {
            "taxable_cost_basis_pct": 100.0,
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 1000.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": birth_year,
                    "retirement_age": 64,
                    "life_expectancy": life_expectancy,
                    "ss_claim_age": 65,
                    "ss_monthly_benefit": 1000.0,
                }
            ],
        },
    )

    resp = client.get("/api/retirement/stress-tests")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    for pt in data["base"]["trajectory"]:
        assert pt["balance_real"] == pytest.approx(100000.0, abs=0.02)

    ss_cut = _scenarios_by_id(data)["ss_cut"]
    ss_traj = _trajectory_by_year(ss_cut)

    for yr, pt in ss_traj.items():
        if yr < 2034:
            assert pt["balance_real"] == pytest.approx(100000.0, abs=0.02)

    if y < 2034:
        assert ss_traj[2034]["balance_real"] == pytest.approx(97240.0, abs=0.02)

    first_cut_year = max(2034, y + 1)
    for yr in sorted(ss_traj):
        if yr >= first_cut_year:
            assert ss_traj[yr - 1]["balance_real"] - ss_traj[yr]["balance_real"] == pytest.approx(
                2760.0, abs=0.02
            )

    if y == 2026:
        assert ss_traj[2033]["balance_real"] == pytest.approx(100000.0, abs=0.02)
        assert ss_traj[2034]["balance_real"] == pytest.approx(97240.0, abs=0.02)
        assert ss_cut["ending_balance_real"] == pytest.approx(88960.0, abs=0.02)
        assert ss_cut["ending_balance_delta_real"] == pytest.approx(-11040.0, abs=0.02)


def test_025_criterion_6_longevity_shock_extends_horizon_and_depletes(client):
    """Criterion 6: Longevity Shock adds +5 years to life expectancy, triggering shortfall in Y+6."""
    y = _current_utc_year()
    _create_taxable_brokerage(client, balance=100000.0, year=y)
    _save_plan(
        client,
        {
            "taxable_cost_basis_pct": 100.0,
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 1500.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 60,
                    "retirement_age": 60,
                    "life_expectancy": 65,
                }
            ],
        },
    )

    resp = client.get("/api/retirement/stress-tests")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    base = data["base"]
    assert base["plan_end_year"] == y + 5
    assert base["depletion_year"] is None
    assert base["ending_balance_real"] == pytest.approx(10000.0, abs=0.02)
    assert len(base["trajectory"]) == 6
    assert base["mc_success_pct"] == 100.0

    longevity = _scenarios_by_id(data)["longevity_shock"]
    assert longevity["plan_end_year"] == y + 10
    assert len(longevity["trajectory"]) == 11
    assert longevity["status"] == "shortfall"
    assert longevity["depletion_year"] == y + 6
    assert longevity["depletion_ages"] == {"Shaka": 66}
    assert longevity["ending_balance_real"] == 0.0
    assert longevity["ending_balance_delta_real"] == pytest.approx(-10000.0, abs=0.02)
    assert longevity["mc_success_pct"] == 0.0
    assert longevity["mc_success_delta_pct"] == -100.0


def test_025_criterion_7_guardrails_mitigate_year1_crash(client):
    """Criterion 7: Active spending guardrails trigger in Y+2..Y+5 after Year-1 Crash, preserving $12,000."""
    y = _current_utc_year()
    _create_taxable_brokerage(client, balance=250000.0, year=y)
    plan_payload = {
        "taxable_cost_basis_pct": 100.0,
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "return_volatility_pct": 0.0,
        "retirement_spending_monthly": 1000.0,
        "guardrail_cut_pct": 25.0,
        "guardrail_trigger_pct": 20.0,
        "people": [
            {
                "name": "Shaka",
                "birth_year": y - 60,
                "retirement_age": 60,
                "life_expectancy": 65,
            }
        ],
    }
    _save_plan(client, plan_payload)

    resp_with_gr = client.get("/api/retirement/stress-tests")
    assert resp_with_gr.status_code == 200, resp_with_gr.text
    with_gr = resp_with_gr.json()

    assert with_gr["guardrail_configured"] is True
    assert with_gr["base"]["guardrail_years"] == 0
    assert with_gr["base"]["ending_balance_real"] == pytest.approx(190000.0, abs=0.02)

    crash_with_gr = _scenarios_by_id(with_gr)["year1_crash"]
    assert crash_with_gr["guardrail_years"] == 4
    assert sum(pt["guardrail_triggered"] for pt in crash_with_gr["trajectory"]) == 4

    crash_traj = _trajectory_by_year(crash_with_gr)
    assert crash_traj[y]["guardrail_triggered"] is False
    assert crash_traj[y + 1]["guardrail_triggered"] is False
    for yr in range(y + 2, y + 6):
        assert crash_traj[yr]["guardrail_triggered"] is True
    assert crash_with_gr["ending_balance_real"] == pytest.approx(130844.97, abs=0.02)

    _save_plan(client, {**plan_payload, "guardrail_cut_pct": 0.0})
    resp_no_gr = client.get("/api/retirement/stress-tests")
    assert resp_no_gr.status_code == 200, resp_no_gr.text
    no_gr = resp_no_gr.json()

    assert no_gr["guardrail_configured"] is False
    crash_no_gr = _scenarios_by_id(no_gr)["year1_crash"]
    assert crash_no_gr["guardrail_years"] == 0
    assert crash_no_gr["ending_balance_real"] == pytest.approx(118844.97, abs=0.02)
    assert (
        round(crash_with_gr["ending_balance_real"] - crash_no_gr["ending_balance_real"], 2)
        == 12000.0
    )


def test_025_criterion_8_zero_drawdown_years_plan(client):
    """Criterion 8: Plans with retirement_age == life_expectancy succeed with null first_drawdown_year."""
    y = _current_utc_year()
    _create_taxable_brokerage(client, balance=100000.0, year=y)
    _save_plan(
        client,
        {
            "taxable_cost_basis_pct": 100.0,
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 1000.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 60,
                    "retirement_age": 65,
                    "life_expectancy": 65,
                }
            ],
        },
    )

    resp = client.get("/api/retirement/stress-tests")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    base = data["base"]
    assert base["first_drawdown_year"] is None
    assert base["ending_balance_real"] == pytest.approx(100000.0, abs=0.02)

    by_id = _scenarios_by_id(data)
    for sid in ("year1_crash", "lost_decade", "high_inflation"):
        assert by_id[sid]["ending_balance_real"] == pytest.approx(
            base["ending_balance_real"], abs=0.02
        )

    longevity = by_id["longevity_shock"]
    assert longevity["plan_end_year"] == y + 10
    assert longevity["ending_balance_real"] == pytest.approx(40000.0, abs=0.02)


def test_025_criterion_9_demo_seed_stress_test_outcomes(client):
    """Criterion 9: Demo database stress tests match expected deterministic and MC impacts across all 5 presets."""
    from scripts.seed_demo_db import seed

    y = _current_utc_year()
    seed(client)

    ret_resp = client.get("/api/retirement")
    assert ret_resp.status_code == 200, ret_resp.text
    ret_data = ret_resp.json()

    stress_resp = client.get("/api/retirement/stress-tests")
    assert stress_resp.status_code == 200, stress_resp.text
    data = stress_resp.json()

    assert data["drawdown_configured"] is True
    assert data["guardrail_configured"] is False

    base = data["base"]
    assert base["ending_balance_real"] == ret_data["summary"]["balance_at_plan_end_real"]
    assert base["depletion_year"] == ret_data["summary"]["depletion_year"]
    assert base["guardrail_years"] == ret_data["summary"]["guardrail_years"]
    assert base["mc_success_pct"] == ret_data["monte_carlo"]["success_pct"]

    by_id = _scenarios_by_id(data)
    assert [s["id"] for s in data["scenarios"]] == EXPECTED_SCENARIO_ORDER

    for sid in ("year1_crash", "lost_decade", "high_inflation"):
        scen = by_id[sid]
        assert scen["status"] == "shortfall"
        assert scen["depletion_year"] is not None
        assert scen["ending_balance_real"] == 0.0
        assert scen["ending_balance_delta_real"] == pytest.approx(
            -base["ending_balance_real"], abs=0.02
        )
        assert scen["mc_success_pct"] < base["mc_success_pct"]

    assert by_id["year1_crash"]["depletion_year"] < by_id["lost_decade"]["depletion_year"]
    assert by_id["year1_crash"]["depletion_year"] < by_id["high_inflation"]["depletion_year"]
    for sid in ("lost_decade", "high_inflation", "ss_cut", "longevity_shock"):
        assert by_id["year1_crash"]["mc_success_pct"] < by_id[sid]["mc_success_pct"]

    for sid in ("ss_cut", "longevity_shock"):
        scen = by_id[sid]
        assert scen["status"] == "funded"
        assert scen["depletion_year"] is None
        assert 0.0 < scen["ending_balance_real"] < base["ending_balance_real"]
        assert scen["mc_success_pct"] < base["mc_success_pct"]

    assert by_id["longevity_shock"]["plan_end_year"] == base["plan_end_year"] + 5

    if y == 2026:
        assert base["ending_balance_real"] == pytest.approx(778040.53, abs=0.02)
        assert base["mc_success_pct"] == pytest.approx(53.6, abs=0.1)

        assert by_id["year1_crash"]["depletion_year"] == 2055
        assert by_id["year1_crash"]["depletion_ages"] == {"Alex": 79, "Sam": 76}
        assert by_id["year1_crash"]["mc_success_pct"] == pytest.approx(23.4, abs=0.1)
        assert by_id["year1_crash"]["mc_success_delta_pct"] == pytest.approx(-30.2, abs=0.1)

        assert by_id["lost_decade"]["depletion_year"] == 2064
        assert by_id["lost_decade"]["depletion_ages"] == {"Alex": 88, "Sam": 85}
        assert by_id["lost_decade"]["mc_success_pct"] == pytest.approx(32.3, abs=0.1)
        assert by_id["lost_decade"]["mc_success_delta_pct"] == pytest.approx(-21.3, abs=0.1)

        assert by_id["high_inflation"]["depletion_year"] == 2070
        assert by_id["high_inflation"]["depletion_ages"] == {"Alex": 94, "Sam": 91}
        assert by_id["high_inflation"]["mc_success_pct"] == pytest.approx(38.3, abs=0.1)
        assert by_id["high_inflation"]["mc_success_delta_pct"] == pytest.approx(-15.3, abs=0.1)

        assert by_id["ss_cut"]["ending_balance_real"] == pytest.approx(52726.89, abs=0.02)
        assert by_id["ss_cut"]["ending_balance_delta_real"] == pytest.approx(-725313.64, abs=0.02)
        assert by_id["ss_cut"]["mc_success_pct"] == pytest.approx(45.0, abs=0.1)
        assert by_id["ss_cut"]["mc_success_delta_pct"] == pytest.approx(-8.6, abs=0.1)

        assert by_id["longevity_shock"]["ending_balance_real"] == pytest.approx(691621.11, abs=0.02)
        assert by_id["longevity_shock"]["ending_balance_delta_real"] == pytest.approx(
            -86419.42, abs=0.02
        )
        assert by_id["longevity_shock"]["mc_success_pct"] == pytest.approx(51.2, abs=0.1)
        assert by_id["longevity_shock"]["mc_success_delta_pct"] == pytest.approx(-2.4, abs=0.1)
