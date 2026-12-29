"""Reviewer regression tests for Spec 005 net rental income in retirement."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from backend.main import compute_projection, run_monte_carlo


def _now_parts() -> tuple[int, str]:
    now = datetime.now(timezone.utc)
    return now.year, now.strftime("%Y-%m")


def test_mc_only_parity_and_cache_isolation_with_rental_income() -> None:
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
        taxable_total=450_000.0,
        this_year=2026,
        annual_return_pct=5.0,
        inflation_pct=2.5,
        retirement_spending_monthly=5000.0,
        other_income_monthly=0.0,
        state_tax_rate_pct=5.0,
        heir_tax_rate_pct=22.0,
        capital_gains_tax_rate_pct=15.0,
        taxable_cost_basis_pct=80.0,
        healthcare_inflation_pct=5.0,
        roth_conversion_strategy="fill_bracket",
        roth_conversion_bracket_pct=12,
        rental_income_annual=18_000.0,
        rental_income_growth_pct=None,
        rental_taxable_pct=50.0,
        rental_income_end_age=68,
        annual_inflations=[5.5] * 6 + [2.5] * 6,
    )
    full_rows = compute_projection(**base)
    mc_rows = compute_projection(**base, mc_only=True)
    assert len(mc_rows) == len(full_rows)
    for full, (yr, bal_real, has_sf) in zip(full_rows, mc_rows):
        assert yr == full["year"]
        assert bal_real == full["balance_real"]
        assert has_sf is (full["shortfall"] > 0)

    # Monte Carlo cache keys must distinguish rental parameters
    mc_50 = run_monte_carlo(base, years=len(full_rows) - 1, mean_return_pct=5.0, volatility_pct=0.0)
    mc_100 = run_monte_carlo(
        {**base, "rental_taxable_pct": 100.0},
        years=len(full_rows) - 1,
        mean_return_pct=5.0,
        volatility_pct=0.0,
    )
    mc_fixed_growth = run_monte_carlo(
        {**base, "rental_income_growth_pct": 0.0},
        years=len(full_rows) - 1,
        mean_return_pct=5.0,
        volatility_pct=0.0,
    )
    assert mc_50["bands_real"][-1]["p50"] > mc_100["bands_real"][-1]["p50"]
    assert mc_50["bands_real"][-1]["p50"] > mc_fixed_growth["bands_real"][-1]["p50"]


def test_rental_surplus_reinvests_in_taxable_and_high_inflation_tracks_growth() -> None:
    # Surplus rental cash flow (rental > need + taxes) must flow into taxable & basis
    rows = compute_projection(
        people=[
            {
                "name": "Shaka",
                "birth_year": 1966,
                "retirement_age": 60,
                "life_expectancy": 62,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 0.0,
                "contrib_taxable_monthly": 0.0,
                "ss_claim_age": None,
                "ss_monthly_benefit": 0.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
        pretax_by_person={"Shaka": 0.0},
        roth_by_person={"Shaka": 0.0},
        taxable_total=10_000.0,
        this_year=2026,
        annual_return_pct=0.0,
        inflation_pct=2.0,
        retirement_spending_monthly=1000.0,  # $12,000/yr
        state_tax_rate_pct=0.0,
        taxable_cost_basis_pct=100.0,
        rental_income_annual=20_000.0,
        rental_taxable_pct=0.0,
        taxable_dividend_yield_pct=0.0,
    )
    assert rows[1]["rental_income"] == pytest.approx(20_000.0)
    assert rows[1]["withdrawal_taxable"] == pytest.approx(0.0)
    assert rows[1]["taxable_balance"] == pytest.approx(18_000.0)
    assert rows[1]["taxable_basis"] == pytest.approx(18_000.0)
    assert rows[1]["total_spendable_income"] - rows[1]["total_outflow"] == pytest.approx(8_000.0)

    # Under High Inflation (annual_inflations), growth=None tracks stressed inflation while 0.0 stays flat
    stressed = [5.5, 5.5, 5.5]
    r_infl = compute_projection(
        people=[
            {
                "name": "Shaka",
                "birth_year": 1966,
                "retirement_age": 60,
                "life_expectancy": 63,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 0.0,
                "contrib_taxable_monthly": 0.0,
            }
        ],
        pretax_by_person={"Shaka": 0.0},
        roth_by_person={"Shaka": 0.0},
        taxable_total=100_000.0,
        this_year=2026,
        annual_return_pct=0.0,
        inflation_pct=2.0,
        retirement_spending_monthly=1000.0,
        rental_income_annual=10_000.0,
        rental_income_growth_pct=None,
        annual_inflations=stressed,
    )
    r_flat = compute_projection(
        people=[
            {
                "name": "Shaka",
                "birth_year": 1966,
                "retirement_age": 60,
                "life_expectancy": 63,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 0.0,
                "contrib_taxable_monthly": 0.0,
            }
        ],
        pretax_by_person={"Shaka": 0.0},
        roth_by_person={"Shaka": 0.0},
        taxable_total=100_000.0,
        this_year=2026,
        annual_return_pct=0.0,
        inflation_pct=2.0,
        retirement_spending_monthly=1000.0,
        rental_income_annual=10_000.0,
        rental_income_growth_pct=0.0,
        annual_inflations=stressed,
    )
    assert r_infl[2]["rental_income"] == pytest.approx(10_550.0)
    assert r_infl[3]["rental_income"] == pytest.approx(11_130.25)
    assert r_flat[2]["rental_income"] == pytest.approx(10_000.0)
    assert r_flat[3]["rental_income"] == pytest.approx(10_000.0)


def test_assigned_transactions_autolink_disabled_and_pm_mortgage_line(client) -> None:
    _, current_ym = _now_parts()
    chk = client.post(
        "/api/accounts",
        json={"name": "Checking", "type": "checking", "currency": "USD", "owner": "Shaka"},
    ).json()["id"]
    prop_a = client.post(
        "/api/accounts",
        json={"name": "Prop A", "type": "real_estate", "currency": "USD", "owner": "Shaka"},
    ).json()["id"]
    prop_b = client.post(
        "/api/accounts",
        json={"name": "Prop B", "type": "real_estate", "currency": "USD", "owner": "Shaka"},
    ).json()["id"]

    # Disable auto-link on both properties
    for pid in (prop_a, prop_b):
        resp = client.post(
            "/api/rental/config",
            json={"account_id": pid, "monthly_rent": 1000.0, "auto_link_transactions": False},
        )
        assert resp.status_code == 200

    # Unassigned rental transaction must be excluded when all properties disable auto-link
    unassigned_tx = client.post(
        "/api/transactions",
        json={
            "date": f"{current_ym}-10",
            "description": "Unassigned rent",
            "amount": 900.0,
            "category": "Rental Income",
            "account_id": chk,
        },
    ).json()["id"]

    # Explicitly assigned Checking expense to Prop B must count only on Prop B
    assigned_tx = client.post(
        "/api/transactions",
        json={
            "date": f"{current_ym}-12",
            "description": "Prop B repair",
            "amount": -2500.0,
            "category": "Repairs",
            "account_id": chk,
        },
    ).json()["id"]
    assign_resp = client.put(
        f"/api/rental/transactions/{assigned_tx}/property",
        json={"property_account_id": prop_b},
    )
    assert assign_resp.status_code == 200

    # PM statement on Prop A with a mortgage_interest line -> classified as mortgage
    pm_resp = client.post(
        "/api/rental/pm-statements",
        json={
            "account_id": prop_a,
            "month": current_ym,
            "accounting_mode": "gross_statement",
            "auto_reconcile": False,
            "lines": [
                {
                    "description": "Gross Rent",
                    "line_type": "income",
                    "category": "Rental Income",
                    "amount": 1000.0,
                },
                {
                    "description": "Escrow Mortgage Interest",
                    "line_type": "expense",
                    "category": "Other",
                    "schedule_e_line": "mortgage_interest",
                    "amount": 600.0,
                },
            ],
        },
    )
    assert pm_resp.status_code in (200, 201), pm_resp.text

    summary = client.get("/api/retirement/rental-summary").json()
    assert summary["warnings"] == []
    ttm = summary["trailing_12m_actual"]
    # Unassigned $900 excluded; Prop A +1000 income / 600 mortgage; Prop B -2500 opex -> raw -2100, clamped 0
    assert ttm["annual_gross_rent_usd"] == pytest.approx(1000.0)
    assert ttm["annual_operating_expenses_usd"] == pytest.approx(2500.0)
    assert ttm["annual_mortgage_usd"] == pytest.approx(600.0)
    assert ttm["raw_annual_net_usd"] == pytest.approx(-2100.0)
    assert ttm["annual_net_cash_flow_usd"] == pytest.approx(0.0)
    assert ttm["is_clamped"] is True
    assert summary["negative_properties_trailing_12m"] == ["Prop B"]
    assert unassigned_tx > 0


def test_scenario_promote_preserves_rental_assumptions(client) -> None:
    year, current_ym = _now_parts()
    prop_id = client.post(
        "/api/accounts",
        json={"name": "Austin Rental", "type": "real_estate", "currency": "USD", "owner": "Shaka"},
    ).json()["id"]
    client.post(
        "/api/rental/config",
        json={"account_id": prop_id, "monthly_rent": 2000.0, "auto_link_transactions": True},
    )
    br_id = client.post(
        "/api/accounts",
        json={
            "name": "Brokerage",
            "type": "investment",
            "tax_treatment": "taxable",
            "currency": "USD",
            "owner": "Shaka",
        },
    ).json()["id"]
    client.post(
        "/api/networth", json={"month": current_ym, "account_id": br_id, "balance": 200_000.0}
    )

    save_resp = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 5.0,
            "inflation_pct": 2.5,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "taxable_cost_basis_pct": 100.0,
            "healthcare_inflation_pct": 0.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 3000.0,
            "other_income_monthly": 0.0,
            "include_rental_income": True,
            "rental_income_source": "configured_run_rate",
            "rental_income_growth_pct": 3.0,
            "rental_taxable_pct": 60.0,
            "rental_income_end_age": 72,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": year - 60,
                    "retirement_age": 60,
                    "life_expectancy": 75,
                }
            ],
        },
    )
    assert save_resp.status_code == 200, save_resp.text

    scen_resp = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Lower Return",
            "annual_return_pct": 4.0,
            "inflation_pct": 2.5,
            "retirement_spending_monthly": 3000.0,
            "roth_conversion_strategy": "none",
            "roth_conversion_bracket_pct": 22,
            "roth_conversion_annual": 0.0,
            "people_overrides": [{"name": "Shaka", "retirement_age": 60}],
        },
    )
    assert scen_resp.status_code in (200, 201), scen_resp.text
    scen_id = scen_resp.json()["custom_id"]

    promo = client.post(f"/api/retirement/scenarios/{scen_id}/promote")
    assert promo.status_code == 200, promo.text
    pdata = promo.json()
    assert pdata["include_rental_income"] is True
    assert pdata["rental_income_source"] == "configured_run_rate"
    assert pdata["rental_income_growth_pct"] == pytest.approx(3.0)
    assert pdata["rental_taxable_pct"] == pytest.approx(60.0)
    assert pdata["rental_income_end_age"] == 72
    assert pdata["effective_rental_income_annual_usd"] == pytest.approx(24000.0)
