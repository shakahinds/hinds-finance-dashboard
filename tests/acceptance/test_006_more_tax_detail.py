"""Acceptance tests for Spec 006: More tax detail — NIIT, IRMAA, senior deduction, yearly dividend tax."""

from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest

NEW_PROJECTION_FIELDS = (
    "dividend_income",
    "dividend_tax",
    "niit_tax",
    "irmaa_surcharge",
    "magi",
    "senior_deduction",
)

NEW_SUMMARY_FIELDS = (
    "lifetime_niit_real",
    "lifetime_irmaa_real",
    "lifetime_dividend_tax_real",
    "irmaa_cliff_years",
)


def _current_year() -> int:
    return datetime.now(timezone.utc).year


def _add_account(
    client,
    *,
    name: str,
    acct_type: str,
    tax_treatment: str,
    balance: float,
    owner: str = "Shaka",
    month: str | None = None,
) -> dict:
    if month is None:
        month = f"{_current_year()}-11"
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
    acct = resp.json()
    nw = client.post(
        "/api/networth",
        json={
            "account_id": acct["id"],
            "month": month,
            "balance": balance,
        },
    )
    assert nw.status_code in (200, 201), nw.text
    return acct


def _household_dict(data: dict) -> dict:
    if isinstance(data.get("household"), dict):
        return data["household"]
    if isinstance(data.get("assumptions"), dict):
        return data["assumptions"]
    return data


def _save_plan(client, payload: dict) -> dict:
    resp = client.post("/api/retirement", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _base_plan(y: int, **overrides) -> dict:
    base = {
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "healthcare_inflation_pct": 0.0,
        "return_volatility_pct": 0.0,
        "retirement_spending_monthly": 0.0,
        "other_income_monthly": 0.0,
        "people": [
            {
                "name": "Shaka",
                "birth_year": y - 64,
                "retirement_age": 64,
                "life_expectancy": 68,
            }
        ],
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# Criterion 1: Auth, defaults, persistence, report/plan, and validation
# ---------------------------------------------------------------------------


def test_c1_auth_defaults_persistence_report_and_validation(client) -> None:
    saved_cookies = dict(client.cookies)
    client.cookies.clear()
    assert client.get("/api/retirement").status_code == 401
    for name, value in saved_cookies.items():
        client.cookies.set(name, value)

    y = _current_year()
    _add_account(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100_000.0,
    )

    # Save plan omitting taxable_dividend_yield_pct and senior_bonus_deduction_enabled
    post_data = _save_plan(client, _base_plan(y))
    get_resp = client.get("/api/retirement")
    assert get_resp.status_code == 200, get_resp.text
    get_data = get_resp.json()

    report_resp = client.get("/api/report/plan")
    assert report_resp.status_code == 200, report_resp.text
    rep_hh = _household_dict(report_resp.json()["retirement"])

    for hh in (_household_dict(post_data), _household_dict(get_data), rep_hh):
        assert hh.get("taxable_dividend_yield_pct") == 1.5
        assert hh.get("senior_bonus_deduction_enabled") is False

    for data in (post_data, get_data):
        rows = data["projection"]
        assert len(rows) >= 2
        for row in rows:
            for key in NEW_PROJECTION_FIELDS:
                assert key in row, f"Missing projection field {key!r} on year {row.get('year')}"
        for key in NEW_PROJECTION_FIELDS:
            assert rows[0][key] == 0.0
        for key in NEW_SUMMARY_FIELDS:
            assert key in data["summary"], f"Missing summary field {key!r}"

    # Save custom values (3.0, True) and verify persistence
    _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=3.0,
            senior_bonus_deduction_enabled=True,
        ),
    )
    get_custom = _household_dict(client.get("/api/retirement").json())
    rep_custom = _household_dict(client.get("/api/report/plan").json()["retirement"])
    for hh in (get_custom, rep_custom):
        assert hh.get("taxable_dividend_yield_pct") == 3.0
        assert hh.get("senior_bonus_deduction_enabled") is True

    # Reset to (0.0, False) and verify persistence
    _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            senior_bonus_deduction_enabled=False,
        ),
    )
    get_zero = _household_dict(client.get("/api/retirement").json())
    rep_zero = _household_dict(client.get("/api/report/plan").json()["retirement"])
    for hh in (get_zero, rep_zero):
        assert hh.get("taxable_dividend_yield_pct") == 0.0
        assert hh.get("senior_bonus_deduction_enabled") is False

    # Validation: taxable_dividend_yield_pct < 0 or > 20 -> 400
    for bad in (-0.1, -5.0, 20.1, 100.0):
        resp = client.post(
            "/api/retirement",
            json=_base_plan(y, taxable_dividend_yield_pct=bad),
        )
        assert resp.status_code == 400, (
            f"Expected 400 for {bad}, got {resp.status_code}: {resp.text}"
        )


