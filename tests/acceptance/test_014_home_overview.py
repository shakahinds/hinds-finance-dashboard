"""Home overview API, criteria 1–13 of specs/014-home-overview.md."""

from datetime import date, datetime, timezone

import pytest


def _month(months_ago):
    today = date.today()
    year, month = divmod(today.year * 12 + today.month - 1 - months_ago, 12)
    return f"{year:04d}-{month + 1:02d}"


def _home(client, month=None):
    response = client.get("/api/home", params={} if month is None else {"month": month})
    assert response.status_code == 200, response.text
    return response.json()


def _post(client, path, **fields):
    response = client.post(path, json=fields)
    assert response.status_code == 200, response.text
    return response


def _account(client, name, kind, **fields):
    return _post(client, "/api/accounts", name=name, type=kind, **fields).json()["id"]


def _balance(client, account, month, amount):
    _post(client, "/api/networth", account_id=account, month=month, balance=amount)


def _transaction(client, account, day, description, amount, category):
    fields = {} if category is None else {"category": category}
    _post(
        client,
        "/api/transactions",
        account_id=account,
        date=day,
        description=description,
        amount=amount,
        **fields,
    )


def _march_household(client, february=True):
    checking = _account(client, "Checking", "checking")
    savings = _account(client, "Savings", "savings")
    card = _account(client, "Card", "credit")
    rental = _account(client, "Rental House", "real_estate")
    for name, income in [
        ("Medical Claim Reimbursement", True),
        ("Rental Income", True),
        ("Rental Property Expenses", False),
    ]:
        _post(client, "/api/categories", name=name, is_income=income)
    for row in [
        (checking, "2026-03-01", "ACME PAYROLL", 5000, "Income"),
        (savings, "2026-03-28", "INTEREST PAID", 12.50, "Income"),
        (checking, "2026-03-02", "RENT FROM TENANT", 1800, "Rental Income"),
        (rental, "2026-03-02", "Rent - March", 1800, "Rental Income"),
        (rental, "2026-03-09", "Property tax Q1", -600, None),
        (checking, "2026-03-03", "MORTGAGE CO", -2000, "Rent/Mortgage"),
        (card, "2026-03-04", "FRESH MARKET", 300, "Groceries"),
        (checking, "2026-03-06", "DEBIT FRESH MARKET", -100, "Groceries"),
        (card, "2026-03-10", "FRESH MARKET REFUND", -25.50, "Groceries"),
        (card, "2026-03-11", "UNKNOWN MERCHANT", 19.99, "Uncategorized"),
        (checking, "2026-03-12", "TRANSFER TO SAVINGS", -500, "Transfer"),
        (savings, "2026-03-12", "TRANSFER FROM CHECKING", 500, "Transfer"),
        (checking, "2026-03-15", "ZELLE PAYMENT TO JORDAN", -80, "Transfer"),
        (checking, "2026-03-18", "CLINIC", -200, "Healthcare"),
        (checking, "2026-03-20", "PAYMENT TO CARD ENDING 1234", -900, "Transfer"),
        (card, "2026-03-20", "PAYMENT THANK YOU", -900, "Transfer"),
        (checking, "2026-03-22", "MYSTERY DEPOSIT", 75, None),
        (checking, "2026-03-25", "HEALTH PLAN CLAIM", 150, "Medical Claim Reimbursement"),
        (checking, "2026-03-26", "HARDWARE STORE", -40, None),
        (checking, "2026-03-27", "PLUMBER FOR RENTAL", -300, "Rental Property Expenses"),
    ]:
        _transaction(client, *row)
    if february:
        for row in [
            (checking, "2026-02-01", "ACME PAYROLL", 4800, "Income"),
            (checking, "2026-02-02", "RENT FROM TENANT", 1800, "Rental Income"),
            (checking, "2026-02-03", "MORTGAGE CO", -2000, "Rent/Mortgage"),
            (card, "2026-02-05", "FRESH MARKET", 410.25, "Groceries"),
            (checking, "2026-02-09", "CORNER SHOP", -15, None),
            (checking, "2026-02-20", "ROOF REPAIR FOR RENTAL", -450, "Rental Property Expenses"),
        ]:
            _transaction(client, *row)
    return checking, savings, card, rental


