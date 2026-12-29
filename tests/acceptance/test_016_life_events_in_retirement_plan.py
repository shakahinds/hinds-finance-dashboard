"""Acceptance tests for 016: Life events in the retirement plan."""

from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient


def _current_year() -> int:
    return datetime.now(timezone.utc).year


def _create_account(
    client: TestClient,
    *,
    name: str,
    acct_type: str,
    tax_treatment: str,
    balance: float,
    month: str,
    currency: str = "USD",
) -> int:
    resp = client.post(
        "/api/accounts",
        json={
            "name": name,
            "type": acct_type,
            "owner": "Shaka",
            "tax_treatment": tax_treatment,
            "currency": currency,
        },
    )
    assert resp.status_code == 200, resp.text
    acct_id = resp.json()["id"]
    snap = client.post(
        "/api/networth",
        json={"month": month, "account_id": acct_id, "balance": balance},
    )
    assert snap.status_code == 200, snap.text
    return acct_id


def _row_by_year(projection: list[dict], year: int) -> dict:
    for row in projection:
        if row.get("year") == year:
            return row
    raise AssertionError(
        f"Year {year} not found in projection years {[r.get('year') for r in projection]}"
    )


def _extract_braced_blocks(source: str, header_pattern: str) -> list[str]:
    blocks: list[str] = []
    for match in re.finditer(header_pattern, source):
        brace_start = source.find("{", match.start())
        if brace_start == -1:
            continue
        depth = 0
        for idx in range(brace_start, len(source)):
            ch = source[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    blocks.append(source[brace_start : idx + 1])
                    break
    return blocks


def test_criterion_1_auth_and_empty_defaults(client: TestClient) -> None:
    """Criterion 1: 401 when unauthenticated, [] when empty, and zeroed new fields on plan."""
    y = _current_year()
    unauth = TestClient(client.app)

    assert unauth.get("/api/retirement/life-events").status_code == 401
    assert (
        unauth.post(
            "/api/retirement/life-events",
            json={"name": "Bonus", "direction": "inflow", "amount": 5000, "start_year": y + 1},
        ).status_code
        == 401
    )
    assert unauth.patch("/api/retirement/life-events/1", json={"enabled": False}).status_code == 401
    assert unauth.delete("/api/retirement/life-events/1").status_code == 401

    list_resp = client.get("/api/retirement/life-events")
    assert list_resp.status_code == 200
    assert list_resp.json() == []

    save_resp = client.post(
        "/api/retirement",
        json={
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 45,
                    "retirement_age": 60,
                    "life_expectancy": 70,
                }
            ],
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "guardrail_cut_pct": 0.0,
        },
    )
    assert save_resp.status_code == 200, save_resp.text
    read_resp = client.get("/api/retirement")
    assert read_resp.status_code == 200, read_resp.text

    for payload in (save_resp.json(), read_resp.json()):
        assert payload.get("life_events") == []
        assert payload.get("education_529_total") == 0.0
        projection = payload.get("projection", [])
        assert len(projection) > 1
        assert projection[0]["year"] == y
        for row in projection:
            assert "life_event_inflow" in row and row["life_event_inflow"] == 0.0
            assert "life_event_outflow" in row and row["life_event_outflow"] == 0.0
            assert "withdrawal_529" in row and row["withdrawal_529"] == 0.0
            assert "education_529_balance" in row and row["education_529_balance"] == 0.0
            assert "life_events" in row and row["life_events"] == []


