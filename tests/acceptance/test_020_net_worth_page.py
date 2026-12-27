"""Net worth page with account balances and change API, criteria 1-11 of specs/020-net-worth-page-with-account-bala.md."""

from datetime import date

import pytest


def _month(months_ago: int) -> str:
    today = date.today()
    year, month = divmod(today.year * 12 + today.month - 1 - months_ago, 12)
    return f"{year:04d}-{month + 1:02d}"


def _post(client, path: str, **fields):
    response = client.post(path, json=fields)
    assert response.status_code == 200, response.text
    return response


def _account(client, name: str, kind: str, **fields) -> int:
    return _post(client, "/api/accounts", name=name, type=kind, **fields).json()["id"]


def _balance(client, account_id: int, month: str, amount: float) -> None:
    _post(client, "/api/networth", account_id=account_id, month=month, balance=amount)


def _networth(client, **params):
    response = client.get("/api/networth", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _balances_household(client) -> None:
    checking = _account(client, "Checking", "checking")
    savings = _account(client, "Savings", "savings")
    brokerage = _account(client, "Brokerage", "investment")
    _account(client, "Unfunded Brokerage", "investment")
    retirement = _account(client, "401(k)", "retirement")
    home = _account(client, "Home", "real_estate")
    college = _account(client, "Kids 529", "529")
    life = _account(client, "Whole Life", "insurance")
    card = _account(client, "Card", "credit")
    loan = _account(client, "Car Loan", "loan")

    for acct, month, amount in [
        (checking, "2025-11", 10000),
        (checking, "2026-02", 12000),
        (savings, "2025-12", 5000),
        (brokerage, "2025-12", 50000),
        (brokerage, "2026-01", 55000),
        (brokerage, "2026-02", 53000),
        (retirement, "2025-12", 100000),
        (retirement, "2026-02", 108000),
        (home, "2025-06", 400000),
        (college, "2026-01", 8000),
        (life, "2025-12", 0),
        (life, "2026-02", 2500),
        (card, "2025-12", -2000),
        (card, "2026-02", 1500),
        (loan, "2025-12", 20000),
        (loan, "2026-01", 19500),
    ]:
        _balance(client, acct, month, amount)


# Criterion 1
def test_empty_networth_and_session_requirement(client):
    null_change_keys = (
        "start_assets",
        "start_liabilities",
        "start_net_worth",
        "assets_change",
        "assets_change_pct",
        "liabilities_change",
        "liabilities_change_pct",
        "net_worth_change",
        "net_worth_change_pct",
        "as_of_month",
    )
    for params in ({}, {"start_month": "2025-01", "end_month": "2025-12"}):
        data = _networth(client, **params)
        assert data.get("totals") == {"assets": 0.0, "liabilities": 0.0, "net_worth": 0.0}
        assert data.get("accounts") == []
        assert data.get("asset_groups") == []
        assert data.get("net_worth_by_month") == []
        assert data.get("snapshots") == []
        assert data.get("by_type") == []
        assert "change" in data
        change = data["change"]
        for key in null_change_keys:
            assert key in change and change[key] is None, f"Expected change[{key!r}] to be None"

    client.cookies.clear()
    assert client.get("/api/networth").status_code == 401


# Criterion 2
@pytest.mark.parametrize(
    "params",
    [
        {"start_month": "2026-13"},
        {"end_month": "March"},
        {"month": "2026-1"},
        {"start_month": "2026-06", "end_month": "2026-01"},
        {"month": "2026-03", "start_month": "2026-01"},
        {"month": "2026-03", "end_month": "2026-04"},
    ],
)
def test_invalid_query_parameters_return_422(client, params):
    assert client.get("/api/networth", params=params).status_code == 422


# Criterion 3
def test_balances_household_totals_change_and_carry_forward_series(client):
    _balances_household(client)
    data = _networth(client, start_month="2025-12", end_month="2026-02")

    assert data.get("totals") == {
        "assets": 588500.0,
        "liabilities": 21000.0,
        "net_worth": 567500.0,
    }
    home_resp = client.get("/api/home")
    assert home_resp.status_code == 200, home_resp.text
    assert data["totals"]["net_worth"] == home_resp.json()["net_worth"]["total"]

    assert data.get("change") == {
        "start_month": "2025-12",
        "end_month": "2026-02",
        "as_of_month": "2026-02",
        "start_assets": 565000.0,
        "start_liabilities": 22000.0,
        "start_net_worth": 543000.0,
        "assets_change": 23500.0,
        "assets_change_pct": 4.2,
        "liabilities_change": -1000.0,
        "liabilities_change_pct": -4.5,
        "net_worth_change": 24500.0,
        "net_worth_change_pct": 4.5,
    }

    assert data.get("net_worth_by_month") == [
        {"month": "2025-12", "net_worth": 543000.0},
        {"month": "2026-01", "net_worth": 556500.0},
        {"month": "2026-02", "net_worth": 567500.0},
    ]
    assert len(data.get("snapshots", [])) == 14


# Criterion 4
def test_balances_household_asset_groups(client):
    _balances_household(client)
    data = _networth(client, start_month="2025-12", end_month="2026-02")

    expected_groups = [
        {
            "key": "cash",
            "label": "Cash",
            "total": 17000.0,
            "start_total": 15000.0,
            "change_amount": 2000.0,
            "change_pct": 13.3,
            "account_count": 2,
        },
        {
            "key": "investments",
            "label": "Investments / Brokerage",
            "total": 53000.0,
            "start_total": 50000.0,
            "change_amount": 3000.0,
            "change_pct": 6.0,
            "account_count": 2,
        },
        {
            "key": "retirement",
            "label": "Retirement",
            "total": 108000.0,
            "start_total": 100000.0,
            "change_amount": 8000.0,
            "change_pct": 8.0,
            "account_count": 1,
        },
        {
            "key": "property",
            "label": "Property / Real Estate",
            "total": 400000.0,
            "start_total": 400000.0,
            "change_amount": 0.0,
            "change_pct": 0.0,
            "account_count": 1,
        },
        {
            "key": "other",
            "label": "Other",
            "total": 10500.0,
            "start_total": 0.0,
            "change_amount": 10500.0,
            "change_pct": None,
            "account_count": 2,
        },
    ]
    assert data.get("asset_groups") == expected_groups
    assert sum(g["total"] for g in data["asset_groups"]) == data["totals"]["assets"]


# Criterion 5
def test_balances_household_per_account_details(client):
    _balances_household(client)
    data = _networth(client, start_month="2025-12", end_month="2026-02")

    accounts = data.get("accounts", [])
    assert len(accounts) == 10
    by_name = {a["account_name"]: a for a in accounts}

    expected = {
        "Checking": {
            "is_liability": False,
            "asset_group": "cash",
            "balance": 12000.0,
            "month": "2026-02",
            "needs_snapshot": False,
            "is_stale": False,
            "start_balance": 10000.0,
            "start_month": "2025-11",
            "change_amount": 2000.0,
            "change_pct": 20.0,
        },
        "Savings": {
            "is_liability": False,
            "asset_group": "cash",
            "balance": 5000.0,
            "month": "2025-12",
            "needs_snapshot": False,
            "is_stale": False,
            "start_balance": 5000.0,
            "start_month": "2025-12",
            "change_amount": 0.0,
            "change_pct": 0.0,
        },
        "Brokerage": {
            "is_liability": False,
            "asset_group": "investments",
            "balance": 53000.0,
            "month": "2026-02",
            "needs_snapshot": False,
            "is_stale": False,
            "start_balance": 50000.0,
            "start_month": "2025-12",
            "change_amount": 3000.0,
            "change_pct": 6.0,
        },
        "Unfunded Brokerage": {
            "is_liability": False,
            "asset_group": "investments",
            "balance": None,
            "month": None,
            "needs_snapshot": True,
            "is_stale": False,
            "start_balance": None,
            "start_month": None,
            "change_amount": None,
            "change_pct": None,
        },
        "401(k)": {
            "is_liability": False,
            "asset_group": "retirement",
            "balance": 108000.0,
            "month": "2026-02",
            "needs_snapshot": False,
            "is_stale": False,
            "start_balance": 100000.0,
            "start_month": "2025-12",
            "change_amount": 8000.0,
            "change_pct": 8.0,
        },
        "Home": {
            "is_liability": False,
            "asset_group": "property",
            "balance": 400000.0,
            "month": "2025-06",
            "needs_snapshot": False,
            "is_stale": True,
            "start_balance": 400000.0,
            "start_month": "2025-06",
            "change_amount": 0.0,
            "change_pct": 0.0,
        },
        "Kids 529": {
            "is_liability": False,
            "asset_group": "other",
            "balance": 8000.0,
            "month": "2026-01",
            "needs_snapshot": False,
            "is_stale": False,
            "start_balance": None,
            "start_month": None,
            "change_amount": None,
            "change_pct": None,
        },
        "Whole Life": {
            "is_liability": False,
            "asset_group": "other",
            "balance": 2500.0,
            "month": "2026-02",
            "needs_snapshot": False,
            "is_stale": False,
            "start_balance": 0.0,
            "start_month": "2025-12",
            "change_amount": 2500.0,
            "change_pct": None,
        },
        "Card": {
            "is_liability": True,
            "asset_group": None,
            "balance": 1500.0,
            "month": "2026-02",
            "needs_snapshot": False,
            "is_stale": False,
            "start_balance": 2000.0,
            "start_month": "2025-12",
            "change_amount": -500.0,
            "change_pct": -25.0,
        },
        "Car Loan": {
            "is_liability": True,
            "asset_group": None,
            "balance": 19500.0,
            "month": "2026-01",
            "needs_snapshot": False,
            "is_stale": False,
            "start_balance": 20000.0,
            "start_month": "2025-12",
            "change_amount": -500.0,
            "change_pct": -2.5,
        },
    }

    for name, expected_fields in expected.items():
        assert name in by_name
        actual_subset = {k: by_name[name].get(k) for k in expected_fields if k in by_name[name]}
        assert actual_subset == expected_fields, f"Mismatch for account {name!r}"
    assert [a["account_name"] for a in accounts] == sorted(expected)


# Criterion 6
def test_range_start_without_own_snapshot_anchors_to_carried_forward_baseline(client):
    _balances_household(client)
    data = _networth(client, start_month="2025-10", end_month="2026-02")

    series = data.get("net_worth_by_month", [])
    assert len(series) >= 2
    assert series[0] == {"month": "2025-10", "net_worth": 400000.0}
    assert series[-1] == {"month": "2026-02", "net_worth": 567500.0}

    change = data.get("change", {})
    assert change.get("start_net_worth") == 400000.0
    assert change.get("net_worth_change") == 167500.0
    assert change.get("net_worth_change_pct") == 41.9


# Criterion 7
def test_range_start_before_any_snapshot_yields_null_changes(client):
    _balances_household(client)
    data = _networth(client, start_month="2025-01", end_month="2026-02")

    assert data.get("totals", {}).get("net_worth") == 567500.0
    change = data.get("change", {})
    assert "start_net_worth" in change and change["start_net_worth"] is None
    assert "net_worth_change" in change and change["net_worth_change"] is None
    assert "net_worth_change_pct" in change and change["net_worth_change_pct"] is None

    for acct in data.get("accounts", []):
        assert "start_balance" in acct and acct["start_balance"] is None
        assert "change_amount" in acct and acct["change_amount"] is None
        assert "change_pct" in acct and acct["change_pct"] is None

    series = data.get("net_worth_by_month", [])
    assert len(series) >= 1
    assert series[0] == {"month": "2025-06", "net_worth": 400000.0}


# Criterion 8 (part 1: zero starting net worth)
def test_zero_starting_net_worth_has_null_pct_change(client):
    checking = _account(client, "Checking", "checking")
    card = _account(client, "Card", "credit")
    _balance(client, checking, "2026-01", 5000)
    _balance(client, card, "2026-01", 5000)
    _balance(client, checking, "2026-02", 8000)
    _balance(client, card, "2026-02", 5000)

    data = _networth(client, start_month="2026-01", end_month="2026-02")
    change = data.get("change", {})
    assert change.get("start_net_worth") == 0.0
    assert change.get("net_worth_change") == 3000.0
    assert "net_worth_change_pct" in change and change["net_worth_change_pct"] is None


# Criterion 8 (part 2: negative starting net worth)
def test_negative_starting_net_worth_pct_uses_abs_start(client):
    checking = _account(client, "Checking", "checking")
    loan = _account(client, "Loan", "loan")
    _balance(client, checking, "2026-01", 5000)
    _balance(client, loan, "2026-01", 15000)
    _balance(client, checking, "2026-02", 7000)
    _balance(client, loan, "2026-02", 12000)

    data = _networth(client, start_month="2026-01", end_month="2026-02")
    change = data.get("change", {})
    assert change.get("start_net_worth") == -10000.0
    assert change.get("net_worth_change") == 5000.0
    assert change.get("net_worth_change_pct") == 50.0


# Criterion 9
@pytest.mark.parametrize(
    "params",
    [
        {},
        {"start_month": "2026-05", "end_month": "2026-05"},
    ],
)
def test_single_snapshot_has_null_changes(client, params):
    checking = _account(client, "Checking", "checking")
    _balance(client, checking, "2026-05", 10000.0)

    data = _networth(client, **params)
    assert data.get("totals", {}).get("net_worth") == 10000.0

    change = data.get("change", {})
    assert "start_net_worth" in change and change["start_net_worth"] is None
    assert "net_worth_change" in change and change["net_worth_change"] is None
    assert "net_worth_change_pct" in change and change["net_worth_change_pct"] is None

    acct = data["accounts"][0]
    assert "change_amount" in acct and acct["change_amount"] is None
    assert "change_pct" in acct and acct["change_pct"] is None


# Criterion 10
def test_legacy_exact_month_filter_does_not_carry_forward(client):
    brokerage = _account(client, "Brokerage", "investment")
    _balance(client, brokerage, "2024-01", 9000.0)

    data = _networth(client, month="2025-06")
    assert data.get("totals", {}).get("net_worth") == 0.0

    acct = data["accounts"][0]
    assert acct.get("balance") is None
    assert acct.get("month") is None
    assert acct.get("needs_snapshot") is True
    assert "is_stale" in acct and acct["is_stale"] is False


# Criterion 11
def test_demo_database_all_time_one_year_and_last_month(client):
    from scripts.seed_demo_db import seed

    seed(client)
    home_resp = client.get("/api/home")
    assert home_resp.status_code == 200, home_resp.text
    home_nw = home_resp.json()["net_worth"]

    # All Time (no params)
    all_time = _networth(client)
    assert all_time.get("totals") == {
        "assets": 2165650.0,
        "liabilities": 311800.0,
        "net_worth": 1853850.0,
    }
    assert all_time["totals"]["net_worth"] == home_nw["total"]
    assert all_time.get("change", {}).get("net_worth_change") == 73800.0
    assert all_time["change"]["net_worth_change"] == home_nw["change_12m"]
    assert all_time["change"].get("net_worth_change_pct") == 4.1

    groups = all_time.get("asset_groups", [])
    assert [g["key"] for g in groups] == ["cash", "investments", "retirement", "property"]
    assert sum(g["total"] for g in groups) == 2165650.0
    assert all_time.get("unvested_equity_value") == 70000.0

    by_name = {a["account_name"]: a for a in all_time["accounts"]}
    rsu = by_name["Alex RSU Plan"]
    assert rsu.get("asset_group") == "investments"
    assert rsu.get("needs_snapshot") is True
    assert rsu.get("balance") is None
    assert "is_stale" in rsu and rsu["is_stale"] is False
    assert "change_amount" in rsu and rsu["change_amount"] is None

    funded = [a for a in all_time["accounts"] if not a["needs_snapshot"]]
    assert len(funded) == 7
    assert all("is_stale" in a and a["is_stale"] is False for a in funded)

    # 1 Year: start_month=<C-12>&end_month=<C>
    one_year = _networth(client, start_month=_month(12), end_month=_month(0))
    assert one_year.get("totals", {}).get("net_worth") == 1853850.0
    assert one_year.get("change", {}).get("net_worth_change") == 67650.0
    assert one_year["change"].get("net_worth_change_pct") == 3.8
    series_1y = one_year.get("net_worth_by_month", [])
    assert len(series_1y) == 12
    assert series_1y[0] == {"month": _month(12), "net_worth": 1786200.0}
    assert series_1y[-1] == {"month": _month(1), "net_worth": 1853850.0}

    # Last Month: start_month=<L-1>&end_month=<L>
    last_month = _networth(client, start_month=_month(2), end_month=_month(1))
    assert last_month.get("totals", {}).get("net_worth") == 1853850.0
    assert last_month.get("change", {}).get("net_worth_change") == 6150.0
    assert last_month["change"]["net_worth_change"] == home_nw["change_1m"]
    assert last_month["change"].get("net_worth_change_pct") == 0.3