# ---------------------------------------------------------------------------
# Criterion 2: Permanent 65+ deduction & optional 2025-2028 senior bonus
# ---------------------------------------------------------------------------


def test_c2_senior_deduction_and_bonus_phaseout_and_sunset(client) -> None:
    y = _current_year()
    _add_account(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100_000.0,
    )

    # Single age 64, toggle off
    off_data = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            other_income_monthly=50_000.0 / 12.0,
            senior_bonus_deduction_enabled=False,
        ),
    )
    row1 = off_data["projection"][1]
    assert row1.get("senior_deduction") == pytest.approx(2050.0, abs=0.02)
    assert row1["taxes"] == pytest.approx(3574.0, abs=0.02)

    # Single age 64, toggle on
    on_data = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            other_income_monthly=50_000.0 / 12.0,
            senior_bonus_deduction_enabled=True,
        ),
    )
    if y == 2026:
        r1, r2, r3 = on_data["projection"][1:4]
        assert r1["year"] == 2027
        assert r1.get("senior_deduction") == pytest.approx(8050.0, abs=0.02)
        assert r1["taxes"] == pytest.approx(2854.0, abs=0.02)
        assert r2["year"] == 2028
        assert r2.get("senior_deduction") == pytest.approx(8050.0, abs=0.02)
        assert r2["taxes"] == pytest.approx(2854.0, abs=0.02)
        assert r3["year"] == 2029
        assert r3.get("senior_deduction") == pytest.approx(2050.0, abs=0.02)
        assert r3["taxes"] == pytest.approx(3574.0, abs=0.02)

    # Phaseout check at $125,000/yr ($50k above $75k -> 6% reduction = $3,000 bonus)
    # Also inside Single Tier 1 IRMAA ($109k < $125k <= $137k -> $1,148.40)
    ph_on = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            other_income_monthly=125_000.0 / 12.0,
            senior_bonus_deduction_enabled=True,
        ),
    )
    ph_off = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            other_income_monthly=125_000.0 / 12.0,
            senior_bonus_deduction_enabled=False,
        ),
    )
    if y == 2026:
        pon1 = ph_on["projection"][1]
        assert pon1.get("senior_deduction") == pytest.approx(5050.0, abs=0.02)
        assert pon1.get("irmaa_surcharge") == pytest.approx(1148.4, abs=0.02)
        assert pon1["taxes"] == pytest.approx(18707.4, abs=0.02)

        poff1 = ph_off["projection"][1]
        assert poff1.get("senior_deduction") == pytest.approx(2050.0, abs=0.02)
        assert poff1.get("irmaa_surcharge") == pytest.approx(1148.4, abs=0.02)
        assert poff1["taxes"] == pytest.approx(19390.4, abs=0.02)

    # MFJ both spouses age 64, $180,000/yr, toggle on
    mfj_data = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            other_income_monthly=180_000.0 / 12.0,
            senior_bonus_deduction_enabled=True,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 64,
                    "retirement_age": 64,
                    "life_expectancy": 68,
                },
                {
                    "name": "Candy",
                    "birth_year": y - 64,
                    "retirement_age": 64,
                    "life_expectancy": 68,
                },
            ],
        ),
    )
    if y == 2026:
        mr1 = mfj_data["projection"][1]
        mr3 = mfj_data["projection"][3]
        assert mr1.get("senior_deduction") == pytest.approx(11700.0, abs=0.02)
        assert mr1["taxes"] == pytest.approx(19366.0, abs=0.02)
        assert mr3.get("senior_deduction") == pytest.approx(3300.0, abs=0.02)
        assert mr3["taxes"] == pytest.approx(21214.0, abs=0.02)

    # Inflation indexing of permanent 65+ deduction (toggle off, 5% inflation)
    infl_data = _save_plan(
        client,
        _base_plan(
            y,
            inflation_pct=5.0,
            taxable_dividend_yield_pct=0.0,
            other_income_monthly=50_000.0 / 12.0,
            senior_bonus_deduction_enabled=False,
        ),
    )
    if y == 2026:
        assert infl_data["projection"][1].get("senior_deduction") == pytest.approx(2152.5, abs=0.02)