def test_empty_home_and_session_requirement(client):
    assert _home(client) == {
        "month": None,
        "net_worth": None,
        "cash_flow": None,
        "budget": None,
        "retirement": None,
        "attention": [],
    }
    client.cookies.clear()
    assert client.get("/api/home").status_code == 401


@pytest.mark.parametrize("with_history", [True, False])
def test_net_worth_carries_balances_forward(client, with_history):
    checking = _account(client, "Checking", "checking")
    brokerage = _account(client, "Brokerage", "investment")
    card = _account(client, "Card", "credit")
    loan = _account(client, "Car Loan", "loan")
    if with_history:
        _balance(client, checking, "2024-11", 4000)
    for account, amount in [(checking, 10000), (brokerage, 50000), (card, 2000), (loan, 20000)]:
        _balance(client, account, "2025-12", amount)
    _balance(client, brokerage, "2026-01", 53000)
    _balance(client, card, "2026-01", 1500)
    worth = _home(client)["net_worth"]
    assert worth == {
        "as_of_month": "2026-01",
        "total": 41500,
        "change_1m": 3500,
        "change_12m": 37500 if with_history else None,
    }
    assert worth["total"] == client.get("/api/networth").json()["totals"]["net_worth"]


def test_first_balance_has_no_comparisons(client):
    _balance(client, _account(client, "Checking", "checking"), "2026-01", 4000)
    assert _home(client)["net_worth"] == {
        "as_of_month": "2026-01",
        "total": 4000,
        "change_1m": None,
        "change_12m": None,
    }


@pytest.mark.parametrize("february", [True, False])
def test_march_cash_flow(client, february):
    _march_household(client, february)
    home = _home(client, "2026-03")
    assert home["month"] == "2026-03"
    assert home["cash_flow"] == {
        "income": 6812.50,
        "spending": 2864.49,
        "previous": {"month": "2026-02", "income": 6600, "spending": 2875.25} if february else None,
    }


def test_default_month_skips_month_in_progress(client):
    checking = _account(client, "Checking", "checking")
    for offset in [2, 0]:
        _transaction(client, checking, _month(offset) + "-01", "Shop", -10, "Groceries")
    assert _home(client)["month"] == _month(2)
    _transaction(client, checking, _month(1) + "-15", "Shop", -20, "Groceries")
    assert _home(client)["month"] == _month(1)


def test_requested_empty_month(client):
    _march_household(client)
    home = _home(client, "2026-07")
    assert home["month"] == "2026-07"
    assert home["cash_flow"] == {"income": 0, "spending": 0, "previous": None}
    assert home["budget"]["categories"] == []


@pytest.mark.parametrize("month", ["2026-13", "2026-3", "March"])
def test_invalid_month(client, month):
    assert client.get("/api/home", params={"month": month}).status_code == 422


def test_march_budget_progress(client):
    _march_household(client)
    ids = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    for category, amount, month in [
        ("Groceries", 350, "2026-03"),
        ("Healthcare", 50, "2026-03"),
        ("Rent/Mortgage", 2500, "2026-03"),
        ("Dining", 100, "2026-03"),
        ("Rental Property Expenses", 250, "2026-03"),
        ("Utilities", 0, "2026-03"),
        ("Income", 4000, "2026-03"),
        ("Groceries", 999, "2026-02"),
    ]:
        _post(client, "/api/budgets", category_id=ids[category], amount=amount, month=month)
    assert _home(client, "2026-03")["budget"] == {
        "budgeted": 3250,
        "spent": 2724.50,
        "over_count": 2,
        "categories": [
            {"category": "Rental Property Expenses", "budget": 250, "spent": 300, "over": True},
            {"category": "Groceries", "budget": 350, "spent": 374.50, "over": True},
            {"category": "Healthcare", "budget": 50, "spent": 50, "over": False},
            {"category": "Rent/Mortgage", "budget": 2500, "spent": 2000, "over": False},
            {"category": "Dining", "budget": 100, "spent": 0, "over": False},
        ],
    }


def test_march_without_budgets(client):
    _march_household(client)
    assert _home(client, "2026-03")["budget"] == {
        "budgeted": 0,
        "spent": 0,
        "over_count": 0,
        "categories": [],
    }


