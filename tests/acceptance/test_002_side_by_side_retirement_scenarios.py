"""Acceptance tests for 002: Side-by-side retirement scenarios (Issue #2)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from html.parser import HTMLParser
from typing import Any, Optional

import pytest


def _utc_year() -> int:
    return datetime.now(timezone.utc).year


def _create_account_with_balance(
    client: Any,
    *,
    name: str = "Brokerage",
    acct_type: str = "investment",
    tax_treatment: str = "taxable",
    owner: str = "Shaka",
    balance: float = 600000.0,
    month: Optional[str] = None,
) -> dict[str, Any]:
    y = _utc_year()
    acct_resp = client.post(
        "/api/accounts",
        json={
            "name": name,
            "type": acct_type,
            "tax_treatment": tax_treatment,
            "owner": owner,
        },
    )
    assert acct_resp.status_code == 200, acct_resp.text
    acct = acct_resp.json()
    nw_resp = client.post(
        "/api/networth",
        json={
            "month": month or f"{y}-11",
            "account_id": acct["id"],
            "balance": balance,
        },
    )
    assert nw_resp.status_code == 200, nw_resp.text
    return acct


def _save_single_person_base_plan(
    client: Any,
    **overrides: Any,
) -> dict[str, Any]:
    y = _utc_year()
    payload: dict[str, Any] = {
        "annual_return_pct": 6.0,
        "inflation_pct": 2.0,
        "return_volatility_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "heir_tax_rate_pct": 0.0,
        "healthcare_inflation_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "retirement_spending_monthly": 3000.0,
        "other_income_monthly": 0.0,
        "people": [
            {
                "name": "Shaka",
                "birth_year": y - 60,
                "retirement_age": 62,
                "life_expectancy": 92,
                "ss_claim_age": 67,
                "ss_monthly_benefit": 2000.0,
            }
        ],
    }
    payload.update(overrides)
    resp = client.post("/api/retirement", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# Criterion 1: Authentication (401) & empty/no-plan behavior (null / 400)
# ---------------------------------------------------------------------------


def test_c1_unauthenticated_requests_return_401(client: Any) -> None:
    client.cookies.clear()

    assert client.get("/api/retirement/scenarios").status_code == 401
    assert client.post("/api/retirement/scenarios", json={"name": "Test"}).status_code == 401
    assert client.patch("/api/retirement/scenarios/1", json={"name": "Updated"}).status_code == 401
    assert client.delete("/api/retirement/scenarios/1").status_code == 401
    assert client.post("/api/retirement/scenarios/1/promote").status_code == 401


def test_c1_no_saved_plan_returns_null_on_get_and_400_on_post(
    client: Any,
) -> None:
    get_resp = client.get("/api/retirement/scenarios")
    assert get_resp.status_code == 200, get_resp.text
    assert get_resp.json() is None

    post_resp = client.post(
        "/api/retirement/scenarios",
        json={"name": "Premature Scenario"},
    )
    assert post_resp.status_code == 400


# ---------------------------------------------------------------------------
# Criterion 2: Built-in presets, deterministic MC, inflation floor, no-drawdown
# ---------------------------------------------------------------------------


def test_c2_builtin_presets_deterministic_mc_and_inflation_floor(
    client: Any,
) -> None:
    _create_account_with_balance(client, balance=750000.0)
    _save_single_person_base_plan(
        client,
        annual_return_pct=6.0,
        inflation_pct=2.5,
        return_volatility_pct=12.0,
        retirement_spending_monthly=3500.0,
    )

    ret_resp = client.get("/api/retirement")
    assert ret_resp.status_code == 200
    ret = ret_resp.json()

    resp1 = client.get("/api/retirement/scenarios")
    resp2 = client.get("/api/retirement/scenarios")
    assert resp1.status_code == 200, resp1.text
    assert resp2.status_code == 200, resp2.text

    d1 = resp1.json()
    d2 = resp2.json()
    assert d1["base_drawdown_configured"] is True
    assert d1["base_annual_return_pct"] == pytest.approx(6.0)
    assert d1["base_inflation_pct"] == pytest.approx(2.5)
    assert d1["people_names"] == ["Shaka"]
    assert d1["primary_person"] == "Shaka"

    scenarios = d1["scenarios"]
    assert [s["id"] for s in scenarios] == [
        "preset_optimistic",
        "preset_average",
        "preset_pessimistic",
    ]
    for s in scenarios:
        assert s["kind"] == "builtin"
        assert s["custom_id"] is None
        assert s["drawdown_configured"] is True
        assert s["mc_success_pct"] is not None

    # Deterministic seeded Monte Carlo across repeated calls
    assert [s["mc_success_pct"] for s in scenarios] == [
        s["mc_success_pct"] for s in d2["scenarios"]
    ]

    opt, avg, pess = scenarios
    assert opt["is_base_plan"] is False
    assert avg["is_base_plan"] is True
    assert pess["is_base_plan"] is False

    # preset_average matches GET /api/retirement and has zero deltas
    assert avg["ending_balance_real"] == ret["summary"]["balance_at_plan_end_real"]
    assert avg["lifetime_taxes_real"] == ret["summary"]["lifetime_taxes_real"]
    assert avg["depletion_year"] == ret["summary"]["depletion_year"]
    assert avg["mc_success_pct"] == ret["monte_carlo"]["success_pct"]
    assert avg["ending_balance_delta_real"] == 0.0
    assert avg["lifetime_taxes_delta_real"] == 0.0
    assert avg["mc_success_delta_pct"] == 0.0

    # Relative preset offsets
    assert opt["annual_return_pct"] == round(6.0 + 1.5, 4)
    assert opt["inflation_pct"] == round(max(0.0, 2.5 - 0.5), 4)
    assert pess["annual_return_pct"] == round(6.0 - 1.5, 4)
    assert pess["inflation_pct"] == round(2.5 + 1.0, 4)

    # Monotonic ordering across Optimistic >= Average >= Pessimistic
    assert opt["mc_success_pct"] >= avg["mc_success_pct"] >= pess["mc_success_pct"]
    assert opt["ending_balance_real"] >= avg["ending_balance_real"] >= pess["ending_balance_real"]

    # Inflation floor at 0.0 when Base Plan has inflation_pct = 0.2
    _save_single_person_base_plan(
        client,
        annual_return_pct=6.0,
        inflation_pct=0.2,
        return_volatility_pct=12.0,
        retirement_spending_monthly=3500.0,
    )
    low_infl_resp = client.get("/api/retirement/scenarios")
    assert low_infl_resp.status_code == 200
    low_opt, _, low_pess = low_infl_resp.json()["scenarios"]
    assert low_opt["inflation_pct"] == 0.0
    assert low_pess["inflation_pct"] == round(0.2 + 1.0, 4)


def test_c2_builtin_presets_without_drawdown_configured(client: Any) -> None:
    _create_account_with_balance(client, balance=500000.0)
    _save_single_person_base_plan(
        client,
        retirement_spending_monthly=None,
        return_volatility_pct=12.0,
    )

    resp = client.get("/api/retirement/scenarios")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["base_drawdown_configured"] is False
    assert [s["id"] for s in data["scenarios"]] == [
        "preset_optimistic",
        "preset_average",
        "preset_pessimistic",
    ]
    for s in data["scenarios"]:
        assert s["drawdown_configured"] is False
        assert s["retirement_spending_monthly"] is None
        assert s["retirement_spending_annual"] is None
        assert s["mc_success_pct"] is None
        assert s["mc_success_delta_pct"] is None
        assert isinstance(s["trajectory"], list)
        assert len(s["trajectory"]) > 0
        pt = s["trajectory"][0]
        assert {"year", "ages", "balance_real", "balance", "shortfall"} <= set(pt.keys())


# ---------------------------------------------------------------------------
# Criterion 3: Cloning Base Plan & creating custom lever-override scenarios
# ---------------------------------------------------------------------------


def test_c3_create_base_clone_and_lever_override_scenarios(
    client: Any,
) -> None:
    y = _utc_year()
    _create_account_with_balance(
        client,
        name="Taxable Brokerage",
        tax_treatment="taxable",
        balance=400000.0,
    )
    _create_account_with_balance(
        client,
        name="Trad 401k",
        acct_type="retirement",
        tax_treatment="pretax",
        balance=500000.0,
    )

    base_resp = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "return_volatility_pct": 12.0,
            "retirement_spending_monthly": 5000.0,
            "roth_conversion_strategy": "none",
            "roth_conversion_bracket_pct": 22,
            "roth_conversion_annual": 0.0,
            "roth_conversion_stop_age": None,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 55,
                    "retirement_age": 62,
                    "life_expectancy": 92,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 2500.0,
                },
                {
                    "name": "Partner",
                    "birth_year": y - 53,
                    "retirement_age": 60,
                    "life_expectancy": 92,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 1800.0,
                },
            ],
        },
    )
    assert base_resp.status_code == 200, base_resp.text

    # 1. Base Clone omitting all lever fields
    clone_resp = client.post(
        "/api/retirement/scenarios",
        json={"name": "Base Clone"},
    )
    assert clone_resp.status_code == 200, clone_resp.text
    clone = clone_resp.json()
    assert clone["kind"] == "custom"
    assert isinstance(clone["custom_id"], int) and clone["custom_id"] > 0
    assert clone["id"] == f"custom_{clone['custom_id']}"
    assert clone["is_base_plan"] is False
    assert clone["name"] == "Base Clone"
    assert clone["annual_return_pct"] == 6.0
    assert clone["inflation_pct"] == 2.5
    assert clone["retirement_spending_monthly"] == 5000.0
    assert clone["retirement_spending_annual"] == 60000.0
    assert clone["roth_conversion_strategy"] == "none"
    assert clone["retirement_ages"] == {"Shaka": 62, "Partner": 60}
    assert clone["ss_claim_ages"] == {"Shaka": 67, "Partner": 67}
    assert clone["ending_balance_delta_real"] == 0.0
    assert clone["lifetime_taxes_delta_real"] == 0.0
    assert clone["mc_success_delta_pct"] == 0.0
    for p in clone["people"]:
        assert p["ss_monthly_benefit"] is None
        assert p["ss_benefit_auto_scaled"] is False

    # 2. Custom scenario overriding retirement age (partial people list) + spending
    later_resp = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Work Longer & Spend Less",
            "notes": "Delay Shaka retirement and trim budget",
            "retirement_spending_monthly": 4200.0,
            "people": [{"name": "Shaka", "retirement_age": 65, "ss_claim_age": 70}],
        },
    )
    assert later_resp.status_code == 200, later_resp.text
    later = later_resp.json()
    assert later["retirement_ages"] == {"Shaka": 65, "Partner": 60}
    assert later["ss_claim_ages"] == {"Shaka": 70, "Partner": 67}
    assert later["retirement_spending_monthly"] == 4200.0
    assert later["retirement_spending_annual"] == 50400.0

    # 3. Custom scenario overriding return / inflation + fill_bracket Roth conversion
    roth_fill_resp = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Higher Return + Fill 22%",
            "annual_return_pct": 7.0,
            "inflation_pct": 2.0,
            "roth_conversion_strategy": "fill_bracket",
            "roth_conversion_bracket_pct": 22,
            "roth_conversion_stop_age": 72,
        },
    )
    assert roth_fill_resp.status_code == 200, roth_fill_resp.text
    roth_fill = roth_fill_resp.json()
    assert roth_fill["roth_conversion_strategy"] == "fill_bracket"
    assert roth_fill["roth_conversion_bracket_pct"] == 22
    assert roth_fill["roth_conversion_stop_age"] == 72
    assert roth_fill["total_roth_conversions_real"] > 0

    # 4. Custom scenario with fixed Roth conversion strategy
    roth_fixed_resp = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Fixed Roth Conversion",
            "roth_conversion_strategy": "fixed",
            "roth_conversion_annual": 25000.0,
        },
    )
    assert roth_fixed_resp.status_code == 200, roth_fixed_resp.text
    roth_fixed = roth_fixed_resp.json()
    assert roth_fixed["roth_conversion_strategy"] == "fixed"
    assert roth_fixed["roth_conversion_annual"] == 25000.0
    assert roth_fixed["total_roth_conversions_real"] > 0

    # Verify evaluated fields & deltas vs preset_average and canonical ordering
    list_resp = client.get("/api/retirement/scenarios")
    assert list_resp.status_code == 200
    all_scenarios = list_resp.json()["scenarios"]
    assert [s["id"] for s in all_scenarios[:3]] == [
        "preset_optimistic",
        "preset_average",
        "preset_pessimistic",
    ]
    avg = all_scenarios[1]
    customs = all_scenarios[3:]
    assert [s["custom_id"] for s in customs] == [
        clone["custom_id"],
        later["custom_id"],
        roth_fill["custom_id"],
        roth_fixed["custom_id"],
    ]
    assert [s["custom_id"] for s in customs] == sorted(s["custom_id"] for s in customs)

    for s in customs:
        assert "balance_at_age_90_real" in s
        assert isinstance(s["ending_balance_real"], (int, float))
        assert isinstance(s["lifetime_taxes_real"], (int, float))
        assert "depletion_year" in s
        assert "depletion_ages" in s
        assert isinstance(s["mc_success_pct"], (int, float))
        assert isinstance(s["trajectory"], list) and len(s["trajectory"]) > 0
        assert s["ending_balance_delta_real"] == pytest.approx(
            s["ending_balance_real"] - avg["ending_balance_real"], abs=0.05
        )
        assert s["lifetime_taxes_delta_real"] == pytest.approx(
            s["lifetime_taxes_real"] - avg["lifetime_taxes_real"], abs=0.05
        )
        assert s["mc_success_delta_pct"] == pytest.approx(
            s["mc_success_pct"] - avg["mc_success_pct"], abs=0.11
        )


# ---------------------------------------------------------------------------
# Criterion 4: Deterministic single-person SSA FRA-67 scaling & exact values
# ---------------------------------------------------------------------------


def test_c4_deterministic_single_person_ssa_scaling_and_exact_projections(
    client: Any,
) -> None:
    y = _utc_year()
    _create_account_with_balance(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        owner="Shaka",
        balance=600000.0,
        month=f"{y}-11",
    )
    _save_single_person_base_plan(client)

    # 1. "SS at 70" (auto-scaled from FRA 67 $2,000 -> $2,480)
    r_70 = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "SS at 70",
            "people": [{"name": "Shaka", "retirement_age": 62, "ss_claim_age": 70}],
        },
    )
    assert r_70.status_code == 200, r_70.text
    ss_at_70 = r_70.json()
    p70 = ss_at_70["people"][0]
    assert p70["ss_monthly_benefit"] is None
    assert p70["effective_ss_monthly_benefit"] == 2480.0
    assert p70["ss_benefit_auto_scaled"] is True
    if y == 2026:
        assert ss_at_70["balance_at_age_90_real"] == pytest.approx(1067481.88, abs=0.05)
        assert ss_at_70["ending_balance_real"] == pytest.approx(1141359.65, abs=0.05)
        assert ss_at_70["lifetime_taxes_real"] == pytest.approx(20010.0, abs=0.05)

    # 2. "SS at 62" (auto-scaled from FRA 67 $2,000 -> $1,400)
    r_62 = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "SS at 62",
            "people": [{"name": "Shaka", "retirement_age": 62, "ss_claim_age": 62}],
        },
    )
    assert r_62.status_code == 200, r_62.text
    ss_at_62 = r_62.json()
    p62 = ss_at_62["people"][0]
    assert p62["ss_monthly_benefit"] is None
    assert p62["effective_ss_monthly_benefit"] == 1400.0
    assert p62["ss_benefit_auto_scaled"] is True
    if y == 2026:
        assert ss_at_62["ending_balance_real"] == pytest.approx(1082352.22, abs=0.05)
        assert ss_at_62["lifetime_taxes_real"] == pytest.approx(0.0, abs=0.05)

    # 3. "SS at 70 Custom" (manual override $2,600)
    r_70_custom = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "SS at 70 Custom",
            "people": [
                {
                    "name": "Shaka",
                    "retirement_age": 62,
                    "ss_claim_age": 70,
                    "ss_monthly_benefit": 2600.0,
                }
            ],
        },
    )
    assert r_70_custom.status_code == 200, r_70_custom.text
    ss_at_70_custom = r_70_custom.json()
    p70_c = ss_at_70_custom["people"][0]
    assert p70_c["ss_monthly_benefit"] == 2600.0
    assert p70_c["effective_ss_monthly_benefit"] == 2600.0
    assert p70_c["ss_benefit_auto_scaled"] is False
    assert ss_at_70_custom["ending_balance_real"] > ss_at_70["ending_balance_real"]

    # 4. "Retire at 60"
    r_ret60 = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Retire at 60",
            "people": [{"name": "Shaka", "retirement_age": 60, "ss_claim_age": 67}],
        },
    )
    assert r_ret60.status_code == 200, r_ret60.text
    ret_60 = r_ret60.json()
    assert ret_60["retirement_ages"] == {"Shaka": 60}
    if y == 2026:
        assert ret_60["balance_at_age_90_real"] == pytest.approx(833711.91, abs=0.05)
        assert ret_60["ending_balance_real"] == pytest.approx(876899.76, abs=0.05)


# ---------------------------------------------------------------------------
# Criterion 5: PATCH, DELETE, validation (400 / 409 / 404), and 20-scenario cap
# ---------------------------------------------------------------------------


def test_c5_patch_delete_validation_and_scenario_cap(
    client: Any, db_conn: sqlite3.Connection
) -> None:
    _create_account_with_balance(client, balance=600000.0)
    _save_single_person_base_plan(client)

    s1_resp = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Scenario One",
            "notes": "Initial note",
            "annual_return_pct": 6.5,
            "inflation_pct": 2.2,
            "retirement_spending_monthly": 3200.0,
            "roth_conversion_strategy": "fill_bracket",
            "roth_conversion_bracket_pct": 22,
            "roth_conversion_stop_age": 71,
            "people": [
                {
                    "name": "Shaka",
                    "retirement_age": 63,
                    "ss_claim_age": 70,
                    "ss_monthly_benefit": 2550.0,
                }
            ],
        },
    )
    assert s1_resp.status_code == 200, s1_resp.text
    s1 = s1_resp.json()
    s1_id = s1["custom_id"]

    s2_resp = client.post(
        "/api/retirement/scenarios",
        json={"name": "Scenario Two", "annual_return_pct": 5.5},
    )
    assert s2_resp.status_code == 200, s2_resp.text
    s2 = s2_resp.json()
    s2_id = s2["custom_id"]

    # Backdate timestamps in SQLite so updated_at change is deterministic
    old_ts = "2020-01-01T00:00:00+00:00"
    db_conn.execute(
        "UPDATE retirement_scenarios SET created_at = ?, updated_at = ? WHERE id = ?",
        (old_ts, old_ts, s1_id),
    )
    db_conn.commit()

    # Partial PATCH preserves unspecified levers & created_at, updates updated_at
    patch_resp = client.patch(
        f"/api/retirement/scenarios/{s1_id}",
        json={"notes": "Edited note", "annual_return_pct": 7.0},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    patched = patch_resp.json()
    assert patched["name"] == "Scenario One"
    assert patched["notes"] == "Edited note"
    assert patched["annual_return_pct"] == 7.0
    assert patched["inflation_pct"] == 2.2
    assert patched["retirement_spending_monthly"] == 3200.0
    assert patched["roth_conversion_strategy"] == "fill_bracket"
    assert patched["roth_conversion_stop_age"] == 71
    assert patched["people"][0]["retirement_age"] == 63
    assert patched["people"][0]["ss_monthly_benefit"] == 2550.0
    assert patched["created_at"] == old_ts
    assert patched["updated_at"] != old_ts

    # PATCH with explicit nulls clears nullable fields (model_fields_set semantics)
    clear_resp = client.patch(
        f"/api/retirement/scenarios/{s1_id}",
        json={
            "retirement_spending_monthly": None,
            "roth_conversion_stop_age": None,
            "people": [
                {
                    "name": "Shaka",
                    "retirement_age": 63,
                    "ss_claim_age": 70,
                    "ss_monthly_benefit": None,
                }
            ],
        },
    )
    assert clear_resp.status_code == 200, clear_resp.text
    cleared = clear_resp.json()
    assert cleared["retirement_spending_monthly"] is None
    assert cleared["roth_conversion_stop_age"] is None
    assert cleared["people"][0]["ss_monthly_benefit"] is None
    assert cleared["people"][0]["ss_benefit_auto_scaled"] is True

    # DELETE removes only that scenario, leaving Base Plan and others untouched
    del_resp = client.delete(f"/api/retirement/scenarios/{s2_id}")
    assert del_resp.status_code == 200, del_resp.text
    assert del_resp.json() == {"deleted": True, "id": s2_id}

    after_del = client.get("/api/retirement/scenarios").json()["scenarios"]
    assert [s["id"] for s in after_del] == [
        "preset_optimistic",
        "preset_average",
        "preset_pessimistic",
        f"custom_{s1_id}",
    ]
    assert client.get("/api/retirement").status_code == 200

    # Blank / whitespace-only & reserved names -> 400
    for bad_name in [
        "",
        "   ",
        "Optimistic",
        "optimistic",
        "Average",
        "AVERAGE",
        "Average (Base Plan)",
        "average (base plan)",
        "Pessimistic",
        "  pessimistic  ",
        "x" * 81,
    ]:
        assert (
            client.post("/api/retirement/scenarios", json={"name": bad_name}).status_code == 400
        ), f"Expected 400 on POST for name={bad_name!r}"
        assert (
            client.patch(f"/api/retirement/scenarios/{s1_id}", json={"name": bad_name}).status_code
            == 400
        ), f"Expected 400 on PATCH for name={bad_name!r}"

    # Duplicate custom scenario name (case-insensitive) -> 409 on POST and PATCH
    s3 = client.post("/api/retirement/scenarios", json={"name": "Unique Plan"}).json()
    assert client.post("/api/retirement/scenarios", json={"name": "unique plan"}).status_code == 409
    assert (
        client.patch(
            f"/api/retirement/scenarios/{s3['custom_id']}",
            json={"name": "SCENARIO ONE"},
        ).status_code
        == 409
    )
    # Self-rename (case change on own name) is allowed
    assert (
        client.patch(
            f"/api/retirement/scenarios/{s3['custom_id']}",
            json={"name": "unique plan"},
        ).status_code
        == 200
    )

    # Invalid lever values -> 400
    invalid_payloads = [
        {
            "name": "Bad SS Low",
            "people": [{"name": "Shaka", "retirement_age": 62, "ss_claim_age": 61}],
        },
        {
            "name": "Bad SS High",
            "people": [{"name": "Shaka", "retirement_age": 62, "ss_claim_age": 71}],
        },
        {
            "name": "Bad Retire Neg",
            "people": [{"name": "Shaka", "retirement_age": -1}],
        },
        {
            "name": "Bad Retire Over LE",
            "people": [{"name": "Shaka", "retirement_age": 93}],
        },
        {"name": "Neg Spending", "retirement_spending_monthly": -1.0},
        {"name": "Return Too Low", "annual_return_pct": -50.1},
        {"name": "Return Too High", "annual_return_pct": 50.1},
        {"name": "Infl Too Low", "inflation_pct": -10.1},
        {"name": "Infl Too High", "inflation_pct": 30.1},
        {"name": "Bad Roth Strategy", "roth_conversion_strategy": "magic"},
        {
            "name": "Bad Roth Bracket",
            "roth_conversion_strategy": "fill_bracket",
            "roth_conversion_bracket_pct": 15,
        },
        {
            "name": "Neg Roth Annual",
            "roth_conversion_strategy": "fixed",
            "roth_conversion_annual": -100.0,
        },
        {
            "name": "Unknown Person",
            "people": [{"name": "Nobody", "retirement_age": 65}],
        },
        {
            "name": "Duplicate Person",
            "people": [
                {"name": "Shaka", "retirement_age": 62},
                {"name": "shaka", "retirement_age": 65},
            ],
        },
    ]
    for bad in invalid_payloads:
        r = client.post("/api/retirement/scenarios", json=bad)
        assert r.status_code == 400, f"Expected 400 for {bad}, got {r.status_code}"

    # Unknown scenario_id -> 404 on PATCH, DELETE, promote
    assert (
        client.patch("/api/retirement/scenarios/999999", json={"notes": "nope"}).status_code == 404
    )
    assert client.delete("/api/retirement/scenarios/999999").status_code == 404
    assert client.post("/api/retirement/scenarios/999999/promote").status_code == 404

    # Cap at 20 custom scenarios (2 already exist: s1 and s3)
    existing_customs = [
        s
        for s in client.get("/api/retirement/scenarios").json()["scenarios"]
        if s["kind"] == "custom"
    ]
    for idx in range(len(existing_customs) + 1, 21):
        r_ok = client.post(
            "/api/retirement/scenarios",
            json={"name": f"Cap Scenario {idx}"},
        )
        assert r_ok.status_code == 200, r_ok.text

    r_21 = client.post(
        "/api/retirement/scenarios",
        json={"name": "Cap Scenario 21"},
    )
    assert r_21.status_code == 400


# ---------------------------------------------------------------------------
# Criterion 6: Promote custom scenario to Base Plan
# ---------------------------------------------------------------------------


def test_c6_promote_updates_base_plan_and_preserves_non_lever_settings(
    client: Any, db_conn: sqlite3.Connection
) -> None:
    from scripts.seed_demo_db import seed

    seed(client)
    seeded_ret = client.get("/api/retirement").json()

    # Build Base Plan with custom non-lever household and per-person settings
    people_in = []
    for p in seeded_ret["people"]:
        p_copy = dict(p)
        p_copy["pre_medicare_health_monthly"] = 850.0
        people_in.append(p_copy)

    base_payload = {
        "annual_return_pct": 6.0,
        "inflation_pct": 2.5,
        "return_volatility_pct": 12.0,
        "retirement_spending_monthly": 9000.0,
        "state_tax_rate_pct": 6.5,
        "heir_tax_rate_pct": 28.0,
        "capital_gains_tax_rate_pct": 15.0,
        "taxable_cost_basis_pct": seeded_ret.get("taxable_cost_basis_pct", 60.0),
        "healthcare_inflation_pct": seeded_ret.get("healthcare_inflation_pct", 5.0),
        "guardrail_cut_pct": 10.0,
        "guardrail_trigger_pct": 25.0,
        "spending_pattern": "smile",
        "withdrawal_order": "roth_first",
        "other_income_monthly": 500.0,
        "roth_conversion_strategy": "none",
        "roth_conversion_bracket_pct": 22,
        "roth_conversion_annual": 0.0,
        "roth_conversion_stop_age": None,
        "people": people_in,
    }
    save_base = client.post("/api/retirement", json=base_payload)
    assert save_base.status_code == 200, save_base.text
    saved_base = save_base.json()
    assert saved_base["state_tax_rate_pct"] == 6.5
    assert saved_base["spending_pattern"] == "smile"
    assert saved_base["withdrawal_order"] == "roth_first"
    assert "balance_at_plan_end_real" in saved_base["summary"]
    assert "success_pct" in saved_base["monte_carlo"]
    before_people_by_name = {p["name"]: p for p in saved_base["people"]}

    rows_before = db_conn.execute(
        "SELECT id FROM retirement_assumptions ORDER BY id ASC"
    ).fetchall()
    assert len(rows_before) >= 1
    prev_assumption_id = rows_before[-1][0]
    init_people_cur = db_conn.execute(
        "SELECT name, retirement_age, ss_claim_age, ss_monthly_benefit FROM retirement_people"
    )
    init_cols = [d[0] for d in init_people_cur.description]
    init_db_people = [dict(zip(init_cols, r)) for r in init_people_cur.fetchall()]
    assert len(init_db_people) == 2
    db_conn.commit()

    # Create custom scenario changing levers (including auto-scaled SS at 70)
    scen_resp = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Delayed & Roth Fill",
            "notes": "Promote candidate",
            "retirement_spending_monthly": 8200.0,
            "annual_return_pct": 6.8,
            "inflation_pct": 2.2,
            "roth_conversion_strategy": "fill_bracket",
            "roth_conversion_bracket_pct": 22,
            "roth_conversion_stop_age": 72,
            "people": [
                {"name": "Alex", "retirement_age": 60, "ss_claim_age": 70},
                {"name": "Sam", "retirement_age": 58, "ss_claim_age": 70},
            ],
        },
    )
    assert scen_resp.status_code == 200, scen_resp.text
    scen = scen_resp.json()
    scen_id = scen["custom_id"]
    expected_eff_ss = {p["name"]: p["effective_ss_monthly_benefit"] for p in scen["people"]}

    promote_resp = client.post(f"/api/retirement/scenarios/{scen_id}/promote")
    assert promote_resp.status_code == 200, promote_resp.text
    promoted = promote_resp.json()

    # Summary & Monte Carlo match custom scenario identically
    assert promoted["summary"]["balance_at_plan_end_real"] == scen["ending_balance_real"]
    assert promoted["summary"]["lifetime_taxes_real"] == scen["lifetime_taxes_real"]
    assert promoted["summary"]["depletion_year"] == scen["depletion_year"]
    assert promoted["monte_carlo"]["success_pct"] == scen["mc_success_pct"]

    # New versioned row appended to retirement_assumptions; previous row remains
    rows_after = [
        r[0]
        for r in db_conn.execute("SELECT id FROM retirement_assumptions ORDER BY id ASC").fetchall()
    ]
    assert len(rows_after) == len(rows_before) + 1
    assert prev_assumption_id in rows_after

    # retirement_people updated with promoted retirement_age, ss_claim_age, effective_ss_monthly_benefit
    people_cur = db_conn.execute(
        "SELECT name, retirement_age, ss_claim_age, ss_monthly_benefit FROM retirement_people"
    )
    people_cols = [d[0] for d in people_cur.description]
    db_people = {
        row_d["name"]: row_d for r in people_cur.fetchall() for row_d in [dict(zip(people_cols, r))]
    }
    db_conn.commit()
    assert db_people["Alex"]["retirement_age"] == 60
    assert db_people["Sam"]["retirement_age"] == 58
    assert db_people["Alex"]["ss_claim_age"] == 70
    assert db_people["Sam"]["ss_claim_age"] == 70
    assert db_people["Alex"]["ss_monthly_benefit"] == expected_eff_ss["Alex"]
    assert db_people["Sam"]["ss_monthly_benefit"] == expected_eff_ss["Sam"]

    # Every non-lever Base Plan setting preserved unchanged
    assert promoted["state_tax_rate_pct"] == 6.5
    assert promoted["heir_tax_rate_pct"] == 28.0
    assert promoted["capital_gains_tax_rate_pct"] == 15.0
    assert promoted["guardrail_cut_pct"] == 10.0
    assert promoted["guardrail_trigger_pct"] == 25.0
    assert promoted["spending_pattern"] == "smile"
    assert promoted["withdrawal_order"] == "roth_first"
    assert promoted["other_income_monthly"] == 500.0

    for p_after in promoted["people"]:
        p_before = before_people_by_name[p_after["name"]]
        assert p_after["birth_year"] == p_before["birth_year"]
        assert p_after["life_expectancy"] == p_before["life_expectancy"]
        assert p_after["pre_medicare_health_monthly"] == p_before["pre_medicare_health_monthly"]
        for k, v in p_before.items():
            if k.startswith("contrib_"):
                assert p_after[k] == v

    # Custom scenario remains persisted and matches preset_average with 0.0 deltas (no double-scaling)
    after_scenarios = client.get("/api/retirement/scenarios").json()["scenarios"]
    avg_after = next(s for s in after_scenarios if s["id"] == "preset_average")
    custom_after = next(s for s in after_scenarios if s["custom_id"] == scen_id)
    assert avg_after["ending_balance_real"] == promoted["summary"]["balance_at_plan_end_real"]
    assert custom_after["ending_balance_delta_real"] == 0.0
    assert custom_after["lifetime_taxes_delta_real"] == 0.0
    assert custom_after["mc_success_delta_pct"] == 0.0
    for p in custom_after["people"]:
        assert p["effective_ss_monthly_benefit"] == expected_eff_ss[p["name"]]


# ---------------------------------------------------------------------------
# Criterion 7: life_expectancy < 90 & backup/restore (including legacy DB)
# ---------------------------------------------------------------------------


def test_c7_life_expectancy_under_90_has_null_age_90_balances(
    client: Any,
) -> None:
    y = _utc_year()
    _create_account_with_balance(client, balance=500000.0)
    _save_single_person_base_plan(
        client,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 55,
                "retirement_age": 62,
                "life_expectancy": 75,
                "ss_claim_age": 67,
                "ss_monthly_benefit": 2000.0,
            }
        ],
    )
    c_resp = client.post(
        "/api/retirement/scenarios",
        json={"name": "Short Horizon Custom", "annual_return_pct": 7.0},
    )
    assert c_resp.status_code == 200, c_resp.text

    resp = client.get("/api/retirement/scenarios")
    assert resp.status_code == 200, resp.text
    scenarios = resp.json()["scenarios"]
    assert len(scenarios) == 4
    for s in scenarios:
        assert s["balance_at_age_90_real"] is None
        assert s["balance_at_age_90"] is None
        assert isinstance(s["ending_balance_real"], (int, float))

    # Lowering life_expectancy below custom scenario retirement_age & adding a person clamps safely on GET
    _save_single_person_base_plan(
        client,
        people=[
            {
                "name": "Shaka",
                "birth_year": y - 55,
                "retirement_age": 58,
                "life_expectancy": 60,
                "ss_claim_age": None,
                "ss_monthly_benefit": None,
            },
            {
                "name": "Partner",
                "birth_year": y - 54,
                "retirement_age": 60,
                "life_expectancy": 85,
                "ss_claim_age": 67,
                "ss_monthly_benefit": 1500.0,
            },
        ],
    )
    clamped_resp = client.get("/api/retirement/scenarios")
    assert clamped_resp.status_code == 200, clamped_resp.text
    clamped_custom = next(s for s in clamped_resp.json()["scenarios"] if s["kind"] == "custom")
    assert clamped_custom["retirement_ages"] == {"Shaka": 60, "Partner": 60}


def test_c7_restore_legacy_backup_without_scenarios_table_creates_table(
    client: Any, tmp_path: Any
) -> None:
    _create_account_with_balance(client, balance=600000.0)
    _save_single_person_base_plan(client)

    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200

    # Construct an older SQLite backup lacking the retirement_scenarios table
    legacy_path = tmp_path / "legacy_without_scenarios.db"
    legacy_path.write_bytes(backup_resp.content)
    legacy_conn = sqlite3.connect(str(legacy_path))
    try:
        legacy_conn.execute("DROP TABLE IF EXISTS retirement_scenarios")
        legacy_conn.commit()
    finally:
        legacy_conn.close()

    restore_legacy = client.post(
        "/api/restore",
        files={
            "file": (
                "legacy.db",
                legacy_path.read_bytes(),
                "application/octet-stream",
            )
        },
        data={"pin": "test-pin-1234"},
    )
    assert restore_legacy.status_code == 200, restore_legacy.text

    # Inspect a fresh backup of the restored DB to confirm init_db(seed_users=False) created retirement_scenarios
    post_restore_backup = client.get("/api/backup")
    assert post_restore_backup.status_code == 200
    restored_copy = tmp_path / "restored_after_legacy.db"
    restored_copy.write_bytes(post_restore_backup.content)
    check_conn = sqlite3.connect(str(restored_copy))
    try:
        tbl = check_conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='retirement_scenarios'"
        ).fetchone()
    finally:
        check_conn.close()
    assert tbl is not None, "retirement_scenarios table was not created on legacy restore"

    after_legacy = client.get("/api/retirement/scenarios")
    assert after_legacy.status_code == 200, after_legacy.text
    assert [s["id"] for s in after_legacy.json()["scenarios"]] == [
        "preset_optimistic",
        "preset_average",
        "preset_pessimistic",
    ]
    created_after = client.post(
        "/api/retirement/scenarios",
        json={"name": "Created After Legacy Restore"},
    )
    assert created_after.status_code == 200, created_after.text


def test_c7_backup_restore_roundtrip_preserves_custom_scenarios(
    client: Any,
) -> None:
    _create_account_with_balance(client, balance=600000.0)
    _save_single_person_base_plan(client)

    s_a = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Saved Alpha",
            "notes": "Survives backup",
            "annual_return_pct": 6.7,
        },
    )
    assert s_a.status_code == 200, s_a.text
    s_b = client.post(
        "/api/retirement/scenarios",
        json={"name": "Saved Beta", "retirement_spending_monthly": 2800.0},
    )
    assert s_b.status_code == 200, s_b.text

    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200
    full_backup_bytes = backup_resp.content

    # Delete one scenario, then restore backup and confirm both custom scenarios return
    del_resp = client.delete(f"/api/retirement/scenarios/{s_a.json()['custom_id']}")
    assert del_resp.status_code == 200

    restore_full = client.post(
        "/api/restore",
        files={
            "file": (
                "full_backup.db",
                full_backup_bytes,
                "application/octet-stream",
            )
        },
        data={"pin": "test-pin-1234"},
    )
    assert restore_full.status_code == 200, restore_full.text

    after_full = client.get("/api/retirement/scenarios")
    assert after_full.status_code == 200, after_full.text
    restored_customs = [s for s in after_full.json()["scenarios"] if s["kind"] == "custom"]
    assert [s["name"] for s in restored_customs] == [
        "Saved Alpha",
        "Saved Beta",
    ]
    assert restored_customs[0]["notes"] == "Survives backup"
    assert restored_customs[0]["annual_return_pct"] == 6.7
    assert restored_customs[1]["retirement_spending_monthly"] == 2800.0


# ---------------------------------------------------------------------------
# Criterion 8: Demo database (scripts/seed_demo_db.py) exact projections
# ---------------------------------------------------------------------------


def test_c8_demo_database_scenarios(client: Any) -> None:
    from scripts.seed_demo_db import seed

    seed(client)
    y = _utc_year()

    resp = client.get("/api/retirement/scenarios")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["people_names"] == ["Alex", "Sam"]
    assert data["primary_person"] == "Alex"
    assert data["base_drawdown_configured"] is True
    assert len(data["scenarios"]) == 3

    opt, avg, pess = data["scenarios"]
    assert [opt["id"], avg["id"], pess["id"]] == [
        "preset_optimistic",
        "preset_average",
        "preset_pessimistic",
    ]
    assert opt["mc_success_pct"] > avg["mc_success_pct"] > pess["mc_success_pct"]
    assert pess["status"] == "shortfall"
    assert opt["status"] == "funded"
    assert avg["status"] == "funded"

    assert opt["annual_return_pct"] == pytest.approx(7.5)
    assert opt["inflation_pct"] == pytest.approx(2.0)
    assert avg["annual_return_pct"] == pytest.approx(6.0)
    assert avg["inflation_pct"] == pytest.approx(2.5)
    assert pess["annual_return_pct"] == pytest.approx(4.5)
    assert pess["inflation_pct"] == pytest.approx(3.5)

    if y == 2026:
        assert opt["mc_success_pct"] == pytest.approx(81.1, abs=0.1)
        assert opt["balance_at_age_90_real"] == pytest.approx(5074925.59, abs=0.05)
        assert opt["ending_balance_real"] == pytest.approx(6926173.91, abs=0.05)
        assert opt["lifetime_taxes_real"] == pytest.approx(942751.16, abs=0.05)
        assert opt["depletion_year"] is None

        assert avg["mc_success_pct"] == pytest.approx(53.6, abs=0.1)
        assert avg["balance_at_age_90_real"] == pytest.approx(1006731.41, abs=0.05)
        assert avg["ending_balance_real"] == pytest.approx(778040.53, abs=0.05)
        assert avg["lifetime_taxes_real"] == pytest.approx(462316.52, abs=0.05)
        assert avg["depletion_year"] is None

        assert pess["mc_success_pct"] == pytest.approx(17.3, abs=0.1)
        assert pess["balance_at_age_90_real"] == pytest.approx(0.0, abs=0.05)
        assert pess["ending_balance_real"] == pytest.approx(0.0, abs=0.05)
        assert pess["lifetime_taxes_real"] == pytest.approx(292447.42, abs=0.05)
        assert pess["depletion_year"] == 2056
        assert pess["depletion_ages"] == {"Alex": 80, "Sam": 77}


# ---------------------------------------------------------------------------
# Criterion 9: Document, stylesheet & script contract via GET /
# ---------------------------------------------------------------------------


class _DOMNode:
    def __init__(
        self,
        tag: str,
        attrs: dict[str, Optional[str]],
        parent: Optional["_DOMNode"],
        open_idx: int,
    ) -> None:
        self.tag = tag
        self.attrs = attrs
        self.id = attrs.get("id") or ""
        self.classes = set((attrs.get("class") or "").split())
        self.parent = parent
        self.children: list[_DOMNode] = []
        self.text_parts: list[str] = []
        self.open_idx = open_idx
        self.close_idx = open_idx

    def iter_descendants(self) -> list["_DOMNode"]:
        out: list[_DOMNode] = []
        stack = list(reversed(self.children))
        while stack:
            node = stack.pop()
            out.append(node)
            stack.extend(reversed(node.children))
        return out

    def find_by_id(self, elem_id: str) -> Optional["_DOMNode"]:
        for node in self.iter_descendants():
            if node.id == elem_id:
                return node
        return None

    def has_ancestor_with_class(self, cls: str, stop_at: Optional["_DOMNode"] = None) -> bool:
        cur = self.parent
        while cur is not None and cur is not stop_at:
            if cls in cur.classes:
                return True
            cur = cur.parent
        return False

    def full_text(self) -> str:
        parts = list(self.text_parts)
        for child in self.children:
            parts.append(child.full_text())
        return "".join(parts)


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
    def __init__(self) -> None:
        super().__init__()
        self.counter = 0
        self.root = _DOMNode("document", {}, None, 0)
        self.stack: list[_DOMNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        self.counter += 1
        node = _DOMNode(tag.lower(), dict(attrs), self.stack[-1], self.counter)
        self.stack[-1].children.append(node)
        if tag.lower() not in _VOID_TAGS:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        self.counter += 1
        t = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == t:
                for j in range(len(self.stack) - 1, i - 1, -1):
                    self.stack[j].close_idx = self.counter
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        self.stack[-1].text_parts.append(data)


def _is_external_url(url: Optional[str]) -> bool:
    if not url:
        return False
    u = url.strip().lower()
    return u.startswith(("http://", "https://", "//"))


def test_c9_document_stylesheet_and_script_contract(client: Any) -> None:
    resp = client.get("/")
    assert resp.status_code == 200, resp.text
    html = resp.text

    parser = _SimpleDOMParser()
    parser.feed(html)
    root = parser.root

    # 1. Baseline invariants (nav tabs, #tab-backup, zero external URLs, existing retirement cards)
    all_nodes = root.iter_descendants()
    styles = "\n".join(n.full_text() for n in all_nodes if n.tag == "style")
    scripts = "\n".join(n.full_text() for n in all_nodes if n.tag == "script")

    for node in all_nodes:
        if node.tag == "script":
            assert not _is_external_url(node.attrs.get("src")), (
                f"External <script> URL found: {node.attrs.get('src')}"
            )
        elif node.tag == "link":
            assert not _is_external_url(node.attrs.get("href")), (
                f"External <link> URL found: {node.attrs.get('href')}"
            )
        elif node.tag == "img":
            assert not _is_external_url(node.attrs.get("src")), (
                f"External <img> URL found: {node.attrs.get('src')}"
            )

    tabs_nav = next((n for n in all_nodes if n.tag == "nav" and "tabs" in n.classes), None)
    assert tabs_nav is not None
    tab_buttons = [c for c in tabs_nav.iter_descendants() if c.tag == "button"]
    assert len(tab_buttons) == 8

    tab_backup = root.find_by_id("tab-backup")
    assert tab_backup is not None
    assert "ret-scen" not in tab_backup.full_text()
    assert tab_backup.find_by_id("ret-scenarios-card") is None

    assert "tabular-nums" in styles and "font-variant-numeric" in styles
    assert "formatWholeMoney" in scripts and "formatCompactMoney" in scripts

    # 2. Placement inside <section id="tab-retirement">
    tab_ret = root.find_by_id("tab-retirement")
    assert tab_ret is not None and tab_ret.tag == "section"

    line_chart = tab_ret.find_by_id("retirement-line-chart")
    scen_card = tab_ret.find_by_id("ret-scenarios-card")
    income_tax_card = tab_ret.find_by_id("ret-income-tax-card")
    stress_card = tab_ret.find_by_id("ret-stress-card")

    assert line_chart is not None, "Missing #retirement-line-chart in #tab-retirement"
    assert income_tax_card is not None, "Missing #ret-income-tax-card in #tab-retirement"
    assert stress_card is not None, "Missing #ret-stress-card in #tab-retirement"
    assert scen_card is not None, "Missing #ret-scenarios-card in #tab-retirement"

    assert (
        line_chart.open_idx
        < scen_card.open_idx
        < scen_card.close_idx
        < income_tax_card.open_idx
        < income_tax_card.close_idx
        < stress_card.open_idx
    ), (
        "#ret-scenarios-card must appear after #retirement-line-chart and before "
        "#ret-income-tax-card, with #ret-stress-card remaining below #ret-income-tax-card"
    )

    # 3. Required controls, hidden panels, chart wrapper, and table wrapper inside #ret-scenarios-card
    for req_id in [
        "ret-scen-basis-real",
        "ret-scen-basis-nominal",
        "ret-scen-new-btn",
        "ret-scen-editor",
        "ret-scen-form",
        "ret-scen-confirm-bar",
        "retirement-scenarios-chart",
        "ret-scenarios-table",
    ]:
        assert scen_card.find_by_id(req_id) is not None, (
            f"Missing #{req_id} inside #ret-scenarios-card"
        )

    editor = scen_card.find_by_id("ret-scen-editor")
    confirm_bar = scen_card.find_by_id("ret-scen-confirm-bar")
    scen_chart = scen_card.find_by_id("retirement-scenarios-chart")
    scen_table = scen_card.find_by_id("ret-scenarios-table")
    assert editor is not None and "hidden" in editor.attrs
    assert confirm_bar is not None and "hidden" in confirm_bar.attrs
    assert editor.find_by_id("ret-scen-form") is not None
    assert scen_chart is not None and scen_chart.has_ancestor_with_class(
        "chart-scroll-wrap", stop_at=scen_card
    )
    assert scen_table is not None and scen_table.has_ancestor_with_class(
        "ret-scen-table-wrap", stop_at=scen_card
    )

    # 4. Scenario rendering JS uses #21 canonical money helpers (formatWholeMoney / formatCompactMoney via fmt0 / fmtShort)
    scen_tokens = (
        "/api/retirement/scenarios",
        "retirement-scenarios-chart",
        "ret-scenarios-table",
    )
    first_indices = [scripts.find(t) for t in scen_tokens if scripts.find(t) != -1]
    last_indices = [scripts.rfind(t) for t in scen_tokens if scripts.rfind(t) != -1]
    assert len(first_indices) == 3
    scen_span = scripts[
        max(0, min(first_indices) - 5000) : min(len(scripts), max(last_indices) + 15000)
    ]
    assert any(fn in scen_span for fn in ("formatWholeMoney", "fmt0")), (
        "Scenario JS must format whole dollars via formatWholeMoney / fmt0"
    )
    assert any(fn in scen_span for fn in ("formatCompactMoney", "fmtShort")), (
        "Scenario JS must format chart axis ticks via formatCompactMoney / fmtShort"
    )
