"""Unit and integration tests for Spec 019 transaction search, filters, and CSV export."""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date
from typing import Optional

import pytest

from backend.main import (
    _CARD_PAYMENT_TERMS,
    _PERSON_PAYMENT_TERMS,
    TRANSFER,
    _derived_type_sql,
    _export_filename,
    _sanitize_csv_cell,
    classify_transaction,
)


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
    assert _export_filename(None, None, None) == "transactions.csv"
    assert _export_filename("2026-03", None, None) == "transactions-2026-03.csv"
    assert _export_filename("2026-03", "2026-03-01", "2026-03-31") == "transactions-2026-03.csv"
    assert _export_filename("2026-03", "2026-03-01", None) == "transactions-2026-03.csv"
    assert (
        _export_filename(None, "2026-03-01", "2026-03-31")
        == "transactions-2026-03-01-to-2026-03-31.csv"
    )
    assert _export_filename(None, "2026-03-01", None) == "transactions.csv"
    assert _export_filename(None, None, "2026-03-31") == "transactions.csv"
    assert _export_filename("", "2026-03-01", "") == "transactions.csv"

    acct_id = _create_account(client, "Checking", "checking")
    _create_txn(client, acct_id, "2026-03-10", "COFFEE", -5.0, "Dining")

    no_params = client.get("/api/transactions/export")
    assert no_params.status_code == 200
    assert no_params.headers["content-disposition"] == 'attachment; filename="transactions.csv"'

    start_only = client.get("/api/transactions/export", params={"start_date": "2026-03-01"})
    assert start_only.status_code == 200
    assert start_only.headers["content-disposition"] == 'attachment; filename="transactions.csv"'

    end_only = client.get("/api/transactions/export", params={"end_date": "2026-03-31"})
    assert end_only.status_code == 200
    assert end_only.headers["content-disposition"] == 'attachment; filename="transactions.csv"'

    both_dates = client.get(
        "/api/transactions/export",
        params={"start_date": "2026-03-01", "end_date": "2026-03-31"},
    )
    assert both_dates.status_code == 200
    assert (
        both_dates.headers["content-disposition"]
        == 'attachment; filename="transactions-2026-03-01-to-2026-03-31.csv"'
    )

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

    month_and_start = client.get(
        "/api/transactions/export",
        params={"month": "2026-03", "start_date": "2026-03-01"},
    )
    assert month_and_start.status_code == 200
    assert (
        month_and_start.headers["content-disposition"]
        == 'attachment; filename="transactions-2026-03.csv"'
    )


def _expected_derived_type(
    account_type: str,
    amount: float,
    category: Optional[str],
    description: Optional[str],
    income_categories: set[str],
) -> Optional[str]:
    counted = classify_transaction(
        account_type,
        amount,
        category,
        description,
        income_categories,
        count_rental_costs=True,
    )
    if counted is not None:
        return counted.kind
    if category == "Transfer":
        return TRANSFER
    return None


