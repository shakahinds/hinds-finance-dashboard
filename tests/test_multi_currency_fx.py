"""Unit and integration tests for Spec 007 multi-currency FX helpers and edge cases."""

from __future__ import annotations

import http.client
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


def test_fetch_fx_rates_handles_http_client_exception(client, monkeypatch):
    def _raise_http_exc(*args, **kwargs):
        raise http.client.RemoteDisconnected("remote end closed connection")

    monkeypatch.setattr(main_mod, "_fetch_remote_fx_rates", _raise_http_exc)
    resp = client.post("/api/fx-rates/fetch")
    assert resp.status_code == 503, resp.text
    assert "detail" in resp.json()


def test_networth_trackers_convert_foreign_cash_and_debt_to_usd(client):
    """Emergency Fund and Debt Paydown trackers convert foreign cash/debt balances to USD."""
    assert client.put("/api/fx-rates/HKD", json={"rate_to_usd": 0.128}).status_code == 200
    assert client.put("/api/fx-rates/JPY", json={"rate_to_usd": 0.0065}).status_code == 200

    us_checking = client.post(
        "/api/accounts", json={"name": "US Checking", "type": "checking", "currency": "USD"}
    ).json()
    hk_savings = client.post(
        "/api/accounts", json={"name": "HK Savings", "type": "savings", "currency": "HKD"}
    ).json()
    us_loan = client.post(
        "/api/accounts", json={"name": "US Loan", "type": "loan", "currency": "USD"}
    ).json()
    jp_loan = client.post(
        "/api/accounts", json={"name": "JP Loan", "type": "loan", "currency": "JPY"}
    ).json()
    hk_card = client.post(
        "/api/accounts", json={"name": "HK Credit Card", "type": "credit", "currency": "HKD"}
    ).json()

    for aid, month, bal in [
        (us_checking["id"], "2026-01", 10000.0),
        (us_checking["id"], "2026-02", 12000.0),
        (hk_savings["id"], "2026-01", 50000.0),
        (hk_savings["id"], "2026-02", 60000.0),
        (us_loan["id"], "2026-01", 3000.0),
        (us_loan["id"], "2026-02", 2500.0),
        (jp_loan["id"], "2026-01", 1000000.0),
        (jp_loan["id"], "2026-02", 800000.0),
        (hk_card["id"], "2026-01", -10000.0),
        (hk_card["id"], "2026-02", -5000.0),
    ]:
        r = client.post("/api/networth", json={"account_id": aid, "month": month, "balance": bal})
        assert r.status_code == 200, r.text

    # Turn on credit cards and set a $1,000/mo USD payment override on JP Loan.
    assert (
        client.patch(
            "/api/networth/trackers/settings", json={"include_credit_cards": True}
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/networth/trackers/debts/{jp_loan['id']}",
            json={"apr_pct": 0.0, "monthly_payment": 1000.0},
        ).status_code
        == 200
    )

    resp = client.get("/api/networth/trackers")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    ef = data["emergency_fund"]
    assert ef["cash_balance"] == 19680.0
    assert ef["history"] == [
        {"month": "2026-01", "cash_balance": 16400.0},
        {"month": "2026-02", "cash_balance": 19680.0},
    ]
    ef_by_name = {a["account_name"]: a for a in ef["accounts"]}
    assert ef_by_name["HK Savings"]["currency"] == "HKD"
    assert ef_by_name["HK Savings"]["fx_rate_to_usd"] == 0.128
    assert ef_by_name["HK Savings"]["native_balance"] == 60000.0
    assert ef_by_name["HK Savings"]["balance"] == 7680.0

    dp = data["debt_paydown"]
    assert dp["total_debt"] == 8340.0
    debts_by_name = {d["account_name"]: d for d in dp["debts"]}
    jp = debts_by_name["JP Loan"]
    assert jp["currency"] == "JPY"
    assert jp["fx_rate_to_usd"] == 0.0065
    assert jp["native_balance"] == 800000.0
    assert jp["current_balance"] == 5200.0
    assert jp["observed_monthly_reduction"] == 1300.0
    assert jp["history"] == [
        {"month": "2026-01", "balance": 6500.0},
        {"month": "2026-02", "balance": 5200.0},
    ]
    assert jp["months_to_payoff"] == 6

    hk = debts_by_name["HK Credit Card"]
    assert hk["currency"] == "HKD"
    assert hk["fx_rate_to_usd"] == 0.128
    assert hk["native_balance"] == 5000.0
    assert hk["current_balance"] == 640.0

    # Updating HKD rate recalculates tracker totals immediately.
    assert client.put("/api/fx-rates/HKD", json={"rate_to_usd": 0.13}).status_code == 200
    updated = client.get("/api/networth/trackers").json()
    assert updated["emergency_fund"]["cash_balance"] == 19800.0
    assert updated["debt_paydown"]["total_debt"] == 8350.0


def test_recurring_charges_convert_foreign_currency_to_usd(client):
    """Recurring detection converts foreign charges to USD before totals and price-change checks."""
    assert client.put("/api/fx-rates/HKD", json={"rate_to_usd": 0.128}).status_code == 200
    hk_card = client.post(
        "/api/accounts", json={"name": "HK Card", "type": "credit", "currency": "HKD"}
    ).json()

    # 3 monthly charges of 100 HKD = $12.80 USD each -> monthly_equivalent 12.80, yearly 153.60.
    for d in ("2026-01-15", "2026-02-15", "2026-03-15"):
        r = client.post(
            "/api/transactions",
            json={
                "account_id": hk_card["id"],
                "date": d,
                "description": "HK STREAMING",
                "amount": 100.0,
                "category": "Subscriptions",
            },
        )
        assert r.status_code == 200, r.text

    resp = client.get("/api/spending/recurring")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["total_monthly_equivalent"] == 12.8
    assert data["total_yearly_cost"] == 153.6
    series = next(s for s in data["series"] if "HK STREAMING" in s["merchant_name"].upper())
    assert series["latest_amount"] == 12.8
    assert series["annualized_cost"] == 153.6


def test_checkin_converts_foreign_latest_balance_to_usd(client):
    """Monthly Check-In converts foreign-currency latest_balance snapshots to USD."""
    assert client.put("/api/fx-rates/HKD", json={"rate_to_usd": 0.128}).status_code == 200
    hk_savings = client.post(
        "/api/accounts", json={"name": "HK Savings", "type": "savings", "currency": "HKD"}
    ).json()
    hk_card = client.post(
        "/api/accounts", json={"name": "HK Card", "type": "credit", "currency": "HKD"}
    ).json()

    assert (
        client.post(
            "/api/networth",
            json={"account_id": hk_savings["id"], "month": "2026-02", "balance": 60000.0},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/networth",
            json={"account_id": hk_card["id"], "month": "2026-02", "balance": -5000.0},
        ).status_code
        == 200
    )

    resp = client.get("/api/checkin", params={"month": "2026-02"})
    assert resp.status_code == 200, resp.text
    by_name = {a["account_name"]: a for a in resp.json()["accounts"]}
    assert by_name["HK Savings"]["latest_balance"] == 7680.0
    assert by_name["HK Card"]["latest_balance"] == 640.0