def test_criterion_2_life_events_crud_ordering_patch_and_validation(client: TestClient) -> None:
    """Criterion 2: CRUD, ordering, partial PATCH auto-clears, 404 on missing IDs, and 422 validation."""
    y = _current_year()

    # Create one-time event omitting end_year (start_year = Y + 5)
    r_one = client.post(
        "/api/retirement/life-events",
        json={
            "name": "  Home Sale  ",
            "preset": "home_sale",
            "direction": "inflow",
            "amount": 400000.126,
            "start_year": y + 5,
            "tax_mode": "capital_gains",
            "tax_rate_override_pct": 15.0,
            "notes": "  downsizing  ",
        },
    )
    assert r_one.status_code == 200, r_one.text
    ev_one = r_one.json()
    assert ev_one["name"] == "Home Sale"
    assert ev_one["notes"] == "downsizing"
    assert ev_one["amount"] == 400000.13
    assert ev_one["start_year"] == y + 5
    assert ev_one["end_year"] == y + 5
    assert ev_one["inflation_adjusted"] is True
    assert ev_one["enabled"] is True

    # Create multi-year events to verify (start_year ASC, end_year ASC, id ASC) ordering
    r_multi_a = client.post(
        "/api/retirement/life-events",
        json={
            "name": "College Tuition",
            "preset": "college",
            "direction": "outflow",
            "amount": 40000,
            "start_year": y + 2,
            "end_year": y + 5,
            "use_529_first": True,
        },
    )
    assert r_multi_a.status_code == 200, r_multi_a.text
    ev_multi_a = r_multi_a.json()
    assert ev_multi_a["start_year"] == y + 2
    assert ev_multi_a["end_year"] == y + 5
    assert ev_multi_a["use_529_first"] is True

    r_multi_shorter = client.post(
        "/api/retirement/life-events",
        json={
            "name": "Bridge Work",
            "preset": "part_time_work",
            "direction": "inflow",
            "amount": 25000,
            "start_year": y + 2,
            "end_year": y + 3,
            "tax_mode": "ordinary_income",
        },
    )
    assert r_multi_shorter.status_code == 200, r_multi_shorter.text
    ev_multi_shorter = r_multi_shorter.json()

    r_multi_b = client.post(
        "/api/retirement/life-events",
        json={
            "name": "Grad School",
            "preset": "college",
            "direction": "outflow",
            "amount": 30000,
            "start_year": y + 2,
            "end_year": y + 5,
        },
    )
    assert r_multi_b.status_code == 200, r_multi_b.text
    ev_multi_b = r_multi_b.json()

    ordered = client.get("/api/retirement/life-events")
    assert ordered.status_code == 200
    assert [e["id"] for e in ordered.json()] == [
        ev_multi_shorter["id"],
        ev_multi_a["id"],
        ev_multi_b["id"],
        ev_one["id"],
    ]

    # Partial PATCH: toggle enabled without altering other fields
    p_toggle = client.patch(f"/api/retirement/life-events/{ev_one['id']}", json={"enabled": False})
    assert p_toggle.status_code == 200, p_toggle.text
    assert p_toggle.json()["enabled"] is False
    assert p_toggle.json()["tax_mode"] == "capital_gains"
    assert p_toggle.json()["tax_rate_override_pct"] == 15.0

    # Switching direction to "outflow" without explicit tax fields auto-clears tax_mode and tax_rate_override_pct
    p_to_outflow = client.patch(
        f"/api/retirement/life-events/{ev_one['id']}",
        json={"direction": "outflow"},
    )
    assert p_to_outflow.status_code == 200, p_to_outflow.text
    assert p_to_outflow.json()["direction"] == "outflow"
    assert p_to_outflow.json()["tax_mode"] == "tax_free"
    assert p_to_outflow.json()["tax_rate_override_pct"] is None

    p_enable_529 = client.patch(
        f"/api/retirement/life-events/{ev_one['id']}",
        json={"use_529_first": True},
    )
    assert p_enable_529.status_code == 200, p_enable_529.text
    assert p_enable_529.json()["use_529_first"] is True

    # Switching direction to "inflow" without explicit use_529_first auto-clears use_529_first
    p_to_inflow = client.patch(
        f"/api/retirement/life-events/{ev_one['id']}",
        json={"direction": "inflow", "tax_mode": "ordinary_income", "tax_rate_override_pct": 22.0},
    )
    assert p_to_inflow.status_code == 200, p_to_inflow.text
    assert p_to_inflow.json()["direction"] == "inflow"
    assert p_to_inflow.json()["use_529_first"] is False
    assert p_to_inflow.json()["tax_mode"] == "ordinary_income"
    assert p_to_inflow.json()["tax_rate_override_pct"] == 22.0

    # Switching tax_mode to "tax_free" auto-clears tax_rate_override_pct
    p_to_tax_free = client.patch(
        f"/api/retirement/life-events/{ev_one['id']}",
        json={"tax_mode": "tax_free"},
    )
    assert p_to_tax_free.status_code == 200, p_to_tax_free.text
    assert p_to_tax_free.json()["tax_mode"] == "tax_free"
    assert p_to_tax_free.json()["tax_rate_override_pct"] is None

    # Explicit conflicting fields on PATCH must still fail with 422
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_one['id']}",
            json={"direction": "outflow", "tax_mode": "capital_gains"},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_multi_a['id']}",
            json={"direction": "inflow", "use_529_first": True},
        ).status_code
        == 422
    )

    # DELETE and 404 on missing IDs
    del_resp = client.delete(f"/api/retirement/life-events/{ev_multi_b['id']}")
    assert del_resp.status_code == 200, del_resp.text
    assert del_resp.json() == {"deleted": True, "id": ev_multi_b["id"]}
    assert client.delete(f"/api/retirement/life-events/{ev_multi_b['id']}").status_code == 404
    assert (
        client.patch("/api/retirement/life-events/999999", json={"enabled": True}).status_code
        == 404
    )
    assert client.delete("/api/retirement/life-events/999999").status_code == 404

    # Invalid POST payloads return 422
    invalid_payloads = [
        {"name": "", "direction": "inflow", "amount": 1000, "start_year": y + 1},
        {"name": "   ", "direction": "inflow", "amount": 1000, "start_year": y + 1},
        {"name": "Valid", "direction": "inflow", "amount": 0, "start_year": y + 1},
        {"name": "Valid", "direction": "inflow", "amount": -50, "start_year": y + 1},
        {
            "name": "Valid",
            "direction": "inflow",
            "amount": 1000,
            "start_year": y + 5,
            "end_year": y + 4,
        },
        {
            "name": "Valid",
            "direction": "outflow",
            "amount": 1000,
            "start_year": y + 1,
            "tax_mode": "ordinary_income",
        },
        {
            "name": "Valid",
            "direction": "outflow",
            "amount": 1000,
            "start_year": y + 1,
            "tax_mode": "tax_free",
            "tax_rate_override_pct": 10.0,
        },
        {
            "name": "Valid",
            "direction": "inflow",
            "amount": 1000,
            "start_year": y + 1,
            "use_529_first": True,
        },
        {
            "name": "Valid",
            "direction": "inflow",
            "amount": 1000,
            "start_year": y + 1,
            "tax_mode": "tax_free",
            "tax_rate_override_pct": 10.0,
        },
        {
            "name": "Valid",
            "direction": "inflow",
            "amount": 1000,
            "start_year": y + 1,
            "tax_mode": "capital_gains",
            "tax_rate_override_pct": -0.1,
        },
        {
            "name": "Valid",
            "direction": "inflow",
            "amount": 1000,
            "start_year": y + 1,
            "tax_mode": "capital_gains",
            "tax_rate_override_pct": 100.1,
        },
    ]
    for bad in invalid_payloads:
        bad_resp = client.post("/api/retirement/life-events", json=bad)
        assert bad_resp.status_code == 422, (
            f"Expected 422 for {bad}, got {bad_resp.status_code}: {bad_resp.text}"
        )


