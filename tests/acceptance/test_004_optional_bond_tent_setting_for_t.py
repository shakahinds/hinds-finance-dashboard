"""Acceptance tests for Spec 004: Optional bond-tent setting for the projection."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import pytest

BOND_TENT_FIELDS = (
    "bond_tent_enabled",
    "bond_tent_sleeve_type",
    "bond_tent_years_before",
    "bond_tent_years_after",
    "bond_tent_peak_shift_pct",
    "bond_tent_bond_return_pct",
    "bond_tent_tips_real_yield_pct",
    "bond_tent_bond_volatility_pct",
    "bond_tent_state_tax_exempt",
)


@pytest.fixture()
def year() -> int:
    return datetime.now(timezone.utc).year


def _create_account_with_balance(
    client,
    year: int,
    *,
    name: str,
    acct_type: str,
    tax_treatment: str,
    balance: float,
    owner: str = "Shaka",
) -> int:
    resp = client.post(
        "/api/accounts",
        json={
            "name": name,
            "type": acct_type,
            "tax_treatment": tax_treatment,
            "owner": owner,
        },
    )
    assert resp.status_code == 200, resp.text
    acct_id = resp.json()["id"]
    nw = client.post(
        "/api/networth",
        json={"month": f"{year}-11", "account_id": acct_id, "balance": balance},
    )
    assert nw.status_code == 200, nw.text
    return acct_id


def _deterministic_base_payload(year: int, **overrides) -> dict:
    payload = {
        "annual_return_pct": 10.0,
        "return_volatility_pct": 0.0,
        "inflation_pct": 0.0,
        "healthcare_inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "taxable_dividend_yield_pct": 0.0,
        "retirement_spending_monthly": 0.0,
        "people": [
            {
                "name": "Shaka",
                "birth_year": year - 58,
                "retirement_age": 60,
                "life_expectancy": 65,
            }
        ],
    }
    payload.update(overrides)
    return payload


def _stochastic_roth_payload(year: int, **overrides) -> dict:
    payload = {
        "annual_return_pct": 6.0,
        "return_volatility_pct": 15.0,
        "inflation_pct": 2.0,
        "healthcare_inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_dividend_yield_pct": 0.0,
        "retirement_spending_monthly": 2800.0,
        "bond_tent_enabled": True,
        "bond_tent_sleeve_type": "treasury_ladder",
        "bond_tent_years_before": 3,
        "bond_tent_years_after": 10,
        "bond_tent_peak_shift_pct": 40.0,
        "bond_tent_bond_return_pct": 4.0,
        "bond_tent_bond_volatility_pct": 2.0,
        "people": [
            {
                "name": "Shaka",
                "birth_year": year - 57,
                "retirement_age": 60,
                "life_expectancy": 90,
            }
        ],
    }
    payload.update(overrides)
    return payload


def _find_scenario_entry(payload: dict, key: str) -> dict:
    if key in payload and isinstance(payload[key], dict):
        return payload[key]
    for list_key in ("scenarios", "presets", "items"):
        items = payload.get(list_key)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and (
                    item.get("key") == key
                    or item.get("id") == key
                    or item.get("preset_key") == key
                    or item.get("slug") == key
                ):
                    return item
    raise AssertionError(f"Could not find scenario {key!r} in response keys {list(payload)}")


def _plan_post_payload_from_saved(client, saved_ret: dict, **overrides) -> dict:
    """Build a full POST /api/retirement payload preserving all saved Base Plan fields."""
    report = client.get("/api/report/plan")
    assert report.status_code == 200, report.text
    assumptions = dict(report.json()["retirement"]["assumptions"])
    assumptions.pop("id", None)
    assumptions.pop("updated_at", None)
    if saved_ret.get("balance_derived"):
        assumptions.pop("current_balance", None)
    for key in (
        "include_rental_income",
        "ltc_enabled",
        "senior_bonus_deduction_enabled",
        "bond_tent_enabled",
        "bond_tent_state_tax_exempt",
    ):
        if key in assumptions and assumptions[key] is not None:
            assumptions[key] = bool(assumptions[key])
    assumptions["people"] = saved_ret["people"]
    assumptions.update(overrides)
    return assumptions


# ---------------------------------------------------------------------------
# Criterion 1: Auth, defaults, report/plan fields, validation, & normalization
# ---------------------------------------------------------------------------


def test_criterion_1_unauthenticated_retirement_returns_401(client):
    client.cookies.clear()
    resp = client.get("/api/retirement")
    assert resp.status_code == 401


def test_criterion_1_defaults_and_plan_report(client, year):
    post_resp = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 6.75,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": year - 50,
                    "retirement_age": 60,
                    "life_expectancy": 70,
                }
            ],
        },
    )
    assert post_resp.status_code == 200, post_resp.text
    post_data = post_resp.json()

    get_resp = client.get("/api/retirement")
    assert get_resp.status_code == 200, get_resp.text
    get_data = get_resp.json()

    for data in (post_data, get_data):
        assert data["bond_tent_enabled"] is False
        assert data["bond_tent_sleeve_type"] == "treasury_ladder"
        assert data["bond_tent_years_before"] == 5
        assert data["bond_tent_years_after"] == 10
        assert data["bond_tent_peak_shift_pct"] == 40.0
        assert data["bond_tent_bond_return_pct"] == 4.0
        assert data["bond_tent_tips_real_yield_pct"] == 2.0
        assert data["bond_tent_bond_volatility_pct"] == 2.0
        assert data["bond_tent_state_tax_exempt"] is True
        assert data["bond_tent_comparison"] is None

        rows = data["projection"]
        assert len(rows) > 1
        assert rows[0]["expected_return_pct"] == 0.0
        for idx, row in enumerate(rows):
            assert row["bond_tent_shift_pct"] == 0.0
            assert row["bond_interest_income"] == 0.0
            assert row["bond_interest_state_tax_saved"] == 0.0
            if idx >= 1:
                assert row["expected_return_pct"] == 6.75

        assert data["summary"]["lifetime_bond_interest_state_tax_saved_real"] == 0.0

    report_resp = client.get("/api/report/plan")
    assert report_resp.status_code == 200, report_resp.text
    assumptions = report_resp.json()["retirement"]["assumptions"]
    for field in BOND_TENT_FIELDS:
        assert field in assumptions, (
            f"Missing {field} in GET /api/report/plan retirement.assumptions"
        )
    assert bool(assumptions["bond_tent_enabled"]) is False
    assert assumptions["bond_tent_sleeve_type"] == "treasury_ladder"
    assert assumptions["bond_tent_years_before"] == 5
    assert assumptions["bond_tent_years_after"] == 10
    assert assumptions["bond_tent_peak_shift_pct"] == 40.0
    assert assumptions["bond_tent_bond_return_pct"] == 4.0
    assert assumptions["bond_tent_tips_real_yield_pct"] == 2.0
    assert assumptions["bond_tent_bond_volatility_pct"] == 2.0
    assert bool(assumptions["bond_tent_state_tax_exempt"]) is True


@pytest.mark.parametrize(
    ("bad_field", "bad_value"),
    [
        ("bond_tent_sleeve_type", "municipal_bond"),
        ("bond_tent_years_before", -1),
        ("bond_tent_years_before", 21),
        ("bond_tent_years_after", -1),
        ("bond_tent_years_after", 31),
        ("bond_tent_peak_shift_pct", -0.1),
        ("bond_tent_peak_shift_pct", 100.1),
        ("bond_tent_bond_return_pct", -10.1),
        ("bond_tent_bond_return_pct", 20.1),
        ("bond_tent_tips_real_yield_pct", -5.1),
        ("bond_tent_tips_real_yield_pct", 15.1),
        ("bond_tent_bond_volatility_pct", -0.1),
        ("bond_tent_bond_volatility_pct", 30.1),
    ],
)
def test_criterion_1_invalid_bond_tent_params_return_400(client, year, bad_field, bad_value):
    payload = _deterministic_base_payload(year, **{bad_field: bad_value})
    resp = client.post("/api/retirement", json=payload)
    assert resp.status_code == 400, (
        f"Expected 400 for {bad_field}={bad_value!r}, got {resp.status_code}: {resp.text}"
    )


def test_criterion_1_sleeve_state_tax_exempt_normalization(client, year):
    cases = [
        ({"bond_tent_sleeve_type": "cd_money_market", "bond_tent_state_tax_exempt": True}, False),
        ({"bond_tent_sleeve_type": "intermediate_bond", "bond_tent_state_tax_exempt": True}, False),
        ({"bond_tent_sleeve_type": "treasury_ladder", "bond_tent_state_tax_exempt": False}, True),
        ({"bond_tent_sleeve_type": "tips_ladder", "bond_tent_state_tax_exempt": False}, True),
        ({"bond_tent_sleeve_type": "custom"}, False),
        ({"bond_tent_sleeve_type": "custom", "bond_tent_state_tax_exempt": True}, True),
    ]
    for overrides, expected_exempt in cases:
        resp = client.post("/api/retirement", json=_deterministic_base_payload(year, **overrides))
        assert resp.status_code == 200, resp.text
        assert resp.json()["bond_tent_state_tax_exempt"] is expected_exempt, overrides
        get_resp = client.get("/api/retirement")
        assert get_resp.status_code == 200, get_resp.text
        assert get_resp.json()["bond_tent_state_tax_exempt"] is expected_exempt, overrides


# ---------------------------------------------------------------------------
# Criterion 2: Deterministic single-person bond-tent schedule & exact balances
# ---------------------------------------------------------------------------


def test_criterion_2_deterministic_projection_and_comparison(client, year):
    _create_account_with_balance(
        client,
        year,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100000.0,
    )
    payload = _deterministic_base_payload(
        year,
        bond_tent_enabled=True,
        bond_tent_sleeve_type="treasury_ladder",
        bond_tent_years_before=2,
        bond_tent_years_after=2,
        bond_tent_peak_shift_pct=50.0,
        bond_tent_bond_return_pct=4.0,
        bond_tent_bond_volatility_pct=2.0,
    )
    resp = client.post("/api/retirement", json=payload)
    assert resp.status_code == 200, resp.text
    data = resp.json()

    cmp = data["bond_tent_comparison"]
    assert cmp is not None
    assert cmp["sleeve_type"] == "treasury_ladder"
    assert cmp["state_tax_exempt"] is True
    assert cmp["inflation_linked"] is False
    assert cmp["effective_bond_return_pct"] == 4.0
    assert cmp["peak_year"] == year + 3
    assert cmp["ramp_start_year"] == year + 1
    assert cmp["ramp_end_year"] == year + 5
    assert cmp["peak_expected_return_pct"] == 7.0
    assert cmp["peak_volatility_pct"] == 0.0
    assert cmp["lifetime_state_tax_saved_real"] == pytest.approx(0.0, abs=0.02)
    assert cmp["with_bond_tent_success_pct"] == 100.0
    assert cmp["without_bond_tent_success_pct"] == 100.0
    assert cmp["mc_success_delta_pct"] == 0.0
    assert cmp["ending_balance_delta_real"] == pytest.approx(-11609.91, abs=0.02)
    assert cmp["after_tax_wealth_delta_real"] == pytest.approx(-11609.91, abs=0.02)

    rows = data["projection"]
    assert len(rows) == 8  # row 0 (Y) .. row 7 (Y + 7)
    assert [r["bond_tent_shift_pct"] for r in rows[1:8]] == [0.0, 25.0, 50.0, 25.0, 0.0, 0.0, 0.0]
    assert [r["expected_return_pct"] for r in rows[1:8]] == [10.0, 8.5, 7.0, 8.5, 10.0, 10.0, 10.0]

    expected_interest = [0.0, 1104.71, 2404.72, 1289.28, 0.0, 0.0, 0.0]
    for idx, exp_int in enumerate(expected_interest, start=1):
        assert rows[idx]["bond_interest_income"] == pytest.approx(exp_int, abs=0.02), f"row {idx}"

    expected_balances = [110471.31, 120235.97, 128927.83, 140323.88, 155017.63, 171250.0, 189182.11]
    for idx, exp_bal in enumerate(expected_balances, start=1):
        assert rows[idx]["balance_real"] == pytest.approx(exp_bal, abs=0.02), f"row {idx}"

    without_end = cmp["without_bond_tent_summary"]["balance_at_plan_end_real"]
    assert without_end == pytest.approx(200792.02, abs=0.02)

    off_resp = client.post("/api/retirement", json={**payload, "bond_tent_enabled": False})
    assert off_resp.status_code == 200, off_resp.text
    assert off_resp.json()["summary"]["balance_at_plan_end_real"] == without_end


# ---------------------------------------------------------------------------
# Criterion 3: Timing & spending edge cases
# ---------------------------------------------------------------------------


def test_criterion_3_edge_cases(client, year):
    _create_account_with_balance(
        client,
        year,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100000.0,
    )

    # 1. Pure rising-equity glidepath (years_before=0, years_after=4)
    rising_resp = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year,
            bond_tent_enabled=True,
            bond_tent_years_before=0,
            bond_tent_years_after=4,
            bond_tent_peak_shift_pct=40.0,
            bond_tent_bond_return_pct=4.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": year - 58,
                    "retirement_age": 60,
                    "life_expectancy": 66,
                }
            ],
        ),
    )
    assert rising_resp.status_code == 200, rising_resp.text
    rising = rising_resp.json()
    assert rising["bond_tent_comparison"]["peak_year"] == year + 3
    assert rising["bond_tent_comparison"]["ramp_start_year"] == year + 3
    assert rising["bond_tent_comparison"]["ramp_end_year"] == year + 7
    assert [r["bond_tent_shift_pct"] for r in rising["projection"][1:9]] == [
        0.0,
        0.0,
        40.0,
        30.0,
        20.0,
        10.0,
        0.0,
        0.0,
    ]

    # 2. Already-retired person (peak_year = Y - 2)
    retired_resp = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year,
            bond_tent_enabled=True,
            bond_tent_years_before=5,
            bond_tent_years_after=5,
            bond_tent_peak_shift_pct=40.0,
            bond_tent_bond_return_pct=4.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": year - 65,
                    "retirement_age": 62,
                    "life_expectancy": 69,
                }
            ],
        ),
    )
    assert retired_resp.status_code == 200, retired_resp.text
    retired = retired_resp.json()
    assert retired["bond_tent_comparison"]["peak_year"] == year - 2
    assert [r["bond_tent_shift_pct"] for r in retired["projection"][1:5]] == [16.0, 8.0, 0.0, 0.0]
    assert all(r["bond_tent_shift_pct"] == 0.0 for r in retired["projection"][3:])

    # 3. Staggered two-person household
    staggered_resp = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year,
            bond_tent_enabled=True,
            bond_tent_years_before=2,
            bond_tent_years_after=2,
            bond_tent_peak_shift_pct=40.0,
            bond_tent_bond_return_pct=4.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": year - 50,
                    "retirement_age": 58,
                    "life_expectancy": 65,
                },
                {
                    "name": "Candy",
                    "birth_year": year - 47,
                    "retirement_age": 56,
                    "life_expectancy": 65,
                },
            ],
        ),
    )
    assert staggered_resp.status_code == 200, staggered_resp.text
    staggered = staggered_resp.json()
    assert staggered["bond_tent_comparison"]["peak_year"] == year + 10
    assert staggered["bond_tent_comparison"]["ramp_start_year"] == year + 8
    assert staggered["bond_tent_comparison"]["ramp_end_year"] == year + 12
    assert staggered["projection"][10]["year"] == year + 10
    assert staggered["projection"][10]["bond_tent_shift_pct"] == 40.0

    # 4. Zero-spending / accumulation-only plan (retirement_spending_monthly=None)
    accum_resp = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year,
            retirement_spending_monthly=None,
            bond_tent_enabled=True,
            bond_tent_peak_shift_pct=40.0,
            bond_tent_bond_return_pct=4.0,
        ),
    )
    assert accum_resp.status_code == 200, accum_resp.text
    accum = accum_resp.json()
    assert accum["monte_carlo"] is None
    accum_cmp = accum["bond_tent_comparison"]
    assert accum_cmp is not None
    assert accum_cmp["with_bond_tent_success_pct"] is None
    assert accum_cmp["without_bond_tent_success_pct"] is None
    assert accum_cmp["mc_success_delta_pct"] is None
    assert accum_cmp["p10_end_delta_real"] is None
    assert accum_cmp["p50_end_delta_real"] is None
    assert accum_cmp["ending_balance_delta_real"] != 0.0


# ---------------------------------------------------------------------------
# Criterion 4: State-tax exemption, federal ordinary tax & NIIT, pre-tax parity
# ---------------------------------------------------------------------------


def test_criterion_4_taxable_brokerage_treasury_vs_cd_vs_custom(client, year):
    _create_account_with_balance(
        client,
        year,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=1000000.0,
    )
    base_kwargs = dict(
        annual_return_pct=6.0,
        state_tax_rate_pct=6.0,
        bond_tent_enabled=True,
        bond_tent_years_before=2,
        bond_tent_years_after=2,
        bond_tent_peak_shift_pct=50.0,
        bond_tent_bond_return_pct=4.0,
    )

    treas_resp = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year, bond_tent_sleeve_type="treasury_ladder", **base_kwargs
        ),
    )
    assert treas_resp.status_code == 200, treas_resp.text
    treas = treas_resp.json()
    assert treas["bond_tent_state_tax_exempt"] is True
    assert treas["bond_tent_comparison"]["state_tax_exempt"] is True
    assert treas["projection"][3]["taxes"] == pytest.approx(633.13, abs=0.02)
    assert treas["summary"]["lifetime_taxes_real"] == pytest.approx(633.13, abs=0.02)
    assert treas["summary"]["lifetime_bond_interest_state_tax_saved_real"] == pytest.approx(
        2689.86, abs=0.02
    )
    assert treas["bond_tent_comparison"]["lifetime_state_tax_saved_real"] == pytest.approx(
        2689.86, abs=0.02
    )
    assert treas["summary"]["balance_at_plan_end_real"] == pytest.approx(1489562.02, abs=0.02)

    cd_resp = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year, bond_tent_sleeve_type="cd_money_market", **base_kwargs
        ),
    )
    assert cd_resp.status_code == 200, cd_resp.text
    cd = cd_resp.json()
    assert cd["bond_tent_state_tax_exempt"] is False
    assert cd["bond_tent_comparison"]["state_tax_exempt"] is False
    for idx, exp_tax in zip((2, 3, 4), (637.01, 1976.85, 705.70)):
        assert cd["projection"][idx]["taxes"] == pytest.approx(exp_tax, abs=0.02), f"row {idx}"
    assert cd["summary"]["lifetime_taxes_real"] == pytest.approx(3319.56, abs=0.02)
    assert cd["summary"]["lifetime_taxes_real"] - treas["summary"][
        "lifetime_taxes_real"
    ] == pytest.approx(2686.43, abs=0.02)
    assert cd["summary"]["lifetime_bond_interest_state_tax_saved_real"] == 0.0
    assert cd["summary"]["balance_at_plan_end_real"] == pytest.approx(1485990.03, abs=0.02)
    assert treas["summary"]["balance_at_plan_end_real"] - cd["summary"][
        "balance_at_plan_end_real"
    ] == pytest.approx(3571.99, abs=0.02)

    custom_taxable = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year,
            bond_tent_sleeve_type="custom",
            bond_tent_state_tax_exempt=False,
            **base_kwargs,
        ),
    ).json()
    assert (
        custom_taxable["summary"]["balance_at_plan_end_real"]
        == cd["summary"]["balance_at_plan_end_real"]
    )
    assert custom_taxable["summary"]["lifetime_taxes_real"] == cd["summary"]["lifetime_taxes_real"]

    custom_exempt = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year,
            bond_tent_sleeve_type="custom",
            bond_tent_state_tax_exempt=True,
            **base_kwargs,
        ),
    ).json()
    assert (
        custom_exempt["summary"]["balance_at_plan_end_real"]
        == treas["summary"]["balance_at_plan_end_real"]
    )
    assert (
        custom_exempt["summary"]["lifetime_taxes_real"] == treas["summary"]["lifetime_taxes_real"]
    )


def test_criterion_4_federal_ordinary_tax_and_niit_apply_to_treasury_interest(client, year):
    _create_account_with_balance(
        client,
        year,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=5000000.0,
    )
    base_kwargs = dict(
        annual_return_pct=6.0,
        other_income_monthly=15000.0,
        state_tax_rate_pct=6.0,
        bond_tent_enabled=True,
        bond_tent_years_before=0,
        bond_tent_years_after=2,
        bond_tent_peak_shift_pct=40.0,
        bond_tent_bond_return_pct=4.0,
        people=[
            {
                "name": "Shaka",
                "birth_year": year - 59,
                "retirement_age": 59,
                "life_expectancy": 62,
            }
        ],
    )

    treas = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year, bond_tent_sleeve_type="treasury_ladder", **base_kwargs
        ),
    ).json()
    cd = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year, bond_tent_sleeve_type="cd_money_market", **base_kwargs
        ),
    ).json()

    t_row1 = treas["projection"][1]
    c_row1 = cd["projection"][1]
    for row1 in (t_row1, c_row1):
        assert row1["bond_interest_income"] == pytest.approx(80000.0, abs=0.02)
        assert row1["magi"] == pytest.approx(260000.0, abs=0.02)
        assert row1["niit_tax"] == pytest.approx(2280.0, abs=0.02)

    assert t_row1["taxes"] == pytest.approx(67584.0, abs=0.02)
    assert t_row1["bond_interest_state_tax_saved"] == pytest.approx(4800.0, abs=0.02)
    assert c_row1["taxes"] == pytest.approx(72384.0, abs=0.02)
    assert c_row1["taxes"] - t_row1["taxes"] == pytest.approx(4800.0, abs=0.02)
    assert c_row1["bond_interest_state_tax_saved"] == 0.0


def test_criterion_4_tax_advantaged_only_household_has_zero_taxable_bond_interest(client, year):
    _create_account_with_balance(
        client,
        year,
        name="401k",
        acct_type="retirement",
        tax_treatment="pretax",
        balance=1000000.0,
    )
    base_kwargs = dict(
        annual_return_pct=6.0,
        state_tax_rate_pct=6.0,
        bond_tent_enabled=True,
        bond_tent_years_before=2,
        bond_tent_years_after=2,
        bond_tent_peak_shift_pct=50.0,
        bond_tent_bond_return_pct=4.0,
    )
    treas = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year, bond_tent_sleeve_type="treasury_ladder", **base_kwargs
        ),
    ).json()
    cd = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year, bond_tent_sleeve_type="cd_money_market", **base_kwargs
        ),
    ).json()

    for data in (treas, cd):
        for row in data["projection"]:
            assert row["bond_interest_income"] == 0.0
            assert row["bond_interest_state_tax_saved"] == 0.0

    assert treas["summary"]["lifetime_taxes_real"] == cd["summary"]["lifetime_taxes_real"]
    assert treas["summary"]["balance_at_plan_end_real"] == cd["summary"]["balance_at_plan_end_real"]


# ---------------------------------------------------------------------------
# Criterion 5: TIPS inflation-linked returns & High Inflation stress test
# ---------------------------------------------------------------------------


def test_criterion_5_deterministic_tips_inflation_sensitivity(client, year):
    _create_account_with_balance(
        client,
        year,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100000.0,
    )
    tips_base = dict(
        annual_return_pct=10.0,
        state_tax_rate_pct=6.0,
        bond_tent_enabled=True,
        bond_tent_sleeve_type="tips_ladder",
        bond_tent_years_before=2,
        bond_tent_years_after=2,
        bond_tent_peak_shift_pct=50.0,
        bond_tent_bond_return_pct=4.0,
        bond_tent_tips_real_yield_pct=2.0,
    )

    low_infl = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(year, inflation_pct=2.5, **tips_base),
    ).json()
    cmp_low = low_infl["bond_tent_comparison"]
    assert cmp_low["sleeve_type"] == "tips_ladder"
    assert cmp_low["inflation_linked"] is True
    assert cmp_low["state_tax_exempt"] is True
    assert cmp_low["effective_bond_return_pct"] == 4.5
    assert cmp_low["peak_expected_return_pct"] == 7.25
    assert [r["expected_return_pct"] for r in low_infl["projection"][1:8]] == [
        10.0,
        8.62,
        7.25,
        8.62,
        10.0,
        10.0,
        10.0,
    ]
    assert low_infl["projection"][3]["balance"] == pytest.approx(129409.16, abs=0.02)
    assert low_infl["summary"]["balance_at_plan_end_real"] == pytest.approx(159944.89, abs=0.02)

    high_infl = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(year, inflation_pct=5.5, **tips_base),
    ).json()
    cmp_high = high_infl["bond_tent_comparison"]
    assert cmp_high["effective_bond_return_pct"] == 7.5
    assert cmp_high["peak_expected_return_pct"] == 8.75
    assert [r["expected_return_pct"] for r in high_infl["projection"][1:8]] == [
        10.0,
        9.38,
        8.75,
        9.38,
        10.0,
        10.0,
        10.0,
    ]
    assert high_infl["projection"][3]["balance"] == pytest.approx(132333.34, abs=0.02)
    assert high_infl["summary"]["balance_at_plan_end_real"] == pytest.approx(134650.33, abs=0.02)


def test_criterion_5_high_inflation_stress_test_tips_vs_treasury(client, year):
    _create_account_with_balance(
        client,
        year,
        name="Roth IRA",
        acct_type="retirement",
        tax_treatment="roth",
        balance=1000000.0,
    )

    resp_treas = client.post("/api/retirement", json=_stochastic_roth_payload(year))
    assert resp_treas.status_code == 200, resp_treas.text
    st_treas_resp = client.get("/api/retirement/stress-tests")
    assert st_treas_resp.status_code == 200, st_treas_resp.text
    hi_treas = _find_scenario_entry(st_treas_resp.json(), "high_inflation")

    resp_tips = client.post(
        "/api/retirement",
        json=_stochastic_roth_payload(
            year,
            bond_tent_sleeve_type="tips_ladder",
            bond_tent_tips_real_yield_pct=2.0,
            bond_tent_bond_volatility_pct=4.0,
        ),
    )
    assert resp_tips.status_code == 200, resp_tips.text
    st_tips_resp = client.get("/api/retirement/stress-tests")
    assert st_tips_resp.status_code == 200, st_tips_resp.text
    hi_tips = _find_scenario_entry(st_tips_resp.json(), "high_inflation")

    assert hi_tips["mc_success_pct"] == pytest.approx(81.5, abs=0.1)
    assert hi_tips["ending_balance_real"] == pytest.approx(906772.2, abs=0.05)
    assert hi_treas["mc_success_pct"] == pytest.approx(77.3, abs=0.1)
    assert hi_treas["ending_balance_real"] == pytest.approx(728454.85, abs=0.05)
    assert hi_tips["mc_success_pct"] > hi_treas["mc_success_pct"]
    assert hi_tips["ending_balance_real"] > hi_treas["ending_balance_real"]


# ---------------------------------------------------------------------------
# Criterion 6: Stochastic Monte Carlo Common Random Numbers & trade-offs
# ---------------------------------------------------------------------------


def test_criterion_6_stochastic_monte_carlo_and_tradeoffs(client, year):
    _create_account_with_balance(
        client,
        year,
        name="Roth IRA",
        acct_type="retirement",
        tax_treatment="roth",
        balance=1000000.0,
    )
    save_resp = client.post("/api/retirement", json=_stochastic_roth_payload(year))
    assert save_resp.status_code == 200, save_resp.text

    get1 = client.get("/api/retirement").json()
    get2 = client.get("/api/retirement").json()
    assert get1["monte_carlo"] == get2["monte_carlo"]
    assert get1["bond_tent_comparison"] == get2["bond_tent_comparison"]

    cmp = get1["bond_tent_comparison"]
    assert cmp is not None
    assert cmp["peak_expected_return_pct"] == pytest.approx(5.2, abs=0.01)
    assert cmp["peak_volatility_pct"] == pytest.approx(9.04, abs=0.01)

    assert cmp["without_bond_tent_success_pct"] == pytest.approx(88.9, abs=0.1)
    assert cmp["with_bond_tent_success_pct"] == pytest.approx(91.7, abs=0.1)
    assert get1["monte_carlo"]["success_pct"] == pytest.approx(91.7, abs=0.1)
    assert cmp["mc_success_delta_pct"] == pytest.approx(2.8, abs=0.1)

    assert cmp["without_bond_tent_p10_end_real"] == pytest.approx(0.0, abs=0.05)
    assert cmp["with_bond_tent_p10_end_real"] == pytest.approx(64059.71, abs=0.05)
    assert cmp["p10_end_delta_real"] == pytest.approx(64059.71, abs=0.05)
    assert cmp["ending_balance_delta_real"] == pytest.approx(-171424.26, abs=0.05)

    off_data = client.post(
        "/api/retirement",
        json=_stochastic_roth_payload(year, bond_tent_enabled=False),
    ).json()
    assert off_data["monte_carlo"]["success_pct"] == pytest.approx(88.9, abs=0.1)
    assert off_data["monte_carlo"]["success_pct"] == cmp["without_bond_tent_success_pct"]
    assert off_data["summary"]["balance_at_plan_end_real"] == pytest.approx(1759448.94, abs=0.05)
    assert (
        off_data["summary"]["balance_at_plan_end_real"]
        == cmp["without_bond_tent_summary"]["balance_at_plan_end_real"]
    )

    underfunded = client.post(
        "/api/retirement",
        json=_stochastic_roth_payload(
            year, retirement_spending_monthly=4500.0, bond_tent_enabled=True
        ),
    ).json()
    uf_cmp = underfunded["bond_tent_comparison"]
    assert uf_cmp["without_bond_tent_success_pct"] == pytest.approx(59.7, abs=0.1)
    assert uf_cmp["with_bond_tent_success_pct"] == pytest.approx(58.0, abs=0.1)
    assert uf_cmp["mc_success_delta_pct"] == pytest.approx(-1.7, abs=0.1)


# ---------------------------------------------------------------------------
# Criterion 7: Cross-endpoint scenarios, stress tests, solver, & promote
# ---------------------------------------------------------------------------


def test_criterion_7_cross_endpoint_consistency_and_scenario_promote(client, year):
    _create_account_with_balance(
        client,
        year,
        name="Roth IRA",
        acct_type="retirement",
        tax_treatment="roth",
        balance=1000000.0,
    )
    ret_resp = client.post("/api/retirement", json=_stochastic_roth_payload(year))
    assert ret_resp.status_code == 200, ret_resp.text
    ret = ret_resp.json()
    initial_peak_year = ret["bond_tent_comparison"]["peak_year"]

    # 1. GET /api/retirement/scenarios -> preset_average
    scen_resp = client.get("/api/retirement/scenarios")
    assert scen_resp.status_code == 200, scen_resp.text
    preset_avg = _find_scenario_entry(scen_resp.json(), "preset_average")
    assert preset_avg["ending_balance_real"] == ret["summary"]["balance_at_plan_end_real"]
    assert preset_avg["mc_success_pct"] == ret["monte_carlo"]["success_pct"]
    assert preset_avg["lifetime_taxes_real"] == ret["summary"]["lifetime_taxes_real"]
    assert preset_avg["depletion_year"] == ret["summary"]["depletion_year"]

    # 2. GET /api/retirement/stress-tests -> base
    stress_resp = client.get("/api/retirement/stress-tests")
    assert stress_resp.status_code == 200, stress_resp.text
    stress_base = _find_scenario_entry(stress_resp.json(), "base")
    assert stress_base["ending_balance_real"] == ret["summary"]["balance_at_plan_end_real"]
    assert stress_base["mc_success_pct"] == ret["monte_carlo"]["success_pct"]
    assert stress_base["depletion_year"] == ret["summary"]["depletion_year"]

    # 3. GET /api/retirement/solver?target_success_pct=90 -> current_plan
    solver_resp = client.get("/api/retirement/solver?target_success_pct=90")
    assert solver_resp.status_code == 200, solver_resp.text
    current_plan = solver_resp.json()["current_plan"]
    assert current_plan["base_success_pct"] == ret["monte_carlo"]["success_pct"]
    assert current_plan["base_success_pct"] == pytest.approx(91.7, abs=0.1)
    assert current_plan["ending_balance_real"] == ret["summary"]["balance_at_plan_end_real"]

    # 4. Create custom scenario changing retirement_age to 61 and promote it
    create_scen = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Retire at 61",
            "retirement_age_delta_years": 1,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": year - 57,
                    "retirement_age": 61,
                    "life_expectancy": 90,
                }
            ],
        },
    )
    assert create_scen.status_code == 200, create_scen.text
    created_payload = create_scen.json()
    raw_id = created_payload.get("scenario_id", created_payload.get("id"))
    scen_id = int(str(raw_id).removeprefix("custom_"))

    promote_resp = client.post(f"/api/retirement/scenarios/{scen_id}/promote")
    assert promote_resp.status_code == 200, promote_resp.text

    after_promote = client.get("/api/retirement").json()
    assert after_promote["people"][0]["retirement_age"] == 61
    assert after_promote["bond_tent_enabled"] is True
    assert after_promote["bond_tent_sleeve_type"] == "treasury_ladder"
    assert after_promote["bond_tent_years_before"] == 3
    assert after_promote["bond_tent_years_after"] == 10
    assert after_promote["bond_tent_peak_shift_pct"] == 40.0
    assert after_promote["bond_tent_bond_return_pct"] == 4.0
    assert after_promote["bond_tent_tips_real_yield_pct"] == 2.0
    assert after_promote["bond_tent_bond_volatility_pct"] == 2.0
    assert after_promote["bond_tent_state_tax_exempt"] is True
    assert after_promote["bond_tent_comparison"]["peak_year"] == initial_peak_year + 1


# ---------------------------------------------------------------------------
# Criterion 8: Backup/restore round-trip & legacy SQLite migration on restore
# ---------------------------------------------------------------------------


def test_criterion_8_backup_restore_roundtrip_and_legacy_migration(client, db_conn, year, tmp_path):
    save_resp = client.post(
        "/api/retirement",
        json=_deterministic_base_payload(
            year,
            bond_tent_enabled=True,
            bond_tent_sleeve_type="tips_ladder",
            bond_tent_peak_shift_pct=35.0,
            bond_tent_years_before=4,
            bond_tent_years_after=8,
            bond_tent_bond_return_pct=4.5,
            bond_tent_tips_real_yield_pct=2.2,
            bond_tent_bond_volatility_pct=4.5,
        ),
    )
    assert save_resp.status_code == 200, save_resp.text
    saved = save_resp.json()

    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200, backup_resp.text
    backup_bytes = backup_resp.content

    # Mutate live DB before restoring so restore genuinely overwrites state.
    client.post("/api/retirement", json=_deterministic_base_payload(year, bond_tent_enabled=False))

    restore_resp = client.post(
        "/api/restore",
        files={"file": ("backup.db", backup_bytes, "application/octet-stream")},
        data={"pin": "test-pin-1234"},
    )
    assert restore_resp.status_code == 200, restore_resp.text

    restored_get = client.get("/api/retirement")
    if restored_get.status_code == 401:
        login = client.post(
            "/api/auth/login", json={"username": "shaka", "password": "test-pin-1234"}
        )
        assert login.status_code == 200, login.text
        restored_get = client.get("/api/retirement")
    assert restored_get.status_code == 200, restored_get.text
    restored = restored_get.json()

    # Build a legacy SQLite backup whose retirement_assumptions lacks all 9 bond_tent_* columns.
    legacy_path = Path(tmp_path) / "legacy_backup.db"
    legacy_path.write_bytes(backup_bytes)
    legacy_conn = sqlite3.connect(str(legacy_path))
    try:
        cols = [row[1] for row in legacy_conn.execute("PRAGMA table_info(retirement_assumptions)")]
        for col in cols:
            if col in BOND_TENT_FIELDS:
                legacy_conn.execute(f"ALTER TABLE retirement_assumptions DROP COLUMN {col}")
        legacy_conn.commit()
        remaining = {
            row[1] for row in legacy_conn.execute("PRAGMA table_info(retirement_assumptions)")
        }
        assert remaining.isdisjoint(BOND_TENT_FIELDS)
    finally:
        legacy_conn.close()

    legacy_restore = client.post(
        "/api/restore",
        files={"file": ("legacy_backup.db", legacy_path.read_bytes(), "application/octet-stream")},
        data={"pin": "test-pin-1234"},
    )
    assert legacy_restore.status_code == 200, legacy_restore.text

    after_legacy = client.get("/api/retirement")
    if after_legacy.status_code == 401:
        login = client.post(
            "/api/auth/login", json={"username": "shaka", "password": "test-pin-1234"}
        )
        assert login.status_code == 200, login.text
        after_legacy = client.get("/api/retirement")
    assert after_legacy.status_code == 200, after_legacy.text
    legacy_data = after_legacy.json()

    expected_bt = {field: saved[field] for field in BOND_TENT_FIELDS}
    for field, val in expected_bt.items():
        assert restored[field] == val, field

    migrated_cols = {row[1] for row in db_conn.execute("PRAGMA table_info(retirement_assumptions)")}
    for field in BOND_TENT_FIELDS:
        assert field in migrated_cols, f"Expected restore migration to add {field}"
    assert legacy_data["bond_tent_enabled"] is False
    assert legacy_data["bond_tent_sleeve_type"] == "treasury_ladder"
    assert legacy_data["bond_tent_years_before"] == 5
    assert legacy_data["bond_tent_years_after"] == 10
    assert legacy_data["bond_tent_peak_shift_pct"] == 40.0
    assert legacy_data["bond_tent_bond_return_pct"] == 4.0
    assert legacy_data["bond_tent_tips_real_yield_pct"] == 2.0
    assert legacy_data["bond_tent_bond_volatility_pct"] == 2.0
    assert legacy_data["bond_tent_state_tax_exempt"] is True


# ---------------------------------------------------------------------------
# Criterion 9: Demo database baseline & updates
# ---------------------------------------------------------------------------


def test_criterion_9_demo_database_bond_tent_scenarios(client, year):
    from scripts.seed_demo_db import seed

    seed(client)

    initial_resp = client.get("/api/retirement")
    assert initial_resp.status_code == 200, initial_resp.text
    initial = initial_resp.json()
    assert initial["bond_tent_enabled"] is False
    assert initial["bond_tent_sleeve_type"] == "treasury_ladder"
    assert initial["bond_tent_comparison"] is None

    # 1. Enable default treasury_ladder on default $9,000/mo demo plan
    demo_9000 = client.post(
        "/api/retirement",
        json=_plan_post_payload_from_saved(client, initial, bond_tent_enabled=True),
    )
    assert demo_9000.status_code == 200, demo_9000.text
    assert demo_9000.json()["balance_derived"] == initial["balance_derived"]
    cmp_9000 = demo_9000.json()["bond_tent_comparison"]
    assert cmp_9000 is not None
    assert cmp_9000["state_tax_exempt"] is True
    if year == 2026:
        assert cmp_9000["peak_year"] == 2036
        assert cmp_9000["ramp_start_year"] == 2031
        assert cmp_9000["ramp_end_year"] == 2046
        assert cmp_9000["peak_expected_return_pct"] == pytest.approx(5.2, abs=0.01)
        assert cmp_9000["peak_volatility_pct"] == pytest.approx(8.44, abs=0.01)
        assert cmp_9000["lifetime_state_tax_saved_real"] == pytest.approx(2091.41, abs=0.05)
        assert cmp_9000["without_bond_tent_success_pct"] == pytest.approx(53.6, abs=0.1)
        assert cmp_9000["with_bond_tent_success_pct"] == pytest.approx(52.2, abs=0.1)
        assert cmp_9000["mc_success_delta_pct"] == pytest.approx(-1.4, abs=0.1)
        assert cmp_9000["ending_balance_delta_real"] == pytest.approx(-301112.37, abs=0.05)

    # 2. Update demo spending to $6,500/mo with default treasury_ladder enabled
    demo_6500 = client.post(
        "/api/retirement",
        json=_plan_post_payload_from_saved(
            client,
            initial,
            bond_tent_enabled=True,
            retirement_spending_monthly=6500.0,
        ),
    )
    assert demo_6500.status_code == 200, demo_6500.text
    cmp_6500 = demo_6500.json()["bond_tent_comparison"]
    assert cmp_6500 is not None
    if year == 2026:
        assert cmp_6500["without_bond_tent_success_pct"] == pytest.approx(89.3, abs=0.1)
        assert cmp_6500["with_bond_tent_success_pct"] == pytest.approx(91.6, abs=0.1)
        assert cmp_6500["mc_success_delta_pct"] == pytest.approx(2.3, abs=0.1)
        assert cmp_6500["without_bond_tent_p10_end_real"] == pytest.approx(0.0, abs=0.05)
        assert cmp_6500["with_bond_tent_p10_end_real"] == pytest.approx(72567.41, abs=0.05)
        assert cmp_6500["p10_end_delta_real"] == pytest.approx(72567.41, abs=0.05)
        assert cmp_6500["ending_balance_delta_real"] == pytest.approx(-309911.39, abs=0.05)
        assert cmp_6500["lifetime_state_tax_saved_real"] == pytest.approx(2313.04, abs=0.05)

    # 3. Switch $6,500/mo demo plan to tips_ladder (real yield 2.0, vol 4.0)
    demo_tips = client.post(
        "/api/retirement",
        json=_plan_post_payload_from_saved(
            client,
            initial,
            bond_tent_enabled=True,
            retirement_spending_monthly=6500.0,
            bond_tent_sleeve_type="tips_ladder",
            bond_tent_tips_real_yield_pct=2.0,
            bond_tent_bond_volatility_pct=4.0,
        ),
    )
    assert demo_tips.status_code == 200, demo_tips.text
    cmp_tips = demo_tips.json()["bond_tent_comparison"]
    assert cmp_tips is not None
    st_demo = client.get("/api/retirement/stress-tests")
    assert st_demo.status_code == 200, st_demo.text
    hi_demo = _find_scenario_entry(st_demo.json(), "high_inflation")
    if year == 2026:
        assert cmp_tips["effective_bond_return_pct"] == pytest.approx(4.5, abs=0.01)
        assert cmp_tips["peak_expected_return_pct"] == pytest.approx(5.4, abs=0.01)
        assert cmp_tips["peak_volatility_pct"] == pytest.approx(8.55, abs=0.01)
        assert cmp_tips["with_bond_tent_success_pct"] == pytest.approx(92.3, abs=0.1)
        assert cmp_tips["mc_success_delta_pct"] == pytest.approx(3.0, abs=0.1)
        assert cmp_tips["with_bond_tent_p10_end_real"] == pytest.approx(93699.39, abs=0.05)
        assert cmp_tips["lifetime_state_tax_saved_real"] == pytest.approx(2622.31, abs=0.05)
        assert hi_demo["mc_success_pct"] == pytest.approx(86.2, abs=0.1)
        assert hi_demo["ending_balance_real"] == pytest.approx(2206832.71, abs=0.05)


# ---------------------------------------------------------------------------
# Criterion 10: Document, stylesheet & script contract via GET /
# ---------------------------------------------------------------------------


class _DOMNode:
    def __init__(self, tag: str, attrs: dict[str, str | None], order: int, parent: _DOMNode | None):
        self.tag = tag
        self.attrs = attrs
        self.order = order
        self.parent = parent
        self.children: list[_DOMNode] = []
        self.text_parts: list[str] = []

    @property
    def classes(self) -> set[str]:
        raw = self.attrs.get("class") or ""
        return set(raw.split())

    def iter_descendants(self):
        for child in self.children:
            yield child
            yield from child.iter_descendants()

    def find_by_id(self, target_id: str) -> _DOMNode | None:
        for node in self.iter_descendants():
            if node.attrs.get("id") == target_id:
                return node
        return None

    def has_ancestor(self, predicate) -> bool:
        cur = self.parent
        while cur is not None:
            if predicate(cur):
                return True
            cur = cur.parent
        return False


_VOID_TAGS = {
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


class _SimpleDOMParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _DOMNode("document", {}, 0, None)
        self._stack = [self.root]
        self._counter = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        self._counter += 1
        node = _DOMNode(tag.lower(), dict(attrs), self._counter, self._stack[-1])
        self._stack[-1].children.append(node)
        if tag.lower() not in _VOID_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag: str):
        t = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str):
        self._stack[-1].text_parts.append(data)


def _extract_js_function(script: str, func_name: str) -> str:
    pattern = re.compile(rf"\b(?:async\s+)?function\s+{re.escape(func_name)}\s*\(")
    match = pattern.search(script)
    assert match is not None, f"Missing JS function {func_name} in inline <script>"

    i = match.end()
    n = len(script)
    # Advance past parameter list to opening '{' of the function body
    paren_depth = 1
    while i < n and paren_depth > 0:
        ch = script[i]
        if ch == "(":
            paren_depth += 1
        elif ch == ")":
            paren_depth -= 1
        i += 1
    while i < n and script[i] != "{":
        i += 1
    assert i < n and script[i] == "{", f"Could not locate body of {func_name}"

    start = i
    depth = 0
    in_str: str | None = None
    prev_non_ws = ""
    while i < n:
        ch = script[i]
        nxt = script[i + 1] if i + 1 < n else ""
        if in_str is not None:
            if ch == "\\":
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch == "/" and nxt == "/":
            nl = script.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            continue
        if ch == "/" and nxt == "*":
            end_c = script.find("*/", i + 2)
            i = n if end_c == -1 else end_c + 2
            continue
        if ch == "/" and prev_non_ws in (
            "(",
            ",",
            "=",
            ":",
            "[",
            "!",
            "&",
            "|",
            "?",
            "{",
            "}",
            ";",
        ):
            j = i + 1
            in_cls = False
            while j < n and script[j] != "\n":
                if script[j] == "\\":
                    j += 2
                    continue
                if script[j] == "[":
                    in_cls = True
                elif script[j] == "]":
                    in_cls = False
                elif script[j] == "/" and not in_cls:
                    i = j + 1
                    prev_non_ws = "/"
                    break
                j += 1
            else:
                i += 1
            continue
        if ch in ("'", '"', "`"):
            in_str = ch
            prev_non_ws = ch
            i += 1
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return script[start : i + 1]
        if not ch.isspace():
            prev_non_ws = ch
        i += 1
    raise AssertionError(f"Unbalanced braces in JS function {func_name}")


def _expand_js_function_with_callees(script: str, func_name: str, max_depth: int = 2) -> str:
    visited = set()
    chunks = []

    def visit(name: str, depth: int):
        if name in visited or depth < 0:
            return
        if re.search(rf"\b(?:async\s+)?function\s+{re.escape(name)}\s*\(", script) is None:
            return
        visited.add(name)
        body = _extract_js_function(script, name)
        chunks.append(body)
        if depth > 0:
            for callee in re.findall(r"\b([A-Za-z_$][A-Za-z0-9_$]*)\s*\(", body):
                visit(callee, depth - 1)

    visit(func_name, max_depth)
    assert chunks, f"Missing JS function {func_name} in inline <script>"
    return "\n".join(chunks)


def test_criterion_10_document_stylesheet_and_script_contract(client):
    resp = client.get("/")
    assert resp.status_code == 200, resp.text
    html = resp.text

    parser = _SimpleDOMParser()
    parser.feed(html)
    root = parser.root

    # Zero external <script>, <link>, or <img> URLs
    for node in root.iter_descendants():
        if node.tag in ("script", "img"):
            url = (node.attrs.get("src") or "").strip().lower()
        elif node.tag == "link":
            url = (node.attrs.get("href") or "").strip().lower()
        else:
            continue
        assert not url.startswith(("http://", "https://", "//")), (
            f"External URL not allowed: <{node.tag}> {url}"
        )

    tab_ret = root.find_by_id("tab-retirement")
    assert tab_ret is not None and tab_ret.tag == "section"

    ret_form = tab_ret.find_by_id("retirement-form")
    assert ret_form is not None

    bt_groups = [n for n in ret_form.iter_descendants() if "ret-bond-tent-group" in n.classes]
    assert len(bt_groups) == 1
    bt_group = bt_groups[0]

    enabled_input = bt_group.find_by_id("ret-bond-tent-enabled")
    assert enabled_input is not None and enabled_input.tag == "input"
    assert enabled_input.attrs.get("type") == "checkbox"
    assert "checked" not in enabled_input.attrs

    fields_wrap = bt_group.find_by_id("ret-bond-tent-fields-wrap")
    assert fields_wrap is not None

    sleeve_select = fields_wrap.find_by_id("ret-bond-tent-sleeve-type")
    assert sleeve_select is not None and sleeve_select.tag == "select"
    options = [c for c in sleeve_select.iter_descendants() if c.tag == "option"]
    option_values = [opt.attrs.get("value") for opt in options]
    assert option_values == [
        "treasury_ladder",
        "tips_ladder",
        "intermediate_bond",
        "cd_money_market",
        "custom",
    ]
    selected_opts = [opt.attrs.get("value") for opt in options if "selected" in opt.attrs]
    assert selected_opts in ([], ["treasury_ladder"])

    state_exempt = fields_wrap.find_by_id("ret-bond-tent-state-exempt")
    assert state_exempt is not None and state_exempt.tag == "input"
    assert state_exempt.attrs.get("type") == "checkbox"
    assert "checked" in state_exempt.attrs
    assert "disabled" in state_exempt.attrs

    expected_inputs = {
        "ret-bond-tent-peak-shift": ("0", "100", "40"),
        "ret-bond-tent-years-before": ("0", "20", "5"),
        "ret-bond-tent-years-after": ("0", "30", "10"),
        "ret-bond-tent-bond-return": ("-10", "20", "4"),
        "ret-bond-tent-tips-real-yield": ("-5", "15", "2"),
        "ret-bond-tent-bond-vol": ("0", "30", "2"),
    }
    for input_id, (exp_min, exp_max, exp_val) in expected_inputs.items():
        inp = fields_wrap.find_by_id(input_id)
        assert inp is not None and inp.tag == "input", f"Missing #{input_id}"
        assert inp.attrs.get("min") == exp_min, input_id
        assert inp.attrs.get("max") == exp_max, input_id
        assert inp.attrs.get("value") == exp_val, input_id

    assert fields_wrap.find_by_id("ret-bond-tent-bond-return-wrap") is not None
    assert fields_wrap.find_by_id("ret-bond-tent-tips-real-yield-wrap") is not None

    # Card placement and contents inside <section id="tab-retirement">
    compare_card = tab_ret.find_by_id("ret-compare-card")
    bt_card = tab_ret.find_by_id("ret-bond-tent-card")
    line_chart = tab_ret.find_by_id("retirement-line-chart")
    assert compare_card is not None
    assert bt_card is not None
    assert line_chart is not None

    bt_style = (bt_card.attrs.get("style") or "").replace(" ", "").lower()
    assert "display:none" in bt_style

    assert bt_card.parent is compare_card.parent
    siblings = bt_card.parent.children
    assert siblings.index(bt_card) == siblings.index(compare_card) + 1
    assert compare_card.order < bt_card.order < line_chart.order

    assert bt_card.find_by_id("ret-bond-tent-verdict") is not None
    assert bt_card.find_by_id("ret-bond-tent-tbody") is not None
    bt_chart = bt_card.find_by_id("retirement-bond-tent-chart")
    assert bt_chart is not None
    assert bt_chart.has_ancestor(lambda n: n is not bt_card and "chart-scroll-wrap" in n.classes)

    # Stylesheet & inline script checks
    styles = "\n".join("".join(n.text_parts) for n in root.iter_descendants() if n.tag == "style")
    scripts = "\n".join("".join(n.text_parts) for n in root.iter_descendants() if n.tag == "script")
    assert "tabular-nums" in styles or "tabular-nums" in scripts

    submit_body = _expand_js_function_with_callees(scripts, "submitRetirement", max_depth=1)
    for field in BOND_TENT_FIELDS:
        assert field in submit_body, f"submitRetirement must send {field}"

    load_body = _expand_js_function_with_callees(scripts, "loadRetirementTab", max_depth=2)
    for field in BOND_TENT_FIELDS:
        assert field in load_body, f"loadRetirementTab must populate {field}"

    promote_body = _expand_js_function_with_callees(scripts, "confirmScenarioAction", max_depth=2)
    assert "bond_tent_enabled" in promote_body and "bond_tent_sleeve_type" in promote_body

    sleeve_change_body = _expand_js_function_with_callees(
        scripts, "onBondTentSleeveTypeChange", max_depth=2
    )
    assert "ret-bond-tent-bond-return-wrap" in sleeve_change_body
    assert "ret-bond-tent-tips-real-yield-wrap" in sleeve_change_body
    assert "ret-bond-tent-state-exempt" in sleeve_change_body
    assert "disabled" in sleeve_change_body
    for sleeve in (
        "treasury_ladder",
        "tips_ladder",
        "intermediate_bond",
        "cd_money_market",
        "custom",
    ):
        assert sleeve in scripts

    render_cmp_own = _extract_js_function(scripts, "renderBondTentComparison")
    render_cmp_body = _expand_js_function_with_callees(
        scripts, "renderBondTentComparison", max_depth=2
    )
    assert "fmt0" in render_cmp_body or "fmtShort" in render_cmp_body
    assert "\u2212$" not in render_cmp_own

    year_table_body = _expand_js_function_with_callees(
        scripts, "renderRetirementYearTable", max_depth=2
    )
    assert "bond_tent_shift_pct" in year_table_body
    assert "Bond tent" in year_table_body
    for line in year_table_body.splitlines():
        if "flagged" in line:
            assert "bond_tent_shift_pct" not in line

    report_body = _expand_js_function_with_callees(scripts, "renderPlanReport", max_depth=2)
    assert "Bond tent" in report_body
    assert "bond_tent_sleeve_type" in report_body
    assert "state-tax exempt" in report_body
