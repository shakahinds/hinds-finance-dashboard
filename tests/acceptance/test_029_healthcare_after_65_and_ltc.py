"""Stage 3 acceptance tests for #29: Healthcare after 65 and long-term care.

Derived strictly from specs/029-healthcare-after-65-and-ltc.md (API criteria 1-8).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from html.parser import HTMLParser

import pytest

EXPECTED_SCENARIO_IDS = [
    "year1_crash",
    "lost_decade",
    "high_inflation",
    "ss_cut",
    "longevity_shock",
]


def _current_year() -> int:
    return datetime.now(timezone.utc).year


def _add_taxable_brokerage(client, balance: float, owner: str = "Shaka") -> dict:
    year = _current_year()
    acct_resp = client.post(
        "/api/accounts",
        json={
            "name": "Brokerage",
            "type": "investment",
            "tax_treatment": "taxable",
            "owner": owner,
        },
    )
    assert acct_resp.status_code in (200, 201), acct_resp.text
    acct = acct_resp.json()
    nw_resp = client.post(
        "/api/networth",
        json={"month": f"{year}-11", "account_id": acct["id"], "balance": balance},
    )
    assert nw_resp.status_code in (200, 201), nw_resp.text
    return acct


def _household_payload(**overrides) -> dict:
    base = {
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_cost_basis_pct": 100.0,
        "taxable_dividend_yield_pct": 0.0,
        "healthcare_inflation_pct": 0.0,
        "return_volatility_pct": 0.0,
        "retirement_spending_monthly": 0.0,
        "other_income_monthly": 0.0,
        "guardrail_cut_pct": 15.0,
        "guardrail_trigger_pct": 10.0,
    }
    base.update(overrides)
    return base


def _get_household_dict(retirement_json: dict) -> dict:
    if "household" in retirement_json and isinstance(retirement_json["household"], dict):
        return retirement_json["household"]
    if "assumptions" in retirement_json and isinstance(retirement_json["assumptions"], dict):
        return retirement_json["assumptions"]
    return retirement_json


class _DOMNode:
    def __init__(self, tag: str, attrs: dict[str, str | None], parent: _DOMNode | None):
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[_DOMNode] = []
        self.text_parts: list[str] = []

    @property
    def id(self) -> str | None:
        return self.attrs.get("id")

    @property
    def classes(self) -> set[str]:
        raw = self.attrs.get("class") or ""
        return set(raw.split())

    def text(self) -> str:
        chunks = list(self.text_parts)
        for child in self.children:
            chunks.append(child.text())
        return "".join(chunks)

    def has_ancestor(self, predicate) -> bool:
        cur = self.parent
        while cur is not None:
            if predicate(cur):
                return True
            cur = cur.parent
        return False

    def find_all(self, predicate) -> list[_DOMNode]:
        found: list[_DOMNode] = []
        if predicate(self):
            found.append(self)
        for child in self.children:
            found.extend(child.find_all(predicate))
        return found


class _SimpleDOMParser(HTMLParser):
    VOID_TAGS = {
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

    def __init__(self) -> None:
        super().__init__()
        self.root = _DOMNode("document", {}, None)
        self._stack: list[_DOMNode] = [self.root]
        self.by_id: dict[str, _DOMNode] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        node = _DOMNode(tag.lower(), attr_map, self._stack[-1])
        self._stack[-1].children.append(node)
        if node.id:
            self.by_id[node.id] = node
        if tag.lower() not in self.VOID_TAGS:
            self._stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1].text_parts.append(data)


# ---------------------------------------------------------------------------
# Criterion 1: Auth, defaults, persistence, report/plan, and validation
# ---------------------------------------------------------------------------


def test_01a_auth_defaults_persistence_and_report_plan(client):
    saved_cookies = dict(client.cookies)
    client.cookies.clear()
    assert client.get("/api/retirement").status_code == 401
    assert client.get("/api/retirement/stress-tests").status_code == 401
    for name, value in saved_cookies.items():
        client.cookies.set(name, value)

    y = _current_year()
    _add_taxable_brokerage(client, 500_000.0)

    # Omit medicare_monthly, ltc_enabled, ltc_annual_cost, ltc_duration_years
    post_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            retirement_spending_monthly=2000.0,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 64,
                    "retirement_age": 65,
                    "life_expectancy": 70,
                }
            ],
        ),
    )
    assert post_resp.status_code == 200, post_resp.text
    post_data = post_resp.json()

    get_resp = client.get("/api/retirement")
    assert get_resp.status_code == 200, get_resp.text
    get_data = get_resp.json()

    report_resp = client.get("/api/report/plan")
    assert report_resp.status_code == 200, report_resp.text
    report_data = report_resp.json()
    assert "retirement" in report_data, list(report_data.keys())
    ret_section = report_data["retirement"]
    assert "people" in ret_section
    rep_hh = _get_household_dict(ret_section)
    assert "annual_return_pct" in rep_hh, list(ret_section.keys())
    assert "summary" in ret_section

    for data in (post_data, get_data):
        assert data["people"][0]["medicare_monthly"] == 0.0
        hh = _get_household_dict(data)
        assert hh["ltc_enabled"] is False
        assert hh["ltc_annual_cost"] == 85000.0
        assert hh["ltc_duration_years"] == 2

        rows = data["projection"]
        assert len(rows) >= 1
        for row in rows:
            for key in (
                "healthcare_pre_medicare",
                "healthcare_medicare",
                "healthcare_ltc",
                "healthcare_real",
            ):
                assert key in row
        for key in (
            "healthcare_pre_medicare",
            "healthcare_medicare",
            "healthcare_ltc",
            "healthcare_real",
        ):
            assert rows[0][key] == 0.0

        summary = data["summary"]
        assert summary["lifetime_healthcare_real"] == 0.0
        assert summary["lifetime_pre_medicare_real"] == 0.0
        assert summary["lifetime_medicare_real"] == 0.0
        assert summary["lifetime_ltc_real"] == 0.0

    # Save custom values and read back from GET /api/retirement and GET /api/report/plan
    custom_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            retirement_spending_monthly=2000.0,
            ltc_enabled=True,
            ltc_annual_cost=90000.0,
            ltc_duration_years=3,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 64,
                    "retirement_age": 65,
                    "life_expectancy": 70,
                    "medicare_monthly": 500.0,
                }
            ],
        ),
    )
    assert custom_resp.status_code == 200, custom_resp.text

    ret_after = client.get("/api/retirement").json()
    assert ret_after["people"][0]["medicare_monthly"] == 500.0
    hh_after = _get_household_dict(ret_after)
    assert hh_after["ltc_enabled"] is True
    assert hh_after["ltc_annual_cost"] == 90000.0
    assert hh_after["ltc_duration_years"] == 3

    report_after = client.get("/api/report/plan").json()["retirement"]
    assert report_after["people"][0]["medicare_monthly"] == 500.0
    rep_hh_after = _get_household_dict(report_after)
    assert rep_hh_after["ltc_enabled"] is True
    assert rep_hh_after["ltc_annual_cost"] == 90000.0
    assert rep_hh_after["ltc_duration_years"] == 3
    rep_summary_after = report_after["summary"]
    assert rep_summary_after["lifetime_medicare_real"] > 0.0
    assert rep_summary_after["lifetime_ltc_real"] > 0.0
    assert rep_summary_after["lifetime_healthcare_real"] > 0.0


def test_01b_validation_rejects_invalid_medicare_and_ltc_inputs(client):
    y = _current_year()
    valid_person = {
        "name": "Shaka",
        "birth_year": y - 60,
        "retirement_age": 65,
        "life_expectancy": 85,
        "medicare_monthly": 500.0,
    }

    # Boundary valid values (1 and 10) succeed
    for valid_dur in (1, 10):
        ok_resp = client.post(
            "/api/retirement",
            json=_household_payload(
                ltc_enabled=True,
                ltc_annual_cost=0.0,
                ltc_duration_years=valid_dur,
                people=[valid_person],
            ),
        )
        assert ok_resp.status_code == 200, ok_resp.text

    # Negative medicare_monthly -> 400
    r_neg_med = client.post(
        "/api/retirement",
        json=_household_payload(
            people=[{**valid_person, "medicare_monthly": -0.01}],
        ),
    )
    assert r_neg_med.status_code == 400

    # Negative ltc_annual_cost -> 400
    r_neg_ltc = client.post(
        "/api/retirement",
        json=_household_payload(
            ltc_annual_cost=-1.0,
            people=[valid_person],
        ),
    )
    assert r_neg_ltc.status_code == 400

    # ltc_duration_years < 1 -> 400
    r_low_dur = client.post(
        "/api/retirement",
        json=_household_payload(
            ltc_duration_years=0,
            people=[valid_person],
        ),
    )
    assert r_low_dur.status_code == 400

    # ltc_duration_years > 10 -> 400
    r_high_dur = client.post(
        "/api/retirement",
        json=_household_payload(
            ltc_duration_years=11,
            people=[valid_person],
        ),
    )
    assert r_high_dur.status_code == 400


# ---------------------------------------------------------------------------
# Criterion 2: Pre-Medicare to post-65 Medicare handoff & survivor cutoff
# ---------------------------------------------------------------------------


def test_02_pre_medicare_to_medicare_handoff_and_survivor_cutoff(client):
    y = _current_year()
    _add_taxable_brokerage(client, 1_000_000.0)

    resp = client.post(
        "/api/retirement",
        json=_household_payload(
            taxable_cost_basis_pct=100.0,
            annual_return_pct=0.0,
            inflation_pct=0.0,
            state_tax_rate_pct=0.0,
            capital_gains_tax_rate_pct=0.0,
            return_volatility_pct=0.0,
            healthcare_inflation_pct=10.0,
            retirement_spending_monthly=0.0,
            ltc_enabled=False,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 62,
                    "retirement_age": 62,
                    "life_expectancy": 67,
                    "pre_medicare_health_monthly": 1000.0,
                    "medicare_monthly": 500.0,
                },
                {
                    "name": "Candy",
                    "birth_year": y - 60,
                    "retirement_age": 61,
                    "life_expectancy": 68,
                    "pre_medicare_health_monthly": 800.0,
                    "medicare_monthly": 400.0,
                },
            ],
        ),
    )
    assert resp.status_code == 200, resp.text
    rows = resp.json()["projection"]

    # Row 1 (Y+1, Shaka 63, Candy 61 still working -> accumulation)
    assert rows[1]["year"] == y + 1
    assert rows[1]["phase"] == "accumulation"
    assert rows[1]["healthcare"] == 0.0
    assert rows[1]["healthcare_pre_medicare"] == 0.0
    assert rows[1]["healthcare_medicare"] == 0.0
    assert rows[1]["healthcare_ltc"] == 0.0

    # Row 2 (Y+2, Shaka 64, Candy 62, both retired < 65)
    assert rows[2]["year"] == y + 2
    assert rows[2]["healthcare_pre_medicare"] == pytest.approx(23760.0, abs=0.02)
    assert rows[2]["healthcare_medicare"] == 0.0
    assert rows[2]["healthcare"] == pytest.approx(23760.0, abs=0.02)

    # Row 3 (Y+3, Shaka 65 on Medicare, Candy 63 pre-Medicare)
    assert rows[3]["year"] == y + 3
    assert rows[3]["healthcare_pre_medicare"] == pytest.approx(11616.0, abs=0.02)
    assert rows[3]["healthcare_medicare"] == pytest.approx(7260.0, abs=0.02)
    assert rows[3]["healthcare"] == pytest.approx(18876.0, abs=0.02)

    # Row 5 (Y+5, Shaka 67, Candy 65, both alive >= 65)
    assert rows[5]["year"] == y + 5
    assert rows[5]["healthcare_pre_medicare"] == 0.0
    assert rows[5]["healthcare_medicare"] == pytest.approx(15812.28, abs=0.02)
    assert rows[5]["healthcare"] == pytest.approx(15812.28, abs=0.02)

    # Row 6 (Y+6, Shaka past life_expectancy 67, only Candy 66 alive)
    assert rows[6]["year"] == y + 6
    assert rows[6]["healthcare_pre_medicare"] == 0.0
    assert rows[6]["healthcare_medicare"] == pytest.approx(7730.45, abs=0.02)
    assert rows[6]["healthcare"] == pytest.approx(7730.45, abs=0.02)

    # Re-save with medicare_monthly: 0 for both -> rows 5-8 all have 0 Medicare/healthcare
    resave_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            taxable_cost_basis_pct=100.0,
            annual_return_pct=0.0,
            inflation_pct=0.0,
            state_tax_rate_pct=0.0,
            capital_gains_tax_rate_pct=0.0,
            return_volatility_pct=0.0,
            healthcare_inflation_pct=10.0,
            retirement_spending_monthly=0.0,
            ltc_enabled=False,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 62,
                    "retirement_age": 62,
                    "life_expectancy": 67,
                    "pre_medicare_health_monthly": 1000.0,
                    "medicare_monthly": 0.0,
                },
                {
                    "name": "Candy",
                    "birth_year": y - 60,
                    "retirement_age": 61,
                    "life_expectancy": 68,
                    "pre_medicare_health_monthly": 800.0,
                    "medicare_monthly": 0.0,
                },
            ],
        ),
    )
    assert resave_resp.status_code == 200, resave_resp.text
    resaved_rows = resave_resp.json()["projection"]
    for idx in range(5, 9):
        assert resaved_rows[idx]["healthcare_medicare"] == 0.0
        assert resaved_rows[idx]["healthcare"] == 0.0


# ---------------------------------------------------------------------------
# Criterion 3: Late-life LTC per spouse, flags, summary totals, and overlap
# ---------------------------------------------------------------------------


def test_03_ltc_final_years_per_spouse_flags_summary_and_overlap(client):
    y = _current_year()
    _add_taxable_brokerage(client, 5_000_000.0)

    people_staggered = [
        {
            "name": "Alex",
            "birth_year": y - 90,
            "retirement_age": 65,
            "life_expectancy": 95,
            "medicare_monthly": 500.0,
        },
        {
            "name": "Sam",
            "birth_year": y - 88,
            "retirement_age": 65,
            "life_expectancy": 95,
            "medicare_monthly": 500.0,
        },
    ]

    # ltc_enabled: false -> zero LTC and no "LTC:" flags
    off_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            healthcare_inflation_pct=5.0,
            retirement_spending_monthly=1000.0,
            ltc_enabled=False,
            people=people_staggered,
        ),
    )
    assert off_resp.status_code == 200, off_resp.text
    off_data = off_resp.json()
    assert off_data["summary"]["lifetime_ltc_real"] == 0.0
    for row in off_data["projection"]:
        assert row["healthcare_ltc"] == 0.0
        assert not any(f.startswith("LTC:") for f in row["flags"])

    # ltc_enabled: true, $85,000/yr, final 2 years per person
    on_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            healthcare_inflation_pct=5.0,
            retirement_spending_monthly=1000.0,
            ltc_enabled=True,
            ltc_annual_cost=85000.0,
            ltc_duration_years=2,
            people=people_staggered,
        ),
    )
    assert on_resp.status_code == 200, on_resp.text
    on_data = on_resp.json()
    rows = on_data["projection"]

    for idx in (1, 2, 3):
        assert rows[idx]["healthcare_ltc"] == 0.0
        assert not any(f.startswith("LTC:") for f in rows[idx]["flags"])

    # Row 4 (Alex 94, Sam 92)
    assert rows[4]["healthcare_medicare"] == pytest.approx(13891.5, abs=0.02)
    assert rows[4]["healthcare_ltc"] == pytest.approx(98398.13, abs=0.02)
    assert rows[4]["healthcare"] == pytest.approx(112289.63, abs=0.02)
    assert "LTC: Alex" in rows[4]["flags"]

    # Row 5 (Alex 95, Sam 93)
    assert rows[5]["healthcare_medicare"] == pytest.approx(14586.08, abs=0.02)
    assert rows[5]["healthcare_ltc"] == pytest.approx(103318.03, abs=0.02)
    assert rows[5]["healthcare"] == pytest.approx(117904.11, abs=0.02)
    assert "LTC: Alex" in rows[5]["flags"]

    # Row 6 (Alex deceased at 96, Sam 94)
    assert rows[6]["healthcare_medicare"] == pytest.approx(7657.69, abs=0.02)
    assert rows[6]["healthcare_ltc"] == pytest.approx(108483.93, abs=0.02)
    assert rows[6]["healthcare"] == pytest.approx(116141.62, abs=0.02)
    assert "LTC: Sam" in rows[6]["flags"]

    # Row 7 (Alex deceased, Sam 95)
    assert rows[7]["healthcare_medicare"] == pytest.approx(8040.57, abs=0.02)
    assert rows[7]["healthcare_ltc"] == pytest.approx(113908.13, abs=0.02)
    assert rows[7]["healthcare"] == pytest.approx(121948.7, abs=0.02)
    assert "LTC: Sam" in rows[7]["flags"]

    summary = on_data["summary"]
    assert summary["lifetime_medicare_real"] == pytest.approx(82005.84, abs=0.02)
    assert summary["lifetime_ltc_real"] == pytest.approx(424108.22, abs=0.02)
    assert summary["lifetime_healthcare_real"] == pytest.approx(506114.06, abs=0.02)

    # Simultaneous LTC overlap when both spouses share birth_year Y-90 and life_expectancy 95
    overlap_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            healthcare_inflation_pct=5.0,
            retirement_spending_monthly=1000.0,
            ltc_enabled=True,
            ltc_annual_cost=85000.0,
            ltc_duration_years=2,
            people=[
                {
                    "name": "Alex",
                    "birth_year": y - 90,
                    "retirement_age": 65,
                    "life_expectancy": 95,
                    "medicare_monthly": 500.0,
                },
                {
                    "name": "Sam",
                    "birth_year": y - 90,
                    "retirement_age": 65,
                    "life_expectancy": 95,
                    "medicare_monthly": 500.0,
                },
            ],
        ),
    )
    assert overlap_resp.status_code == 200, overlap_resp.text
    overlap_rows = overlap_resp.json()["projection"]
    assert overlap_rows[4]["healthcare_ltc"] == pytest.approx(196796.25, abs=0.02)
    assert "LTC: Alex, Sam" in overlap_rows[4]["flags"]


# ---------------------------------------------------------------------------
# Criterion 4: Guardrails cut living_spending only; zero double-counting
# ---------------------------------------------------------------------------


def test_04_guardrails_cut_living_spending_only_and_no_double_counting(client):
    y = _current_year()
    _add_taxable_brokerage(client, 400_000.0)

    resp = client.post(
        "/api/retirement",
        json=_household_payload(
            taxable_cost_basis_pct=50.0,
            capital_gains_tax_rate_pct=20.0,
            annual_return_pct=0.0,
            inflation_pct=5.0,
            healthcare_inflation_pct=5.0,
            state_tax_rate_pct=0.0,
            return_volatility_pct=0.0,
            retirement_spending_monthly=2000.0,
            guardrail_cut_pct=25.0,
            guardrail_trigger_pct=10.0,
            ltc_enabled=True,
            ltc_annual_cost=85000.0,
            ltc_duration_years=2,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 64,
                    "retirement_age": 64,
                    "life_expectancy": 67,
                    "medicare_monthly": 500.0,
                }
            ],
        ),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    rows = data["projection"]

    # Row 1 (age 65, no guardrail)
    assert rows[1]["living_spending"] == pytest.approx(24000.0, abs=0.02)
    assert rows[1]["healthcare_medicare"] == pytest.approx(6000.0, abs=0.02)
    assert rows[1]["healthcare_ltc"] == pytest.approx(0.0, abs=0.02)
    assert rows[1]["healthcare"] == pytest.approx(6000.0, abs=0.02)
    assert rows[1]["healthcare_real"] == pytest.approx(6000.0, abs=0.02)
    assert rows[1]["need"] == pytest.approx(30000.0, abs=0.02)
    assert rows[1]["taxes"] == pytest.approx(3333.33, abs=0.02)
    assert rows[1]["capital_gains_tax"] == pytest.approx(3333.33, abs=0.02)
    assert rows[1]["total_outflow"] == pytest.approx(33333.33, abs=0.02)

    # Row 2 (age 66, guardrail triggers -> living_spending cut 25%, healthcare uncut)
    assert rows[2]["living_spending"] == pytest.approx(18900.0, abs=0.02)
    assert rows[2]["healthcare_medicare"] == pytest.approx(6300.0, abs=0.02)
    assert rows[2]["healthcare_ltc"] == pytest.approx(89250.0, abs=0.02)
    assert rows[2]["healthcare"] == pytest.approx(95550.0, abs=0.02)
    assert rows[2]["healthcare_real"] == pytest.approx(91000.0, abs=0.02)
    assert rows[2]["need"] == pytest.approx(114450.0, abs=0.02)
    assert rows[2]["taxes"] == pytest.approx(12716.67, abs=0.02)
    assert rows[2]["total_outflow"] == pytest.approx(127166.67, abs=0.02)

    # Row 3 (age 67, guardrail active)
    assert rows[3]["living_spending"] == pytest.approx(19845.0, abs=0.02)
    assert rows[3]["healthcare_medicare"] == pytest.approx(6615.0, abs=0.02)
    assert rows[3]["healthcare_ltc"] == pytest.approx(93712.5, abs=0.02)
    assert rows[3]["healthcare"] == pytest.approx(100327.5, abs=0.02)
    assert rows[3]["healthcare_real"] == pytest.approx(91000.0, abs=0.02)
    assert rows[3]["need"] == pytest.approx(120172.5, abs=0.02)
    assert rows[3]["total_outflow"] == pytest.approx(133525.0, abs=0.02)

    summary = data["summary"]
    assert summary["lifetime_pre_medicare_real"] == pytest.approx(0.0, abs=0.02)
    assert summary["lifetime_medicare_real"] == pytest.approx(18000.0, abs=0.02)
    assert summary["lifetime_ltc_real"] == pytest.approx(170000.0, abs=0.02)
    assert summary["lifetime_healthcare_real"] == pytest.approx(188000.0, abs=0.02)


# ---------------------------------------------------------------------------
# Criterion 5: Unconfigured drawdown and zero-drawdown-years edge cases
# ---------------------------------------------------------------------------


def test_05_unconfigured_drawdown_and_zero_drawdown_years(client):
    y = _current_year()
    _add_taxable_brokerage(client, 500_000.0)

    # Unconfigured drawdown (retirement_spending_monthly: null)
    null_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            retirement_spending_monthly=None,
            ltc_enabled=True,
            ltc_annual_cost=85000.0,
            ltc_duration_years=2,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 64,
                    "retirement_age": 64,
                    "life_expectancy": 68,
                    "medicare_monthly": 500.0,
                }
            ],
        ),
    )
    assert null_resp.status_code == 200, null_resp.text
    null_data = null_resp.json()
    for row in null_data["projection"]:
        assert row["healthcare"] == 0.0
        assert row["healthcare_pre_medicare"] == 0.0
        assert row["healthcare_medicare"] == 0.0
        assert row["healthcare_ltc"] == 0.0
        assert row["healthcare_real"] == 0.0
    assert null_data["summary"]["lifetime_healthcare_real"] == 0.0

    st_null_resp = client.get("/api/retirement/stress-tests")
    assert st_null_resp.status_code == 200, st_null_resp.text
    st_null = st_null_resp.json()
    assert st_null["drawdown_configured"] is False
    assert st_null["scenarios"] == []
    assert st_null["ltc_in_base_plan"] is True
    assert st_null["ltc_scenario"] is None

    # Zero drawdown years (retirement_age == life_expectancy == 65)
    zero_dd_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            retirement_spending_monthly=1000.0,
            ltc_enabled=True,
            ltc_annual_cost=85000.0,
            ltc_duration_years=2,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 60,
                    "retirement_age": 65,
                    "life_expectancy": 65,
                    "medicare_monthly": 500.0,
                }
            ],
        ),
    )
    assert zero_dd_resp.status_code == 200, zero_dd_resp.text
    for row in zero_dd_resp.json()["projection"]:
        assert row["healthcare"] == 0.0

    st_zero_resp = client.get("/api/retirement/stress-tests")
    assert st_zero_resp.status_code == 200, st_zero_resp.text


# ---------------------------------------------------------------------------
# Criterion 6: LTC Stress Test scenario, $0 fallback, and ltc_enabled parity
# ---------------------------------------------------------------------------


def test_06a_stress_tests_ltc_shock_and_zero_cost_fallback(client):
    y = _current_year()
    _add_taxable_brokerage(client, 200_000.0)

    person = {
        "name": "Shaka",
        "birth_year": y - 60,
        "retirement_age": 60,
        "life_expectancy": 65,
        "medicare_monthly": 500.0,
    }

    save_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            retirement_spending_monthly=1000.0,
            guardrail_cut_pct=0.0,
            ltc_enabled=False,
            ltc_annual_cost=85000.0,
            ltc_duration_years=2,
            people=[person],
        ),
    )
    assert save_resp.status_code == 200, save_resp.text

    st_resp = client.get("/api/retirement/stress-tests")
    assert st_resp.status_code == 200, st_resp.text
    st = st_resp.json()

    assert [s["id"] for s in st["scenarios"]] == EXPECTED_SCENARIO_IDS
    assert st["ltc_in_base_plan"] is False
    assert st["ltc_annual_cost_tested"] == 85000.0
    assert st["ltc_duration_years_tested"] == 2

    base = st["base"]
    assert base["ending_balance_real"] == pytest.approx(134000.0, abs=0.02)
    assert base["depletion_year"] is None
    assert base["mc_success_pct"] == 100.0

    ltc = st["ltc_scenario"]
    assert ltc is not None
    assert ltc["id"] == "ltc_shock"
    assert ltc["name"] == "Long-Term Care Shock"
    assert ltc["status"] == "shortfall"
    assert ltc["depletion_year"] == y + 5
    assert ltc["depletion_ages"] == {"Shaka": 65}
    assert ltc["ending_balance_real"] == 0.0
    assert ltc["ending_balance_delta_real"] == pytest.approx(-134000.0, abs=0.02)
    assert ltc["mc_success_pct"] == 0.0
    assert ltc["mc_success_delta_pct"] == -100.0

    # Re-save with ltc_enabled: false and ltc_annual_cost: 0.0 -> falls back to $85,000/yr
    zero_cost_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            retirement_spending_monthly=1000.0,
            guardrail_cut_pct=0.0,
            ltc_enabled=False,
            ltc_annual_cost=0.0,
            ltc_duration_years=2,
            people=[person],
        ),
    )
    assert zero_cost_resp.status_code == 200, zero_cost_resp.text

    st_fallback = client.get("/api/retirement/stress-tests").json()
    assert st_fallback["ltc_annual_cost_tested"] == 85000.0
    assert st_fallback["ltc_scenario"]["ending_balance_delta_real"] == pytest.approx(
        -134000.0, abs=0.02
    )


def test_06b_stress_tests_when_ltc_enabled_in_base_plan_matches_mc_and_is_deterministic(
    client,
):
    y = _current_year()
    _add_taxable_brokerage(client, 300_000.0)

    save_resp = client.post(
        "/api/retirement",
        json=_household_payload(
            annual_return_pct=6.0,
            return_volatility_pct=12.0,
            retirement_spending_monthly=1000.0,
            ltc_enabled=True,
            ltc_annual_cost=85000.0,
            ltc_duration_years=2,
            people=[
                {
                    "name": "Shaka",
                    "birth_year": y - 60,
                    "retirement_age": 60,
                    "life_expectancy": 65,
                    "medicare_monthly": 500.0,
                }
            ],
        ),
    )
    assert save_resp.status_code == 200, save_resp.text

    ret = client.get("/api/retirement").json()
    st1 = client.get("/api/retirement/stress-tests").json()
    st2 = client.get("/api/retirement/stress-tests").json()

    assert st1 == st2
    assert st1["ltc_in_base_plan"] is True
    assert st1["base"]["mc_success_pct"] == ret["monte_carlo"]["success_pct"]
    assert st1["ltc_scenario"]["ending_balance_real"] == st1["base"]["ending_balance_real"]
    assert st1["ltc_scenario"]["ending_balance_delta_real"] == 0.0
    assert st1["ltc_scenario"]["mc_success_delta_pct"] == 0.0


# ---------------------------------------------------------------------------
# Criterion 7: Demo seed database defaults, stress test, and Medicare re-save
# ---------------------------------------------------------------------------


def test_07_demo_seed_defaults_stress_test_and_medicare_resave(client):
    from scripts.seed_demo_db import seed

    y = _current_year()
    seed(client)

    ret_resp = client.get("/api/retirement")
    assert ret_resp.status_code == 200, ret_resp.text
    ret = ret_resp.json()

    assert len(ret["people"]) >= 2
    hh = _get_household_dict(ret)
    assert "annual_return_pct" in hh, list(ret.keys())

    st_resp = client.get("/api/retirement/stress-tests")
    assert st_resp.status_code == 200, st_resp.text
    st = st_resp.json()
    assert [s["id"] for s in st["scenarios"]] == EXPECTED_SCENARIO_IDS

    # Verify re-save payload shape is accepted cleanly by POST /api/retirement
    updated_people = [
        {k: v for k, v in {**p, "medicare_monthly": 500.0}.items() if k != "id"}
        for p in ret["people"]
    ]
    resave_payload = {
        k: v
        for k, v in hh.items()
        if k
        not in {
            "id",
            "people",
            "projection",
            "summary",
            "monte_carlo",
            "accounts",
            "warnings",
        }
    }
    resave_payload["people"] = updated_people

    # Check seeded defaults before re-saving
    for person in ret["people"]:
        assert person["medicare_monthly"] == 0.0
    assert hh["ltc_enabled"] is False
    assert hh["ltc_annual_cost"] == 85000.0
    assert hh["ltc_duration_years"] == 2

    summary = ret["summary"]
    assert summary["lifetime_medicare_real"] == 0.0
    assert summary["lifetime_ltc_real"] == 0.0
    assert summary["lifetime_pre_medicare_real"] > 0.0
    assert summary["lifetime_healthcare_real"] == pytest.approx(
        summary["lifetime_pre_medicare_real"], abs=0.02
    )
    if y == 2026:
        assert summary["lifetime_pre_medicare_real"] == pytest.approx(187379.47, abs=0.02)

    assert st["ltc_in_base_plan"] is False
    assert st["ltc_scenario"] is not None
    assert st["ltc_scenario"]["id"] == "ltc_shock"
    assert st["ltc_scenario"]["ending_balance_delta_real"] < 0.0
    assert st["ltc_scenario"]["mc_success_pct"] < st["base"]["mc_success_pct"]

    resave_resp = client.post("/api/retirement", json=resave_payload)
    assert resave_resp.status_code == 200, resave_resp.text
    resaved = resave_resp.json()

    post_65_drawdown_rows = [
        row
        for row in resaved["projection"]
        if row["phase"] == "drawdown"
        and any(
            65 <= (row["year"] - p["birth_year"]) <= p["life_expectancy"] for p in updated_people
        )
    ]
    assert len(post_65_drawdown_rows) > 0
    for row in post_65_drawdown_rows:
        assert row["healthcare_medicare"] > 0.0

    new_summary = resaved["summary"]
    assert new_summary["lifetime_medicare_real"] > 0.0
    if y == 2026:
        assert new_summary["lifetime_medicare_real"] == pytest.approx(794444.25, abs=0.02)
    assert new_summary["lifetime_healthcare_real"] == pytest.approx(
        round(
            new_summary["lifetime_pre_medicare_real"] + new_summary["lifetime_medicare_real"],
            2,
        ),
        abs=0.02,
    )


# ---------------------------------------------------------------------------
# Criterion 8: GET / HTML, CSS, and JS contract
# ---------------------------------------------------------------------------


def test_08_frontend_html_css_js_contract(client):
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    parser = _SimpleDOMParser()
    parser.feed(html)

    styles = "\n".join(n.text() for n in parser.root.find_all(lambda n: n.tag == "style"))
    scripts = "\n".join(n.text() for n in parser.root.find_all(lambda n: n.tag == "script"))

    # Baseline invariants preserved from #8 and #21:
    assert re.search(r"font-variant-numeric\s*:\s*tabular-nums", styles)
    tab_ret = parser.by_id.get("tab-retirement")
    assert tab_ret is not None
    stress_card = parser.by_id.get("ret-stress-card")
    assert stress_card is not None
    for chart_id in ("retirement-income-tax-chart", "retirement-stress-chart"):
        chart_node = parser.by_id.get(chart_id)
        assert chart_node is not None
        assert chart_node.has_ancestor(
            lambda n: (
                "chart-scroll-inner" in n.classes
                and n.has_ancestor(lambda p: "chart-scroll-wrap" in p.classes)
            )
        )
    year_tables = parser.root.find_all(lambda n: "ret-year-table" in n.classes)
    assert len(year_tables) >= 1
    person_fields_match = re.search(
        r"PERSON_FIELDS\s*=\s*\[(.*?)\]\s*;",
        scripts,
        flags=re.DOTALL,
    )
    assert person_fields_match is not None
    assert "formatWholeMoney" in scripts
    assert "formatCompactMoney" in scripts
    assert "\u2212$" not in html
    assert "$\u2212" not in html
    assert not re.search(r"\$\$\{[^}]*toFixed\(2\)", scripts)

    # 1. Headline KPI row includes .ret-kpi-row with #ret-lifetime-healthcare and
    #    #ret-lifetime-healthcare-sub inside a .stat-box (inheriting tabular-nums).
    kpi_rows = parser.root.find_all(lambda n: "ret-kpi-row" in n.classes)
    assert len(kpi_rows) == 1
    val_node = parser.by_id.get("ret-lifetime-healthcare")
    sub_node = parser.by_id.get("ret-lifetime-healthcare-sub")
    assert val_node is not None
    assert sub_node is not None
    assert val_node.has_ancestor(lambda n: "stat-box" in n.classes)
    assert sub_node.has_ancestor(lambda n: "stat-box" in n.classes)
    assert val_node.has_ancestor(lambda n: "ret-kpi-row" in n.classes)
    assert sub_node.has_ancestor(lambda n: "ret-kpi-row" in n.classes)
    assert val_node.has_ancestor(lambda n: n.id == "tab-retirement")
    assert ".ret-kpi-row" in styles

    # 2. PERSON_FIELDS includes medicare_monthly, and unconfigured person cards default to 500.
    assert "medicare_monthly" in person_fields_match.group(1)
    has_direct_500 = bool(
        re.search(
            r"medicare_monthly[\s\S]{0,300}\b500\b|\b500\b[\s\S]{0,300}medicare_monthly",
            scripts,
        )
    )
    has_const_500 = bool(
        re.search(r"DEFAULT_MEDICARE_MONTHLY\s*=\s*500\b", scripts)
        and re.search(r"medicare_monthly[\s\S]{0,300}DEFAULT_MEDICARE_MONTHLY", scripts)
    )
    assert has_direct_500 or has_const_500

    # 3. Household form includes #ret-ltc-enabled (checkbox, unchecked by default),
    #    #ret-ltc-annual-cost (value="85000"), and #ret-ltc-duration-years (value="2").
    ltc_toggle = parser.by_id.get("ret-ltc-enabled")
    assert ltc_toggle is not None
    assert ltc_toggle.tag == "input"
    assert ltc_toggle.attrs.get("type") == "checkbox"
    assert "checked" not in ltc_toggle.attrs
    assert ltc_toggle.has_ancestor(lambda n: n.id == "tab-retirement")

    ltc_cost = parser.by_id.get("ret-ltc-annual-cost")
    assert ltc_cost is not None
    assert ltc_cost.tag == "input"
    assert ltc_cost.attrs.get("value") == "85000"
    assert ltc_cost.has_ancestor(lambda n: n.id == "tab-retirement")

    ltc_dur = parser.by_id.get("ret-ltc-duration-years")
    assert ltc_dur is not None
    assert ltc_dur.tag == "input"
    assert ltc_dur.attrs.get("value") == "2"
    assert ltc_dur.has_ancestor(lambda n: n.id == "tab-retirement")

    # 4. .ret-year-table headers include "Living spending" and "Healthcare"
    #    (replacing "Health ins. (in spending)").
    th_texts = [
        " ".join(th.text().split()) for th in year_tables[0].find_all(lambda n: n.tag == "th")
    ]
    assert "Living spending" in th_texts
    assert "Healthcare" in th_texts
    assert "Health ins. (in spending)" not in th_texts
    assert "Health ins. (in spending)" not in html

    # 5. #ret-stress-card contains #ret-stress-ltc-card.
    stress_ltc_card = parser.by_id.get("ret-stress-ltc-card")
    assert stress_ltc_card is not None
    assert stress_ltc_card.has_ancestor(lambda n: n.id == "ret-stress-card")