def test_criterion_3_inflation_adjusted_vs_fixed_nominal_inflow(client: TestClient) -> None:
    """Criterion 3: Start-of-year inflation exponent (i - 1) vs fixed nominal inflow."""
    y = _current_year()
    month = f"{y}-11"
    _create_account(
        client,
        name="Taxable Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100000.0,
        month=month,
    )
    save = client.post(
        "/api/retirement",
        json={
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 50,
                    "retirement_age": 60,
                    "life_expectancy": 65,
                }
            ],
            "annual_return_pct": 0.0,
            "inflation_pct": 10.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "taxable_cost_basis_pct": 100.0,
            "taxable_dividend_yield_pct": 0.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": None,
            "guardrail_cut_pct": 0.0,
        },
    )
    assert save.status_code == 200, save.text

    ev_resp = client.post(
        "/api/retirement/life-events",
        json={
            "name": "Gift",
            "preset": "inheritance",
            "direction": "inflow",
            "amount": 10000.0,
            "start_year": y + 1,
            "end_year": y + 3,
            "inflation_adjusted": True,
            "tax_mode": "tax_free",
        },
    )
    assert ev_resp.status_code == 200, ev_resp.text
    ev_id = ev_resp.json()["id"]

    ret_infl = client.get("/api/retirement").json()
    proj = ret_infl["projection"]
    r1 = _row_by_year(proj, y + 1)
    r2 = _row_by_year(proj, y + 2)
    r3 = _row_by_year(proj, y + 3)

    assert r1.get("life_event_inflow") == pytest.approx(10000.0, abs=0.02)
    assert r2.get("life_event_inflow") == pytest.approx(11000.0, abs=0.02)
    assert r3.get("life_event_inflow") == pytest.approx(12100.0, abs=0.02)
    assert r3["taxable_balance"] == pytest.approx(133100.0, abs=0.02)
    assert r3["taxable_basis"] == pytest.approx(133100.0, abs=0.02)

    patch_resp = client.patch(
        f"/api/retirement/life-events/{ev_id}",
        json={"inflation_adjusted": False},
    )
    assert patch_resp.status_code == 200, patch_resp.text

    ret_nom = client.get("/api/retirement").json()
    proj_nom = ret_nom["projection"]
    n1 = _row_by_year(proj_nom, y + 1)
    n2 = _row_by_year(proj_nom, y + 2)
    n3 = _row_by_year(proj_nom, y + 3)

    assert n1.get("life_event_inflow") == pytest.approx(10000.0, abs=0.02)
    assert n2.get("life_event_inflow") == pytest.approx(10000.0, abs=0.02)
    assert n3.get("life_event_inflow") == pytest.approx(10000.0, abs=0.02)
    assert n3["taxable_balance"] == pytest.approx(130000.0, abs=0.02)
    assert n3["total_spendable_income_real"] == pytest.approx(8264.46, abs=0.02)


