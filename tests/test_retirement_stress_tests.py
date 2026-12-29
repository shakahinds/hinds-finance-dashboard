"""Unit, API edge-case, and frontend structure tests for spec 025: Retirement stress tests."""

from __future__ import annotations

from datetime import datetime, timezone

from backend.main import (
    SS_TAXABLE_SHARE,
    TAX_BASE_YEAR,
    after_tax_wealth,
    compute_projection,
    federal_tax,
    run_monte_carlo,
    summarize_projection,
)


def _cum_infl(annual_inflations: list[float]) -> list[float]:
    cum = [1.0]
    for rate in annual_inflations:
        cum.append(cum[-1] * (1.0 + rate / 100.0))
    return cum


def _single_person(
    name: str = "Shaka",
    birth_year: int = 1966,
    retirement_age: int = 60,
    life_expectancy: int = 65,
    ss_claim_age: int = 62,
    ss_monthly_benefit: float = 1000.0,
) -> list[dict]:
    return [
        {
            "name": name,
            "birth_year": birth_year,
            "retirement_age": retirement_age,
            "life_expectancy": life_expectancy,
            "contrib_pretax_monthly": 0.0,
            "contrib_roth_monthly": 0.0,
            "contrib_taxable_monthly": 0.0,
            "ss_claim_age": ss_claim_age,
            "ss_monthly_benefit": ss_monthly_benefit,
            "pre_medicare_health_monthly": 0.0,
        }
    ]


def _base_kwargs(
    *,
    this_year: int = 2026,
    birth_year: int = 1966,
    retirement_age: int = 60,
    life_expectancy: int = 65,
    pretax: float = 0.0,
    roth: float = 0.0,
    taxable: float = 500_000.0,
    annual_return_pct: float = 0.0,
    inflation_pct: float = 2.0,
    retirement_spending_monthly: float = 1_500.0,
    other_income_monthly: float = 0.0,
    ss_claim_age: int = 62,
    ss_monthly_benefit: float = 1_000.0,
) -> dict:
    return {
        "people": _single_person(
            birth_year=birth_year,
            retirement_age=retirement_age,
            life_expectancy=life_expectancy,
            ss_claim_age=ss_claim_age,
            ss_monthly_benefit=ss_monthly_benefit,
        ),
        "pretax_by_person": {"Shaka": pretax},
        "roth_by_person": {"Shaka": roth},
        "taxable_total": taxable,
        "this_year": this_year,
        "annual_return_pct": annual_return_pct,
        "inflation_pct": inflation_pct,
        "retirement_spending_monthly": retirement_spending_monthly,
        "other_income_monthly": other_income_monthly,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "healthcare_inflation_pct": 5.0,
        "heir_tax_rate_pct": 22.0,
    }


def _assert_mc_parity(full_rows: list[dict], mc_rows: list[tuple[int, float, bool]]) -> None:
    assert len(mc_rows) == len(full_rows)
    for full, (year, bal_real, has_shortfall) in zip(full_rows, mc_rows):
        assert year == full["year"]
        assert bal_real == full["balance_real"]
        assert has_shortfall is (full["shortfall"] > 0)


def test_compute_projection_annual_inflations_at_or_after_tax_base_year():
    rates = [10.0, 5.0, 0.0, 4.0, 2.0]
    cum = _cum_infl(rates)
    kwargs = _base_kwargs(
        this_year=TAX_BASE_YEAR,
        birth_year=TAX_BASE_YEAR - 62,
        retirement_age=60,
        life_expectancy=67,
        pretax=200_000.0,
        taxable=300_000.0,
        annual_return_pct=0.0,
        inflation_pct=2.0,
        retirement_spending_monthly=2_000.0,
        other_income_monthly=500.0,
        ss_claim_age=62,
        ss_monthly_benefit=2_000.0,
    )
    full_rows = compute_projection(**kwargs, annual_inflations=rates)
    mc_rows = compute_projection(**kwargs, annual_inflations=rates, mc_only=True)
    _assert_mc_parity(full_rows, mc_rows)

    for i, row in enumerate(full_rows[1:], start=1):
        t = cum[i - 1]
        assert abs(row["balance_real"] - row["balance"] / cum[i]) <= 0.01
        assert abs(row["living_spending"] - 2_000.0 * 12 * t) <= 0.01
        assert abs(row["other_income"] - 500.0 * 12 * t) <= 0.01
        assert abs(row["ss_income"] - 2_000.0 * 12 * t) <= 0.01
        assert abs(row["total_spendable_income_real"] - row["total_spendable_income"] / t) <= 0.02
        assert abs(row["total_outflow_real"] - row["total_outflow"] / t) <= 0.02
        expected_income = row["rmd"] + row["other_income"] + SS_TAXABLE_SHARE * row["ss_income"]
        expected_tax = federal_tax(
            expected_income, "single", cum[i], extra_deduction=row["senior_deduction"]
        )
        assert abs(row["taxes"] - expected_tax) <= 0.02


