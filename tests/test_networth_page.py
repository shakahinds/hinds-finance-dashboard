"""Edge-case unit tests for GET /api/networth (spec 020)."""

import math


def _account(client, name: str, kind: str) -> int:
    resp = client.post("/api/accounts", json={"name": name, "type": kind})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _balance(client, account_id: int, month: str, balance: float) -> None:
    resp = client.post(
        "/api/networth",
        json={"month": month, "account_id": account_id, "balance": balance},
    )
    assert resp.status_code == 200, resp.text


def test_staleness_boundary_and_leap_year(client):
    acct = _account(client, "Leap CD", "savings")
    _balance(client, acct, "2024-02", 5000.0)  # month_end = 2024-02-29

    # ref_date = 2024-04-29 -> 2024-04-29 - 2024-02-29 = 60 days -> not stale
    # 2024-04 has 30 days, so use 2024-04 (61 days) vs 2023-12 -> 2024-02 (60 days).
    acct_60 = _account(client, "Non-leap 60d", "checking")
    _balance(client, acct_60, "2023-12", 1000.0)  # month_end = 2023-12-31

    # On 2024-02-29: 2023-12-31 is 31 + 29 = 60 days old (NOT stale).
    data_feb = client.get("/api/networth", params={"end_month": "2024-02"}).json()
    by_name = {a["account_name"]: a for a in data_feb["accounts"]}
    assert by_name["Non-leap 60d"]["is_stale"] is False
    assert by_name["Leap CD"]["is_stale"] is False

    # On 2024-04-30: 2024-02-29 is 31 + 30 = 61 days old (STALE).
    data_apr = client.get("/api/networth", params={"end_month": "2024-04"}).json()
    by_name_apr = {a["account_name"]: a for a in data_apr["accounts"]}
    assert by_name_apr["Leap CD"]["is_stale"] is True


def test_legacy_month_with_snapshot_returns_series_and_null_change(client):
    acct = _account(client, "Checking", "checking")
    _balance(client, acct, "2025-05", 1000.0)
    _balance(client, acct, "2025-06", 2500.0)

    data = client.get("/api/networth", params={"month": "2025-06"}).json()
    assert data["totals"] == {"assets": 2500.0, "liabilities": 0.0, "net_worth": 2500.0}
    assert data["net_worth_by_month"] == [{"month": "2025-06", "net_worth": 2500.0}]
    assert data["change"]["start_month"] == "2025-06"
    assert data["change"]["end_month"] == "2025-06"
    assert data["change"]["net_worth_change"] is None
    assert data["accounts"][0]["is_stale"] is False


def test_start_month_only_after_all_snapshots_carries_forward(client):
    acct = _account(client, "Savings", "savings")
    _balance(client, acct, "2025-01", 4000.0)

    data = client.get("/api/networth", params={"start_month": "2025-06"}).json()
    assert data["totals"]["net_worth"] == 4000.0
    assert data["change"]["start_month"] == "2025-06"
    assert data["change"]["end_month"] == "2025-06"
    assert data["change"]["net_worth_change"] is None
    assert data["net_worth_by_month"] == [{"month": "2025-06", "net_worth": 4000.0}]


def test_end_month_only_before_any_snapshot(client):
    acct = _account(client, "Brokerage", "investment")
    _balance(client, acct, "2025-08", 9000.0)

    data = client.get("/api/networth", params={"end_month": "2025-01"}).json()
    assert data["totals"] == {"assets": 0.0, "liabilities": 0.0, "net_worth": 0.0}
    assert data["net_worth_by_month"] == []
    assert data["asset_groups"][0]["start_total"] is None
    assert data["asset_groups"][0]["change_amount"] is None
    assert data["accounts"][0]["needs_snapshot"] is True
    assert data["accounts"][0]["is_stale"] is False
    assert data["change"]["as_of_month"] is None
    assert data["change"]["net_worth_change"] is None


def test_group_without_start_snapshot_has_null_group_change(client):
    checking = _account(client, "Checking", "checking")
    college = _account(client, "Kids 529", "529")
    _balance(client, checking, "2025-12", 1000.0)
    _balance(client, checking, "2026-01", 1000.0)
    _balance(client, college, "2026-01", 5000.0)

    data = client.get(
        "/api/networth", params={"start_month": "2025-12", "end_month": "2026-01"}
    ).json()
    groups = {g["key"]: g for g in data["asset_groups"]}
    assert groups["other"]["total"] == 5000.0
    assert groups["other"]["start_total"] is None
    assert groups["other"]["change_amount"] is None
    assert groups["other"]["change_pct"] is None
    # Zero change must not emit -0.0
    assert groups["cash"]["change_amount"] == 0.0
    assert not math.copysign(1.0, groups["cash"]["change_amount"]) < 0
    assert groups["cash"]["change_pct"] == 0.0
    assert not math.copysign(1.0, groups["cash"]["change_pct"]) < 0


def test_start_month_equals_end_month_with_no_negative_zero(client):
    acct = _account(client, "Checking", "checking")
    _balance(client, acct, "2026-01", 0.0)
    _balance(client, acct, "2026-02", 0.0)

    data = client.get(
        "/api/networth", params={"start_month": "2026-01", "end_month": "2026-02"}
    ).json()
    assert data["change"]["assets_change"] == 0.0
    assert not math.copysign(1.0, data["change"]["assets_change"]) < 0
    assert data["change"]["assets_change_pct"] is None


