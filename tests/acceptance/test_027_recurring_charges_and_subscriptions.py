"""Acceptance tests for Spec 027: Recurring charges and subscriptions.

Covers API acceptance criteria 1–7 and explicit contract boundaries from
specs/027-recurring-charges-and-subscripti.md strictly through the HTTP client fixture.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

RECURRING_SUMMARY_KEYS = {
    "as_of_date",
    "total_monthly_equivalent",
    "total_yearly_cost",
    "active_count",
    "fixed_count",
    "variable_count",
    "new_count",
    "price_change_count",
    "dismissed_count",
    "series",
    "dismissed",
}

RECURRING_SERIES_KEYS = {
    "merchant_key",
    "merchant_name",
    "cadence",
    "amount_type",
    "latest_amount",
    "monthly_equivalent",
    "annualized_cost",
    "first_charge_date",
    "last_charge_date",
    "occurrence_count",
    "category",
    "account_name",
    "is_new",
    "price_change",
}

PRICE_CHANGE_KEYS = {
    "prior_amount",
    "current_amount",
    "delta_amount",
    "delta_pct",
    "annual_impact",
}

DISMISSED_ITEM_KEYS = {
    "merchant_key",
    "merchant_name",
    "dismissed_at",
    "cadence",
    "latest_amount",
    "annualized_cost",
    "last_charge_date",
}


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
    category: str | None = None,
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
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def _get_recurring(client) -> dict:
    resp = client.get("/api/spending/recurring")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body.keys()) == RECURRING_SUMMARY_KEYS
    for item in body["series"]:
        assert set(item.keys()) == RECURRING_SERIES_KEYS
        if item["price_change"] is not None:
            assert set(item["price_change"].keys()) == PRICE_CHANGE_KEYS
    for item in body["dismissed"]:
        assert set(item.keys()) == DISMISSED_ITEM_KEYS
    return body


def _by_key(data: dict) -> dict[str, dict]:
    keys = [s["merchant_key"] for s in data["series"]]
    assert len(keys) == len(set(keys)), f"Duplicate merchant_key in series: {keys}"
    return {s["merchant_key"]: s for s in data["series"]}


def test_027_criterion_1_unauthenticated_requests_return_401(client):
    """Criterion 1 (auth): signed-out GET/POST/DELETE recurring endpoints return 401."""
    client.cookies.clear()

    r_get = client.get("/api/spending/recurring")
    r_post = client.post(
        "/api/spending/recurring/dismiss",
        json={"merchant_key": "streamflix"},
    )
    r_delete = client.delete(
        "/api/spending/recurring/dismiss",
        params={"merchant_key": "streamflix"},
    )

    assert r_get.status_code == 401
    assert r_post.status_code == 401
    assert r_delete.status_code == 401


def test_027_criterion_1_empty_database_returns_zeroed_summary(client):
    """Criterion 1 (empty DB): signed-in client on empty DB gets zeroed RecurringSpendingOut."""
    data = _get_recurring(client)
    assert data == {
        "as_of_date": None,
        "total_monthly_equivalent": 0.0,
        "total_yearly_cost": 0.0,
        "active_count": 0,
        "fixed_count": 0,
        "variable_count": 0,
        "new_count": 0,
        "price_change_count": 0,
        "dismissed_count": 0,
        "series": [],
        "dismissed": [],
    }


def test_027_criterion_2_counted_spending_filtering_and_refund_handling(client):
    """Criterion 2: only counted spending charges (spent > 0) participate; refunds are ignored."""
    checking = _create_account(client, "Checking", "checking")
    card = _create_account(client, "Card", "credit")
    savings = _create_account(client, "Savings", "savings")
    brokerage = _create_account(client, "Brokerage", "investment")

    for ym in ("2026-01", "2026-02", "2026-03", "2026-04"):
        _create_tx(client, checking, f"{ym}-10", "GYM MEMBERSHIP", -45.00, "Subscriptions")
        _create_tx(client, card, f"{ym}-12", "CLOUD STORAGE", 9.99, "Subscriptions")
        _create_tx(client, checking, f"{ym}-14", "ZELLE PAYMENT TO CLEANER", -120.00, "Transfer")
        _create_tx(client, checking, f"{ym}-01", "ACME PAYROLL", 5000.00, "Income")
        _create_tx(client, checking, f"{ym}-05", "TRANSFER TO SAVINGS", -500.00, "Transfer")
        _create_tx(client, checking, f"{ym}-20", "PAYMENT TO METRO CARD", -800.00, "Uncategorized")
        _create_tx(client, card, f"{ym}-20", "PAYMENT THANK YOU", -800.00, "Transfer")
        _create_tx(client, savings, f"{ym}-08", "SAVINGS FEE", -10.00, "Fees/Interest")
        _create_tx(client, brokerage, f"{ym}-09", "ADVISORY FEE", -25.00, "Fees/Interest")
        _create_tx(client, checking, f"{ym}-16", "MYSTERY DEPOSIT", 100.00, "Uncategorized")
        _create_tx(client, card, f"{ym}-18", "ZERO VOID", 0.00, "Shopping")

    # Credit card refund in March must be ignored rather than breaking monthly cadence.
    _create_tx(client, card, "2026-03-15", "CLOUD STORAGE", -9.99, "Subscriptions")

    data = _get_recurring(client)
    assert data["as_of_date"] == "2026-04-14"
    assert data["active_count"] == 3
    assert data["total_yearly_cost"] == 2099.88
    assert data["total_monthly_equivalent"] == 174.99
    assert [s["merchant_key"] for s in data["series"]] == [
        "zelle payment to cleaner",
        "gym membership",
        "cloud storage",
    ]

    by_key = _by_key(data)

    cleaner = by_key["zelle payment to cleaner"]
    assert cleaner["merchant_name"] == "Zelle Payment To Cleaner"
    assert cleaner["cadence"] == "monthly"
    assert cleaner["amount_type"] == "fixed"
    assert cleaner["latest_amount"] == 120.0
    assert cleaner["monthly_equivalent"] == 120.0
    assert cleaner["annualized_cost"] == 1440.0
    assert cleaner["first_charge_date"] == "2026-01-14"
    assert cleaner["last_charge_date"] == "2026-04-14"
    assert cleaner["occurrence_count"] == 4
    assert cleaner["category"] == "Transfer"
    assert cleaner["account_name"] == "Checking"
    assert cleaner["price_change"] is None

    gym = by_key["gym membership"]
    assert gym["merchant_name"] == "Gym Membership"
    assert gym["cadence"] == "monthly"
    assert gym["amount_type"] == "fixed"
    assert gym["latest_amount"] == 45.0
    assert gym["monthly_equivalent"] == 45.0
    assert gym["annualized_cost"] == 540.0
    assert gym["first_charge_date"] == "2026-01-10"
    assert gym["last_charge_date"] == "2026-04-10"
    assert gym["occurrence_count"] == 4
    assert gym["category"] == "Subscriptions"
    assert gym["account_name"] == "Checking"
    assert gym["price_change"] is None

    cloud = by_key["cloud storage"]
    assert cloud["merchant_name"] == "Cloud Storage"
    assert cloud["cadence"] == "monthly"
    assert cloud["amount_type"] == "fixed"
    assert cloud["latest_amount"] == 9.99
    assert cloud["monthly_equivalent"] == 9.99
    assert cloud["annualized_cost"] == 119.88
    assert cloud["first_charge_date"] == "2026-01-12"
    assert cloud["last_charge_date"] == "2026-04-12"
    assert cloud["occurrence_count"] == 4
    assert cloud["category"] == "Subscriptions"
    assert cloud["account_name"] == "Card"
    assert cloud["price_change"] is None


def test_027_criterion_3_merchant_normalization_and_display_names(client):
    """Criterion 3: noisy statement descriptors merge cleanly while preserving brand digits."""
    card = _create_account(client, "Card", "credit")

    rows = [
        ("2026-01-15", "NETFLIX.COM #884210 01/15", 15.99),
        ("2026-02-15", "Netflix.com #119900 02/15", 15.99),
        ("2026-03-15", "NETFLIX.COM #550012 03/15", 15.99),
        ("2026-04-15", "netflix.com #778899 04/15", 15.99),
        ("2026-01-16", "SPOTIFY USA *4A91B2 CARD 4821", 11.99),
        ("2026-02-16", "SPOTIFY USA *8C32F1 XXXX4821", 11.99),
        ("2026-03-16", "SPOTIFY USA *9D10E4 **4821", 11.99),
        ("2026-04-16", "SPOTIFY USA *2F77A1 X4821", 11.99),
        ("2026-01-20", "T-MOBILE BILL STORE 0412 2026-01-20", 85.00),
        ("2026-02-20", "T-MOBILE BILL REF 991204 2026-02-20", 85.00),
        ("2026-03-20", "T-MOBILE BILL INV 332100 2026-03-20", 85.00),
        ("2026-04-20", "T-MOBILE BILL - 00841299 2026-04-20", 85.00),
        ("2026-02-10", "MICROSOFT 365", 9.99),
        ("2026-03-10", "MICROSOFT 365", 9.99),
        ("2026-04-10", "MICROSOFT 365", 9.99),
        ("2026-02-11", "1PASSWORD", 4.99),
        ("2026-03-11", "1PASSWORD", 4.99),
        ("2026-04-11", "1PASSWORD", 4.99),
    ]
    for tx_date, desc, amount in rows:
        _create_tx(client, card, tx_date, desc, amount, "Subscriptions")

    data = _get_recurring(client)
    assert data["active_count"] == 5
    summary = [
        (
            s["merchant_key"],
            s["merchant_name"],
            s["occurrence_count"],
            s["annualized_cost"],
        )
        for s in data["series"]
    ]
    assert summary == [
        ("t-mobile bill", "T-mobile Bill", 4, 1020.0),
        ("netflix.com", "Netflix.com", 4, 191.88),
        ("spotify usa", "Spotify Usa", 4, 143.88),
        ("microsoft 365", "Microsoft 365", 3, 119.88),
        ("1password", "1password", 3, 59.88),
    ]


def test_027_criterion_3b_merchant_normalization_edge_cases(client):
    """Normalization contract: *brand tokens, apostrophes, month prefixes, ending-in, raw fallback."""
    card = _create_account(client, "Card", "credit")

    rows = [
        ("2026-01-12", "MAYTAG CARE 01/12/2026", 30.00),
        ("2026-02-12", "MAYTAG CARE Feb 12, 2026", 30.00),
        ("2026-03-12", "MAYTAG CARE Mar 12, 2026", 30.00),
        ("2026-01-14", "METRO WATER ENDING IN 9876", 25.00),
        ("2026-02-14", "METRO WATER ACCT #9876", 25.00),
        ("2026-03-14", "METRO WATER ACCOUNT NO. 9876", 25.00),
        ("2026-01-15", "TRADER JOE'S #104 ON 01/15", 20.00),
        ("2026-02-15", "TRADER JOE'S STORE #104 02/15", 20.00),
        ("2026-03-15", "TRADER JOE'S #104 ON 03/15", 20.00),
        ("2026-01-16", "SQ *BLUE BOTTLE COFFEE", 18.00),
        ("2026-02-16", "SQ *BLUE BOTTLE COFFEE", 18.00),
        ("2026-03-16", "SQ *BLUE BOTTLE COFFEE", 18.00),
        ("2026-01-17", "#12345", 10.00),
        ("2026-02-17", "#12345", 10.00),
        ("2026-03-17", "#12345", 10.00),
    ]
    for tx_date, desc, amount in rows:
        _create_tx(client, card, tx_date, desc, amount, "Subscriptions")

    data = _get_recurring(client)
    assert [
        (s["merchant_key"], s["merchant_name"], s["occurrence_count"]) for s in data["series"]
    ] == [
        ("maytag care", "Maytag Care", 3),
        ("metro water", "Metro Water", 3),
        ("trader joe's", "Trader Joe's", 3),
        ("sq *blue bottle coffee", "Sq *blue Bottle Coffee", 3),
        ("#12345", "#12345", 3),
    ]


def test_027_criterion_4_cadences_active_windows_new_flag_and_exclusions(client):
    """Criterion 4: monthly/yearly trailing runs, is_new window, and non-recurring/stale exclusions."""
    card = _create_account(client, "Card", "credit")

    rows = [
        # Anchor as_of_date = 2026-04-25 via one-off purchase
        ("2026-04-25", "ONE OFF SHOP", 30.00),
        # 4 monthly charges, 2nd charge 64 days before as_of_date -> not new
        ("2026-01-20", "INTERNET CO", 70.00),
        ("2026-02-20", "INTERNET CO", 70.00),
        ("2026-03-20", "INTERNET CO", 70.00),
        ("2026-04-20", "INTERNET CO", 70.00),
        # 2 recent monthly charges -> new
        ("2026-03-18", "NEW MUSIC APP", 10.99),
        ("2026-04-18", "NEW MUSIC APP", 10.99),
        # 3 monthly charges, 2nd charge 32 days before as_of_date -> new
        ("2026-02-24", "NEW CLOUD BACKUP", 5.00),
        ("2026-03-24", "NEW CLOUD BACKUP", 5.00),
        ("2026-04-24", "NEW CLOUD BACKUP", 5.00),
        # 3 yearly charges, 2nd charge 465 days before as_of_date -> not new
        ("2024-01-15", "DOMAIN REGISTRAR", 120.00),
        ("2025-01-15", "DOMAIN REGISTRAR", 120.00),
        ("2026-01-15", "DOMAIN REGISTRAR", 120.00),
        # 2 yearly charges, 2nd charge 15 days before as_of_date -> new
        ("2025-04-10", "ANNUAL WAREHOUSE CLUB", 65.00),
        ("2026-04-10", "ANNUAL WAREHOUSE CLUB", 65.00),
        # Stray old purchase before active 3-month run -> trailing run has 3 charges starting 2026-02-15
        ("2024-06-01", "REJOINED STREAMING", 14.00),
        ("2026-02-15", "REJOINED STREAMING", 14.00),
        ("2026-03-15", "REJOINED STREAMING", 14.00),
        ("2026-04-15", "REJOINED STREAMING", 14.00),
        # Weekly (7-day gaps) -> excluded
        ("2026-03-28", "WEEKLY GROCER", 100.00),
        ("2026-04-04", "WEEKLY GROCER", 100.00),
        ("2026-04-11", "WEEKLY GROCER", 100.00),
        ("2026-04-18", "WEEKLY GROCER", 100.00),
        ("2026-04-25", "WEEKLY GROCER", 100.00),
        # Biweekly (14-day gaps) -> excluded
        ("2026-03-14", "BIWEEKLY LAWN", 60.00),
        ("2026-03-28", "BIWEEKLY LAWN", 60.00),
        ("2026-04-11", "BIWEEKLY LAWN", 60.00),
        ("2026-04-25", "BIWEEKLY LAWN", 60.00),
        # Irregular (latest gap 7 days) -> excluded
        ("2026-02-01", "RANDOM CAFE", 12.00),
        ("2026-03-03", "RANDOM CAFE", 12.00),
        ("2026-03-10", "RANDOM CAFE", 12.00),
        # Stale monthly (last charge 74 days before as_of_date > 45) -> excluded
        ("2025-11-10", "OLD GYM", 50.00),
        ("2025-12-10", "OLD GYM", 50.00),
        ("2026-01-10", "OLD GYM", 50.00),
        ("2026-02-10", "OLD GYM", 50.00),
        # Stale yearly (last charge 448 days before as_of_date > 400) -> excluded
        ("2024-02-01", "OLD MAGAZINE", 40.00),
        ("2025-02-01", "OLD MAGAZINE", 40.00),
    ]
    for tx_date, desc, amount in rows:
        _create_tx(client, card, tx_date, desc, amount, "Subscriptions")

    data = _get_recurring(client)
    assert data["as_of_date"] == "2026-04-25"
    assert data["active_count"] == 6
    assert data["new_count"] == 4
    assert data["total_yearly_cost"] == 1384.88
    assert data["total_monthly_equivalent"] == 115.41

    keys = [s["merchant_key"] for s in data["series"]]
    for excluded in (
        "one off shop",
        "weekly grocer",
        "biweekly lawn",
        "random cafe",
        "old gym",
        "old magazine",
    ):
        assert excluded not in keys

    assert keys == [
        "internet co",
        "rejoined streaming",
        "new music app",
        "domain registrar",
        "annual warehouse club",
        "new cloud backup",
    ]

    by_key = _by_key(data)
    assert by_key["internet co"]["cadence"] == "monthly"
    assert by_key["internet co"]["occurrence_count"] == 4
    assert by_key["internet co"]["is_new"] is False
    assert by_key["internet co"]["monthly_equivalent"] == 70.0
    assert by_key["internet co"]["annualized_cost"] == 840.0

    assert by_key["rejoined streaming"]["cadence"] == "monthly"
    assert by_key["rejoined streaming"]["occurrence_count"] == 3
    assert by_key["rejoined streaming"]["first_charge_date"] == "2026-02-15"
    assert by_key["rejoined streaming"]["last_charge_date"] == "2026-04-15"
    assert by_key["rejoined streaming"]["is_new"] is True
    assert by_key["rejoined streaming"]["monthly_equivalent"] == 14.0
    assert by_key["rejoined streaming"]["annualized_cost"] == 168.0

    assert by_key["new music app"]["cadence"] == "monthly"
    assert by_key["new music app"]["occurrence_count"] == 2
    assert by_key["new music app"]["is_new"] is True
    assert by_key["new music app"]["monthly_equivalent"] == 10.99
    assert by_key["new music app"]["annualized_cost"] == 131.88

    assert by_key["domain registrar"]["cadence"] == "yearly"
    assert by_key["domain registrar"]["occurrence_count"] == 3
    assert by_key["domain registrar"]["is_new"] is False
    assert by_key["domain registrar"]["monthly_equivalent"] == 10.0
    assert by_key["domain registrar"]["annualized_cost"] == 120.0

    assert by_key["annual warehouse club"]["cadence"] == "yearly"
    assert by_key["annual warehouse club"]["occurrence_count"] == 2
    assert by_key["annual warehouse club"]["is_new"] is True
    assert by_key["annual warehouse club"]["monthly_equivalent"] == 5.42
    assert by_key["annual warehouse club"]["annualized_cost"] == 65.0

    assert by_key["new cloud backup"]["cadence"] == "monthly"
    assert by_key["new cloud backup"]["occurrence_count"] == 3
    assert by_key["new cloud backup"]["is_new"] is True
    assert by_key["new cloud backup"]["monthly_equivalent"] == 5.0
    assert by_key["new cloud backup"]["annualized_cost"] == 60.0


def test_027_criterion_4b_exact_day_window_and_tiebreak_boundaries(client):
    """Cadence/recency exact day cutoffs (25/35, 45/46, 60/61, 350/380, 400/401) and tie-breaks."""
    card_a = _create_account(client, "Card A", "credit")
    card_b = _create_account(client, "Card B", "credit")

    # Anchor as_of_date = 2026-06-30
    _create_tx(client, card_a, "2026-06-30", "ANCHOR ONE OFF", 10.00, "Shopping")

    # Monthly gap exact bounds: 25 days and 35 days -> included
    for d in ("2026-04-21", "2026-05-16", "2026-06-20"):
        _create_tx(client, card_a, d, "GAP BOUNDS IN", 30.00, "Subscriptions")

    # Monthly gap out of bounds: 24 days and 36 days -> excluded
    for d in ("2026-05-27", "2026-06-20"):
        _create_tx(client, card_a, d, "GAP TOO SHORT", 30.00, "Subscriptions")
    for d in ("2026-05-15", "2026-06-20"):
        _create_tx(client, card_a, d, "GAP TOO LONG", 30.00, "Subscriptions")

    # Monthly active cutoff: 45 days -> included; 46 days -> excluded
    for d in ("2026-03-17", "2026-04-16", "2026-05-16"):
        _create_tx(client, card_a, d, "ACTIVE CUTOFF IN", 25.00, "Subscriptions")
    for d in ("2026-03-16", "2026-04-15", "2026-05-15"):
        _create_tx(client, card_a, d, "STALE CUTOFF OUT", 25.00, "Subscriptions")

    # Yearly gap exact bounds (350d, 380d) + active cutoff 400d -> included
    for d in ("2023-05-27", "2024-05-11", "2025-05-26"):
        _create_tx(client, card_a, d, "YEARLY BOUNDS IN", 90.00, "Subscriptions")

    # Yearly out-of-bounds: stale 401d, short 349d, long 381d -> excluded
    for d in ("2024-05-25", "2025-05-25"):
        _create_tx(client, card_a, d, "YEARLY STALE OUT", 90.00, "Subscriptions")
    for d in ("2025-07-01", "2026-06-15"):
        _create_tx(client, card_a, d, "YEARLY SHORT OUT", 90.00, "Subscriptions")
    for d in ("2025-05-30", "2026-06-15"):
        _create_tx(client, card_a, d, "YEARLY LONG OUT", 90.00, "Subscriptions")

    # is_new exact 60d (True) vs 61d (False), identical $120/yr cost for alphabetical tie-break,
    # omitted category -> "Uncategorized", and account shift Card A -> Card B -> latest account_name.
    for d in ("2026-04-01", "2026-05-01", "2026-05-31"):
        _create_tx(client, card_a, d, "ZETA NEW SIXTY", 10.00, "Subscriptions")
    _create_tx(client, card_a, "2026-03-31", "ALPHA OLD SIXTYONE", 10.00, None)
    _create_tx(client, card_a, "2026-04-30", "ALPHA OLD SIXTYONE", 10.00, None)
    _create_tx(client, card_b, "2026-05-30", "ALPHA OLD SIXTYONE", 10.00, None)

    data = _get_recurring(client)
    assert data["as_of_date"] == "2026-06-30"
    keys = [s["merchant_key"] for s in data["series"]]
    assert keys == [
        "gap bounds in",
        "active cutoff in",
        "alpha old sixtyone",
        "zeta new sixty",
        "yearly bounds in",
    ]

    by_key = _by_key(data)
    assert by_key["yearly bounds in"]["cadence"] == "yearly"
    assert by_key["yearly bounds in"]["occurrence_count"] == 3
    assert by_key["zeta new sixty"]["is_new"] is True
    assert by_key["alpha old sixtyone"]["is_new"] is False
    assert by_key["alpha old sixtyone"]["category"] == "Uncategorized"
    assert by_key["alpha old sixtyone"]["account_name"] == "Card B"


def test_027_criterion_5_fixed_variable_and_price_change_math(client):
    """Criterion 5: fixed/variable spread and price_change cent-accurate thresholds."""
    card = _create_account(client, "Card", "credit")

    monthly_dates = ("2026-01-10", "2026-02-10", "2026-03-10", "2026-04-10")
    monthly_series = [
        ("FIXED SUB", [15.99, 15.99, 15.99, 15.99]),
        ("SLIGHT VARIANCE PHONE", [100.00, 102.00, 104.00, 106.00]),
        ("TINY APP", [4.00, 4.00, 4.00, 4.99]),
        ("EXACT BOUNDARY", [21.00, 21.00, 21.00, 22.05]),
        ("HIKED SUB", [15.99, 15.99, 15.99, 19.99]),
        ("ELECTRIC CO", [180.00, 240.00, 195.00, 290.00]),
        ("DISCOUNTED SUB", [20.00, 20.00, 20.00, 15.00]),
    ]
    for desc, amounts in monthly_series:
        for tx_date, amt in zip(monthly_dates, amounts):
            _create_tx(client, card, tx_date, desc, amt, "Subscriptions")

    _create_tx(client, card, "2025-04-05", "ANNUAL MEMBERSHIP", 119.00, "Subscriptions")
    _create_tx(client, card, "2026-04-05", "ANNUAL MEMBERSHIP", 139.00, "Subscriptions")

    data = _get_recurring(client)
    assert data["active_count"] == 8
    assert data["price_change_count"] == 4
    assert data["fixed_count"] == 4
    assert data["variable_count"] == 4

    by_key = _by_key(data)

    assert by_key["fixed sub"]["amount_type"] == "fixed"
    assert by_key["fixed sub"]["price_change"] is None

    assert by_key["slight variance phone"]["amount_type"] == "fixed"
    assert by_key["slight variance phone"]["price_change"] is None

    assert by_key["tiny app"]["amount_type"] == "variable"
    assert by_key["tiny app"]["price_change"] is None

    assert by_key["exact boundary"]["amount_type"] == "fixed"
    assert by_key["exact boundary"]["price_change"] == {
        "prior_amount": 21.0,
        "current_amount": 22.05,
        "delta_amount": 1.05,
        "delta_pct": 5.0,
        "annual_impact": 12.6,
    }

    assert by_key["hiked sub"]["amount_type"] == "fixed"
    assert by_key["hiked sub"]["price_change"] == {
        "prior_amount": 15.99,
        "current_amount": 19.99,
        "delta_amount": 4.0,
        "delta_pct": 25.0,
        "annual_impact": 48.0,
    }

    assert by_key["electric co"]["amount_type"] == "variable"
    assert by_key["electric co"]["price_change"] == {
        "prior_amount": 195.0,
        "current_amount": 290.0,
        "delta_amount": 95.0,
        "delta_pct": 48.7,
        "annual_impact": 1140.0,
    }

    assert by_key["discounted sub"]["amount_type"] == "variable"
    assert by_key["discounted sub"]["price_change"] is None

    assert by_key["annual membership"]["cadence"] == "yearly"
    assert by_key["annual membership"]["amount_type"] == "variable"
    assert by_key["annual membership"]["price_change"] == {
        "prior_amount": 119.0,
        "current_amount": 139.0,
        "delta_amount": 20.0,
        "delta_pct": 16.8,
        "annual_impact": 20.0,
    }


def test_027_criterion_5b_prior_median_window_and_spread_cent_boundaries(client):
    """Last-3-prior median baseline and exact integer-cent 10% spread boundary."""
    card = _create_account(client, "Card", "credit")

    # 5 monthly dates: prior[-3:] = [100.0, 20.0, 20.0] -> median 20.0 (not all-4 median 60.0)
    five_dates = ("2025-12-10", "2026-01-10", "2026-02-10", "2026-03-10", "2026-04-10")
    for tx_date, amt in zip(five_dates, [100.00, 100.00, 20.00, 20.00, 25.00]):
        _create_tx(client, card, tx_date, "RECENT MEDIAN HIKE", amt, "Subscriptions")

    four_dates = ("2026-01-10", "2026-02-10", "2026-03-10", "2026-04-10")
    # Single promo dip on 3rd charge: prior[-3:] = [20.0, 10.0, 20.0] -> median 20.0 -> no hike
    for tx_date, amt in zip(four_dates, [20.00, 20.00, 10.00, 20.00]):
        _create_tx(client, card, tx_date, "PROMO DIP UTILITY", amt, "Utilities")

    # IEEE-754 (23.10 - 21.00) / 21.00 == 0.10000000000000006 > 0.10, but exact spread is 10.0%
    for tx_date, amt in zip(four_dates, [21.00, 23.10, 21.00, 21.00]):
        _create_tx(client, card, tx_date, "SPREAD EXACT TEN PCT", amt, "Subscriptions")

    # 211 cents over 2100 cents > 10.0% -> variable
    for tx_date, amt in zip(four_dates, [21.00, 23.11, 21.00, 21.00]):
        _create_tx(client, card, tx_date, "SPREAD OVER TEN PCT", amt, "Subscriptions")

    data = _get_recurring(client)
    by_key = _by_key(data)

    assert by_key["recent median hike"]["price_change"] == {
        "prior_amount": 20.0,
        "current_amount": 25.0,
        "delta_amount": 5.0,
        "delta_pct": 25.0,
        "annual_impact": 60.0,
    }
    assert by_key["promo dip utility"]["price_change"] is None
    assert by_key["spread exact ten pct"]["amount_type"] == "fixed"
    assert by_key["spread over ten pct"]["amount_type"] == "variable"


def test_027_criterion_6_dismiss_and_restore_lifecycle(client):
    """Criterion 6: dismiss/restore persistence, idempotency, slash/ampersand keys, 422 and 404."""
    card = _create_account(client, "Card", "credit")

    for tx_date in ("2026-01-10", "2026-02-10", "2026-03-10", "2026-04-10"):
        _create_tx(client, card, tx_date, "APPLE.COM/BILL", 12.99, "Subscriptions")
        _create_tx(client, card, tx_date, "STREAMFLIX", 15.99, "Subscriptions")

    # 1. Dismiss apple.com/bill (contains '/')
    r1 = client.post(
        "/api/spending/recurring/dismiss",
        json={"merchant_key": "apple.com/bill", "merchant_name": "Apple.com/bill"},
    )
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["merchant_key"] == "apple.com/bill"
    assert b1["merchant_name"] == "Apple.com/bill"
    assert isinstance(b1["dismissed_at"], str) and len(b1["dismissed_at"]) > 0

    after_dismiss = _get_recurring(client)
    assert after_dismiss["active_count"] == 1
    assert after_dismiss["total_yearly_cost"] == 191.88
    assert after_dismiss["total_monthly_equivalent"] == 15.99
    assert after_dismiss["dismissed_count"] == 1
    assert [s["merchant_key"] for s in after_dismiss["series"]] == ["streamflix"]
    assert len(after_dismiss["dismissed"]) == 1
    d_apple = after_dismiss["dismissed"][0]
    assert d_apple["merchant_key"] == "apple.com/bill"
    assert d_apple["merchant_name"] == "Apple.com/bill"
    assert d_apple["cadence"] == "monthly"
    assert d_apple["latest_amount"] == 12.99
    assert d_apple["annualized_cost"] == 155.88
    assert d_apple["last_charge_date"] == "2026-04-10"

    # 2. Idempotent second dismiss with surrounding whitespace and omitted merchant_name
    r2 = client.post(
        "/api/spending/recurring/dismiss",
        json={"merchant_key": "  APPLE.COM/BILL  "},
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["merchant_key"] == "apple.com/bill"
    assert _get_recurring(client)["dismissed_count"] == 1

    # 3. Blank/whitespace merchant_key returns 422 on both POST and DELETE
    r_blank_post = client.post(
        "/api/spending/recurring/dismiss",
        json={"merchant_key": "   "},
    )
    assert r_blank_post.status_code == 422
    r_blank_del = client.delete(
        "/api/spending/recurring/dismiss",
        params={"merchant_key": "   "},
    )
    assert r_blank_del.status_code == 422

    # 4. Dismiss merchant with no active transactions -> null enrichment fields
    r_orphan = client.post(
        "/api/spending/recurring/dismiss",
        json={"merchant_key": "old cafe", "merchant_name": "Old Cafe"},
    )
    assert r_orphan.status_code == 200, r_orphan.text
    with_orphan = _get_recurring(client)
    assert with_orphan["dismissed_count"] == 2
    dismissed_by_key = {d["merchant_key"]: d for d in with_orphan["dismissed"]}
    assert dismissed_by_key["old cafe"]["merchant_name"] == "Old Cafe"
    assert dismissed_by_key["old cafe"]["cadence"] is None
    assert dismissed_by_key["old cafe"]["latest_amount"] is None
    assert dismissed_by_key["old cafe"]["annualized_cost"] is None
    assert dismissed_by_key["old cafe"]["last_charge_date"] is None

    # 5. Restore apple.com/bill via query param
    r_restore = client.delete(
        "/api/spending/recurring/dismiss",
        params={"merchant_key": "apple.com/bill"},
    )
    assert r_restore.status_code == 200, r_restore.text
    assert r_restore.json() == {"status": "ok", "merchant_key": "apple.com/bill"}

    after_restore = _get_recurring(client)
    assert after_restore["active_count"] == 2
    assert after_restore["total_yearly_cost"] == 347.76
    assert after_restore["total_monthly_equivalent"] == 28.98
    assert [s["merchant_key"] for s in after_restore["series"]] == [
        "streamflix",
        "apple.com/bill",
    ]
    assert [d["merchant_key"] for d in after_restore["dismissed"]] == ["old cafe"]

    # 6. Deleting nonexistent merchant returns 404
    r_404 = client.delete(
        "/api/spending/recurring/dismiss",
        params={"merchant_key": "nonexistent"},
    )
    assert r_404.status_code == 404

    # 7. Special characters ('&' and "'") round-trip cleanly through dismiss & query-param restore
    for special_key, special_name in (
        ("city power & water", "City Power & Water"),
        ("trader joe's", "Trader Joe's"),
    ):
        r_d = client.post(
            "/api/spending/recurring/dismiss",
            json={"merchant_key": special_key, "merchant_name": special_name},
        )
        assert r_d.status_code == 200, r_d.text
        r_u = client.delete(
            "/api/spending/recurring/dismiss",
            params={"merchant_key": special_key},
        )
        assert r_u.status_code == 200, r_u.text
        assert r_u.json() == {"status": "ok", "merchant_key": special_key}


def test_027_criterion_7_demo_seed_recurring_series(client):
    """Criterion 7: demo seed returns the exact 5 recurring series, totals, and exclusions."""
    from scripts.seed_demo_db import seed

    seed(client)

    data = _get_recurring(client)
    assert data["active_count"] == 5
    assert data["fixed_count"] == 2
    assert data["variable_count"] == 3
    assert data["new_count"] == 0
    assert data["price_change_count"] == 3
    assert data["dismissed_count"] == 0
    assert data["total_yearly_cost"] == 34375.2
    assert data["total_monthly_equivalent"] == 2864.6
    assert data["dismissed"] == []

    keys = [s["merchant_key"] for s in data["series"]]
    for excluded in (
        "fresh market",
        "acme corp payroll",
        "demo credit card payment",
        "payment thank you",
    ):
        assert excluded not in keys

    assert keys == [
        "demo mortgage co",
        "city power & water",
        "corner bistro",
        "gas n go",
        "streamflix",
    ]

    by_key = _by_key(data)

    mortgage = by_key["demo mortgage co"]
    assert mortgage["cadence"] == "monthly"
    assert mortgage["amount_type"] == "fixed"
    assert mortgage["latest_amount"] == 2400.0
    assert mortgage["annualized_cost"] == 28800.0
    assert mortgage["occurrence_count"] == 12
    assert mortgage["is_new"] is False
    assert mortgage["price_change"] is None

    power = by_key["city power & water"]
    assert power["cadence"] == "monthly"
    assert power["amount_type"] == "variable"
    assert power["latest_amount"] == 244.24
    assert power["annualized_cost"] == 2930.88
    assert power["occurrence_count"] == 12
    assert power["is_new"] is False
    assert power["price_change"] == {
        "prior_amount": 209.54,
        "current_amount": 244.24,
        "delta_amount": 34.7,
        "delta_pct": 16.6,
        "annual_impact": 416.4,
    }

    bistro = by_key["corner bistro"]
    assert bistro["cadence"] == "monthly"
    assert bistro["amount_type"] == "variable"
    assert bistro["latest_amount"] == 118.46
    assert bistro["annualized_cost"] == 1421.52
    assert bistro["occurrence_count"] == 12
    assert bistro["is_new"] is False
    assert bistro["price_change"] == {
        "prior_amount": 99.56,
        "current_amount": 118.46,
        "delta_amount": 18.9,
        "delta_pct": 19.0,
        "annual_impact": 226.8,
    }

    gas = by_key["gas n go"]
    assert gas["cadence"] == "monthly"
    assert gas["amount_type"] == "variable"
    assert gas["latest_amount"] == 85.91
    assert gas["annualized_cost"] == 1030.92
    assert gas["occurrence_count"] == 12
    assert gas["is_new"] is False
    assert gas["price_change"] == {
        "prior_amount": 72.28,
        "current_amount": 85.91,
        "delta_amount": 13.63,
        "delta_pct": 18.9,
        "annual_impact": 163.56,
    }

    streamflix = by_key["streamflix"]
    assert streamflix["cadence"] == "monthly"
    assert streamflix["amount_type"] == "fixed"
    assert streamflix["latest_amount"] == 15.99
    assert streamflix["annualized_cost"] == 191.88
    assert streamflix["occurrence_count"] == 12
    assert streamflix["is_new"] is False
    assert streamflix["price_change"] is None

    # Dismissing Corner Bistro updates KPI totals and counts accurately; restoring recovers them.
    r_dis = client.post(
        "/api/spending/recurring/dismiss",
        json={"merchant_key": "corner bistro", "merchant_name": "Corner Bistro"},
    )
    assert r_dis.status_code == 200, r_dis.text
    after_dis = _get_recurring(client)
    assert after_dis["active_count"] == 4
    assert after_dis["fixed_count"] == 2
    assert after_dis["variable_count"] == 2
    assert after_dis["price_change_count"] == 2
    assert after_dis["dismissed_count"] == 1
    assert after_dis["total_yearly_cost"] == 32953.68
    assert after_dis["total_monthly_equivalent"] == 2746.14

    r_res = client.delete(
        "/api/spending/recurring/dismiss",
        params={"merchant_key": "corner bistro"},
    )
    assert r_res.status_code == 200, r_res.text
    after_res = _get_recurring(client)
    assert after_res["active_count"] == 5
    assert after_res["dismissed_count"] == 0
    assert after_res["total_yearly_cost"] == 34375.2
    assert after_res["total_monthly_equivalent"] == 2864.6


def test_027_restore_pre_027_backup_creates_dismissed_table(client, tmp_path: Path):
    """Restoring a pre-027 SQLite backup without recurring_dismissed_merchants creates it cleanly."""
    card = _create_account(client, "Card", "credit")
    for tx_date in ("2026-01-10", "2026-02-10", "2026-03-10"):
        _create_tx(client, card, tx_date, "STREAMFLIX", 15.99, "Subscriptions")

    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200, backup_resp.text
    pre_027_path = tmp_path / "pre_027_backup.db"
    pre_027_path.write_bytes(backup_resp.content)

    with closing(sqlite3.connect(str(pre_027_path))) as conn:
        conn.execute("DROP TABLE IF EXISTS recurring_dismissed_merchants")
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")

    restore_resp = client.post(
        "/api/restore",
        files={"file": ("pre_027_backup.db", pre_027_path.read_bytes(), "application/x-sqlite3")},
        data={"pin": "test-pin-1234"},
    )
    assert restore_resp.status_code == 200, restore_resp.text

    recurring_after = _get_recurring(client)
    assert recurring_after["active_count"] == 1
    assert recurring_after["series"][0]["merchant_key"] == "streamflix"

    dismiss_after = client.post(
        "/api/spending/recurring/dismiss",
        json={"merchant_key": "streamflix", "merchant_name": "Streamflix"},
    )
    assert dismiss_after.status_code == 200, dismiss_after.text
    assert _get_recurring(client)["active_count"] == 0