def test_compute_projection_annual_inflations_crossing_tax_base_year():
    this_year = TAX_BASE_YEAR - 2
    rates = [3.0, 6.0, 8.0, 4.0, 2.0]
    cum = _cum_infl(rates)
    kwargs = _base_kwargs(
        this_year=this_year,
        birth_year=this_year - 65,
        retirement_age=60,
        life_expectancy=70,
        pretax=150_000.0,
        taxable=350_000.0,
        annual_return_pct=0.0,
        inflation_pct=2.0,
        retirement_spending_monthly=1_000.0,
        other_income_monthly=1_500.0,
        ss_claim_age=62,
        ss_monthly_benefit=2_000.0,
    )
    full_rows = compute_projection(**kwargs, annual_inflations=rates)
    mc_rows = compute_projection(**kwargs, annual_inflations=rates, mc_only=True)
    _assert_mc_parity(full_rows, mc_rows)

    base_idx = TAX_BASE_YEAR - this_year
    for i, row in enumerate(full_rows[1:], start=1):
        expected_scale = 1.0 if this_year + i <= TAX_BASE_YEAR else cum[i] / cum[base_idx]
        expected_income = row["rmd"] + row["other_income"] + SS_TAXABLE_SHARE * row["ss_income"]
        expected_tax = federal_tax(
            expected_income, "single", expected_scale, extra_deduction=row["senior_deduction"]
        )
        assert abs(row["taxes"] - expected_tax) <= 0.02
        assert abs(row["balance_real"] - row["balance"] / cum[i]) <= 0.01


def test_compute_projection_annual_inflations_short_list_and_none_default():
    kwargs = _base_kwargs(
        this_year=TAX_BASE_YEAR,
        birth_year=TAX_BASE_YEAR - 60,
        retirement_age=60,
        life_expectancy=65,
        inflation_pct=3.0,
        annual_return_pct=4.0,
    )
    default_rows = compute_projection(**kwargs)
    none_rows = compute_projection(**kwargs, annual_inflations=None)
    const_rows = compute_projection(**kwargs, annual_inflations=[3.0] * 5)
    assert none_rows == default_rows
    assert const_rows == default_rows

    short_rows = compute_projection(**kwargs, annual_inflations=[6.0, 6.0])
    padded_rows = compute_projection(**kwargs, annual_inflations=[6.0, 6.0, 3.0, 3.0, 3.0])
    assert short_rows == padded_rows


def test_compute_projection_ss_cut_start_year_and_mc_parity():
    kwargs = _base_kwargs(
        this_year=2026,
        birth_year=1964,
        retirement_age=60,
        life_expectancy=68,
        inflation_pct=0.0,
        annual_return_pct=0.0,
        taxable=100_000.0,
        retirement_spending_monthly=1_000.0,
        ss_claim_age=62,
        ss_monthly_benefit=1_000.0,
    )
    base_rows = compute_projection(**kwargs)
    cut_all = compute_projection(**kwargs, ss_cut_pct=25.0, ss_cut_start_year=None)
    cut_all_mc = compute_projection(**kwargs, ss_cut_pct=25.0, ss_cut_start_year=None, mc_only=True)
    _assert_mc_parity(cut_all, cut_all_mc)
    for base_r, cut_r in zip(base_rows[1:], cut_all[1:]):
        if base_r["ss_income"] > 0:
            assert abs(cut_r["ss_income"] - base_r["ss_income"] * 0.75) <= 0.01

    cut_from_2030 = compute_projection(**kwargs, ss_cut_pct=20.0, ss_cut_start_year=2030)
    cut_from_2030_mc = compute_projection(
        **kwargs, ss_cut_pct=20.0, ss_cut_start_year=2030, mc_only=True
    )
    _assert_mc_parity(cut_from_2030, cut_from_2030_mc)
    for base_r, cut_r in zip(base_rows[1:], cut_from_2030[1:]):
        if cut_r["year"] < 2030:
            assert cut_r["ss_income"] == base_r["ss_income"]
        else:
            assert abs(cut_r["ss_income"] - base_r["ss_income"] * 0.80) <= 0.01


