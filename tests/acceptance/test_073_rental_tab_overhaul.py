"""Acceptance tests for Spec 073: Rental Tab overhaul.

Covers Stage 3 acceptance criteria 1–11 from specs/073-rental-tab-overhaul.md:
- Criteria 1–10: HTTP API contract through the `client` fixture.
- Criterion 11: Document, stylesheet, and script contract via `GET /`.
"""

from __future__ import annotations

import csv
import io
import re
from html.parser import HTMLParser
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# Helpers (stdlib + HTTP API / committed db_conn setup only)
# ---------------------------------------------------------------------------


def _create_account(
    client: Any,
    name: str,
    acct_type: str,
    currency: str = "USD",
) -> int:
    resp = client.post(
        "/api/accounts",
        json={"name": name, "type": acct_type, "currency": currency},
    )
    assert resp.status_code in (200, 201), resp.text
    return int(resp.json()["id"])


def _insert_transaction(
    db_conn: Any,
    account_id: int,
    date: str,
    description: str,
    amount: float,
    category: str,
) -> int:
    cur = db_conn.execute(
        """
        INSERT INTO transactions (account_id, date, description, amount, category)
        VALUES (?, ?, ?, ?, ?)
        """,
        (account_id, date, description, amount, category),
    )
    db_conn.commit()
    return int(cur.lastrowid)


def _set_account_snapshot(
    client: Any,
    account_id: int,
    month: str,
    balance: float,
) -> None:
    resp = client.post(
        "/api/networth",
        json={"account_id": account_id, "month": month, "balance": balance},
    )
    assert resp.status_code in (200, 201), resp.text


def _set_fx_rate(client: Any, currency: str, rate_to_usd: float) -> None:
    resp = client.put(
        f"/api/fx-rates/{currency}",
        json={"rate_to_usd": rate_to_usd},
    )
    assert resp.status_code in (200, 201), resp.text


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _make_simple_pdf(lines: list[str]) -> bytes:
    """Build a minimal valid PDF 1.4 document with positioned Helvetica text lines."""
    stream_cmds = ["BT", "/F1 12 Tf"]
    y = 720
    for line in lines:
        stream_cmds.append(f"1 0 0 1 72 {y} Tm ({_pdf_escape(line)}) Tj")
        y -= 18
    stream_cmds.append("ET")
    stream_bytes = ("\n".join(stream_cmds) + "\n").encode("latin-1", errors="replace")

    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream\nendobj\n"
        ),
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)

    xref_offset = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(out)


# ---------------------------------------------------------------------------
# Criterion 1: Auto-linking across checking/savings/credit, direct entries,
# household exclusion, transaction metadata, and 401 when unauthenticated
# ---------------------------------------------------------------------------


def test_073_criterion_01_auto_linked_transactions_and_auth(
    client: Any,
    db_conn: Any,
) -> None:
    rental_id = _create_account(client, "Austin Rental", "real_estate")
    checking_id = _create_account(client, "Main Checking", "checking")
    savings_id = _create_account(client, "Reserve Savings", "savings")
    credit_id = _create_account(client, "Landlord Visa", "credit")

    # Rental-linked transactions in 2026
    tx_chk_rent = _insert_transaction(
        db_conn, checking_id, "2026-03-01", "Tenant ACH Rent", 2200.00, "Rental Income"
    )
    tx_sav_rent = _insert_transaction(
        db_conn, savings_id, "2026-03-02", "Parking Space Rent", 100.00, "Rent Income"
    )
    tx_prop_tax = _insert_transaction(
        db_conn, checking_id, "2026-03-05", "Travis County Tax", -300.00, "Property Tax"
    )
    tx_hoa = _insert_transaction(db_conn, checking_id, "2026-03-06", "Oak HOA Dues", -150.00, "HOA")
    tx_mortgage = _insert_transaction(
        db_conn, checking_id, "2026-03-07", "Rental Loan P&I", -1200.00, "Rental Mortgage"
    )
    tx_cc_charge = _insert_transaction(
        db_conn, credit_id, "2026-03-10", "Home Depot Water Heater", 250.00, "Repairs & Maintenance"
    )
    tx_cc_refund = _insert_transaction(
        db_conn, credit_id, "2026-03-12", "Home Depot Return", -50.00, "Repairs & Maintenance"
    )
    tx_direct_ins = _insert_transaction(
        db_conn, rental_id, "2026-03-15", "Umbrella Policy Rider", -75.00, "Insurance"
    )

    # Household transactions that MUST NEVER auto-link
    household_ids = {
        _insert_transaction(db_conn, checking_id, "2026-03-01", "Payroll", 6000.00, "Income"),
        _insert_transaction(
            db_conn, checking_id, "2026-03-08", "City Electric", -200.00, "Utilities"
        ),
        _insert_transaction(
            db_conn, checking_id, "2026-03-09", "Auto Policy", -180.00, "Insurance"
        ),
        _insert_transaction(
            db_conn, checking_id, "2026-03-01", "Primary Mortgage", -2400.00, "Rent/Mortgage"
        ),
        _insert_transaction(db_conn, credit_id, "2026-03-11", "Trader Joes", 120.00, "Groceries"),
    }

    resp = client.get(f"/api/rental/summary?account_id={rental_id}&year=2026")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["ytd_income"] == pytest.approx(2300.0)
    assert data["actual_operating_expenses"] == pytest.approx(725.0)
    assert data["actual_mortgage_payments"] == pytest.approx(1200.0)
    assert data["ytd_expenses"] == pytest.approx(1925.0)
    assert data["ytd_net_profit"] == pytest.approx(375.0)

    tx_by_id = {t["id"]: t for t in data["transactions"]}
    assert household_ids.isdisjoint(tx_by_id.keys())
    assert set(tx_by_id.keys()) == {
        tx_chk_rent,
        tx_sav_rent,
        tx_prop_tax,
        tx_hoa,
        tx_mortgage,
        tx_cc_charge,
        tx_cc_refund,
        tx_direct_ins,
    }

    # Direct entry metadata
    direct_item = tx_by_id[tx_direct_ins]
    assert direct_item["source"] == "direct"
    assert direct_item["rental_impact"] == pytest.approx(-75.0)
    assert direct_item["schedule_e_line"] == "insurance"

    # Auto-linked metadata & sign normalization
    auto_expectations = {
        tx_chk_rent: ("checking", 2200.0, None),
        tx_sav_rent: ("savings", 100.0, None),
        tx_prop_tax: ("checking", -300.0, "taxes"),
        tx_hoa: ("checking", -150.0, "other"),
        tx_mortgage: ("checking", -1200.0, "mortgage_interest"),
        tx_cc_charge: ("credit", -250.0, "repairs"),
        tx_cc_refund: ("credit", 50.0, "repairs"),
    }
    for tx_id, (expected_type, expected_impact, expected_se_line) in auto_expectations.items():
        item = tx_by_id[tx_id]
        assert item["source"] == "auto_linked"
        assert item["account_name"]
        assert item["account_type"] == expected_type
        assert "schedule_e_line" in item
        if expected_se_line is not None:
            assert item["schedule_e_line"] == expected_se_line
        assert item["rental_impact"] == pytest.approx(expected_impact)

    # Clearing session cookie -> all /api/rental/* endpoints return 401
    client.cookies.clear()
    unauth_calls = [
        client.get(f"/api/rental/summary?account_id={rental_id}&year=2026"),
        client.get(f"/api/rental/config?account_id={rental_id}"),
        client.post("/api/rental/config", json={"account_id": rental_id}),
        client.put(
            f"/api/rental/transactions/{tx_chk_rent}/property",
            json={"property_account_id": rental_id},
        ),
        client.get(f"/api/rental/fixed-costs?account_id={rental_id}"),
        client.post(
            "/api/rental/fixed-costs",
            json={
                "account_id": rental_id,
                "name": "Tax",
                "category": "Property Tax",
                "schedule_e_line": "taxes",
                "amount": 100.0,
                "frequency": "annual",
            },
        ),
        client.patch("/api/rental/fixed-costs/1", json={"active": False}),
        client.delete("/api/rental/fixed-costs/1"),
        client.post(
            f"/api/rental/pm-statements/parse?account_id={rental_id}",
            files={
                "file": ("stmt.csv", b"Date,Description,Amount\n2026-03-01,Rent,1000\n", "text/csv")
            },
        ),
        client.get(f"/api/rental/pm-statements?account_id={rental_id}&year=2026"),
        client.post(
            "/api/rental/pm-statements",
            json={
                "account_id": rental_id,
                "month": "2026-03",
                "lines": [
                    {
                        "line_type": "income",
                        "description": "Rent",
                        "category": "Rental Income",
                        "amount": 1000.0,
                    }
                ],
            },
        ),
        client.patch("/api/rental/pm-statements/1", json={"notes": "x"}),
        client.delete("/api/rental/pm-statements/1"),
        client.get(f"/api/rental/schedule-e?account_id={rental_id}&year=2026"),
        client.get(f"/api/rental/schedule-e/export?account_id={rental_id}&year=2026"),
    ]
    for res in unauth_calls:
        assert res.status_code == 401, f"Expected 401, got {res.status_code}: {res.text}"