# ---------------------------------------------------------------------------
# Criterion 3: Yearly taxable dividend yield, basis, and drawdown identity
# ---------------------------------------------------------------------------


def test_c3_yearly_taxable_dividends_and_basis(client) -> None:
    y = _current_year()
    acct = _add_account(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100_000.0,
    )

    # Accumulation year with default taxable_dividend_yield_pct (1.5%)
    accum_default = _save_plan(
        client,
        _base_plan(
            y,
            taxable_cost_basis_pct=50.0,
            capital_gains_tax_rate_pct=20.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 60,
                    "retirement_age": 65,
                    "life_expectancy": 66,
                }
            ],
        ),
    )
    r1 = accum_default["projection"][1]
    assert r1.get("dividend_income") == pytest.approx(1500.0, abs=0.02)
    assert r1.get("dividend_tax") == pytest.approx(300.0, abs=0.02)
    assert r1["taxes"] == pytest.approx(300.0, abs=0.02)
    assert r1["taxable_balance"] == pytest.approx(99700.0, abs=0.02)
    assert r1["taxable_basis"] == pytest.approx(51200.0, abs=0.02)

    # Re-save with taxable_dividend_yield_pct: 0.0
    accum_zero = _save_plan(
        client,
        _base_plan(
            y,
            taxable_cost_basis_pct=50.0,
            capital_gains_tax_rate_pct=20.0,
            taxable_dividend_yield_pct=0.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 60,
                    "retirement_age": 65,
                    "life_expectancy": 66,
                }
            ],
        ),
    )
    rz1 = accum_zero["projection"][1]
    assert rz1.get("dividend_income") == pytest.approx(0.0, abs=0.02)
    assert rz1.get("dividend_tax") == pytest.approx(0.0, abs=0.02)
    assert rz1["taxes"] == pytest.approx(0.0, abs=0.02)
    assert rz1["taxable_balance"] == pytest.approx(100000.0, abs=0.02)
    assert rz1["taxable_basis"] == pytest.approx(50000.0, abs=0.02)
    assert accum_zero["summary"].get("lifetime_dividend_tax_real") == pytest.approx(0.0, abs=0.02)

    # Retired drawdown year with $200,000 taxable, 2.0% yield, $2,000/mo spending
    nw = client.post(
        "/api/networth",
        json={"account_id": acct["id"], "month": f"{y}-11", "balance": 200_000.0},
    )
    assert nw.status_code in (200, 201), nw.text
    drawdown = _save_plan(
        client,
        _base_plan(
            y,
            taxable_cost_basis_pct=50.0,
            capital_gains_tax_rate_pct=20.0,
            taxable_dividend_yield_pct=2.0,
            retirement_spending_monthly=2000.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 60,
                    "retirement_age": 60,
                    "life_expectancy": 66,
                }
            ],
        ),
    )
    rd1 = drawdown["projection"][1]
    assert rd1.get("dividend_income") == pytest.approx(4000.0, abs=0.02)
    assert rd1.get("dividend_tax") == pytest.approx(800.0, abs=0.02)
    assert rd1.get("magi", 0.0) >= 4000.0 - 0.02
    assert abs(rd1["total_spendable_income"] - rd1["total_outflow"]) <= 0.02


