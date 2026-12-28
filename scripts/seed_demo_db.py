"""Create a demo database with a fake household, for agents and previews.

Never touches real data: it refuses to write over an existing file, so running
it in the main checkout (which has the live data/finance.db) does nothing.
A git worktree or cloud checkout has no database, so this creates one there.

    .venv/bin/python scripts/seed_demo_db.py            # this checkout's data/finance.db
    .venv/bin/python scripts/seed_demo_db.py --db /tmp/demo.db

Log in as username "shaka", password "demo". Everything goes through the app's
own API, so the demo data passes the same validation as real entries.
"""

import argparse
import os
import random
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import backend.database as database  # noqa: E402

DEMO_PIN = "demo"


def _months_back(count: int) -> list[str]:
    """'YYYY-MM' for the `count` complete months before this one, oldest first."""
    today = date.today()
    start = today.year * 12 + today.month - 1 - count
    return [f"{(start + i) // 12:04d}-{(start + i) % 12 + 1:02d}" for i in range(count)]


def seed(client) -> None:
    rng = random.Random(42)

    def post(path: str, body: dict) -> dict:
        resp = client.post(path, json=body)
        if resp.status_code != 200:
            raise SystemExit(f"{path} failed: {resp.status_code} {resp.text}")
        return resp.json()

    def account(name, type_, owner=None, tax=None):
        body = {"name": name, "type": type_, "owner": owner, "tax_treatment": tax}
        return post("/api/accounts", body)["id"]

    checking = account("Demo Checking", "checking", "Alex", "n/a")
    card = account("Demo Credit Card", "credit", "Alex", "n/a")
    alex_401k = account("Alex 401(k)", "retirement", "Alex", "pretax")
    sam_roth = account("Sam Roth IRA", "retirement", "Sam", "roth")
    brokerage = account("Joint Brokerage", "investment", "Alex", "taxable")
    home = account("Home", "real_estate", "Alex", "n/a")
    mortgage = account("Mortgage", "loan", "Alex", "n/a")

    def txn(acct, month, day, description, amount, category):
        post(
            "/api/transactions",
            {
                "account_id": acct,
                "date": f"{month}-{day:02d}",
                "description": description,
                "amount": round(amount, 2),
                "category": category,
            },
        )

    months = _months_back(12)
    for month in months:
        # Checking records money in as positive, spending as negative.
        txn(checking, month, 1, "ACME CORP PAYROLL", 6200, "Income")
        txn(checking, month, 15, "ACME CORP PAYROLL", 6200, "Income")
        txn(checking, month, 3, "DEMO MORTGAGE CO", -2400, "Rent/Mortgage")
        txn(checking, month, 8, "CITY POWER & WATER", -rng.uniform(180, 320), "Utilities")
        txn(checking, month, 20, "DEMO CREDIT CARD PAYMENT", -2500, "Transfer")
        # Credit cards record charges as positive.
        for day in (4, 11, 18, 25):
            txn(card, month, day, "FRESH MARKET", rng.uniform(120, 220), "Groceries")
        txn(card, month, 9, "CORNER BISTRO", rng.uniform(60, 160), "Dining")
        txn(card, month, 12, "STREAMFLIX", 15.99, "Subscriptions")
        txn(card, month, 22, "GAS N GO", rng.uniform(50, 90), "Transportation")
        txn(card, month, 20, "PAYMENT THANK YOU", -2500, "Transfer")

    category_ids = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    for name, amount in [
        ("Groceries", 600),
        ("Dining", 200),
        ("Utilities", 300),
        ("Transportation", 150),
        ("Rent/Mortgage", 2400),
    ]:
        post(
            "/api/budgets",
            {"category_id": category_ids[name], "month": months[-1], "amount": amount},
        )

    # Debts are saved as the amount owed.
    balances = {
        checking: 18000,
        card: 1800,
        alex_401k: 640000,
        sam_roth: 210000,
        brokerage: 380000,
        home: 850000,
        mortgage: 310000,
    }
    # Balances start one month before the transactions, so the demo has a
    # 12-month change in net worth.
    for i, month in enumerate(_months_back(13), start=-1):
        for acct, balance in balances.items():
            growth = 1 + 0.005 * i if acct in (alex_401k, sam_roth, brokerage) else 1
            post(
                "/api/networth",
                {"month": month, "account_id": acct, "balance": round(balance * growth, 2)},
            )

    this_year = date.today().year
    # No endpoint creates equity grants, so write them straight into the
    # database the app is using, which is the one this script is creating.
    rsu_plan = account("Alex RSU Plan", "investment", "Alex", "taxable")
    with database.get_db() as conn:
        conn.executemany(
            """INSERT INTO equity_grants (account_id, award_year, grant_price, vested_quantity,
                   unvested_quantity, current_value, next_vest_date, as_of_date)
               VALUES (?, ?, 180, 0, ?, ?, ?, ?)""",
            [
                (rsu_plan, this_year - 1, 150, 30000, f"{this_year + 1}-03-15", str(date.today())),
                (rsu_plan, this_year, 200, 40000, f"{this_year + 2}-03-15", str(date.today())),
            ],
        )
    post(
        "/api/retirement",
        {
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "retirement_spending_monthly": 9000,
            "return_volatility_pct": 14,
            "people": [
                {
                    "name": "Alex",
                    "birth_year": this_year - 50,
                    "retirement_age": 58,
                    "contrib_pretax_monthly": 2000,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 3200,
                    "pre_medicare_health_monthly": 900,
                },
                {
                    "name": "Sam",
                    "birth_year": this_year - 47,
                    "retirement_age": 56,
                    "contrib_roth_monthly": 600,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 2100,
                    "pre_medicare_health_monthly": 900,
                },
            ],
        },
    )

    today_str = str(date.today())
    demo_holdings = [
        # Alex 401(k) ($675,200)
        {"account_id": alex_401k, "symbol": "VTI", "value": 405200.0, "as_of_date": today_str},
        {"account_id": alex_401k, "symbol": "VXUS", "value": 135000.0, "as_of_date": today_str},
        {"account_id": alex_401k, "symbol": "BND", "value": 135000.0, "as_of_date": today_str},
        # Sam Roth IRA ($221,550)
        {"account_id": sam_roth, "symbol": "VOO", "value": 141550.0, "as_of_date": today_str},
        {"account_id": sam_roth, "symbol": "QQQ", "value": 50000.0, "as_of_date": today_str},
        {"account_id": sam_roth, "symbol": "VNQ", "value": 30000.0, "as_of_date": today_str},
        # Joint Brokerage ($400,900)
        {"account_id": brokerage, "symbol": "SCHD", "value": 150900.0, "as_of_date": today_str},
        {
            "account_id": brokerage,
            "symbol": "ACME",
            "description": "Acme Corp Common Stock",
            "value": 160000.0,
            "asset_class": "single_stock",
            "expense_ratio": 0.0,
            "as_of_date": today_str,
        },
        {"account_id": brokerage, "symbol": "VMFXX", "value": 60000.0, "as_of_date": today_str},
        {"account_id": brokerage, "symbol": "BND", "value": 30000.0, "as_of_date": today_str},
    ]
    for h in demo_holdings:
        post("/api/holdings", h)

    r_targets = client.put(
        "/api/portfolio/targets",
        json={
            "targets": {
                "us_stocks": 55,
                "intl_stocks": 15,
                "bonds": 15,
                "cash": 5,
                "real_estate": 5,
                "single_stock": 5,
            }
        },
    )
    if r_targets.status_code not in (200, 201):
        raise SystemExit(
            f"PUT /api/portfolio/targets failed ({r_targets.status_code}): {r_targets.text}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", default=database.DB_PATH, help="database file to create")
    args = parser.parse_args()

    db_path = os.path.abspath(args.db)
    if os.path.exists(db_path):
        raise SystemExit(f"Refusing to overwrite existing database: {db_path}")

    database.DB_DIR = os.path.dirname(db_path)
    database.DB_PATH = db_path
    os.environ["FINANCE_PIN_SHAKA"] = DEMO_PIN
    os.environ.pop("FINANCE_PIN_CANDY", None)
    database.init_db()

    from fastapi.testclient import TestClient

    from backend.main import app

    with TestClient(app) as client:
        login = client.post("/api/auth/login", json={"username": "shaka", "password": DEMO_PIN})
        if login.status_code != 200:
            raise SystemExit(f"demo login failed: {login.text}")
        seed(client)
    print(f"Demo database created at {db_path} (login: shaka / {DEMO_PIN})")


if __name__ == "__main__":
    main()
