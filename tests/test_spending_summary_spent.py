"""GET /api/spending/summary reports what was spent in each category.

Bank accounts store money going out as a negative amount and credit cards
store a charge as a positive one, so a category bought both ways must add up,
not cancel. The Budget tab's Actual column shows this figure."""


def _account(client, name, type_):
    resp = client.post("/api/accounts", json={"name": name, "type": type_})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _txn(client, account_id, day, description, amount, category):
    resp = client.post(
        "/api/transactions",
        json={
            "account_id": account_id,
            "date": day,
            "description": description,
            "amount": amount,
            "category": category,
        },
    )
    assert resp.status_code == 200, resp.text


def test_spent_adds_bank_and_card_spending_and_subtracts_refunds(client):
    checking = _account(client, "Checking", "checking")
    card = _account(client, "Card", "credit")
    # Entertainment: bought on both, with a card refund.
    _txn(client, checking, "2026-10-05", "MOVIE TICKETS", -100, "Entertainment")
    _txn(client, card, "2026-10-06", "CONCERT", 300, "Entertainment")
    _txn(client, card, "2026-10-09", "CONCERT REFUND", -40, "Entertainment")
    # One side only.
    _txn(client, checking, "2026-10-07", "FRESH MARKET", -250.5, "Groceries")
    _txn(client, card, "2026-10-08", "CORNER BISTRO", 75, "Dining")
    # Paying the card moves money; nothing is spent.
    _txn(client, checking, "2026-10-20", "CARD PAYMENT", -500, "Transfer")
    _txn(client, card, "2026-10-20", "PAYMENT THANK YOU", -500, "Transfer")
    # Another month stays out.
    _txn(client, card, "2026-11-02", "CONCERT", 999, "Entertainment")

    summary = client.get("/api/spending/summary", params={"month": "2026-10"}).json()

    spent = {row["category"]: row["spent"] for row in summary["by_category"]}
    assert spent == {
        "Entertainment": 360.0,
        "Groceries": 250.5,
        "Dining": 75.0,
        "Transfer": 0.0,
    }