def test_criterion_4_inflow_tax_modes_basis_and_roth_conversion_interaction(
    client: TestClient,
) -> None:
    """Criterion 4: tax_free, capital_gains, ordinary_income, rate overrides, basis, and fill_bracket."""
    y = _current_year()
    month = f"{y}-11"
    _create_account(
        client,
        name="Taxable Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100000.0,
        month=month,
    )
    base_plan = {
        "people": [
            {
                "name": "Shaka",
                "birth_year": y - 65,
                "retirement_age": 60,
                "life_expectancy": 68,
            }
        ],
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "state_tax_rate_pct": 5.0,
        "capital_gains_tax_rate_pct": 20.0,
        "taxable_cost_basis_pct": 50.0,
        "taxable_dividend_yield_pct": 0.0,
        "return_volatility_pct": 0.0,
        "retirement_spending_monthly": None,
        "guardrail_cut_pct": 0.0,
    }
    assert client.post("/api/retirement", json=base_plan).status_code == 200

    # 1) $100,000 tax_free inflow in Y + 1
    ev_resp = client.post(
        "/api/retirement/life-events",
        json={
            "name": "Inheritance",
            "direction": "inflow",
            "amount": 100000.0,
            "start_year": y + 1,
            "tax_mode": "tax_free",
        },
    )
    assert ev_resp.status_code == 200, ev_resp.text
    ev_id = ev_resp.json()["id"]

    row = _row_by_year(client.get("/api/retirement").json()["projection"], y + 1)
    assert row["taxes"] == pytest.approx(0.0, abs=0.02)
    assert row["capital_gains_tax"] == pytest.approx(0.0, abs=0.02)
    assert row["taxable_balance"] == pytest.approx(200000.0, abs=0.02)
    assert row["taxable_basis"] == pytest.approx(150000.0, abs=0.02)

    # 2) $100,000 capital_gains inflow with tax_rate_override_pct = null (uses plan 20%)
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_id}",
            json={"tax_mode": "capital_gains", "tax_rate_override_pct": None},
        ).status_code
        == 200
    )
    row = _row_by_year(client.get("/api/retirement").json()["projection"], y + 1)
    assert row["taxes"] == pytest.approx(20000.0, abs=0.02)
    assert row["capital_gains_tax"] == pytest.approx(20000.0, abs=0.02)
    assert row["taxable_balance"] == pytest.approx(180000.0, abs=0.02)
    assert row["taxable_basis"] == pytest.approx(130000.0, abs=0.02)
    assert row["life_events"][0]["gross_amount"] == pytest.approx(100000.0, abs=0.02)
    assert row["life_events"][0]["tax"] == pytest.approx(20000.0, abs=0.02)
    assert row["life_events"][0]["net_amount"] == pytest.approx(80000.0, abs=0.02)

    # 3) Patch capital_gains inflow to tax_rate_override_pct = 10.0
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_id}",
            json={"tax_rate_override_pct": 10.0},
        ).status_code
        == 200
    )
    row = _row_by_year(client.get("/api/retirement").json()["projection"], y + 1)
    assert row["taxes"] == pytest.approx(10000.0, abs=0.02)
    assert row["capital_gains_tax"] == pytest.approx(10000.0, abs=0.02)
    assert row["taxable_balance"] == pytest.approx(190000.0, abs=0.02)
    assert row["taxable_basis"] == pytest.approx(140000.0, abs=0.02)

    # 4) $50,000 ordinary_income inflow with tax_rate_override_pct = null
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_id}",
            json={
                "amount": 50000.0,
                "tax_mode": "ordinary_income",
                "tax_rate_override_pct": None,
            },
        ).status_code
        == 200
    )
    row = _row_by_year(client.get("/api/retirement").json()["projection"], y + 1)
    assert row["ordinary_income"] == pytest.approx(50000.0, abs=0.02)
    assert row["taxes"] == pytest.approx(6074.0, abs=0.02)
    assert row["capital_gains_tax"] == pytest.approx(0.0, abs=0.02)
    assert row["taxable_balance"] == pytest.approx(143926.0, abs=0.02)
    assert row["taxable_basis"] == pytest.approx(93926.0, abs=0.02)

    # 5) Patch ordinary_income inflow to tax_rate_override_pct = 25.0 (flat tax, not added to progressive income)
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_id}",
            json={"tax_rate_override_pct": 25.0},
        ).status_code
        == 200
    )
    row = _row_by_year(client.get("/api/retirement").json()["projection"], y + 1)
    assert row["taxes"] == pytest.approx(12500.0, abs=0.02)
    assert row["ordinary_income"] == pytest.approx(0.0, abs=0.02)
    assert row["taxable_balance"] == pytest.approx(137500.0, abs=0.02)
    assert row["taxable_basis"] == pytest.approx(87500.0, abs=0.02)

    # Verify progressive ordinary_income inflow reduces fill_bracket (12%) Roth conversion to 16500.0
    _create_account(
        client,
        name="Traditional IRA",
        acct_type="retirement",
        tax_treatment="pretax",
        balance=100000.0,
        month=month,
    )
    plan_with_conv = {
        **base_plan,
        "roth_conversion_strategy": "fill_bracket",
        "roth_conversion_bracket_pct": 12.0,
    }
    assert client.post("/api/retirement", json=plan_with_conv).status_code == 200
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_id}",
            json={"tax_rate_override_pct": None},
        ).status_code
        == 200
    )
    conv_row = _row_by_year(client.get("/api/retirement").json()["projection"], y + 1)
    assert conv_row["roth_conversion"] == pytest.approx(18550.0, abs=0.02)


def test_criterion_5_outflow_drawdown_order_grossup_and_depletion(client: TestClient) -> None:
    """Criterion 5: Outflow drawdown across roth_first vs pretax_first, tax gross-up, and shortfall."""
    y = _current_year()
    month = f"{y}-11"
    _create_account(
        client,
        name="Taxable",
        acct_type="investment",
        tax_treatment="taxable",
        balance=20000.0,
        month=month,
    )
    _create_account(
        client,
        name="Traditional IRA",
        acct_type="retirement",
        tax_treatment="pretax",
        balance=30000.0,
        month=month,
    )
    _create_account(
        client,
        name="Roth IRA",
        acct_type="retirement",
        tax_treatment="roth",
        balance=15000.0,
        month=month,
    )

    base_plan = {
        "people": [
            {
                "name": "Shaka",
                "birth_year": y - 65,
                "retirement_age": 60,
                "life_expectancy": 68,
            }
        ],
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "taxable_dividend_yield_pct": 0.0,
        "return_volatility_pct": 0.0,
        "retirement_spending_monthly": 1000.0,
        "withdrawal_order": "roth_first",
        "guardrail_cut_pct": 0.0,
    }
    assert client.post("/api/retirement", json=base_plan).status_code == 200

    ev_resp = client.post(
        "/api/retirement/life-events",
        json={
            "name": "Roof & Remodel",
            "preset": "major_expense",
            "direction": "outflow",
            "amount": 40000.0,
            "start_year": y + 1,
            "use_529_first": False,
        },
    )
    assert ev_resp.status_code == 200, ev_resp.text
    ev_id = ev_resp.json()["id"]

    # roth_first: Taxable (20k) -> Roth (15k) -> Pre-tax (>17k grossed up for tax above $16,100 deduction)
    r_roth_first = _row_by_year(client.get("/api/retirement").json()["projection"], y + 1)
    assert r_roth_first["living_spending"] == pytest.approx(12000.0, abs=0.02)
    assert r_roth_first["need"] == pytest.approx(12000.0, abs=0.02)
    assert r_roth_first.get("life_event_outflow") == pytest.approx(40000.0, abs=0.02)
    assert r_roth_first["withdrawal_taxable"] == pytest.approx(20000.0, abs=0.02)
    assert r_roth_first["withdrawal_roth"] == pytest.approx(15000.0, abs=0.02)
    assert r_roth_first["withdrawal_pretax"] == pytest.approx(17000.0, abs=0.02)
    expected_outflow = (
        r_roth_first["need"]
        + r_roth_first["life_event_outflow"]
        + r_roth_first["taxes"]
        + r_roth_first.get("penalties", 0.0)
    )
    assert r_roth_first["total_outflow"] == pytest.approx(expected_outflow, abs=0.02)
    assert r_roth_first["total_spendable_income"] == pytest.approx(
        r_roth_first["total_outflow"], abs=0.02
    )
    assert "Roof & Remodel" not in " ".join(r_roth_first.get("flags", []))

    # pretax_first: Taxable (20k) -> Pre-tax (exhausts 30k) -> Roth covers only the remaining gap (<15k)
    assert (
        client.post(
            "/api/retirement",
            json={**base_plan, "withdrawal_order": "pretax_first"},
        ).status_code
        == 200
    )
    r_pretax_first = _row_by_year(client.get("/api/retirement").json()["projection"], y + 1)
    assert r_pretax_first["withdrawal_taxable"] == pytest.approx(20000.0, abs=0.02)
    assert r_pretax_first["withdrawal_pretax"] == pytest.approx(30000.0, abs=0.02)
    assert 0.0 < r_pretax_first["withdrawal_roth"] < 15000.0

    # Increase outflow to $80,000 in Y + 1 so all accounts exhaust
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_id}",
            json={"amount": 80000.0},
        ).status_code
        == 200
    )
    exhausted = client.get("/api/retirement").json()
    r_exhausted = _row_by_year(exhausted["projection"], y + 1)
    assert r_exhausted["shortfall"] > 0.0
    assert exhausted["summary"]["depletion_year"] == y + 1
    assert (r_exhausted["total_outflow"] - r_exhausted["total_spendable_income"]) == pytest.approx(
        r_exhausted["shortfall"], abs=0.02
    )


