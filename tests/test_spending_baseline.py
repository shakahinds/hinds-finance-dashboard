"""GET /api/spending/baseline: household spending over the last 12 complete
months, used as the Retirement tab's spending-goal default.

Credit cards record charges as positive and payments as negative; checking
records spending as negative. Card payments and moves between the household's
own accounts must not count; payments to people (Zelle "Payment To …") must.
"""

from datetime import date


def _month(offset):
    """'YYYY-MM' for `offset` months before the current month."""
    today = date.today()
    index = today.year * 12 + today.month - 1 - offset
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _account(client, name, type_):
    resp = client.post("/api/accounts", json={"name": name, "type": type_})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _txn(client, account_id, offset, description, amount, category):
    resp = client.post(
        "/api/transactions",
        json={
            "account_id": account_id,
            "date": f"{_month(offset)}-15",
            "description": description,
            "amount": amount,
            "category": category,
        },
    )
    assert resp.status_code == 200, resp.text


def test_counts_spending_once_and_skips_transfers(client):
    card = _account(client, "Metro Credit Card", "credit")
    checking = _account(client, "Metro Checking", "checking")
    savings = _account(client, "Harbor Vacation", "savings")

    # Last month: 100 - 20 + 250 + 2000 = 2,330 of real spending.
    _txn(client, card, 1, "Whole Foods", 100.0, "Groceries")
    _txn(client, card, 1, "Return - Target", -20.0, "Shopping")
    _txn(client, card, 1, "Payment Thank You - Web", -500.0, "Transfer")
    _txn(client, checking, 1, "Payment To Metro Card Ending IN 2222", -300.0, "Uncategorized")
    _txn(client, checking, 1, "Harbor Savings Transfer", -1000.0, "Transfer")
    _txn(client, checking, 1, "Zelle Payment To Cano Plumbing", -250.0, "Transfer")
    _txn(client, checking, 1, "Metro Mortgage ACH", -2000.0, "Rent/Mortgage")
    _txn(client, checking, 1, "Payroll", 5000.0, "Income")
    _txn(
        client, checking, 1, "Zelle Payment To Pat Rivera", -1320.0, "Rental Property Expenses"
    )
    _txn(client, checking, 1, "Venmo cashout", 40.0, "Uncategorized")
    _txn(client, savings, 1, "Withdrawal", -700.0, "Uncategorized")
    # Two months ago: 670 + 500 doctor − 500 reimbursed = 670.
    _txn(client, checking, 2, "Restaurant", -670.0, "Dining")
    _txn(client, card, 2, "Dr Kong clinic", 500.0, "Healthcare")
    _txn(client, checking, 2, "Healthwise Claim Paid", 500.0, "Medical Claim Reimbursement")
    # Outside the window: the current month and 13 months ago.
    _txn(client, checking, 0, "This month", -999.0, "Dining")
    _txn(client, checking, 13, "Too old", -999.0, "Dining")

    data = client.get("/api/spending/baseline").json()
    assert data["window_start"] == _month(12)
    assert data["window_end"] == _month(1)
    assert data["months"] == [
        {"month": _month(2), "total": 670.0, "mortgage": 0.0},
        {"month": _month(1), "total": 2330.0, "mortgage": 2000.0},
    ]
    assert data["months_used"] == 2
    assert data["average_monthly"] == 1500.0
    assert data["median_monthly"] == 1500.0
    assert data["median_monthly_ex_mortgage"] == 500.0  # median of 670 and 330
    assert data["excluded_transfers_monthly"] == 900.0  # (500 + 300 + 1000) / 2
    by_category = {c["category"]: c["average_monthly"] for c in data["by_category"]}
    assert by_category == {
        "Rent/Mortgage": 1000.0,
        "Dining": 335.0,
        "Transfer": 125.0,
        "Groceries": 50.0,
        "Shopping": -10.0,
        "Healthcare": 0.0,
    }
    assert data["emergency_fund"] is None


def test_median_resists_an_outlier_month_and_sizes_emergency_fund(client):
    checking = _account(client, "Checking", "checking")
    for offset, amount in [(1, 100.0), (2, 200.0), (3, 900.0)]:
        _txn(client, checking, offset, "Spend", -amount, "Shopping")
    emergency = _account(client, "Harbor Emergency Fund", "savings")
    _account(client, "Harbor Vacations", "savings")
    resp = client.post(
        "/api/networth", json={"month": _month(1), "account_id": emergency, "balance": 1000.0}
    )
    assert resp.status_code == 200, resp.text

    data = client.get("/api/spending/baseline").json()
    assert data["average_monthly"] == 400.0
    assert data["median_monthly"] == 200.0
    assert data["median_monthly_ex_mortgage"] == 200.0
    assert data["emergency_fund"] == {
        "accounts": ["Harbor Emergency Fund"],
        "balance": 1000.0,
        "months_covered": 5.0,
    }


def test_no_transactions(client):
    data = client.get("/api/spending/baseline").json()
    assert data["months_used"] == 0
    assert data["average_monthly"] is None
    assert data["median_monthly"] is None