# ---------------------------------------------------------------------------
# Criterion 4: Automatic 3.8% NIIT (Single, MFJ, exempt RMD, unindexed)
# ---------------------------------------------------------------------------


def test_c4_niit_single_mfj_exempt_and_unindexed(client) -> None:
    y = _current_year()
    acct = _add_account(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=1_000_000.0,
    )

    # Single age 61, $1M brokerage, 5% yield ($50k div), $15k/mo other ($180k) -> MAGI $230k
    single = _save_plan(
        client,
        _base_plan(
            y,
            capital_gains_tax_rate_pct=15.0,
            taxable_dividend_yield_pct=5.0,
            retirement_spending_monthly=1000.0,
            other_income_monthly=15_000.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 61,
                    "retirement_age": 60,
                    "life_expectancy": 63,
                }
            ],
        ),
    )
    s1 = single["projection"][1]
    assert s1.get("dividend_income") == pytest.approx(50_000.0, abs=0.02)
    assert s1.get("magi") == pytest.approx(230_000.0, abs=0.02)
    assert s1.get("niit_tax") == pytest.approx(1140.0, abs=0.02)
    assert single["summary"].get("lifetime_niit_real", 0.0) >= 1140.0 - 0.02

    # Verify niit_tax is included in taxes (row has no IRMAA at age 62)
    assert s1["taxes"] >= s1["niit_tax"] + s1["dividend_tax"] - 0.02

    # Add second spouse (MFJ) with same $230k MAGI (<= $250k) -> niit_tax == 0
    mfj_zero = _save_plan(
        client,
        _base_plan(
            y,
            capital_gains_tax_rate_pct=15.0,
            taxable_dividend_yield_pct=5.0,
            retirement_spending_monthly=1000.0,
            other_income_monthly=15_000.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 61,
                    "retirement_age": 60,
                    "life_expectancy": 63,
                },
                {
                    "name": "Candy",
                    "birth_year": y - 61,
                    "retirement_age": 60,
                    "life_expectancy": 63,
                },
            ],
        ),
    )
    assert mfj_zero["projection"][1].get("niit_tax") == pytest.approx(0.0, abs=0.02)

    # MFJ with $800k brokerage ($40k div) and $260k/yr other -> MAGI $300k, NII $40k -> $1,520
    nw = client.post(
        "/api/networth",
        json={"account_id": acct["id"], "month": f"{y}-11", "balance": 800_000.0},
    )
    assert nw.status_code in (200, 201), nw.text
    mfj_hit = _save_plan(
        client,
        _base_plan(
            y,
            capital_gains_tax_rate_pct=15.0,
            taxable_dividend_yield_pct=5.0,
            retirement_spending_monthly=1000.0,
            other_income_monthly=260_000.0 / 12.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 61,
                    "retirement_age": 60,
                    "life_expectancy": 63,
                },
                {
                    "name": "Candy",
                    "birth_year": y - 61,
                    "retirement_age": 60,
                    "life_expectancy": 63,
                },
            ],
        ),
    )
    assert mfj_hit["projection"][1].get("niit_tax") == pytest.approx(1520.0, abs=0.02)

    # Unindexed threshold check with 10% inflation on Single $1M brokerage
    nw = client.post(
        "/api/networth",
        json={"account_id": acct["id"], "month": f"{y}-11", "balance": 1_000_000.0},
    )
    assert nw.status_code in (200, 201), nw.text
    infl = _save_plan(
        client,
        _base_plan(
            y,
            inflation_pct=10.0,
            capital_gains_tax_rate_pct=15.0,
            taxable_dividend_yield_pct=5.0,
            retirement_spending_monthly=1000.0,
            other_income_monthly=15_000.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 61,
                    "retirement_age": 60,
                    "life_expectancy": 64,
                }
            ],
        ),
    )
    row2 = infl["projection"][2]
    expected_niit = 0.038 * min(
        row2.get("dividend_income", 0.0), max(0.0, row2.get("magi", 0.0) - 200_000.0)
    )
    assert abs(row2.get("niit_tax", -1.0) - expected_niit) <= 0.05


