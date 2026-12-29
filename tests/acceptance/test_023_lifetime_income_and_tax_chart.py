"""Acceptance tests for spec 023: Lifetime income and tax chart (API criteria 1-8)."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

NEW_PROJECTION_FIELDS = (
    "living_spending",
    "total_spendable_income",
    "total_outflow",
    "total_spendable_income_real",
    "total_outflow_real",
)


def _current_utc_year() -> int:
    return datetime.now(timezone.utc).year


def _create_account_with_balance(
    client,
    *,
    name: str,
    account_type: str,
    tax_treatment: str,
    balance: float | None = None,
    owner: str = "Shaka",
) -> dict:
    acct_resp = client.post(
        "/api/accounts",
        json={
            "name": name,
            "type": account_type,
            "tax_treatment": tax_treatment,
            "owner": owner,
        },
    )
    assert acct_resp.status_code in (200, 201), acct_resp.text
    acct = acct_resp.json()
    if balance is not None:
        nw_resp = client.post(
            "/api/networth",
            json={
                "month": "2026-11",
                "account_id": acct["id"],
                "balance": balance,
            },
        )
        assert nw_resp.status_code in (200, 201), nw_resp.text
    return acct


def _save_and_read_plan(client, payload: dict) -> tuple[dict, dict]:
    base = {
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "taxable_dividend_yield_pct": 0.0,
        "healthcare_inflation_pct": 0.0,
        "return_volatility_pct": 0.0,
        "retirement_spending_monthly": None,
        "other_income_monthly": 0.0,
    }
    post_resp = client.post("/api/retirement", json={**base, **payload})
    assert post_resp.status_code == 200, post_resp.text
    get_resp = client.get("/api/retirement")
    assert get_resp.status_code == 200, get_resp.text
    return post_resp.json(), get_resp.json()


def _assert_new_fields_present(projection: list[dict]) -> None:
    assert projection, "Expected non-empty projection"
    for idx, row in enumerate(projection):
        missing = [field for field in NEW_PROJECTION_FIELDS if field not in row]
        assert not missing, f"projection[{idx}] (year={row.get('year')}) missing fields: {missing}"


def test_023_criterion_1_new_keys_zero_row0_and_auth_required(client):
    """Criterion 1: Every row has the 5 new keys, row 0 is 0.0 in POST & GET, and unauth GET returns 401."""
    y = _current_utc_year()
    post_data, get_data = _save_and_read_plan(
        client,
        {
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 50,
                    "retirement_age": 60,
                    "life_expectancy": 65,
                }
            ],
        },
    )

    client.cookies.clear()
    unauth_resp = client.get("/api/retirement")
    assert unauth_resp.status_code == 401

    for label, data in (("POST", post_data), ("GET", get_data)):
        projection = data["projection"]
        assert projection[0]["year"] == y, label
        _assert_new_fields_present(projection)
        for field in NEW_PROJECTION_FIELDS:
            assert projection[0][field] == 0.0, f"{label} row 0 {field}"


def test_023_criterion_2_no_double_count_of_healthcare_or_capital_gains_tax(client):
    """Criterion 2: Pre-Medicare healthcare and taxable capital gains tax are not double-counted in total_outflow."""
    y = _current_utc_year()
    _create_account_with_balance(
        client,
        name="Brokerage",
        account_type="investment",
        tax_treatment="taxable",
        balance=200000.0,
    )
    post_data, get_data = _save_and_read_plan(
        client,
        {
            "taxable_cost_basis_pct": 50.0,
            "capital_gains_tax_rate_pct": 20.0,
            "healthcare_inflation_pct": 0.0,
            "retirement_spending_monthly": 2000.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 60,
                    "retirement_age": 60,
                    "life_expectancy": 65,
                    "pre_medicare_health_monthly": 500.0,
                }
            ],
        },
    )

    for data in (post_data, get_data):
        row1 = data["projection"][1]
        assert row1["year"] == y + 1
        assert row1["phase"] == "drawdown"
        assert row1["healthcare"] == 6000.0
        assert row1["need"] == 30000.0
        assert row1["taxes"] == 3333.33
        assert row1["capital_gains_tax"] == 3333.33

        _assert_new_fields_present(data["projection"])
        assert row1["living_spending"] == 24000.0
        assert row1["total_outflow"] == 33333.33
        assert row1["total_spendable_income"] == 33333.33
        assert row1["total_outflow_real"] == 33333.33
        assert row1["total_spendable_income_real"] == 33333.33


def test_023_criterion_3_early_withdrawal_penalties_and_other_income(client):
    """Criterion 3: Pre-59.5 early-withdrawal penalties count in total_outflow at age 58 and drop to 0 at age 60."""
    y = _current_utc_year()
    _create_account_with_balance(
        client,
        name="Pre-tax 401k",
        account_type="retirement",
        tax_treatment="pretax",
        balance=100000.0,
    )
    post_data, get_data = _save_and_read_plan(
        client,
        {
            "retirement_spending_monthly": 1500.0,
            "other_income_monthly": 500.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 57,
                    "retirement_age": 57,
                    "life_expectancy": 60,
                }
            ],
        },
    )

    for data in (post_data, get_data):
        row1 = data["projection"][1]
        assert row1["year"] == y + 1
        assert row1["other_income"] == 6000.0
        assert row1["withdrawal_pretax"] == 13737.5
        assert row1["taxes"] == 363.75
        assert row1["penalties"] == 1373.75

        row3 = data["projection"][3]
        assert row3["year"] == y + 3
        assert row3["penalties"] == 0.0
        assert row3["withdrawal_pretax"] == 12211.11
        assert row3["taxes"] == 211.11

        _assert_new_fields_present(data["projection"])
        assert row1["living_spending"] == 18000.0
        assert row1["total_spendable_income"] == 19737.5
        assert row1["total_outflow"] == 19737.5

        assert row3["total_spendable_income"] == 18211.11
        assert row3["total_outflow"] == 18211.11


def test_023_criterion_4_roth_conversion_excluded_from_spendable_income(client):
    """Criterion 4: Fixed Roth conversion is excluded from total_spendable_income while its tax is funded and counted in total_outflow."""
    y = _current_utc_year()
    _create_account_with_balance(
        client,
        name="Traditional IRA",
        account_type="retirement",
        tax_treatment="pretax",
        balance=200000.0,
    )
    _create_account_with_balance(
        client,
        name="Brokerage",
        account_type="investment",
        tax_treatment="taxable",
        balance=100000.0,
    )
    post_data, get_data = _save_and_read_plan(
        client,
        {
            "taxable_cost_basis_pct": 100.0,
            "retirement_spending_monthly": 1000.0,
            "roth_conversion_strategy": "fixed",
            "roth_conversion_annual": 50000.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 64,
                    "retirement_age": 64,
                    "life_expectancy": 70,
                }
            ],
        },
    )

    for data in (post_data, get_data):
        row1 = data["projection"][1]
        assert row1["year"] == y + 1
        assert row1["roth_conversion"] == 50000.0
        assert row1["withdrawal_taxable"] == 15574.0
        assert row1["taxes"] == 3574.0

        _assert_new_fields_present(data["projection"])
        assert row1["living_spending"] == 12000.0
        assert row1["total_spendable_income"] == 15574.0
        assert row1["total_outflow"] == 15574.0


def test_023_criterion_5a_shortfall_and_roth_withdrawal(client):
    """Criterion 5 (Shortfall + Roth withdrawal): Outflow exceeds spendable income by exact shortfall amount."""
    y = _current_utc_year()
    _create_account_with_balance(
        client,
        name="Brokerage",
        account_type="investment",
        tax_treatment="taxable",
        balance=10000.0,
    )
    _create_account_with_balance(
        client,
        name="Roth IRA",
        account_type="retirement",
        tax_treatment="roth",
        balance=5000.0,
    )
    post_data, get_data = _save_and_read_plan(
        client,
        {
            "taxable_cost_basis_pct": 100.0,
            "retirement_spending_monthly": 2000.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 65,
                    "retirement_age": 65,
                    "life_expectancy": 68,
                    "ss_claim_age": 65,
                    "ss_monthly_benefit": 500.0,
                }
            ],
        },
    )

    for data in (post_data, get_data):
        row1 = data["projection"][1]
        assert row1["ss_income"] == 6000.0
        assert row1["withdrawal_taxable"] == 10000.0
        assert row1["withdrawal_roth"] == 5000.0
        assert row1["shortfall"] == 3000.0

        row2 = data["projection"][2]
        assert row2["ss_income"] == 6000.0
        assert row2["shortfall"] == 18000.0

        _assert_new_fields_present(data["projection"])
        assert row1["total_spendable_income"] == 21000.0
        assert row1["total_outflow"] == 24000.0
        assert row1["total_outflow"] - row1["total_spendable_income"] == row1["shortfall"]

        assert row2["total_spendable_income"] == 6000.0
        assert row2["total_outflow"] == 24000.0
        assert row2["total_outflow"] - row2["total_spendable_income"] == row2["shortfall"]


def test_023_criterion_5b_rmd_surplus(client):
    """Criterion 5 (RMD surplus): Spendable income exceeds total outflow by the reinvested RMD surplus."""
    y = _current_utc_year()
    _create_account_with_balance(
        client,
        name="Traditional IRA",
        account_type="retirement",
        tax_treatment="pretax",
        balance=246000.0,
    )
    post_data, get_data = _save_and_read_plan(
        client,
        {
            "taxable_cost_basis_pct": 100.0,
            "retirement_spending_monthly": 500.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 74,
                    "retirement_age": 65,
                    "life_expectancy": 76,
                }
            ],
        },
    )

    for data in (post_data, get_data):
        row1 = data["projection"][1]
        assert row1["rmd"] == 10000.0
        assert row1["taxes"] == 0.0

        _assert_new_fields_present(data["projection"])
        assert row1["living_spending"] == 6000.0
        assert row1["total_spendable_income"] == 10000.0
        assert row1["total_outflow"] == 6000.0
        assert row1["total_spendable_income"] - row1["total_outflow"] == 4000.0


def test_023_criterion_6_accumulation_rsu_vest_and_tax(client, db_conn):
    """Criterion 6: Accumulation year RSU vest puts after-tax vest in spendable income and sell-to-cover tax in total_outflow."""
    y = _current_utc_year()
    acct = _create_account_with_balance(
        client,
        name="Equity Account",
        account_type="investment",
        tax_treatment="taxable",
    )
    db_conn.execute(
        """
        INSERT INTO equity_grants (
            account_id, award_year, grant_price, vested_quantity,
            unvested_quantity, current_value, next_vest_date, as_of_date
        )
        VALUES (?, ?, 1, 0, 100, 10000.0, ?, '2026-12-01')
        """,
        (acct["id"], y - 1, f"{y + 1}-03-15"),
    )
    db_conn.commit()

    post_data, get_data = _save_and_read_plan(
        client,
        {
            "rsu_vest_tax_rate_pct": 40.0,
            "retirement_spending_monthly": None,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 50,
                    "retirement_age": 60,
                    "life_expectancy": 65,
                }
            ],
        },
    )

    for data in (post_data, get_data):
        row1 = data["projection"][1]
        assert row1["year"] == y + 1
        assert row1["phase"] == "accumulation"
        assert row1["rsu_vest_after_tax"] == 6000.0
        assert row1["taxes"] == 4000.0

        row2 = data["projection"][2]
        assert row2["year"] == y + 2

        _assert_new_fields_present(data["projection"])
        assert row1["living_spending"] == 0.0
        assert row1["total_spendable_income"] == 6000.0
        assert row1["total_outflow"] == 4000.0
        assert row1["total_spendable_income_real"] == 6000.0
        assert row1["total_outflow_real"] == 4000.0

        for field in NEW_PROJECTION_FIELDS:
            assert row2[field] == 0.0, f"row 2 {field}"


def test_023_criterion_7_start_of_year_inflation_deflation(client):
    """Criterion 7: Real-dollar fields deflate start-of-year flows by (1 + inflation_pct / 100) ** (i - 1)."""
    y = _current_utc_year()
    _create_account_with_balance(
        client,
        name="Brokerage",
        account_type="investment",
        tax_treatment="taxable",
        balance=500000.0,
    )
    post_data, get_data = _save_and_read_plan(
        client,
        {
            "taxable_cost_basis_pct": 100.0,
            "inflation_pct": 10.0,
            "capital_gains_tax_rate_pct": 0.0,
            "retirement_spending_monthly": 2000.0,
            "other_income_monthly": 500.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 64,
                    "retirement_age": 64,
                    "life_expectancy": 70,
                    "ss_claim_age": 65,
                    "ss_monthly_benefit": 1000.0,
                }
            ],
        },
    )

    for data in (post_data, get_data):
        _assert_new_fields_present(data["projection"])

        row1 = data["projection"][1]
        assert row1["living_spending"] == 24000.0
        assert row1["total_spendable_income"] == 24000.0
        assert row1["total_outflow"] == 24000.0
        assert row1["total_spendable_income_real"] == 24000.0
        assert row1["total_outflow_real"] == 24000.0

        row3 = data["projection"][3]
        assert row3["living_spending"] == 29040.0
        assert row3["total_spendable_income"] == 29040.0
        assert row3["total_outflow"] == 29040.0
        assert row3["total_spendable_income_real"] == 24000.0
        assert row3["total_outflow_real"] == 24000.0


def test_023_criterion_8_demo_seed_projection_flows(client):
    """Criterion 8: Demo seed database produces expected 49-row projection flows in nominal and today's dollars."""
    from scripts.seed_demo_db import seed

    y = _current_utc_year()
    seed(client)

    resp = client.get("/api/retirement")
    assert resp.status_code == 200, resp.text
    projection = resp.json()["projection"]

    assert len(projection) == 49
    assert all(r["phase"] == "accumulation" for r in projection[1:10])
    assert all(r["phase"] == "drawdown" for r in projection[10:])
    assert projection[1]["year"] == y + 1
    assert projection[10]["year"] == y + 10

    _assert_new_fields_present(projection)

    for field in NEW_PROJECTION_FIELDS:
        assert projection[0][field] == 0.0

    row1 = projection[1]
    assert row1["total_spendable_income"] == pytest.approx(24013.5, abs=0.05)
    assert row1["total_outflow"] == pytest.approx(13202.7, abs=0.05)
    assert row1["total_spendable_income_real"] == pytest.approx(24013.5, abs=0.05)
    assert row1["total_outflow_real"] == pytest.approx(13202.7, abs=0.05)

    row10 = projection[10]
    assert row10["living_spending"] == pytest.approx(134877.2, abs=0.01)
    assert row10["total_spendable_income"] == pytest.approx(row10["total_outflow"], abs=0.01)
    assert row10["total_outflow"] > 134877.2
    assert row10["total_spendable_income_real"] == pytest.approx(
        row10["total_outflow_real"], abs=0.01
    )

    for i in range(10, len(projection)):
        row = projection[i]
        assert abs(row["total_spendable_income"] - row["total_outflow"]) <= 0.01
        assert abs(row["total_spendable_income_real"] - row["total_outflow_real"]) <= 0.01
        assert abs(row["living_spending"] / (1.025 ** (i - 1)) - 108000.0) <= 0.02
