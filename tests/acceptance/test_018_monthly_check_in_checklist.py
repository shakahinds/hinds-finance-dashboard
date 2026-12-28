"""Acceptance tests for Spec 018: Monthly check-in checklist.

Covers API acceptance criteria 1 through 11 (and spec contract edge cases)
from specs/018-monthly-check-in-checklist.md strictly via the HTTP client fixture.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date

import pytest

TEST_PIN = "test-pin-1234"


def _shift_month(ym: str, delta: int) -> str:
    year_str, month_str = ym.split("-")
    year, month_zero = divmod(int(year_str) * 12 + (int(month_str) - 1) + delta, 12)
    return f"{year:04d}-{month_zero + 1:02d}"


def _post(client, path: str, **fields):
    resp = client.post(path, json=fields)
    assert resp.status_code in (200, 201), resp.text
    return resp


def _account(client, name: str, acct_type: str, **fields) -> int:
    return _post(client, "/api/accounts", name=name, type=acct_type, **fields).json()["id"]


def _snapshot(client, account_id: int, month: str, balance: float) -> None:
    _post(client, "/api/networth", account_id=account_id, month=month, balance=balance)


def _transaction(
    client,
    account_id: int,
    day: str,
    description: str,
    amount: float,
    category: str | None = None,
) -> int:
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
    tx_id = resp.json()["id"]
    if category == "" and resp.json().get("category") != "":
        patch_resp = client.patch(f"/api/transactions/{tx_id}", json={"category": ""})
        assert patch_resp.status_code == 200, patch_resp.text
    return tx_id


def _checkin(client, **params) -> dict:
    resp = client.get("/api/checkin", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _accounts_by_name(checkin_body: dict) -> dict[str, dict]:
    return {a["account_name"]: a for a in checkin_body["accounts"]}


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
def test_018_criterion_1_empty_database_and_auth_required(client):
    """Criterion 1: Empty database returns baseline zeroed state; signed-out requests return 401."""
    body = _checkin(client, as_of="2026-05-15")
    assert body == {
        "as_of_date": "2026-05-15",
        "current_month": "2026-05",
        "last_month": "2026-04",
        "default_month": "2026-05",
        "target_month": "2026-05",
        "dismissed": False,
        "all_caught_up": False,
        "summary": {
            "completed_items": 0,
            "total_items": 0,
            "completion_pct": 0,
            "statements_done": 0,
            "statements_total": 0,
            "balances_done": 0,
            "balances_total": 0,
            "skipped_accounts_count": 0,
            "categorization_active": False,
            "categorization_done": True,
        },
        "uncategorized": {
            "target_month_count": 0,
            "overall_count": 0,
        },
        "accounts": [],
    }

    client.cookies.clear()
    assert client.get("/api/checkin").status_code == 401
    assert client.put("/api/checkin/skips/1", json={"skipped": True}).status_code == 401
    assert (
        client.put(
            "/api/checkin/dismissal",
            json={"month": "2026-05", "dismissed": True},
        ).status_code
        == 401
    )


# Criterion 2 (smart-month boundaries & overrides)
def test_018_criterion_2_smart_month_boundaries_and_explicit_override(client):
    """Criterion 2: Days 1-7 default to last month, days 8+ to current month, including Jan rollover."""
    # Default as_of omitted uses server local date.today()
    before = date.today()
    omitted = _checkin(client)
    after = date.today()
    assert omitted["as_of_date"] in {before.isoformat(), after.isoformat()}
    used_today = date.fromisoformat(omitted["as_of_date"])
    expected_c = f"{used_today.year:04d}-{used_today.month:02d}"
    expected_l = _shift_month(expected_c, -1)
    expected_default = expected_l if used_today.day <= 7 else expected_c
    assert omitted["current_month"] == expected_c
    assert omitted["last_month"] == expected_l
    assert omitted["default_month"] == expected_default
    assert omitted["target_month"] == expected_default

    # Days 1-7 select last month
    for as_of in ("2026-05-01", "2026-05-07"):
        data = _checkin(client, as_of=as_of)
        assert data["as_of_date"] == as_of
        assert data["current_month"] == "2026-05"
        assert data["last_month"] == "2026-04"
        assert data["default_month"] == "2026-04"
        assert data["target_month"] == "2026-04"

    # Days 8-31 select current month
    for as_of in ("2026-05-08", "2026-05-31"):
        data = _checkin(client, as_of=as_of)
        assert data["as_of_date"] == as_of
        assert data["current_month"] == "2026-05"
        assert data["last_month"] == "2026-04"
        assert data["default_month"] == "2026-05"
        assert data["target_month"] == "2026-05"

    # January year boundary (day <= 7 rolls back to December of prior year; day 8 stays Jan)
    jan_early = _checkin(client, as_of="2026-01-03")
    assert jan_early["current_month"] == "2026-01"
    assert jan_early["last_month"] == "2025-12"
    assert jan_early["default_month"] == "2025-12"
    assert jan_early["target_month"] == "2025-12"

    jan_day8 = _checkin(client, as_of="2026-01-08")
    assert jan_day8["current_month"] == "2026-01"
    assert jan_day8["last_month"] == "2025-12"
    assert jan_day8["default_month"] == "2026-01"
    assert jan_day8["target_month"] == "2026-01"

    # Explicit month query parameter overrides target_month while preserving default_month
    overridden = _checkin(client, as_of="2026-05-15", month="2026-04")
    assert overridden["default_month"] == "2026-05"
    assert overridden["target_month"] == "2026-04"

    overridden_early = _checkin(client, as_of="2026-05-03", month="2026-05")
    assert overridden_early["default_month"] == "2026-04"
    assert overridden_early["target_month"] == "2026-05"


# Criterion 2 (invalid query params)
@pytest.mark.parametrize(
    "params",
    [
        {"month": "2026-13"},
        {"month": "2026-00"},
        {"month": "2026-3"},
        {"month": "May"},
        {"as_of": "2026-02-30"},
        {"as_of": "2026-04-31"},
        {"as_of": "2026-5-1"},
        {"as_of": "today"},
    ],
)
def test_018_criterion_2_invalid_month_or_as_of_returns_422(client, params):
    """Criterion 2: Invalid month or impossible/malformed as_of query params return 422."""
    resp = client.get("/api/checkin", params=params)
    assert resp.status_code == 422, f"Expected 422 for {params!r}, got {resp.status_code}"


# Criterion 3
def test_018_criterion_3_statement_accounts_and_transaction_counts(client):
    """Criterion 3: Only checking/savings/credit require statements; target-month txns satisfy them."""
    checking = _account(client, "Checking", "checking")
    savings = _account(client, "Savings", "savings")
    card = _account(client, "Card", "credit")
    _account(client, "Brokerage", "investment")
    _account(client, "Home", "real_estate")

    _transaction(client, checking, "2026-05-01", "PAYROLL", 4000.0, "Income")
    _transaction(client, checking, "2026-05-31", "GROCERY", -125.0, "Groceries")
    _transaction(client, card, "2026-05-12", "COFFEE", 6.5, "Dining")
    _transaction(client, savings, "2026-04-30", "INTEREST", 15.0, "Income")

    body = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert [a["account_name"] for a in body["accounts"]] == [
        "Brokerage",
        "Card",
        "Checking",
        "Home",
        "Savings",
    ]
    by_name = _accounts_by_name(body)

    assert by_name["Checking"]["requires_statement"] is True
    assert by_name["Checking"]["has_statement"] is True
    assert by_name["Checking"]["transaction_count"] == 2

    assert by_name["Card"]["requires_statement"] is True
    assert by_name["Card"]["has_statement"] is True
    assert by_name["Card"]["transaction_count"] == 1

    assert by_name["Savings"]["requires_statement"] is True
    assert by_name["Savings"]["has_statement"] is False
    assert by_name["Savings"]["transaction_count"] == 0

    for non_bank in ("Brokerage", "Home"):
        assert by_name[non_bank]["requires_statement"] is False
        assert "has_statement" in by_name[non_bank] and by_name[non_bank]["has_statement"] is None
        assert by_name[non_bank]["transaction_count"] == 0

    assert body["summary"]["statements_done"] == 2
    assert body["summary"]["statements_total"] == 3


# Criterion 4
def test_018_criterion_4_balance_snapshots_age_thresholds_and_debt_sign(client):
    """Criterion 4: Latest balance, negative debt normalization, and exact 0/30/31/60/61/91/missing ages."""
    curr_chk = _account(client, "CurrentChecking", "checking")
    fresh_sav = _account(client, "FreshSavings", "savings")
    aging_brok = _account(client, "AgingBrokerage", "investment")
    stale_401k = _account(client, "Stale401k", "retirement")
    neg_card = _account(client, "NegCard", "credit")
    _account(client, "NoBalHome", "real_estate")

    # Include an older snapshot on CurrentChecking to ensure MAX(month) selects 2026-05.
    _snapshot(client, curr_chk, "2026-01", 500.0)
    _snapshot(client, curr_chk, "2026-05", 1000.0)
    _snapshot(client, fresh_sav, "2026-04", 2000.0)
    _snapshot(client, aging_brok, "2026-03", 3000.0)
    _snapshot(client, stale_401k, "2026-02", 4000.0)
    _snapshot(client, neg_card, "2026-04", -1500.0)

    may_30 = _checkin(client, month="2026-05", as_of="2026-05-30")
    assert may_30["summary"]["balances_done"] == 1
    assert may_30["summary"]["balances_total"] == 6
    by_name = _accounts_by_name(may_30)

    assert by_name["CurrentChecking"]["has_balance"] is True
    assert by_name["CurrentChecking"]["latest_balance_month"] == "2026-05"
    assert by_name["CurrentChecking"]["latest_balance"] == 1000.0
    assert by_name["CurrentChecking"]["balance_age_days"] == 0
    assert by_name["CurrentChecking"]["balance_age_status"] == "fresh"

    assert by_name["FreshSavings"]["has_balance"] is False
    assert by_name["FreshSavings"]["latest_balance_month"] == "2026-04"
    assert by_name["FreshSavings"]["latest_balance"] == 2000.0
    assert by_name["FreshSavings"]["balance_age_days"] == 30
    assert by_name["FreshSavings"]["balance_age_status"] == "fresh"

    assert by_name["AgingBrokerage"]["has_balance"] is False
    assert by_name["AgingBrokerage"]["latest_balance_month"] == "2026-03"
    assert by_name["AgingBrokerage"]["latest_balance"] == 3000.0
    assert by_name["AgingBrokerage"]["balance_age_days"] == 60
    assert by_name["AgingBrokerage"]["balance_age_status"] == "aging"

    assert by_name["Stale401k"]["has_balance"] is False
    assert by_name["Stale401k"]["latest_balance_month"] == "2026-02"
    assert by_name["Stale401k"]["latest_balance"] == 4000.0
    assert by_name["Stale401k"]["balance_age_days"] == 91
    assert by_name["Stale401k"]["balance_age_status"] == "stale"

    assert by_name["NegCard"]["has_balance"] is False
    assert by_name["NegCard"]["latest_balance_month"] == "2026-04"
    assert by_name["NegCard"]["latest_balance"] == 1500.0
    assert by_name["NegCard"]["balance_age_days"] == 30
    assert by_name["NegCard"]["balance_age_status"] == "fresh"

    assert by_name["NoBalHome"]["has_balance"] is False
    assert by_name["NoBalHome"]["latest_balance_month"] is None
    assert by_name["NoBalHome"]["latest_balance"] is None
    assert by_name["NoBalHome"]["balance_age_days"] is None
    assert by_name["NoBalHome"]["balance_age_status"] == "missing"

    # Mid-month check (today 16 days before _month_end("2026-05")) clamps -16 to 0 ("fresh")
    may_15 = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert _accounts_by_name(may_15)["CurrentChecking"]["balance_age_days"] == 0
    assert _accounts_by_name(may_15)["CurrentChecking"]["balance_age_status"] == "fresh"

    # Advance one day to 2026-05-31: 30 -> 31 ("aging") and 60 -> 61 ("stale")
    may_31 = _checkin(client, month="2026-05", as_of="2026-05-31")
    by_name_31 = _accounts_by_name(may_31)
    assert by_name_31["CurrentChecking"]["balance_age_days"] == 0
    assert by_name_31["CurrentChecking"]["balance_age_status"] == "fresh"
    assert by_name_31["FreshSavings"]["balance_age_days"] == 31
    assert by_name_31["FreshSavings"]["balance_age_status"] == "aging"
    assert by_name_31["AgingBrokerage"]["balance_age_days"] == 61
    assert by_name_31["AgingBrokerage"]["balance_age_status"] == "stale"


# Criterion 5
def test_018_criterion_5_uncategorized_counts_and_categorization_completion(client):
    """Criterion 5: Uncategorized counts match '', NULL, and 'Uncategorized' across all accounts; target month gates completion."""
    checking = _account(client, "Checking", "checking")
    home = _account(client, "Home", "real_estate")
    _snapshot(client, checking, "2026-05", 5000.0)
    _snapshot(client, home, "2026-05", 450000.0)

    _transaction(client, checking, "2026-05-02", "MARKET", -80.0, "Groceries")
    tx_uncat = _transaction(
        client, checking, "2026-05-05", "MYSTERY CHARGE", -25.0, "Uncategorized"
    )
    tx_null = _transaction(client, checking, "2026-05-08", "UNKNOWN VENDOR", -40.0, None)
    tx_empty = _transaction(client, home, "2026-05-10", "HOA ADJUSTMENT", -150.0, "")

    _transaction(client, checking, "2026-03-11", "OLD MYSTERY 1", -15.0, "Uncategorized")
    _transaction(client, checking, "2026-03-18", "OLD MYSTERY 2", -30.0, "Uncategorized")

    # Sanity-check parity with GET /api/transactions?category=Uncategorized
    tx_all_uncat = client.get("/api/transactions", params={"category": "Uncategorized"})
    assert tx_all_uncat.status_code == 200
    assert len(tx_all_uncat.json()) == 5
    tx_may_uncat = client.get(
        "/api/transactions",
        params={"category": "Uncategorized", "month": "2026-05"},
    )
    assert tx_may_uncat.status_code == 200
    assert len(tx_may_uncat.json()) == 3

    before = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert _accounts_by_name(before)["Home"]["requires_statement"] is False
    assert _accounts_by_name(before)["Home"]["has_statement"] is None
    assert before["uncategorized"] == {"target_month_count": 3, "overall_count": 5}
    assert before["summary"]["categorization_active"] is True
    assert before["summary"]["categorization_done"] is False
    assert before["summary"]["completed_items"] == 3
    assert before["summary"]["total_items"] == 4
    assert before["summary"]["completion_pct"] == 75
    assert before["all_caught_up"] is False

    for tx_id, new_cat in [
        (tx_uncat, "Shopping"),
        (tx_null, "Dining"),
        (tx_empty, "Rent/Mortgage"),
    ]:
        patch_resp = client.patch(f"/api/transactions/{tx_id}", json={"category": new_cat})
        assert patch_resp.status_code == 200, patch_resp.text

    after = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert after["uncategorized"] == {"target_month_count": 0, "overall_count": 2}
    assert after["summary"]["categorization_active"] is True
    assert after["summary"]["categorization_done"] is True
    assert after["summary"]["completed_items"] == 4
    assert after["summary"]["total_items"] == 4
    assert after["summary"]["completion_pct"] == 100
    assert after["all_caught_up"] is True


# Criterion 6
def test_018_criterion_6_step_by_step_progress_progression(client):
    """Criterion 6: Progress advances 0/3 (0%) -> 2/4 (50%) -> 3/4 (75%) -> 4/4 (100%)."""
    checking = _account(client, "Checking", "checking")
    home = _account(client, "Home", "real_estate")

    step0 = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert step0["summary"]["total_items"] == 3
    assert step0["summary"]["completed_items"] == 0
    assert step0["summary"]["completion_pct"] == 0
    assert step0["summary"]["categorization_active"] is False
    assert step0["all_caught_up"] is False

    _transaction(client, checking, "2026-05-04", "SUPERMARKET", -95.0, "Groceries")
    step1 = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert step1["summary"]["total_items"] == 4
    assert step1["summary"]["completed_items"] == 2
    assert step1["summary"]["completion_pct"] == 50
    assert step1["summary"]["categorization_active"] is True
    assert step1["all_caught_up"] is False

    _snapshot(client, checking, "2026-05", 6200.0)
    step2 = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert step2["summary"]["total_items"] == 4
    assert step2["summary"]["completed_items"] == 3
    assert step2["summary"]["completion_pct"] == 75
    assert step2["all_caught_up"] is False

    _snapshot(client, home, "2026-05", 500000.0)
    step3 = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert step3["summary"]["total_items"] == 4
    assert step3["summary"]["completed_items"] == 4
    assert step3["summary"]["completion_pct"] == 100
    assert step3["all_caught_up"] is True


# Criterion 7
def test_018_criterion_7_skip_and_reinclude_accounts(client):
    """Criterion 7: PUT /api/checkin/skips/{id} excludes skipped accounts from totals while keeping them in accounts."""
    checking = _account(client, "Checking", "checking")
    home = _account(client, "Home", "real_estate")
    policy = _account(client, "Policy", "insurance")

    _transaction(client, checking, "2026-05-03", "PAYCHECK", 5000.0, "Income")
    _snapshot(client, checking, "2026-05", 12000.0)

    initial = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert initial["all_caught_up"] is False
    assert initial["summary"]["balances_done"] == 1
    assert initial["summary"]["balances_total"] == 3
    assert initial["summary"]["skipped_accounts_count"] == 0

    for acct_id in (home, policy):
        skip_resp = client.put(f"/api/checkin/skips/{acct_id}", json={"skipped": True})
        assert skip_resp.status_code == 200, skip_resp.text
        assert skip_resp.json() == {"account_id": acct_id, "skipped": True}

    after_skip = _checkin(client, month="2026-05", as_of="2026-05-15")
    by_name = _accounts_by_name(after_skip)
    assert set(by_name) == {"Checking", "Home", "Policy"}
    assert by_name["Checking"]["skipped"] is False
    assert by_name["Home"]["skipped"] is True
    assert by_name["Policy"]["skipped"] is True
    assert after_skip["summary"]["balances_done"] == 1
    assert after_skip["summary"]["balances_total"] == 1
    assert after_skip["summary"]["skipped_accounts_count"] == 2
    assert after_skip["summary"]["completion_pct"] == 100
    assert after_skip["all_caught_up"] is True

    unskip_resp = client.put(f"/api/checkin/skips/{home}", json={"skipped": False})
    assert unskip_resp.status_code == 200, unskip_resp.text
    assert unskip_resp.json() == {"account_id": home, "skipped": False}

    after_unskip = _checkin(client, month="2026-05", as_of="2026-05-15")
    by_name_unskip = _accounts_by_name(after_unskip)
    assert by_name_unskip["Home"]["skipped"] is False
    assert by_name_unskip["Policy"]["skipped"] is True
    assert after_unskip["summary"]["skipped_accounts_count"] == 1
    assert after_unskip["summary"]["balances_done"] == 1
    assert after_unskip["summary"]["balances_total"] == 2
    assert after_unskip["all_caught_up"] is False

    missing_resp = client.put("/api/checkin/skips/999999", json={"skipped": True})
    assert missing_resp.status_code == 404


# Criterion 8
def test_018_criterion_8_all_accounts_skipped_and_cascade_on_account_delete(client):
    """Criterion 8: Single skipped account yields 0/0 (100% caught up) and DELETE /api/accounts/{id} cascades."""
    solo = _account(client, "Dormant Checking", "checking")

    skip_resp = client.put(f"/api/checkin/skips/{solo}", json={"skipped": True})
    assert skip_resp.status_code == 200, skip_resp.text

    skipped_state = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert skipped_state["summary"]["statements_total"] == 0
    assert skipped_state["summary"]["balances_total"] == 0
    assert skipped_state["summary"]["total_items"] == 0
    assert skipped_state["summary"]["completed_items"] == 0
    assert skipped_state["summary"]["skipped_accounts_count"] == 1
    assert skipped_state["summary"]["completion_pct"] == 100
    assert skipped_state["all_caught_up"] is True

    del_resp = client.delete(f"/api/accounts/{solo}")
    assert del_resp.status_code == 200, del_resp.text

    empty_after_delete = _checkin(client)
    assert empty_after_delete["accounts"] == []
    assert empty_after_delete["summary"]["skipped_accounts_count"] == 0
    assert empty_after_delete["summary"]["completion_pct"] == 0
    assert empty_after_delete["all_caught_up"] is False


# Criterion 9
def test_018_criterion_9_dismissal_per_month_idempotency_and_validation(client):
    """Criterion 9: PUT /api/checkin/dismissal persists per month, is idempotent, undismisses, and validates month."""
    r1 = client.put("/api/checkin/dismissal", json={"month": "2026-05", "dismissed": True})
    assert r1.status_code == 200, r1.text
    assert r1.json() == {"month": "2026-05", "dismissed": True}

    assert _checkin(client, month="2026-05", as_of="2026-05-15")["dismissed"] is True
    assert _checkin(client, month="2026-04", as_of="2026-05-15")["dismissed"] is False
    assert _checkin(client, month="2026-06", as_of="2026-06-15")["dismissed"] is False

    # Idempotent second PUT with dismissed=True
    r2 = client.put("/api/checkin/dismissal", json={"month": "2026-05", "dismissed": True})
    assert r2.status_code == 200, r2.text
    assert r2.json() == {"month": "2026-05", "dismissed": True}
    assert _checkin(client, month="2026-05", as_of="2026-05-15")["dismissed"] is True

    # Undismiss
    r3 = client.put("/api/checkin/dismissal", json={"month": "2026-05", "dismissed": False})
    assert r3.status_code == 200, r3.text
    assert r3.json() == {"month": "2026-05", "dismissed": False}
    assert _checkin(client, month="2026-05", as_of="2026-05-15")["dismissed"] is False

    # Idempotent second PUT with dismissed=False
    r4 = client.put("/api/checkin/dismissal", json={"month": "2026-05", "dismissed": False})
    assert r4.status_code == 200, r4.text
    assert r4.json() == {"month": "2026-05", "dismissed": False}

    for bad_month in ("2026-13", "2026-00", "2026-5", "May"):
        bad_resp = client.put(
            "/api/checkin/dismissal",
            json={"month": bad_month, "dismissed": True},
        )
        assert bad_resp.status_code == 422, (
            f"Expected 422 for month={bad_month!r}, got {bad_resp.status_code}"
        )


# Criterion 10
def test_018_criterion_10_demo_database_and_home_schema_intact(client):
    """Criterion 10: Seeded demo DB reports 10/11 (91%) for L, 10/10 (100%) once RSU skipped, and leaves /api/home intact."""
    from scripts.seed_demo_db import seed

    seed(client)
    today = date.today()
    c_month = f"{today.year:04d}-{today.month:02d}"
    l_month = _shift_month(c_month, -1)

    last_m = _checkin(client, month=l_month)
    assert last_m["summary"] == {
        "completed_items": 10,
        "total_items": 11,
        "completion_pct": 91,
        "statements_done": 2,
        "statements_total": 2,
        "balances_done": 7,
        "balances_total": 8,
        "skipped_accounts_count": 0,
        "categorization_active": True,
        "categorization_done": True,
    }
    assert last_m["all_caught_up"] is False
    assert last_m["uncategorized"] == {"target_month_count": 0, "overall_count": 0}

    by_name = _accounts_by_name(last_m)
    assert len(by_name) == 8
    rsu = by_name["Alex RSU Plan"]
    assert rsu["has_balance"] is False
    assert rsu["balance_age_status"] == "missing"
    for name, acct in by_name.items():
        if name != "Alex RSU Plan":
            assert acct["has_balance"] is True, f"Expected {name} to have a balance in {l_month}"

    this_m = _checkin(client, month=c_month)
    assert this_m["summary"]["completed_items"] == 0
    assert this_m["summary"]["total_items"] == 10
    assert this_m["summary"]["completion_pct"] == 0
    assert this_m["summary"]["categorization_active"] is False

    rsu_id = _account_id_by_name(client, "Alex RSU Plan")
    skip_resp = client.put(f"/api/checkin/skips/{rsu_id}", json={"skipped": True})
    assert skip_resp.status_code == 200, skip_resp.text

    last_m_after = _checkin(client, month=l_month)
    assert last_m_after["summary"]["completed_items"] == 10
    assert last_m_after["summary"]["total_items"] == 10
    assert last_m_after["summary"]["completion_pct"] == 100
    assert last_m_after["all_caught_up"] is True

    home_resp = client.get("/api/home")
    assert home_resp.status_code == 200, home_resp.text
    assert set(home_resp.json().keys()) == {
        "month",
        "net_worth",
        "cash_flow",
        "budget",
        "retirement",
        "attention",
    }


# Criterion 11
def test_018_criterion_11_backup_restore_roundtrip_and_legacy_backup(client, tmp_path):
    """Criterion 11: Skip and dismissal state survive backup/restore; legacy backups lacking new tables restore cleanly."""
    home_id = _account(client, "Family Home", "real_estate")
    skip_resp = client.put(f"/api/checkin/skips/{home_id}", json={"skipped": True})
    assert skip_resp.status_code == 200, skip_resp.text

    dismiss_resp = client.put(
        "/api/checkin/dismissal",
        json={"month": "2026-05", "dismissed": True},
    )
    assert dismiss_resp.status_code == 200, dismiss_resp.text

    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200, backup_resp.text
    backup_bytes = backup_resp.content

    # Clear both states before restoring so we verify the backup genuinely restores them.
    assert client.put(f"/api/checkin/skips/{home_id}", json={"skipped": False}).status_code == 200
    assert (
        client.put(
            "/api/checkin/dismissal",
            json={"month": "2026-05", "dismissed": False},
        ).status_code
        == 200
    )
    cleared = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert cleared["dismissed"] is False
    assert _accounts_by_name(cleared)["Family Home"]["skipped"] is False

    restore_resp = client.post(
        "/api/restore",
        files={"file": ("backup.db", backup_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert restore_resp.status_code == 200, restore_resp.text

    restored = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert restored["dismissed"] is True
    assert restored["summary"]["skipped_accounts_count"] == 1
    assert _accounts_by_name(restored)["Family Home"]["skipped"] is True

    # Build a legacy pre-018 SQLite backup without checkin_skips or checkin_dismissals.
    legacy_path = tmp_path / "legacy_pre_018.db"
    legacy_path.write_bytes(backup_bytes)
    with closing(sqlite3.connect(str(legacy_path))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DROP TABLE IF EXISTS checkin_skips")
        conn.execute("DROP TABLE IF EXISTS checkin_dismissals")
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")
    legacy_bytes = legacy_path.read_bytes()

    legacy_restore = client.post(
        "/api/restore",
        files={"file": ("legacy.db", legacy_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert legacy_restore.status_code == 200, legacy_restore.text

    after_legacy = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert after_legacy["dismissed"] is False
    assert after_legacy["summary"]["skipped_accounts_count"] == 0
    assert _accounts_by_name(after_legacy)["Family Home"]["skipped"] is False

    # Confirm init_db recreated the tables on restore so writes work immediately.
    assert client.put(f"/api/checkin/skips/{home_id}", json={"skipped": True}).status_code == 200
    assert (
        client.put(
            "/api/checkin/dismissal",
            json={"month": "2026-05", "dismissed": True},
        ).status_code
        == 200
    )


# Spec contract edge cases: 99% rounding cap, owner/beneficiary/loan fields, and year 9999-12
def test_018_contract_pct_cap_account_metadata_and_year_9999_boundary(client):
    """Completion pct caps at 99 until all items complete; owner/beneficiary/loan and 9999-12 work."""
    college = _account(client, "College 529", "529", owner="Alex", beneficiary="Maya")
    loan = _account(client, "Auto Loan", "loan", owner="Sam")
    dup_a = _account(client, "Shared Savings", "savings")
    dup_b = _account(client, "Shared Savings", "savings")

    _snapshot(client, college, "2026-05", 25000.0)
    _snapshot(client, loan, "2026-04", -14250.55)
    _snapshot(client, dup_a, "2026-05", 1000.0)
    _snapshot(client, dup_b, "2026-05", 2000.0)
    _transaction(client, dup_a, "2026-05-10", "DEPOSIT", 100.0, "Income")
    _transaction(client, dup_b, "2026-05-10", "DEPOSIT", 200.0, "Income")

    # Currently: 2 statement accounts (both done), 4 balance accounts (3 done, loan missing 2026-05),
    # and 1 categorization item (done) => 6/7. Adding 194 funded real_estate accounts yields 200/201 (99.502%).
    for idx in range(194):
        prop_id = _account(client, f"Prop {idx:03d}", "real_estate")
        _snapshot(client, prop_id, "2026-05", 100000.0)

    # Far-future transaction on 9999-12-31 tests overall_count vs target_month_count and 9999-12 range.
    _transaction(client, dup_a, "9999-12-31", "FAR FUTURE TX", -10.0, "Uncategorized")

    body = _checkin(client, month="2026-05", as_of="2026-05-15")
    assert body["summary"]["completed_items"] == 200
    assert body["summary"]["total_items"] == 201
    assert body["summary"]["completion_pct"] == 99
    assert body["all_caught_up"] is False
    assert body["uncategorized"] == {"target_month_count": 0, "overall_count": 1}

    shared_rows = [a for a in body["accounts"] if a["account_name"] == "Shared Savings"]
    assert [a["account_id"] for a in shared_rows] == [dup_a, dup_b]

    by_id = {a["account_id"]: a for a in body["accounts"]}
    assert by_id[college]["owner"] == "Alex"
    assert by_id[college]["beneficiary"] == "Maya"
    assert by_id[college]["requires_statement"] is False
    assert by_id[college]["has_statement"] is None

    assert by_id[loan]["owner"] == "Sam"
    assert by_id[loan]["beneficiary"] is None
    assert by_id[loan]["requires_statement"] is False
    assert by_id[loan]["has_statement"] is None
    assert by_id[loan]["has_balance"] is False
    assert by_id[loan]["latest_balance_month"] == "2026-04"
    assert by_id[loan]["latest_balance"] == 14250.55

    # Year 9999-12 date range must not overflow date(year + 1, 1, 1).
    far_future = _checkin(client, month="9999-12", as_of="2026-05-15")
    assert far_future["target_month"] == "9999-12"
    assert far_future["uncategorized"]["target_month_count"] == 1
    far_by_id = {a["account_id"]: a for a in far_future["accounts"]}
    assert far_by_id[dup_a]["has_statement"] is True
    assert far_by_id[dup_a]["transaction_count"] == 1