def test_c4_niit_exempt_for_pretax_rmd_only(client) -> None:
    y = _current_year()
    _add_account(
        client,
        name="IRA",
        acct_type="retirement",
        tax_treatment="pretax",
        balance=3_000_000.0,
    )
    data = _save_plan(
        client,
        _base_plan(
            y,
            other_income_monthly=15_000.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 74,
                    "retirement_age": 65,
                    "life_expectancy": 78,
                }
            ],
        ),
    )
    r1 = data["projection"][1]
    assert r1["rmd"] > 100_000.0
    assert r1.get("magi", 0.0) > 300_000.0
    assert r1.get("niit_tax") == pytest.approx(0.0, abs=0.02)


# ---------------------------------------------------------------------------
# Criterion 5: 2026 CMS IRMAA tiers, 2-year lookback, MFJ survivor & indexing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("annual_income", "expected_irmaa"),
    [
        (109_000.0, 0.0),
        (109_001.0, 1148.4),
        (137_001.0, 2884.8),
        (171_001.0, 4620.0),
        (205_001.0, 6355.2),
        (500_000.0, 6936.0),
    ],
)
def test_c5_irmaa_single_tier_boundaries(
    client, annual_income: float, expected_irmaa: float
) -> None:
    y = _current_year()
    _add_account(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100_000.0,
    )
    data = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            other_income_monthly=annual_income / 12.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 64,
                    "retirement_age": 64,
                    "life_expectancy": 66,
                }
            ],
        ),
    )
    r1 = data["projection"][1]
    assert r1.get("irmaa_surcharge") == pytest.approx(expected_irmaa, abs=0.02)
    assert r1["taxes"] >= expected_irmaa - 0.02


def test_c5_irmaa_two_year_lookback_from_roth_conversion(client) -> None:
    y = _current_year()
    _add_account(
        client,
        name="IRA",
        acct_type="retirement",
        tax_treatment="pretax",
        balance=500_000.0,
    )
    _add_account(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100_000.0,
    )
    data = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            roth_conversion_strategy="fixed",
            roth_conversion_annual=150_000.0,
            roth_conversion_stop_age=64,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 62,
                    "retirement_age": 62,
                    "life_expectancy": 66,
                }
            ],
        ),
    )
    r1, r2, r3, r4 = data["projection"][1:5]
    assert r1.get("magi") == pytest.approx(150_000.0, abs=0.02)
    assert r1.get("irmaa_surcharge") == pytest.approx(0.0, abs=0.02)
    assert "IRMAA cliff (Tier 2): Roth conversion" in r1["flags"]

    assert r2["roth_conversion"] == pytest.approx(0.0, abs=0.02)
    assert r2.get("magi") == pytest.approx(0.0, abs=0.02)
    assert r2.get("irmaa_surcharge") == pytest.approx(0.0, abs=0.02)

    assert r3.get("irmaa_surcharge") == pytest.approx(2884.8, abs=0.02)
    assert r4.get("irmaa_surcharge") == pytest.approx(0.0, abs=0.02)


def test_c5_irmaa_mfj_per_person_survivor_and_indexing(client) -> None:
    y = _current_year()
    _add_account(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100_000.0,
    )
    couple = [
        {
            "name": "Shaka",
            "birth_year": y - 64,
            "retirement_age": 64,
            "life_expectancy": 67,
        },
        {
            "name": "Candy",
            "birth_year": y - 62,
            "retirement_age": 62,
            "life_expectancy": 68,
        },
    ]
    data = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            other_income_monthly=220_000.0 / 12.0,
            people=couple,
        ),
    )
    r1 = data["projection"][1]
    r3 = data["projection"][3]
    r4 = data["projection"][4]
    assert r1.get("irmaa_surcharge") == pytest.approx(1148.4, abs=0.02)
    assert r3.get("irmaa_surcharge") == pytest.approx(2296.8, abs=0.02)
    assert r4.get("irmaa_surcharge") == pytest.approx(6355.2, abs=0.02)

    if y == 2026:
        below = _save_plan(
            client,
            _base_plan(
                y,
                inflation_pct=5.0,
                taxable_dividend_yield_pct=0.0,
                other_income_monthly=225_000.0 / 12.0,
                people=couple,
            ),
        )
        above = _save_plan(
            client,
            _base_plan(
                y,
                inflation_pct=5.0,
                taxable_dividend_yield_pct=0.0,
                other_income_monthly=230_000.0 / 12.0,
                people=couple,
            ),
        )
        assert below["projection"][1].get("irmaa_surcharge") == pytest.approx(0.0, abs=0.02)
        assert above["projection"][1].get("irmaa_surcharge") == pytest.approx(1205.82, abs=0.02)


