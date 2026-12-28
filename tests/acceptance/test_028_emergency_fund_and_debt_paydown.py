"""Acceptance tests for spec 028: Emergency fund and debt paydown trackers (API criteria 1-10)."""

from __future__ import annotations

import math
from datetime import date


def _current_month() -> str:
    today = date.today()
    return f"{today.year:04d}-{today.month:02d}"


def _shift_month(ym: str, delta: int) -> str:
    year_str, month_str = ym.split("-")
    year, month_zero = divmod(int(year_str) * 12 + (int(month_str) - 1) + delta, 12)
    return f"{year:04d}-{month_zero + 1:02d}"


def _post(client, path: str, **fields):
    resp = client.post(path, json=fields)
    assert resp.status_code in (200, 201), resp.text
    return resp


def _account(client, name: str, kind: str, **fields) -> int:
    return _post(client, "/api/accounts", name=name, type=kind, **fields).json()["id"]


def _snapshot(client, account_id: int, month: str, balance: float) -> None:
    _post(client, "/api/networth", account_id=account_id, month=month, balance=balance)


def _transaction(
    client,
    account_id: int,
    day: str,
    description: str,
    amount: float,
    category: str | None = None,
) -> None:
    payload: dict[str, object] = {
        "account_id": account_id,
        "date": day,
        "description": description,
        "amount": amount,
    }
    if category is not None:
        payload["category"] = category
    resp = client.post("/api/transactions", json=payload)
    assert resp.status_code in (200, 201), resp.text


