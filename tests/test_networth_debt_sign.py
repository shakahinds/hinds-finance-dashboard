"""A debt lowers net worth by the amount owed, whichever sign its balance was
saved with. Statements show a card or loan balance either way, and
POST /api/networth accepts both."""

import pytest


def _account(client, name, type_):
    resp = client.post("/api/accounts", json={"name": name, "type": type_})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _balance(client, account_id, month, balance):
    resp = client.post(
        "/api/networth", json={"month": month, "account_id": account_id, "balance": balance}
    )
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("debt_sign", [1, -1], ids=["owed-as-positive", "owed-as-negative"])
def test_debts_lower_net_worth_whichever_sign_they_were_saved_with(client, debt_sign):
    checking = _account(client, "Checking", "checking")
    loan = _account(client, "Car Loan", "loan")
    card = _account(client, "Card", "credit")
    _balance(client, checking, "2026-01", 9000)
    _balance(client, loan, "2026-01", debt_sign * 3200)
    _balance(client, checking, "2026-02", 10000)
    _balance(client, loan, "2026-02", debt_sign * 3000)
    _balance(client, card, "2026-02", debt_sign * 450)

    data = client.get("/api/networth").json()

    assert data["totals"] == {"assets": 10000.0, "liabilities": 3450.0, "net_worth": 6550.0}
    assert data["net_worth_by_month"] == [
        {"month": "2026-01", "net_worth": 5800.0},
        {"month": "2026-02", "net_worth": 6550.0},
    ]
    by_type = {row["type"]: row["total"] for row in data["by_type"]}
    assert by_type == {"checking": 10000.0, "liabilities": -3450.0}
