"""Acceptance tests for Spec 005: Count net rental income as retirement income."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from html.parser import HTMLParser

import pytest

VOID_TAGS = frozenset(
    {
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
)


class _DomNode:
    def __init__(self, tag: str, attrs: dict[str, str]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: list[_DomNode] = []
        self.text_parts: list[str] = []

    def all_text(self) -> str:
        parts = list(self.text_parts)
        for child in self.children:
            parts.append(child.all_text())
        return "".join(parts)

    def find_all(self, predicate) -> list[_DomNode]:
        matches: list[_DomNode] = []
        if predicate(self):
            matches.append(self)
        for child in self.children:
            matches.extend(child.find_all(predicate))
        return matches

    def find_by_id(self, element_id: str) -> _DomNode | None:
        matches = self.find_all(lambda el: el.attrs.get("id") == element_id)
        return matches[0] if matches else None


class _SimpleDomParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DomNode("document", {})
        self._stack: list[_DomNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k: (v if v is not None else "") for k, v in attrs}
        node = _DomNode(tag.lower(), attr_map)
        self._stack[-1].children.append(node)
        if tag.lower() not in VOID_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == lower:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1].text_parts.append(data)


def _parse_html(html: str) -> _DomNode:
    parser = _SimpleDomParser()
    parser.feed(html)
    return parser.root


def shift_ym(ym: str, delta: int) -> str:
    idx = int(ym[:4]) * 12 + int(ym[5:7]) - 1 + delta
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def _now_utc_parts() -> tuple[int, str]:
    now = datetime.now(timezone.utc)
    return now.year, now.strftime("%Y-%m")


def _create_account(
    client,
    name: str,
    acct_type: str,
    *,
    currency: str = "USD",
    tax_treatment: str | None = None,
    owner: str = "Shaka",
) -> int:
    payload: dict[str, object] = {
        "name": name,
        "type": acct_type,
        "currency": currency,
        "owner": owner,
    }
    if tax_treatment is not None:
        payload["tax_treatment"] = tax_treatment
    resp = client.post("/api/accounts", json=payload)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def _set_balance(client, account_id: int, month: str, balance: float) -> None:
    resp = client.post(
        "/api/networth",
        json={"month": month, "account_id": account_id, "balance": balance},
    )
    assert resp.status_code in (200, 201), resp.text


def _add_txn(
    client,
    account_id: int,
    ym: str,
    category: str,
    amount: float,
    description: str = "Rental entry",
) -> int:
    resp = client.post(
        "/api/transactions",
        json={
            "date": f"{ym}-15",
            "description": description,
            "amount": amount,
            "category": category,
            "account_id": account_id,
        },
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def _set_rental_config(
    client,
    account_id: int,
    monthly_rent: float,
    *,
    auto_link_transactions: bool = True,
) -> None:
    resp = client.post(
        "/api/rental/config",
        json={
            "account_id": account_id,
            "monthly_rent": monthly_rent,
            "auto_link_transactions": auto_link_transactions,
        },
    )
    assert resp.status_code in (200, 201), resp.text


def _add_fixed_cost(
    client,
    account_id: int,
    label: str,
    amount: float,
    *,
    frequency: str = "monthly",
    is_mortgage: bool = False,
    schedule_e_line: str | None = None,
    category: str | None = None,
    active: bool = True,
    effective_start: str | None = None,
    effective_end: str | None = None,
) -> int:
    resolved_cat = category or ("Rental Mortgage" if is_mortgage else "Insurance")
    resolved_line = schedule_e_line or ("mortgage_interest" if is_mortgage else "insurance")
    payload: dict[str, object] = {
        "account_id": account_id,
        "name": label,
        "category": resolved_cat,
        "schedule_e_line": resolved_line,
        "amount": amount,
        "frequency": frequency,
        "is_mortgage": is_mortgage,
        "active": active,
    }
    if effective_start is not None:
        payload["effective_start"] = effective_start
    if effective_end is not None:
        payload["effective_end"] = effective_end
    resp = client.post("/api/rental/fixed-costs", json=payload)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def _base_retirement_payload(year: int, **overrides) -> dict[str, object]:
    payload: dict[str, object] = {
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "taxable_dividend_yield_pct": 0.0,
        "healthcare_inflation_pct": 0.0,
        "return_volatility_pct": 0.0,
        "retirement_spending_monthly": 2000.0,
        "other_income_monthly": 0.0,
        "people": [
            {
                "name": "Shaka",
                "birth_year": year - 60,
                "retirement_age": 60,
                "life_expectancy": 63,
            }
        ],
    }
    payload.update(overrides)
    return payload


def _seed_criterion_1_household(client) -> dict[str, object]:
    year, current_ym = _now_utc_parts()
    checking_id = _create_account(client, "Checking", "checking")
    credit_id = _create_account(client, "Credit", "credit")
    home_id = _create_account(client, "Home", "real_estate")
    austin_id = _create_account(client, "Austin Rental", "real_estate")

    _set_rental_config(client, austin_id, 3000.0, auto_link_transactions=True)

    # Active fixed costs: $3,600/yr tax + $100/mo insurance ($4,800/yr op) + $1,800/mo mortgage ($21,600/yr)
    _add_fixed_cost(
        client,
        austin_id,
        "Property Tax",
        3600.0,
        frequency="annual",
        is_mortgage=False,
    )
    _add_fixed_cost(
        client,
        austin_id,
        "Insurance",
        100.0,
        frequency="monthly",
        is_mortgage=False,
    )
    _add_fixed_cost(
        client,
        austin_id,
        "Mortgage P&I",
        1800.0,
        frequency="monthly",
        is_mortgage=True,
    )

    # Non-active fixed costs that must be ignored
    _add_fixed_cost(
        client,
        austin_id,
        "Paused HOA",
        200.0,
        frequency="monthly",
        is_mortgage=False,
        active=False,
    )
    _add_fixed_cost(
        client,
        austin_id,
        "Expired Insurance",
        150.0,
        frequency="monthly",
        is_mortgage=False,
        active=True,
        effective_end="2020-12",
    )
    _add_fixed_cost(
        client,
        austin_id,
        "Future HOA",
        250.0,
        frequency="monthly",
        is_mortgage=False,
        active=True,
        effective_start="2099-01",
    )

    # Trailing 12-month transactions in current_ym and current_ym - 1
    _add_txn(client, checking_id, current_ym, "Rental Income", 3000.0, "Rent deposit")
    _add_txn(client, checking_id, current_ym, "Rental Mortgage", -1800.0, "Mortgage")
    _add_txn(client, credit_id, current_ym, "Repairs & Maintenance", 400.0, "Plumber charge")

    prev_ym = shift_ym(current_ym, -1)
    _add_txn(client, checking_id, prev_ym, "Rental Income", 3000.0, "Rent deposit")
    _add_txn(client, checking_id, prev_ym, "Rental Mortgage", -1800.0, "Mortgage")
    _add_txn(client, austin_id, prev_ym, "Insurance", -200.0, "Direct landlord policy")

    # Out-of-window transaction (14 months ago) that must be excluded
    old_ym = shift_ym(current_ym, -14)
    _add_txn(client, checking_id, old_ym, "Rental Income", 5000.0, "Old rent")

    return {
        "year": year,
        "current_ym": current_ym,
        "checking_id": checking_id,
        "credit_id": credit_id,
        "home_id": home_id,
        "austin_id": austin_id,
    }


def test_005_criterion_1_rental_summary_configured_and_trailing_12m(client) -> None:
    ctx = _seed_criterion_1_household(client)
    current_ym = str(ctx["current_ym"])

    resp = client.get("/api/retirement/rental-summary")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body.get("window_end_month") == current_ym
    assert body.get("window_start_month") == shift_ym(current_ym, -11)
    assert body.get("property_count") == 1
    props = body.get("properties", [])
    assert len(props) == 1
    assert (props[0].get("name") or props[0].get("account_name")) == "Austin Rental"

    cfg = body.get("configured_run_rate", {})
    assert cfg.get("annual_gross_rent_usd") == pytest.approx(36000.0)
    assert cfg.get("annual_operating_expenses_usd") == pytest.approx(4800.0)
    assert cfg.get("annual_mortgage_usd") == pytest.approx(21600.0)
    assert cfg.get("annual_expenses_usd") == pytest.approx(26400.0)
    assert cfg.get("raw_annual_net_usd") == pytest.approx(9600.0)
    assert cfg.get("raw_monthly_net_usd") == pytest.approx(800.0)
    assert cfg.get("annual_net_cash_flow_usd") == pytest.approx(9600.0)
    assert cfg.get("monthly_net_cash_flow_usd") == pytest.approx(800.0)
    assert cfg.get("is_clamped") is False
    assert cfg.get("months_with_activity") is None

    ttm = body.get("trailing_12m_actual", {})
    assert ttm.get("months_with_activity") == 2
    assert ttm.get("annual_gross_rent_usd") == pytest.approx(6000.0)
    assert ttm.get("annual_operating_expenses_usd") == pytest.approx(600.0)
    assert ttm.get("annual_mortgage_usd") == pytest.approx(3600.0)
    assert ttm.get("annual_expenses_usd") == pytest.approx(4200.0)
    assert ttm.get("raw_annual_net_usd") == pytest.approx(1800.0)
    assert ttm.get("raw_monthly_net_usd") == pytest.approx(150.0)
    assert ttm.get("annual_net_cash_flow_usd") == pytest.approx(1800.0)
    assert ttm.get("monthly_net_cash_flow_usd") == pytest.approx(150.0)
    assert ttm.get("is_clamped") is False

    client.cookies.clear()
    unauth = client.get("/api/retirement/rental-summary")
    assert unauth.status_code == 401


def test_005_criterion_2_multi_currency_and_pm_reconciliation(client) -> None:
    _, current_ym = _now_utc_parts()

    fx_resp = client.put("/api/fx-rates/EUR", json={"rate_to_usd": 1.10})
    assert fx_resp.status_code in (200, 201), fx_resp.text

    checking_id = _create_account(client, "Checking", "checking", currency="USD")
    austin_id = _create_account(client, "Austin Rental", "real_estate", currency="USD")
    lisbon_id = _create_account(client, "Lisbon Flat", "real_estate", currency="EUR")

    # Austin: $3,000/mo rent - $2,000/mo mortgage = $12,000/yr USD
    _set_rental_config(client, austin_id, 3000.0, auto_link_transactions=True)
    _add_fixed_cost(
        client,
        austin_id,
        "Austin Mortgage",
        2000.0,
        frequency="monthly",
        is_mortgage=True,
    )

    # Lisbon: 2,000 EUR/mo rent - 500 EUR/mo operating = 18,000 EUR/yr * 1.10 = $19,800/yr USD
    _set_rental_config(client, lisbon_id, 2000.0, auto_link_transactions=True)
    _add_fixed_cost(
        client,
        lisbon_id,
        "Condo Fee",
        500.0,
        frequency="monthly",
        is_mortgage=False,
    )

    # Reconciled bank deposit of +$2,700 for current_ym PM statement ($3,000 gross - $300 fee)
    bank_tx_id = _add_txn(client, checking_id, current_ym, "Rental Income", 2700.0, "PM net payout")
    pm_resp = client.post(
        "/api/rental/pm-statements",
        json={
            "account_id": austin_id,
            "month": current_ym,
            "accounting_mode": "gross_statement",
            "reconciled_transaction_id": bank_tx_id,
            "auto_reconcile": False,
            "lines": [
                {
                    "description": "Gross Rent",
                    "line_type": "income",
                    "category": "Rental Income",
                    "amount": 3000.0,
                },
                {
                    "description": "Management Fee",
                    "line_type": "expense",
                    "category": "Management Fees",
                    "amount": 300.0,
                },
            ],
        },
    )
    assert pm_resp.status_code in (200, 201), pm_resp.text
    pm_id = pm_resp.json()["id"]

    # Cross-window check: deposit in window_start_month reconciled to prior-month gross PM statement
    window_start_ym = shift_ym(current_ym, -11)
    prior_pm_ym = shift_ym(current_ym, -12)
    prior_bank_tx_id = _add_txn(
        client,
        checking_id,
        window_start_ym,
        "Rental Income",
        1500.0,
        "Prior month PM payout",
    )
    prior_pm_resp = client.post(
        "/api/rental/pm-statements",
        json={
            "account_id": austin_id,
            "month": prior_pm_ym,
            "accounting_mode": "gross_statement",
            "reconciled_transaction_id": prior_bank_tx_id,
            "auto_reconcile": False,
            "lines": [
                {
                    "description": "Gross Rent",
                    "line_type": "income",
                    "category": "Rental Income",
                    "amount": 1700.0,
                },
                {
                    "description": "Management Fee",
                    "line_type": "expense",
                    "category": "Management Fees",
                    "amount": 200.0,
                },
            ],
        },
    )
    assert prior_pm_resp.status_code in (200, 201), prior_pm_resp.text

    resp = client.get("/api/retirement/rental-summary")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body.get("property_count") == 2
    cfg = body.get("configured_run_rate", {})
    assert cfg.get("annual_net_cash_flow_usd") == pytest.approx(31800.0)
    assert cfg.get("monthly_net_cash_flow_usd") == pytest.approx(2650.0)

    ttm = body.get("trailing_12m_actual", {})
    assert ttm.get("annual_gross_rent_usd") == pytest.approx(3000.0)
    assert ttm.get("annual_operating_expenses_usd") == pytest.approx(300.0)
    assert ttm.get("annual_net_cash_flow_usd") == pytest.approx(2700.0)

    # Switch current_ym PM statement to net_bank mode
    patch_resp = client.patch(
        f"/api/rental/pm-statements/{pm_id}",
        json={"accounting_mode": "net_bank"},
    )
    assert patch_resp.status_code == 200, patch_resp.text

    resp2 = client.get("/api/retirement/rental-summary")
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    ttm2 = body2.get("trailing_12m_actual", {})
    assert ttm2.get("annual_gross_rent_usd") == pytest.approx(2700.0)
    assert ttm2.get("annual_operating_expenses_usd") == pytest.approx(0.0)
    assert ttm2.get("annual_net_cash_flow_usd") == pytest.approx(2700.0)
    assert len(body2.get("warnings", [])) >= 1


def test_005_criterion_3_projection_toggle_source_and_accumulation_phase(client) -> None:
    ctx = _seed_criterion_1_household(client)
    year = int(ctx["year"])
    current_ym = str(ctx["current_ym"])

    brokerage_id = _create_account(client, "Brokerage", "investment", tax_treatment="taxable")
    _set_balance(client, brokerage_id, current_ym, 200000.0)

    # 3a: Omitting include_rental_income and rental_income_source -> auto-enabled on configured_run_rate
    save_resp = client.post(
        "/api/retirement",
        json=_base_retirement_payload(year, other_income_monthly=500.0),
    )
    assert save_resp.status_code == 200, save_resp.text
    data = save_resp.json()
    proj = data.get("projection", [])
    summary = data.get("summary", {})

    assert data.get("include_rental_income") is True
    assert data.get("rental_income_source") == "configured_run_rate"
    assert data.get("effective_rental_income_annual_usd") == pytest.approx(9600.0)
    assert data.get("effective_rental_income_monthly_usd") == pytest.approx(800.0)
    assert isinstance(data.get("rental_income_summary"), dict)
    assert proj[0].get("rental_income") == pytest.approx(0.0)
    assert proj[1].get("other_income") == pytest.approx(6000.0)
    assert proj[1].get("rental_income") == pytest.approx(9600.0)
    assert proj[1].get("ordinary_income") == pytest.approx(15600.0)
    assert proj[1].get("taxes") == pytest.approx(0.0)
    assert proj[1].get("withdrawal_taxable") == pytest.approx(8400.0)
    assert proj[1].get("total_spendable_income") == pytest.approx(24000.0)
    assert proj[1].get("total_outflow") == pytest.approx(24000.0)
    assert summary.get("income_coverage_pct") == pytest.approx(65.0)

    # 3b: Switch source to trailing_12m_actual ($1,800/yr)
    save_ttm = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            other_income_monthly=500.0,
            include_rental_income=True,
            rental_income_source="trailing_12m_actual",
        ),
    )
    assert save_ttm.status_code == 200, save_ttm.text
    data_ttm = save_ttm.json()
    proj_ttm = data_ttm.get("projection", [])
    summary_ttm = data_ttm.get("summary", {})

    assert data_ttm.get("effective_rental_income_annual_usd") == pytest.approx(1800.0)
    assert proj_ttm[1].get("rental_income") == pytest.approx(1800.0)
    assert proj_ttm[1].get("other_income") == pytest.approx(6000.0)
    assert proj_ttm[1].get("withdrawal_taxable") == pytest.approx(16200.0)
    assert proj_ttm[1].get("total_spendable_income") == pytest.approx(24000.0)
    assert summary_ttm.get("income_coverage_pct") == pytest.approx(32.5)

    # 3c: Explicitly disable include_rental_income and verify persistence across GET /api/retirement
    save_off = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            other_income_monthly=500.0,
            include_rental_income=False,
        ),
    )
    assert save_off.status_code == 200, save_off.text

    get_off = client.get("/api/retirement")
    assert get_off.status_code == 200, get_off.text
    data_off = get_off.json()
    proj_off = data_off.get("projection", [])
    summary_off = data_off.get("summary", {})

    assert data_off.get("include_rental_income") is False
    assert data_off.get("effective_rental_income_annual_usd") == pytest.approx(0.0)
    assert proj_off[1].get("rental_income") == pytest.approx(0.0)
    assert proj_off[1].get("other_income") == pytest.approx(6000.0)
    assert proj_off[1].get("withdrawal_taxable") == pytest.approx(18000.0)
    assert summary_off.get("income_coverage_pct") == pytest.approx(25.0)

    # 3d: Pre-retirement accumulation rows 1..5 have rental_income == 0.0; drawdown row 6 has 9600.0
    save_accum = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            other_income_monthly=500.0,
            include_rental_income=True,
            rental_income_source="configured_run_rate",
            people=[
                {
                    "name": "Shaka",
                    "birth_year": year - 55,
                    "retirement_age": 60,
                    "life_expectancy": 63,
                }
            ],
        ),
    )
    assert save_accum.status_code == 200, save_accum.text
    proj_accum = save_accum.json().get("projection", [])
    for row_idx in range(1, 6):
        assert proj_accum[row_idx].get("phase") == "accumulation"
        assert proj_accum[row_idx].get("rental_income") == pytest.approx(0.0)
    assert proj_accum[6].get("phase") == "drawdown"
    assert proj_accum[6].get("rental_income") == pytest.approx(9600.0)


def test_005_criterion_4_growth_rate_and_stress_tests(client) -> None:
    year, current_ym = _now_utc_parts()

    austin_id = _create_account(client, "Austin Rental", "real_estate")
    _set_rental_config(client, austin_id, 1000.0, auto_link_transactions=True)
    _add_fixed_cost(
        client,
        austin_id,
        "Property Tax",
        2000.0,
        frequency="annual",
        is_mortgage=False,
    )

    brokerage_id = _create_account(client, "Brokerage", "investment", tax_treatment="taxable")
    _set_balance(client, brokerage_id, current_ym, 500000.0)

    people = [
        {
            "name": "Shaka",
            "birth_year": year - 60,
            "retirement_age": 60,
            "life_expectancy": 64,
        }
    ]

    # 4a: Omit rental_income_growth_pct -> defaults to plan inflation (10.0%)
    resp_default = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            inflation_pct=10.0,
            include_rental_income=True,
            people=people,
        ),
    )
    assert resp_default.status_code == 200, resp_default.text
    proj_default = resp_default.json().get("projection", [])
    assert proj_default[1].get("rental_income") == pytest.approx(10000.0)
    assert proj_default[2].get("rental_income") == pytest.approx(11000.0)
    assert proj_default[3].get("rental_income") == pytest.approx(12100.0)

    stress_resp = client.get("/api/retirement/stress-tests")
    assert stress_resp.status_code == 200, stress_resp.text
    assert stress_resp.json().get("drawdown_configured") is True

    # 4b: Explicit rental_income_growth_pct = 5.0%
    resp_5 = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            inflation_pct=10.0,
            include_rental_income=True,
            rental_income_growth_pct=5.0,
            people=people,
        ),
    )
    assert resp_5.status_code == 200, resp_5.text
    proj_5 = resp_5.json().get("projection", [])
    assert proj_5[1].get("rental_income") == pytest.approx(10000.0)
    assert proj_5[2].get("rental_income") == pytest.approx(10500.0)
    assert proj_5[3].get("rental_income") == pytest.approx(11025.0)

    # 4c: Explicit rental_income_growth_pct = 0.0%
    resp_0 = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            inflation_pct=10.0,
            include_rental_income=True,
            rental_income_growth_pct=0.0,
            people=people,
        ),
    )
    assert resp_0.status_code == 200, resp_0.text
    proj_0 = resp_0.json().get("projection", [])
    assert proj_0[1].get("rental_income") == pytest.approx(10000.0)
    assert proj_0[2].get("rental_income") == pytest.approx(10000.0)
    assert proj_0[3].get("rental_income") == pytest.approx(10000.0)


def test_005_criterion_5_taxable_pct_depreciation_shield_and_roth_conversions(
    client,
) -> None:
    year, current_ym = _now_utc_parts()

    austin_id = _create_account(client, "Austin Rental", "real_estate")
    _set_rental_config(client, austin_id, 2000.0, auto_link_transactions=True)
    _add_fixed_cost(
        client,
        austin_id,
        "Operating Expenses",
        4000.0,
        frequency="annual",
        is_mortgage=False,
    )

    brokerage_id = _create_account(client, "Brokerage", "investment", tax_treatment="taxable")
    ira_id = _create_account(client, "Traditional IRA", "retirement", tax_treatment="pretax")
    _set_balance(client, brokerage_id, current_ym, 200000.0)
    _set_balance(client, ira_id, current_ym, 200000.0)

    people = [
        {
            "name": "Shaka",
            "birth_year": year - 64,
            "retirement_age": 64,
            "life_expectancy": 67,
        }
    ]

    # 5a: Default rental_taxable_pct (100%)
    resp_100 = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            state_tax_rate_pct=5.0,
            include_rental_income=True,
            people=people,
        ),
    )
    assert resp_100.status_code == 200, resp_100.text
    r1_100 = resp_100.json().get("projection", [])[1]
    assert r1_100.get("rental_income") == pytest.approx(20000.0)
    assert r1_100.get("ordinary_income") == pytest.approx(20000.0)
    assert r1_100.get("taxes") == pytest.approx(1185.0)
    assert r1_100.get("federal_marginal_rate") == pytest.approx(10.0)
    assert r1_100.get("withdrawal_taxable") == pytest.approx(5185.0)
    assert r1_100.get("total_spendable_income") == pytest.approx(25185.0)
    assert r1_100.get("total_outflow") == pytest.approx(25185.0)

    # 5b: rental_taxable_pct = 50% (50% depreciation shield)
    resp_50 = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            state_tax_rate_pct=5.0,
            include_rental_income=True,
            rental_taxable_pct=50.0,
            people=people,
        ),
    )
    assert resp_50.status_code == 200, resp_50.text
    r1_50 = resp_50.json().get("projection", [])[1]
    assert r1_50.get("rental_income") == pytest.approx(20000.0)
    assert r1_50.get("ordinary_income") == pytest.approx(10000.0)
    assert r1_50.get("taxes") == pytest.approx(500.0)
    assert r1_50.get("federal_marginal_rate") == pytest.approx(0.0)
    assert r1_50.get("withdrawal_taxable") == pytest.approx(4500.0)
    assert r1_50.get("total_spendable_income") == pytest.approx(24500.0)
    assert r1_50.get("total_outflow") == pytest.approx(24500.0)

    # 5c: rental_taxable_pct = 0%
    resp_0 = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            state_tax_rate_pct=5.0,
            include_rental_income=True,
            rental_taxable_pct=0.0,
            people=people,
        ),
    )
    assert resp_0.status_code == 200, resp_0.text
    r1_0 = resp_0.json().get("projection", [])[1]
    assert r1_0.get("rental_income") == pytest.approx(20000.0)
    assert r1_0.get("ordinary_income") == pytest.approx(0.0)
    assert r1_0.get("taxes") == pytest.approx(0.0)
    assert r1_0.get("withdrawal_taxable") == pytest.approx(4000.0)

    # 5d: Roth fill_bracket (12%) at 100% vs 50% taxable share
    roth_100 = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            state_tax_rate_pct=5.0,
            include_rental_income=True,
            rental_taxable_pct=100.0,
            roth_conversion_strategy="fill_bracket",
            roth_conversion_bracket_pct=12,
            people=people,
        ),
    )
    assert roth_100.status_code == 200, roth_100.text
    assert roth_100.json().get("projection", [])[1].get("roth_conversion") == pytest.approx(48550.0)

    roth_50 = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            state_tax_rate_pct=5.0,
            include_rental_income=True,
            rental_taxable_pct=50.0,
            roth_conversion_strategy="fill_bracket",
            roth_conversion_bracket_pct=12,
            people=people,
        ),
    )
    assert roth_50.status_code == 200, roth_50.text
    assert roth_50.json().get("projection", [])[1].get("roth_conversion") == pytest.approx(58550.0)


def test_005_criterion_6a_single_negative_property_clamping(client) -> None:
    year, current_ym = _now_utc_parts()

    austin_id = _create_account(client, "Austin Rental", "real_estate")
    _set_rental_config(client, austin_id, 2000.0, auto_link_transactions=True)
    _add_fixed_cost(
        client,
        austin_id,
        "Mortgage",
        2500.0,
        frequency="monthly",
        is_mortgage=True,
    )

    brokerage_id = _create_account(client, "Brokerage", "investment", tax_treatment="taxable")
    _set_balance(client, brokerage_id, current_ym, 200000.0)

    summary_resp = client.get("/api/retirement/rental-summary")
    assert summary_resp.status_code == 200, summary_resp.text
    summary_body = summary_resp.json()
    cfg = summary_body.get("configured_run_rate", {})
    assert cfg.get("raw_annual_net_usd") == pytest.approx(-6000.0)
    assert cfg.get("raw_monthly_net_usd") == pytest.approx(-500.0)
    assert cfg.get("annual_net_cash_flow_usd") == pytest.approx(0.0)
    assert cfg.get("monthly_net_cash_flow_usd") == pytest.approx(0.0)
    assert cfg.get("is_clamped") is True
    assert summary_body.get("negative_properties_configured") == ["Austin Rental"]

    # Forced on -> still clamped to $0, never inflates withdrawal to $30,000
    forced_on = client.post(
        "/api/retirement",
        json=_base_retirement_payload(year, include_rental_income=True),
    )
    assert forced_on.status_code == 200, forced_on.text
    forced_data = forced_on.json()
    assert forced_data.get("effective_rental_income_annual_usd") == pytest.approx(0.0)
    assert forced_data.get("projection", [])[1].get("rental_income") == pytest.approx(0.0)
    assert forced_data.get("projection", [])[1].get("withdrawal_taxable") == pytest.approx(24000.0)

    # Omitted include_rental_income -> defaults to False when clamped cash flow <= 0
    auto_resp = client.post(
        "/api/retirement",
        json=_base_retirement_payload(year),
    )
    assert auto_resp.status_code == 200, auto_resp.text
    assert auto_resp.json().get("include_rental_income") is False


def test_005_criterion_6b_multi_property_positive_and_negative(client) -> None:
    duplex_id = _create_account(client, "Positive Duplex", "real_estate")
    _set_rental_config(client, duplex_id, 3000.0, auto_link_transactions=True)
    _add_fixed_cost(
        client,
        duplex_id,
        "Duplex Mortgage",
        2000.0,
        frequency="monthly",
        is_mortgage=True,
    )

    condo_id = _create_account(client, "Negative Condo", "real_estate")
    _set_rental_config(client, condo_id, 1200.0, auto_link_transactions=True)
    _add_fixed_cost(
        client,
        condo_id,
        "Condo Mortgage",
        1500.0,
        frequency="monthly",
        is_mortgage=True,
    )

    resp = client.get("/api/retirement/rental-summary")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    cfg = body.get("configured_run_rate", {})
    assert cfg.get("raw_annual_net_usd") == pytest.approx(8400.0)
    assert cfg.get("annual_net_cash_flow_usd") == pytest.approx(8400.0)
    assert cfg.get("monthly_net_cash_flow_usd") == pytest.approx(700.0)
    assert cfg.get("is_clamped") is False
    assert body.get("negative_properties_configured") == ["Negative Condo"]


def test_005_criterion_7_rental_income_end_age_and_surviving_spouse(client) -> None:
    year, current_ym = _now_utc_parts()

    austin_id = _create_account(client, "Austin Rental", "real_estate")
    _set_rental_config(client, austin_id, 3000.0, auto_link_transactions=True)
    _add_fixed_cost(
        client,
        austin_id,
        "Mortgage",
        2000.0,
        frequency="monthly",
        is_mortgage=True,
    )

    brokerage_id = _create_account(client, "Brokerage", "investment", tax_treatment="taxable")
    _set_balance(client, brokerage_id, current_ym, 500000.0)

    two_people = [
        {
            "name": "Shaka",
            "birth_year": year - 60,
            "retirement_age": 60,
            "life_expectancy": 68,
        },
        {
            "name": "Candy",
            "birth_year": year - 57,
            "retirement_age": 57,
            "life_expectancy": 68,
        },
    ]

    # 7a: End at Shaka age 64 (rows 1..3 active, rows 4..11 stopped including survivor years)
    resp_end = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            retirement_spending_monthly=3000.0,
            include_rental_income=True,
            rental_income_end_age=64,
            people=two_people,
        ),
    )
    assert resp_end.status_code == 200, resp_end.text
    proj_end = resp_end.json().get("projection", [])
    assert len(proj_end) == 12
    for idx in range(1, 4):
        assert proj_end[idx].get("rental_income") == pytest.approx(12000.0)
        assert proj_end[idx].get("withdrawal_taxable") == pytest.approx(24000.0)
    for idx in range(4, 12):
        assert proj_end[idx].get("rental_income") == pytest.approx(0.0)
        assert proj_end[idx].get("withdrawal_taxable") == pytest.approx(36000.0)

    # 7b: Lifetime (rental_income_end_age: None) -> active across all drawdown rows 1..11
    resp_life = client.post(
        "/api/retirement",
        json=_base_retirement_payload(
            year,
            retirement_spending_monthly=3000.0,
            include_rental_income=True,
            rental_income_end_age=None,
            people=two_people,
        ),
    )
    assert resp_life.status_code == 200, resp_life.text
    proj_life = resp_life.json().get("projection", [])
    assert len(proj_life) == 12
    for idx in range(1, 12):
        assert proj_life[idx].get("rental_income") == pytest.approx(12000.0)


def test_005_criterion_8a_live_reactivity_and_validation(client) -> None:
    year, current_ym = _now_utc_parts()

    austin_id = _create_account(client, "Austin Rental", "real_estate")
    _set_rental_config(client, austin_id, 3000.0, auto_link_transactions=True)
    _add_fixed_cost(
        client,
        austin_id,
        "Mortgage",
        2000.0,
        frequency="monthly",
        is_mortgage=True,
    )

    brokerage_id = _create_account(client, "Brokerage", "investment", tax_treatment="taxable")
    _set_balance(client, brokerage_id, current_ym, 300000.0)

    save_resp = client.post(
        "/api/retirement",
        json=_base_retirement_payload(year, include_rental_income=True),
    )
    assert save_resp.status_code == 200, save_resp.text
    assert save_resp.json().get("effective_rental_income_annual_usd") == pytest.approx(12000.0)

    # Update rent from $3,000 to $3,500 without re-saving /api/retirement
    _set_rental_config(client, austin_id, 3500.0, auto_link_transactions=True)

    live_get = client.get("/api/retirement")
    assert live_get.status_code == 200, live_get.text
    live_data = live_get.json()
    assert live_data.get("effective_rental_income_annual_usd") == pytest.approx(18000.0)
    assert live_data.get("projection", [])[1].get("rental_income") == pytest.approx(18000.0)

    # Validation checks -> HTTP 400
    invalid_overrides = [
        {"rental_income_source": "bogus"},
        {"rental_taxable_pct": -1},
        {"rental_taxable_pct": 101},
        {"rental_income_growth_pct": -15},
        {"rental_income_growth_pct": 25},
        {"rental_income_end_age": 0},
        {"rental_income_end_age": 125},
    ]
    for bad in invalid_overrides:
        bad_resp = client.post(
            "/api/retirement",
            json=_base_retirement_payload(year, **bad),
        )
        assert bad_resp.status_code == 400, (
            f"Expected 400 for {bad}, got {bad_resp.status_code}: {bad_resp.text}"
        )


def test_005_criterion_8b_migration_safety(client, db_conn) -> None:
    from backend.database import init_db

    year, current_ym = _now_utc_parts()
    brokerage_id = _create_account(client, "Brokerage", "investment", tax_treatment="taxable")
    _set_balance(client, brokerage_id, current_ym, 200000.0)

    seed_resp = client.post("/api/retirement", json=_base_retirement_payload(year))
    assert seed_resp.status_code == 200, seed_resp.text

    new_cols = {
        "include_rental_income",
        "rental_income_source",
        "rental_income_growth_pct",
        "rental_taxable_pct",
        "rental_income_end_age",
    }

    # Rebuild retirement_assumptions without the 5 new columns to simulate a pre-005 database
    info_rows = db_conn.execute("PRAGMA table_info(retirement_assumptions)").fetchall()
    legacy_cols = [row for row in info_rows if row[1] not in new_cols]
    legacy_names = [row[1] for row in legacy_cols]

    select_sql = f"SELECT {', '.join(legacy_names)} FROM retirement_assumptions"
    saved_rows = [tuple(r) for r in db_conn.execute(select_sql).fetchall()]
    assert len(saved_rows) == 1

    col_defs: list[str] = []
    for row in legacy_cols:
        # PRAGMA table_info columns: cid, name, type, notnull, dflt_value, pk
        _, col_name, col_type, notnull, dflt_value, pk = row
        parts = [col_name, col_type or "TEXT"]
        if pk:
            parts.append("PRIMARY KEY")
        if notnull and not pk:
            parts.append("NOT NULL")
        if dflt_value is not None:
            parts.append(f"DEFAULT {dflt_value}")
        col_defs.append(" ".join(parts))

    db_conn.execute("DROP TABLE retirement_assumptions")
    db_conn.execute(f"CREATE TABLE retirement_assumptions ({', '.join(col_defs)})")
    placeholders = ", ".join("?" for _ in legacy_names)
    db_conn.executemany(
        f"INSERT INTO retirement_assumptions ({', '.join(legacy_names)}) VALUES ({placeholders})",
        saved_rows,
    )
    db_conn.commit()

    # Run init_db(seed_users=False) twice to verify idempotent migration
    init_db(seed_users=False)
    init_db(seed_users=False)

    migrated_info = db_conn.execute("PRAGMA table_info(retirement_assumptions)").fetchall()
    migrated_names = {row[1] for row in migrated_info}
    assert new_cols.issubset(migrated_names)

    raw_row = db_conn.execute(
        """
        SELECT include_rental_income, rental_income_source,
               rental_income_growth_pct, rental_taxable_pct, rental_income_end_age
        FROM retirement_assumptions
        """
    ).fetchone()
    assert raw_row is not None
    assert raw_row[0] is None
    assert raw_row[1] == "configured_run_rate"
    assert raw_row[2] is None
    assert raw_row[3] == pytest.approx(100.0)
    assert raw_row[4] is None
    db_conn.commit()

    # With $0 net rental, NULL include_rental_income resolves to False
    get_zero = client.get("/api/retirement")
    assert get_zero.status_code == 200, get_zero.text
    assert get_zero.json().get("include_rental_income") is False

    # Once positive net rental exists, NULL include_rental_income auto-resolves to True
    austin_id = _create_account(client, "Austin Rental", "real_estate")
    _set_rental_config(client, austin_id, 2500.0, auto_link_transactions=True)
    get_pos = client.get("/api/retirement")
    assert get_pos.status_code == 200, get_pos.text
    assert get_pos.json().get("include_rental_income") is True


def test_005_criterion_8c_demo_seed_and_plan_report(client) -> None:
    from scripts.seed_demo_db import seed

    seed(client)

    ret_resp = client.get("/api/retirement")
    assert ret_resp.status_code == 200, ret_resp.text
    ret_data = ret_resp.json()
    assert ret_data.get("include_rental_income") is False
    assert ret_data.get("effective_rental_income_annual_usd") == pytest.approx(0.0)
    for row in ret_data.get("projection", []):
        assert "rental_income" in row
        assert row.get("rental_income") == pytest.approx(0.0)

    plan_resp = client.get("/api/report/plan")
    assert plan_resp.status_code == 200, plan_resp.text
    plan_assumptions = plan_resp.json().get("retirement", {}).get("assumptions", {})
    expected_plan_keys = {
        "include_rental_income",
        "rental_income_source",
        "rental_income_growth_pct",
        "rental_taxable_pct",
        "rental_income_end_age",
        "effective_rental_income_monthly_usd",
    }
    assert expected_plan_keys.issubset(set(plan_assumptions.keys()))


def test_005_criterion_9_frontend_structure_and_script_contracts(client) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text
    root = _parse_html(html)

    tab_ret = root.find_by_id("tab-retirement")
    assert tab_ret is not None, "Missing #tab-retirement"

    ret_form = tab_ret.find_by_id("retirement-form")
    assert ret_form is not None, "Missing #retirement-form inside #tab-retirement"

    panel = ret_form.find_by_id("ret-rental-panel")
    assert panel is not None, "Missing #ret-rental-panel inside #retirement-form"

    assert panel.find_by_id("ret-include-rental") is not None
    radio_values = {
        el.attrs.get("value")
        for el in panel.find_all(lambda e: e.tag == "input" and e.attrs.get("type") == "radio")
    }
    assert {"configured_run_rate", "trailing_12m_actual"}.issubset(radio_values)

    assert panel.find_by_id("ret-rental-growth") is not None
    assert panel.find_by_id("ret-rental-taxable-pct") is not None
    assert panel.find_by_id("ret-rental-end-age") is not None
    assert panel.find_by_id("ret-rental-warning-banner") is not None

    scripts_text = "\n".join(el.all_text() for el in root.find_all(lambda e: e.tag == "script"))

    panel_buttons = panel.find_all(lambda e: e.tag in {"button", "a"})
    has_onclick_jump = any(
        "openRentalDataSettings" in (el.attrs.get("onclick") or "") for el in panel_buttons
    )
    has_listener_jump = "openRentalDataSettings" in scripts_text and any(
        bool(el.attrs.get("id")) and el.attrs["id"] in scripts_text for el in panel_buttons
    )
    assert has_onclick_jump or has_listener_jump, (
        "Expected 1-click button calling openRentalDataSettings inside #ret-rental-panel"
    )
    assert "openRentalDataSettings" in scripts_text

    # Zero rental data-entry forms inside #tab-retirement
    for forbidden_id in (
        "rental-config-form",
        "rental-txn-form",
        "rental-fixed-cost-form",
        "rental-pm-editor",
    ):
        assert tab_ret.find_by_id(forbidden_id) is None

    # Legacy manual-copy button removed from #tab-retirement
    assert not any(
        "useRentalIncome" in (el.attrs.get("onclick") or "")
        for el in tab_ret.find_all(lambda _: True)
    )

    # Net rental column header in #ret-year-tbody's table
    year_tables = tab_ret.find_all(
        lambda e: e.tag == "table" and e.find_by_id("ret-year-tbody") is not None
    )
    assert len(year_tables) == 1
    th_texts = [
        el.all_text().strip().lower() for el in year_tables[0].find_all(lambda e: e.tag == "th")
    ]
    assert any("net rental" in t for t in th_texts)

    assert "/api/retirement/rental-summary" in scripts_text
    assert "monthly_net_cash_flow_usd" in scripts_text
    assert "formatWholeMoney" in scripts_text
    assert "tabular-nums" in html
    assert "$-" not in html
    assert scripts_text.count("rental_income") >= 3

    # Verify renderRetirementIncomeTaxChart plots 'Net rental income' as dataset and tooltip entry
    fn_match = re.search(
        r"^([ \t]*)function\s+renderRetirementIncomeTaxChart\b[\s\S]*?(?=^\1(?:async\s+)?function\s+\w+|\Z)",
        scripts_text,
        re.MULTILINE,
    )
    assert fn_match is not None, "Missing renderRetirementIncomeTaxChart in inline script"
    chart_fn = fn_match.group(0)
    assert re.search(r"""['"`]Net rental income['"`]""", chart_fn) is not None
    assert chart_fn.count("rental_income") >= 2
