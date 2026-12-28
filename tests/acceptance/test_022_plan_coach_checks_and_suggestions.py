"""Acceptance tests for Spec 022: Plan coach: automatic checks and suggestions.

Covers Stage 3 acceptance criteria 1-13 via the HTTP API (`client` fixture)
and the `GET /` HTML/CSS/JS contract.
"""

from __future__ import annotations

import re
from datetime import date
from html.parser import HTMLParser
from typing import Any

import pytest
from fastapi.testclient import TestClient

ALL_RULE_TYPES = {
    "retirement_contrib_room",
    "roth_conversion_window",
    "asset_location",
    "single_stock_concentration",
    "cash_drag",
    "budget_overrun",
    "emergency_fund_low",
    "high_apr_debt",
}

VALID_TABS = {
    "home",
    "spending",
    "budget",
    "networth",
    "investments",
    "rental",
    "retirement",
    "backup",
}


# ---------------------------------------------------------------------------
# HTTP setup & assertion helpers
# ---------------------------------------------------------------------------


def _create_account(
    client: TestClient,
    *,
    name: str,
    acct_type: str,
    owner: str | None = None,
    tax_treatment: str | None = None,
    currency: str = "USD",
) -> int:
    payload: dict[str, Any] = {
        "name": name,
        "type": acct_type,
        "currency": currency,
    }
    if owner is not None:
        payload["owner"] = owner
    if tax_treatment is not None:
        payload["tax_treatment"] = tax_treatment
    resp = client.post("/api/accounts", json=payload)
    assert resp.status_code in (200, 201), resp.text
    return int(resp.json()["id"])


def _set_fx_rate(client: TestClient, currency: str, rate_to_usd: float) -> None:
    resp = client.put(f"/api/fx-rates/{currency}", json={"rate_to_usd": rate_to_usd})
    assert resp.status_code in (200, 201), resp.text


def _add_snapshot(
    client: TestClient,
    *,
    account_id: int,
    month: str,
    balance: float,
) -> None:
    resp = client.post(
        "/api/networth",
        json={"month": month, "account_id": account_id, "balance": balance},
    )
    assert resp.status_code in (200, 201), resp.text


def _import_holdings(
    client: TestClient,
    *,
    account_id: int,
    as_of_date: str,
    rows: list[tuple[str, str, float, float, float]],
) -> None:
    lines = ["symbol,description,shares,price,value"]
    for symbol, desc, shares, price, value in rows:
        safe_desc = desc.replace('"', '""')
        lines.append(f'{symbol},"{safe_desc}",{shares},{price},{value}')
    csv_bytes = ("\n".join(lines) + "\n").encode("utf-8")
    resp = client.post(
        "/api/import/holdings",
        params={
            "account_id": account_id,
            "as_of_date": as_of_date,
            "symbol_column": "symbol",
            "description_column": "description",
            "shares_column": "shares",
            "price_column": "price",
            "value_column": "value",
        },
        files={"file": ("holdings.csv", csv_bytes, "text/csv")},
    )
    assert resp.status_code in (200, 201), resp.text


def _add_transaction(
    client: TestClient,
    *,
    account_id: int,
    tx_date: str,
    description: str,
    amount: float,
    category: str,
) -> None:
    resp = client.post(
        "/api/transactions",
        json={
            "account_id": account_id,
            "date": tx_date,
            "description": description,
            "amount": amount,
            "category": category,
        },
    )
    assert resp.status_code in (200, 201), resp.text


def _save_retirement_plan(
    client: TestClient,
    *,
    people: list[dict[str, Any]],
    roth_conversion_strategy: str = "none",
    roth_conversion_bracket_pct: float = 22.0,
    roth_conversion_annual: float = 0.0,
    retirement_spending_monthly: float = 6000.0,
) -> None:
    normalized_people = []
    for person in people:
        normalized_people.append(
            {
                "name": person["name"],
                "birth_year": person["birth_year"],
                "retirement_age": person.get("retirement_age", 65),
                "contrib_pretax_monthly": person.get("contrib_pretax_monthly", 0.0),
                "contrib_roth_monthly": person.get("contrib_roth_monthly", 0.0),
                "contrib_taxable_monthly": person.get("contrib_taxable_monthly", 0.0),
            }
        )
    resp = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 7.0,
            "inflation_pct": 2.5,
            "retirement_spending_monthly": retirement_spending_monthly,
            "roth_conversion_strategy": roth_conversion_strategy,
            "roth_conversion_bracket_pct": roth_conversion_bracket_pct,
            "roth_conversion_annual": roth_conversion_annual,
            "people": normalized_people,
        },
    )
    assert resp.status_code in (200, 201), resp.text


