"""Unit and integration tests for Spec 019 transaction search, filters, and CSV export."""

from __future__ import annotations

import csv
import io
from datetime import date
from typing import Optional

import pytest

from backend.main import _sanitize_csv_cell


def _create_account(client, name: str, acct_type: str = "checking") -> int:
    resp = client.post("/api/accounts", json={"name": name, "type": acct_type})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _create_txn(
    client,
    account_id: int,
    tx_date: str,
    description: str,
    amount: float,
    category: Optional[str] = None,
) -> dict:
    payload: dict = {
        "account_id": account_id,
        "date": tx_date,
        "description": description,
        "amount": amount,
    }
    if category is not None:
        payload["category"] = category
    resp = client.post("/api/transactions", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _parse_csv(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text, newline="")))


@pytest.mark.parametrize("endpoint", ["/api/transactions", "/api/transactions/export"])
@pytest.mark.parametrize(
    "params",
    [
        {"min_amount": "nan"},
        {"max_amount": "nan"},
        {"min_amount": "inf"},
        {"max_amount": "inf"},
        {"min_amount": "-inf"},
        {"max_amount": "-inf"},
    ],
)
def test_non_finite_amount_bounds_return_422(client, endpoint, params):
    resp = client.get(endpoint, params=params)
    assert resp.status_code == 422


def test_export_filename_fallbacks_and_precedence(client):
    acct_id = _create_account(client, "Checking", "checking")
    _create_txn(client, acct_id, "2026-03-10", "COFFEE", -5.0, "Dining")

    start_only = client.get("/api/transactions/export", params={"start_date": "2026-03-01"})
    assert start_only.status_code == 200
    assert start_only.headers["content-disposition"] == 'attachment; filename="transactions.csv"'

    end_only = client.get("/api/transactions/export", params={"end_date": "2026-03-31"})
    assert end_only.status_code == 200
    assert end_only.headers["content-disposition"] == 'attachment; filename="transactions.csv"'

    month_wins = client.get(
        "/api/transactions/export",
        params={
            "month": "2026-03",
            "start_date": "2026-03-01",
            "end_date": "2026-03-31",
        },
    )
    assert month_wins.status_code == 200
    assert (
        month_wins.headers["content-disposition"]
        == 'attachment; filename="transactions-2026-03.csv"'
    )


def test_csv_sanitizer_and_negative_zero_amount(client):
    assert _sanitize_csv_cell(None) == ""
    assert _sanitize_csv_cell("") == ""
    assert _sanitize_csv_cell("   ") == "   "
    assert _sanitize_csv_cell(" \t=1+1") == "' \t=1+1"
    assert _sanitize_csv_cell("\t=1+1") == "'\t=1+1"
    assert _sanitize_csv_cell("\r=1+1") == "'\r=1+1"
    assert _sanitize_csv_cell("FRESH MARKET") == "FRESH MARKET"

    acct_id = _create_account(client, "Checking", "checking")
    _create_txn(client, acct_id, "2026-03-01", "   ", -0.0, "Shopping")
    _create_txn(client, acct_id, "2026-03-02", " \t=1+1", 12.5, "Shopping")

    resp = client.get("/api/transactions/export", params={"sort_by": "date", "sort_dir": "asc"})
    assert resp.status_code == 200
    rows = _parse_csv(resp.text)
    assert len(rows) == 2
    assert rows[0]["description"] == "   "
    assert rows[0]["amount"] == "0.00"
    assert rows[1]["description"] == "' \t=1+1"
    assert rows[1]["amount"] == "12.50"


def test_literal_backslash_search_matches_backslash_only(client):
    acct_id = _create_account(client, "Checking", "checking")
    _create_txn(client, acct_id, "2026-03-01", r"C:\TEMP\STORE", -10.0, "Shopping")
    _create_txn(client, acct_id, "2026-03-02", "REGULAR STORE", -15.0, "Shopping")

    resp = client.get("/api/transactions", params={"q": "\\"})
    assert resp.status_code == 200
    assert [r["description"] for r in resp.json()] == [r"C:\TEMP\STORE"]


def test_post_and_patch_account_name_and_404_errors(client):
    missing_post = client.post(
        "/api/transactions",
        json={
            "account_id": 999999,
            "date": "2026-03-01",
            "description": "GHOST",
            "amount": -5.0,
        },
    )
    assert missing_post.status_code == 404

    missing_patch = client.patch("/api/transactions/999999", json={"category": "Dining"})
    assert missing_patch.status_code == 404

    acct_id = _create_account(client, "Main Checking", "checking")
    created = _create_txn(client, acct_id, "2026-03-01", "DINER", -25.0, "Dining")
    assert created["account_name"] == "Main Checking"

    patched = client.patch(f"/api/transactions/{created['id']}", json={"category": "Groceries"})
    assert patched.status_code == 200
    assert patched.json()["account_name"] == "Main Checking"
    assert patched.json()["category"] == "Groceries"


def test_related_endpoints_unaffected(client):
    today = date.today()
    prev_year, prev_month = (
        (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    )
    month_str = f"{prev_year:04d}-{prev_month:02d}"

    checking = _create_account(client, "Checking", "checking")
    savings = _create_account(client, "Savings", "savings")
    _create_txn(client, checking, f"{month_str}-01", "PAYROLL", 5000.0, "Income")
    _create_txn(client, checking, f"{month_str}-05", "TRANSFER TO SAVINGS", -500.0, "Transfer")
    _create_txn(client, savings, f"{month_str}-05", "TRANSFER FROM CHECKING", 500.0, "Transfer")
    _create_txn(client, checking, f"{month_str}-10", "GROCERIES", -120.0, "Groceries")

    xfer = client.get("/api/transactions", params={"month": month_str, "type": "transfer"})
    assert xfer.status_code == 200
    assert len(xfer.json()) == 2

    home = client.get("/api/home")
    assert home.status_code == 200
    assert home.json()["cash_flow"]["income"] == 5000.0
    assert home.json()["cash_flow"]["spending"] == 120.0

    cashflow = client.get("/api/cashflow", params={"month": month_str})
    assert cashflow.status_code == 200
    assert cashflow.json()["months"][-1]["income"] == 5000.0
    assert cashflow.json()["months"][-1]["spending"] == 120.0

    summary = client.get("/api/spending/summary", params={"month": month_str})
    assert summary.status_code == 200
    assert any(
        c["category"] == "Groceries" and c["spent"] == 120.0 for c in summary.json()["by_category"]
    )

    baseline = client.get("/api/spending/baseline")
    assert baseline.status_code == 200
    assert baseline.json()["months"][-1]["total"] == 120.0
