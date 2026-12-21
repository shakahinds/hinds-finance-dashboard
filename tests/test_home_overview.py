"""GET /api/home edge cases found in review of spec 014 (the acceptance tests
in tests/acceptance/test_014_home_overview.py cover the criteria)."""


def _post(client, path, **fields):
    response = client.post(path, json=fields)
    assert response.status_code == 200, response.text
    return response.json()


def _account(client, name, kind):
    return _post(client, "/api/accounts", name=name, type=kind)["id"]


def test_net_worth_total_matches_networth_tab_to_the_cent(client):
    # 1000 - 100.01 + 100.015 rounds to 1000.00 when added in that order, and
    # to 1000.01 when assets and debts are added up separately first, as the
    # Net Worth tab does.
    for name, kind, month, balance in [
        ("Checking", "checking", "2026-01", 1000),
        ("Card", "credit", "2026-02", 100.01),
        ("Savings", "savings", "2026-03", 100.015),
    ]:
        _post(
            client,
            "/api/networth",
            account_id=_account(client, name, kind),
            month=month,
            balance=balance,
        )
    reference = client.get("/api/networth").json()["totals"]["net_worth"]
    assert reference == 1000.01
    assert client.get("/api/home").json()["net_worth"]["total"] == reference


def test_budget_that_rounds_to_zero_is_not_a_budget(client):
    checking = _account(client, "Checking", "checking")
    _post(
        client,
        "/api/transactions",
        account_id=checking,
        date="2026-03-05",
        description="CORNER BISTRO",
        amount=-40,
        category="Dining",
    )
    ids = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    _post(client, "/api/budgets", category_id=ids["Dining"], month="2026-03", amount=0.001)
    _post(client, "/api/budgets", category_id=ids["Groceries"], month="2026-03", amount=100)
    response = client.get("/api/home", params={"month": "2026-03"})
    assert response.status_code == 200, response.text
    assert response.json()["budget"] == {
        "budgeted": 100.0,
        "spent": 0.0,
        "over_count": 0,
        "categories": [{"category": "Groceries", "budget": 100.0, "spent": 0.0, "over": False}],
    }


def test_report_month_in_year_9999_counts_its_transactions(client):
    checking = _account(client, "Checking", "checking")
    _post(
        client,
        "/api/transactions",
        account_id=checking,
        date="9999-12-05",
        description="HARDWARE STORE",
        amount=-75,
        category="Shopping",
    )
    cash_flow = client.get("/api/home", params={"month": "9999-12"}).json()["cash_flow"]
    assert cash_flow["spending"] == 75.0
