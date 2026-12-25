"""Cash flow API acceptance tests, criteria 1–11 of specs/015-cash-flow-view-income-spending-a.md."""

from datetime import date

import pytest


def _month(months_ago):
    today = date.today()
    year, month = divmod(today.year * 12 + today.month - 1 - months_ago, 12)
    return f"{year:04d}-{month + 1:02d}"


def _shift_ym(ym, delta):
    year_str, month_str = ym.split("-")
    year, month = divmod(int(year_str) * 12 + int(month_str) - 1 + delta, 12)
    return f"{year:04d}-{month + 1:02d}"


def _empty_month_entry(ym):
    return {
        "month": ym,
        "income": 0.0,
        "spending": 0.0,
        "net": 0.0,
        "savings_rate": None,
        "has_transactions": False,
    }


def _cashflow(client, month=None):
    params = {} if month is None else {"month": month}
    response = client.get("/api/cashflow", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def _cashflow_transactions(client, month, kind, category):
    response = client.get(
        "/api/cashflow/transactions",
        params={"month": month, "kind": kind, "category": category},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _post(client, path, **fields):
    response = client.post(path, json=fields)
    assert response.status_code == 200, response.text
    return response


def _account(client, name, kind, **fields):
    return _post(client, "/api/accounts", name=name, type=kind, **fields).json()["id"]


def _transaction(client, account, day, description, amount, category=None):
    fields = {} if category is None else {"category": category}
    return _post(
        client,
        "/api/transactions",
        account_id=account,
        date=day,
        description=description,
        amount=amount,
        **fields,
    )


def _march_household(client):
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
        (checking, "2026-02-01", "ACME PAYROLL", 4800, "Income"),
        (checking, "2026-02-02", "RENT FROM TENANT", 1800, "Rental Income"),
        (checking, "2026-02-03", "MORTGAGE CO", -2000, "Rent/Mortgage"),
        (card, "2026-02-05", "FRESH MARKET", 410.25, "Groceries"),
        (checking, "2026-02-09", "CORNER SHOP", -15, None),
        (checking, "2026-02-20", "ROOF REPAIR FOR RENTAL", -450, "Rental Property Expenses"),
    ]:
        _transaction(client, *row)
    return checking, savings, card, rental


def _assert_transactions_response(body, *, month, kind, category, total, rows):
    assert set(body.keys()) == {"month", "kind", "category", "total", "transactions"}
    assert body["month"] == month
    assert body["kind"] == kind
    assert body["category"] == category
    assert body["total"] == total
    txs = body["transactions"]
    assert len(txs) == len(rows)
    seen_ids = set()
    for tx in txs:
        assert set(tx.keys()) == {
            "id",
            "date",
            "description",
            "account_name",
            "amount",
            "category",
            "counted",
        }
        assert isinstance(tx["id"], int)
        seen_ids.add(tx["id"])
    assert len(seen_ids) == len(txs)
    actual_rows = [
        (
            tx["date"],
            tx["description"],
            tx["account_name"],
            tx["amount"],
            tx["category"],
            tx["counted"],
        )
        for tx in txs
    ]
    assert actual_rows == rows


# Criterion 1: Empty database response and 401 when unauthenticated.
def test_empty_cashflow_and_session_requirement(client):
    assert _cashflow(client) == {
        "month": None,
        "months": [],
        "totals": None,
        "categories": None,
    }
    client.cookies.clear()
    assert client.get("/api/cashflow").status_code == 401
    assert (
        client.get(
            "/api/cashflow/transactions",
            params={"month": "2026-03", "kind": "spending", "category": "Groceries"},
        ).status_code
        == 401
    )


def test_no_bank_transaction_before_current_month_returns_null_month(client):
    checking = _account(client, "Checking", "checking")
    rental = _account(client, "Rental House", "real_estate")
    _transaction(client, rental, f"{_month(1)}-05", "Rent", 1800, "Income")
    _transaction(client, checking, f"{_month(0)}-01", "ACME PAYROLL", 5000, "Income")
    assert _cashflow(client) == {
        "month": None,
        "months": [],
        "totals": None,
        "categories": None,
    }


# Criterion 2: March household 12-month window and totals.
def test_march_household_window_and_totals(client):
    _march_household(client)
    data = _cashflow(client, "2026-03")
    expected_months = [_shift_ym("2026-03", delta) for delta in range(-11, 1)]
    assert data["month"] == "2026-03"
    assert [entry["month"] for entry in data["months"]] == expected_months
    assert data["months"][:10] == [_empty_month_entry(m) for m in expected_months[:10]]
    assert data["months"][10] == {
        "month": "2026-02",
        "income": 6600.0,
        "spending": 2875.25,
        "net": 3724.75,
        "savings_rate": 56.4,
        "has_transactions": True,
    }
    assert data["months"][11] == {
        "month": "2026-03",
        "income": 6812.5,
        "spending": 2864.49,
        "net": 3948.01,
        "savings_rate": 58.0,
        "has_transactions": True,
    }
    assert data["totals"] == {
        "income": 13412.5,
        "spending": 5739.74,
        "net": 7672.76,
        "savings_rate": 57.2,
    }


# Criterion 3: March household category breakdown.
def test_march_household_categories(client):
    _march_household(client)
    data = _cashflow(client, "2026-03")
    assert data["categories"] == {
        "income": [
            {"category": "Income", "amount": 5012.5, "count": 2},
            {"category": "Rental Income", "amount": 1800.0, "count": 1},
        ],
        "spending": [
            {"category": "Rent/Mortgage", "amount": 2000.0, "count": 1},
            {"category": "Groceries", "amount": 374.5, "count": 3},
            {"category": "Rental Property Expenses", "amount": 300.0, "count": 1},
            {"category": "Transfer", "amount": 80.0, "count": 1},
            {"category": "Uncategorized", "amount": 59.99, "count": 2},
            {"category": "Healthcare", "amount": 50.0, "count": 2},
        ],
    }
    income_names = [c["category"] for c in data["categories"]["income"]]
    spending_names = [c["category"] for c in data["categories"]["spending"]]
    assert "Medical Claim Reimbursement" not in income_names
    assert "Medical Claim Reimbursement" not in spending_names
    assert (
        round(sum(c["amount"] for c in data["categories"]["spending"]), 2)
        == data["months"][11]["spending"]
    )
    assert (
        round(sum(c["amount"] for c in data["categories"]["income"]), 2)
        == data["months"][11]["income"]
    )


# Criterion 4: March household spending category click-through transactions.
@pytest.mark.parametrize(
    ("category", "expected_total", "expected_rows"),
    [
        (
            "Healthcare",
            50.0,
            [
                (
                    "2026-03-25",
                    "HEALTH PLAN CLAIM",
                    "Checking",
                    150.0,
                    "Medical Claim Reimbursement",
                    -150.0,
                ),
                ("2026-03-18", "CLINIC", "Checking", -200.0, "Healthcare", 200.0),
            ],
        ),
        (
            "Groceries",
            374.5,
            [
                ("2026-03-10", "FRESH MARKET REFUND", "Card", -25.5, "Groceries", -25.5),
                ("2026-03-06", "DEBIT FRESH MARKET", "Checking", -100.0, "Groceries", 100.0),
                ("2026-03-04", "FRESH MARKET", "Card", 300.0, "Groceries", 300.0),
            ],
        ),
        (
            "Transfer",
            80.0,
            [
                ("2026-03-15", "ZELLE PAYMENT TO JORDAN", "Checking", -80.0, "Transfer", 80.0),
            ],
        ),
        (
            "Uncategorized",
            59.99,
            [
                ("2026-03-26", "HARDWARE STORE", "Checking", -40.0, None, 40.0),
                ("2026-03-11", "UNKNOWN MERCHANT", "Card", 19.99, "Uncategorized", 19.99),
            ],
        ),
    ],
)
def test_march_household_spending_transactions(client, category, expected_total, expected_rows):
    _march_household(client)
    body = _cashflow_transactions(client, "2026-03", "spending", category)
    _assert_transactions_response(
        body,
        month="2026-03",
        kind="spending",
        category=category,
        total=expected_total,
        rows=expected_rows,
    )


# Criterion 5: March household income category transactions and zero-count categories.
def test_march_household_income_and_empty_category_transactions(client):
    _march_household(client)
    _assert_transactions_response(
        _cashflow_transactions(client, "2026-03", "income", "Income"),
        month="2026-03",
        kind="income",
        category="Income",
        total=5012.5,
        rows=[
            ("2026-03-28", "INTEREST PAID", "Savings", 12.5, "Income", 12.5),
            ("2026-03-01", "ACME PAYROLL", "Checking", 5000.0, "Income", 5000.0),
        ],
    )
    _assert_transactions_response(
        _cashflow_transactions(client, "2026-03", "income", "Rental Income"),
        month="2026-03",
        kind="income",
        category="Rental Income",
        total=1800.0,
        rows=[
            ("2026-03-02", "RENT FROM TENANT", "Checking", 1800.0, "Rental Income", 1800.0),
        ],
    )
    _assert_transactions_response(
        _cashflow_transactions(client, "2026-03", "income", "Medical Claim Reimbursement"),
        month="2026-03",
        kind="income",
        category="Medical Claim Reimbursement",
        total=0.0,
        rows=[],
    )
    _assert_transactions_response(
        _cashflow_transactions(client, "2026-03", "spending", "Dining"),
        month="2026-03",
        kind="spending",
        category="Dining",
        total=0.0,
        rows=[],
    )


# Criterion 6: Every category in GET /api/cashflow reconciles with GET /api/cashflow/transactions.
def test_march_household_categories_reconcile_with_transactions(client):
    _march_household(client)
    cashflow = _cashflow(client, "2026-03")
    assert cashflow["categories"]["income"]
    assert cashflow["categories"]["spending"]
    for kind in ("income", "spending"):
        for entry in cashflow["categories"][kind]:
            detail = _cashflow_transactions(client, "2026-03", kind, entry["category"])
            assert detail["total"] == entry["amount"]
            assert len(detail["transactions"]) == entry["count"]
            assert round(sum(tx["counted"] for tx in detail["transactions"]), 2) == detail["total"]


# Criterion 7: Edge months (non-bank-only month, negative savings rate, zero income).
def test_march_household_with_edge_months(client):
    checking, _, card, rental = _march_household(client)
    for row in [
        (rental, "2025-11-02", "Rent - November", 1800, "Rental Income"),
        (checking, "2025-12-01", "ACME PAYROLL", 1000, "Income"),
        (checking, "2025-12-03", "MORTGAGE CO", -2000, "Rent/Mortgage"),
        (card, "2026-01-10", "FRESH MARKET", 100, "Groceries"),
    ]:
        _transaction(client, *row)

    data = _cashflow(client, "2026-03")
    expected_months = [_shift_ym("2026-03", delta) for delta in range(-11, 1)]
    assert [entry["month"] for entry in data["months"]] == expected_months
    assert data["months"][:7] == [_empty_month_entry(m) for m in expected_months[:7]]

    by_month = {entry["month"]: entry for entry in data["months"]}
    assert by_month["2025-11"] == {
        "month": "2025-11",
        "income": 0.0,
        "spending": 0.0,
        "net": 0.0,
        "savings_rate": None,
        "has_transactions": False,
    }
    assert by_month["2025-12"] == {
        "month": "2025-12",
        "income": 1000.0,
        "spending": 2000.0,
        "net": -1000.0,
        "savings_rate": -100.0,
        "has_transactions": True,
    }
    assert by_month["2026-01"] == {
        "month": "2026-01",
        "income": 0.0,
        "spending": 100.0,
        "net": -100.0,
        "savings_rate": None,
        "has_transactions": True,
    }
    assert by_month["2026-02"] == {
        "month": "2026-02",
        "income": 6600.0,
        "spending": 2875.25,
        "net": 3724.75,
        "savings_rate": 56.4,
        "has_transactions": True,
    }
    assert by_month["2026-03"] == {
        "month": "2026-03",
        "income": 6812.5,
        "spending": 2864.49,
        "net": 3948.01,
        "savings_rate": 58.0,
        "has_transactions": True,
    }
    assert data["totals"] == {
        "income": 14412.5,
        "spending": 7839.74,
        "net": 6572.76,
        "savings_rate": 45.6,
    }


# Criterion 8: Default month skips C, matches GET /api/home, and explicit month=C works.
def test_default_month_selection_and_explicit_current_month(client):
    c_month = _month(0)
    l_month = _month(1)
    before_l = _month(2)
    checking = _account(client, "Checking", "checking")
    _transaction(client, checking, f"{before_l}-10", "ACME PAYROLL", 100, "Income")
    _transaction(client, checking, f"{c_month}-01", "ACME PAYROLL", 100, "Income")

    first = _cashflow(client)
    home_first = client.get("/api/home")
    assert home_first.status_code == 200, home_first.text
    assert first["month"] == before_l
    assert first["month"] == home_first.json()["month"]
    assert len(first["months"]) == 12
    assert first["months"][-1]["month"] == before_l
    assert first["months"][-1]["income"] == 100.0

    _transaction(client, checking, f"{l_month}-10", "ACME PAYROLL", 100, "Income")
    second = _cashflow(client)
    home_second = client.get("/api/home")
    assert home_second.status_code == 200, home_second.text
    assert second["month"] == l_month
    assert second["month"] == home_second.json()["month"]

    explicit_c = _cashflow(client, c_month)
    assert explicit_c["month"] == c_month
    assert [entry["month"] for entry in explicit_c["months"]] == [
        _month(i) for i in range(11, -1, -1)
    ]
    assert explicit_c["months"][-1] == {
        "month": c_month,
        "income": 100.0,
        "spending": 0.0,
        "net": 100.0,
        "savings_rate": 100.0,
        "has_transactions": True,
    }


# Criterion 9: Agreement with GET /api/home cash_flow and cash_flow.previous.
def test_march_household_matches_home_cash_flow(client):
    _march_household(client)
    cashflow = _cashflow(client, "2026-03")
    home_resp = client.get("/api/home", params={"month": "2026-03"})
    assert home_resp.status_code == 200, home_resp.text
    home_cf = home_resp.json()["cash_flow"]

    assert cashflow["months"][-1]["income"] == home_cf["income"]
    assert cashflow["months"][-1]["spending"] == home_cf["spending"]
    assert cashflow["months"][-2]["month"] == home_cf["previous"]["month"]
    assert cashflow["months"][-2]["income"] == home_cf["previous"]["income"]
    assert cashflow["months"][-2]["spending"] == home_cf["previous"]["spending"]


# Criterion 10: Query parameter validation (422s).
@pytest.mark.parametrize("bad_month", ["2026-13", "2026-3", "March", "2026-00"])
def test_cashflow_invalid_month_returns_422(client, bad_month):
    assert client.get("/api/cashflow", params={"month": bad_month}).status_code == 422


@pytest.mark.parametrize(
    "params",
    [
        {"kind": "spending", "category": "Groceries"},
        {"month": "2026-03", "category": "Groceries"},
        {"month": "2026-03", "kind": "spending"},
        {"month": "2026-03", "kind": "transfer", "category": "Groceries"},
        {"month": "2026-03", "kind": "spending", "category": ""},
        {"month": "2026-13", "kind": "spending", "category": "Groceries"},
        {"month": "2026-3", "kind": "spending", "category": "Groceries"},
        {"month": "March", "kind": "spending", "category": "Groceries"},
        {"month": "2026-00", "kind": "spending", "category": "Groceries"},
    ],
)
def test_cashflow_transactions_invalid_or_missing_params_returns_422(client, params):
    assert client.get("/api/cashflow/transactions", params=params).status_code == 422


# Criterion 11: Demo seed end-to-end consistency with baseline and Home.
def test_demo_seed_cashflow_matches_baseline_and_home(client):
    from scripts.seed_demo_db import seed

    seed(client)
    l_month = _month(1)

    baseline_resp = client.get("/api/spending/baseline")
    assert baseline_resp.status_code == 200, baseline_resp.text
    baseline_months = baseline_resp.json()["months"]
    assert [m["month"] for m in baseline_months] == [_month(i) for i in range(12, 0, -1)]

    home_resp = client.get("/api/home")
    assert home_resp.status_code == 200, home_resp.text
    home = home_resp.json()

    cashflow = _cashflow(client)
    assert cashflow["month"] == l_month
    assert [m["month"] for m in cashflow["months"]] == [m["month"] for m in baseline_months]

    for entry, base in zip(cashflow["months"], baseline_months):
        assert entry["income"] == 12400.0
        assert entry["has_transactions"] is True
        assert entry["spending"] == base["total"]

    assert cashflow["months"][-1] == {
        "month": l_month,
        "income": 12400.0,
        "spending": 3478.16,
        "net": 8921.84,
        "savings_rate": 72.0,
        "has_transactions": True,
    }
    assert cashflow["months"][-1]["spending"] == home["cash_flow"]["spending"]

    assert cashflow["totals"] == {
        "income": 148800.0,
        "spending": 42071.54,
        "net": 106728.46,
        "savings_rate": 71.7,
    }

    assert cashflow["categories"] == {
        "income": [{"category": "Income", "amount": 12400.0, "count": 2}],
        "spending": [
            {"category": "Rent/Mortgage", "amount": 2400.0, "count": 1},
            {"category": "Groceries", "amount": 613.56, "count": 4},
            {"category": "Utilities", "amount": 244.24, "count": 1},
            {"category": "Dining", "amount": 118.46, "count": 1},
            {"category": "Transportation", "amount": 85.91, "count": 1},
            {"category": "Subscriptions", "amount": 15.99, "count": 1},
        ],
    }

    groceries = _cashflow_transactions(client, l_month, "spending", "Groceries")
    assert groceries["total"] == 613.56
    assert len(groceries["transactions"]) == 4
    for tx in groceries["transactions"]:
        assert tx["description"] == "FRESH MARKET"
        assert tx["account_name"] == "Demo Credit Card"

    for kind in ("income", "spending"):
        for entry in cashflow["categories"][kind]:
            detail = _cashflow_transactions(client, l_month, kind, entry["category"])
            for tx in detail["transactions"]:
                assert "PAYMENT" not in tx["description"].upper()
    transfer_detail = _cashflow_transactions(client, l_month, "spending", "Transfer")
    assert transfer_detail["transactions"] == []


# Shared rules: keyword precedence, tie-break ordering, same-date id ordering, savings_rate > 100.
def test_shared_rules_keywords_tie_breaks_and_negative_spending(client):
    checking = _account(client, "Checking", "checking")
    savings = _account(client, "Savings", "savings")
    card = _account(client, "Card", "credit")
    brokerage = _account(client, "Brokerage", "investment")
    _post(client, "/api/categories", name="Medical Claim Reimbursement", is_income=True)
    _post(client, "/api/categories", name="Food & Drink", is_income=False)

    for row in [
        (checking, "2026-04-01", "ACME PAYROLL", 1000, "Income"),
        # Card payment keywords (case-insensitive), including "payment to metro card" vs "payment to ".
        (checking, "2026-04-05", "Autopay Credit Card", -200, "Transfer"),
        (checking, "2026-04-06", "AUTOMATIC PAYMENT - VISA", -300, "Uncategorized"),
        (checking, "2026-04-07", "Payment to Metro Card", -400, "Transfer"),
        # P2P transfer keywords on the same date to verify id-descending tie-break.
        (checking, "2026-04-15", "Payment to Alex", -10, "Transfer"),
        (checking, "2026-04-15", "Apple Cash Sent Jamie", -10, "Transfer"),
        (checking, "2026-04-15", "Cash App *Sam", -10, "Transfer"),
        (checking, "2026-04-15", "Venmo *Taylor", -10, "Transfer"),
        # Excluded account/category combinations.
        (savings, "2026-04-10", "ATM WITHDRAWAL", -50, "Shopping"),
        (card, "2026-04-11", "PROMO CREDIT", 100, "Income"),
        (brokerage, "2026-04-12", "DIVIDEND", 500, "Income"),
        (brokerage, "2026-04-12", "ADVISORY FEE", -50, "Fees/Interest"),
        # Equal amounts for category alphabetical tie-break and special characters in category names.
        (card, "2026-04-18", "BANK FEE", 20, "Fees/Interest"),
        (card, "2026-04-19", "BISTRO", 20, "Food & Drink"),
        (card, "2026-04-20", "CAFE", 20, "Dining"),
        # Credit-card reimbursement large enough to make total spending negative (savings_rate > 100).
        (card, "2026-04-25", "INSURANCE ADJUSTMENT", -145, "Medical Claim Reimbursement"),
    ]:
        _transaction(client, *row)

    data = _cashflow(client, "2026-04")
    assert data["months"][-1] == {
        "month": "2026-04",
        "income": 1000.0,
        "spending": -45.0,
        "net": 1045.0,
        "savings_rate": 104.5,
        "has_transactions": True,
    }
    assert data["categories"]["spending"] == [
        {"category": "Transfer", "amount": 40.0, "count": 4},
        {"category": "Dining", "amount": 20.0, "count": 1},
        {"category": "Fees/Interest", "amount": 20.0, "count": 1},
        {"category": "Food & Drink", "amount": 20.0, "count": 1},
        {"category": "Healthcare", "amount": -145.0, "count": 1},
    ]

    transfers = _cashflow_transactions(client, "2026-04", "spending", "Transfer")["transactions"]
    assert [tx["description"] for tx in transfers] == [
        "Venmo *Taylor",
        "Cash App *Sam",
        "Apple Cash Sent Jamie",
        "Payment to Alex",
    ]
    assert [tx["id"] for tx in transfers] == sorted([tx["id"] for tx in transfers], reverse=True)

    food_detail = _cashflow_transactions(client, "2026-04", "spending", "Food & Drink")
    assert food_detail["total"] == 20.0
    assert len(food_detail["transactions"]) == 1