def test_criterion_6_education_529_pool_routing_compounding_and_fx(client: TestClient) -> None:
    """Criterion 6: Separate 529 pool, 529-first drawdown, compounding, and FX conversion."""
    y = _current_year()
    month = f"{y}-11"
    _create_account(
        client,
        name="College 529",
        acct_type="529",
        tax_treatment="n/a",
        balance=50000.0,
        month=month,
    )
    _create_account(
        client,
        name="Taxable",
        acct_type="investment",
        tax_treatment="taxable",
        balance=30000.0,
        month=month,
    )
    _create_account(
        client,
        name="Roth IRA",
        acct_type="retirement",
        tax_treatment="roth",
        balance=40000.0,
        month=month,
    )

    base_plan = {
        "people": [
            {
                "name": "Shaka",
                "birth_year": y - 65,
                "retirement_age": 60,
                "life_expectancy": 68,
            }
        ],
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "taxable_dividend_yield_pct": 0.0,
        "return_volatility_pct": 0.0,
        "retirement_spending_monthly": None,
        "guardrail_cut_pct": 0.0,
    }
    assert client.post("/api/retirement", json=base_plan).status_code == 200

    accts_data = client.get("/api/retirement/accounts").json()
    ret_data = client.get("/api/retirement").json()
    assert accts_data.get("education_529_total") == pytest.approx(50000.0, abs=0.02)
    assert accts_data["current_balance"] == pytest.approx(70000.0, abs=0.02)
    assert ret_data.get("education_529_total") == pytest.approx(50000.0, abs=0.02)
    assert ret_data["current_balance"] == pytest.approx(70000.0, abs=0.02)
    assert ret_data["summary"]["after_tax_wealth_at_plan_end_real"] == pytest.approx(
        70000.0, abs=0.02
    )

    ev_resp = client.post(
        "/api/retirement/life-events",
        json={
            "name": "College",
            "preset": "college",
            "direction": "outflow",
            "amount": 40000.0,
            "start_year": y + 1,
            "end_year": y + 2,
            "use_529_first": True,
        },
    )
    assert ev_resp.status_code == 200, ev_resp.text
    ev_id = ev_resp.json()["id"]

    proj = client.get("/api/retirement").json()["projection"]
    row0 = _row_by_year(proj, y)
    row1 = _row_by_year(proj, y + 1)
    row2 = _row_by_year(proj, y + 2)

    assert row0.get("education_529_balance") == pytest.approx(50000.0, abs=0.02)
    assert row0.get("withdrawal_529") == pytest.approx(0.0, abs=0.02)
    assert row0["balance"] == pytest.approx(70000.0, abs=0.02)

    assert row1.get("withdrawal_529") == pytest.approx(40000.0, abs=0.02)
    assert row1.get("education_529_balance") == pytest.approx(10000.0, abs=0.02)
    assert row1["withdrawal_taxable"] == pytest.approx(0.0, abs=0.02)
    assert row1["taxes"] == pytest.approx(0.0, abs=0.02)
    assert row1["balance"] == pytest.approx(70000.0, abs=0.02)
    assert row1["total_spendable_income"] == pytest.approx(40000.0, abs=0.02)
    assert row1["total_outflow"] == pytest.approx(40000.0, abs=0.02)

    assert row2.get("withdrawal_529") == pytest.approx(10000.0, abs=0.02)
    assert row2.get("education_529_balance") == pytest.approx(0.0, abs=0.02)
    assert row2["withdrawal_taxable"] == pytest.approx(30000.0, abs=0.02)
    assert row2["withdrawal_roth"] == pytest.approx(0.0, abs=0.02)
    assert row2["balance"] == pytest.approx(40000.0, abs=0.02)
    assert row2["total_spendable_income"] == pytest.approx(40000.0, abs=0.02)
    assert row2["total_outflow"] == pytest.approx(40000.0, abs=0.02)

    # Patching use_529_first = false leaves 529 untouched and draws Taxable (30k) + Roth (10k) in Y + 1
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_id}",
            json={"use_529_first": False},
        ).status_code
        == 200
    )
    proj_no_529 = client.get("/api/retirement").json()["projection"]
    for row in proj_no_529:
        assert row.get("education_529_balance") == pytest.approx(50000.0, abs=0.02)
        assert row.get("withdrawal_529") == pytest.approx(0.0, abs=0.02)
    r1_no_529 = _row_by_year(proj_no_529, y + 1)
    assert r1_no_529["withdrawal_taxable"] == pytest.approx(30000.0, abs=0.02)
    assert r1_no_529["withdrawal_roth"] == pytest.approx(10000.0, abs=0.02)

    # Re-enable use_529_first = true, one-time $60,000 in Y + 2, annual_return_pct = 12.0
    assert (
        client.patch(
            f"/api/retirement/life-events/{ev_id}",
            json={
                "use_529_first": True,
                "amount": 60000.0,
                "start_year": y + 2,
                "end_year": y + 2,
            },
        ).status_code
        == 200
    )
    assert (
        client.post("/api/retirement", json={**base_plan, "annual_return_pct": 12.0}).status_code
        == 200
    )
    proj_growth = client.get("/api/retirement").json()["projection"]
    g1 = _row_by_year(proj_growth, y + 1)
    g2 = _row_by_year(proj_growth, y + 2)
    assert g1.get("education_529_balance") == pytest.approx(56341.25, abs=0.02)
    assert g2.get("withdrawal_529") == pytest.approx(56341.25, abs=0.02)
    assert g2["withdrawal_taxable"] == pytest.approx(3658.75, abs=0.02)

    # Non-USD 529 account converts latest snapshot via fx_rates
    fx_resp = client.put("/api/fx-rates/EUR", json={"rate_to_usd": 1.2})
    assert fx_resp.status_code == 200, fx_resp.text
    eur_id = _create_account(
        client,
        name="Euro 529",
        acct_type="529",
        tax_treatment="n/a",
        balance=5000.0,
        month=f"{y}-10",
        currency="EUR",
    )
    assert (
        client.post(
            "/api/networth",
            json={"month": f"{y}-11", "account_id": eur_id, "balance": 10000.0},
        ).status_code
        == 200
    )
    assert client.get("/api/retirement/accounts").json().get(
        "education_529_total"
    ) == pytest.approx(62000.0, abs=0.02)
    assert client.get("/api/retirement").json().get("education_529_total") == pytest.approx(
        62000.0, abs=0.02
    )


