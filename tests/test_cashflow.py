"""Edge cases for GET /api/cashflow and GET /api/cashflow/transactions (spec 015)
beyond the acceptance tests: shared rules kept identical for the baseline,
empty categories, signs, and month arithmetic at the edges."""


def _account(client, name, kind):
    resp = client.post("/api/accounts", json={"name": name, "type": kind})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _txn(client, account_id, day, description, amount, category=None):
    body = {"account_id": account_id, "date": day, "description": description, "amount": amount}
    if category is not None:
        body["category"] = category
    resp = client.post("/api/transactions", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _detail(client, month, kind, category):
    resp = client.get(
        "/api/cashflow/transactions",
        params={"month": month, "kind": kind, "category": category},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_month_with_no_transactions_reports_zeros_and_empty_categories(client):
    checking = _account(client, "Checking", "checking")
    _txn(client, checking, "2026-01-05", "ACME PAYROLL", 100, "Income")

    data = client.get("/api/cashflow", params={"month": "2026-06"}).json()

    assert data["month"] == "2026-06"
    assert len(data["months"]) == 12
    assert data["months"][-1] == {
        "month": "2026-06",
        "income": 0.0,
        "spending": 0.0,
        "net": 0.0,
        "savings_rate": None,
        "has_transactions": False,
    }
    assert data["categories"] == {"income": [], "spending": []}
    january = next(m for m in data["months"] if m["month"] == "2026-01")
    assert january["income"] == 100.0
    assert data["totals"] == {"income": 100.0, "spending": 0.0, "net": 100.0, "savings_rate": 100.0}


def test_window_ending_in_year_9999_does_not_run_past_the_year(client):
    checking = _account(client, "Checking", "checking")
    _txn(client, checking, "9999-12-05", "ACME PAYROLL", 250, "Income")

    data = client.get("/api/cashflow", params={"month": "9999-12"}).json()

    assert [m["month"] for m in data["months"]][0] == "9999-01"
    assert data["months"][-1]["income"] == 250.0
    detail = _detail(client, "9999-12", "income", "Income")
    assert detail["total"] == 250.0


def test_window_crosses_the_year_end(client):
    data = client.get("/api/cashflow", params={"month": "2027-01"}).json()
    months = [m["month"] for m in data["months"]]
    assert months[0] == "2026-02"
    assert months[-2:] == ["2026-12", "2027-01"]


def test_empty_category_counts_as_uncategorized(client, db_conn):
    checking = _account(client, "Checking", "checking")
    empty_id = _txn(client, checking, "2026-05-03", "FARMERS STAND", -12.5, "Groceries")
    db_conn.execute("UPDATE transactions SET category = '' WHERE id = ?", (empty_id,))
    db_conn.commit()
    _txn(client, checking, "2026-05-04", "KIOSK", -7.5)

    data = client.get("/api/cashflow", params={"month": "2026-05"}).json()
    assert data["categories"]["spending"] == [
        {"category": "Uncategorized", "amount": 20.0, "count": 2}
    ]
    detail = _detail(client, "2026-05", "spending", "Uncategorized")
    assert [(t["description"], t["category"], t["counted"]) for t in detail["transactions"]] == [
        ("KIOSK", None, 7.5),
        ("FARMERS STAND", "", 12.5),
    ]


def test_zero_amount_counts_as_zero_not_negative_zero(client):
    checking = _account(client, "Checking", "checking")
    _txn(client, checking, "2026-05-03", "VOIDED PURCHASE", 0, "Shopping")

    detail = _detail(client, "2026-05", "spending", "Shopping")
    assert detail["total"] == 0.0
    assert str(detail["total"]) == "0.0"
    assert str(detail["transactions"][0]["counted"]) == "0.0"
    data = client.get("/api/cashflow", params={"month": "2026-05"}).json()
    assert str(data["months"][-1]["spending"]) == "0.0"
    assert data["categories"]["spending"] == [{"category": "Shopping", "amount": 0.0, "count": 1}]


def test_reimbursement_on_savings_counts_toward_neither(client):
    savings = _account(client, "Savings", "savings")
    client.post("/api/categories", json={"name": "Medical Claim Reimbursement", "is_income": True})
    _txn(client, savings, "2026-05-03", "HEALTH PLAN CLAIM", 90, "Medical Claim Reimbursement")

    data = client.get("/api/cashflow", params={"month": "2026-05"}).json()
    assert data["months"][-1]["income"] == 0.0
    assert data["months"][-1]["spending"] == 0.0
    assert data["months"][-1]["has_transactions"] is True
    assert data["categories"] == {"income": [], "spending": []}


def test_rental_costs_count_here_but_never_in_the_baseline(client):
    from datetime import date

    today = date.today()
    index = today.year * 12 + today.month - 2
    last = f"{index // 12:04d}-{index % 12 + 1:02d}"
    checking = _account(client, "Checking", "checking")
    client.post("/api/categories", json={"name": "Rental Property Expenses", "is_income": False})
    _txn(client, checking, f"{last}-03", "PLUMBER", -300, "Rental Property Expenses")
    # Worded like a card payment: the baseline must still not report it as
    # an excluded transfer, since rental costs are left out before that rule.
    _txn(client, checking, f"{last}-04", "HOA AUTOPAY", -200, "Rental Property Expenses")
    _txn(client, checking, f"{last}-05", "MARKET", -50, "Groceries")

    baseline = client.get("/api/spending/baseline").json()
    assert baseline["months"] == [{"month": last, "total": 50.0, "mortgage": 0.0}]
    assert baseline["excluded_transfers_monthly"] == 0.0

    cashflow = client.get("/api/cashflow").json()
    assert cashflow["month"] == last
    assert cashflow["months"][-1]["spending"] == 350.0
    assert cashflow["categories"]["spending"] == [
        {"category": "Rental Property Expenses", "amount": 300.0, "count": 1},
        {"category": "Groceries", "amount": 50.0, "count": 1},
    ]
    home = client.get("/api/home").json()
    assert home["cash_flow"]["spending"] == 350.0


def test_transactions_outside_the_month_or_on_other_accounts_are_not_listed(client):
    checking = _account(client, "Checking", "checking")
    loan = _account(client, "Car Loan", "loan")
    _txn(client, checking, "2026-04-30", "DINER", -10, "Dining")
    _txn(client, checking, "2026-05-01", "DINER", -20, "Dining")
    _txn(client, checking, "2026-06-01", "DINER", -40, "Dining")
    _txn(client, loan, "2026-05-15", "DINER", -80, "Dining")

    detail = _detail(client, "2026-05", "spending", "Dining")
    assert detail["total"] == 20.0
    assert [t["date"] for t in detail["transactions"]] == ["2026-05-01"]
    assert detail["transactions"][0]["account_name"] == "Checking"


def test_classify_transaction_rules():
    from backend.main import Counted, classify_transaction

    income = {"Income", "Medical Claim Reimbursement"}

    def classify(account_type, amount, category, description="X", **kw):
        return classify_transaction(account_type, amount, category, description, income, **kw)

    assert classify("checking", 100, "Income") == Counted("income", "Income", 100)
    assert classify("savings", 5, "Income") == Counted("income", "Income", 5)
    assert classify("credit", 100, "Income") is None
    assert classify("investment", -50, "Dining") is None
    assert classify("savings", -50, "Dining") is None
    assert classify("checking", 75, None) is None
    assert classify("checking", -40, None) == Counted("spending", "Uncategorized", 40)
    assert classify("credit", -25.5, "Groceries") == Counted("spending", "Groceries", -25.5)
    assert classify("checking", 150, "Medical Claim Reimbursement") == Counted(
        "spending", "Healthcare", -150
    )
    assert classify("credit", -145, "Medical Claim Reimbursement") == Counted(
        "spending", "Healthcare", -145
    )
    assert classify("checking", -900, "Transfer", "PAYMENT TO CARD ENDING 1234") == Counted(
        "transfer", "Transfer", 900
    )
    assert classify("checking", -80, "Transfer", "Zelle payment to Jordan") == Counted(
        "spending", "Transfer", 80
    )
    assert classify("checking", -300, "Rental Property Expenses") == Counted(
        "spending", "Rental Property Expenses", 300
    )
    assert classify("checking", -300, "Rental Property Expenses", count_rental_costs=False) is None