def test_sql_derived_type_matches_classify_transaction_edge_cases(client):
    accounts = {
        acct_type: _create_account(client, f"Acct-{acct_type}", acct_type)
        for acct_type in ("checking", "savings", "credit", "real_estate", "investment")
    }
    for name, is_income in (
        ("Medical Claim Reimbursement", True),
        ("Rental Income", True),
        ("Rental Property Expenses", False),
    ):
        resp = client.post("/api/categories", json={"name": name, "is_income": is_income})
        assert resp.status_code == 200, resp.text

    cats = client.get("/api/categories").json()
    income_categories = {c["name"] for c in cats if c["is_income"]}

    # (acct_type, description, amount, post_category, patch_empty_category)
    cases: list[tuple[str, str, float, Optional[str], bool]] = [
        # Income categories across account types
        ("checking", "PAYROLL CHK", 4000.0, "Income", False),
        ("savings", "INTEREST SAV", 15.0, "Income", False),
        ("credit", "DIVIDEND CRD", 10.0, "Income", False),
        ("real_estate", "RENT INC", 1800.0, "Rental Income", False),
        ("investment", "DIVIDEND INV", 50.0, "Income", False),
        # Reimbursements across account types
        ("checking", "REIMB CHK POS", 150.0, "Medical Claim Reimbursement", False),
        ("checking", "REIMB CHK NEG", -150.0, "Medical Claim Reimbursement", False),
        ("credit", "REIMB CRD NEG", -100.0, "Medical Claim Reimbursement", False),
        ("savings", "REIMB SAV POS", 100.0, "Medical Claim Reimbursement", False),
        # Rental property expenses (count_rental_costs=True -> spending)
        ("checking", "PLUMBER RENTAL", -300.0, "Rental Property Expenses", False),
        # Checking positive amounts with various categories
        ("checking", "DEPOSIT NONE", 75.0, None, False),
        ("checking", "DEPOSIT EMPTY", 75.0, None, True),
        ("checking", "DEPOSIT GROC", 75.0, "Groceries", False),
        ("checking", "DEPOSIT XFER", 75.0, "Transfer", False),
        # Checking zero amounts
        ("checking", "ZERO SHOP", 0.0, "Shopping", False),
        ("checking", "ZERO XFER", 0.0, "Transfer", False),
        # Checking negative with null/empty category and empty description
        ("checking", "NEG NONE CAT", -20.0, None, False),
        ("checking", "NEG EMPTY CAT", -21.0, None, True),
        ("checking", "", -22.0, "Shopping", False),
        # Overlap precedence: card payment beats person payment
        ("checking", "PAYMENT TO METRO CARD", -500.0, "Transfer", False),
        # Receiving transfer legs and non-transfer rows on non-checking/credit accounts
        ("savings", "XFER FROM CHK", 500.0, "Transfer", False),
        ("real_estate", "XFER FROM CHK RE", 500.0, "Transfer", False),
        ("investment", "XFER FROM CHK INV", 500.0, "Transfer", False),
        ("savings", "SAV NON XFER", -25.0, "Shopping", False),
        ("real_estate", "RE NON XFER", -25.0, "Shopping", False),
        ("investment", "INV NON XFER", -25.0, "Shopping", False),
        # Credit card refund
        ("credit", "STORE REFUND", -25.5, "Groceries", False),
    ]
    for idx, term in enumerate(_CARD_PAYMENT_TERMS):
        mixed = term.upper() if idx % 2 == 0 else term.title()
        cases.append(("checking", f"TEST {mixed} CHK", -100.0 - idx, None, False))
        cases.append(("credit", f"TEST {mixed} CRD", -100.0 - idx, "Uncategorized", False))
    for idx, term in enumerate(_PERSON_PAYMENT_TERMS):
        mixed = term.upper() if idx % 2 == 0 else term.title()
        cases.append(("checking", f"SEND {mixed} FRIEND", -50.0 - idx, "Transfer", False))

    expected_by_id: dict[int, Optional[str]] = {}
    expected_by_desc: dict[str, Optional[str]] = {}
    for i, (acct_type, desc, amount, cat, patch_empty) in enumerate(cases):
        day = (i % 28) + 1
        txn = _create_txn(client, accounts[acct_type], f"2026-04-{day:02d}", desc, amount, cat)
        final_cat = cat
        if patch_empty:
            p = client.patch(f"/api/transactions/{txn['id']}", json={"category": ""})
            assert p.status_code == 200, p.text
            final_cat = ""
        expected = _expected_derived_type(acct_type, amount, final_cat, desc, income_categories)
        expected_by_id[txn["id"]] = expected
        expected_by_desc[desc] = expected

    # Verify CSV export derived type column matches Python classification for every row
    export_resp = client.get("/api/transactions/export")
    assert export_resp.status_code == 200
    csv_rows = _parse_csv(export_resp.text)
    assert len(csv_rows) == len(cases)
    for row in csv_rows:
        exp = expected_by_desc[row["description"]]
        assert row["type"] == (exp or ""), f"Mismatch for {row}: expected {exp!r}"

    # Verify type filters return exact ID sets and are pairwise disjoint
    sets_by_type: dict[str, set[int]] = {}
    for tx_type in ("income", "spending", "transfer"):
        resp = client.get("/api/transactions", params={"type": tx_type})
        assert resp.status_code == 200
        actual_ids = {r["id"] for r in resp.json()}
        expected_ids = {tid for tid, t in expected_by_id.items() if t == tx_type}
        assert actual_ids == expected_ids, f"Mismatch for type={tx_type}"
        sets_by_type[tx_type] = actual_ids

    assert sets_by_type["income"].isdisjoint(sets_by_type["spending"])
    assert sets_by_type["income"].isdisjoint(sets_by_type["transfer"])
    assert sets_by_type["spending"].isdisjoint(sets_by_type["transfer"])

    all_resp = client.get("/api/transactions", params={"type": "all"})
    assert all_resp.status_code == 200
    assert {r["id"] for r in all_resp.json()} == set(expected_by_id)

    # Exercise CTE outer ORDER BY for every whitelisted sort_by / sort_dir pair
    for sort_by in ("date", "description", "account", "category", "amount"):
        for sort_dir in ("asc", "desc"):
            r = client.get(
                "/api/transactions",
                params={"type": "spending", "sort_by": sort_by, "sort_dir": sort_dir},
            )
            assert r.status_code == 200, f"{sort_by}/{sort_dir}: {r.text}"
            assert {item["id"] for item in r.json()} == sets_by_type["spending"]