# ---------------------------------------------------------------------------
# Criterion 6: IRMAA cliff warning flags (age window & RMD trigger)
# ---------------------------------------------------------------------------


def test_c6_no_irmaa_cliff_warning_before_age_63(client) -> None:
    y = _current_year()
    _add_account(
        client,
        name="IRA",
        acct_type="retirement",
        tax_treatment="pretax",
        balance=500_000.0,
    )
    _add_account(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100_000.0,
    )
    data = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            roth_conversion_strategy="fixed",
            roth_conversion_annual=150_000.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 55,
                    "retirement_age": 55,
                    "life_expectancy": 60,
                }
            ],
        ),
    )
    for row in data["projection"]:
        assert not any(f.startswith("IRMAA cliff") for f in row["flags"]), row["flags"]
    assert data["summary"].get("irmaa_cliff_years") == 0


def test_c6_irmaa_cliff_flag_for_rmd(client) -> None:
    y = _current_year()
    _add_account(
        client,
        name="IRA",
        acct_type="retirement",
        tax_treatment="pretax",
        balance=3_000_000.0,
    )
    data = _save_plan(
        client,
        _base_plan(
            y,
            taxable_dividend_yield_pct=0.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 74,
                    "retirement_age": 65,
                    "life_expectancy": 78,
                }
            ],
        ),
    )
    r1 = data["projection"][1]
    assert r1.get("irmaa_surcharge") == pytest.approx(1148.4, abs=0.02)
    assert "IRMAA cliff (Tier 1): RMD" in r1["flags"]
    assert data["summary"].get("irmaa_cliff_years", 0) >= 1


# ---------------------------------------------------------------------------
# Criterion 7: GET / HTML, CSS, and inline script contract
# ---------------------------------------------------------------------------


def test_c7_frontend_html_css_js_contract(client) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    # Form controls under #retirement-form
    assert 'id="ret-dividend-yield"' in html
    div_match = re.search(r'<input[^>]*id="ret-dividend-yield"[^>]*>', html)
    assert div_match, "Missing #ret-dividend-yield input"
    div_tag = div_match.group(0)
    assert 'type="number"' in div_tag
    assert 'min="0"' in div_tag
    assert 'max="20"' in div_tag
    assert 'value="1.5"' in div_tag

    assert 'id="ret-senior-bonus"' in html
    bonus_match = re.search(r'<input[^>]*id="ret-senior-bonus"[^>]*>', html)
    assert bonus_match, "Missing #ret-senior-bonus input"
    bonus_tag = bonus_match.group(0)
    assert 'type="checkbox"' in bonus_tag
    assert "checked" not in bonus_tag

    # JS wiring
    assert "['ret-dividend-yield', 'taxable_dividend_yield_pct']" in html
    assert "senior_bonus_deduction_enabled" in html

    # Warnings, conversion comparison, chart, and table hooks
    assert "irmaa_cliff_years" in html
    assert "lifetime_irmaa_real" in html
    assert "Lifetime IRMAA surcharges" in html
    for token in (
        "dividend_income",
        "dividend_tax",
        "niit_tax",
        "irmaa_surcharge",
        "senior_deduction",
    ):
        assert token in html, f"Expected {token!r} in frontend script"
    assert "IRMAA cliff" in html

    # Money formatting hygiene
    assert "formatWholeMoney" in html
    assert "formatCompactMoney" in html
    assert not re.search(r"\$\$\{[^}]*\.toFixed\(2\)\}", html)
    assert "\u2212$" not in html
