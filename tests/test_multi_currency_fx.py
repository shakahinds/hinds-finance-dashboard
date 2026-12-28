"""Unit and integration tests for Spec 007 multi-currency FX helpers and edge cases."""

from __future__ import annotations

import io
import json
from datetime import datetime, timezone

import pytest

import backend.main as main_mod


class _FakeHttpResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_fetch_remote_fx_rates_parses_and_filters_payload(monkeypatch):
    payload = {
        "result": "success",
        "rates": {
            "USD": 1,
            "HKD": 7.8,
            "EUR": 0.9,
            "BAD": "not-a-number",
            "BOOL": True,
            "ZERO": 0,
            "NEG": -2.5,
            "12A": 5.0,
            "LONG": 1.2,
        },
    }

    def _fake_urlopen(req, timeout=10.0):
        assert req.full_url == main_mod._FX_REMOTE_URL
        return _FakeHttpResp(json.dumps(payload).encode("utf-8"))

    monkeypatch.setattr(main_mod.urllib.request, "urlopen", _fake_urlopen)
    parsed = main_mod._fetch_remote_fx_rates(timeout=5.0)
    assert parsed["USD"] == 1.0
    assert parsed["HKD"] == round(1.0 / 7.8, 8)
    assert parsed["EUR"] == round(1.0 / 0.9, 8)
    for ignored in ("BAD", "BOOL", "ZERO", "NEG", "12A", "LONG"):
        assert ignored not in parsed


def test_fetch_remote_fx_rates_rejects_unexpected_payload(monkeypatch):
    def _fake_urlopen(req, timeout=10.0):
        return _FakeHttpResp(json.dumps({"result": "error"}).encode("utf-8"))

    monkeypatch.setattr(main_mod.urllib.request, "urlopen", _fake_urlopen)
    with pytest.raises(ValueError):
        main_mod._fetch_remote_fx_rates()


def test_fetch_fx_rates_skips_non_positive_and_missing_remote_values(client, monkeypatch):
    monkeypatch.setattr(
        main_mod,
        "_fetch_remote_fx_rates",
        lambda *args, **kwargs: {"HKD": 0.129, "EUR": 0.0, "GBP": -1.2, "JPY": "bad"},
    )
    resp = client.post("/api/fx-rates/fetch")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["updated"] == ["HKD"]
    assert {"EUR", "GBP", "JPY"}.issubset(set(body["skipped"]))


def test_foreign_retirement_sources_and_rsu_vests_rollup_in_usd(client, db_conn):
    """Covers foreign retirement contribution sources and RSU vests with committed DB rows."""
    year = datetime.now(timezone.utc).year
    for code, rate in [("HKD", 0.128), ("EUR", 1.10), ("TWD", 0.031), ("GBP", 1.25)]:
        assert client.put(f"/api/fx-rates/{code}", json={"rate_to_usd": rate}).status_code == 200

    tw_ret = client.post(
        "/api/accounts",
        json={
            "name": "TW Retirement",
            "type": "retirement",
            "currency": "TWD",
            "owner": "Alex",
            "tax_treatment": "pretax",
        },
    ).json()
    eu_brok = client.post(
        "/api/accounts",
        json={
            "name": "EU Brokerage",
            "type": "investment",
            "currency": "EUR",
            "owner": "Alex",
            "tax_treatment": "taxable",
        },
    ).json()
    uk_pension = client.post(
        "/api/accounts",
        json={
            "name": "UK Pension",
            "type": "retirement",
            "currency": "GBP",
            "owner": "Alex",
            "tax_treatment": "pretax",
        },
    ).json()
    hk_rsu = client.post(
        "/api/accounts",
        json={
            "name": "HK RSU Plan",
            "type": "investment",
            "currency": "HKD",
            "owner": "Alex",
            "tax_treatment": "taxable",
        },
    ).json()

    for aid, bal in [
        (tw_ret["id"], 1100000.0),
        (eu_brok["id"], 25000.0),
        (uk_pension["id"], 10000.0),
    ]:
        resp = client.post(
            "/api/networth", json={"account_id": aid, "month": "2026-02", "balance": bal}
        )
        assert resp.status_code == 200, resp.text

    db_conn.execute(
        "INSERT INTO retirement_contribution_sources (account_id, month, source_name, tax_bucket, balance) "
        "VALUES (?, '2026-02', 'Pre-tax', 'pretax', 8000.0)",
        (uk_pension["id"],),
    )
    db_conn.execute(
        "INSERT INTO retirement_contribution_sources (account_id, month, source_name, tax_bucket, balance) "
        "VALUES (?, '2026-02', 'Roth', 'roth', 2000.0)",
        (uk_pension["id"],),
    )
    db_conn.execute(
        "INSERT INTO equity_grants (account_id, award_year, grant_price, vested_quantity, "
        "unvested_quantity, current_value, next_vest_date, as_of_date) "
        "VALUES (?, 2025, 100.0, 0.0, 100.0, 100000.0, ?, '2026-02-28')",
        (hk_rsu["id"], f"{year + 1}-03-15"),
    )
    db_conn.commit()

    ra = client.get("/api/retirement/accounts").json()
    assert ra["pretax_total"] == 44100.0
    assert ra["roth_total"] == 2500.0
    assert ra["taxable_investable_total"] == 27500.0

    pr = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 2000.0,
            "people": [
                {
                    "name": "Alex",
                    "birth_year": year - 50,
                    "retirement_age": 60,
                    "life_expectancy": 85,
                }
            ],
        },
    ).json()
    assert pr["current_balance"] == 74100.0
    assert {"year": year + 1, "value": 12800.0} in pr["rsu_vests"]

    stress = client.get("/api/retirement/stress-tests").json()
    assert stress["drawdown_configured"] is True
    assert stress["base"]["trajectory"][0]["balance"] == 74100.0