def test_derived_type_sql_handles_null_description_and_category():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(
            """
            CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT, type TEXT);
            CREATE TABLE categories (id INTEGER PRIMARY KEY, name TEXT, is_income INTEGER);
            CREATE TABLE transactions (
                id INTEGER PRIMARY KEY,
                account_id INTEGER,
                amount REAL,
                category TEXT,
                description TEXT
            );
            INSERT INTO accounts (id, name, type) VALUES
                (1, 'Chk', 'checking'),
                (2, 'Sav', 'savings'),
                (3, 'Crd', 'credit'),
                (4, 'RE', 'real_estate');
            INSERT INTO categories (id, name, is_income) VALUES
                (1, 'Income', 1),
                (2, 'Medical Claim Reimbursement', 1),
                (3, 'Groceries', 0);
            """
        )
        rows = [
            (1, -50.0, None, None),
            (1, -50.0, "", None),
            (1, -50.0, "Transfer", None),
            (1, 50.0, None, None),
            (1, 50.0, "Transfer", None),
            (1, 50.0, "Income", None),
            (1, 50.0, "Medical Claim Reimbursement", None),
            (1, -50.0, "Transfer", "ZaPp zElLe friend"),
            (1, -50.0, None, "AutoPay bill"),
            (2, 100.0, None, None),
            (2, 100.0, "Transfer", None),
            (2, 100.0, "Income", None),
            (3, 25.0, None, None),
            (3, 25.0, "", None),
            (3, -25.0, "Transfer", "Payment Thank You"),
            (4, 1000.0, "Income", None),
            (4, 1000.0, "Transfer", None),
        ]
        conn.executemany(
            "INSERT INTO transactions (account_id, amount, category, description) "
            "VALUES (?, ?, ?, ?)",
            rows,
        )
        income_categories = {
            r["name"] for r in conn.execute("SELECT name FROM categories WHERE is_income = 1")
        }
        derived_sql, derived_params = _derived_type_sql()
        result_rows = conn.execute(
            f"""
            SELECT a.type AS account_type, t.amount, t.category, t.description,
                   {derived_sql} AS derived_type
            FROM transactions t
            JOIN accounts a ON a.id = t.account_id
            ORDER BY t.id
            """,
            derived_params,
        ).fetchall()
        assert len(result_rows) == len(rows)
        for row in result_rows:
            expected = _expected_derived_type(
                row["account_type"],
                row["amount"],
                row["category"],
                row["description"],
                income_categories,
            )
            assert row["derived_type"] == expected, (
                f"Mismatch for {dict(row)}: expected {expected!r}"
            )
    finally:
        conn.close()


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