def _by_key(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {item["rule_key"]: item for item in items}


def _by_type(items: list[dict[str, Any]], rule_type: str) -> list[dict[str, Any]]:
    return [item for item in items if item["rule_type"] == rule_type]


def _get_plan_coach(client: TestClient, *, as_of: str | None = None) -> dict[str, Any]:
    params = {"as_of": as_of} if as_of is not None else None
    resp = client.get("/api/plan-coach", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


# ---------------------------------------------------------------------------
# Criterion 1: Authentication (401), validation (422), and missing state (404)
# ---------------------------------------------------------------------------


def test_ac01_auth_validation_and_not_found(client: TestClient) -> None:
    unauth = TestClient(client.app)

    r_get = unauth.get("/api/plan-coach")
    assert r_get.status_code == 401

    r_put = unauth.put("/api/plan-coach/rules/cash_drag", json={"action": "dismiss"})
    assert r_put.status_code == 401

    r_del = unauth.delete("/api/plan-coach/rules/cash_drag")
    assert r_del.status_code == 401

    # Unauthenticated PUT must not have written any row in plan_coach_rule_states
    r_missing = client.delete("/api/plan-coach/rules/cash_drag")
    assert r_missing.status_code == 404

    # Invalid as_of query dates -> 422
    for bad_date in ("2026-02-30", "bad-date", "2026-13-01", "2026-1-05"):
        resp = client.get("/api/plan-coach", params={"as_of": bad_date})
        assert resp.status_code == 422, f"Expected 422 for as_of={bad_date!r}"

    # Invalid action on PUT -> 422
    resp_bad_action = client.put(
        "/api/plan-coach/rules/cash_drag",
        json={"action": "archive"},
    )
    assert resp_bad_action.status_code == 422

    # Invalid as_of inside PUT body -> 422
    resp_bad_put_date = client.put(
        "/api/plan-coach/rules/cash_drag",
        json={"action": "snooze", "as_of": "2026-02-30"},
    )
    assert resp_bad_put_date.status_code == 422

    # Malformed rule_key on PUT and DELETE -> 422
    for bad_key in ("Uppercase_Key", "has space", "bad$char", "-leading-dash"):
        r_bad_put = client.put(
            f"/api/plan-coach/rules/{bad_key}",
            json={"action": "dismiss"},
        )
        assert r_bad_put.status_code == 422, f"Expected 422 on PUT {bad_key!r}"
        r_bad_del = client.delete(f"/api/plan-coach/rules/{bad_key}")
        assert r_bad_del.status_code == 422, f"Expected 422 on DELETE {bad_key!r}"


# ---------------------------------------------------------------------------
# Criterion 2: Empty database baseline
# ---------------------------------------------------------------------------


def test_ac02_empty_database_baseline(client: TestClient) -> None:
    resp = client.get("/api/plan-coach")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["as_of"] == date.today().isoformat()
    assert body["active"] == []
    assert body["dismissed"] == []
    assert body["summary"] == {
        "active_count": 0,
        "action_count": 0,
        "opportunity_count": 0,
        "info_count": 0,
        "dismissed_count": 0,
        "snoozed_count": 0,
        "passing_count": 8,
    }

    passing = body["passing"]
    assert len(passing) == 8
    assert {item["rule_type"] for item in passing} == ALL_RULE_TYPES
    for item in passing:
        assert item["state"] == "passing"
        assert item["has_data"] is False
        assert item["jump"]["tab"] in VALID_TABS
        assert item["jump"]["label"]


# ---------------------------------------------------------------------------
# Criterion 3: Unused 401(k) / IRA contribution room (retirement_contrib_room)
# ---------------------------------------------------------------------------


def test_ac03_retirement_contribution_room_401k_ira_and_age_caps(
    client: TestClient,
) -> None:
    # Blair (age 61 in 2026 -> SECURE 2.0 $35,750 super catch-up) has $0 pre-tax
    # contrib, so 401(k)-class detection relies on matched retirement account name.
    _create_account(
        client,
        name="Blair 403(b) Plan",
        acct_type="retirement",
        owner="Blair",
        tax_treatment="roth",
    )
    # Dana (age 52 in 2026) has only an IRA account and $0 pre-tax contrib -> $8,600 IRA cap.
    _create_account(
        client,
        name="Dana Roth IRA",
        acct_type="retirement",
        owner="Dana",
        tax_treatment="roth",
    )

    _save_retirement_plan(
        client,
        people=[
            # Age 40 (<50), 401(k) via contrib_pretax_monthly > 0:
            # annual = (1000 + 250) * 12 = $15,000 vs $24,500 cap -> $9,500 unused
            {
                "name": "Alex Hinds",
                "birth_year": 1986,
                "retirement_age": 65,
                "contrib_pretax_monthly": 1000.0,
                "contrib_roth_monthly": 250.0,
            },
            # Age 61 (60-63), 403(b) account match:
            # annual = 2000 * 12 = $24,000 vs $35,750 cap -> $11,750 unused
            {
                "name": "Blair",
                "birth_year": 1965,
                "retirement_age": 65,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 2000.0,
            },
            # Age 55 (50-59), 401(k) within < $500 of $32,500 cap:
            # annual = 2675 * 12 = $32,100 -> $400 unused (< $500) -> passing!
            {
                "name": "Casey",
                "birth_year": 1971,
                "retirement_age": 65,
                "contrib_pretax_monthly": 2675.0,
                "contrib_roth_monthly": 0.0,
            },
            # Age 52 (>=50), IRA cap $8,600:
            # annual = 500 * 12 = $6,000 -> $2,600 unused -> triggers!
            {
                "name": "Dana",
                "birth_year": 1974,
                "retirement_age": 65,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 500.0,
            },
            # Age 30 (<50), IRA cap $7,500:
            # annual = 500 * 12 = $6,000 -> $1,500 unused -> triggers!
            {
                "name": "Evan",
                "birth_year": 1996,
                "retirement_age": 65,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 500.0,
            },
            # Age 68 > retirement_age 65 -> already retired -> must NOT trigger!
            {
                "name": "Fran",
                "birth_year": 1958,
                "retirement_age": 65,
                "contrib_pretax_monthly": 0.0,
                "contrib_roth_monthly": 0.0,
            },
        ],
    )

    resp = client.get("/api/plan-coach", params={"as_of": "2026-12-28"})
    assert resp.status_code == 200, resp.text
    body = resp.json()

    active_by_key = _by_key(body["active"])
    passing_by_key = _by_key(body["passing"])

    # Alex (<50 401k)
    alex = active_by_key["retirement_contrib_room:alex-hinds"]
    assert alex["severity"] == "opportunity"
    assert alex["domain"] == "retirement_tax"
    assert alex["impact_usd"] == pytest.approx(9500.0)
    assert alex["jump"]["tab"] == "retirement"
    assert alex["jump"]["section_id"] == "ret-people"
    for token in ("40", "$15,000", "$24,500", "$9,500"):
        assert token in alex["explanation"]

    # Blair (60-63 SECURE 2.0 $35,750 catch-up via 403b account name)
    blair = active_by_key["retirement_contrib_room:blair"]
    assert blair["severity"] == "opportunity"
    assert blair["impact_usd"] == pytest.approx(11750.0)
    for token in ("61", "$24,000", "$35,750", "$11,750"):
        assert token in blair["explanation"]

    # Dana (50+ IRA $8,600 cap) & Evan (<50 IRA $7,500 cap)
    dana = active_by_key["retirement_contrib_room:dana"]
    assert dana["impact_usd"] == pytest.approx(2600.0)
    for token in ("52", "$6,000", "$8,600", "$2,600"):
        assert token in dana["explanation"]

    evan = active_by_key["retirement_contrib_room:evan"]
    assert evan["impact_usd"] == pytest.approx(1500.0)
    for token in ("30", "$6,000", "$7,500", "$1,500"):
        assert token in evan["explanation"]

    # Casey (< $500 below $32,500 cap) -> in passing with has_data: True
    assert "retirement_contrib_room:casey" not in active_by_key
    casey_pass = passing_by_key["retirement_contrib_room:casey"]
    assert casey_pass["has_data"] is True

    # Fran (already retired) -> never triggers active alert
    assert "retirement_contrib_room:fran" not in active_by_key


# ---------------------------------------------------------------------------
# Criterion 4: Roth conversion window before RMDs (roth_conversion_window)
# ---------------------------------------------------------------------------


def test_ac04_roth_conversion_window(client: TestClient) -> None:
    pretax_acct = _create_account(
        client,
        name="Alex Traditional 401(k)",
        acct_type="retirement",
        owner="Alex",
        tax_treatment="pretax",
    )
    _add_snapshot(client, account_id=pretax_acct, month="2026-12", balance=360000.0)

    # birth_year 1966 -> age 60 in 2026, retirement_age 62 -> window_start_age 63,
    # SECURE 2.0 RMD age 75 -> 12 conversion years (>= 2), $360,000 >= $100,000.
    _save_retirement_plan(
        client,
        people=[{"name": "Alex", "birth_year": 1966, "retirement_age": 62}],
        roth_conversion_strategy="none",
        roth_conversion_annual=0.0,
    )

    resp = client.get("/api/plan-coach", params={"as_of": "2026-12-28"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    active_by_key = _by_key(body["active"])
    assert "roth_conversion_window" in active_by_key

    alert = active_by_key["roth_conversion_window"]
    assert alert["severity"] == "opportunity"
    assert alert["domain"] == "retirement_tax"
    assert alert["jump"]["tab"] == "retirement"
    assert alert["jump"]["section_id"] == "ret-conv-strategy"
    for token in ("$360,000", "12", "63", "75"):
        assert token in alert["explanation"]

    # "fixed" with roth_conversion_annual <= 0 still triggers
    _save_retirement_plan(
        client,
        people=[{"name": "Alex", "birth_year": 1966, "retirement_age": 62}],
        roth_conversion_strategy="fixed",
        roth_conversion_annual=0.0,
    )
    body_zero_fixed = _get_plan_coach(client, as_of="2026-12-28")
    assert "roth_conversion_window" in _by_key(body_zero_fixed["active"])

    # Enabling fill_bracket moves roth_conversion_window to passing (has_data: True)
    _save_retirement_plan(
        client,
        people=[{"name": "Alex", "birth_year": 1966, "retirement_age": 62}],
        roth_conversion_strategy="fill_bracket",
        roth_conversion_bracket_pct=22.0,
    )
    body_fill = _get_plan_coach(client, as_of="2026-12-28")
    assert "roth_conversion_window" not in _by_key(body_fill["active"])
    assert _by_key(body_fill["passing"])["roth_conversion_window"]["has_data"] is True

    # Enabling fixed > $0 also passes
    _save_retirement_plan(
        client,
        people=[{"name": "Alex", "birth_year": 1966, "retirement_age": 62}],
        roth_conversion_strategy="fixed",
        roth_conversion_annual=25000.0,
    )
    body_fixed = _get_plan_coach(client, as_of="2026-12-28")
    assert "roth_conversion_window" not in _by_key(body_fixed["active"])
    assert _by_key(body_fixed["passing"])["roth_conversion_window"]["has_data"] is True

    # Window < 2 years (retirement_age 73 -> window_start 74, RMD 75 -> 1 year) -> passing
    _save_retirement_plan(
        client,
        people=[{"name": "Alex", "birth_year": 1966, "retirement_age": 73}],
        roth_conversion_strategy="none",
    )
    body_short = _get_plan_coach(client, as_of="2026-12-28")
    assert "roth_conversion_window" not in _by_key(body_short["active"])
    assert _by_key(body_short["passing"])["roth_conversion_window"]["has_data"] is True

    # Balance < $100,000 ($95,000 in 2026-12) -> passing
    _add_snapshot(client, account_id=pretax_acct, month="2026-12", balance=95000.0)
    _save_retirement_plan(
        client,
        people=[{"name": "Alex", "birth_year": 1966, "retirement_age": 62}],
        roth_conversion_strategy="none",
    )
    body_small = _get_plan_coach(client, as_of="2026-12-28")
    assert "roth_conversion_window" not in _by_key(body_small["active"])
    assert _by_key(body_small["passing"])["roth_conversion_window"]["has_data"] is True


# ---------------------------------------------------------------------------
# Criterion 5: Asset location / tax-efficiency by bucket (asset_location)
# ---------------------------------------------------------------------------


def test_ac05_asset_location_trigger_dedup_fx_and_exclusions(
    client: TestClient,
) -> None:
    _set_fx_rate(client, "CAD", 0.80)

    taxable_usd = _create_account(
        client,
        name="Joint Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        currency="USD",
    )
    taxable_cad = _create_account(
        client,
        name="CAD Brokerage",
        acct_type="investment",
        currency="CAD",
    )
    ret_acct = _create_account(
        client,
        name="Traditional IRA",
        acct_type="retirement",
        tax_treatment="pretax",
        currency="USD",
    )

    # Older snapshot on taxable_usd ($90,000 BND) MUST be ignored once 2026-12-01 is imported
    _import_holdings(
        client,
        account_id=taxable_usd,
        as_of_date="2026-06-01",
        rows=[("BND", "Vanguard Total Bond Market ETF", 900.0, 100.0, 90000.0)],
    )
    # Latest on taxable_usd: $6,000 BND (tax-inefficient) + $24,000 VTI (tax-efficient) = $30,000
    _import_holdings(
        client,
        account_id=taxable_usd,
        as_of_date="2026-12-01",
        rows=[
            ("BND", "Vanguard Total Bond Market ETF", 60.0, 100.0, 6000.0),
            ("VTI", "Vanguard Total Stock Market ETF", 120.0, 200.0, 24000.0),
        ],
    )
    # Latest on taxable_cad: 12,500 CAD * 0.80 = $10,000 USD VNQ (largest tax-inefficient account!)
    _import_holdings(
        client,
        account_id=taxable_cad,
        as_of_date="2026-12-01",
        rows=[("VNQ", "Vanguard Real Estate ETF", 125.0, 100.0, 12500.0)],
    )
    # Tax-advantaged account holds $50,000 VOO (swap candidate!)
    _import_holdings(
        client,
        account_id=ret_acct,
        as_of_date="2026-12-01",
        rows=[("VOO", "Vanguard S&P 500 ETF", 100.0, 500.0, 50000.0)],
    )

    resp = client.get("/api/plan-coach", params={"as_of": "2026-12-28"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    alert = _by_key(body["active"])["asset_location"]

    # Total tax-inefficient in taxable = $6,000 + $10,000 = $16,000 / $40,000 = 40.0%
    assert alert["severity"] == "opportunity"
    assert alert["domain"] == "investments" or alert["domain"] == "retirement_tax"
    assert alert["impact_usd"] == pytest.approx(16000.0)
    assert alert["jump"]["tab"] == "investments"
    assert alert["jump"]["account_id"] == taxable_cad
    for token in ("$16,000", "40", "BND", "VNQ", "$50,000", "VOO"):
        assert token in alert["explanation"]


def test_ac05_asset_location_munis_index_and_zero_tax_adv_do_not_trigger(
    client: TestClient,
) -> None:
    taxable = _create_account(
        client,
        name="Taxable Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
    )
    # Zero tax-advantaged space even with $20,000 BND in taxable -> must NOT trigger
    _import_holdings(
        client,
        account_id=taxable,
        as_of_date="2026-12-01",
        rows=[("BND", "Vanguard Total Bond Market ETF", 200.0, 100.0, 20000.0)],
    )
    body_no_space = _get_plan_coach(client, as_of="2026-12-28")
    assert "asset_location" not in _by_key(body_no_space["active"])
    assert _by_key(body_no_space["passing"])["asset_location"]["has_data"] is True

    # Add retirement account holding tax-inefficient BND + replace taxable with munis & broad index
    ret = _create_account(
        client,
        name="Roth IRA",
        acct_type="retirement",
        tax_treatment="roth",
    )
    _import_holdings(
        client,
        account_id=ret,
        as_of_date="2026-12-01",
        rows=[
            ("BND", "Vanguard Total Bond Market ETF", 300.0, 100.0, 30000.0),
            ("JEPI", "JPMorgan Equity Premium Income ETF", 200.0, 50.0, 10000.0),
        ],
    )
    _import_holdings(
        client,
        account_id=taxable,
        as_of_date="2026-12-15",
        rows=[
            ("MUB", "iShares National Muni Bond ETF", 200.0, 100.0, 20000.0),
            ("NYMUNI", "Tax-Exempt Municipal Bond Fund", 150.0, 100.0, 15000.0),
            ("VOO", "Vanguard S&P 500 ETF", 50.0, 500.0, 25000.0),
            ("VTI", "Vanguard Total Stock Market ETF", 50.0, 200.0, 10000.0),
            ("SPY", "SPDR S&P 500 ETF Trust", 20.0, 500.0, 10000.0),
        ],
    )
    body_clean = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert "asset_location" not in _by_key(body_clean["active"])
    assert _by_key(body_clean["passing"])["asset_location"]["has_data"] is True


# ---------------------------------------------------------------------------
# Criterion 6: Single-stock concentration (> 15.0%)
# ---------------------------------------------------------------------------


def test_ac06_single_stock_concentration_aggregation_boundary_and_etf_exclusion(
    client: TestClient,
) -> None:
    _set_fx_rate(client, "EUR", 1.25)

    inv_usd = _create_account(client, name="Brokerage", acct_type="investment", currency="USD")
    plan_529_eur = _create_account(client, name="College 529", acct_type="529", currency="EUR")
    ret_snapshot_only = _create_account(
        client,
        name="Employer 401(k)",
        acct_type="retirement",
        tax_treatment="pretax",
        currency="USD",
    )

    # Brokerage: AAPL $8,000 + MSFT $15,000 + VTI $27,000 = $50,000
    _import_holdings(
        client,
        account_id=inv_usd,
        as_of_date="2026-12-01",
        rows=[
            ("AAPL", "Apple Inc.", 40.0, 200.0, 8000.0),
            ("MSFT", "Microsoft Corp.", 30.0, 500.0, 15000.0),
            ("VTI", "Vanguard Total Stock Market ETF", 135.0, 200.0, 27000.0),
        ],
    )
    # 529 in EUR: AAPL 10,000 EUR ($12,500 USD) + VXUS 6,000 EUR ($7,500 USD) = $20,000 USD
    _import_holdings(
        client,
        account_id=plan_529_eur,
        as_of_date="2026-12-01",
        rows=[
            ("AAPL", "Apple Inc.", 50.0, 200.0, 10000.0),
            ("VXUS", "Vanguard Total International Stock ETF", 100.0, 60.0, 6000.0),
        ],
    )
    # Snapshot-only 401(k): $30,000 USD -> total invested portfolio = $100,000 USD
    _add_snapshot(client, account_id=ret_snapshot_only, month="2026-12", balance=30000.0)

    resp = client.get("/api/plan-coach", params={"as_of": "2026-12-28"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    active_by_key = _by_key(body["active"])

    # AAPL = $20,500 / $100,000 = 20.5% (> 15.0%) -> triggers; largest share in plan_529_eur ($12,500)
    aapl = active_by_key["single_stock_concentration:aapl"]
    assert aapl["severity"] == "action"
    assert aapl["domain"] == "investments"
    assert aapl["impact_usd"] == pytest.approx(5500.0)
    assert aapl["jump"]["tab"] == "investments"
    assert aapl["jump"]["account_id"] == plan_529_eur
    for token in ("AAPL", "$20,500", "$100,000", "20.5%"):
        assert token in aapl["explanation"]

    # MSFT at exact 15.0% ($15,000 / $100,000) and VTI at 27.0% must NOT trigger
    assert "single_stock_concentration:msft" not in active_by_key
    assert "single_stock_concentration:vti" not in active_by_key


def test_ac06_etfs_at_100_pct_pass_with_has_data_true(client: TestClient) -> None:
    inv = _create_account(client, name="All-ETF Portfolio", acct_type="investment", currency="USD")
    # 100% VOO first
    _import_holdings(
        client,
        account_id=inv,
        as_of_date="2026-12-01",
        rows=[("VOO", "Vanguard S&P 500 ETF", 200.0, 500.0, 100000.0)],
    )
    body_voo = _get_plan_coach(client, as_of="2026-12-28")
    assert _by_type(body_voo["active"], "single_stock_concentration") == []
    assert _by_key(body_voo["passing"])["single_stock_concentration"]["has_data"] is True

    # Mix of broad ETFs/funds + description-matched funds + 15.0% single stock -> still passing
    _import_holdings(
        client,
        account_id=inv,
        as_of_date="2026-12-15",
        rows=[
            ("VTI", "Vanguard Total Stock Market ETF", 100.0, 200.0, 20000.0),
            ("SPY", "SPDR S&P 500 ETF", 20.0, 500.0, 10000.0),
            ("BND", "Vanguard Total Bond Market ETF", 150.0, 100.0, 15000.0),
            ("SCHD", "Schwab US Dividend Equity ETF", 100.0, 100.0, 10000.0),
            ("VNQ", "Vanguard Real Estate ETF", 100.0, 100.0, 10000.0),
            ("TR2055", "Target Retirement 2055 Index Fund", 200.0, 100.0, 20000.0),
            ("NVDA", "NVIDIA Corporation", 150.0, 100.0, 15000.0),
        ],
    )
    body_mix = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert _by_type(body_mix["active"], "single_stock_concentration") == []
    assert _by_key(body_mix["passing"])["single_stock_concentration"]["has_data"] is True


# ---------------------------------------------------------------------------
# Criterion 7: Excess idle cash / cash drag (cash_drag)
# ---------------------------------------------------------------------------


def test_ac07_cash_drag_baseline_tiers_no_baseline_and_passing(
    client: TestClient,
) -> None:
    # 1. Without spending baseline (target_6m is None):
    # Checking $20,000 + Brokerage ($10,000 VMFXX + $90,000 VTI = $100,000 invested)
    # total_cash_usd = $30,000 >= $25,000; liquid_plus_invested = $120,000 (no double count);
    # cash_share_pct = 25.0% > 20.0% -> triggers with severity "info".
    checking = _create_account(client, name="Main Checking", acct_type="checking", currency="USD")
    brokerage = _create_account(
        client,
        name="Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        currency="USD",
    )
    _add_snapshot(client, account_id=checking, month="2026-12", balance=20000.0)
    _import_holdings(
        client,
        account_id=brokerage,
        as_of_date="2026-12-01",
        rows=[
            ("VMFXX", "Vanguard Federal Money Market Fund", 10000.0, 1.0, 10000.0),
            ("VTI", "Vanguard Total Stock Market ETF", 450.0, 200.0, 90000.0),
        ],
    )

    body_no_base = _get_plan_coach(client, as_of="2026-12-28")
    cd_no_base = _by_key(body_no_base["active"])["cash_drag"]
    assert cd_no_base["severity"] == "info"
    assert cd_no_base["domain"] == "investments"
    assert cd_no_base["jump"]["tab"] == "investments"

    # Without baseline, if cash_share_pct <= 20.0% ($30,000 / $200,000 = 15.0%), does NOT trigger
    _import_holdings(
        client,
        account_id=brokerage,
        as_of_date="2026-12-05",
        rows=[
            ("VMFXX", "Vanguard Federal Money Market Fund", 10000.0, 1.0, 10000.0),
            ("VTI", "Vanguard Total Stock Market ETF", 850.0, 200.0, 170000.0),
        ],
    )
    body_no_base_pass = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert "cash_drag" not in _by_key(body_no_base_pass["active"])
    assert "cash_drag" in _by_key(body_no_base_pass["passing"])

    # 2. With spending baseline ($2,000/mo -> target_6m = $12,000), FX, and exclusions:
    # Exclude `checking` ($20,000), add GBP savings 16,000 GBP * 1.25 = $20,000 USD,
    # Brokerage: $7,000 SPAXX + $173,000 VTI = $180,000 invested.
    # total_cash = $27,000, excess = $15,000 (10k..25k), share = 27k / 200k = 13.5% (< 20%) -> "info"
    _set_fx_rate(client, "GBP", 1.25)
    gbp_savings = _create_account(client, name="UK Savings", acct_type="savings", currency="GBP")
    _add_snapshot(client, account_id=gbp_savings, month="2026-12", balance=16000.0)
    r_settings = client.patch(
        "/api/networth/trackers/settings",
        json={
            "monthly_spending_override": 2000.0,
            "excluded_account_ids": [checking],
            "include_credit_cards": False,
        },
    )
    assert r_settings.status_code == 200, r_settings.text

    _import_holdings(
        client,
        account_id=brokerage,
        as_of_date="2026-12-10",
        rows=[
            ("SPAXX", "Fidelity Government Money Market", 7000.0, 1.0, 7000.0),
            ("VTI", "Vanguard Total Stock Market ETF", 865.0, 200.0, 173000.0),
        ],
    )

    body_info = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    cd_info = _by_key(body_info["active"])["cash_drag"]
    assert cd_info["severity"] == "info"
    assert cd_info["impact_usd"] == pytest.approx(15000.0)
    assert cd_info["jump"]["tab"] == "investments"
    for token in ("$27,000", "13.5%", "$12,000", "$15,000"):
        assert token in cd_info["explanation"]

    # 3. Opportunity tier: excess >= $25,000 (28,000 GBP = $35,000 bank + $7,000 SPAXX = $42,000;
    # excess = $30,000 >= $25,000) -> severity "opportunity"
    _add_snapshot(client, account_id=gbp_savings, month="2026-12", balance=28000.0)
    body_opp = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    cd_opp = _by_key(body_opp["active"])["cash_drag"]
    assert cd_opp["severity"] == "opportunity"
    assert cd_opp["impact_usd"] == pytest.approx(30000.0)

    # 4. Passing when cash_share_pct <= 10.0% ($18,000 bank + $7,000 SPAXX = $25,000 cash,
    # excess = $13,000 >= $10,000, but $225,000 VTI -> $250,000 total -> 10.0% share)
    _add_snapshot(client, account_id=gbp_savings, month="2026-12", balance=14400.0)
    _import_holdings(
        client,
        account_id=brokerage,
        as_of_date="2026-12-15",
        rows=[
            ("SPAXX", "Fidelity Government Money Market", 7000.0, 1.0, 7000.0),
            ("VTI", "Vanguard Total Stock Market ETF", 1125.0, 200.0, 225000.0),
        ],
    )
    body_share_pass = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert "cash_drag" not in _by_key(body_share_pass["active"])
    assert _by_key(body_share_pass["passing"])["cash_drag"]["has_data"] is True

    # Passing when excess < $10,000 ($12,000 bank + $7,000 SPAXX = $19,000 -> $7,000 excess)
    _add_snapshot(client, account_id=gbp_savings, month="2026-12", balance=9600.0)
    body_excess_pass = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert "cash_drag" not in _by_key(body_excess_pass["active"])
    assert _by_key(body_excess_pass["passing"])["cash_drag"]["has_data"] is True


# ---------------------------------------------------------------------------
# Criterion 8: Consecutive over-budget streak >= 3 months (budget_overrun)
# ---------------------------------------------------------------------------


def _slug(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", raw.lower()).strip("-")


def test_ac08_budget_overrun_streak_and_edge_cases(client: TestClient) -> None:
    checking = _create_account(
        client, name="Household Checking", acct_type="checking", currency="USD"
    )
    r_cats = client.get("/api/categories")
    assert r_cats.status_code == 200, r_cats.text
    expense_cats = [
        c
        for c in r_cats.json()
        if not c.get("is_income")
        and c["name"].lower() not in ("transfer", "transfers", "uncategorized")
    ]
    assert len(expense_cats) >= 5
    cat_trigger, cat_two_mo, cat_tie, cat_gap, cat_broken = expense_cats[:5]

    def set_budget(cat_id: int, month: str, amount: float) -> None:
        r = client.post(
            "/api/budgets",
            json={"category_id": cat_id, "month": month, "amount": amount},
        )
        assert r.status_code in (200, 201), r.text

    for month, spent in (("2026-09", 600.0), ("2026-10", 700.0), ("2026-11", 650.0)):
        set_budget(cat_trigger["id"], month, 500.0)
        _add_transaction(
            client,
            account_id=checking,
            tx_date=f"{month}-15",
            description=f"{cat_trigger['name']} purchase",
            amount=-spent,
            category=cat_trigger["name"],
        )

    # Only 2 complete months over (2026-10, 2026-11) + huge spend in current month 2026-12
    for month, spent in (("2026-10", 500.0), ("2026-11", 500.0), ("2026-12", 2500.0)):
        set_budget(cat_two_mo["id"], month, 300.0)
        _add_transaction(
            client,
            account_id=checking,
            tx_date=f"{month}-10",
            description=f"{cat_two_mo['name']} spend",
            amount=-spent,
            category=cat_two_mo["name"],
        )

    # Exact tie in middle month (spent == budget == $400) breaks 3-month streak
    for month, spent in (("2026-09", 500.0), ("2026-10", 400.0), ("2026-11", 500.0)):
        set_budget(cat_tie["id"], month, 400.0)
        _add_transaction(
            client,
            account_id=checking,
            tx_date=f"{month}-12",
            description=f"{cat_tie['name']} spend",
            amount=-spent,
            category=cat_tie["name"],
        )

    # Missing budget row in 2026-10
    for month in ("2026-08", "2026-09", "2026-11"):
        set_budget(cat_gap["id"], month, 300.0)
    for month in ("2026-08", "2026-09", "2026-10", "2026-11"):
        _add_transaction(
            client,
            account_id=checking,
            tx_date=f"{month}-14",
            description=f"{cat_gap['name']} spend",
            amount=-450.0,
            category=cat_gap["name"],
        )

    # 3 months over (08, 09, 10), then under budget in anchor_month 2026-11
    for month, spent in (
        ("2026-08", 500.0),
        ("2026-09", 500.0),
        ("2026-10", 500.0),
        ("2026-11", 250.0),
    ):
        set_budget(cat_broken["id"], month, 400.0)
        _add_transaction(
            client,
            account_id=checking,
            tx_date=f"{month}-18",
            description=f"{cat_broken['name']} spend",
            amount=-spent,
            category=cat_broken["name"],
        )

    resp = client.get("/api/plan-coach", params={"as_of": "2026-12-28"})
    assert resp.status_code == 200, resp.text
    body = resp.json()

    overrun_alerts = _by_type(body["active"], "budget_overrun")
    assert len(overrun_alerts) == 1
    alert = overrun_alerts[0]

    expected_key = f"budget_overrun:{_slug(cat_trigger['name'])}"
    assert alert["rule_key"] == expected_key
    assert alert["severity"] == "action"
    assert alert["domain"] == "cash_flow"
    assert alert["impact_usd"] == pytest.approx(450.0)
    assert alert["jump"]["tab"] == "budget"
    assert alert["jump"]["month"] == "2026-11"
    assert alert["metrics"]["start_month"] == "2026-09"
    assert alert["metrics"]["end_month"] == "2026-11"
    for token in (
        cat_trigger["name"],
        "3",
        "$650",
        "$500",
        "$450",
        "30",
    ):
        assert token in alert["explanation"]
    assert any(m in alert["explanation"] for m in ("2026-09", "Sep"))
    assert any(m in alert["explanation"] for m in ("2026-11", "Nov"))

    # Raise 2026-11 budget to $700 -> zero streaks -> budget_overrun in passing (has_data: True)
    set_budget(cat_trigger["id"], "2026-11", 700.0)
    body_pass = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert _by_type(body_pass["active"], "budget_overrun") == []
    assert _by_key(body_pass["passing"])["budget_overrun"]["has_data"] is True


# ---------------------------------------------------------------------------
# Criterion 9: Emergency fund below 3 months of spending (emergency_fund_low)
# ---------------------------------------------------------------------------


def test_ac09_emergency_fund_low_auto_and_override_with_fx_and_exclusions(
    client: TestClient,
) -> None:
    _set_fx_rate(client, "CAD", 0.75)

    checking_usd = _create_account(
        client, name="Everyday Checking", acct_type="checking", currency="USD"
    )
    savings_cad = _create_account(
        client, name="CAD Emergency Savings", acct_type="savings", currency="CAD"
    )
    excluded_savings = _create_account(
        client, name="Tax Escrow Savings", acct_type="savings", currency="USD"
    )

    _add_snapshot(client, account_id=excluded_savings, month="2026-12", balance=50000.0)
    r_settings = client.patch(
        "/api/networth/trackers/settings",
        json={
            "monthly_spending_override": None,
            "excluded_account_ids": [excluded_savings],
            "include_credit_cards": False,
        },
    )
    assert r_settings.status_code == 200, r_settings.text

    r_cats = client.get("/api/categories")
    expense_cat = next(
        c["name"]
        for c in r_cats.json()
        if not c.get("is_income")
        and c["name"].lower() not in ("transfer", "transfers", "uncategorized")
    )
    for month in ("2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"):
        _add_transaction(
            client,
            account_id=checking_usd,
            tx_date=f"{month}-15",
            description="Monthly living expenses",
            amount=-4000.0,
            category=expense_cat,
        )

    _add_snapshot(client, account_id=checking_usd, month="2026-12", balance=3000.0)
    _add_snapshot(client, account_id=savings_cad, month="2026-12", balance=4000.0)

    resp = client.get("/api/plan-coach", params={"as_of": "2026-12-28"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    ef_alert = _by_key(body["active"])["emergency_fund_low"]
    assert ef_alert["severity"] == "action"
    assert ef_alert["domain"] == "cash_flow"
    assert ef_alert["impact_usd"] == pytest.approx(6000.0)
    assert ef_alert["jump"]["tab"] == "networth"
    assert ef_alert["jump"]["section_id"] == "nw-emergency-fund-card"
    for token in ("$6,000", "1.5", "$4,000", "$12,000"):
        assert token in ef_alert["explanation"]

    # Near-boundary 2.96 months ($11,840 < $12,000) must still trigger
    _add_snapshot(client, account_id=checking_usd, month="2026-12", balance=5000.0)
    _add_snapshot(client, account_id=savings_cad, month="2026-12", balance=9120.0)
    body_near = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert "emergency_fund_low" in _by_key(body_near["active"])
    assert _by_key(body_near["active"])["emergency_fund_low"]["impact_usd"] == pytest.approx(160.0)

    # Manual override ($3,000/mo -> target_3m = $9,000) with $10,500 cash (3.5 months) -> passing
    _add_snapshot(client, account_id=checking_usd, month="2026-12", balance=4500.0)
    _add_snapshot(client, account_id=savings_cad, month="2026-12", balance=8000.0)
    client.patch(
        "/api/networth/trackers/settings",
        json={
            "monthly_spending_override": 3000.0,
            "excluded_account_ids": [excluded_savings],
            "include_credit_cards": False,
        },
    )
    body_pass = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert "emergency_fund_low" not in _by_key(body_pass["active"])
    ef_pass = _by_key(body_pass["passing"])["emergency_fund_low"]
    assert ef_pass["has_data"] is True
    for token in ("3.5", "$9,000"):
        assert token in ef_pass["explanation"]


# ---------------------------------------------------------------------------
# Criterion 10: High-APR debt > 7.0% (high_apr_debt)
# ---------------------------------------------------------------------------


def test_ac10_high_apr_debt_triggers_boundaries_and_passing(
    client: TestClient,
) -> None:
    _set_fx_rate(client, "CAD", 0.80)

    unconfigured_loan = _create_account(
        client, name="Unconfigured Auto Loan", acct_type="loan", currency="USD"
    )
    _add_snapshot(client, account_id=unconfigured_loan, month="2026-12", balance=10000.0)
    body_no_apr = _get_plan_coach(client, as_of="2026-12-28")
    assert _by_type(body_no_apr["active"], "high_apr_debt") == []
    assert _by_key(body_no_apr["passing"])["high_apr_debt"]["has_data"] is False

    r_apr7 = client.put(
        f"/api/networth/trackers/debts/{unconfigured_loan}",
        json={"apr_pct": 7.0, "monthly_payment": 250.0},
    )
    assert r_apr7.status_code == 200, r_apr7.text
    body_apr7 = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert _by_type(body_apr7["active"], "high_apr_debt") == []
    assert _by_key(body_apr7["passing"])["high_apr_debt"]["has_data"] is True

    neg_cc = _create_account(client, name="Rewards Visa", acct_type="credit", currency="USD")
    _add_snapshot(client, account_id=neg_cc, month="2026-12", balance=-8000.0)
    client.put(
        f"/api/networth/trackers/debts/{neg_cc}",
        json={"apr_pct": 22.5, "monthly_payment": 300.0},
    )

    cad_loan = _create_account(client, name="CAD Personal Line", acct_type="loan", currency="CAD")
    _add_snapshot(client, account_id=cad_loan, month="2026-12", balance=15000.0)
    client.put(
        f"/api/networth/trackers/debts/{cad_loan}",
        json={"apr_pct": 8.5, "monthly_payment": 400.0},
    )

    paid_off_cc = _create_account(client, name="Paid Off Amex", acct_type="credit", currency="USD")
    _add_snapshot(client, account_id=paid_off_cc, month="2026-11", balance=-4000.0)
    _add_snapshot(client, account_id=paid_off_cc, month="2026-12", balance=0.0)
    client.put(
        f"/api/networth/trackers/debts/{paid_off_cc}",
        json={"apr_pct": 24.9, "monthly_payment": 0.0},
    )

    no_apr_cc = _create_account(
        client, name="Monthly Transactor Card", acct_type="credit", currency="USD"
    )
    _add_snapshot(client, account_id=no_apr_cc, month="2026-12", balance=1500.0)

    body_active = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    debt_alerts = _by_key(_by_type(body_active["active"], "high_apr_debt"))
    assert set(debt_alerts.keys()) == {
        f"high_apr_debt:{neg_cc}",
        f"high_apr_debt:{cad_loan}",
    }

    visa_alert = debt_alerts[f"high_apr_debt:{neg_cc}"]
    assert visa_alert["severity"] == "action"
    assert visa_alert["domain"] == "debt"
    assert visa_alert["impact_usd"] == pytest.approx(1800.0)
    assert visa_alert["jump"]["tab"] == "networth"
    assert visa_alert["jump"]["section_id"] == "nw-debt-paydown-card"
    assert visa_alert["jump"]["account_id"] == neg_cc
    for token in ("Rewards Visa", "$8,000", "22.5%", "$1,800"):
        assert token in visa_alert["explanation"]

    cad_alert = debt_alerts[f"high_apr_debt:{cad_loan}"]
    assert cad_alert["impact_usd"] == pytest.approx(1020.0)
    assert cad_alert["jump"]["account_id"] == cad_loan
    for token in ("CAD Personal Line", "$12,000", "8.5%", "$1,020"):
        assert token in cad_alert["explanation"]


def test_ac10_zero_active_debt_passes_with_has_data_true(client: TestClient) -> None:
    card = _create_account(client, name="Zero Card", acct_type="credit", currency="USD")
    _add_snapshot(client, account_id=card, month="2026-12", balance=0.0)
    body = _get_plan_coach(client, as_of="2026-12-28")
    assert _by_type(body["active"], "high_apr_debt") == []
    assert _by_key(body["passing"])["high_apr_debt"]["has_data"] is True


# ---------------------------------------------------------------------------
# Criterion 11: Dismiss, 90-day snooze, read-only expiry, and restore
# ---------------------------------------------------------------------------


def test_ac11_dismiss_snooze_readonly_expiry_and_restore(client: TestClient) -> None:
    cc = _create_account(client, name="High APR Card", acct_type="credit", currency="USD")
    _add_snapshot(client, account_id=cc, month="2026-12", balance=10000.0)
    client.put(
        f"/api/networth/trackers/debts/{cc}",
        json={"apr_pct": 20.0, "monthly_payment": 300.0},
    )
    rule_key = f"high_apr_debt:{cc}"

    init_body = _get_plan_coach(client, as_of="2026-12-28")
    assert rule_key in _by_key(init_body["active"])

    # 1. Dismiss
    r_dismiss = client.put(
        f"/api/plan-coach/rules/{rule_key}",
        json={"action": "dismiss"},
    )
    assert r_dismiss.status_code == 200, r_dismiss.text
    dismiss_state = r_dismiss.json()
    assert dismiss_state["rule_key"] == rule_key
    assert dismiss_state["status"] == "dismissed"
    assert dismiss_state["snoozed_until"] is None

    after_dismiss = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert rule_key not in _by_key(after_dismiss["active"])
    dismissed_item = _by_key(after_dismiss["dismissed"])[rule_key]
    assert dismissed_item["state"] == "dismissed"
    assert dismissed_item["snoozed_until"] is None
    assert after_dismiss["summary"]["dismissed_count"] == 1
    assert after_dismiss["summary"]["snoozed_count"] == 0

    # 2. Snooze 90 days from 2026-12-28 -> snoozed_until == 2027-03-28
    r_snooze = client.put(
        f"/api/plan-coach/rules/{rule_key}",
        json={"action": "snooze", "as_of": "2026-12-28"},
    )
    assert r_snooze.status_code == 200, r_snooze.text
    snooze_state = r_snooze.json()
    assert snooze_state["status"] == "snoozed"
    assert snooze_state["snoozed_until"] == "2027-03-28"

    # On 2027-03-27 (day 89): still snoozed inside `dismissed`
    day_89 = client.get("/api/plan-coach", params={"as_of": "2027-03-27"}).json()
    assert rule_key not in _by_key(day_89["active"])
    snoozed_item = _by_key(day_89["dismissed"])[rule_key]
    assert snoozed_item["state"] == "snoozed"
    assert snoozed_item["snoozed_until"] == "2027-03-28"
    assert day_89["summary"]["snoozed_count"] == 1
    assert day_89["summary"]["dismissed_count"] == 0

    # On 2027-03-28 (day 90): snooze expired -> back in `active`, NOT deleted on GET!
    day_90 = client.get("/api/plan-coach", params={"as_of": "2027-03-28"}).json()
    assert rule_key in _by_key(day_90["active"])
    assert _by_key(day_90["active"])[rule_key]["state"] == "active"
    assert rule_key not in _by_key(day_90["dismissed"])

    # Re-querying 2027-03-27 proves GET on 2027-03-28 did NOT delete/mutate the DB row
    day_89_again = client.get("/api/plan-coach", params={"as_of": "2027-03-27"}).json()
    assert rule_key not in _by_key(day_89_again["active"])
    assert _by_key(day_89_again["dismissed"])[rule_key]["state"] == "snoozed"
    assert _by_key(day_89_again["dismissed"])[rule_key]["snoozed_until"] == "2027-03-28"

    # 3. DELETE restores alert immediately to `active`
    r_del = client.delete(f"/api/plan-coach/rules/{rule_key}")
    assert r_del.status_code == 200, r_del.text
    restored = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    assert rule_key in _by_key(restored["active"])
    assert rule_key not in _by_key(restored["dismissed"])


# ---------------------------------------------------------------------------
# Criterion 12: Deterministic multi-severity sorting and summary counts
# ---------------------------------------------------------------------------


def test_ac12_deterministic_sorting_and_summary_counts(client: TestClient) -> None:
    checking = _create_account(client, name="Checking", acct_type="checking", currency="USD")
    _add_snapshot(client, account_id=checking, month="2026-12", balance=27000.0)
    client.patch(
        "/api/networth/trackers/settings",
        json={
            "monthly_spending_override": 2000.0,
            "excluded_account_ids": [],
            "include_credit_cards": False,
        },
    )

    brokerage = _create_account(
        client,
        name="Taxable Brokerage",
        acct_type="investment",
        tax_treatment="taxable",
        currency="USD",
    )
    ret_acct = _create_account(
        client,
        name="Alex 401(k)",
        acct_type="retirement",
        owner="Alex",
        tax_treatment="pretax",
        currency="USD",
    )
    _import_holdings(
        client,
        account_id=brokerage,
        as_of_date="2026-12-01",
        rows=[
            ("NVDA", "NVIDIA Corp", 425.0, 100.0, 42500.0),
            ("BND", "Vanguard Total Bond Market ETF", 60.0, 100.0, 6000.0),
            ("VTI", "Vanguard Total Stock Market ETF", 257.5, 200.0, 51500.0),
        ],
    )
    _import_holdings(
        client,
        account_id=ret_acct,
        as_of_date="2026-12-01",
        rows=[("VOO", "Vanguard S&P 500 ETF", 100.0, 500.0, 50000.0)],
    )

    loan_a = _create_account(client, name="Loan A", acct_type="loan", currency="USD")
    loan_b = _create_account(client, name="Loan B", acct_type="loan", currency="USD")
    for loan_id in (loan_a, loan_b):
        _add_snapshot(client, account_id=loan_id, month="2026-12", balance=10000.0)
        client.put(
            f"/api/networth/trackers/debts/{loan_id}",
            json={"apr_pct": 10.0, "monthly_payment": 200.0},
        )

    _save_retirement_plan(
        client,
        people=[
            {
                "name": "Alex",
                "birth_year": 1986,
                "retirement_age": 65,
                "contrib_pretax_monthly": 1000.0,
            },
            {
                "name": "Blair",
                "birth_year": 1988,
                "retirement_age": 65,
                "contrib_pretax_monthly": 1000.0,
            },
        ],
        roth_conversion_strategy="fill_bracket",
    )

    resp = client.get("/api/plan-coach", params={"as_of": "2026-12-28"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    active = body["active"]

    severities_present = {item["severity"] for item in active}
    assert severities_present == {"action", "opportunity", "info"}

    sev_rank = {"action": 0, "opportunity": 1, "info": 2}
    expected_keys = [
        item["rule_key"]
        for item in sorted(
            active,
            key=lambda x: (
                sev_rank[x["severity"]],
                -(x["impact_usd"] or 0.0),
                x["rule_key"],
            ),
        )
    ]
    assert [item["rule_key"] for item in active] == expected_keys

    low_id, high_id = sorted((loan_a, loan_b))
    active_keys = [item["rule_key"] for item in active]
    assert active_keys[0] == "single_stock_concentration:nvda"
    assert active_keys.index(f"high_apr_debt:{low_id}") < active_keys.index(
        f"high_apr_debt:{high_id}"
    )
    assert active_keys.index("retirement_contrib_room:alex") < active_keys.index(
        "retirement_contrib_room:blair"
    )
    assert active_keys[-1] == "cash_drag"

    client.put(
        f"/api/plan-coach/rules/high_apr_debt:{low_id}",
        json={"action": "dismiss"},
    )
    client.put(
        "/api/plan-coach/rules/asset_location",
        json={"action": "snooze", "as_of": "2026-12-28"},
    )
    body2 = client.get("/api/plan-coach", params={"as_of": "2026-12-28"}).json()
    active2 = body2["active"]
    dismissed2 = body2["dismissed"]
    passing2 = body2["passing"]
    summary2 = body2["summary"]

    assert summary2 == {
        "active_count": len(active2),
        "action_count": sum(1 for x in active2 if x["severity"] == "action"),
        "opportunity_count": sum(1 for x in active2 if x["severity"] == "opportunity"),
        "info_count": sum(1 for x in active2 if x["severity"] == "info"),
        "dismissed_count": sum(1 for x in dismissed2 if x["state"] == "dismissed"),
        "snoozed_count": sum(1 for x in dismissed2 if x["state"] == "snoozed"),
        "passing_count": len(passing2),
    }
    assert summary2["dismissed_count"] == 1
    assert summary2["snoozed_count"] == 1
    assert summary2["passing_count"] >= 2


# ---------------------------------------------------------------------------
# Criterion 13: Frontend HTML, CSS, and JS contract (verified via GET /)
# ---------------------------------------------------------------------------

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


class _DOMNode:
    def __init__(self, tag: str, attrs: dict[str, str], order: int) -> None:
        self.tag = tag
        self.attrs = attrs
        self.order = order
        self.children: list[_DOMNode] = []
        self.text_parts: list[str] = []

    @property
    def classes(self) -> set[str]:
        raw = self.attrs.get("class", "")
        return {c for c in raw.split() if c}

    @property
    def text(self) -> str:
        return "".join(self.text_parts)

    def iter_descendants(self) -> list[_DOMNode]:
        out: list[_DOMNode] = []
        for child in self.children:
            out.append(child)
            out.extend(child.iter_descendants())
        return out

    def find_by_id(self, elem_id: str) -> _DOMNode | None:
        for node in self.iter_descendants():
            if node.attrs.get("id") == elem_id:
                return node
        return None


class _MiniDOMParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DOMNode("document", {}, 0)
        self._stack: list[_DOMNode] = [self.root]
        self._counter = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._counter += 1
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        node = _DOMNode(tag.lower(), attr_map, self._counter)
        self._stack[-1].children.append(node)
        if tag.lower() not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._counter += 1
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        node = _DOMNode(tag.lower(), attr_map, self._counter)
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1].text_parts.append(data)


def test_ac13_frontend_html_css_and_js_contract(client: TestClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    parser = _MiniDOMParser()
    parser.feed(html)
    doc = parser.root
    all_nodes = doc.iter_descendants()

    # Existing layout invariants that Plan Coach must preserve (#8 & #21)
    tab_home = doc.find_by_id("tab-home")
    assert tab_home is not None, "#tab-home missing"
    home_checkin = tab_home.find_by_id("home-checkin")
    home_grid = tab_home.find_by_id("home-grid")
    home_error = tab_home.find_by_id("home-error")
    assert home_checkin is not None, "#home-checkin missing inside #tab-home"
    assert home_grid is not None, "#home-grid missing inside #tab-home"
    assert home_error is not None, "#home-error missing inside #tab-home"
    assert len(home_grid.children) == 5, "#home-grid must preserve its 5 KPI cards"

    desktop_navs = [n for n in all_nodes if n.tag == "nav" and "tabs" in n.classes]
    assert len(desktop_navs) == 1
    tab_btns = [n for n in desktop_navs[0].iter_descendants() if "tab-btn" in n.classes]
    assert len(tab_btns) == 8

    more_sheet = doc.find_by_id("mobile-more-sheet")
    assert more_sheet is not None
    sheet_items = [n for n in more_sheet.iter_descendants() if "mobile-sheet-item" in n.classes]
    assert len(sheet_items) == 4

    for node in all_nodes:
        for attr_name in ("src", "href"):
            val = node.attrs.get(attr_name, "").strip()
            if node.tag in ("script", "link", "img") and val:
                assert not val.startswith(("http://", "https://", "//")), (
                    f"External asset URL forbidden: <{node.tag} {attr_name}={val!r}>"
                )

    style_text = "\n".join(n.text for n in all_nodes if n.tag == "style")
    assert "@import" not in style_text.lower()

    script_text = "\n".join(n.text for n in all_nodes if n.tag == "script")
    assert "formatWholeMoney" in script_text
    assert "formatExactMoney" in script_text
    assert re.search(r"`\$\$\{[^`]*toLocaleString\s*\(", script_text) is None
    assert re.search(r"\$\$\{(?!Math\.abs\b)[^`}\n]*toLocaleString\s*\(", script_text) is None
    assert re.search(r"`\$\$\{[^`]*toFixed\s*\(\s*2\s*\)", script_text) is None
    assert re.search(r"\$\$\{(?!Math\.abs\b)[^`}\n]*toFixed\s*\(\s*2\s*\)", script_text) is None

    # New Plan Coach DOM, CSS, and JS contract
    home_coach = tab_home.find_by_id("home-coach")
    assert home_coach is not None, "#home-coach missing inside #tab-home"
    assert home_coach.order > home_grid.order, "#home-coach must appear below #home-grid"

    tab_ret = doc.find_by_id("tab-retirement")
    assert tab_ret is not None, "#tab-retirement missing"
    ret_coach = tab_ret.find_by_id("ret-coach-card")
    assert ret_coach is not None, "#ret-coach-card missing inside #tab-retirement"
    assert ret_coach.find_by_id("ret-coach-active") is not None
    assert ret_coach.find_by_id("ret-coach-filters") is not None
    ret_secondary = ret_coach.find_by_id("ret-coach-secondary")
    assert ret_secondary is not None, "#ret-coach-secondary missing"
    assert ret_secondary.tag == "details", "#ret-coach-secondary must be a <details>"
    assert ret_secondary.find_by_id("ret-coach-dismissed") is not None
    assert ret_secondary.find_by_id("ret-coach-passing") is not None

    for badge_cls in (
        ".coach-badge-action",
        ".coach-badge-opportunity",
        ".coach-badge-info",
        ".coach-badge-passing",
    ):
        assert badge_cls in style_text, f"Missing CSS class {badge_cls}"

    coach_tabular_match = re.search(
        r"(?:(?:\.|#)(?:home-coach|ret-coach|coach-))[^{]*\{[^}]*"
        r"font-variant-numeric\s*:\s*tabular-nums",
        style_text,
        re.DOTALL,
    )
    assert coach_tabular_match is not None, (
        "Expected Plan Coach CSS rule with font-variant-numeric: tabular-nums"
    )

    for fn_name in (
        "loadPlanCoach",
        "renderHomePlanCoach",
        "renderRetirementPlanCoach",
        "setPlanCoachRuleState",
        "restorePlanCoachRule",
        "jumpToPlanCoachTarget",
        "openPlanCoachOnRetirement",
    ):
        fn_pattern = (
            rf"(?:async\s+function\s+{fn_name}\b|function\s+{fn_name}\b|"
            rf"(?:const|let|var)\s+{fn_name}\s*=)"
        )
        assert re.search(fn_pattern, script_text) is not None, (
            f"Missing JS function definition for {fn_name}"
        )

    assert "/api/plan-coach" in script_text