# ---------------------------------------------------------------------------
# Criterion 2: Multi-property config & explicit transaction property assignment
# ---------------------------------------------------------------------------


def test_073_criterion_02_multi_property_config_and_assignments(
    client: Any,
    db_conn: Any,
) -> None:
    home_id = _create_account(client, "Home", "real_estate")
    austin_id = _create_account(client, "Austin Rental", "real_estate")
    checking_id = _create_account(client, "Family Checking", "checking")

    rent_tx_id = _insert_transaction(
        db_conn, checking_id, "2026-03-05", "March Rent Deposit", 2400.00, "Rental Income"
    )
    landscaping_tx_id = _insert_transaction(
        db_conn, checking_id, "2026-03-14", "Tree Trimming", -400.00, "Custom Landscaping"
    )

    r_home_cfg = client.post(
        "/api/rental/config",
        json={"account_id": home_id, "auto_link_transactions": False},
    )
    assert r_home_cfg.status_code == 200, r_home_cfg.text

    r_austin_cfg = client.post(
        "/api/rental/config",
        json={
            "account_id": austin_id,
            "auto_link_transactions": True,
            "cash_invested": 90000.0,
            "property_address": "123 Oak Ln, Austin, TX",
        },
    )
    assert r_austin_cfg.status_code == 200, r_austin_cfg.text

    # Negative cash_invested rejected with 422
    r_bad_cfg = client.post(
        "/api/rental/config",
        json={"account_id": austin_id, "cash_invested": -1.0},
    )
    assert r_bad_cfg.status_code == 422

    cfg_out = client.get(f"/api/rental/config?account_id={austin_id}")
    assert cfg_out.status_code == 200
    cfg_json = cfg_out.json()
    assert cfg_json["cash_invested"] == pytest.approx(90000.0)
    assert cfg_json["auto_link_transactions"] is True
    assert cfg_json["property_address"] == "123 Oak Ln, Austin, TX"

    # Home does not auto-pull; Austin auto-pulls rent but excludes unrecognized category
    s_home = client.get(f"/api/rental/summary?account_id={home_id}&year=2026").json()
    assert s_home["ytd_income"] == pytest.approx(0.0)

    s_austin = client.get(f"/api/rental/summary?account_id={austin_id}&year=2026").json()
    assert s_austin["ytd_income"] == pytest.approx(2400.0)
    assert all(t["id"] != landscaping_tx_id for t in s_austin["transactions"])

    # Assign Custom Landscaping to Home (even though Home has auto_link_transactions=False)
    assign_land = client.put(
        f"/api/rental/transactions/{landscaping_tx_id}/property",
        json={"property_account_id": home_id},
    )
    assert assign_land.status_code == 200, assign_land.text
    assert assign_land.json() == {
        "transaction_id": landscaping_tx_id,
        "property_account_id": home_id,
    }

    s_home2 = client.get(f"/api/rental/summary?account_id={home_id}&year=2026").json()
    assert s_home2["actual_operating_expenses"] == pytest.approx(400.0)
    assert any(t["id"] == landscaping_tx_id for t in s_home2["transactions"])

    s_austin2 = client.get(f"/api/rental/summary?account_id={austin_id}&year=2026").json()
    assert all(t["id"] != landscaping_tx_id for t in s_austin2["transactions"])

    # Assign the $2,400 Rental Income deposit to Home -> moves out of Austin into Home
    assign_rent = client.put(
        f"/api/rental/transactions/{rent_tx_id}/property",
        json={"property_account_id": home_id},
    )
    assert assign_rent.status_code == 200
    assert client.get(f"/api/rental/summary?account_id={austin_id}&year=2026").json()[
        "ytd_income"
    ] == pytest.approx(0.0)
    assert client.get(f"/api/rental/summary?account_id={home_id}&year=2026").json()[
        "ytd_income"
    ] == pytest.approx(2400.0)

    # Unassign back to automatic matching
    unassign_rent = client.put(
        f"/api/rental/transactions/{rent_tx_id}/property",
        json={"property_account_id": None},
    )
    assert unassign_rent.status_code == 200
    assert unassign_rent.json() == {
        "transaction_id": rent_tx_id,
        "property_account_id": None,
    }
    assert client.get(f"/api/rental/summary?account_id={austin_id}&year=2026").json()[
        "ytd_income"
    ] == pytest.approx(2400.0)
    assert client.get(f"/api/rental/summary?account_id={home_id}&year=2026").json()[
        "ytd_income"
    ] == pytest.approx(0.0)

    # Error handling: missing transaction (404), missing account (404), non-real_estate account (400)
    assert (
        client.put(
            "/api/rental/transactions/999999/property",
            json={"property_account_id": home_id},
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/rental/transactions/{rent_tx_id}/property",
            json={"property_account_id": 999999},
        ).status_code
        == 404
    )
    assert (
        client.put(
            f"/api/rental/transactions/{rent_tx_id}/property",
            json={"property_account_id": checking_id},
        ).status_code
        == 400
    )


# ---------------------------------------------------------------------------
# Criterion 3: Property Manager PDF & CSV statement parsing
# ---------------------------------------------------------------------------


