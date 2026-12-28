"""Regression tests for retirement solver boundary and rounding invariants."""

from __future__ import annotations

from datetime import datetime, timezone

from backend.main import SOLVER_ALLOWED_TARGETS, _needed_successes


def _save_plan(client, *, people: list[dict], spending: float | None = 1000.0) -> None:
    resp = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "taxable_cost_basis_pct": 100.0,
            "healthcare_inflation_pct": 0.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": spending,
            "other_income_monthly": 0.0,
            "rsu_vest_tax_rate_pct": 0.0,
            "guardrail_cut_pct": 0.0,
            "people": people,
        },
    )
    assert resp.status_code == 200, resp.text


def _add_brokerage(client, year: int, balance: float, owner: str = "Shaka") -> None:
    acct = client.post(
        "/api/accounts",
        json={
            "name": f"{owner} Brokerage",
            "type": "investment",
            "tax_treatment": "taxable",
            "owner": owner,
        },
    )
    assert acct.status_code in (200, 201), acct.text
    nw = client.post(
        "/api/networth",
        json={
            "month": f"{year}-11",
            "account_id": acct.json()["id"],
            "balance": balance,
        },
    )
    assert nw.status_code in (200, 201), nw.text


def test_solver_rejects_non_finite_min_legacy_real(client):
    y = datetime.now(timezone.utc).year
    _save_plan(
        client,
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
    for bad in ("nan", "inf", "-inf"):
        resp = client.get(f"/api/retirement/solver?min_legacy_real={bad}")
        assert resp.status_code == 400


def test_solver_zero_projection_years_and_past_life_expectancy(client):
    y = datetime.now(timezone.utc).year
    _add_brokerage(client, y, 50000.0)
    _save_plan(
        client,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 80,
                "retirement_age": 65,
                "life_expectancy": 80,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
    )
    resp = client.get("/api/retirement/solver")
    assert resp.status_code == 200
    data = resp.json()
    assert data["has_drawdown_years"] is False
    assert data["safe_spending"]["status"] == "no_drawdown_years"
    assert data["earliest_retirement"]["individual"][0]["status"] == "unreachable"
    assert data["earliest_retirement"]["individual"][0]["earliest_age"] is None


def test_solver_joint_unreachable_when_one_spouse_at_life_expectancy(client):
    y = datetime.now(timezone.utc).year
    _add_brokerage(client, y, 500000.0, owner="Joint")
    _save_plan(
        client,
        spending=1000.0,
        people=[
            {
                "name": "Alex",
                "birth_year": y - 80,
                "retirement_age": 65,
                "life_expectancy": 80,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            },
            {
                "name": "Sam",
                "birth_year": y - 55,
                "retirement_age": 65,
                "life_expectancy": 85,
                "contrib_taxable_monthly": 0.0,
                "pre_medicare_health_monthly": 0.0,
            },
        ],
    )
    resp = client.get("/api/retirement/solver")
    assert resp.status_code == 200
    data = resp.json()
    indiv = {p["name"]: p for p in data["earliest_retirement"]["individual"]}
    assert indiv["Alex"]["status"] == "unreachable"
    assert indiv["Sam"]["status"] == "ok"
    assert data["earliest_retirement"]["joint"]["status"] == "unreachable"


def test_solver_caps_safe_spending_at_max_step_ceiling(client):
    y = datetime.now(timezone.utc).year
    _add_brokerage(client, y, 500_000_000.0)
    _save_plan(
        client,
        spending=5000.0,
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
    assert data["safe_spending"]["status"] == "ok"
    assert data["safe_spending"]["monthly_amount"] == 1_000_000.0
    assert all(pt["monthly_amount"] == 1_000_000.0 for pt in data["sensitivity_curve"])


def test_needed_successes_matches_rounded_pct_threshold():
    for mc_runs in (1, 1000):
        for target in SOLVER_ALLOWED_TARGETS:
            needed = _needed_successes(mc_runs, target)
            assert round(100.0 * needed / mc_runs, 1) >= target
            if needed > 0:
                assert round(100.0 * (needed - 1) / mc_runs, 1) < target
