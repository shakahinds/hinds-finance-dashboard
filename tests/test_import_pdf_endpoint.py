"""Integration test for /api/import/pdf year assignment.

The unit tests in test_pdf_statement_year.py cover the helpers in isolation;
this exercises the actual endpoint end-to-end: a real (fpdf2-generated) PDF
whose header declares a Dec 2024 -> Jan 2025 statement period, uploaded via
the FastAPI TestClient, must produce transactions dated in 2024/2025 — never
the real-world current year the old code stamped on everything.
"""

from datetime import datetime

from fpdf import FPDF


def _build_statement_pdf(lines: list[str]) -> bytes:
    """Render one text line per row into a minimal single-page PDF."""
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    for line in lines:
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


def test_import_pdf_uses_statement_period_years(client, db_conn):
    # Guard: the whole point is that the statement's years differ from "now".
    assert datetime.now().year not in (2024, 2025)

    resp = client.post(
        "/api/accounts",
        json={"name": "PDF Test Card", "type": "credit"},
    )
    assert resp.status_code == 200, resp.text
    account_id = resp.json()["id"]

    pdf_bytes = _build_statement_pdf(
        [
            "Example Bank Credit Card Statement",
            "Statement Period: Dec 5, 2024 through Jan 4, 2025",
            "Account ending in 3333",
            "12/10 HOLIDAY MARKET -$45.00",
            "01/03 NEW YEAR CAFE -$12.00",
        ]
    )

    resp = client.post(
        f"/api/import/pdf?account_id={account_id}",
        files={"file": ("statement.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["rows_imported"] == 2, result

    rows = db_conn.execute(
        "SELECT date, description, amount FROM transactions"
        " WHERE account_id = ? ORDER BY date",
        (account_id,),
    ).fetchall()
    assert len(rows) == 2

    by_desc = {r["description"]: r for r in rows}
    # December line -> statement START year, January line -> END year.
    assert by_desc["HOLIDAY MARKET"]["date"] == "2024-12-10"
    assert by_desc["NEW YEAR CAFE"]["date"] == "2025-01-03"
    assert by_desc["HOLIDAY MARKET"]["amount"] == -45.00
    assert by_desc["NEW YEAR CAFE"]["amount"] == -12.00