def _extract_endpoint_metrics(
    client: TestClient,
) -> tuple[dict[str, float], dict[str, float], dict]:
    ret = client.get("/api/retirement").json()
    scen = client.get("/api/retirement/scenarios").json()
    stress = client.get("/api/retirement/stress-tests").json()
    home = client.get("/api/home").json()
    report = client.get("/api/report/plan").json()

    base_scen = next(
        (s for s in scen["scenarios"] if s.get("is_base_plan")),
        scen["scenarios"][0],
    )
    ending_balances = {
        "retirement": float(ret["summary"]["balance_at_plan_end"]),
        "scenarios": float(base_scen["ending_balance"]),
        "stress_tests": float(stress["base"]["ending_balance"]),
        "report_plan": float(report["retirement"]["summary"]["balance_at_plan_end"]),
    }
    mc_success = {
        "retirement": float(ret["monte_carlo"]["success_pct"]),
        "scenarios": float(base_scen["mc_success_pct"]),
        "stress_tests": float(stress["base"]["mc_success_pct"]),
        "home": float(home["retirement"]["success_pct"]),
        "report_plan": float(report["retirement"]["summary"]["monte_carlo_success_pct"]),
    }
    return ending_balances, mc_success, report


def test_criterion_7_cross_endpoint_propagation_and_enable_toggle(client: TestClient) -> None:
    """Criterion 7: Enabled outflow lowers ending balance & MC odds across all 5 endpoints; disabling restores."""
    y = _current_year()
    month = f"{y}-11"
    _create_account(
        client,
        name="Taxable",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100000.0,
        month=month,
    )
    _create_account(
        client,
        name="401k",
        acct_type="retirement",
        tax_treatment="pretax",
        balance=500000.0,
        month=month,
    )

    save = client.post(
        "/api/retirement",
        json={
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 55,
                    "retirement_age": 65,
                    "life_expectancy": 80,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 3500.0,
                }
            ],
            "annual_return_pct": 6.0,
            "inflation_pct": 2.0,
            "return_volatility_pct": 14.0,
            "retirement_spending_monthly": 6000.0,
        },
    )
    assert save.status_code == 200, save.text

    base_ends, base_mcs, _ = _extract_endpoint_metrics(client)
    for key, val in base_ends.items():
        assert val > 0.0, f"Baseline ending balance on {key} must be positive, got {val}"
    for key, val in base_mcs.items():
        assert val > 0.0, f"Baseline MC success_pct on {key} must be positive, got {val}"

    ev_resp = client.post(
        "/api/retirement/life-events",
        json={
            "name": "Major Purchase",
            "preset": "major_expense",
            "direction": "outflow",
            "amount": 300000.0,
            "start_year": y + 2,
            "enabled": True,
        },
    )
    assert ev_resp.status_code == 200, ev_resp.text
    ev_id = ev_resp.json()["id"]

    act_ends, act_mcs, active_report = _extract_endpoint_metrics(client)
    for key, base_end in base_ends.items():
        assert act_ends[key] < base_end, (
            f"Expected lower ending balance on {key}: {act_ends[key]} vs {base_end}"
        )
    for key, base_mc in base_mcs.items():
        assert act_mcs[key] < base_mc, (
            f"Expected lower MC success_pct on {key}: {act_mcs[key]} vs {base_mc}"
        )

    rep_ret = active_report.get("retirement", {})
    rep_events = rep_ret.get("life_events")
    assert isinstance(rep_events, list) and len(rep_events) == 1
    assert rep_events[0]["id"] == ev_id
    assert "education_529_total" in rep_ret

    # Disable event and verify exact restoration across all 5 endpoints while keeping event in list
    patch_resp = client.patch(
        f"/api/retirement/life-events/{ev_id}",
        json={"enabled": False},
    )
    assert patch_resp.status_code == 200, patch_resp.text

    dis_ends, dis_mcs, _ = _extract_endpoint_metrics(client)
    for key, base_end in base_ends.items():
        assert dis_ends[key] == pytest.approx(base_end, abs=0.01), (
            f"Mismatch ending balance on {key}"
        )
    for key, base_mc in base_mcs.items():
        assert dis_mcs[key] == pytest.approx(base_mc, abs=0.01), f"Mismatch MC success_pct on {key}"

    ret_after_disable = client.get("/api/retirement").json()
    saved_events = ret_after_disable.get("life_events", [])
    assert len(saved_events) == 1
    assert saved_events[0]["id"] == ev_id
    assert saved_events[0]["enabled"] is False


