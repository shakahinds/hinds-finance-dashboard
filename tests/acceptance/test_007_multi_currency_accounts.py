"""Acceptance tests for Spec 007: Multi-currency accounts.

Covers API and migration criteria 1 through 11 of specs/007-multi-currency-accounts.md
through the HTTP API client fixture.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import URLError

import pytest

import backend.database as database
import backend.main as main_mod

TEST_PIN = "test-pin-1234"

EXPECTED_BUILTIN_CURRENCIES = [
    "USD",
    "HKD",
    "EUR",
    "GBP",
    "CAD",
    "AUD",
    "JPY",
    "SGD",
    "CHF",
]


def _assert_utc_iso8601(value: object) -> datetime:
    assert isinstance(value, str) and value.strip(), f"Expected ISO timestamp string, got {value!r}"
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    parsed = datetime.fromisoformat(normalized)
    assert parsed.tzinfo is not None, f"Expected timezone-aware UTC timestamp, got {value!r}"
    assert parsed.utcoffset() == timedelta(0), f"Expected UTC offset 0, got {value!r}"
    return parsed


def _month(months_ago: int) -> str:
    today = date.today()
    year, month = divmod(today.year * 12 + today.month - 1 - months_ago, 12)
    return f"{year:04d}-{month + 1:02d}"


def _parse_csv_rows(csv_text: str) -> tuple[list[str] | None, list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(csv_text, newline=""))
    rows = list(reader)
    return list(reader.fieldnames) if reader.fieldnames is not None else None, rows


def _put_fx_rate(client, currency: str, rate_to_usd: float) -> dict:
    resp = client.put(f"/api/fx-rates/{currency}", json={"rate_to_usd": rate_to_usd})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _create_account(client, name: str, acct_type: str, **extra) -> dict:
    resp = client.post("/api/accounts", json={"name": name, "type": acct_type, **extra})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def _post_snapshot(client, account_id: int, month: str, balance: float) -> dict:
    resp = client.post(
        "/api/networth",
        json={"account_id": account_id, "month": month, "balance": balance},
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def _post_transaction(
    client,
    account_id: int,
    tx_date: str,
    description: str,
    amount: float,
    category: str | None = None,
) -> dict:
    payload: dict[str, object] = {
        "account_id": account_id,
        "date": tx_date,
        "description": description,
        "amount": amount,
    }
    if category is not None:
        payload["category"] = category
    resp = client.post("/api/transactions", json=payload)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def _seed_multi_currency_household(
    client,
    *,
    with_snapshots: bool = True,
    with_transactions: bool = True,
    with_budget: bool = False,
) -> dict:
    """Create the Multi-Currency Household defined in Spec 007 Test setup."""
    for code, rate in [
        ("HKD", 0.128),
        ("EUR", 1.10),
        ("JPY", 0.0065),
        ("TWD", 0.031),
    ]:
        _put_fx_rate(client, code, rate)

    accounts: dict[str, dict] = {}
    for name, acct_type, currency, tax_treatment in [
        ("US Checking", "checking", "USD", "n/a"),
        ("HK Savings", "savings", "HKD", "n/a"),
        ("EU Brokerage", "investment", "EUR", "taxable"),
        ("TW Retirement", "retirement", "TWD", "pretax"),
        ("HK Credit Card", "credit", "HKD", "n/a"),
        ("JP Loan", "loan", "JPY", "n/a"),
    ]:
        accounts[name] = _create_account(
            client,
            name,
            acct_type,
            currency=currency,
            owner="Alex",
            tax_treatment=tax_treatment,
        )

    snapshots: dict[tuple[str, str], dict] = {}
    if with_snapshots:
        for month, month_balances in [
            (
                "2026-01",
                [
                    ("US Checking", 10000.0),
                    ("HK Savings", 50000.0),
                    ("EU Brokerage", 20000.0),
                    ("TW Retirement", 1000000.0),
                    ("HK Credit Card", -10000.0),
                    ("JP Loan", 1000000.0),
                ],
            ),
            (
                "2026-02",
                [
                    ("US Checking", 12000.0),
                    ("HK Savings", 60000.0),
                    ("EU Brokerage", 25000.0),
                    ("TW Retirement", 1100000.0),
                    ("HK Credit Card", -5000.0),
                    ("JP Loan", 800000.0),
                ],
            ),
        ]:
            for acct_name, bal in month_balances:
                snapshots[(month, acct_name)] = _post_snapshot(
                    client, accounts[acct_name]["id"], month, bal
                )

    transactions: dict[str, dict] = {}
    if with_transactions:
        for acct_name, tx_date, desc, amount, category in [
            ("US Checking", "2026-02-01", "Payroll", 5000.0, "Income"),
            ("US Checking", "2026-02-05", "US Market", -200.0, "Groceries"),
            ("HK Savings", "2026-02-02", "HK Bonus", 10000.0, "Income"),
            ("HK Credit Card", "2026-02-06", "Wellcome HK", 1000.0, "Groceries"),
            ("HK Credit Card", "2026-02-10", "HK Cafe", 500.0, "Dining"),
            ("HK Credit Card", "2026-02-12", "Wellcome Refund", -250.0, "Groceries"),
            ("HK Credit Card", "2026-02-15", "PAYMENT THANK YOU", -1250.0, "Transfer"),
        ]:
            transactions[desc] = _post_transaction(
                client, accounts[acct_name]["id"], tx_date, desc, amount, category
            )

    if with_budget:
        cats_resp = client.get("/api/categories")
        assert cats_resp.status_code == 200, cats_resp.text
        groceries_id = next(c["id"] for c in cats_resp.json() if c["name"] == "Groceries")
        b_resp = client.post(
            "/api/budgets",
            json={"category_id": groceries_id, "month": "2026-02", "amount": 250.0},
        )
        assert b_resp.status_code in (200, 201), b_resp.text

    return {
        "accounts": accounts,
        "snapshots": snapshots,
        "transactions": transactions,
    }


def test_007_criterion_1_fx_rates_auth_and_fresh_defaults(client):
    """Criterion 1: Fresh DB seeds 9 built-in FX rates in canonical order; signed-out returns 401."""
    resp = client.get("/api/fx-rates")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["base_currency"] == "USD"
    assert body["builtin_currencies"] == EXPECTED_BUILTIN_CURRENCIES

    rates = body["rates"]
    assert [r["currency"] for r in rates] == EXPECTED_BUILTIN_CURRENCIES

    for entry in rates:
        assert isinstance(entry["rate_to_usd"], (int, float))
        assert entry["rate_to_usd"] > 0
        assert entry["source"] == "default"
        assert entry["is_builtin"] is True
        assert entry["account_count"] == 0
        _assert_utc_iso8601(entry["updated_at"])

    by_code = {r["currency"]: r for r in rates}
    assert by_code["USD"]["rate_to_usd"] == 1.0
    assert 0 < by_code["JPY"]["rate_to_usd"] < 0.01

    client.cookies.clear()
    assert client.get("/api/fx-rates").status_code == 401
    assert client.put("/api/fx-rates/HKD", json={"rate_to_usd": 0.13}).status_code == 401
    assert client.delete("/api/fx-rates/HKD").status_code == 401
    assert client.post("/api/fx-rates/fetch").status_code == 401


def test_007_criterion_2_fx_rates_put_and_delete_lifecycle(client):
    """Criterion 2: Manual rate upsert, custom currency ordering/deletion, and validation errors."""
    hkd_put = client.put("/api/fx-rates/hkd", json={"rate_to_usd": 0.13})
    assert hkd_put.status_code == 200, hkd_put.text
    hkd_body = hkd_put.json()
    assert hkd_body["currency"] == "HKD"
    assert hkd_body["rate_to_usd"] == 0.13
    assert hkd_body["source"] == "manual"
    assert hkd_body["is_builtin"] is True
    _assert_utc_iso8601(hkd_body["updated_at"])

    twd_put = client.put("/api/fx-rates/twd", json={"rate_to_usd": 0.031})
    assert twd_put.status_code == 200, twd_put.text
    twd_body = twd_put.json()
    assert twd_body["currency"] == "TWD"
    assert twd_body["rate_to_usd"] == 0.031
    assert twd_body["source"] == "manual"
    assert twd_body["is_builtin"] is False
    _assert_utc_iso8601(twd_body["updated_at"])

    # Additional custom currencies verify alphabetical ordering after built-ins and high precision.
    assert client.put("/api/fx-rates/vnd", json={"rate_to_usd": 0.00004}).status_code == 200
    assert client.put("/api/fx-rates/aed", json={"rate_to_usd": 0.2723}).status_code == 200

    list_resp = client.get("/api/fx-rates")
    assert list_resp.status_code == 200, list_resp.text
    listed_rates = list_resp.json()["rates"]
    assert [r["currency"] for r in listed_rates] == [
        *EXPECTED_BUILTIN_CURRENCIES,
        "AED",
        "TWD",
        "VND",
    ]
    by_code = {r["currency"]: r for r in listed_rates}
    assert by_code["HKD"]["rate_to_usd"] == 0.13
    assert by_code["HKD"]["source"] == "manual"
    assert by_code["TWD"]["rate_to_usd"] == 0.031
    assert by_code["TWD"]["is_builtin"] is False
    assert by_code["VND"]["rate_to_usd"] == pytest.approx(0.00004, abs=1e-9)

    # Disallowed USD edits and malformed currency codes -> 400.
    assert client.put("/api/fx-rates/USD", json={"rate_to_usd": 1.5}).status_code == 400
    assert client.put("/api/fx-rates/usd", json={"rate_to_usd": 1.0}).status_code == 400
    for bad_code in ("US", "EURO", "12A"):
        assert client.put(f"/api/fx-rates/{bad_code}", json={"rate_to_usd": 0.5}).status_code == 400
        assert client.delete(f"/api/fx-rates/{bad_code}").status_code == 400

    # Non-positive rate values -> 422.
    for bad_rate in (0, -0.5):
        assert client.put("/api/fx-rates/HKD", json={"rate_to_usd": bad_rate}).status_code == 422

    # Built-in currencies cannot be deleted -> 400.
    assert client.delete("/api/fx-rates/USD").status_code == 400
    assert client.delete("/api/fx-rates/HKD").status_code == 400

    # Custom currency referenced by an account cannot be deleted -> 400.
    twd_acct = _create_account(client, "TW Checking", "checking", currency="TWD")
    assert client.delete("/api/fx-rates/TWD").status_code == 400

    # Once no account uses TWD, DELETE succeeds -> 200, and repeating DELETE -> 404.
    del_acct_resp = client.delete(f"/api/accounts/{twd_acct['id']}")
    assert del_acct_resp.status_code == 200, del_acct_resp.text

    del_twd = client.delete("/api/fx-rates/twd")
    assert del_twd.status_code == 200, del_twd.text
    assert del_twd.json() == {"status": "ok", "currency": "TWD"}

    assert client.delete("/api/fx-rates/TWD").status_code == 404


def test_007_criterion_3_fx_rates_fetch_success_and_offline_error(client, monkeypatch):
    """Criterion 3: POST /api/fx-rates/fetch updates tracked non-USD rates and returns 503 offline."""
    _put_fx_rate(client, "TWD", 0.031)
    before_fetch = {r["currency"]: r for r in client.get("/api/fx-rates").json()["rates"]}

    monkeypatch.setattr(
        main_mod,
        "_fetch_remote_fx_rates",
        lambda *args, **kwargs: {"HKD": 0.129, "EUR": 1.1, "TWD": 0.032, "BRL": 0.2},
        raising=False,
    )

    fetch_resp = client.post("/api/fx-rates/fetch")
    assert fetch_resp.status_code == 200, fetch_resp.text
    assert hasattr(main_mod, "_fetch_remote_fx_rates")
    body = fetch_resp.json()

    assert body["base_currency"] == "USD"
    _assert_utc_iso8601(body["fetched_at"])
    assert set(body["updated"]) == {"HKD", "EUR", "TWD"}
    assert {"GBP", "CAD", "AUD", "JPY", "SGD", "CHF"}.issubset(set(body["skipped"]))
    assert set(body["skipped"]).isdisjoint({"USD", "HKD", "EUR", "TWD", "BRL"})

    for rates_list in (body["rates"], client.get("/api/fx-rates").json()["rates"]):
        by_code = {r["currency"]: r for r in rates_list}
        assert "BRL" not in by_code
        assert by_code["USD"]["rate_to_usd"] == 1.0
        assert by_code["USD"]["source"] == "default"
        for code, expected_rate in [("HKD", 0.129), ("EUR", 1.1), ("TWD", 0.032)]:
            assert by_code[code]["rate_to_usd"] == expected_rate
            assert by_code[code]["source"] == "fetched"
            _assert_utc_iso8601(by_code[code]["updated_at"])
        for untouched in ("GBP", "CAD", "AUD", "JPY", "SGD", "CHF"):
            assert by_code[untouched]["rate_to_usd"] == before_fetch[untouched]["rate_to_usd"]
            assert by_code[untouched]["source"] == "default"

    # Simulate offline / network failure -> 503 without mutating existing rows.
    snapshot_before_error = client.get("/api/fx-rates").json()["rates"]

    def _raise_offline(*args, **kwargs):
        raise URLError("temporary name resolution failure")

    monkeypatch.setattr(main_mod, "_fetch_remote_fx_rates", _raise_offline, raising=False)

    err_resp = client.post("/api/fx-rates/fetch")
    assert err_resp.status_code == 503, err_resp.text
    err_detail = err_resp.json().get("detail")
    assert isinstance(err_detail, str) and err_detail.strip()

    assert client.get("/api/fx-rates").json()["rates"] == snapshot_before_error


def test_007_criterion_4_account_currency_crud_validation_and_counts(client):
    """Criterion 4: Account currency defaults, normalization, configured-rate check, PATCH, and counts."""
    default_acct = _create_account(client, "Default Checking", "checking")
    assert default_acct.get("currency") == "USD"

    all_accts = client.get("/api/accounts")
    assert all_accts.status_code == 200, all_accts.text
    assert (
        next(a for a in all_accts.json() if a["id"] == default_acct["id"]).get("currency") == "USD"
    )

    missing_snap = client.get("/api/accounts/missing-snapshot")
    assert missing_snap.status_code == 200, missing_snap.text
    assert (
        next(a for a in missing_snap.json() if a["id"] == default_acct["id"]).get("currency")
        == "USD"
    )

    hk_acct = _create_account(client, "HK Savings", "savings", currency="  hkd  ")
    assert hk_acct.get("currency") == "HKD"

    # Unconfigured custom 3-letter currency rejected on POST and PATCH before FX rate exists.
    assert (
        client.post(
            "/api/accounts",
            json={"name": "TW Account", "type": "savings", "currency": "TWD"},
        ).status_code
        == 400
    )
    assert (
        client.patch(f"/api/accounts/{default_acct['id']}", json={"currency": "TWD"}).status_code
        == 400
    )

    _put_fx_rate(client, "TWD", 0.031)
    tw_acct = _create_account(client, "TW Account", "savings", currency="twd")
    assert tw_acct.get("currency") == "TWD"

    # Invalid currency codes on POST or PATCH, and explicit null on PATCH -> 400.
    for bad_code in ("US", "EURO", "123", ""):
        assert (
            client.post(
                "/api/accounts",
                json={"name": "Bad Currency", "type": "checking", "currency": bad_code},
            ).status_code
            == 400
        )
        assert (
            client.patch(
                f"/api/accounts/{default_acct['id']}",
                json={"currency": bad_code},
            ).status_code
            == 400
        )
    assert (
        client.patch(f"/api/accounts/{default_acct['id']}", json={"currency": None}).status_code
        == 400
    )

    # PATCH without currency preserves existing currency.
    owner_patch = client.patch(f"/api/accounts/{hk_acct['id']}", json={"owner": "Alex"})
    assert owner_patch.status_code == 200, owner_patch.text
    assert owner_patch.json().get("currency") == "HKD"

    # Verify account_count before and after PATCHing default_acct from USD -> EUR.
    counts_before = {
        r["currency"]: r["account_count"] for r in client.get("/api/fx-rates").json()["rates"]
    }
    assert counts_before["USD"] == 1
    assert counts_before["HKD"] == 1
    assert counts_before["TWD"] == 1
    assert counts_before["EUR"] == 0

    eur_patch = client.patch(f"/api/accounts/{default_acct['id']}", json={"currency": "eur"})
    assert eur_patch.status_code == 200, eur_patch.text
    assert eur_patch.json().get("currency") == "EUR"

    counts_after = {
        r["currency"]: r["account_count"] for r in client.get("/api/fx-rates").json()["rates"]
    }
    assert counts_after["USD"] == 0
    assert counts_after["EUR"] == 1
    assert counts_after["HKD"] == 1
    assert counts_after["TWD"] == 1


def test_007_criterion_5_networth_and_home_usd_rollup_and_live_fx_update(client):
    """Criterion 5: Net Worth and Home convert assets/liabilities to USD and react to FX edits."""
    seeded = _seed_multi_currency_household(
        client,
        with_snapshots=True,
        with_transactions=False,
    )

    hk_snap_out = seeded["snapshots"][("2026-02", "HK Savings")]
    assert hk_snap_out.get("currency") == "HKD"
    assert hk_snap_out.get("balance") == 60000.0
    assert hk_snap_out.get("balance_usd") == 7680.0

    nw_resp = client.get("/api/networth", params={"start_month": "2026-01", "end_month": "2026-02"})
    assert nw_resp.status_code == 200, nw_resp.text
    nw = nw_resp.json()

    assert nw["totals"] == {
        "assets": 81280.0,
        "liabilities": 5840.0,
        "net_worth": 75440.0,
    }

    groups_by_key = {g["key"]: g["total"] for g in nw["asset_groups"]}
    assert groups_by_key == {
        "cash": 19680.0,
        "investments": 27500.0,
        "retirement": 34100.0,
    }
    assert sum(g["total"] for g in nw["asset_groups"]) == 81280.0

    change = nw["change"]
    assert change["start_assets"] == 69400.0
    assert change["start_liabilities"] == 7780.0
    assert change["start_net_worth"] == 61620.0
    assert change["assets_change"] == 11880.0
    assert change["liabilities_change"] == -1940.0
    assert change["net_worth_change"] == 13820.0

    assert nw["net_worth_by_month"] == [
        {"month": "2026-01", "net_worth": 61620.0},
        {"month": "2026-02", "net_worth": 75440.0},
    ]

    for snap in nw["snapshots"]:
        assert {"currency", "balance_usd", "fx_rate_to_usd"}.issubset(snap.keys())

    accts_by_name = {a["account_name"]: a for a in nw["accounts"]}
    for acct_row in nw["accounts"]:
        assert {
            "currency",
            "fx_rate_to_usd",
            "native_balance",
            "native_start_balance",
            "native_change_amount",
            "balance",
            "start_balance",
            "change_amount",
        }.issubset(acct_row.keys())

    hk_savings = accts_by_name["HK Savings"]
    assert hk_savings["currency"] == "HKD"
    assert hk_savings["fx_rate_to_usd"] == 0.128
    assert hk_savings["native_balance"] == 60000.0
    assert hk_savings["balance"] == 7680.0
    assert hk_savings["native_start_balance"] == 50000.0
    assert hk_savings["start_balance"] == 6400.0
    assert hk_savings["native_change_amount"] == 10000.0
    assert hk_savings["change_amount"] == 1280.0

    hk_card = accts_by_name["HK Credit Card"]
    assert hk_card["currency"] == "HKD"
    assert hk_card["fx_rate_to_usd"] == 0.128
    assert hk_card["native_balance"] == 5000.0
    assert hk_card["balance"] == 640.0
    assert hk_card["native_start_balance"] == 10000.0
    assert hk_card["start_balance"] == 1280.0
    assert hk_card["native_change_amount"] == -5000.0
    assert hk_card["change_amount"] == -640.0

    jp_loan = accts_by_name["JP Loan"]
    assert jp_loan["currency"] == "JPY"
    assert jp_loan["fx_rate_to_usd"] == 0.0065
    assert jp_loan["native_balance"] == 800000.0
    assert jp_loan["balance"] == 5200.0

    home_resp = client.get("/api/home")
    assert home_resp.status_code == 200, home_resp.text
    home_nw = home_resp.json()["net_worth"]
    assert home_nw["total"] == 75440.0
    assert home_nw["total"] == nw["totals"]["net_worth"]
    assert home_nw["change_1m"] == 13820.0

    # Updating HKD rate to 0.13 recalculates USD totals while keeping native snapshots untouched.
    _put_fx_rate(client, "HKD", 0.13)

    nw_updated = client.get(
        "/api/networth", params={"start_month": "2026-01", "end_month": "2026-02"}
    ).json()
    assert nw_updated["totals"] == {
        "assets": 81400.0,
        "liabilities": 5850.0,
        "net_worth": 75550.0,
    }
    updated_by_name = {a["account_name"]: a for a in nw_updated["accounts"]}
    assert updated_by_name["HK Savings"]["native_balance"] == 60000.0
    assert updated_by_name["HK Savings"]["balance"] == 7800.0
    assert updated_by_name["HK Credit Card"]["native_balance"] == 5000.0
    assert updated_by_name["HK Credit Card"]["balance"] == 650.0

    home_updated = client.get("/api/home").json()["net_worth"]
    assert home_updated["total"] == 75550.0


def test_007_criterion_5b_cents_conversion_boundary_prevents_rounding_drift(client):
    """Criterion 5 (rounding boundary): Per-account cents rounding eliminates 1-cent group drift."""
    # 100.0 * 0.12824 = 12.824 -> $12.82 per account; 3 accounts sum to $38.46 (not $38.47).
    _put_fx_rate(client, "HKD", 0.12824)
    for name, acct_type in [
        ("HK Cash", "checking"),
        ("HK Invest", "investment"),
        ("HK Retire", "retirement"),
    ]:
        acct = _create_account(client, name, acct_type, currency="HKD")
        _post_snapshot(client, acct["id"], "2026-02", 100.0)

    nw = client.get("/api/networth").json()
    assert [a["balance"] for a in nw["accounts"]] == [12.82, 12.82, 12.82]
    assert sum(g["total"] for g in nw["asset_groups"]) == 38.46
    assert nw["totals"]["assets"] == 38.46
    assert nw["totals"]["net_worth"] == 38.46
    assert client.get("/api/home").json()["net_worth"]["total"] == 38.46
    assert client.get("/api/report/plan").json()["net_worth"]["net_worth"] == 38.46


def test_007_criterion_6_transactions_usd_fields_filters_sorting_and_csv_export(client):
    """Criterion 6: Transactions expose USD fields, filter/sort in USD, and export native CSV."""
    seeded = _seed_multi_currency_household(
        client,
        with_snapshots=False,
        with_transactions=True,
    )

    tx_resp = client.get("/api/transactions", params={"month": "2026-02"})
    assert tx_resp.status_code == 200, tx_resp.text
    rows = tx_resp.json()
    assert len(rows) == 7

    for row in rows:
        assert {"currency", "fx_rate_to_usd", "amount", "amount_usd"}.issubset(row.keys())

    by_desc = {r["description"]: r for r in rows}
    wellcome = by_desc["Wellcome HK"]
    assert wellcome["currency"] == "HKD"
    assert wellcome["amount"] == 1000.0
    assert wellcome["amount_usd"] == 128.0
    assert wellcome["fx_rate_to_usd"] == 0.128

    payroll = by_desc["Payroll"]
    assert payroll["currency"] == "USD"
    assert payroll["amount"] == 5000.0
    assert payroll["amount_usd"] == 5000.0
    assert payroll["fx_rate_to_usd"] == 1.0

    # PATCH /api/transactions/{id} also populates currency, amount_usd, and fx_rate_to_usd.
    patched = client.patch(
        f"/api/transactions/{seeded['transactions']['Wellcome HK']['id']}",
        json={"category": "Groceries"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json().get("currency") == "HKD"
    assert patched.json().get("amount") == 1000.0
    assert patched.json().get("amount_usd") == 128.0
    assert patched.json().get("fx_rate_to_usd") == 0.128

    # min_amount and max_amount compare against abs(amount_usd).
    band_resp = client.get(
        "/api/transactions",
        params={"month": "2026-02", "min_amount": 150, "max_amount": 1500},
    )
    assert band_resp.status_code == 200, band_resp.text
    assert {r["description"] for r in band_resp.json()} == {
        "US Market",
        "HK Bonus",
        "PAYMENT THANK YOU",
    }

    # sort_by=amount orders by signed amount_usd rather than raw native units.
    desc_sorted = client.get(
        "/api/transactions",
        params={"month": "2026-02", "sort_by": "amount", "sort_dir": "desc"},
    )
    assert desc_sorted.status_code == 200, desc_sorted.text
    expected_desc_order = [
        "Payroll",
        "HK Bonus",
        "Wellcome HK",
        "HK Cafe",
        "Wellcome Refund",
        "PAYMENT THANK YOU",
        "US Market",
    ]
    assert [r["description"] for r in desc_sorted.json()] == expected_desc_order

    asc_sorted = client.get(
        "/api/transactions",
        params={"month": "2026-02", "sort_by": "amount", "sort_dir": "asc"},
    )
    assert asc_sorted.status_code == 200, asc_sorted.text
    assert [r["description"] for r in asc_sorted.json()] == list(reversed(expected_desc_order))

    # CSV export keeps exact 7 headers and native 2-decimal amounts.
    export_resp = client.get("/api/transactions/export", params={"month": "2026-02"})
    assert export_resp.status_code == 200, export_resp.text
    headers, csv_rows = _parse_csv_rows(export_resp.text)
    assert headers == [
        "date",
        "description",
        "account_name",
        "account_type",
        "category",
        "type",
        "amount",
    ]
    assert len(csv_rows) == 7
    csv_amounts_by_desc = {r["description"]: r["amount"] for r in csv_rows}
    assert csv_amounts_by_desc == {
        "Payroll": "5000.00",
        "US Market": "-200.00",
        "HK Bonus": "10000.00",
        "Wellcome HK": "1000.00",
        "HK Cafe": "500.00",
        "Wellcome Refund": "-250.00",
        "PAYMENT THANK YOU": "-1250.00",
    }


def test_007_criterion_7_cashflow_spending_summary_and_home_budget(client):
    """Criterion 7 (part 1): Cash Flow, drilldown, Spending Summary, and Home Budget roll up in USD."""
    _seed_multi_currency_household(
        client,
        with_snapshots=True,
        with_transactions=True,
        with_budget=True,
    )

    cf_resp = client.get("/api/cashflow", params={"month": "2026-02"})
    assert cf_resp.status_code == 200, cf_resp.text
    cf = cf_resp.json()
    feb_entry = cf["months"][-1]
    assert feb_entry["month"] == "2026-02"
    assert feb_entry["income"] == 6280.0
    assert feb_entry["spending"] == 360.0
    assert feb_entry["net"] == 5920.0
    assert feb_entry["savings_rate"] == 94.3
    assert cf["categories"]["income"] == [{"category": "Income", "amount": 6280.0, "count": 2}]
    assert cf["categories"]["spending"] == [
        {"category": "Groceries", "amount": 296.0, "count": 3},
        {"category": "Dining", "amount": 64.0, "count": 1},
    ]

    drill_resp = client.get(
        "/api/cashflow/transactions",
        params={"month": "2026-02", "kind": "spending", "category": "Groceries"},
    )
    assert drill_resp.status_code == 200, drill_resp.text
    drill = drill_resp.json()
    assert drill["total"] == 296.0
    assert len(drill["transactions"]) == 3
    for tx in drill["transactions"]:
        assert set(tx.keys()) == {
            "id",
            "date",
            "description",
            "account_name",
            "amount",
            "category",
            "counted",
        }
    drill_by_desc = {tx["description"]: tx for tx in drill["transactions"]}
    assert drill_by_desc["Wellcome HK"]["amount"] == 1000.0
    assert drill_by_desc["Wellcome HK"]["counted"] == 128.0
    assert drill_by_desc["Wellcome Refund"]["amount"] == -250.0
    assert drill_by_desc["Wellcome Refund"]["counted"] == -32.0
    assert drill_by_desc["US Market"]["amount"] == -200.0
    assert drill_by_desc["US Market"]["counted"] == 200.0

    sum_resp = client.get("/api/spending/summary", params={"month": "2026-02"})
    assert sum_resp.status_code == 200, sum_resp.text
    summary = sum_resp.json()
    by_cat = {c["category"]: c for c in summary["by_category"]}
    assert by_cat["Groceries"]["spent"] == 296.0
    assert by_cat["Dining"]["spent"] == 64.0

    by_acct = {a["account_name"]: a for a in summary["by_account"]}
    assert by_acct["HK Credit Card"]["currency"] == "HKD"
    assert by_acct["HK Credit Card"]["native_total"] == 0.0
    assert by_acct["HK Credit Card"]["total"] == 0.0
    assert by_acct["HK Savings"]["currency"] == "HKD"
    assert by_acct["HK Savings"]["native_total"] == 10000.0
    assert by_acct["HK Savings"]["total"] == 1280.0
    assert by_acct["US Checking"]["currency"] == "USD"
    assert by_acct["US Checking"]["native_total"] == 4800.0
    assert by_acct["US Checking"]["total"] == 4800.0

    home_resp = client.get("/api/home", params={"month": "2026-02"})
    assert home_resp.status_code == 200, home_resp.text
    home = home_resp.json()
    assert home["cash_flow"]["income"] == 6280.0
    assert home["cash_flow"]["spending"] == 360.0
    assert home["budget"]["budgeted"] == 250.0
    assert home["budget"]["spent"] == 296.0
    assert home["budget"]["over_count"] == 1
    groc_budget = next(c for c in home["budget"]["categories"] if c["category"] == "Groceries")
    assert groc_budget == {
        "category": "Groceries",
        "budget": 250.0,
        "spent": 296.0,
        "over": True,
    }


def test_007_criterion_7b_spending_baseline_and_emergency_fund_usd(client):
    """Criterion 7 (part 2): Spending Baseline converts foreign transactions and emergency savings."""
    _put_fx_rate(client, "HKD", 0.128)
    us_checking = _create_account(client, "US Checking", "checking", currency="USD")
    hk_card = _create_account(client, "HK Credit Card", "credit", currency="HKD")
    hk_emergency = _create_account(client, "HK Emergency Savings", "savings", currency="HKD")

    # 50,000 HKD at 0.128 = $6,400.00 USD emergency fund.
    _post_snapshot(client, hk_emergency["id"], _month(1), 50000.0)

    # Asymmetric 3-month spending in USD: $400, $500, $900 -> mean $600, median $500.
    _post_transaction(client, hk_card["id"], f"{_month(3)}-05", "HK Market", 2500.0, "Groceries")
    _post_transaction(client, us_checking["id"], f"{_month(3)}-10", "US Shop", -80.0, "Groceries")

    _post_transaction(client, hk_card["id"], f"{_month(2)}-05", "HK Bistro", 3750.0, "Dining")
    _post_transaction(client, us_checking["id"], f"{_month(2)}-10", "US Market", -20.0, "Groceries")

    _post_transaction(client, hk_card["id"], f"{_month(1)}-05", "HK Super", 6250.0, "Groceries")
    _post_transaction(client, us_checking["id"], f"{_month(1)}-10", "US Cafe", -100.0, "Dining")

    base_resp = client.get("/api/spending/baseline")
    assert base_resp.status_code == 200, base_resp.text
    baseline = base_resp.json()

    assert [m["total"] for m in baseline["months"]] == [400.0, 500.0, 900.0]
    assert baseline["average_monthly"] == 600.0
    assert baseline["median_monthly"] == 500.0
    assert baseline["emergency_fund"]["accounts"] == ["HK Emergency Savings"]
    assert baseline["emergency_fund"]["balance"] == 6400.0
    assert baseline["emergency_fund"]["months_covered"] == 12.8


def test_007_criterion_8_holdings_and_equity_grants_usd_conversion(client, db_conn):
    """Criterion 8: Foreign holdings and unvested equity grants report native and USD values."""
    _put_fx_rate(client, "EUR", 1.10)
    _put_fx_rate(client, "HKD", 0.128)

    eu_brokerage = _create_account(
        client,
        "EU Brokerage",
        "investment",
        currency="EUR",
        tax_treatment="taxable",
    )
    holdings_csv = (
        b"symbol,description,shares,price,value\nVWCE,Vanguard All-World,100,50.00,5000.00\n"
    )
    imp_resp = client.post(
        "/api/import/holdings",
        params={
            "account_id": eu_brokerage["id"],
            "as_of_date": "2026-02-28",
            "symbol_column": "symbol",
            "description_column": "description",
            "shares_column": "shares",
            "price_column": "price",
            "value_column": "value",
        },
        files={"file": ("holdings.csv", holdings_csv, "text/csv")},
    )
    assert imp_resp.status_code == 200, imp_resp.text

    hold_resp = client.get("/api/holdings", params={"account_id": eu_brokerage["id"]})
    assert hold_resp.status_code == 200, hold_resp.text
    holdings = hold_resp.json()
    assert len(holdings) == 1
    holding = holdings[0]
    assert holding["currency"] == "EUR"
    assert holding["fx_rate_to_usd"] == 1.1
    assert holding["price"] == 50.0
    assert holding["value"] == 5000.0
    assert holding["price_usd"] == 55.0
    assert holding["value_usd"] == 5500.0

    hk_rsu = _create_account(
        client,
        "HK RSU Plan",
        "investment",
        currency="HKD",
        tax_treatment="taxable",
    )
    db_conn.execute(
        """INSERT INTO equity_grants (
               account_id, award_year, grant_price, vested_quantity,
               unvested_quantity, current_value, next_vest_date, as_of_date
           ) VALUES (?, 2025, 100.0, 50.0, 100.0, 150000.0, '2027-03-15', '2026-02-28')""",
        (hk_rsu["id"],),
    )
    db_conn.commit()

    eq_resp = client.get("/api/equity-grants")
    assert eq_resp.status_code == 200, eq_resp.text
    eq = eq_resp.json()
    assert len(eq["accounts"]) == 1
    eq_acct = eq["accounts"][0]
    assert eq_acct["currency"] == "HKD"
    assert eq_acct["fx_rate_to_usd"] == 0.128

    grant = eq_acct["grants"][0]
    assert grant["grant_price"] == 100.0
    assert grant["current_value"] == 150000.0
    assert grant["vested_value"] == 50000.0
    assert grant["unvested_value"] == 100000.0
    assert grant["current_value_usd"] == 19200.0
    assert grant["vested_value_usd"] == 6400.0
    assert grant["unvested_value_usd"] == 12800.0

    assert eq["summary"]["total_vested_value"] == 6400.0
    assert eq["summary"]["total_unvested_value"] == 12800.0

    nw_resp = client.get("/api/networth")
    assert nw_resp.status_code == 200, nw_resp.text
    assert nw_resp.json()["unvested_equity_value"] == eq["summary"]["total_unvested_value"]
    assert nw_resp.json()["unvested_equity_value"] == 12800.0


def test_007_criterion_9_retirement_accounts_sources_projections_and_stress_tests(client, db_conn):
    """Criterion 9: Retirement buckets, contribution sources, RSU vests, and stress tests use USD."""
    year = datetime.now(timezone.utc).year
    _seed_multi_currency_household(
        client,
        with_snapshots=True,
        with_transactions=False,
    )
    _put_fx_rate(client, "GBP", 1.25)

    uk_pension = _create_account(
        client,
        "UK Pension",
        "retirement",
        currency="GBP",
        owner="Alex",
        tax_treatment="pretax",
    )
    _post_snapshot(client, uk_pension["id"], "2026-02", 10000.0)
    db_conn.execute(
        """INSERT INTO retirement_contribution_sources (
               account_id, month, source_name, tax_bucket, balance
           ) VALUES (?, '2026-02', 'Pre-tax', 'pretax', 8000.0)""",
        (uk_pension["id"],),
    )
    db_conn.execute(
        """INSERT INTO retirement_contribution_sources (
               account_id, month, source_name, tax_bucket, balance
           ) VALUES (?, '2026-02', 'Roth', 'roth', 2000.0)""",
        (uk_pension["id"],),
    )
    db_conn.commit()

    hk_rsu = _create_account(
        client,
        "HK RSU Plan",
        "investment",
        currency="HKD",
        owner="Alex",
        tax_treatment="taxable",
    )
    db_conn.execute(
        """INSERT INTO equity_grants (
               account_id, award_year, grant_price, vested_quantity,
               unvested_quantity, current_value, next_vest_date, as_of_date
           ) VALUES (?, 2025, 100.0, 0.0, 100.0, 100000.0, ?, '2026-02-28')""",
        (hk_rsu["id"], f"{year + 1}-03-15"),
    )
    db_conn.commit()

    ret_accts_resp = client.get("/api/retirement/accounts")
    assert ret_accts_resp.status_code == 200, ret_accts_resp.text
    ret_accts = ret_accts_resp.json()

    assert ret_accts["pretax_total"] == 44100.0
    assert ret_accts["roth_total"] == 2500.0
    assert ret_accts["taxable_investable_total"] == 27500.0

    by_name = {a["name"]: a for a in ret_accts["accounts"]}
    tw_ret = by_name["TW Retirement"]
    assert tw_ret["currency"] == "TWD"
    assert tw_ret["fx_rate_to_usd"] == 0.031
    assert tw_ret["native_balance"] == 1100000.0
    assert tw_ret["balance"] == 34100.0
    assert tw_ret["pretax_balance"] == 34100.0
    assert tw_ret["roth_balance"] == 0.0

    uk_ret = by_name["UK Pension"]
    assert uk_ret["currency"] == "GBP"
    assert uk_ret["fx_rate_to_usd"] == 1.25
    assert uk_ret["native_balance"] == 10000.0
    assert uk_ret["balance"] == 12500.0
    assert uk_ret["pretax_balance"] == 10000.0
    assert uk_ret["roth_balance"] == 2500.0
    sources_by_name = {s["source_name"]: s for s in uk_ret["sources"]}
    assert sources_by_name["Pre-tax"]["native_balance"] == 8000.0
    assert sources_by_name["Pre-tax"]["balance"] == 10000.0
    assert sources_by_name["Roth"]["native_balance"] == 2000.0
    assert sources_by_name["Roth"]["balance"] == 2500.0

    post_ret_resp = client.post(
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
    )
    assert post_ret_resp.status_code == 200, post_ret_resp.text
    get_ret_resp = client.get("/api/retirement")
    assert get_ret_resp.status_code == 200, get_ret_resp.text

    for ret_data in (post_ret_resp.json(), get_ret_resp.json()):
        assert ret_data["balance_derived"] is True
        assert ret_data["current_balance"] == 74100.0
        assert ret_data["pretax_total"] == 44100.0
        assert ret_data["roth_total"] == 2500.0
        assert ret_data["taxable_investable_total"] == 27500.0
        assert {"year": year + 1, "value": 12800.0} in ret_data["rsu_vests"]
        assert ret_data["projection"][0]["balance"] == 74100.0
        vest_rows = [r for r in ret_data["projection"] if r["year"] == year + 1]
        assert len(vest_rows) == 1
        assert vest_rows[0]["rsu_vest"] == 12800.0

    stress_resp = client.get("/api/retirement/stress-tests")
    assert stress_resp.status_code == 200, stress_resp.text
    stress = stress_resp.json()
    assert stress["drawdown_configured"] is True
    assert stress["base"]["trajectory"][0]["balance"] == 74100.0
    assert (
        stress["base"]["ending_balance_real"]
        == get_ret_resp.json()["summary"]["balance_at_plan_end_real"]
    )
    assert len(stress["scenarios"]) == 5


def test_007_criterion_10_insurance_rental_and_plan_report_usd_conversion(client, db_conn):
    """Criterion 10: Insurance policies, Rental summary, and Plan Report convert cleanly to USD."""
    year = datetime.now(timezone.utc).year
    _seed_multi_currency_household(
        client,
        with_snapshots=True,
        with_transactions=False,
    )

    # Foreign insurance account (HKD at 0.128) with whole-life and disability policies.
    hk_ins = _create_account(client, "HK Whole Life", "insurance", currency="HKD", owner="Alex")
    _post_snapshot(client, hk_ins["id"], "2026-02", 100000.0)
    db_conn.execute(
        """INSERT INTO insurance_policies (
               account_id, policy_number, insured_name, policy_type,
               face_amount, annual_premium, status, as_of_date
           ) VALUES (?, 'WL-HK-01', 'Alex', 'whole_life', 1000000.0, 10000.0, 'In Force', '2026-02-28')""",
        (hk_ins["id"],),
    )
    db_conn.execute(
        """INSERT INTO insurance_policies (
               account_id, policy_number, insured_name, policy_type,
               monthly_benefit, annual_premium, status, as_of_date
           ) VALUES (?, 'LTD-HK-02', 'Alex', 'disability', 20000.0, 2500.0, 'In Force', '2026-02-28')""",
        (hk_ins["id"],),
    )
    db_conn.commit()

    ins_resp = client.get("/api/insurance-policies")
    assert ins_resp.status_code == 200, ins_resp.text
    ins = ins_resp.json()
    assert len(ins["accounts"]) == 1
    ins_acct = ins["accounts"][0]
    assert ins_acct["currency"] == "HKD"
    assert ins_acct["fx_rate_to_usd"] == 0.128
    assert ins_acct["native_cash_value"] == 100000.0
    assert ins_acct["cash_value"] == 12800.0

    policies_by_num = {p["policy_number"]: p for p in ins_acct["policies"]}
    wl = policies_by_num["WL-HK-01"]
    assert wl["face_amount"] == 1000000.0
    assert wl["face_amount_usd"] == 128000.0
    assert wl["annual_premium"] == 10000.0
    assert wl["annual_premium_usd"] == 1280.0

    ltd = policies_by_num["LTD-HK-02"]
    assert ltd["monthly_benefit"] == 20000.0
    assert ltd["monthly_benefit_usd"] == 2560.0
    assert ltd["annual_premium_usd"] == 320.0

    assert ins["summary"]["total_whole_life_coverage"] == 128000.0
    assert ins["summary"]["total_whole_life_cash_value"] == 12800.0
    assert ins["summary"]["total_disability_monthly_benefit"] == 2560.0

    # Foreign rental property (EUR at 1.10).
    eu_rental = _create_account(
        client,
        "EU Rental Flat",
        "real_estate",
        currency="EUR",
        owner="Alex",
    )
    _post_snapshot(client, eu_rental["id"], "2026-02", 300000.0)
    cfg_resp = client.post(
        "/api/rental/config",
        json={"account_id": eu_rental["id"], "monthly_rent": 2000.0, "purchase_price": 250000.0},
    )
    assert cfg_resp.status_code in (200, 201), cfg_resp.text
    for cat_name, is_income in [("Rental Income", True), ("Rental Property Expenses", False)]:
        c_resp = client.post("/api/categories", json={"name": cat_name, "is_income": is_income})
        assert c_resp.status_code in (200, 201), c_resp.text

    _post_transaction(client, eu_rental["id"], "2026-02-05", "Rent", 2000.0, "Rental Income")
    _post_transaction(
        client,
        eu_rental["id"],
        "2026-02-10",
        "Repair",
        -500.0,
        "Rental Property Expenses",
    )

    rental_resp = client.get(
        "/api/rental/summary",
        params={"account_id": eu_rental["id"], "year": "2026"},
    )
    assert rental_resp.status_code == 200, rental_resp.text
    rental = rental_resp.json()
    assert rental["currency"] == "EUR"
    assert rental["fx_rate_to_usd"] == 1.1
    assert rental["account"]["currency"] == "EUR"
    assert rental["account"]["fx_rate_to_usd"] == 1.1
    assert rental["property_value"] == 300000.0
    assert rental["ytd_income"] == 2000.0
    assert rental["ytd_expenses"] == 500.0
    assert rental["ytd_net_profit"] == 1500.0
    assert rental["property_value_usd"] == 330000.0
    assert rental["ytd_income_usd"] == 2200.0
    assert rental["ytd_expenses_usd"] == 550.0
    assert rental["ytd_net_profit_usd"] == 1650.0
    assert rental["gross_rental_yield_pct"] == 8.0
    assert rental["net_rental_yield_pct"] == 6.0

    # Save retirement plan so GET /api/report/plan includes retirement.balances.
    ret_save = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "return_volatility_pct": 12.0,
            "retirement_spending_monthly": 2000.0,
            "people": [{"name": "Alex", "birth_year": year - 50, "retirement_age": 60}],
        },
    )
    assert ret_save.status_code == 200, ret_save.text

    report_resp = client.get("/api/report/plan")
    assert report_resp.status_code == 200, report_resp.text
    report = report_resp.json()

    nw = client.get("/api/networth").json()
    home = client.get("/api/home").json()

    assert set(report["net_worth"].keys()) == {
        "assets",
        "liabilities",
        "net_worth",
        "as_of_month",
        "unvested_equity_value",
        "by_type",
    }
    # 81,280 + 12,800 (HK Whole Life) + 330,000 (EU Rental) = 424,080 assets; 5,840 liabilities -> 418,240.
    assert report["net_worth"]["assets"] == 424080.0
    assert report["net_worth"]["liabilities"] == 5840.0
    assert report["net_worth"]["net_worth"] == 418240.0
    assert report["net_worth"]["net_worth"] == nw["totals"]["net_worth"]
    assert report["net_worth"]["net_worth"] == home["net_worth"]["total"]

    assert report["retirement"]["balances"] == {
        "current_balance": 61600.0,
        "balance_derived": True,
        "pretax_total": 34100.0,
        "roth_total": 0.0,
        "taxable_investable_total": 27500.0,
    }

    report_accts = {a["name"]: a for a in report["accounts"]}
    for acct_row in report["accounts"]:
        assert {"currency", "native_balance", "balance", "net_worth_contribution"}.issubset(
            acct_row.keys()
        )
    assert report_accts["HK Savings"]["currency"] == "HKD"
    assert report_accts["HK Savings"]["native_balance"] == 60000.0
    assert report_accts["HK Savings"]["balance"] == 7680.0
    assert report_accts["HK Savings"]["net_worth_contribution"] == 7680.0
    assert report_accts["HK Credit Card"]["currency"] == "HKD"
    assert abs(report_accts["HK Credit Card"]["native_balance"]) == 5000.0
    assert abs(report_accts["HK Credit Card"]["balance"]) == 640.0
    assert report_accts["HK Credit Card"]["net_worth_contribution"] == -640.0
    assert report_accts["JP Loan"]["currency"] == "JPY"
    assert report_accts["JP Loan"]["native_balance"] == 800000.0
    assert report_accts["JP Loan"]["balance"] == 5200.0
    assert report_accts["JP Loan"]["net_worth_contribution"] == -5200.0


def _downgrade_to_pre_007_pre_529_schema(
    db_file: Path,
    legacy_accounts: list[tuple[str, str]],
) -> None:
    """Rewrite a SQLite DB into a pre-#7, pre-529 schema (no accounts.currency, no fx_rates)."""
    with closing(sqlite3.connect(str(db_file))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        for newer_table in (
            "fx_rates",
            "debt_paydown_config",
            "emergency_fund_exclusions",
            "tracker_settings",
        ):
            conn.execute(f"DROP TABLE IF EXISTS {newer_table}")
        for child_table in (
            "transactions",
            "net_worth_snapshots",
            "holdings",
            "equity_grants",
            "insurance_policies",
            "rental_config",
            "retirement_contribution_sources",
        ):
            conn.execute(f"DELETE FROM {child_table}")
        conn.execute("DROP TABLE accounts")
        conn.execute(
            """CREATE TABLE accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                type TEXT NOT NULL CHECK (type IN (
                    'checking', 'savings', 'credit', 'investment',
                    'retirement', 'loan', 'real_estate', 'insurance'
                )),
                owner TEXT,
                aliases TEXT DEFAULT NULL,
                tax_treatment TEXT DEFAULT NULL
            )"""
        )
        for acct_name, acct_type in legacy_accounts:
            conn.execute(
                "INSERT INTO accounts (name, type) VALUES (?, ?)",
                (acct_name, acct_type),
            )
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def test_007_criterion_11_legacy_pre_007_and_pre_529_migration_and_restore(
    client, test_db, tmp_path
):
    """Criterion 11: Pre-#7/pre-529 DBs migrate via init_db() and POST /api/restore without losing manual rates."""
    # Part 1: Restoring a pre-#7, pre-529 backup succeeds and migrates schema forward.
    legacy_backup_path = tmp_path / "pre_007_backup.db"
    with (
        closing(sqlite3.connect(str(test_db))) as src,
        closing(sqlite3.connect(str(legacy_backup_path))) as dst,
    ):
        src.backup(dst)
    _downgrade_to_pre_007_pre_529_schema(
        legacy_backup_path,
        [("Restored Checking", "checking"), ("Restored Brokerage", "investment")],
    )

    restore_resp = client.post(
        "/api/restore",
        files={
            "file": ("pre_007_backup.db", legacy_backup_path.read_bytes(), "application/x-sqlite3")
        },
        data={"pin": TEST_PIN},
    )
    assert restore_resp.status_code == 200, restore_resp.text

    restored_accts = client.get("/api/accounts").json()
    assert {(a["name"], a.get("currency")) for a in restored_accts} == {
        ("Restored Checking", "USD"),
        ("Restored Brokerage", "USD"),
    }
    # Confirm 529 table rebuild ran before currency migration so both 529 and currency work.
    college_acct = _create_account(client, "College 529", "529", currency="EUR")
    assert college_acct.get("currency") == "EUR"

    fx_after_restore = client.get("/api/fx-rates").json()
    assert [r["currency"] for r in fx_after_restore["rates"]] == EXPECTED_BUILTIN_CURRENCIES

    # Part 2: Direct init_db() on a pre-#7, pre-529 DB migrates cleanly and preserves manual edits on re-run.
    _downgrade_to_pre_007_pre_529_schema(
        Path(test_db),
        [("Direct Legacy Checking", "checking")],
    )
    database.init_db()

    direct_accts = client.get("/api/accounts").json()
    assert [(a["name"], a.get("currency")) for a in direct_accts] == [
        ("Direct Legacy Checking", "USD")
    ]
    direct_529 = _create_account(client, "HK College 529", "529", currency="HKD")
    assert direct_529.get("currency") == "HKD"

    _put_fx_rate(client, "HKD", 0.131)
    database.init_db()

    rates_after_rerun = {r["currency"]: r for r in client.get("/api/fx-rates").json()["rates"]}
    assert [
        r["currency"] for r in client.get("/api/fx-rates").json()["rates"]
    ] == EXPECTED_BUILTIN_CURRENCIES
    assert rates_after_rerun["HKD"]["rate_to_usd"] == 0.131
    assert rates_after_rerun["HKD"]["source"] == "manual"