def test_summarize_projection_deflates_by_annual_inflations():
    rates = [5.5, 5.5, 5.5, 1.0, 1.0]
    cum = _cum_infl(rates)
    kwargs = _base_kwargs(
        this_year=TAX_BASE_YEAR,
        birth_year=TAX_BASE_YEAR - 74,
        retirement_age=60,
        life_expectancy=79,
        pretax=400_000.0,
        roth=50_000.0,
        taxable=100_000.0,
        annual_return_pct=3.0,
        inflation_pct=2.0,
        retirement_spending_monthly=2_000.0,
        ss_claim_age=62,
        ss_monthly_benefit=1_500.0,
    )
    kwargs["roth_conversion_strategy"] = "fixed"
    kwargs["roth_conversion_annual"] = 10_000.0
    rows = compute_projection(**kwargs, annual_inflations=rates)
    summary_var = summarize_projection(
        rows,
        drawdown_configured=True,
        inflation_pct=2.0,
        capital_gains_tax_rate_pct=0.0,
        heir_tax_rate_pct=22.0,
        annual_inflations=rates,
    )
    summary_const = summarize_projection(
        rows,
        drawdown_configured=True,
        inflation_pct=2.0,
        capital_gains_tax_rate_pct=0.0,
        heir_tax_rate_pct=22.0,
    )

    real = lambda key: [r[key] / cum[i] for i, r in enumerate(rows)]
    expected_taxes = round(sum(real("taxes")) + sum(real("penalties")), 2)
    expected_rmds = round(sum(real("rmd")), 2)
    expected_peak_rmd = round(max(real("rmd")), 2)
    expected_roth = round(sum(real("roth_conversion")), 2)
    expected_after_tax = round(after_tax_wealth(rows[-1], 0.0, 22.0) / cum[len(rows) - 1], 2)

    assert summary_var["lifetime_taxes_real"] == expected_taxes
    assert summary_var["total_rmds_real"] == expected_rmds
    assert summary_var["peak_rmd_real"] == expected_peak_rmd
    assert summary_var["total_roth_conversions_real"] == expected_roth
    assert summary_var["after_tax_wealth_at_plan_end_real"] == expected_after_tax
    assert summary_var["total_rmds_real"] != summary_const["total_rmds_real"]
    assert (
        summary_var["after_tax_wealth_at_plan_end_real"]
        != summary_const["after_tax_wealth_at_plan_end_real"]
    )


def test_run_monte_carlo_return_overrides_zero_vol_and_out_of_bounds():
    kwargs = _base_kwargs(
        this_year=2026,
        birth_year=1966,
        retirement_age=60,
        life_expectancy=65,
        taxable=300_000.0,
        annual_return_pct=6.0,
        inflation_pct=0.0,
        retirement_spending_monthly=1_000.0,
        ss_monthly_benefit=0.0,
    )
    overrides = ((-1, -99.0), (0, -30.0), (2, 2.0), (99, -99.0))
    expected_returns = [-30.0, 6.0, 2.0, 6.0, 6.0]
    det_rows = compute_projection(**kwargs, annual_returns=expected_returns)
    mc = run_monte_carlo(
        kwargs,
        years=5,
        mean_return_pct=6.0,
        volatility_pct=0.0,
        runs=20,
        return_overrides=overrides,
    )
    assert mc["success_pct"] == 100.0
    assert len(mc["bands_real"]) == 6
    for det, band in zip(det_rows, mc["bands_real"]):
        assert band["year"] == det["year"]
        assert band["p10"] == det["balance_real"]
        assert band["p50"] == det["balance_real"]
        assert band["p90"] == det["balance_real"]


def test_run_monte_carlo_return_overrides_stochastic_deterministic_and_crn_base_years():
    kwargs = _base_kwargs(
        this_year=2026,
        birth_year=1966,
        retirement_age=60,
        life_expectancy=65,
        taxable=250_000.0,
        annual_return_pct=6.0,
        inflation_pct=2.0,
        retirement_spending_monthly=1_200.0,
        ss_monthly_benefit=0.0,
    )
    overrides = ((0, -35.0), (1, 2.0))
    mc1 = run_monte_carlo(
        kwargs,
        years=5,
        mean_return_pct=6.0,
        volatility_pct=12.0,
        runs=30,
        return_overrides=overrides,
    )
    mc2 = run_monte_carlo(
        kwargs,
        years=5,
        mean_return_pct=6.0,
        volatility_pct=12.0,
        runs=30,
        return_overrides=overrides,
    )
    assert mc1 == mc2

    # base_years=years matches base_years=None identically; mutating return doesn't pollute cache.
    base_none = run_monte_carlo(
        kwargs, years=5, mean_return_pct=6.0, volatility_pct=12.0, runs=30, base_years=None
    )
    base_same = run_monte_carlo(
        kwargs, years=5, mean_return_pct=6.0, volatility_pct=12.0, runs=30, base_years=5
    )
    assert base_same == base_none
    base_same["bands_real"][0]["p50"] = -999999.0
    base_recheck = run_monte_carlo(
        kwargs, years=5, mean_return_pct=6.0, volatility_pct=12.0, runs=30, base_years=5
    )
    assert base_recheck == base_none

    # Extending with base_years=5 preserves Common Random Numbers for years 0..5.
    extended_kwargs = _base_kwargs(
        this_year=2026,
        birth_year=1966,
        retirement_age=60,
        life_expectancy=70,
        taxable=250_000.0,
        annual_return_pct=6.0,
        inflation_pct=2.0,
        retirement_spending_monthly=1_200.0,
        ss_monthly_benefit=0.0,
    )
    extended = run_monte_carlo(
        extended_kwargs, years=10, mean_return_pct=6.0, volatility_pct=12.0, runs=30, base_years=5
    )
    assert len(extended["bands_real"]) == 11
    assert extended["bands_real"][:6] == base_none["bands_real"]


