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


def test_totals_sum_rounded_months_and_tiny_income_rounding_to_zero_gives_null_rate(client):
    checking = _account(client, "Checking", "checking")
    card = _account(client, "Card", "credit")
    # 0.004 rounds to 0.00: savings_rate must be None, not computed against 0.004.
    _txn(client, checking, "2026-01-05", "ROUNDING DUST", 0.004, "Income")
    _txn(client, checking, "2026-01-06", "COFFEE", -10.0, "Dining")
    jan = client.get("/api/cashflow", params={"month": "2026-01"}).json()["months"][-1]
    assert jan["income"] == 0.0
    assert jan["spending"] == 10.0
    assert jan["net"] == -10.0
    assert jan["savings_rate"] is None

    # 3 * 0.004 = 0.012 -> 0.01 per month; 12 rounded months total 0.12 (unrounded would be 0.14).
    for month in range(1, 13):
        for day in (1, 2, 3):
            _txn(client, card, f"2025-{month:02d}-{day:02d}", "FEE", 0.004, "Fees/Interest")
    window = client.get("/api/cashflow", params={"month": "2025-12"}).json()
    assert all(entry["spending"] == 0.01 for entry in window["months"])
    assert window["totals"]["spending"] == 0.12


def test_negative_income_gives_null_savings_rate(client):
    checking = _account(client, "Checking", "checking")
    _txn(client, checking, "2026-05-02", "PAYROLL REVERSAL", -500, "Income")
    _txn(client, checking, "2026-05-03", "DINER", -100, "Dining")

    data = client.get("/api/cashflow", params={"month": "2026-05"}).json()
    assert data["months"][-1] == {
        "month": "2026-05",
        "income": -500.0,
        "spending": 100.0,
        "net": -600.0,
        "savings_rate": None,
        "has_transactions": True,
    }
    assert data["totals"]["savings_rate"] is None


def test_category_netting_to_zero_remains_listed_and_clickable(client):
    card = _account(client, "Card", "credit")
    _txn(client, card, "2026-06-01", "STORE PURCHASE", 50, "Shopping")
    _txn(client, card, "2026-06-02", "STORE RETURN", -50, "Shopping")

    data = client.get("/api/cashflow", params={"month": "2026-06"}).json()
    assert data["categories"]["spending"] == [{"category": "Shopping", "amount": 0.0, "count": 2}]
    detail = _detail(client, "2026-06", "spending", "Shopping")
    assert detail["total"] == 0.0
    assert [(t["description"], t["counted"]) for t in detail["transactions"]] == [
        ("STORE RETURN", -50.0),
        ("STORE PURCHASE", 50.0),
    ]


def test_special_characters_in_category_and_description_round_trip(client):
    card = _account(client, "Card", "credit")
    category = "O'Brien\"s <Food> & Drink / 100%+More"
    description = '<b>Cafe & "Grill"</b>'
    client.post("/api/categories", json={"name": category, "is_income": False})
    _txn(client, card, "2026-07-01", description, 12.34, category)

    data = client.get("/api/cashflow", params={"month": "2026-07"}).json()
    assert data["categories"]["spending"] == [{"category": category, "amount": 12.34, "count": 1}]
    detail = _detail(client, "2026-07", "spending", category)
    assert detail["total"] == 12.34
    assert detail["category"] == category
    assert detail["transactions"][0]["description"] == description


def test_excluded_only_bank_month_sets_has_transactions_while_non_bank_accounts_do_not(client):
    checking = _account(client, "Checking", "checking")
    savings = _account(client, "Savings", "savings")
    _txn(client, checking, "2026-08-01", "TRANSFER TO SAVINGS", -500, "Transfer")
    _txn(client, checking, "2026-08-02", "MYSTERY DEPOSIT", 75)
    _txn(client, savings, "2026-08-03", "ATM WITHDRAWAL", -50, "Shopping")

    for account_type in ("investment", "retirement", "loan", "real_estate", "insurance", "529"):
        acct = _account(client, f"Acct-{account_type}", account_type)
        _txn(client, acct, "2026-07-10", "INFLOW", 100, "Income")
        _txn(client, acct, "2026-07-11", "OUTFLOW", -100, "Dining")

    data = client.get("/api/cashflow", params={"month": "2026-08"}).json()
    by_month = {entry["month"]: entry for entry in data["months"]}
    assert by_month["2026-07"] == {
        "month": "2026-07",
        "income": 0.0,
        "spending": 0.0,
        "net": 0.0,
        "savings_rate": None,
        "has_transactions": False,
    }
    assert by_month["2026-08"] == {
        "month": "2026-08",
        "income": 0.0,
        "spending": 0.0,
        "net": 0.0,
        "savings_rate": None,
        "has_transactions": True,
    }
    assert data["categories"] == {"income": [], "spending": []}