def test_display_balance_handles_none_and_liability_sign():
    from backend.main import _display_balance

    assert _display_balance(None, False) is None
    assert _display_balance(None, True) is None
    assert _display_balance({"balance": -125.5}, True) == 125.5
    assert _display_balance({"balance": 125.5}, True) == 125.5
    assert _display_balance({"balance": -125.5}, False) == -125.5
    zero_val = _display_balance({"balance": -0.0}, False)
    assert zero_val == 0.0
    assert not math.copysign(1.0, zero_val) < 0


def test_snapshots_up_to_filters_and_orders_by_month_and_name():
    from backend.main import _snapshots_up_to

    raw = [
        {"month": "2025-09", "account_name": "Alpha", "balance": 300.0},
        {"month": "2025-05", "account_name": "Zeta", "balance": 200.0},
        {"month": "2025-03", "account_name": "Beta", "balance": 100.0},
        {"month": "2025-05", "account_name": "Alpha", "balance": 150.0},
        {"month": "2025-03", "account_name": "Alpha", "balance": 50.0},
    ]
    result = _snapshots_up_to(raw, "2025-06")
    assert [(s["month"], s["account_name"]) for s in result] == [
        ("2025-03", "Alpha"),
        ("2025-03", "Beta"),
        ("2025-05", "Alpha"),
        ("2025-05", "Zeta"),
    ]


def test_end_month_only_with_later_snapshots_determines_eff_start_and_excludes_future(client):
    checking = _account(client, "Checking", "checking")
    _account(client, "Unfunded", "savings")
    _balance(client, checking, "2025-03", 1000.0)
    _balance(client, checking, "2025-05", 2500.0)
    _balance(client, checking, "2025-09", 9999.0)

    data = client.get("/api/networth", params={"end_month": "2025-06"}).json()
    assert data["change"]["start_month"] == "2025-03"
    assert data["change"]["end_month"] == "2025-06"
    assert data["change"]["as_of_month"] == "2025-05"
    assert data["totals"] == {"assets": 2500.0, "liabilities": 0.0, "net_worth": 2500.0}
    assert data["net_worth_by_month"] == [
        {"month": "2025-03", "net_worth": 1000.0},
        {"month": "2025-05", "net_worth": 2500.0},
    ]
    by_name = {a["account_name"]: a for a in data["accounts"]}
    assert by_name["Unfunded"]["needs_snapshot"] is True
    assert by_name["Unfunded"]["balance"] is None
    assert by_name["Unfunded"]["month"] is None
    assert by_name["Unfunded"]["is_stale"] is False


def test_pct_change_negative_and_zero_start_values():
    from backend.main import _pct_change

    assert _pct_change(5000.0, -10000.0) == 50.0
    assert _pct_change(-5000.0, -10000.0) == -50.0
    assert _pct_change(15000.0, -10000.0) == 150.0
    zero_exact = _pct_change(0.0, -10000.0)
    assert zero_exact == 0.0
    assert math.copysign(1.0, zero_exact) > 0
    zero_rounded = _pct_change(-0.0001, -10000.0)
    assert zero_rounded == 0.0
    assert math.copysign(1.0, zero_rounded) > 0
    assert _pct_change(3000.0, 0.0) is None
    assert _pct_change(0.0, -0.0) is None
    assert _pct_change(2000.0, 10000.0) == 20.0
    assert _pct_change(-500.0, 2000.0) == -25.0


def test_negative_account_and_group_pct_change_via_api(client):
    acct = _account(client, "Overdrawn Checking", "checking")
    _balance(client, acct, "2026-01", -1000.0)
    _balance(client, acct, "2026-02", -500.0)
    _balance(client, acct, "2026-03", -1500.0)

    improving = client.get(
        "/api/networth", params={"start_month": "2026-01", "end_month": "2026-02"}
    ).json()
    assert improving["accounts"][0]["change_amount"] == 500.0
    assert improving["accounts"][0]["change_pct"] == 50.0
    assert improving["asset_groups"][0]["change_amount"] == 500.0
    assert improving["asset_groups"][0]["change_pct"] == 50.0
    assert improving["change"]["net_worth_change"] == 500.0
    assert improving["change"]["net_worth_change_pct"] == 50.0

    worsening = client.get(
        "/api/networth", params={"start_month": "2026-02", "end_month": "2026-03"}
    ).json()
    assert worsening["accounts"][0]["change_amount"] == -1000.0
    assert worsening["accounts"][0]["change_pct"] == -200.0
    assert worsening["change"]["net_worth_change_pct"] == -200.0


def test_staleness_uses_end_snap_month_for_carried_forward_accounts(client):
    old_carry = _account(client, "Old Carry", "savings")
    updated = _account(client, "Updated Account", "checking")
    future_only = _account(client, "Future Only", "investment")
    _balance(client, old_carry, "2025-09", 3000.0)
    _balance(client, updated, "2025-06", 1000.0)
    _balance(client, updated, "2025-11", 2000.0)
    _balance(client, future_only, "2026-02", 5000.0)

    data = client.get(
        "/api/networth", params={"start_month": "2025-09", "end_month": "2025-12"}
    ).json()
    by_name = {a["account_name"]: a for a in data["accounts"]}
    assert by_name["Old Carry"]["month"] == "2025-09"
    assert by_name["Old Carry"]["needs_snapshot"] is False
    assert by_name["Old Carry"]["is_stale"] is True
    assert by_name["Updated Account"]["month"] == "2025-11"
    assert by_name["Updated Account"]["needs_snapshot"] is False
    assert by_name["Updated Account"]["is_stale"] is False
    assert by_name["Future Only"]["month"] is None
    assert by_name["Future Only"]["needs_snapshot"] is True
    assert by_name["Future Only"]["is_stale"] is False