def test_criterion_8a_year_boundaries_past_current_partial_and_post_plan(
    client: TestClient,
) -> None:
    """Criterion 8 (part 1): Past, current-year, partial-overlap, and post-plan year boundary handling."""
    y = _current_year()
    month = f"{y}-11"
    _create_account(
        client,
        name="Taxable",
        acct_type="investment",
        tax_treatment="taxable",
        balance=100000.0,
        month=month,
    )
    save = client.post(
        "/api/retirement",
        json={
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 50,
                    "retirement_age": 60,
                    "life_expectancy": 65,
                }
            ],
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "taxable_cost_basis_pct": 100.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": None,
            "guardrail_cut_pct": 0.0,
        },
    )
    assert save.status_code == 200, save.text

    events = [
        {
            "name": "Past Event",
            "direction": "inflow",
            "amount": 10000.0,
            "start_year": y - 1,
            "end_year": y - 1,
        },
        {
            "name": "Current Year",
            "direction": "inflow",
            "amount": 10000.0,
            "start_year": y,
            "end_year": y,
        },
        {
            "name": "Partial Overlap",
            "direction": "inflow",
            "amount": 20000.0,
            "start_year": y,
            "end_year": y + 2,
        },
        {
            "name": "Post Plan",
            "direction": "inflow",
            "amount": 10000.0,
            "start_year": y + 20,
            "end_year": y + 20,
        },
    ]
    for payload in events:
        r = client.post("/api/retirement/life-events", json=payload)
        assert r.status_code == 200, r.text

    ret = client.get("/api/retirement").json()
    assert len(ret.get("life_events", [])) == 4

    proj = ret["projection"]
    assert proj[0]["year"] == y
    assert proj[-1]["year"] == y + 15
    assert proj[0].get("life_event_inflow") == 0.0
    assert proj[0].get("life_events") == []
    assert proj[0]["taxable_balance"] == pytest.approx(100000.0, abs=0.02)

    r1 = _row_by_year(proj, y + 1)
    r2 = _row_by_year(proj, y + 2)
    assert r1.get("life_event_inflow") == pytest.approx(20000.0, abs=0.02)
    assert len(r1.get("life_events", [])) == 1
    assert r1["life_events"][0]["name"] == "Partial Overlap"
    assert r2.get("life_event_inflow") == pytest.approx(20000.0, abs=0.02)
    assert r2["taxable_balance"] == pytest.approx(140000.0, abs=0.02)

    for yr in range(y + 3, y + 16):
        rk = _row_by_year(proj, yr)
        assert rk.get("life_event_inflow") == 0.0
        assert rk.get("life_events") == []
        assert rk["taxable_balance"] == pytest.approx(140000.0, abs=0.02)


def test_criterion_8b_seeded_demo_database_unchanged(client: TestClient) -> None:
    """Criterion 8 (part 2): Freshly seeded demo database has empty life_events, 0 529, and intact RSU/projection."""
    from scripts.seed_demo_db import seed

    seed(client)
    resp = client.get("/api/retirement")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data.get("life_events") == []
    assert data.get("education_529_total") == 0.0
    assert data.get("current_balance") == pytest.approx(1297650.0, abs=0.02)
    proj = data.get("projection", [])
    assert len(proj) > 5
    assert sum(row.get("rsu_vest", 0.0) for row in proj) > 0.0
    assert data.get("current_balance", 0.0) > 0.0
    for row in proj:
        assert "life_event_inflow" in row and row["life_event_inflow"] == 0.0
        assert "life_event_outflow" in row and row["life_event_outflow"] == 0.0
        assert "withdrawal_529" in row and row["withdrawal_529"] == 0.0
        assert "education_529_balance" in row and row["education_529_balance"] == 0.0
        assert "life_events" in row and row["life_events"] == []


