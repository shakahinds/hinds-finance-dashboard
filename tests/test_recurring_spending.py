"""Adversarial edge-case and UI contract tests for Spec 027 recurring spending."""

from __future__ import annotations

import re
from pathlib import Path

from backend.main import format_merchant_name, normalize_merchant_key


def _create_account(client, name: str, acct_type: str) -> int:
    resp = client.post("/api/accounts", json={"name": name, "type": acct_type})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def _create_tx(
    client,
    account_id: int,
    tx_date: str,
    description: str,
    amount: float,
    category: str = "Subscriptions",
) -> int:
    resp = client.post(
        "/api/transactions",
        json={
            "account_id": account_id,
            "date": tx_date,
            "description": description,
            "amount": amount,
            "category": category,
        },
    )
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def test_malformed_dates_and_blank_descriptions_are_skipped(client, db_conn):
    """Invalid ISO dates and blank descriptions must be skipped without failing."""
    card = _create_account(client, "Card", "credit")
    for tx_date in ("2026-01-10", "2026-02-10", "2026-03-10"):
        _create_tx(client, card, tx_date, "STREAMFLIX", 15.99)

    # Insert malformed date and whitespace-only description directly to test defensive skips.
    db_conn.execute(
        "INSERT INTO transactions (account_id, date, description, amount, category)"
        " VALUES (?, ?, ?, ?, ?)",
        (card, "not-a-date", "BROKEN DATE MERCH", 19.99, "Subscriptions"),
    )
    db_conn.execute(
        "INSERT INTO transactions (account_id, date, description, amount, category)"
        " VALUES (?, ?, ?, ?, ?)",
        (card, "2026-03-15", "   ", 19.99, "Subscriptions"),
    )
    db_conn.commit()

    resp = client.get("/api/spending/recurring")
    assert resp.status_code == 200
    body = resp.json()
    assert body["as_of_date"] == "2026-03-10"
    assert [s["merchant_key"] for s in body["series"]] == ["streamflix"]


def test_dismissed_merchants_still_returned_when_no_spending_exists(client):
    """When as_of_date is None, dismissed rows still return with null enrichment fields."""
    r_dis = client.post(
        "/api/spending/recurring/dismiss",
        json={"merchant_key": "SPOTIFY USA *4A91B2 CARD 4821"},
    )
    assert r_dis.status_code == 200
    assert r_dis.json()["merchant_key"] == "spotify usa"
    assert r_dis.json()["merchant_name"] == "Spotify Usa"

    resp = client.get("/api/spending/recurring")
    assert resp.status_code == 200
    body = resp.json()
    assert body["as_of_date"] is None
    assert body["active_count"] == 0
    assert body["dismissed_count"] == 1
    assert body["series"] == []
    assert len(body["dismissed"]) == 1
    assert body["dismissed"][0]["merchant_key"] == "spotify usa"
    assert body["dismissed"][0]["cadence"] is None
    assert body["dismissed"][0]["latest_amount"] is None
    assert body["dismissed"][0]["annualized_cost"] is None
    assert body["dismissed"][0]["last_charge_date"] is None


def test_delete_dismiss_requires_merchant_key_query_param(client):
    resp = client.delete("/api/spending/recurring/dismiss")
    assert resp.status_code == 422


def test_recategorizing_transaction_to_transfer_removes_recurring_series(client):
    """PATCH /api/transactions/{id} to Transfer immediately excludes that charge from recurring."""
    checking = _create_account(client, "Checking", "checking")
    tx_ids = [
        _create_tx(client, checking, d, "PRIVATE COACH", -80.0, "Shopping")
        for d in ("2026-01-10", "2026-02-10", "2026-03-10")
    ]
    assert client.get("/api/spending/recurring").json()["active_count"] == 1

    # Reclassify two of the three charges to Transfer -> only 1 counted charge left -> no series.
    for tid in tx_ids[:2]:
        patch = client.patch(f"/api/transactions/{tid}", json={"category": "Transfer"})
        assert patch.status_code == 200

    body = client.get("/api/spending/recurring").json()
    assert body["active_count"] == 0
    assert body["series"] == []


def test_normalization_and_display_name_punctuation_safety():
    assert normalize_merchant_key("SQ *BLUE BOTTLE COFFEE") == "sq *blue bottle coffee"
    assert normalize_merchant_key("MICROSOFT 365") == "microsoft 365"
    assert normalize_merchant_key("1PASSWORD") == "1password"
    assert normalize_merchant_key("TRADER JOE'S #104 ON 02/15") == "trader joe's"
    assert format_merchant_name("trader joe's") == "Trader Joe's"
    assert format_merchant_name("netflix.com") == "Netflix.com"


def test_frontend_recurring_card_placement_and_xss_safe_handlers():
    html = Path(__file__).resolve().parent.parent / "frontend" / "index.html"
    text = html.read_text(encoding="utf-8")

    # Card placed directly after #cashflow-card and before By Account inside #tab-spending.
    cashflow_pos = text.index('id="cashflow-card"')
    recurring_pos = text.index('id="recurring-card"')
    by_acct_pos = text.index("<h2>📊 By Account</h2>")
    assert cashflow_pos < recurring_pos < by_acct_pos

    # No inline onclick string interpolation with merchant keys/names.
    assert not re.search(r"onclick=[\"'][^\"']*merchant", text, re.I)
    assert "dataset.merchantKey" in text
    assert "encodeURIComponent(merchantKey)" in text
    assert "escapeHtml(s.merchant_name)" in text
    assert "escapeHtml(item.merchant_name)" in text
