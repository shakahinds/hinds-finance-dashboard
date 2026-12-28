"""Regression tests for retirement life events API."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    "payload",
    [
        {"amount": None},
        {"start_year": None},
        {"direction": None},
        {"name": None},
        {"inflation_adjusted": None},
        {"tax_mode": None},
        {"use_529_first": None},
        {"enabled": None},
    ],
)
def test_patch_life_event_rejects_null_for_non_nullable_fields(
    client: TestClient, payload: dict
) -> None:
    y = datetime.now(timezone.utc).year
    created = client.post(
        "/api/retirement/life-events",
        json={
            "name": "College",
            "preset": "college",
            "direction": "outflow",
            "amount": 40000,
            "start_year": y + 2,
            "end_year": y + 5,
            "use_529_first": True,
        },
    )
    assert created.status_code == 200, created.text
    event_id = created.json()["id"]

    resp = client.patch(f"/api/retirement/life-events/{event_id}", json=payload)
    assert resp.status_code == 422, (
        f"Expected 422 for {payload}, got {resp.status_code}: {resp.text}"
    )


def test_patch_life_event_end_year_null_resets_to_start_year(client: TestClient) -> None:
    y = datetime.now(timezone.utc).year
    created = client.post(
        "/api/retirement/life-events",
        json={
            "name": "College",
            "preset": "college",
            "direction": "outflow",
            "amount": 35000,
            "start_year": y + 3,
            "end_year": y + 6,
            "use_529_first": True,
        },
    )
    assert created.status_code == 200, created.text
    event_id = created.json()["id"]

    patched = client.patch(f"/api/retirement/life-events/{event_id}", json={"end_year": None})
    assert patched.status_code == 200, patched.text
    assert patched.json()["end_year"] == y + 3


def test_mc_only_parity_and_cache_isolation_with_life_events_and_529() -> None:
    from backend.main import compute_projection, run_monte_carlo

    base = dict(
        people=[
            {
                "name": "Shaka",
                "birth_year": 1966,
                "retirement_age": 60,
                "life_expectancy": 72,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 0.0,
                "contrib_taxable_monthly": 0.0,
                "ss_claim_age": 67,
                "ss_monthly_benefit": 2500.0,
                "pre_medicare_health_monthly": 500.0,
            }
        ],
        pretax_by_person={"Shaka": 400_000.0},
        roth_by_person={"Shaka": 150_000.0},
        taxable_total=300_000.0,
        this_year=2026,
        annual_return_pct=6.0,
        inflation_pct=2.5,
        retirement_spending_monthly=5000.0,
        other_income_monthly=0.0,
        state_tax_rate_pct=5.0,
        heir_tax_rate_pct=22.0,
        capital_gains_tax_rate_pct=15.0,
        taxable_cost_basis_pct=70.0,
        healthcare_inflation_pct=5.0,
        roth_conversion_strategy="fill_bracket",
        roth_conversion_bracket_pct=12,
        education_529_total=60_000.0,
        life_events=[
            {
                "id": 1,
                "name": "College",
                "preset": "college",
                "direction": "outflow",
                "amount": 40_000.0,
                "start_year": 2027,
                "end_year": 2028,
                "inflation_adjusted": True,
                "tax_mode": "tax_free",
                "tax_rate_override_pct": None,
                "use_529_first": True,
                "enabled": True,
            },
            {
                "id": 2,
                "name": "Part-Time Work",
                "preset": "part_time_work",
                "direction": "inflow",
                "amount": 30_000.0,
                "start_year": 2028,
                "end_year": 2030,
                "inflation_adjusted": True,
                "tax_mode": "ordinary_income",
                "tax_rate_override_pct": None,
                "use_529_first": False,
                "enabled": True,
            },
            {
                "id": 3,
                "name": "Home Sale",
                "preset": "home_sale",
                "direction": "inflow",
                "amount": 250_000.0,
                "start_year": 2031,
                "end_year": 2031,
                "inflation_adjusted": False,
                "tax_mode": "capital_gains",
                "tax_rate_override_pct": 10.0,
                "use_529_first": False,
                "enabled": True,
            },
        ],
    )
    full_rows = compute_projection(**base)
    mc_rows = compute_projection(**base, mc_only=True)
    assert len(mc_rows) == len(full_rows)
    for full, (yr, bal_real, has_sf) in zip(full_rows, mc_rows):
        assert yr == full["year"]
        assert bal_real == full["balance_real"]
        assert has_sf is (full["shortfall"] > 0)

    years = len(full_rows) - 1
    mc_with_529 = run_monte_carlo(base, years=years, mean_return_pct=6.0, volatility_pct=0.0)
    mc_without_529 = run_monte_carlo(
        {**base, "education_529_total": 0.0}, years=years, mean_return_pct=6.0, volatility_pct=0.0
    )
    mc_different_event = run_monte_carlo(
        {
            **base,
            "life_events": [
                {**base["life_events"][0], "amount": 80_000.0},
                *base["life_events"][1:],
            ],
        },
        years=years,
        mean_return_pct=6.0,
        volatility_pct=0.0,
    )
    assert mc_with_529["bands_real"][-1]["p50"] > mc_without_529["bands_real"][-1]["p50"]
    assert mc_different_event["bands_real"][-1]["p50"] < mc_with_529["bands_real"][-1]["p50"]