def _trackers(client, **params) -> dict:
    resp = client.get("/api/networth/trackers", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _name_of(item: dict) -> str:
    if "account_name" in item:
        return item["account_name"]
    if "name" in item:
        return item["name"]
    raise AssertionError(f"Expected 'account_name' or 'name' in {item!r}")


def _account_id_by_name(client, name: str) -> int:
    resp = client.get("/api/accounts")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    accounts = body if isinstance(body, list) else body["accounts"]
    for acct in accounts:
        if acct["name"] == name:
            return acct["id"]
    raise AssertionError(f"Account {name!r} not found")


# Criterion 1
def test_028_criterion_1_empty_database_and_auth_required(client):
    """Criterion 1: Empty database returns baseline/empty defaults and unauthenticated calls return 401."""
    data = _trackers(client)

    ef = data["emergency_fund"]
    assert ef["cash_balance"] == 0.0
    assert ef["auto_months_used"] == 0
    assert "auto_monthly_spending" in ef and ef["auto_monthly_spending"] is None
    assert "manual_monthly_spending" in ef and ef["manual_monthly_spending"] is None
    assert "effective_monthly_spending" in ef and ef["effective_monthly_spending"] is None
    assert ef["spending_source"] == "none"
    assert "target_3m" in ef and ef["target_3m"] is None
    assert "target_6m" in ef and ef["target_6m"] is None
    assert "months_of_runway" in ef and ef["months_of_runway"] is None
    assert "gap_3m" in ef and ef["gap_3m"] is None
    assert "gap_6m" in ef and ef["gap_6m"] is None
    assert ef["status"] == "no_baseline"
    assert ef["accounts"] == []
    assert ef["history"] == []

    dp = data["debt_paydown"]
    assert dp["include_credit_cards"] is False
    assert dp["total_debt"] == 0.0
    assert dp["credit_card_count"] == 0
    assert dp["debts"] == []

    client.cookies.clear()
    assert client.get("/api/networth/trackers").status_code == 401
    assert (
        client.patch(
            "/api/networth/trackers/settings",
            json={"include_credit_cards": True},
        ).status_code
        == 401
    )
    assert (
        client.put(
            "/api/networth/trackers/debts/1",
            json={"apr_pct": 5.0, "monthly_payment": 250.0},
        ).status_code
        == 401
    )


# Criterion 2
def test_028_criterion_2_cash_accounts_carry_forward_and_exclusions(client):
    """Criterion 2: Checking/savings ordering, carry-forward history, and persisted cash exclusions."""
    c_month = _current_month()
    m_3 = _shift_month(c_month, -3)
    m_2 = _shift_month(c_month, -2)
    m_1 = _shift_month(c_month, -1)

    main_checking = _account(client, "Main Checking", "checking")
    hysa = _account(client, "HYSA", "savings")
    _account(client, "Empty Savings", "savings")
    brokerage = _account(client, "Brokerage", "investment")

    _snapshot(client, main_checking, m_3, 10000)
    _snapshot(client, main_checking, m_1, 12000)
    _snapshot(client, hysa, m_2, 8000)
    _snapshot(client, brokerage, m_1, 50000)

    ef = _trackers(client)["emergency_fund"]
    names = [_name_of(a) for a in ef["accounts"]]
    assert names == ["Empty Savings", "HYSA", "Main Checking"]
    assert "Brokerage" not in names

    by_name = {_name_of(a): a for a in ef["accounts"]}
    assert by_name["Empty Savings"]["needs_snapshot"] is True
    assert by_name["Empty Savings"]["balance"] is None
    assert by_name["Empty Savings"]["month"] is None
    assert by_name["Empty Savings"]["excluded"] is False

    assert by_name["HYSA"]["needs_snapshot"] is False
    assert by_name["HYSA"]["balance"] == 8000.0
    assert by_name["HYSA"]["month"] == m_2
    assert by_name["HYSA"]["excluded"] is False

    assert by_name["Main Checking"]["needs_snapshot"] is False
    assert by_name["Main Checking"]["balance"] == 12000.0
    assert by_name["Main Checking"]["month"] == m_1
    assert by_name["Main Checking"]["excluded"] is False

    assert ef["cash_balance"] == 20000.0
    assert ef["history"] == [
        {"month": m_3, "cash_balance": 10000.0},
        {"month": m_2, "cash_balance": 18000.0},
        {"month": m_1, "cash_balance": 20000.0},
    ]

    exclude_resp = client.patch(
        "/api/networth/trackers/settings",
        json={"excluded_cash_account_ids": [hysa]},
    )
    assert exclude_resp.status_code == 200, exclude_resp.text
    assert exclude_resp.json()["excluded_cash_account_ids"] == [hysa]

    ef_after_exclude = _trackers(client)["emergency_fund"]
    assert ef_after_exclude["cash_balance"] == 12000.0
    by_name_after = {_name_of(a): a for a in ef_after_exclude["accounts"]}
    assert by_name_after["HYSA"]["excluded"] is True
    assert by_name_after["Main Checking"]["excluded"] is False
    assert by_name_after["Empty Savings"]["excluded"] is False
    assert ef_after_exclude["history"] == [
        {"month": m_3, "cash_balance": 10000.0},
        {"month": m_1, "cash_balance": 12000.0},
    ]

    restore_resp = client.patch(
        "/api/networth/trackers/settings",
        json={"excluded_cash_account_ids": []},
    )
    assert restore_resp.status_code == 200, restore_resp.text
    assert restore_resp.json()["excluded_cash_account_ids"] == []

    ef_restored = _trackers(client)["emergency_fund"]
    assert ef_restored["cash_balance"] == 20000.0
    assert {_name_of(a): a["excluded"] for a in ef_restored["accounts"]} == {
        "Empty Savings": False,
        "HYSA": False,
        "Main Checking": False,
    }


# Criterion 3
def test_028_criterion_3_trailing_six_month_spending_baseline_and_exclusions(client):
    """Criterion 3: Trailing 6-month spending averages active months and excludes C, C-7, income, transfers, and rental costs."""
    c_month = _current_month()
    c_7 = _shift_month(c_month, -7)
    c_6 = _shift_month(c_month, -6)
    c_4 = _shift_month(c_month, -4)
    c_3 = _shift_month(c_month, -3)
    c_2 = _shift_month(c_month, -2)
    c_1 = _shift_month(c_month, -1)

    checking = _account(client, "Checking", "checking")
    card = _account(client, "Credit Card", "credit")
    _snapshot(client, checking, c_1, 16000.0)
    _post(client, "/api/categories", name="Rental Property Expenses", is_income=False)

    # Counted spending: $3,000 in C-4, $4,000 in C-3, $5,000 in C-2, $4,000 in C-1 (none in C-6 or C-5).
    for ym, chk_outflow, card_charge in [
        (c_4, -2000.0, 1000.0),
        (c_3, -2500.0, 1500.0),
        (c_2, -3000.0, 2000.0),
        (c_1, -2500.0, 1500.0),
    ]:
        _transaction(client, checking, f"{ym}-10", "MORTGAGE CO", chk_outflow, "Rent/Mortgage")
        _transaction(client, card, f"{ym}-15", "FRESH MARKET", card_charge, "Groceries")

    # Non-spending transactions in C-1 that must be excluded.
    _transaction(client, checking, f"{c_1}-01", "ACME PAYROLL", 6000.0, "Income")
    _transaction(client, checking, f"{c_1}-20", "PAYMENT TO CARD ENDING 1234", -2000.0, "Transfer")
    _transaction(client, card, f"{c_1}-20", "PAYMENT THANK YOU", -2000.0, "Transfer")
    _transaction(
        client,
        checking,
        f"{c_1}-25",
        "PLUMBER FOR RENTAL",
        -500.0,
        "Rental Property Expenses",
    )

    # Out-of-window purchases in current incomplete month C and older month C-7.
    _transaction(client, checking, f"{c_month}-01", "DEPARTMENT STORE", -10000.0, "Shopping")
    _transaction(client, checking, f"{c_7}-15", "OLD FURNITURE", -9000.0, "Shopping")

    ef = _trackers(client)["emergency_fund"]
    assert ef["cash_balance"] == 16000.0
    assert ef["window_start"] == c_6
    assert ef["window_end"] == c_1
    assert ef["auto_months_used"] == 4
    assert ef["auto_monthly_spending"] == 4000.0
    assert ef["manual_monthly_spending"] is None
    assert ef["effective_monthly_spending"] == 4000.0
    assert ef["spending_source"] == "auto"
    assert ef["target_3m"] == 12000.0
    assert ef["target_6m"] == 24000.0
    assert ef["months_of_runway"] == 4.0
    assert ef["gap_3m"] == 4000.0
    assert ef["gap_6m"] == -8000.0
    assert ef["status"] == "on_track"


# Criterion 4
def test_028_criterion_4_manual_spending_override_lifecycle(client):
    """Criterion 4: Manual monthly spending override updates targets/runway/status and clearing restores auto baseline."""
    c_1 = _shift_month(_current_month(), -1)
    checking = _account(client, "Checking", "checking")
    _snapshot(client, checking, c_1, 18000.0)
    _transaction(client, checking, f"{c_1}-10", "MORTGAGE CO", -4000.0, "Rent/Mortgage")

    initial = _trackers(client)["emergency_fund"]
    assert initial["cash_balance"] == 18000.0
    assert initial["auto_monthly_spending"] == 4000.0
    assert initial["months_of_runway"] == 4.5
    assert initial["status"] == "on_track"

    r1 = client.patch(
        "/api/networth/trackers/settings",
        json={"monthly_spending_override": 2500},
    )
    assert r1.status_code == 200, r1.text
    assert r1.json()["monthly_spending_override"] == 2500.0

    ef_funded = _trackers(client)["emergency_fund"]
    assert ef_funded["spending_source"] == "manual"
    assert ef_funded["manual_monthly_spending"] == 2500.0
    assert ef_funded["auto_monthly_spending"] == 4000.0
    assert ef_funded["effective_monthly_spending"] == 2500.0
    assert ef_funded["target_3m"] == 7500.0
    assert ef_funded["target_6m"] == 15000.0
    assert ef_funded["months_of_runway"] == 7.2
    assert ef_funded["gap_3m"] == 10500.0
    assert ef_funded["gap_6m"] == 3000.0
    assert ef_funded["status"] == "funded"

    r2 = client.patch(
        "/api/networth/trackers/settings",
        json={"monthly_spending_override": 7000},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["monthly_spending_override"] == 7000.0

    ef_under = _trackers(client)["emergency_fund"]
    assert ef_under["spending_source"] == "manual"
    assert ef_under["manual_monthly_spending"] == 7000.0
    assert ef_under["effective_monthly_spending"] == 7000.0
    assert ef_under["target_3m"] == 21000.0
    assert ef_under["target_6m"] == 42000.0
    assert ef_under["months_of_runway"] == 2.6
    assert ef_under["gap_3m"] == -3000.0
    assert ef_under["gap_6m"] == -24000.0
    assert ef_under["status"] == "under_target"

    r3 = client.patch(
        "/api/networth/trackers/settings",
        json={"monthly_spending_override": None},
    )
    assert r3.status_code == 200, r3.text
    assert r3.json()["monthly_spending_override"] is None

    ef_reverted = _trackers(client)["emergency_fund"]
    assert ef_reverted["spending_source"] == "auto"
    assert ef_reverted["manual_monthly_spending"] is None
    assert ef_reverted["effective_monthly_spending"] == 4000.0
    assert ef_reverted["months_of_runway"] == 4.5
    assert ef_reverted["status"] == "on_track"


# Criterion 5
def test_028_criterion_5_credit_card_toggle_persisted_and_query_override(client):
    """Criterion 5: Credit cards excluded by default, query param overrides per request, PATCH persists toggle."""
    auto_loan = _account(client, "Auto Loan", "loan")
    rewards_card = _account(client, "Rewards Card", "credit")
    _snapshot(client, auto_loan, "2026-04", 15000)
    _snapshot(client, rewards_card, "2026-04", 2500)

    default_dp = _trackers(client)["debt_paydown"]
    assert default_dp["include_credit_cards"] is False
    assert default_dp["credit_card_count"] == 1
    assert default_dp["total_debt"] == 15000.0
    assert [_name_of(d) for d in default_dp["debts"]] == ["Auto Loan"]

    query_true_dp = _trackers(client, include_credit_cards="true")["debt_paydown"]
    assert query_true_dp["include_credit_cards"] is True
    assert query_true_dp["credit_card_count"] == 1
    assert query_true_dp["total_debt"] == 17500.0
    assert [_name_of(d) for d in query_true_dp["debts"]] == ["Auto Loan", "Rewards Card"]

    still_false_dp = _trackers(client)["debt_paydown"]
    assert still_false_dp["include_credit_cards"] is False
    assert still_false_dp["total_debt"] == 15000.0
    assert [_name_of(d) for d in still_false_dp["debts"]] == ["Auto Loan"]

    patch_resp = client.patch(
        "/api/networth/trackers/settings",
        json={"include_credit_cards": True},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    assert patch_resp.json()["include_credit_cards"] is True

    persisted_true_dp = _trackers(client)["debt_paydown"]
    assert persisted_true_dp["include_credit_cards"] is True
    assert persisted_true_dp["total_debt"] == 17500.0
    assert [_name_of(d) for d in persisted_true_dp["debts"]] == ["Auto Loan", "Rewards Card"]

    query_false_dp = _trackers(client, include_credit_cards="false")["debt_paydown"]
    assert query_false_dp["include_credit_cards"] is False
    assert query_false_dp["total_debt"] == 15000.0
    assert [_name_of(d) for d in query_false_dp["debts"]] == ["Auto Loan"]


# Criterion 6
def test_028_criterion_6_declining_loans_sign_normalization_and_pace_fallback(client):
    """Criterion 6: Mixed-sign debt snapshots normalize positive, trailing 6-month pace ignores older flat period, and <2 recent snapshots fall back to last 2."""
    car_loan = _account(client, "Car Loan", "loan")
    skipped_loan = _account(client, "Skipped Loan", "loan")

    for ym, bal in [
        ("2025-07", -20000),
        ("2025-10", -20000),
        ("2025-11", 19500),
        ("2025-12", -19000),
        ("2026-01", 18500),
        ("2026-02", -18000),
        ("2026-03", 17500),
        ("2026-04", 17000),
    ]:
        _snapshot(client, car_loan, ym, bal)

    _snapshot(client, skipped_loan, "2025-04", 12000)
    _snapshot(client, skipped_loan, "2026-04", 9000)

    dp = _trackers(client)["debt_paydown"]
    assert dp["total_debt"] == 26000.0
    by_name = {_name_of(d): d for d in dp["debts"]}

    car = by_name["Car Loan"]
    assert car["history"] == [
        {"month": "2025-07", "balance": 20000.0},
        {"month": "2025-10", "balance": 20000.0},
        {"month": "2025-11", "balance": 19500.0},
        {"month": "2025-12", "balance": 19000.0},
        {"month": "2026-01", "balance": 18500.0},
        {"month": "2026-02", "balance": 18000.0},
        {"month": "2026-03", "balance": 17500.0},
        {"month": "2026-04", "balance": 17000.0},
    ]
    assert all(pt["balance"] > 0 for pt in car["history"])
    assert car["current_balance"] == 17000.0
    assert car["latest_month"] == "2026-04"
    assert car["pace_months_span"] == 6
    assert car["observed_monthly_reduction"] == 500.0
    assert car["projection_mode"] == "pace"
    assert car["status"] == "paydown"
    assert car["months_to_payoff"] == 34
    assert car["estimated_payoff_month"] == "2029-02"
    assert car["estimated_total_interest"] is None

    skipped = by_name["Skipped Loan"]
    assert skipped["current_balance"] == 9000.0
    assert skipped["latest_month"] == "2026-04"
    assert skipped["pace_months_span"] == 12
    assert skipped["observed_monthly_reduction"] == 250.0
    assert skipped["projection_mode"] == "pace"
    assert skipped["status"] == "paydown"
    assert skipped["months_to_payoff"] == 36
    assert skipped["estimated_payoff_month"] == "2029-04"
    assert skipped["estimated_total_interest"] is None


# Criterion 7
def test_028_criterion_7_non_declining_and_edge_state_loans(client):
    """Criterion 7: Flat, growing, single-snapshot, unfunded, paid-off, and over-100-year loans report expected statuses and ordering."""
    flat_loan = _account(client, "Flat Loan", "loan")
    growing_loan = _account(client, "Growing Loan", "loan")
    new_loan = _account(client, "New Loan", "loan")
    _account(client, "Unfunded Loan", "loan")
    paid_off_loan = _account(client, "Paid Off Loan", "loan")
    tiny_pace_loan = _account(client, "Tiny Pace Loan", "loan")

    _snapshot(client, flat_loan, "2026-02", 10000)
    _snapshot(client, flat_loan, "2026-04", 10000)

    _snapshot(client, growing_loan, "2026-02", 10000)
    _snapshot(client, growing_loan, "2026-04", 10600)

    _snapshot(client, new_loan, "2026-04", 8000)

    _snapshot(client, paid_off_loan, "2026-03", 500)
    _snapshot(client, paid_off_loan, "2026-04", 0)

    _snapshot(client, tiny_pace_loan, "2026-03", 500000)
    _snapshot(client, tiny_pace_loan, "2026-04", 499999)

    debts = _trackers(client)["debt_paydown"]["debts"]
    ordered_names = [_name_of(d) for d in debts]
    assert ordered_names[-1] == "Unfunded Loan"
    assert ordered_names == [
        "Tiny Pace Loan",
        "Growing Loan",
        "Flat Loan",
        "New Loan",
        "Paid Off Loan",
        "Unfunded Loan",
    ]

    by_name = {_name_of(d): d for d in debts}

    flat = by_name["Flat Loan"]
    assert flat["observed_monthly_reduction"] == 0.0
    assert math.copysign(1.0, flat["observed_monthly_reduction"]) == 1.0
    assert flat["status"] == "flat_or_growing"
    assert flat["months_to_payoff"] is None
    assert flat["estimated_payoff_month"] is None

    growing = by_name["Growing Loan"]
    assert growing["observed_monthly_reduction"] == -300.0
    assert growing["status"] == "flat_or_growing"
    assert growing["months_to_payoff"] is None
    assert growing["estimated_payoff_month"] is None

    new = by_name["New Loan"]
    assert new["observed_monthly_reduction"] is None
    assert new["pace_months_span"] is None
    assert new["status"] == "insufficient_data"
    assert new["months_to_payoff"] is None
    assert new["estimated_payoff_month"] is None

    unfunded = by_name["Unfunded Loan"]
    assert unfunded["needs_snapshot"] is True
    assert unfunded["current_balance"] is None
    assert unfunded["latest_month"] is None
    assert unfunded["history"] == []
    assert unfunded["status"] == "insufficient_data"
    assert unfunded["months_to_payoff"] is None
    assert unfunded["estimated_payoff_month"] is None

    paid_off = by_name["Paid Off Loan"]
    assert paid_off["current_balance"] == 0.0
    assert paid_off["status"] == "paid_off"
    assert paid_off["months_to_payoff"] == 0
    assert paid_off["estimated_payoff_month"] == "2026-04"

    tiny = by_name["Tiny Pace Loan"]
    assert tiny["observed_monthly_reduction"] == 1.0
    assert tiny["status"] == "over_100_years"
    assert tiny["months_to_payoff"] is None
    assert tiny["estimated_payoff_month"] is None


# Criterion 8
def test_028_criterion_8_per_debt_amortization_overrides(client):
    """Criterion 8: Per-debt APR and monthly payment overrides compute amortization, 0% APR, payment_too_low, and clear back to pace."""
    personal_loan = _account(client, "Personal Loan", "loan")
    _snapshot(client, personal_loan, "2026-04", 10000.0)

    put_1 = client.put(
        f"/api/networth/trackers/debts/{personal_loan}",
        json={"apr_pct": 6.0, "monthly_payment": 500.0},
    )
    assert put_1.status_code == 200, put_1.text
    assert put_1.json() == {
        "account_id": personal_loan,
        "apr_pct": 6.0,
        "monthly_payment": 500.0,
    }

    d1 = _trackers(client)["debt_paydown"]["debts"][0]
    assert d1["projection_mode"] == "amortization"
    assert d1["override"] == {"apr_pct": 6.0, "monthly_payment": 500.0}
    assert d1["status"] == "paydown"
    assert d1["months_to_payoff"] == 22
    assert d1["estimated_payoff_month"] == "2028-02"
    assert d1["estimated_total_interest"] == 562.51
    assert d1["min_monthly_interest"] == 50.0

    put_2 = client.put(
        f"/api/networth/trackers/debts/{personal_loan}",
        json={"apr_pct": 0.0, "monthly_payment": 500.0},
    )
    assert put_2.status_code == 200, put_2.text
    assert put_2.json() == {
        "account_id": personal_loan,
        "apr_pct": 0.0,
        "monthly_payment": 500.0,
    }

    d2 = _trackers(client)["debt_paydown"]["debts"][0]
    assert d2["projection_mode"] == "amortization"
    assert d2["status"] == "paydown"
    assert d2["months_to_payoff"] == 20
    assert d2["estimated_payoff_month"] == "2027-12"
    assert d2["estimated_total_interest"] == 0.0
    assert d2["min_monthly_interest"] == 0.0

    put_3 = client.put(
        f"/api/networth/trackers/debts/{personal_loan}",
        json={"apr_pct": 6.0, "monthly_payment": 50.0},
    )
    assert put_3.status_code == 200, put_3.text

    d3 = _trackers(client)["debt_paydown"]["debts"][0]
    assert d3["projection_mode"] == "amortization"
    assert d3["status"] == "payment_too_low"
    assert d3["months_to_payoff"] is None
    assert d3["estimated_payoff_month"] is None
    assert d3["estimated_total_interest"] is None
    assert d3["min_monthly_interest"] == 50.0

    put_4 = client.put(
        f"/api/networth/trackers/debts/{personal_loan}",
        json={"apr_pct": None, "monthly_payment": None},
    )
    assert put_4.status_code == 200, put_4.text
    assert put_4.json() == {
        "account_id": personal_loan,
        "apr_pct": None,
        "monthly_payment": None,
    }

    d4 = _trackers(client)["debt_paydown"]["debts"][0]
    assert d4["projection_mode"] == "pace"
    assert d4["override"] == {"apr_pct": None, "monthly_payment": None}
    assert d4["status"] == "insufficient_data"
    assert d4["estimated_total_interest"] is None
    assert d4["min_monthly_interest"] is None


# Criterion 9
def test_028_criterion_9_invalid_settings_and_debt_override_inputs(client):
    """Criterion 9: Settings PATCH and debt override PUT enforce 422 and 404 validation rules."""
    checking_id = _account(client, "Checking", "checking")
    loan_id = _account(client, "Auto Loan", "loan")
    investment_id = _account(client, "Brokerage", "investment")
    missing_id = 999999

    for bad_settings in [
        {"monthly_spending_override": 0},
        {"monthly_spending_override": -250},
        {"include_credit_cards": None},
        {"excluded_cash_account_ids": None},
        {"excluded_cash_account_ids": [loan_id]},
        {"excluded_cash_account_ids": [investment_id]},
        {"excluded_cash_account_ids": [checking_id, loan_id]},
    ]:
        resp = client.patch("/api/networth/trackers/settings", json=bad_settings)
        assert resp.status_code == 422, f"Expected 422 for {bad_settings!r}, got {resp.status_code}"

    missing_settings_resp = client.patch(
        "/api/networth/trackers/settings",
        json={"excluded_cash_account_ids": [missing_id]},
    )
    assert missing_settings_resp.status_code == 404, missing_settings_resp.text

    non_debt_resp = client.put(
        f"/api/networth/trackers/debts/{checking_id}",
        json={"apr_pct": 5.0, "monthly_payment": 400.0},
    )
    assert non_debt_resp.status_code == 422, non_debt_resp.text

    for bad_debt_payload in [
        {"apr_pct": 5.0},
        {"monthly_payment": 400.0},
        {"apr_pct": 5.0, "monthly_payment": None},
        {"apr_pct": None, "monthly_payment": 400.0},
        {"apr_pct": -0.1, "monthly_payment": 400.0},
        {"apr_pct": 100.1, "monthly_payment": 400.0},
        {"apr_pct": 5.0, "monthly_payment": 0},
        {"apr_pct": 5.0, "monthly_payment": -100.0},
    ]:
        resp = client.put(
            f"/api/networth/trackers/debts/{loan_id}",
            json=bad_debt_payload,
        )
        assert resp.status_code == 422, (
            f"Expected 422 for {bad_debt_payload!r}, got {resp.status_code}"
        )

    missing_debt_resp = client.put(
        f"/api/networth/trackers/debts/{missing_id}",
        json={"apr_pct": 5.0, "monthly_payment": 400.0},
    )
    assert missing_debt_resp.status_code == 404, missing_debt_resp.text


# Criterion 10
def test_028_criterion_10_demo_database_and_mortgage_amortization(client):
    """Criterion 10: Seeded demo database produces exact emergency fund and debt tracker outputs plus mortgage amortization."""
    from scripts.seed_demo_db import seed

    seed(client)
    l_month = _shift_month(_current_month(), -1)

    data = _trackers(client)
    ef = data["emergency_fund"]
    assert ef["cash_balance"] == 18000.0
    assert ef["auto_months_used"] == 6
    assert ef["auto_monthly_spending"] == 3488.21
    assert ef["manual_monthly_spending"] is None
    assert ef["effective_monthly_spending"] == 3488.21
    assert ef["spending_source"] == "auto"
    assert ef["target_3m"] == 10464.63
    assert ef["target_6m"] == 20929.26
    assert ef["months_of_runway"] == 5.2
    assert ef["gap_3m"] == 7535.37
    assert ef["gap_6m"] == -2929.26
    assert ef["status"] == "on_track"
    assert [_name_of(a) for a in ef["accounts"]] == ["Demo Checking"]
    assert len(ef["history"]) == 13

    dp = data["debt_paydown"]
    assert dp["include_credit_cards"] is False
    assert dp["total_debt"] == 310000.0
    assert dp["credit_card_count"] == 1
    assert len(dp["debts"]) == 1

    mortgage = dp["debts"][0]
    assert _name_of(mortgage) == "Mortgage"
    assert mortgage["current_balance"] == 310000.0
    assert mortgage["observed_monthly_reduction"] == 0.0
    assert mortgage["pace_months_span"] == 6
    assert mortgage["status"] == "flat_or_growing"
    assert mortgage["months_to_payoff"] is None
    assert mortgage["estimated_payoff_month"] is None
    assert len(mortgage["history"]) == 13

    mortgage_id = _account_id_by_name(client, "Mortgage")
    put_resp = client.put(
        f"/api/networth/trackers/debts/{mortgage_id}",
        json={"apr_pct": 6.0, "monthly_payment": 2400.0},
    )
    assert put_resp.status_code == 200, put_resp.text

    mortgage_after = _trackers(client)["debt_paydown"]["debts"][0]
    assert _name_of(mortgage_after) == "Mortgage"
    assert mortgage_after["projection_mode"] == "amortization"
    assert mortgage_after["status"] == "paydown"
    assert mortgage_after["months_to_payoff"] == 209
    assert mortgage_after["estimated_payoff_month"] == _shift_month(l_month, 209)
    assert mortgage_after["estimated_total_interest"] == 189479.24
    assert mortgage_after["min_monthly_interest"] == 1550.0