def test_retirement_matches_saved_plan_with_and_without_goal(client):
    account = _account(client, "Shaka 401(k)", "retirement", owner="Shaka", tax_treatment="pretax")
    _balance(client, account, "2026-01", 1500000)
    plan = {
        "annual_return_pct": 6.0,
        "inflation_pct": 2.5,
        "return_volatility_pct": 14.0,
        "people": [
            {
                "name": "Shaka",
                "birth_year": datetime.now(timezone.utc).year - 55,
                "retirement_age": 60,
            }
        ],
    }
    _post(client, "/api/retirement", **plan, retirement_spending_monthly=6000)
    reference = client.get("/api/retirement").json()
    simulation = reference["monte_carlo"]
    end = reference["summary"]["plan_end_year"]
    retirement = _home(client)["retirement"]
    assert 0 < retirement["success_pct"] < 100
    assert retirement == {
        "success_pct": simulation["success_pct"],
        "runs": simulation["runs"],
        "plan_end_year": end,
    }
    _post(client, "/api/retirement", **plan)
    assert _home(client)["retirement"] == {"success_pct": None, "runs": None, "plan_end_year": end}


def test_attention_moves_stale_cutoff_with_latest_balance(client):
    a, b, c, _ = [_account(client, name, "checking") for name in "ABCD"]
    for account, offset in [(a, 1), (b, 2), (c, 4)]:
        _balance(client, account, _month(offset), 100)
    missing = {"kind": "accounts_without_balance", "count": 1, "month": None}
    assert _home(client)["attention"] == [
        missing,
        {"kind": "stale_balances", "count": 2, "month": _month(1)},
    ]
    _balance(client, b, _month(0), 200)
    assert _home(client)["attention"] == [
        missing,
        {"kind": "stale_balances", "count": 2, "month": _month(0)},
    ]


def test_attention_when_all_balances_are_old(client):
    for name in "ABC":
        _balance(client, _account(client, name, "checking"), _month(4), 100)
    assert _home(client)["attention"] == [
        {"kind": "stale_balances", "count": 3, "month": _month(1)}
    ]


def test_attention_counts_only_report_month_bank_transactions(client):
    accounts = _march_household(client)
    uncategorized = {"kind": "uncategorized_transactions", "count": 3, "month": "2026-03"}
    assert _home(client, "2026-03")["attention"] == [
        {"kind": "accounts_without_balance", "count": 4, "month": None},
        uncategorized,
    ]
    for account in accounts:
        _balance(client, account, _month(1), 100)
    assert _home(client, "2026-03")["attention"] == [uncategorized]


def test_demo_overview_matches_detail_tabs(client):
    from scripts.seed_demo_db import seed

    seed(client)
    home = _home(client)
    assert home["month"] == _month(1)
    assert home["cash_flow"] == {
        "income": 12400,
        "spending": 3478.16,
        "previous": {"month": _month(2), "income": 12400, "spending": 3570.61},
    }
    budget = home["budget"]
    assert budget["budgeted"] == 3650
    assert budget["spent"] == 3462.17
    assert budget["over_count"] == 1
    assert budget["categories"][0] == {
        "category": "Groceries",
        "budget": 600,
        "spent": 613.56,
        "over": True,
    }
    mortgage = next(c for c in budget["categories"] if c["category"] == "Rent/Mortgage")
    assert mortgage["spent"] == 2400
    assert mortgage["over"] is False
    assert home["net_worth"] == {
        "as_of_month": _month(1),
        "change_1m": 6150,
        "change_12m": 73800,
        "total": client.get("/api/networth").json()["totals"]["net_worth"],
    }
    assert (
        home["retirement"]["success_pct"]
        == client.get("/api/retirement").json()["monte_carlo"]["success_pct"]
    )
    assert home["attention"] == [{"kind": "accounts_without_balance", "count": 1, "month": None}]
    months = sorted(client.get("/api/spending/baseline").json()["months"], key=lambda m: m["month"])
    for month in (months[0], months[-1]):
        assert _home(client, month["month"])["cash_flow"]["spending"] == month["total"]
