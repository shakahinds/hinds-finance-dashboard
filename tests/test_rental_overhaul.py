"""Unit and edge-case tests for Issue #73 rental tab overhaul."""

import sqlite3
from typing import Any

import pytest

from backend.database import _migrate_rental_config_columns
from backend.main import (
    _classify_pm_line_text,
    _detect_month_from_text,
    _extract_iso_date_from_text,
    _fixed_cost_group,
    _parse_money_token,
)


def _create_account(client: Any, name: str, acct_type: str, currency: str = "USD") -> int:
    resp = client.post(
        "/api/accounts",
        json={"name": name, "type": acct_type, "owner": "Shaka", "currency": currency},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def test_migrate_rental_config_columns_legacy_table() -> None:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE rental_config (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL UNIQUE,
            monthly_rent REAL,
            purchase_price REAL,
            notes TEXT
        )
        """
    )
    conn.execute(
        "INSERT INTO rental_config (account_id, monthly_rent, purchase_price, notes) "
        "VALUES (1, 2500.0, 400000.0, 'legacy')"
    )
    _migrate_rental_config_columns(conn)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(rental_config)")}
    assert {"cash_invested", "auto_link_transactions", "property_address"}.issubset(cols)
    row = conn.execute("SELECT * FROM rental_config WHERE account_id = 1").fetchone()
    assert row["monthly_rent"] == 2500.0
    assert row["auto_link_transactions"] == 1
    assert row["cash_invested"] is None
    assert row["property_address"] is None
    # Idempotent second call
    _migrate_rental_config_columns(conn)


def test_rental_config_and_fixed_cost_validation_edges(client: Any) -> None:
    acct_id = _create_account(client, "Edge Rental", "real_estate")

    # property_address > 200 chars -> 422
    r_bad_addr = client.post(
        "/api/rental/config",
        json={"account_id": acct_id, "property_address": "x" * 201},
    )
    assert r_bad_addr.status_code == 422

    # Fixed cost creation + PATCH cross-field validation
    r_fc = client.post(
        "/api/rental/fixed-costs",
        json={
            "account_id": acct_id,
            "name": "Mortgage",
            "category": "Rental Mortgage",
            "schedule_e_line": "mortgage_interest",
            "amount": 1500.0,
            "frequency": "monthly",
            "is_mortgage": True,
            "interest_portion": 1000.0,
            "effective_start": "2026-01",
            "effective_end": "2026-12",
        },
    )
    assert r_fc.status_code == 200, r_fc.text
    fc_id = r_fc.json()["id"]

    # Merged interest_portion > amount -> 422
    assert (
        client.patch(
            f"/api/rental/fixed-costs/{fc_id}",
            json={"interest_portion": 1600.0},
        ).status_code
        == 422
    )
    # Merged effective_end < effective_start -> 422
    assert (
        client.patch(
            f"/api/rental/fixed-costs/{fc_id}",
            json={"effective_start": "2026-09", "effective_end": "2026-03"},
        ).status_code
        == 422
    )
    # Invalid schedule_e_line, empty name, empty category, bad month -> 422
    for bad in [
        {"schedule_e_line": "not_a_line"},
        {"name": "   "},
        {"category": "   "},
        {"effective_start": "2026/01"},
    ]:
        assert client.patch(f"/api/rental/fixed-costs/{fc_id}", json=bad).status_code == 422

    # Unknown account_id / cost_id -> 404
    assert client.get("/api/rental/fixed-costs?account_id=99999").status_code == 404
    assert client.patch("/api/rental/fixed-costs/99999", json={"amount": 100.0}).status_code == 404


def test_pm_statement_parse_and_crud_edge_cases(client: Any) -> None:
    acct_id = _create_account(client, "PM Edge Rental", "real_estate")

    # Corrupt PDF -> 400
    r_bad_pdf = client.post(
        f"/api/rental/pm-statements/parse?account_id={acct_id}",
        files={"file": ("broken.pdf", b"not a real pdf", "application/pdf")},
    )
    assert r_bad_pdf.status_code == 400

    # Empty CSV (no header) -> 400
    r_empty_csv = client.post(
        f"/api/rental/pm-statements/parse?account_id={acct_id}",
        files={"file": ("empty.csv", b"", "text/csv")},
    )
    assert r_empty_csv.status_code == 400

    # CSV missing required columns -> 400
    r_bad_csv = client.post(
        f"/api/rental/pm-statements/parse?account_id={acct_id}",
        files={"file": ("bad.csv", b"foo,bar\n1,2\n", "text/csv")},
    )
    assert r_bad_csv.status_code == 400

    # CSV with split income/expense columns and Latin-1 encoding
    split_csv = (
        "Date,Memo,Income,Expense\n"
        "03/01/2026,Caf\xe9 Rent Payment,2000.00,\n"
        "03/05/2026,Plumbing Repair,,150.00\n"
        "03/31/2026,Owner Distribution,,1850.00\n"
    ).encode("latin-1")
    r_split = client.post(
        f"/api/rental/pm-statements/parse?account_id={acct_id}",
        files={"file": ("split.csv", split_csv, "text/csv")},
    )
    assert r_split.status_code == 200, r_split.text
    parsed = r_split.json()
    assert parsed["month"] == "2026-03"
    assert parsed["gross_rent"] == pytest.approx(2000.0)
    assert parsed["total_expenses"] == pytest.approx(150.0)
    assert parsed["owner_draw"] == pytest.approx(1850.0)

    # Empty valid CSV returns 200 with warning
    r_no_rows = client.post(
        f"/api/rental/pm-statements/parse?account_id={acct_id}&month=2026-04",
        files={"file": ("norows.csv", b"Date,Description,Amount\n", "text/csv")},
    )
    assert r_no_rows.status_code == 200
    assert r_no_rows.json()["warnings"]

    # PM statement CRUD 404/422 edges
    assert client.get("/api/rental/pm-statements?account_id=99999").status_code == 404
    assert client.get(f"/api/rental/pm-statements?account_id={acct_id}&year=bad").status_code == 422
    assert (
        client.post(
            "/api/rental/pm-statements",
            json={
                "account_id": acct_id,
                "month": "2026-03",
                "reconciled_transaction_id": 99999,
                "lines": [
                    {
                        "line_type": "income",
                        "description": "Rent",
                        "category": "Rental Income",
                        "amount": 1000.0,
                    }
                ],
            },
        ).status_code
        == 404
    )
    assert (
        client.patch("/api/rental/pm-statements/99999", json={"notes": "missing"}).status_code
        == 404
    )

    # Schedule E with PM statement mortgage line emits Form 1098 warning when unprorated
    r_stmt = client.post(
        "/api/rental/pm-statements",
        json={
            "account_id": acct_id,
            "month": "2026-03",
            "lines": [
                {
                    "line_type": "income",
                    "description": "Rent",
                    "category": "Rental Income",
                    "amount": 2500.0,
                },
                {
                    "line_type": "expense",
                    "description": "Mortgage payment",
                    "category": "Rental Mortgage",
                    "schedule_e_line": "mortgage_interest",
                    "amount": 1200.0,
                },
            ],
        },
    )
    assert r_stmt.status_code == 200, r_stmt.text
    se = client.get(f"/api/rental/schedule-e?account_id={acct_id}&year=2026").json()
    assert any("1098" in w for w in se["warnings"])


def test_rental_parser_helpers() -> None:
    assert _fixed_cost_group("Custom", "taxes", False) == "property_tax"
    assert _fixed_cost_group("Custom", "mortgage_interest", True) == "mortgage"

    assert _classify_pm_line_text("Monthly Rent", line_type_hint="income")[0] == "income"
    assert _classify_pm_line_text("HVAC Repair", category_hint="Repairs")[2] == "repairs"
    assert _classify_pm_line_text("Miscellaneous charge")[2] == "other"

    assert _detect_month_from_text("Statement Period: March 2026") == "2026-03"
    assert _detect_month_from_text("Posted 2026-04-02") == "2026-04"
    assert _detect_month_from_text("Date: 05/12/26") == "2026-05"
    assert _detect_month_from_text("Period 2026-06") == "2026-06"
    assert _detect_month_from_text("no date here") is None

    assert _extract_iso_date_from_text("2026-03-15") == "2026-03-15"
    assert _extract_iso_date_from_text("03/15/26") == "2026-03-15"
    assert _extract_iso_date_from_text("99/99/2026") is None

    assert _parse_money_token("($1,234.56)") == -1234.56
    assert _parse_money_token("-$42.10") == -42.10
    assert _parse_money_token("  ") is None
    assert _parse_money_token("abc") is None


def test_parse_pm_pdf_does_not_swallow_pm_fee_line_as_manager_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: a PDF with no company header must parse PM Fee lines as expenses."""
    from backend import main as main_mod

    class _FakePage:
        def extract_text(self) -> str:
            return (
                "Statement Period: March 2026\n"
                "Monthly Rent $2,800.00\n"
                "Property Management Fee -$280.00\n"
                "Owner Draw -$2,520.00\n"
            )

    class _FakePdf:
        pages = [_FakePage()]

        def __enter__(self) -> "_FakePdf":
            return self

        def __exit__(self, *args: object) -> None:
            return None

    monkeypatch.setattr(main_mod.pdfplumber, "open", lambda *a, **kw: _FakePdf())
    parsed = main_mod._parse_pm_pdf(b"%PDF-fake", None)
    assert parsed["manager_name"] is None
    assert parsed["month"] == "2026-03"
    assert parsed["owner_draw"] == pytest.approx(2520.0)
    descs = [ln["description"] for ln in parsed["lines"]]
    assert "Property Management Fee" in descs
    fee_line = next(ln for ln in parsed["lines"] if ln["description"] == "Property Management Fee")
    assert fee_line["line_type"] == "expense"
    assert fee_line["schedule_e_line"] == "management_fees"
    assert fee_line["amount"] == pytest.approx(280.0)
