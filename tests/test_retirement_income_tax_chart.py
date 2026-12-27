"""Unit and frontend structure tests for spec 023: Lifetime income and tax chart."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.main import compute_projection

NEW_FLOW_FIELDS = (
    "living_spending",
    "total_spendable_income",
    "total_outflow",
    "total_spendable_income_real",
    "total_outflow_real",
)


def test_compute_projection_smile_and_guardrail_flow_identities_and_mc_parity():
    kwargs = dict(
        people=[
            {
                "name": "Shaka",
                "birth_year": 1966,
                "retirement_age": 60,
                "life_expectancy": 70,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 0.0,
                "contrib_taxable_monthly": 0.0,
                "ss_claim_age": 67,
                "ss_monthly_benefit": 1500.0,
                "pre_medicare_health_monthly": 600.0,
            }
        ],
        pretax_by_person={"Shaka": 200_000.0},
        roth_by_person={"Shaka": 50_000.0},
        taxable_total=150_000.0,
        this_year=2026,
        annual_return_pct=-5.0,
        inflation_pct=3.0,
        retirement_spending_monthly=4_000.0,
        other_income_monthly=200.0,
        state_tax_rate_pct=4.0,
        heir_tax_rate_pct=22.0,
        capital_gains_tax_rate_pct=15.0,
        taxable_cost_basis_pct=60.0,
        healthcare_inflation_pct=5.0,
        spending_pattern="smile",
        guardrail_trigger_pct=10.0,
        guardrail_cut_pct=15.0,
    )
    full_rows = compute_projection(**kwargs)
    mc_rows = compute_projection(**kwargs, mc_only=True)

    assert len(mc_rows) == len(full_rows)
    for full, (year, bal_real, has_shortfall) in zip(full_rows, mc_rows):
        assert year == full["year"]
        assert bal_real == full["balance_real"]
        assert has_shortfall is (full["shortfall"] > 0)

    # Guardrail should actually trigger under -5% return so that branch is exercised.
    assert any(any(f.startswith("Guardrail") for f in r["flags"]) for r in full_rows[1:])

    # Row 0 has all five new fields set to 0.0.
    for field in NEW_FLOW_FIELDS:
        assert full_rows[0][field] == 0.0

    infl = 1.03
    for i, row in enumerate(full_rows[1:], start=1):
        t = infl ** (i - 1)
        assert abs(row["living_spending"] + row["healthcare"] - row["need"]) <= 0.02
        expected_outflow = row["need"] + row["taxes"] + row["penalties"]
        assert abs(row["total_outflow"] - expected_outflow) <= 0.02
        assert abs(row["total_spendable_income_real"] - row["total_spendable_income"] / t) <= 0.02
        assert abs(row["total_outflow_real"] - row["total_outflow"] / t) <= 0.02


def test_compute_projection_zero_year_plan_populates_new_fields():
    rows = compute_projection(
        people=[
            {
                "name": "Shaka",
                "birth_year": 1946,
                "retirement_age": 65,
                "life_expectancy": 80,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 0.0,
                "contrib_taxable_monthly": 0.0,
                "ss_claim_age": 67,
                "ss_monthly_benefit": 2000.0,
                "pre_medicare_health_monthly": 0.0,
            }
        ],
        pretax_by_person={"Shaka": 100_000.0},
        roth_by_person={"Shaka": 0.0},
        taxable_total=0.0,
        this_year=2026,
        annual_return_pct=0.0,
        inflation_pct=2.5,
        retirement_spending_monthly=3_000.0,
    )
    assert len(rows) == 1
    for field in NEW_FLOW_FIELDS:
        assert rows[0][field] == 0.0


def test_frontend_contains_lifetime_income_and_tax_chart_card(test_db):
    from backend.main import app

    with TestClient(app) as client:
        resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    idx_proj_canvas = html.index('id="retirement-line-chart"')
    idx_income_card = html.index('id="ret-income-tax-card"')
    idx_year_detail = html.index("Year-by-year detail")
    assert idx_proj_canvas < idx_income_card < idx_year_detail

    for marker in (
        "Lifetime Income &amp; Taxes",
        'id="retirement-income-tax-chart"',
        'id="ret-income-basis-real"',
        'id="ret-income-basis-nominal"',
        "Today's $",
        "Nominal $",
        'id="ret-income-range-all"',
        'id="ret-income-range-retirement"',
        "All plan years",
        "Retirement years",
        'id="ret-income-show-conv"',
        'id="ret-income-shortfall-banner"',
        'id="ret-income-empty"',
        'id="ret-income-chart-note"',
        "function renderRetirementIncomeTaxChart(",
        "function createDiagonalHatchPattern(",
        "const retIncomeShortfallBgPlugin =",
        "function destroyChart(",
        "Save a retirement plan above to see lifetime income and taxes.",
        "No retirement years in this plan.",
    ):
        assert marker in html, f"Missing expected frontend marker: {marker}"