def test_073_criterion_03_pm_statement_parse_pdf_csv_and_errors(
    client: Any,
    db_conn: Any,
) -> None:
    rental_id = _create_account(client, "Austin Rental", "real_estate")
    checking_id = _create_account(client, "Main Checking", "checking")
    deposit_tx_id = _insert_transaction(
        db_conn, checking_id, "2026-03-10", "PM Owner ACH", 2400.00, "Rental Income"
    )

    # 1. Valid PDF statement with income, expenses, and Owner Draw
    pdf_bytes = _make_simple_pdf(
        [
            "Oakwood Property Management",
            "Statement Period: March 2026",
            "Monthly Rent $2,800.00",
            "Pet Rent $50.00",
            "Management Fee (10%) -$285.00",
            "Plumbing Repair -$165.00",
            "Owner Draw $2,400.00",
        ]
    )
    r_pdf = client.post(
        f"/api/rental/pm-statements/parse?account_id={rental_id}",
        files={"file": ("march_2026_statement.pdf", pdf_bytes, "application/pdf")},
    )
    assert r_pdf.status_code == 200, r_pdf.text
    parsed_pdf = r_pdf.json()
    assert parsed_pdf["month"] == "2026-03"
    assert parsed_pdf["gross_rent"] == pytest.approx(2850.0)
    assert parsed_pdf["total_expenses"] == pytest.approx(450.0)
    assert parsed_pdf["owner_draw"] == pytest.approx(2400.0)

    # Owner Draw must NEVER be classified as an expense or income line
    assert all("owner draw" not in ln["description"].lower() for ln in parsed_pdf["lines"])
    expense_lines = [ln for ln in parsed_pdf["lines"] if ln["line_type"] == "expense"]
    mgmt_lines = [ln for ln in expense_lines if "management" in ln["description"].lower()]
    plumb_lines = [ln for ln in expense_lines if "plumbing" in ln["description"].lower()]
    assert len(mgmt_lines) == 1 and mgmt_lines[0]["schedule_e_line"] == "management_fees"
    assert len(plumb_lines) == 1 and plumb_lines[0]["schedule_e_line"] == "repairs"

    # Candidate bank deposit matched with exact_amount_match is True
    candidates = {c["id"]: c for c in parsed_pdf["candidate_bank_transactions"]}
    assert deposit_tx_id in candidates
    assert candidates[deposit_tx_id]["exact_amount_match"] is True

    # Parse endpoint writes no database rows
    list_after_parse = client.get(f"/api/rental/pm-statements?account_id={rental_id}")
    assert list_after_parse.status_code == 200
    assert list_after_parse.json() == []

    # 2. CSV PM statement with Date,Description,Type,Amount
    csv_text = (
        "Date,Description,Type,Amount\n"
        "2026-03-01,Monthly Rent,Income,2800.00\n"
        "2026-03-01,Pet Rent,Income,50.00\n"
        "2026-03-05,Management Fee (10%),Expense,-285.00\n"
        "2026-03-12,Plumbing Repair,Expense,-165.00\n"
        "2026-03-10,Owner Draw,Owner Draw,2400.00\n"
    )
    r_csv = client.post(
        f"/api/rental/pm-statements/parse?account_id={rental_id}",
        files={"file": ("march_2026.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert r_csv.status_code == 200, r_csv.text
    parsed_csv = r_csv.json()
    assert parsed_csv["month"] == "2026-03"
    assert parsed_csv["gross_rent"] == pytest.approx(2850.0)
    assert parsed_csv["total_expenses"] == pytest.approx(450.0)
    assert parsed_csv["owner_draw"] == pytest.approx(2400.0)
    assert all("owner draw" not in ln["description"].lower() for ln in parsed_csv["lines"])
    assert any(
        c["id"] == deposit_tx_id and c["exact_amount_match"] is True
        for c in parsed_csv["candidate_bank_transactions"]
    )

    # 3. Valid PDF with zero recognized line items -> 200, lines == [], non-empty warnings
    empty_pdf_bytes = _make_simple_pdf(
        [
            "Oakwood Property Management Cover Sheet",
            "No financial activity recorded on this cover page",
        ]
    )
    r_empty_pdf = client.post(
        f"/api/rental/pm-statements/parse?account_id={rental_id}",
        files={"file": ("cover_only.pdf", empty_pdf_bytes, "application/pdf")},
    )
    assert r_empty_pdf.status_code == 200, r_empty_pdf.text
    empty_json = r_empty_pdf.json()
    assert empty_json["lines"] == []
    assert isinstance(empty_json["warnings"], list) and len(empty_json["warnings"]) >= 1

    # 4. Corrupt non-PDF bytes as .pdf and unsupported .txt extension -> 400
    r_corrupt = client.post(
        f"/api/rental/pm-statements/parse?account_id={rental_id}",
        files={"file": ("corrupt.pdf", b"not-a-pdf-at-all", "application/pdf")},
    )
    assert r_corrupt.status_code == 400

    r_txt = client.post(
        f"/api/rental/pm-statements/parse?account_id={rental_id}",
        files={"file": ("statement.txt", b"Monthly Rent $2800.00", "text/plain")},
    )
    assert r_txt.status_code == 400


# ---------------------------------------------------------------------------
# Criterion 4: Property Manager statement CRUD, 409 conflict, replace, & 422
# ---------------------------------------------------------------------------


def test_073_criterion_04_pm_statement_crud_and_validation(client: Any) -> None:
    rental_id = _create_account(client, "Austin Rental", "real_estate")

    payload = {
        "account_id": rental_id,
        "month": "2026-03",
        "manager_name": "Oakwood PM",
        "lines": [
            {
                "line_type": "income",
                "date": "2026-03-01",
                "description": "Monthly Rent",
                "category": "Rental Income",
                "amount": 2800.0,
            },
            {
                "line_type": "income",
                "date": "2026-03-01",
                "description": "Pet Rent",
                "category": "Rental Income",
                "amount": 50.0,
            },
            {
                "line_type": "expense",
                "date": "2026-03-05",
                "description": "Management Fee",
                "category": "Property Management Fee",
                "schedule_e_line": "management_fees",
                "amount": 285.0,
            },
            {
                "line_type": "expense",
                "date": "2026-03-12",
                "description": "Plumbing Repair",
                "category": "Repairs & Maintenance",
                "schedule_e_line": "repairs",
                "amount": 165.0,
            },
        ],
    }

    r_create = client.post("/api/rental/pm-statements", json=payload)
    assert r_create.status_code == 200, r_create.text
    stmt = r_create.json()
    stmt_id = stmt["id"]
    assert isinstance(stmt_id, int) and stmt_id > 0
    assert stmt["accounting_mode"] == "gross_statement"
    assert stmt["gross_rent"] == pytest.approx(2850.0)
    assert stmt["total_expenses"] == pytest.approx(450.0)
    assert stmt["net_owner_draw"] == pytest.approx(2400.0)

    # GET returns statement with lines
    r_list = client.get(f"/api/rental/pm-statements?account_id={rental_id}&year=2026")
    assert r_list.status_code == 200
    listed = r_list.json()
    assert len(listed) == 1
    assert listed[0]["id"] == stmt_id
    assert len(listed[0]["lines"]) == 4

    # Duplicate month without replace: true -> 409
    r_dup = client.post("/api/rental/pm-statements", json=payload)
    assert r_dup.status_code == 409

    # Duplicate month with replace: true -> 200 and atomically replaces statement & lines
    replacement_payload = {
        "account_id": rental_id,
        "month": "2026-03",
        "manager_name": "Oakwood PM Revised",
        "replace": True,
        "lines": [
            {
                "line_type": "income",
                "date": "2026-03-01",
                "description": "Revised Rent",
                "category": "Rental Income",
                "amount": 2900.0,
            },
            {
                "line_type": "expense",
                "date": "2026-03-05",
                "description": "Management Fee",
                "category": "Property Management Fee",
                "schedule_e_line": "management_fees",
                "amount": 290.0,
            },
        ],
    }
    r_rep = client.post("/api/rental/pm-statements", json=replacement_payload)
    assert r_rep.status_code == 200, r_rep.text
    rep_stmt = r_rep.json()
    rep_id = rep_stmt["id"]
    assert rep_stmt["gross_rent"] == pytest.approx(2900.0)
    assert rep_stmt["total_expenses"] == pytest.approx(290.0)
    assert len(rep_stmt["lines"]) == 2

    listed_after_rep = client.get(
        f"/api/rental/pm-statements?account_id={rental_id}&year=2026"
    ).json()
    assert len(listed_after_rep) == 1
    assert listed_after_rep[0]["id"] == rep_id
    assert len(listed_after_rep[0]["lines"]) == 2

    # PATCH updates notes, owner_draw, and lines
    r_patch = client.patch(
        f"/api/rental/pm-statements/{rep_id}",
        json={
            "notes": "Verified against March PDF",
            "owner_draw": 2550.0,
            "lines": [
                {
                    "line_type": "income",
                    "description": "Revised Rent",
                    "category": "Rental Income",
                    "amount": 2900.0,
                },
                {
                    "line_type": "expense",
                    "description": "Management Fee",
                    "category": "Property Management Fee",
                    "schedule_e_line": "management_fees",
                    "amount": 350.0,
                },
            ],
        },
    )
    assert r_patch.status_code == 200, r_patch.text
    patched = r_patch.json()
    assert patched["notes"] == "Verified against March PDF"
    assert patched["owner_draw"] == pytest.approx(2550.0)
    assert patched["total_expenses"] == pytest.approx(350.0)

    # DELETE removes statement and its lines
    r_del = client.delete(f"/api/rental/pm-statements/{rep_id}")
    assert r_del.status_code == 200
    assert r_del.json() == {"status": "ok"}
    assert client.get(f"/api/rental/pm-statements?account_id={rental_id}&year=2026").json() == []
    assert client.delete(f"/api/rental/pm-statements/{rep_id}").status_code == 404

    # Invalid inputs -> 422
    invalid_payloads = [
        # Malformed month
        {
            "account_id": rental_id,
            "month": "2026/03",
            "lines": [
                {
                    "line_type": "income",
                    "description": "Rent",
                    "category": "Rental Income",
                    "amount": 1000.0,
                }
            ],
        },
        # Empty lines
        {
            "account_id": rental_id,
            "month": "2026-04",
            "lines": [],
        },
        # Negative line amount
        {
            "account_id": rental_id,
            "month": "2026-04",
            "lines": [
                {
                    "line_type": "expense",
                    "description": "Repair",
                    "category": "Repairs & Maintenance",
                    "schedule_e_line": "repairs",
                    "amount": -50.0,
                }
            ],
        },
        # Unknown schedule_e_line
        {
            "account_id": rental_id,
            "month": "2026-04",
            "lines": [
                {
                    "line_type": "expense",
                    "description": "Repair",
                    "category": "Repairs & Maintenance",
                    "schedule_e_line": "unknown_irs_line",
                    "amount": 50.0,
                }
            ],
        },
    ]
    for bad in invalid_payloads:
        assert client.post("/api/rental/pm-statements", json=bad).status_code == 422


# ---------------------------------------------------------------------------
# Criterion 5: PM reconciliation, cross-month auto-reconcile, anti-double-count,
# same-month fallback suppression, and net_bank accounting mode toggle
# ---------------------------------------------------------------------------


def test_073_criterion_05_pm_reconciliation_and_accounting_modes(
    client: Any,
    db_conn: Any,
) -> None:
    rental_id = _create_account(client, "Austin Rental", "real_estate")
    checking_id = _create_account(client, "Main Checking", "checking")

    apr_deposit_id = _insert_transaction(
        db_conn, checking_id, "2026-04-02", "Oakwood PM ACH Payout", 2400.00, "Rental Income"
    )
    _insert_transaction(db_conn, checking_id, "2026-03-05", "Oak HOA March", -150.00, "HOA")

    r_stmt = client.post(
        "/api/rental/pm-statements",
        json={
            "account_id": rental_id,
            "month": "2026-03",
            "manager_name": "Oakwood PM",
            "owner_draw": 2400.0,
            "lines": [
                {
                    "line_type": "income",
                    "date": "2026-03-01",
                    "description": "Gross Rent",
                    "category": "Rental Income",
                    "amount": 2850.0,
                },
                {
                    "line_type": "expense",
                    "date": "2026-03-05",
                    "description": "PM Fee",
                    "category": "Property Management Fee",
                    "schedule_e_line": "management_fees",
                    "amount": 285.0,
                },
                {
                    "line_type": "expense",
                    "date": "2026-03-15",
                    "description": "Sink Repair",
                    "category": "Repairs & Maintenance",
                    "schedule_e_line": "repairs",
                    "amount": 165.0,
                },
            ],
        },
    )
    assert r_stmt.status_code == 200, r_stmt.text
    stmt = r_stmt.json()
    stmt_id = stmt["id"]
    assert stmt["reconciled_transaction_id"] == apr_deposit_id

    # Default gross_statement mode: no double-counting of reconciled 2026-04-02 deposit
    s_gross = client.get(f"/api/rental/summary?account_id={rental_id}&year=2026").json()
    assert s_gross["ytd_income"] == pytest.approx(2850.0)
    assert s_gross["actual_operating_expenses"] == pytest.approx(600.0)
    assert s_gross["ytd_net_profit"] == pytest.approx(2250.0)

    apr_tx_entry = next(t for t in s_gross["transactions"] if t["id"] == apr_deposit_id)
    assert apr_tx_entry["excluded_from_totals"] is True
    assert apr_tx_entry["reconciled_by_pm_statement_id"] == stmt_id

    # Switch to net_bank mode -> reconciled deposit counts as income, PM lines excluded, HOA kept
    r_net = client.patch(
        f"/api/rental/pm-statements/{stmt_id}",
        json={"accounting_mode": "net_bank"},
    )
    assert r_net.status_code == 200, r_net.text
    s_net = client.get(f"/api/rental/summary?account_id={rental_id}&year=2026").json()
    assert s_net["ytd_income"] == pytest.approx(2400.0)
    assert s_net["actual_operating_expenses"] == pytest.approx(150.0)
    assert s_net["ytd_net_profit"] == pytest.approx(2250.0)

    # Restore gross_statement and test same-month fallback suppression when unlinked
    mar_deposit_id = _insert_transaction(
        db_conn, checking_id, "2026-03-28", "Unlinked March Deposit", 2400.00, "Rental Income"
    )
    r_unlink = client.patch(
        f"/api/rental/pm-statements/{stmt_id}",
        json={"accounting_mode": "gross_statement", "reconciled_transaction_id": None},
    )
    assert r_unlink.status_code == 200, r_unlink.text

    s_superseded = client.get(f"/api/rental/summary?account_id={rental_id}&year=2026").json()
    mar_tx_entry = next(t for t in s_superseded["transactions"] if t["id"] == mar_deposit_id)
    assert mar_tx_entry["excluded_from_totals"] is True
    assert mar_tx_entry["exclusion_reason"] == "superseded_by_pm_statement"


# ---------------------------------------------------------------------------
# Criterion 6: Fixed-cost schedule CRUD, frequency accruals, and 422 checks
# ---------------------------------------------------------------------------


def test_073_criterion_06_fixed_costs_crud_and_validation(client: Any) -> None:
    rental_id = _create_account(client, "Austin Rental", "real_estate")

    specs = [
        {
            "account_id": rental_id,
            "name": "County Property Tax",
            "amount": 3600.0,
            "frequency": "annual",
            "category": "Property Tax",
            "schedule_e_line": "taxes",
            "is_mortgage": False,
        },
        {
            "account_id": rental_id,
            "name": "Landlord Insurance",
            "amount": 600.0,
            "frequency": "semi_annual",
            "category": "Property Insurance",
            "schedule_e_line": "insurance",
            "is_mortgage": False,
        },
        {
            "account_id": rental_id,
            "name": "Quarterly Water",
            "amount": 150.0,
            "frequency": "quarterly",
            "category": "Rental Utilities",
            "schedule_e_line": "utilities",
            "is_mortgage": False,
        },
        {
            "account_id": rental_id,
            "name": "Rental Mortgage P&I",
            "amount": 1400.0,
            "frequency": "monthly",
            "category": "Rental Mortgage",
            "schedule_e_line": "mortgage_interest",
            "is_mortgage": True,
            "interest_portion": 1050.0,
        },
    ]

    created_by_name: dict[str, dict[str, Any]] = {}
    for body in specs:
        res = client.post("/api/rental/fixed-costs", json=body)
        assert res.status_code == 200, res.text
        created_by_name[body["name"]] = res.json()

    r_list = client.get(f"/api/rental/fixed-costs?account_id={rental_id}")
    assert r_list.status_code == 200
    by_name = {item["name"]: item for item in r_list.json()}
    assert set(by_name.keys()) == set(created_by_name.keys())

    expected_accruals = {
        "County Property Tax": (300.0, 3600.0),
        "Landlord Insurance": (100.0, 1200.0),
        "Quarterly Water": (50.0, 600.0),
        "Rental Mortgage P&I": (1400.0, 16800.0),
    }
    for name, (exp_monthly, exp_annual) in expected_accruals.items():
        assert by_name[name]["monthly_equivalent"] == pytest.approx(exp_monthly)
        assert by_name[name]["annual_amount"] == pytest.approx(exp_annual)

    # PATCH updates amount, active, or interest_portion and recomputes accruals
    water_id = by_name["Quarterly Water"]["id"]
    r_patch_water = client.patch(
        f"/api/rental/fixed-costs/{water_id}",
        json={"amount": 180.0, "active": False},
    )
    assert r_patch_water.status_code == 200, r_patch_water.text
    patched_water = r_patch_water.json()
    assert patched_water["active"] is False
    assert patched_water["monthly_equivalent"] == pytest.approx(60.0)
    assert patched_water["annual_amount"] == pytest.approx(720.0)

    mort_id = by_name["Rental Mortgage P&I"]["id"]
    r_patch_mort = client.patch(
        f"/api/rental/fixed-costs/{mort_id}",
        json={"interest_portion": 1000.0},
    )
    assert r_patch_mort.status_code == 200
    assert r_patch_mort.json()["interest_portion"] == pytest.approx(1000.0)

    # DELETE removes the row
    r_del = client.delete(f"/api/rental/fixed-costs/{water_id}")
    assert r_del.status_code == 200
    assert r_del.json() == {"status": "ok"}
    remaining_ids = {
        item["id"] for item in client.get(f"/api/rental/fixed-costs?account_id={rental_id}").json()
    }
    assert water_id not in remaining_ids
    assert client.delete(f"/api/rental/fixed-costs/{water_id}").status_code == 404

    # Invalid requests -> 422
    base_valid = {
        "account_id": rental_id,
        "name": "Test Cost",
        "category": "Property Tax",
        "schedule_e_line": "taxes",
        "amount": 500.0,
        "frequency": "annual",
    }
    invalid_bodies = [
        {**base_valid, "amount": 0.0},
        {**base_valid, "amount": -100.0},
        {**base_valid, "is_mortgage": True, "interest_portion": -1.0},
        {**base_valid, "is_mortgage": True, "interest_portion": 600.0},
        {**base_valid, "frequency": "biweekly"},
        {**base_valid, "schedule_e_line": "line_99"},
        {**base_valid, "effective_start": "2026-08", "effective_end": "2026-03"},
    ]
    for bad in invalid_bodies:
        assert client.post("/api/rental/fixed-costs", json=bad).status_code == 422


# ---------------------------------------------------------------------------
# Criterion 7: Landlord KPIs (NOI, Cap Rate, Cash-on-Cash, normalized P&L,
# and no double-counting of annual actual bills against scheduled fixed costs)
# ---------------------------------------------------------------------------


def test_073_criterion_07_landlord_kpis_and_fixed_cost_normalization(
    client: Any,
    db_conn: Any,
) -> None:
    rental_id = _create_account(client, "Austin Rental", "real_estate")
    checking_id = _create_account(client, "Main Checking", "checking")

    _set_account_snapshot(client, rental_id, "2026-03", 400000.0)
    assert (
        client.post(
            "/api/rental/config",
            json={
                "account_id": rental_id,
                "cash_invested": 80000.0,
                "auto_link_transactions": True,
            },
        ).status_code
        == 200
    )

    for month in ("2026-01", "2026-02", "2026-03"):
        _insert_transaction(
            db_conn, checking_id, f"{month}-05", "Monthly Rent", 2500.0, "Rental Income"
        )
        _insert_transaction(
            db_conn,
            checking_id,
            f"{month}-10",
            "PM Monthly Fee",
            -250.0,
            "Property Management Fee",
        )
    _insert_transaction(
        db_conn, checking_id, "2026-02-18", "HVAC Capacitor", -300.0, "Repairs & Maintenance"
    )

    fixed_costs = [
        {
            "account_id": rental_id,
            "name": "Property Tax",
            "category": "Property Tax",
            "schedule_e_line": "taxes",
            "amount": 3600.0,
            "frequency": "annual",
            "is_mortgage": False,
        },
        {
            "account_id": rental_id,
            "name": "Property Insurance",
            "category": "Property Insurance",
            "schedule_e_line": "insurance",
            "amount": 1200.0,
            "frequency": "annual",
            "is_mortgage": False,
        },
        {
            "account_id": rental_id,
            "name": "HOA",
            "category": "HOA",
            "schedule_e_line": "other",
            "amount": 150.0,
            "frequency": "monthly",
            "is_mortgage": False,
        },
        {
            "account_id": rental_id,
            "name": "Mortgage P&I",
            "category": "Rental Mortgage",
            "schedule_e_line": "mortgage_interest",
            "amount": 1400.0,
            "frequency": "monthly",
            "is_mortgage": True,
            "interest_portion": 1050.0,
        },
    ]
    for fc in fixed_costs:
        assert client.post("/api/rental/fixed-costs", json=fc).status_code == 200

    r_sum = client.get(f"/api/rental/summary?account_id={rental_id}&year=2026")
    assert r_sum.status_code == 200, r_sum.text
    s = r_sum.json()

    assert s["ytd_income"] == pytest.approx(7500.0)
    assert s["actual_operating_expenses"] == pytest.approx(1050.0)
    assert s["actual_mortgage_payments"] == pytest.approx(0.0)
    assert s["ytd_expenses"] == pytest.approx(1050.0)
    assert s["annualized_gross_rent"] == pytest.approx(30000.0)
    assert s["annualized_operating_expenses"] == pytest.approx(10800.0)
    assert s["annualized_noi"] == pytest.approx(19200.0)
    assert s["annualized_mortgage"] == pytest.approx(16800.0)
    assert s["annualized_net_cash_flow"] == pytest.approx(2400.0)
    assert s["monthly_noi"] == pytest.approx(1600.0)
    assert s["monthly_net_cash_flow"] == pytest.approx(200.0)
    assert s["monthly_net_cash_flow_usd"] == pytest.approx(200.0)
    assert s["cap_rate_pct"] == pytest.approx(4.8)
    assert s["cash_on_cash_return_pct"] == pytest.approx(3.0)

    mc = s["monthly_cashflow"]
    assert [m["month"] for m in mc] == ["2026-01", "2026-02", "2026-03"]
    required_mc_keys = {
        "month",
        "income",
        "operating_expenses",
        "mortgage",
        "expenses",
        "noi",
        "net",
        "scheduled_operating",
        "scheduled_mortgage",
        "normalized_expenses",
        "normalized_net",
    }
    for m in mc:
        assert required_mc_keys.issubset(m.keys())

    # Actual -$3,600 Property Tax bill logged on 2026-03-15 -> no double-counting in annualized KPIs
    _insert_transaction(
        db_conn, checking_id, "2026-03-15", "Annual County Tax Bill", -3600.0, "Property Tax"
    )
    s_after_tax = client.get(f"/api/rental/summary?account_id={rental_id}&year=2026").json()
    assert s_after_tax["actual_operating_expenses"] == pytest.approx(4650.0)
    assert s_after_tax["annualized_operating_expenses"] == pytest.approx(10800.0)
    assert s_after_tax["annualized_noi"] == pytest.approx(19200.0)
    assert s_after_tax["cap_rate_pct"] == pytest.approx(4.8)

    # Clearing cash_invested to null -> cash_on_cash_return_pct is None
    assert (
        client.post(
            "/api/rental/config",
            json={
                "account_id": rental_id,
                "cash_invested": None,
                "auto_link_transactions": True,
            },
        ).status_code
        == 200
    )
    s_no_coc = client.get(f"/api/rental/summary?account_id={rental_id}&year=2026").json()
    assert s_no_coc["cash_on_cash_return_pct"] is None


# ---------------------------------------------------------------------------
# Criterion 8: Multi-currency EUR property compatibility + USD cross-account FX
# ---------------------------------------------------------------------------


def test_073_criterion_08_multi_currency_eur_property_and_usd_expense(
    client: Any,
    db_conn: Any,
) -> None:
    _set_fx_rate(client, "EUR", 1.10)
    eu_id = _create_account(client, "EU Rental Flat", "real_estate", currency="EUR")
    usd_checking_id = _create_account(client, "US Checking", "checking", currency="USD")

    _set_account_snapshot(client, eu_id, "2026-02", 300000.0)
    _insert_transaction(db_conn, eu_id, "2026-02-05", "Feb Tenant Rent", 2000.0, "Rental Income")
    _insert_transaction(
        db_conn, eu_id, "2026-02-10", "Syndic Charges", -500.0, "Rental Property Expenses"
    )

    r_sum = client.get(f"/api/rental/summary?account_id={eu_id}&year=2026")
    assert r_sum.status_code == 200, r_sum.text
    s = r_sum.json()
    assert s["currency"] == "EUR"
    assert s["fx_rate_to_usd"] == pytest.approx(1.1)
    assert s["ytd_income"] == pytest.approx(2000.0)
    assert s["ytd_income_usd"] == pytest.approx(2200.0)
    assert s["ytd_expenses"] == pytest.approx(500.0)
    assert s["ytd_expenses_usd"] == pytest.approx(550.0)
    assert s["ytd_net_profit"] == pytest.approx(1500.0)
    assert s["ytd_net_profit_usd"] == pytest.approx(1650.0)
    assert s["gross_rental_yield_pct"] == pytest.approx(8.0)
    assert s["net_rental_yield_pct"] == pytest.approx(6.0)
    assert s["cap_rate_pct"] == pytest.approx(6.0)

    # Add auto-linked USD checking expense -$110.00 ("Property Tax") -> €100.00
    _insert_transaction(
        db_conn, usd_checking_id, "2026-02-20", "Foreign Tax Wire", -110.0, "Property Tax"
    )
    s2 = client.get(f"/api/rental/summary?account_id={eu_id}&year=2026").json()
    assert s2["ytd_expenses"] == pytest.approx(600.0)
    assert s2["ytd_expenses_usd"] == pytest.approx(660.0)

    r_se = client.get(f"/api/rental/schedule-e?account_id={eu_id}&year=2026")
    assert r_se.status_code == 200, r_se.text
    se = r_se.json()
    taxes_line = next(ln for ln in se["lines"] if ln["key"] == "taxes")
    assert taxes_line["irs_line"] == "Line 16"
    assert taxes_line["actual"] == pytest.approx(100.0)
    assert taxes_line["actual_usd"] == pytest.approx(110.0)


# ---------------------------------------------------------------------------
# Criteria 9 & 10: IRS Schedule E summary, mortgage interest proration,
# scheduled fallback, Form 1098 warning, CSV export, and formula sanitization
# ---------------------------------------------------------------------------


def _seed_schedule_e_scenario(client: Any, db_conn: Any) -> tuple[int, int]:
    rental_id = _create_account(client, "Austin Rental", "real_estate")
    checking_id = _create_account(client, "Main Checking", "checking")
    credit_id = _create_account(client, "Landlord Card", "credit")

    assert (
        client.post(
            "/api/rental/config",
            json={
                "account_id": rental_id,
                "property_address": "123 Oak Ln, Austin, TX",
                "auto_link_transactions": True,
            },
        ).status_code
        == 200
    )

    # Direct expense on real_estate account
    _insert_transaction(db_conn, rental_id, "2026-03-04", "Lockbox Hardware", -120.0, "Supplies")
    # Auto-linked checking & credit expenses
    _insert_transaction(
        db_conn, checking_id, "2026-03-08", "County Property Tax", -300.0, "Property Tax"
    )
    _insert_transaction(
        db_conn, credit_id, "2026-03-09", "Zillow Listing Boost", 200.0, "Rental Advertising"
    )
    # Checking mortgage payment (full P&I -$1,400.00)
    _insert_transaction(
        db_conn, checking_id, "2026-03-01", "March Loan Payment", -1400.0, "Rental Mortgage"
    )
    # Reconciled checking deposit that MUST NOT double-count with PM statement
    deposit_id = _insert_transaction(
        db_conn, checking_id, "2026-03-10", "Oakwood Owner ACH", 2400.0, "Rental Income"
    )

    r_pm = client.post(
        "/api/rental/pm-statements",
        json={
            "account_id": rental_id,
            "month": "2026-03",
            "manager_name": "Oakwood PM",
            "owner_draw": 2400.0,
            "reconciled_transaction_id": deposit_id,
            "lines": [
                {
                    "line_type": "income",
                    "date": "2026-03-01",
                    "description": "March Rent",
                    "category": "Rental Income",
                    "amount": 2850.0,
                },
                {
                    "line_type": "expense",
                    "date": "2026-03-05",
                    "description": "Management Fee",
                    "category": "Property Management Fee",
                    "schedule_e_line": "management_fees",
                    "amount": 285.0,
                },
                {
                    "line_type": "expense",
                    "date": "2026-03-12",
                    "description": "Plumbing Repair",
                    "category": "Repairs & Maintenance",
                    "schedule_e_line": "repairs",
                    "amount": 165.0,
                },
            ],
        },
    )
    assert r_pm.status_code == 200, r_pm.text

    # Active mortgage fixed cost (amount=1400, interest_portion=1050)
    r_mort_fc = client.post(
        "/api/rental/fixed-costs",
        json={
            "account_id": rental_id,
            "name": "Rental Mortgage P&I",
            "category": "Rental Mortgage",
            "schedule_e_line": "mortgage_interest",
            "amount": 1400.0,
            "frequency": "monthly",
            "is_mortgage": True,
            "interest_portion": 1050.0,
        },
    )
    assert r_mort_fc.status_code == 200, r_mort_fc.text
    mort_fc_id = r_mort_fc.json()["id"]

    # Annual Property Insurance fixed cost ($1,200 with $0 actual paid yet)
    r_ins_fc = client.post(
        "/api/rental/fixed-costs",
        json={
            "account_id": rental_id,
            "name": "Landlord Insurance",
            "category": "Property Insurance",
            "schedule_e_line": "insurance",
            "amount": 1200.0,
            "frequency": "annual",
            "is_mortgage": False,
        },
    )
    assert r_ins_fc.status_code == 200, r_ins_fc.text
    return rental_id, mort_fc_id


def test_073_criterion_09_schedule_e_summary_fallback_and_mortgage_proration(
    client: Any,
    db_conn: Any,
) -> None:
    rental_id, mort_fc_id = _seed_schedule_e_scenario(client, db_conn)

    r_se = client.get(f"/api/rental/schedule-e?account_id={rental_id}&year=2026")
    assert r_se.status_code == 200, r_se.text
    se = r_se.json()

    assert se["rents_received"] == pytest.approx(2850.0)
    expected_keys = [
        "advertising",
        "auto_travel",
        "cleaning_maintenance",
        "commissions",
        "insurance",
        "legal_professional",
        "management_fees",
        "mortgage_interest",
        "repairs",
        "supplies",
        "taxes",
        "utilities",
        "other",
    ]
    expected_irs_lines = [
        "Line 5",
        "Line 6",
        "Line 7",
        "Line 8",
        "Line 9",
        "Line 10",
        "Line 11",
        "Line 12",
        "Line 14",
        "Line 15",
        "Line 16",
        "Line 17",
        "Line 19",
    ]
    assert [ln["key"] for ln in se["lines"]] == expected_keys
    assert [ln["irs_line"] for ln in se["lines"]] == expected_irs_lines

    by_key = {ln["key"]: ln for ln in se["lines"]}
    assert by_key["advertising"]["actual"] == pytest.approx(200.0)
    assert by_key["management_fees"]["actual"] == pytest.approx(285.0)
    assert by_key["mortgage_interest"]["actual"] == pytest.approx(1050.0)
    assert by_key["repairs"]["actual"] == pytest.approx(165.0)
    assert by_key["supplies"]["actual"] == pytest.approx(120.0)
    assert by_key["taxes"]["actual"] == pytest.approx(300.0)

    # Line 9 insurance: $0 actual paid, $1,200 scheduled, effective $0 by default
    assert by_key["insurance"]["actual"] == pytest.approx(0.0)
    assert by_key["insurance"]["scheduled_annual"] == pytest.approx(1200.0)
    assert by_key["insurance"]["effective"] == pytest.approx(0.0)

    expected_total = sum(ln["effective"] for ln in se["lines"])
    assert se["total_expenses"] == pytest.approx(expected_total)
    assert se["total_expenses"] == pytest.approx(2120.0)
    assert se["net_rental_income"] == pytest.approx(
        round(se["rents_received"] - se["total_expenses"], 2)
    )
    assert se["net_rental_income"] == pytest.approx(730.0)

    # include_scheduled_fallback=true -> $0 actual lines use scheduled_annual; >0 actual lines keep actual
    r_fb = client.get(
        f"/api/rental/schedule-e?account_id={rental_id}&year=2026&include_scheduled_fallback=true"
    )
    assert r_fb.status_code == 200
    fb = r_fb.json()
    fb_by_key = {ln["key"]: ln for ln in fb["lines"]}
    assert fb_by_key["insurance"]["effective"] == pytest.approx(1200.0)
    assert fb_by_key["mortgage_interest"]["effective"] == pytest.approx(1050.0)
    assert fb_by_key["taxes"]["effective"] == pytest.approx(300.0)
    assert fb["total_expenses"] == pytest.approx(3320.0)
    assert fb["net_rental_income"] == pytest.approx(-470.0)

    # Clearing interest_portion -> Line 12 reports full 1400.0 + Form 1098 / interest warning
    assert (
        client.patch(
            f"/api/rental/fixed-costs/{mort_fc_id}",
            json={"interest_portion": None},
        ).status_code
        == 200
    )
    se_no_split = client.get(f"/api/rental/schedule-e?account_id={rental_id}&year=2026").json()
    no_split_mort = next(ln for ln in se_no_split["lines"] if ln["key"] == "mortgage_interest")
    assert no_split_mort["actual"] == pytest.approx(1400.0)
    joined_warnings = " ".join(se_no_split["warnings"]).lower()
    assert "1098" in joined_warnings or "interest" in joined_warnings


def test_073_criterion_10_schedule_e_csv_export_and_formula_sanitization(
    client: Any,
    db_conn: Any,
) -> None:
    rental_id, _ = _seed_schedule_e_scenario(client, db_conn)
    se = client.get(f"/api/rental/schedule-e?account_id={rental_id}&year=2026").json()

    r_csv = client.get(f"/api/rental/schedule-e/export?account_id={rental_id}&year=2026")
    assert r_csv.status_code == 200, r_csv.text
    ctype = r_csv.headers.get("content-type", "").lower()
    assert "text/csv" in ctype and "utf-8" in ctype
    cdisp = r_csv.headers.get("content-disposition", "")
    assert "attachment" in cdisp
    assert re.search(r"schedule-e-.*-2026\.csv", cdisp)

    rows = [row for row in csv.reader(io.StringIO(r_csv.text)) if any(cell.strip() for cell in row)]
    header_idx = next(idx for idx, row in enumerate(rows) if row and row[0].strip() == "irs_line")
    header = [h.strip() for h in rows[header_idx]]
    assert header[:8] == [
        "irs_line",
        "category",
        "actual_amount",
        "scheduled_annual",
        "report_amount",
        "currency",
        "report_amount_usd",
        "item_count",
    ]

    data_rows = {
        row[0].strip(): dict(zip(header, row))
        for row in rows[header_idx + 1 :]
        if row and row[0].strip().startswith("Line ")
    }
    assert "Line 3" in data_rows
    assert float(data_rows["Line 3"]["report_amount"]) == pytest.approx(se["rents_received"])
    for ln in se["lines"]:
        assert ln["irs_line"] in data_rows
        assert float(data_rows[ln["irs_line"]]["report_amount"]) == pytest.approx(ln["effective"])
    assert "Line 20" in data_rows
    assert float(data_rows["Line 20"]["report_amount"]) == pytest.approx(se["total_expenses"])
    assert "Line 21" in data_rows
    assert float(data_rows["Line 21"]["report_amount"]) == pytest.approx(se["net_rental_income"])

    # Formula-prefix injection check (=, +, -, @ sanitized with leading ')
    evil_id = _create_account(client, "=SUM(1,2) Villa", "real_estate")
    assert (
        client.post(
            "/api/rental/config",
            json={
                "account_id": evil_id,
                "property_address": "+99 Exploit Ave",
                "notes": "@evil_macro",
            },
        ).status_code
        == 200
    )
    r_evil_csv = client.get(f"/api/rental/schedule-e/export?account_id={evil_id}&year=2026")
    assert r_evil_csv.status_code == 200
    evil_rows = list(csv.reader(io.StringIO(r_evil_csv.text)))
    all_cells = [cell for row in evil_rows for cell in row if cell]

    # No exported string cell may begin with raw =, +, or @
    for cell in all_cells:
        assert not cell.startswith(("=", "+", "@")), f"Unsanitized CSV cell: {cell!r}"
    # Formula-prefixed property name or notes cell is exported with leading single quote '
    assert any(cell.startswith("'") for cell in all_cells), (
        'Expected formula-prefixed property name/address/notes cell prefixed with "\'"'
    )

    dash_id = _create_account(client, "-cmd|calc Rental", "real_estate")
    r_dash_csv = client.get(f"/api/rental/schedule-e/export?account_id={dash_id}&year=2026")
    assert r_dash_csv.status_code == 200
    dash_cells = [
        cell
        for row in csv.reader(io.StringIO(r_dash_csv.text))
        for cell in row
        if "cmd|calc" in cell
    ]
    assert dash_cells and all(cell.startswith("'-") for cell in dash_cells)


# ---------------------------------------------------------------------------
# Criterion 11: Document, stylesheet, and script contract via GET /
# ---------------------------------------------------------------------------

_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


class _DomNode:
    def __init__(
        self,
        tag: str,
        attrs: dict[str, str],
        parent: _DomNode | None = None,
    ) -> None:
        self.tag = tag
        self.attrs = attrs
        self.id = attrs.get("id", "")
        self.classes = set(attrs.get("class", "").split())
        self.parent = parent
        self.children: list[_DomNode] = []
        self.text_parts: list[str] = []

    def text(self) -> str:
        parts = list(self.text_parts)
        for child in self.children:
            parts.append(child.text())
        return "".join(parts)

    def iter_descendants(self) -> list[_DomNode]:
        out: list[_DomNode] = []
        stack = list(reversed(self.children))
        while stack:
            node = stack.pop()
            out.append(node)
            stack.extend(reversed(node.children))
        return out

    def find_by_id(self, elem_id: str) -> _DomNode | None:
        if self.id == elem_id:
            return self
        for node in self.iter_descendants():
            if node.id == elem_id:
                return node
        return None


class _DomBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DomNode("document", {})
        self._stack: list[_DomNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v if v is not None else "") for k, v in attrs}
        node = _DomNode(tag.lower(), attr_map, parent=self._stack[-1])
        self._stack[-1].children.append(node)
        if tag.lower() not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v if v is not None else "") for k, v in attrs}
        node = _DomNode(tag.lower(), attr_map, parent=self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _VOID_TAGS:
            return
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == t:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        self._stack[-1].text_parts.append(data)


def _has_chart_scroll_wrapper(node: _DomNode, stop_at: _DomNode) -> bool:
    cur = node.parent
    while cur is not None and cur is not stop_at:
        if "chart-scroll-inner" in cur.classes:
            parent = cur.parent
            while parent is not None and parent is not stop_at:
                if "chart-scroll-wrap" in parent.classes:
                    return True
                parent = parent.parent
        cur = cur.parent
    return False


def test_073_criterion_11_document_stylesheet_and_script_contract(client: Any) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text

    parser = _DomBuilder()
    parser.feed(html)
    root = parser.root

    # 1. #tab-rental read-first structure
    tab_rental = root.find_by_id("tab-rental")
    assert tab_rental is not None, "#tab-rental missing from index.html"

    required_rental_ids = [
        "rental-account",
        "rental-year",
        "rental-manage-data-btn",
        "rental-income",
        "rental-opex",
        "rental-noi",
        "rental-net-cashflow",
        "rental-value",
        "rental-cap-rate",
        "rental-coc-return",
        "rental-gross-yield",
        "rental-net-yield",
        "rental-expense-chart",
        "rental-cashflow-chart",
        "rental-pm-summary-card",
        "rental-fixed-costs-summary-card",
        "rental-txn-tbody",
        "rental-schedule-e-card",
    ]
    for elem_id in required_rental_ids:
        assert tab_rental.find_by_id(elem_id) is not None, f"Expected #{elem_id} inside #tab-rental"

    manage_btn = tab_rental.find_by_id("rental-manage-data-btn")
    assert manage_btn is not None
    btn_text = " ".join((manage_btn.text() + " " + manage_btn.attrs.get("value", "")).split())
    assert "Manage Rental Data & Statements" in btn_text and "→" in btn_text

    scripts_text = "\n".join(n.text() for n in root.iter_descendants() if n.tag == "script")
    styles_text = "\n".join(n.text() for n in root.iter_descendants() if n.tag == "style")

    assert (
        "openRentalDataSettings" in manage_btn.attrs.get("onclick", "")
        or "rental-manage-data-btn" in scripts_text
    )

    # Spec 008 chart scroll wrappers preserved on both rental charts
    exp_chart = tab_rental.find_by_id("rental-expense-chart")
    cf_chart = tab_rental.find_by_id("rental-cashflow-chart")
    assert exp_chart is not None and _has_chart_scroll_wrapper(exp_chart, tab_rental)
    assert cf_chart is not None and _has_chart_scroll_wrapper(cf_chart, tab_rental)

    # Forbidden data-entry forms/cards inside #tab-rental
    forbidden_in_rental = [
        "rental-config-form",
        "rental-txn-form",
        "rental-pm-import-card",
        "rental-pm-editor",
        "rental-fixed-costs-card",
        "rental-fixed-cost-form",
    ]
    for bad_id in forbidden_in_rental:
        assert tab_rental.find_by_id(bad_id) is None, (
            f"Data-entry element #{bad_id} must NOT live inside #tab-rental"
        )

    # 2. #tab-backup (Data & Settings) rental data-entry cards & print isolation
    tab_backup = root.find_by_id("tab-backup")
    assert tab_backup is not None, "#tab-backup missing from index.html"

    data_nav = tab_backup.find_by_id("data-settings-nav")
    assert data_nav is not None, "#data-settings-nav missing from #tab-backup"
    rental_pills = [
        n for n in data_nav.iter_descendants() if "Rental" in " ".join(n.text().split())
    ]
    assert rental_pills, "Expected a 'Rental' quick-jump pill inside #data-settings-nav"

    # #rental-data-selector-card
    selector_card = tab_backup.find_by_id("rental-data-selector-card")
    assert selector_card is not None and "no-print" in selector_card.classes
    assert selector_card.find_by_id("rental-data-account") is not None

    # #rental-pm-import-card
    pm_card = tab_backup.find_by_id("rental-pm-import-card")
    assert pm_card is not None and "no-print" in pm_card.classes
    assert pm_card.find_by_id("rental-pm-editor") is not None
    pm_desc = pm_card.iter_descendants()
    assert any(
        n.tag == "input"
        and n.attrs.get("type", "").lower() == "file"
        and ".pdf" in n.attrs.get("accept", "").lower()
        and ".csv" in n.attrs.get("accept", "").lower()
        for n in pm_desc
    ), "Expected file input accepting .pdf and .csv in #rental-pm-import-card"
    pm_text = (
        " ".join(pm_card.text().split()) + " " + " ".join(n.attrs.get("value", "") for n in pm_desc)
    ).lower()
    assert "parse pm statement" in pm_text
    assert "manual pm entry" in pm_text
    assert any(n.tag == "select" for n in pm_desc), (
        "Expected Checking deposit reconciliation <select> inside #rental-pm-import-card"
    )
    assert any(n.tag == "table" for n in pm_desc), (
        "Expected saved statements table inside #rental-pm-import-card"
    )

    # #rental-config-card
    cfg_card = tab_backup.find_by_id("rental-config-card")
    assert cfg_card is not None and "no-print" in cfg_card.classes
    assert cfg_card.find_by_id("rental-config-form") is not None

    # #rental-fixed-costs-card
    fc_card = tab_backup.find_by_id("rental-fixed-costs-card")
    assert fc_card is not None and "no-print" in fc_card.classes
    assert fc_card.find_by_id("rental-fixed-cost-form") is not None
    assert any(n.tag == "table" for n in fc_card.iter_descendants())

    # #rental-direct-entry-card
    de_card = tab_backup.find_by_id("rental-direct-entry-card")
    assert de_card is not None and "no-print" in de_card.classes
    assert de_card.find_by_id("rental-txn-form") is not None
    datalists = [n for n in de_card.iter_descendants() if n.tag == "datalist"]
    assert datalists, "Expected recognized rental category <datalist> in #rental-direct-entry-card"

    # #plan-report-card must NOT carry no-print or have any no-print ancestor inside #tab-backup
    plan_card = tab_backup.find_by_id("plan-report-card")
    assert plan_card is not None, "#plan-report-card missing from #tab-backup"
    assert "no-print" not in plan_card.classes
    anc = plan_card.parent
    while anc is not None and anc is not tab_backup:
        assert "no-print" not in anc.classes, (
            "#plan-report-card must not sit inside a .no-print ancestor"
        )
        anc = anc.parent

    # 3. Inline <script> contract
    assert re.search(
        r"(function\s+openRentalDataSettings|openRentalDataSettings\s*=)",
        scripts_text,
    )
    assert "openDataSettingsSection" in scripts_text
    assert "rental-account" in scripts_text and "rental-data-account" in scripts_text
    assert "formatWholeMoney" in scripts_text
    assert "formatExactMoney" in scripts_text
    assert "monthly_net_cash_flow_usd" in scripts_text
    assert "loadAccountsSidebar" in scripts_text
    assert not re.search(r"""['"`]\$-""", scripts_text), (
        "Negative currency values must place '-' before '$', never '$-...'"
    )

    # 4. Inline <style> @media print contract
    assert "@media print" in styles_text
    assert "printing-schedule-e" in styles_text
    assert "#rental-schedule-e-card" in styles_text
    assert ".no-print" in styles_text
    assert "#accounts-sidebar" in styles_text
    assert "#plan-report-card" in styles_text
