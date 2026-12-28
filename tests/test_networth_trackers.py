"""Unit and integration tests for emergency fund and debt paydown tracker edge cases."""

from __future__ import annotations

import json
import math
from datetime import date


def _current_month() -> str:
    today = date.today()
    return f"{today.year:04d}-{today.month:02d}"


def _shift_month(ym: str, delta: int) -> str:
    y, m = ym.split("-")
    year, month_zero = divmod(int(y) * 12 + (int(m) - 1) + delta, 12)
    return f"{year:04d}-{month_zero + 1:02d}"


def _create_account(client, name: str, acct_type: str) -> int:
    resp = client.post("/api/accounts", json={"name": name, "type": acct_type})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def _save_snapshot(client, account_id: int, month: str, balance: float) -> None:
    resp = client.post(
        "/api/networth",
        json={"account_id": account_id, "month": month, "balance": balance},
    )
    assert resp.status_code in (200, 201), resp.text


def test_negative_cash_balance_clamps_runway_to_zero_and_keeps_exact_gaps(client):
    c_1 = _shift_month(_current_month(), -1)
    checking_id = _create_account(client, "Overdrawn Checking", "checking")
    _save_snapshot(client, checking_id, c_1, -500.0)
    assert (
        client.patch(
            "/api/networth/trackers/settings",
            json={"monthly_spending_override": 2000.0},
        ).status_code
        == 200
    )

    ef = client.get("/api/networth/trackers").json()["emergency_fund"]
    assert ef["cash_balance"] == -500.0
    assert ef["months_of_runway"] == 0.0
    assert math.copysign(1.0, ef["months_of_runway"]) == 1.0
    assert ef["target_3m"] == 6000.0
    assert ef["target_6m"] == 12000.0
    assert ef["gap_3m"] == -6500.0
    assert ef["gap_6m"] == -12500.0
    assert ef["status"] == "under_target"


def test_amortization_over_1200_months_and_paid_off_with_override(client):
    huge_id = _create_account(client, "Huge Loan", "loan")
    paid_id = _create_account(client, "Zero Loan", "loan")
    _save_snapshot(client, huge_id, "2026-04", 500000.0)
    _save_snapshot(client, paid_id, "2026-04", 0.0)

    # 0% APR at $100/mo takes 5000 months (> 1200)
    assert (
        client.put(
            f"/api/networth/trackers/debts/{huge_id}",
            json={"apr_pct": 0.0, "monthly_payment": 100.0},
        ).status_code
        == 200
    )
    assert (
        client.put(
            f"/api/networth/trackers/debts/{paid_id}",
            json={"apr_pct": 5.5, "monthly_payment": 300.0},
        ).status_code
        == 200
    )

    debts = {
        d["account_name"]: d
        for d in client.get("/api/networth/trackers").json()["debt_paydown"]["debts"]
    }
    huge = debts["Huge Loan"]
    assert huge["projection_mode"] == "amortization"
    assert huge["status"] == "over_100_years"
    assert huge["months_to_payoff"] is None
    assert huge["estimated_payoff_month"] is None
    assert huge["estimated_total_interest"] is None

    paid = debts["Zero Loan"]
    assert paid["projection_mode"] == "amortization"
    assert paid["status"] == "paid_off"
    assert paid["months_to_payoff"] == 0
    assert paid["estimated_payoff_month"] == "2026-04"
    assert paid["estimated_total_interest"] == 0.0
    assert paid["min_monthly_interest"] == 0.0


def test_non_finite_floats_are_rejected(client):
    loan_id = _create_account(client, "Auto Loan", "loan")
    headers = {"Content-Type": "application/json"}

    for raw_body in [
        json.dumps({"monthly_spending_override": float("nan")}, allow_nan=True),
        json.dumps({"monthly_spending_override": float("inf")}, allow_nan=True),
    ]:
        resp = client.patch("/api/networth/trackers/settings", content=raw_body, headers=headers)
        assert resp.status_code == 422, f"Expected 422 for {raw_body}, got {resp.status_code}"

    for raw_body in [
        json.dumps({"apr_pct": float("nan"), "monthly_payment": 500.0}, allow_nan=True),
        json.dumps({"apr_pct": 5.0, "monthly_payment": float("inf")}, allow_nan=True),
    ]:
        resp = client.put(
            f"/api/networth/trackers/debts/{loan_id}",
            content=raw_body,
            headers=headers,
        )
        assert resp.status_code == 422, f"Expected 422 for {raw_body}, got {resp.status_code}"


def test_stale_exclusion_ignored_when_account_type_changes(client):
    savings_id = _create_account(client, "Reclassified", "savings")
    _save_snapshot(client, savings_id, "2026-04", 5000.0)

    r1 = client.patch(
        "/api/networth/trackers/settings",
        json={"excluded_cash_account_ids": [savings_id]},
    )
    assert r1.status_code == 200
    assert r1.json()["excluded_cash_account_ids"] == [savings_id]

    r2 = client.patch(f"/api/accounts/{savings_id}", json={"type": "investment"})
    assert r2.status_code == 200

    # Reading trackers and updating unrelated settings should ignore the stale exclusion
    data = client.get("/api/networth/trackers").json()
    assert data["emergency_fund"]["accounts"] == []
    assert data["emergency_fund"]["cash_balance"] == 0.0

    r3 = client.patch(
        "/api/networth/trackers/settings",
        json={"include_credit_cards": True},
    )
    assert r3.status_code == 200
    assert r3.json()["excluded_cash_account_ids"] == []
    assert r3.json()["include_credit_cards"] is True


def test_exact_monthly_division_does_not_round_up_payoff_months(client):
    loan_id = _create_account(client, "Exact Loan", "loan")
    _save_snapshot(client, loan_id, "2026-03", 18600.0)
    _save_snapshot(client, loan_id, "2026-04", 18000.0)

    d = client.get("/api/networth/trackers").json()["debt_paydown"]["debts"][0]
    assert d["observed_monthly_reduction"] == 600.0
    assert d["months_to_payoff"] == 30
    assert d["estimated_payoff_month"] == "2028-10"


def test_sub_cent_values_rejected_and_auto_spending_avoids_zero_division(client):
    c_1 = _shift_month(_current_month(), -1)
    checking_id = _create_account(client, "Checking", "checking")
    loan_id = _create_account(client, "Auto Loan", "loan")
    _save_snapshot(client, checking_id, c_1, 1000.0)

    # Sub-cent override values round to $0.00 and must be rejected with 422.
    r_ef = client.patch(
        "/api/networth/trackers/settings",
        json={"monthly_spending_override": 0.001},
    )
    assert r_ef.status_code == 422, r_ef.text

    r_debt = client.put(
        f"/api/networth/trackers/debts/{loan_id}",
        json={"apr_pct": 5.0, "monthly_payment": 0.001},
    )
    assert r_debt.status_code == 422, r_debt.text

    # Sub-cent average spending must become None ("no_baseline"), never 0.0 (ZeroDivisionError).
    tx = client.post(
        "/api/transactions",
        json={
            "account_id": checking_id,
            "date": f"{c_1}-10",
            "description": "Tiny Rounding Adjustment",
            "amount": -0.001,
            "category": "Shopping",
        },
    )
    assert tx.status_code in (200, 201), tx.text

    resp = client.get("/api/networth/trackers")
    assert resp.status_code == 200, resp.text
    ef = resp.json()["emergency_fund"]
    assert ef["auto_monthly_spending"] is None
    assert ef["effective_monthly_spending"] is None
    assert ef["spending_source"] == "none"
    assert ef["status"] == "no_baseline"
    assert ef["months_of_runway"] is None
