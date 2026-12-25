"""Invariants for performance optimizations: security baseline and exact MC math."""

import backend.auth as auth
from backend.main import compute_projection, run_monte_carlo


def test_production_pbkdf2_iterations_meets_owasp_baseline():
    """Tests monkeypatch PBKDF2_ITERATIONS inside test_db; production must stay >= 260,000."""
    assert auth.PBKDF2_ITERATIONS >= 260_000


def _sample_kwargs(**overrides):
    base = dict(
        people=[
            {
                "name": "Shaka",
                "birth_year": 1978,
                "retirement_age": 60,
                "life_expectancy": 90,
                "contrib_pretax_monthly": 1500.0,
                "contrib_roth_monthly": 500.0,
                "contrib_taxable_monthly": 500.0,
                "ss_claim_age": 67,
                "ss_monthly_benefit": 3200.0,
                "pre_medicare_health_monthly": 900.0,
            }
        ],
        pretax_by_person={"Shaka": 600_000.0},
        roth_by_person={"Shaka": 150_000.0},
        taxable_total=250_000.0,
        this_year=2026,
        annual_return_pct=6.5,
        inflation_pct=2.5,
        retirement_spending_monthly=7000.0,
        other_income_monthly=0.0,
        state_tax_rate_pct=5.0,
        heir_tax_rate_pct=24.0,
        roth_conversion_strategy="fill_bracket",
        roth_conversion_bracket_pct=22,
        roth_conversion_annual=0.0,
        roth_conversion_stop_age=72,
        withdrawal_order="pretax_first",
        taxable_cost_basis_pct=60.0,
        capital_gains_tax_rate_pct=15.0,
        healthcare_inflation_pct=5.0,
        guardrail_cut_pct=10.0,
        guardrail_trigger_pct=80.0,
        spending_pattern="smile",
        rsu_vests=[(2027, 40_000.0)],
        rsu_vest_tax_rate_pct=37.0,
    )
    base.update(overrides)
    return base


def test_mc_only_projection_matches_full_projection_exactly():
    kwargs = _sample_kwargs()
    full_rows = compute_projection(**kwargs)
    mc_rows = compute_projection(**kwargs, mc_only=True)
    assert len(mc_rows) == len(full_rows)
    for full, (year, bal_real, has_shortfall) in zip(full_rows, mc_rows):
        assert year == full["year"]
        assert bal_real == full["balance_real"]
        assert has_shortfall is (full["shortfall"] > 0)


def test_zero_volatility_monte_carlo_matches_deterministic_and_cache_is_isolated():
    kwargs = _sample_kwargs()
    full_rows = compute_projection(**kwargs)
    mc1 = run_monte_carlo(kwargs, years=len(full_rows) - 1, mean_return_pct=6.5, volatility_pct=0.0)
    assert mc1["runs"] == 1000
    expected_success = 0.0 if any(r["shortfall"] > 0 for r in full_rows) else 100.0
    assert mc1["success_pct"] == expected_success
    assert len(mc1["bands_real"]) == len(full_rows)
    for band, row in zip(mc1["bands_real"], full_rows):
        assert band["year"] == row["year"]
        assert band["p10"] == band["p50"] == band["p90"] == row["balance_real"]

    # Mutating returned dict must not corrupt cached result
    mc1["bands_real"][0]["p50"] = -999.0
    mc2 = run_monte_carlo(kwargs, years=len(full_rows) - 1, mean_return_pct=6.5, volatility_pct=0.0)
    assert mc2["bands_real"][0]["p50"] == full_rows[0]["balance_real"]