def test_stress_tests_api_manual_balance_fallback_no_accounts(client):
    this_year = datetime.now(timezone.utc).year
    save = client.post(
        "/api/retirement",
        json={
            "current_balance": 200_000.0,
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "taxable_cost_basis_pct": 100.0,
            "healthcare_inflation_pct": 5.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 1_000.0,
            "other_income_monthly": 0.0,
            "guardrail_cut_pct": 0.0,
            "guardrail_trigger_pct": 20.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": this_year - 60,
                    "retirement_age": 60,
                    "life_expectancy": 65,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 0.0,
                }
            ],
        },
    )
    assert save.status_code == 200
    resp = client.get("/api/retirement/stress-tests")
    assert resp.status_code == 200
    data = resp.json()
    assert data["drawdown_configured"] is True
    assert len(data["scenarios"]) == 5
    # Manual balance is placed in pretax, so taxes apply on withdrawal; ending < 200k.
    assert 0.0 < data["base"]["ending_balance_real"] < 200_000.0


def test_stress_tests_api_short_horizon_and_base_shortfall(client):
    this_year = datetime.now(timezone.utc).year
    acct = client.post(
        "/api/accounts",
        json={
            "name": "Brokerage",
            "type": "investment",
            "tax_treatment": "taxable",
            "owner": "Shaka",
        },
    ).json()
    client.post(
        "/api/networth",
        json={"month": f"{this_year}-11", "account_id": acct["id"], "balance": 20_000.0},
    )
    save = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "taxable_cost_basis_pct": 100.0,
            "healthcare_inflation_pct": 5.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 2_000.0,
            "other_income_monthly": 0.0,
            "guardrail_cut_pct": 0.0,
            "guardrail_trigger_pct": 20.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": this_year - 60,
                    "retirement_age": 60,
                    "life_expectancy": 63,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 0.0,
                }
            ],
        },
    )
    assert save.status_code == 200
    resp = client.get("/api/retirement/stress-tests")
    assert resp.status_code == 200
    data = resp.json()
    assert data["drawdown_configured"] is True
    assert data["base"]["depletion_year"] is not None
    assert data["base"]["ending_balance_real"] == 0.0
    assert len(data["base"]["trajectory"]) == 4  # 3 drawdown years + row 0

    by_id = {s["id"]: s for s in data["scenarios"]}
    assert list(by_id.keys()) == [
        "year1_crash",
        "lost_decade",
        "high_inflation",
        "ss_cut",
        "longevity_shock",
    ]
    for s in by_id.values():
        assert s["status"] == "shortfall"
        assert s["ending_balance_real"] == 0.0
        assert s["ending_balance_delta_real"] == 0.0
    assert len(by_id["longevity_shock"]["trajectory"]) == 9


def test_frontend_contains_stress_tests_card(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    idx_income = html.index('id="ret-income-tax-card"')
    idx_stress = html.index('id="ret-stress-card"')
    idx_year_detail = html.index("Year-by-year detail")
    assert idx_income < idx_stress < idx_year_detail

    for marker in (
        "Stress Tests",
        'id="ret-stress-subtitle"',
        'id="ret-stress-empty"',
        'id="ret-stress-content"',
        'id="ret-stress-tbody"',
        'id="ret-stress-chart-title"',
        'id="retirement-stress-chart"',
        "Scenario",
        "Status / Shortfall Age",
        "Ending Balance (today's $)",
        "MC Success %",
        "Delta vs. Base Plan",
        "Save a retirement plan above to run stress tests.",
        "Set a monthly retirement spending goal above and save to run stress tests.",
        "Running stress tests…",
        "Guardrails active:",
        "stressFetchSeq",
        "function loadRetirementStressTests(",
        "function renderRetirementStressTests(",
        "function selectRetirementStressScenario(",
        "function renderRetirementStressChart(",
    ):
        assert marker in html, f"Missing expected frontend marker: {marker}"