def test_criterion_9_document_stylesheet_and_script_contract(client: TestClient) -> None:
    """Criterion 9: GET / HTML structure, presets, form fields, CSS mobile/tabular-nums, and JS wiring."""
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    # 1) #tab-retirement contains #ret-life-events-card with <details id="ret-life-events-details">
    # placed after #retirement-form and before #retirement-line-chart
    script_split = html.split("<script", 1)[0]
    pos_tab = script_split.find('id="tab-retirement"')
    pos_form = script_split.find('id="retirement-form"')
    pos_card = script_split.find('id="ret-life-events-card"')
    pos_details = script_split.find('id="ret-life-events-details"')
    pos_chart = script_split.find('id="retirement-line-chart"')

    assert pos_tab != -1, "Missing #tab-retirement"
    assert pos_form != -1, "Missing #retirement-form"
    assert pos_card != -1, "Missing #ret-life-events-card"
    assert pos_details != -1, "Missing #ret-life-events-details"
    assert pos_chart != -1, "Missing #retirement-line-chart"
    assert pos_tab < pos_form < pos_card < pos_details < pos_chart
    assert re.search(r"<details[^>]*\bid=[\"']ret-life-events-details[\"']", script_split)

    # 2) #ret-le-presets contains quick-fill preset buttons for all six presets alongside #ret-le-add-btn
    assert 'id="ret-le-presets"' in script_split
    assert 'id="ret-le-add-btn"' in script_split
    for preset in (
        "college",
        "home_sale",
        "inheritance",
        "part_time_work",
        "pension",
        "major_expense",
    ):
        assert re.search(rf"\bdata-preset=[\"']{preset}[\"']", script_split), (
            f"Missing preset button {preset}"
        )

    # 3) #ret-le-form controls and labels
    for control_id in (
        "ret-le-form",
        "ret-le-name",
        "ret-le-direction",
        "ret-le-amount",
        "ret-le-shape",
        "ret-le-start-year",
        "ret-le-end-year",
        "ret-le-fixed-nominal",
        "ret-le-tax-mode",
        "ret-le-tax-override",
        "ret-le-use-529",
        "ret-le-notes",
    ):
        assert f'id="{control_id}"' in script_split, f"Missing #{control_id} in HTML"

    assert "Fixed nominal (no inflation)" in script_split
    assert "Draw from 529 accounts first" in script_split
    for tax_mode in ("tax_free", "ordinary_income", "capital_gains"):
        assert re.search(rf"<option[^>]*\bvalue=[\"']{tax_mode}[\"']", script_split), (
            f"Missing option {tax_mode}"
        )

    # 4) CSS: font-variant-numeric: tabular-nums on life-event amounts/badges & @media (max-width: 639px) rules
    css = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", html, flags=re.DOTALL))
    assert re.search(
        r"\.ret-le-[^{]*\{[^}]*font-variant-numeric\s*:\s*tabular-nums",
        css,
        flags=re.DOTALL,
    ), "Missing tabular-nums CSS rule on .ret-le-* elements"

    mobile_blocks = "\n".join(
        _extract_braced_blocks(css, r"@media\s*\(\s*max-width\s*:\s*639px\s*\)")
    )
    assert ".ret-le-" in mobile_blocks, "Missing .ret-le-* rules inside @media (max-width: 639px)"
    assert re.search(r"min-height\s*:\s*44px", mobile_blocks), (
        "Missing min-height: 44px in mobile CSS"
    )
    assert re.search(
        r"(grid-template-columns\s*:\s*(?:1fr|minmax\(0,\s*1fr\))|flex-direction\s*:\s*column)",
        mobile_blocks,
    ), "Missing single-column stacking rule in @media (max-width: 639px)"

    # 5) JS: formatWholeMoney & formatCompactMoney, retMarkers in renderRetirementProjection,
    # and 'Life event inflows' & '529 withdrawals' in renderRetirementIncomeTaxChart
    js = "\n".join(re.findall(r"<script[^>]*>(.*?)</script>", html, flags=re.DOTALL))
    assert "/api/retirement/life-events" in js
    assert "formatWholeMoney" in js
    assert "formatCompactMoney" in js
    assert not re.search(r"\$-\$\{|\$-\s*\+", js), "Do not construct raw $- negative money strings"
    assert "#ffd60a" in js and "#ff9f0a" in js

    proj_fn_blocks = _extract_braced_blocks(
        js, r"(?:async\s+)?function\s+renderRetirementProjection\b"
    )
    assert proj_fn_blocks, "Missing renderRetirementProjection function"
    proj_fn = proj_fn_blocks[0]
    assert "retMarkers" in proj_fn
    assert re.search(r"life[_E]vent", proj_fn), (
        "Missing life-event marker logic in renderRetirementProjection"
    )

    inc_fn_blocks = _extract_braced_blocks(
        js, r"(?:async\s+)?function\s+renderRetirementIncomeTaxChart\b"
    )
    assert inc_fn_blocks, "Missing renderRetirementIncomeTaxChart function"
    inc_fn = inc_fn_blocks[0]
    assert re.search(r"['\"]Life event inflows['\"]", inc_fn), (
        "Missing 'Life event inflows' bar in income/tax chart"
    )
    assert re.search(r"['\"]529 withdrawals['\"]", inc_fn), (
        "Missing '529 withdrawals' bar in income/tax chart"
    )
