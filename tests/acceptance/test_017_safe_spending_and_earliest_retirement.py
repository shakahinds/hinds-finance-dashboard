"""Acceptance tests for Spec 017: Safe spending and earliest retirement date."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from html.parser import HTMLParser


def _current_year() -> int:
    return datetime.now(timezone.utc).year


def _create_brokerage_with_balance(
    client,
    *,
    year: int,
    balance: float,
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


def _save_deterministic_plan(
    client,
    *,
    people: list[dict],
    retirement_spending_monthly: float | None,
    annual_return_pct: float = 0.0,
    inflation_pct: float = 0.0,
    state_tax_rate_pct: float = 0.0,
    capital_gains_tax_rate_pct: float = 0.0,
    taxable_cost_basis_pct: float = 100.0,
    healthcare_inflation_pct: float = 0.0,
    return_volatility_pct: float = 0.0,
    other_income_monthly: float = 0.0,
    rsu_vest_tax_rate_pct: float = 0.0,
    guardrail_cut_pct: float = 0.0,
) -> dict:
    resp = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": annual_return_pct,
            "inflation_pct": inflation_pct,
            "state_tax_rate_pct": state_tax_rate_pct,
            "capital_gains_tax_rate_pct": capital_gains_tax_rate_pct,
            "taxable_cost_basis_pct": taxable_cost_basis_pct,
            "healthcare_inflation_pct": healthcare_inflation_pct,
            "return_volatility_pct": return_volatility_pct,
            "retirement_spending_monthly": retirement_spending_monthly,
            "other_income_monthly": other_income_monthly,
            "rsu_vest_tax_rate_pct": rsu_vest_tax_rate_pct,
            "guardrail_cut_pct": guardrail_cut_pct,
            "people": people,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# Criterion 1: Auth, empty state, and query parameter validation
# ---------------------------------------------------------------------------


def test_c1_unauthenticated_solver_returns_401(client):
    client.cookies.clear()
    resp = client.get("/api/retirement/solver")
    assert resp.status_code == 401


def test_c1_empty_plan_returns_200_null(client):
    resp = client.get("/api/retirement/solver")
    assert resp.status_code == 200
    assert resp.json() is None


def test_c1_invalid_query_parameters_return_400(client):
    y = _current_year()
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=1000.0,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 60,
                "retirement_age": 60,
                "life_expectancy": 70,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
    )

    for bad_target in (65, 83, 100):
        resp = client.get(f"/api/retirement/solver?target_success_pct={bad_target}")
        assert resp.status_code == 400, f"Expected 400 for target_success_pct={bad_target}"

    for bad_legacy in (-1, -0.01):
        resp = client.get(f"/api/retirement/solver?min_legacy_real={bad_legacy}")
        assert resp.status_code == 400, f"Expected 400 for min_legacy_real={bad_legacy}"


# ---------------------------------------------------------------------------
# Criterion 2: Single-person deterministic safe spending, sensitivity curve,
#              legacy floor, and unreachable legacy floor
# ---------------------------------------------------------------------------


def test_c2_single_person_deterministic_safe_spending_and_legacy_floor(client):
    y = _current_year()
    _create_brokerage_with_balance(client, year=y, balance=124000.0, owner="Shaka")
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=1500.0,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 60,
                "retirement_age": 60,
                "life_expectancy": 70,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
    )

    # Defaults: target_success_pct=85, min_legacy_real=0
    resp = client.get("/api/retirement/solver")
    assert resp.status_code == 200
    data = resp.json()
    assert data is not None
    assert data["target_success_pct"] == 85
    assert data["allowed_targets"] == [70, 75, 80, 85, 90, 95]
    assert data["min_legacy_real"] == 0.0
    assert data["mc_runs"] == 1
    assert data["spending_step"] == 50
    assert data["drawdown_configured"] is True
    assert data["has_drawdown_years"] is True
    assert data["current_plan"]["success_pct"] == 0.0

    safe = data["safe_spending"]
    assert safe["status"] == "ok"
    assert safe["monthly_amount"] == 1000.0
    assert safe["annual_amount"] == 12000.0
    assert safe["achieved_success_pct"] == 100.0
    assert safe["delta_vs_current"] == -500.0

    curve = data["sensitivity_curve"]
    assert [row["target_success_pct"] for row in curve] == [75, 80, 85, 90, 95]
    for row in curve:
        assert row["status"] == "ok"
        assert row["monthly_amount"] == 1000.0
        assert row["annual_amount"] == 12000.0
        assert row["achieved_success_pct"] == 100.0
        assert row["delta_vs_current"] == -500.0
        assert row["is_selected_target"] is (row["target_success_pct"] == 85)

    # Single-person plan also verifies Criterion 5's single-person rule:
    assert len(data["earliest_retirement"]["individual"]) == 1
    assert data["earliest_retirement"]["joint"] is None

    # With min_legacy_real=30000 -> ($124,000 - $30,000) / 120 = $783.33 -> $750
    resp_leg = client.get("/api/retirement/solver?min_legacy_real=30000")
    assert resp_leg.status_code == 200
    safe_leg = resp_leg.json()["safe_spending"]
    assert safe_leg["status"] == "ok"
    assert safe_leg["monthly_amount"] == 750.0
    assert safe_leg["annual_amount"] == 9000.0
    assert safe_leg["achieved_success_pct"] == 100.0
    assert safe_leg["delta_vs_current"] == -750.0

    # With min_legacy_real=200000 -> unreachable even at $0/mo
    resp_unreach = client.get("/api/retirement/solver?min_legacy_real=200000")
    assert resp_unreach.status_code == 200
    safe_unreach = resp_unreach.json()["safe_spending"]
    assert safe_unreach["status"] == "unreachable"
    assert safe_unreach["monthly_amount"] is None
    assert safe_unreach["annual_amount"] is None
    assert safe_unreach["delta_vs_current"] is None
    assert safe_unreach["achieved_success_pct"] == 0.0


# ---------------------------------------------------------------------------
# Criterion 3: Pre-Medicare healthcare deducts before age 65 for both
#              safe spending and earliest retirement age
# ---------------------------------------------------------------------------


def test_c3_pre_medicare_healthcare_interaction(client):
    y = _current_year()
    _create_brokerage_with_balance(client, year=y, balance=200000.0, owner="Shaka")

    # Without pre-Medicare health cost
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=1000.0,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 55,
                "retirement_age": 60,
                "life_expectancy": 70,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
    )
    resp_zero = client.get("/api/retirement/solver")
    assert resp_zero.status_code == 200
    d_zero = resp_zero.json()
    assert d_zero["pre_medicare_health_active"] is False
    assert d_zero["safe_spending"]["monthly_amount"] == 1650.0

    indiv_zero = d_zero["earliest_retirement"]["individual"][0]
    assert indiv_zero["status"] == "ok"
    assert indiv_zero["earliest_age"] == 55
    assert indiv_zero["earliest_year"] == y
    assert indiv_zero["delta_years"] == -5
    assert indiv_zero["achieved_success_pct"] == 100.0

    # Re-save with pre_medicare_health_monthly=1000
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=1000.0,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 55,
                "retirement_age": 60,
                "life_expectancy": 70,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 1000.0,
            }
        ],
    )
    resp_hc = client.get("/api/retirement/solver")
    assert resp_hc.status_code == 200
    d_hc = resp_hc.json()
    assert d_hc["pre_medicare_health_active"] is True
    assert d_hc["safe_spending"]["monthly_amount"] == 1250.0

    indiv_hc = d_hc["earliest_retirement"]["individual"][0]
    assert indiv_hc["status"] == "ok"
    assert indiv_hc["earliest_age"] == 59
    assert indiv_hc["earliest_year"] == y + 4
    assert indiv_hc["delta_years"] == -1
    assert indiv_hc["achieved_success_pct"] == 100.0


# ---------------------------------------------------------------------------
# Criterion 4: Saved unvested RSU equity grants stay intact when solving
#              earlier retirement ages
# ---------------------------------------------------------------------------


def test_c4_unvested_rsu_grants_preserved(client, db_conn):
    y = _current_year()
    acct = _create_brokerage_with_balance(client, year=y, balance=100000.0, owner="Shaka")
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=1000.0,
        rsu_vest_tax_rate_pct=40.0,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 55,
                "retirement_age": 60,
                "life_expectancy": 70,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
    )

    resp_no_rsu = client.get("/api/retirement/solver")
    assert resp_no_rsu.status_code == 200
    d_no_rsu = resp_no_rsu.json()
    assert d_no_rsu["safe_spending"]["monthly_amount"] == 800.0
    indiv_no_rsu = d_no_rsu["earliest_retirement"]["individual"][0]
    assert indiv_no_rsu["status"] == "ok"
    assert indiv_no_rsu["earliest_age"] == 62
    assert indiv_no_rsu["delta_years"] == 2

    # Insert unvested equity grant ($100k gross -> $60k after 40% vest tax in Y + 3)
    db_conn.execute(
        """INSERT INTO equity_grants (account_id, award_year, grant_price, vested_quantity,
               unvested_quantity, current_value, next_vest_date, as_of_date)
           VALUES (?, ?, 100, 0, 1000, 100000, ?, ?)""",
        (acct["id"], y - 1, f"{y + 3}-03-15", f"{y}-01-01"),
    )
    db_conn.commit()

    resp_rsu = client.get("/api/retirement/solver")
    assert resp_rsu.status_code == 200
    d_rsu = resp_rsu.json()
    assert d_rsu["rsu_vests_preserved"] is True
    assert d_rsu["safe_spending"]["monthly_amount"] == 1300.0

    indiv_rsu = d_rsu["earliest_retirement"]["individual"][0]
    assert indiv_rsu["status"] == "ok"
    assert indiv_rsu["earliest_age"] == 57
    assert indiv_rsu["earliest_year"] == y + 2
    assert indiv_rsu["delta_years"] == -3
    assert indiv_rsu["achieved_success_pct"] == 100.0


def test_c4_unvested_rsu_grant_direct_solve(client, db_conn):
    y = _current_year()
    acct = _create_brokerage_with_balance(client, year=y, balance=100000.0, owner="Shaka")
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=1000.0,
        rsu_vest_tax_rate_pct=40.0,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 55,
                "retirement_age": 60,
                "life_expectancy": 70,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
    )
    db_conn.execute(
        """INSERT INTO equity_grants (account_id, award_year, grant_price, vested_quantity,
               unvested_quantity, current_value, next_vest_date, as_of_date)
           VALUES (?, ?, 100, 0, 1000, 100000, ?, ?)""",
        (acct["id"], y - 1, f"{y + 3}-03-15", f"{y}-01-01"),
    )
    db_conn.commit()

    resp_rsu = client.get("/api/retirement/solver")
    assert resp_rsu.status_code == 200
    d_rsu = resp_rsu.json()
    assert d_rsu["rsu_vests_preserved"] is True
    assert d_rsu["safe_spending"]["monthly_amount"] == 1300.0
    indiv_rsu = d_rsu["earliest_retirement"]["individual"][0]
    assert indiv_rsu["status"] == "ok"
    assert indiv_rsu["earliest_age"] == 57
    assert indiv_rsu["earliest_year"] == y + 2
    assert indiv_rsu["delta_years"] == -3
    assert indiv_rsu["achieved_success_pct"] == 100.0


# ---------------------------------------------------------------------------
# Criterion 5: Two-person household safe spending, individual ages, and joint
#              retire-together year
# ---------------------------------------------------------------------------


def test_c5_two_person_individual_and_joint_solver(client):
    y = _current_year()
    _create_brokerage_with_balance(client, year=y, balance=200000.0, owner="Joint")
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=1500.0,
        people=[
            {
                "name": "Alex",
                "birth_year": y - 55,
                "retirement_age": 62,
                "life_expectancy": 75,
                "contrib_taxable_monthly": 1000.0,
                "pre_medicare_health_monthly": 0.0,
            },
            {
                "name": "Sam",
                "birth_year": y - 52,
                "retirement_age": 60,
                "life_expectancy": 75,
                "contrib_taxable_monthly": 500.0,
                "pre_medicare_health_monthly": 0.0,
            },
        ],
    )

    resp = client.get("/api/retirement/solver")
    assert resp.status_code == 200
    data = resp.json()

    assert data["safe_spending"]["monthly_amount"] == 1800.0

    er = data["earliest_retirement"]
    note = er["individual_note"]
    assert isinstance(note, str) and len(note.strip()) > 0
    assert "salary" in note.lower()
    assert "retire" in note.lower()

    indiv = er["individual"]
    assert len(indiv) == 2

    alex, sam = indiv[0], indiv[1]
    assert alex["name"] == "Alex"
    assert alex["status"] == "ok"
    assert alex["earliest_age"] == 57
    assert alex["earliest_year"] == y + 2
    assert alex["delta_years"] == -5
    assert alex["achieved_success_pct"] == 100.0

    assert sam["name"] == "Sam"
    assert sam["status"] == "ok"
    assert sam["earliest_age"] == 53
    assert sam["earliest_year"] == y + 1
    assert sam["delta_years"] == -7
    assert sam["achieved_success_pct"] == 100.0

    joint = er["joint"]
    assert joint is not None
    assert joint["status"] == "ok"
    assert joint["earliest_year"] == y + 6
    assert joint["current_household_retirement_year"] == y + 8
    assert joint["delta_years"] == -2
    assert joint["achieved_success_pct"] == 100.0

    joint_people = {p["name"]: p for p in joint["people"]}
    assert joint_people["Alex"]["earliest_age"] == 61
    assert joint_people["Alex"]["delta_years"] == -1
    assert joint_people["Sam"]["earliest_age"] == 58
    assert joint_people["Sam"]["delta_years"] == -2


# ---------------------------------------------------------------------------
# Criterion 6: Boundary plans — blank spending goal, zero drawdown years,
#              and unreachable earliest retirement
# ---------------------------------------------------------------------------


def test_c6_boundary_blank_spending_goal(client):
    y = _current_year()
    _create_brokerage_with_balance(client, year=y, balance=120000.0, owner="Shaka")
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=None,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 60,
                "retirement_age": 60,
                "life_expectancy": 70,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
    )

    resp = client.get("/api/retirement/solver")
    assert resp.status_code == 200
    data = resp.json()

    assert data["drawdown_configured"] is False
    assert data["has_drawdown_years"] is True
    assert data["current_plan"]["retirement_spending_monthly"] is None
    assert data["current_plan"]["success_pct"] is None
    assert data["current_plan"]["base_success_pct"] is None

    safe = data["safe_spending"]
    assert safe["status"] == "ok"
    assert safe["monthly_amount"] == 1000.0
    assert safe["delta_vs_current"] is None

    assert len(data["sensitivity_curve"]) == 5
    for row in data["sensitivity_curve"]:
        assert row["monthly_amount"] == 1000.0
        assert row["delta_vs_current"] is None

    indiv = data["earliest_retirement"]["individual"][0]
    assert indiv["status"] == "no_spending_goal"
    assert indiv["earliest_age"] is None


def test_c6_boundary_zero_drawdown_years(client):
    y = _current_year()
    _create_brokerage_with_balance(client, year=y, balance=120000.0, owner="Shaka")
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=1000.0,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 60,
                "retirement_age": 70,
                "life_expectancy": 70,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
    )

    resp = client.get("/api/retirement/solver")
    assert resp.status_code == 200
    data = resp.json()

    assert data["drawdown_configured"] is True
    assert data["has_drawdown_years"] is False

    safe = data["safe_spending"]
    assert safe["status"] == "no_drawdown_years"
    assert safe["monthly_amount"] is None

    assert len(data["sensitivity_curve"]) == 5
    for row in data["sensitivity_curve"]:
        assert row["status"] == "no_drawdown_years"
        assert row["monthly_amount"] is None

    indiv = data["earliest_retirement"]["individual"][0]
    assert indiv["status"] == "ok"
    assert indiv["earliest_age"] == 60


def test_c6_boundary_unreachable_earliest_retirement(client):
    y = _current_year()
    _save_deterministic_plan(
        client,
        retirement_spending_monthly=5000.0,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 60,
                "retirement_age": 65,
                "life_expectancy": 70,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
    )

    resp = client.get("/api/retirement/solver")
    assert resp.status_code == 200
    indiv = resp.json()["earliest_retirement"]["individual"][0]
    assert indiv["status"] == "unreachable"
    assert indiv["earliest_age"] is None


# ---------------------------------------------------------------------------
# Criterion 7: Seeded demo household Monte Carlo solver & Apply-to-Plan parity
# ---------------------------------------------------------------------------


def _resave_retirement_spending(client, base_ret: dict, monthly_spending: float) -> dict:
    raw_assumptions = dict(base_ret["assumptions"]) if "assumptions" in base_ret else dict(base_ret)
    raw_people = base_ret.get("people") or raw_assumptions.get("people", [])
    update_payload = {
        k: v
        for k, v in raw_assumptions.items()
        if k
        not in {
            "id",
            "updated_at",
            "projection",
            "monte_carlo",
            "summary",
            "people",
        }
    }
    update_payload["people"] = [
        {k: v for k, v in p.items() if k not in {"id", "sort_order"}} for p in raw_people
    ]
    update_payload["retirement_spending_monthly"] = monthly_spending

    save_resp = client.post("/api/retirement", json=update_payload)
    assert save_resp.status_code == 200, save_resp.text
    saved_body = save_resp.json()
    return (
        saved_body
        if isinstance(saved_body, dict) and "monte_carlo" in saved_body
        else client.get("/api/retirement").json()
    )


def test_c7_demo_seed_solver_targets_and_legacy(client):
    from scripts.seed_demo_db import seed

    y = _current_year()
    seed(client)

    base_ret_resp = client.get("/api/retirement")
    assert base_ret_resp.status_code == 200
    base_ret = base_ret_resp.json()
    assert base_ret["monte_carlo"]["success_pct"] == 53.6

    # Repeat call determinism
    r1 = client.get("/api/retirement/solver")
    r2 = client.get("/api/retirement/solver")
    assert r1.status_code == 200
    assert r2.status_code == 200
    d1 = r1.json()
    assert d1 == r2.json()
    assert d1["mc_runs"] == 1000

    # Default target_success_pct=85, min_legacy_real=0
    assert d1["current_plan"]["retirement_spending_monthly"] == 9000.0
    assert d1["current_plan"]["success_pct"] == 53.6
    assert d1["current_plan"]["base_success_pct"] == 53.6

    safe = d1["safe_spending"]
    assert safe["status"] == "ok"
    assert safe["monthly_amount"] == 6800.0
    assert safe["annual_amount"] == 81600.0
    assert safe["achieved_success_pct"] == 85.3
    assert safe["delta_vs_current"] == -2200.0

    curve_tuples = [
        (
            row["target_success_pct"],
            row["monthly_amount"],
            row["achieved_success_pct"],
            row["delta_vs_current"],
        )
        for row in d1["sensitivity_curve"]
    ]
    assert curve_tuples == [
        (75, 7450.0, 75.5, -1550.0),
        (80, 7150.0, 80.0, -1850.0),
        (85, 6800.0, 85.3, -2200.0),
        (90, 6400.0, 90.3, -2600.0),
        (95, 5950.0, 95.1, -3050.0),
    ]
    assert [row["is_selected_target"] for row in d1["sensitivity_curve"]] == [
        False,
        False,
        True,
        False,
        False,
    ]

    indiv_by_name = {p["name"]: p for p in d1["earliest_retirement"]["individual"]}
    assert indiv_by_name["Alex"]["earliest_age"] == 65
    assert indiv_by_name["Alex"]["earliest_year"] == y + 15
    assert indiv_by_name["Alex"]["delta_years"] == 7
    assert indiv_by_name["Alex"]["achieved_success_pct"] == 86.9

    assert indiv_by_name["Sam"]["earliest_age"] == 62
    assert indiv_by_name["Sam"]["earliest_year"] == y + 15
    assert indiv_by_name["Sam"]["delta_years"] == 6
    assert indiv_by_name["Sam"]["achieved_success_pct"] == 85.3

    joint = d1["earliest_retirement"]["joint"]
    assert joint["earliest_year"] == y + 15
    assert joint["current_household_retirement_year"] == y + 9
    assert joint["delta_years"] == 6
    assert joint["achieved_success_pct"] == 87.3
    joint_by_name = {p["name"]: p for p in joint["people"]}
    assert joint_by_name["Alex"]["earliest_age"] == 65
    assert joint_by_name["Alex"]["delta_years"] == 7
    assert joint_by_name["Sam"]["earliest_age"] == 62
    assert joint_by_name["Sam"]["delta_years"] == 6

    # target_success_pct=70 & min_legacy_real=0
    r70 = client.get("/api/retirement/solver?target_success_pct=70&min_legacy_real=0")
    assert r70.status_code == 200
    d70 = r70.json()
    assert d70["safe_spending"]["monthly_amount"] == 7750.0
    assert d70["safe_spending"]["achieved_success_pct"] == 70.2
    assert d70["safe_spending"]["delta_vs_current"] == -1250.0
    assert len(d70["sensitivity_curve"]) == 5
    assert all(row["is_selected_target"] is False for row in d70["sensitivity_curve"])

    indiv70 = {p["name"]: p for p in d70["earliest_retirement"]["individual"]}
    assert indiv70["Alex"]["earliest_age"] == 62
    assert indiv70["Alex"]["achieved_success_pct"] == 72.4
    assert indiv70["Sam"]["earliest_age"] == 59
    assert indiv70["Sam"]["achieved_success_pct"] == 70.5

    joint70 = d70["earliest_retirement"]["joint"]
    assert joint70["earliest_year"] == y + 12
    assert joint70["achieved_success_pct"] == 73.3
    joint70_people = {p["name"]: p for p in joint70["people"]}
    assert joint70_people["Alex"]["earliest_age"] == 62
    assert joint70_people["Sam"]["earliest_age"] == 59

    # target_success_pct=85 & min_legacy_real=250000
    r_leg = client.get("/api/retirement/solver?target_success_pct=85&min_legacy_real=250000")
    assert r_leg.status_code == 200
    d_leg = r_leg.json()
    assert d_leg["current_plan"]["base_success_pct"] == 53.6
    assert d_leg["current_plan"]["success_pct"] == 50.4
    assert d_leg["safe_spending"]["monthly_amount"] == 6450.0
    assert d_leg["safe_spending"]["achieved_success_pct"] == 85.2
    assert d_leg["safe_spending"]["delta_vs_current"] == -2550.0
    assert [row["monthly_amount"] for row in d_leg["sensitivity_curve"]] == [
        7150.0,
        6800.0,
        6450.0,
        6000.0,
        5600.0,
    ]

    indiv_leg = {p["name"]: p for p in d_leg["earliest_retirement"]["individual"]}
    assert indiv_leg["Alex"]["earliest_age"] == 66
    assert indiv_leg["Alex"]["achieved_success_pct"] == 86.7
    assert indiv_leg["Sam"]["earliest_age"] == 64
    assert indiv_leg["Sam"]["achieved_success_pct"] == 87.3

    joint_leg = d_leg["earliest_retirement"]["joint"]
    assert joint_leg["earliest_year"] == y + 16
    assert joint_leg["achieved_success_pct"] == 87.2
    joint_leg_people = {p["name"]: p for p in joint_leg["people"]}
    assert joint_leg_people["Alex"]["earliest_age"] == 66
    assert joint_leg_people["Sam"]["earliest_age"] == 63

    after_ret = _resave_retirement_spending(client, base_ret, 6800.0)
    assert after_ret["monte_carlo"]["success_pct"] == 85.3
    assert after_ret["monte_carlo"]["success_pct"] == safe["achieved_success_pct"]


def test_c7_demo_seed_apply_to_plan_parity(client):
    from scripts.seed_demo_db import seed

    seed(client)
    base_ret = client.get("/api/retirement").json()
    after_ret = _resave_retirement_spending(client, base_ret, 6800.0)
    assert after_ret["monte_carlo"]["success_pct"] == 85.3

    solver_resp = client.get("/api/retirement/solver")
    assert solver_resp.status_code == 200
    solver_after = solver_resp.json()
    assert solver_after["current_plan"]["retirement_spending_monthly"] == 6800.0
    assert solver_after["current_plan"]["success_pct"] == 85.3
    assert solver_after["safe_spending"]["monthly_amount"] == 6800.0
    assert solver_after["safe_spending"]["achieved_success_pct"] == 85.3
    assert solver_after["safe_spending"]["delta_vs_current"] == 0.0


# ---------------------------------------------------------------------------
# Criterion 8: GET / HTML & inline script contract
# ---------------------------------------------------------------------------


_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


class _RetirementSolverHTMLInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack: list[tuple[str, str | None, set[str]]] = []
        self.seq = 0
        self.tab_retirement_order: dict[str, int] = {}
        self.solver_card_elements: dict[str, dict] = {}
        self.target_options: list[tuple[str, bool, str]] = []
        self._in_target_option: dict | None = None
        self._in_script = False
        self._script_buf: list[str] = []
        self.scripts: list[str] = []
        self.external_urls: list[tuple[str, str]] = []

    def _ancestor_ids(self) -> set[str]:
        return {el_id for _, el_id, _ in self.stack if el_id}

    def _solver_card_ancestor_classes(self) -> set[str]:
        classes: set[str] = set()
        inside_solver = False
        for _, el_id, el_classes in self.stack:
            if inside_solver:
                classes.update(el_classes)
            if el_id == "ret-solver-card":
                inside_solver = True
        return classes

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.seq += 1
        attr_map = dict(attrs)
        el_id = attr_map.get("id")
        el_classes = set((attr_map.get("class") or "").split())

        if tag in ("script", "link", "img"):
            for attr_name in ("src", "href"):
                url = (attr_map.get(attr_name) or "").strip()
                if url.startswith(("http://", "https://", "//")):
                    self.external_urls.append((tag, url))

        ancestors = self._ancestor_ids()
        if "tab-retirement" in ancestors and el_id:
            self.tab_retirement_order[el_id] = self.seq

        if "ret-solver-card" in ancestors and el_id:
            self.solver_card_elements[el_id] = {
                "tag": tag,
                "attrs": attr_map,
                "classes": el_classes,
                "ancestor_classes_in_card": self._solver_card_ancestor_classes(),
            }

        if tag == "option" and "ret-solver-target" in ancestors:
            self._in_target_option = {
                "value": attr_map.get("value"),
                "selected": any(k == "selected" for k, _ in attrs),
                "text": [],
            }

        if tag == "script":
            self._in_script = True
            self._script_buf = []

        if tag not in _VOID_TAGS:
            self.stack.append((tag, el_id, el_classes))

    def handle_endtag(self, tag: str) -> None:
        if tag == "option" and self._in_target_option is not None:
            raw_text = "".join(self._in_target_option["text"]).strip()
            val = self._in_target_option["value"]
            if val is None:
                val = raw_text.rstrip("%").strip()
            self.target_options.append((val, self._in_target_option["selected"], raw_text))
            self._in_target_option = None

        if tag == "script" and self._in_script:
            self.scripts.append("".join(self._script_buf))
            self._in_script = False
            self._script_buf = []

        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx][0] == tag:
                del self.stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._in_target_option is not None:
            self._in_target_option["text"].append(data)
        if self._in_script:
            self._script_buf.append(data)


def test_c8_get_index_html_and_inline_script_contract(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    inspector = _RetirementSolverHTMLInspector()
    inspector.feed(html)

    # No external URLs on <script>, <link>, or <img>
    assert inspector.external_urls == []

    # Read-first card order inside <section id="tab-retirement">
    order = inspector.tab_retirement_order
    for required_id in (
        "ret-pattern-card",
        "retirement-form",
        "ret-income-tax-card",
        "ret-stress-card",
        "ret-solver-card",
    ):
        assert required_id in order, f"Missing #{required_id} inside #tab-retirement"

    assert order["ret-pattern-card"] < order["ret-solver-card"] < order["retirement-form"]
    assert order["ret-income-tax-card"] < order["ret-stress-card"]

    # Elements inside #ret-solver-card
    elems = inspector.solver_card_elements
    for required_id in (
        "ret-solver-target",
        "ret-solver-legacy",
        "ret-solver-recalc-btn",
        "ret-solver-empty",
        "ret-solver-content",
        "ret-solver-kpis",
        "ret-solver-assumptions-note",
        "retirement-solver-chart",
        "ret-solver-table",
    ):
        assert required_id in elems, f"Missing #{required_id} inside #ret-solver-card"

    assert elems["ret-solver-target"]["tag"] == "select"
    assert [(val, sel) for val, sel, _ in inspector.target_options] == [
        ("70", False),
        ("75", False),
        ("80", False),
        ("85", True),
        ("90", False),
        ("95", False),
    ]

    legacy_input = elems["ret-solver-legacy"]
    assert legacy_input["tag"] == "input"
    assert legacy_input["attrs"].get("type") == "number"
    assert legacy_input["attrs"].get("min") == "0"

    assert "chart-scroll-wrap" in elems["retirement-solver-chart"]["ancestor_classes_in_card"]
    assert "ret-solver-table-wrap" in elems["ret-solver-table"]["ancestor_classes_in_card"]

    # Inline script fetches /api/retirement/solver, uses formatWholeMoney and tabular-nums,
    # and never concatenates hardcoded '$' onto raw numbers in solver rendering.
    inline_js = "\n".join(inspector.scripts)
    assert "/api/retirement/solver" in inline_js

    js_lines = inline_js.splitlines()
    solver_line_indices = [
        idx
        for idx, line in enumerate(js_lines)
        if "/api/retirement/solver" in line
        or "ret-solver-" in line
        or "retirement-solver-chart" in line
        or "safe_spending" in line
        or "sensitivity_curve" in line
    ]
    assert solver_line_indices, "Expected solver logic in inline script"

    solver_window_lines: list[str] = []
    seen_indices: set[int] = set()
    for anchor in solver_line_indices:
        for idx in range(max(0, anchor - 20), min(len(js_lines), anchor + 21)):
            if idx not in seen_indices:
                seen_indices.add(idx)
                solver_window_lines.append(js_lines[idx])
    solver_js_excerpt = "\n".join(solver_window_lines)

    assert "formatWholeMoney" in solver_js_excerpt
    assert "tabular-nums" in solver_js_excerpt or "tabular-nums" in html

    for line in solver_window_lines:
        if any(
            token in line
            for token in (
                "safe_spending",
                "monthly_amount",
                "annual_amount",
                "delta_vs_current",
                "min_legacy_real",
                "sensitivity_curve",
            )
        ):
            assert not re.search(r"""['"]\$['"]\s*\+""", line), (
                f"Hardcoded '$' concatenation in solver line: {line}"
            )
            assert "$${" not in line, f"Hardcoded '$${{...}}' in solver line: {line}"
