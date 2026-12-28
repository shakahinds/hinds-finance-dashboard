"""Acceptance tests for Spec 009: Envelope budgeting with rollover.

Covers API and migration acceptance criteria 1 through 8 from
specs/009-envelope-budgeting-with-rollover.md through the HTTP API client fixture.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import backend.database as database

TEST_PIN = "test-pin-1234"

EXPECTED_NON_INCOME_DEFAULT_CATEGORIES = (
    "Dining",
    "Entertainment",
    "Fees/Interest",
    "Groceries",
    "Healthcare",
    "Insurance",
    "Rent/Mortgage",
    "Shopping",
    "Subscriptions",
    "Transfer",
    "Transportation",
    "Travel",
    "Uncategorized",
    "Utilities",
)

SUMMARY_TOP_KEYS = {
    "month",
    "previous_month",
    "has_saved_budgets",
    "inherited_from_month",
    "can_copy_from_previous",
    "copy_source_month",
    "categories",
    "totals",
}

CATEGORY_ROW_KEYS = {
    "category_id",
    "category_name",
    "rollover_enabled",
    "budgeted",
    "is_inherited",
    "inherited_from_month",
    "rollover",
    "rollover_reset",
    "available",
    "actual",
    "remaining",
    "over",
    "progress_pct",
}

TOTALS_KEYS = {
    "budgeted",
    "rollover",
    "available",
    "actual",
    "remaining",
    "over",
    "progress_pct",
}


def _categories_by_name(client) -> dict[str, dict]:
    resp = client.get("/api/categories")
    assert resp.status_code == 200, resp.text
    return {c["name"]: c for c in resp.json()}


def _create_account(client, name: str, acct_type: str, **extra) -> int:
    resp = client.post("/api/accounts", json={"name": name, "type": acct_type, **extra})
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
    payload: dict[str, object] = {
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


def _set_budget(client, category_id: int, month: str, amount: float) -> dict:
    resp = client.post(
        "/api/budgets",
        json={"category_id": category_id, "month": month, "amount": amount},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _get_summary(client, month: str) -> dict:
    resp = client.get("/api/budgets/summary", params={"month": month})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data.keys()) == SUMMARY_TOP_KEYS
    assert set(data["totals"].keys()) == TOTALS_KEYS
    for item in data["categories"]:
        assert set(item.keys()) == CATEGORY_ROW_KEYS
    return data


def _rows_by_name(summary: dict) -> dict[str, dict]:
    return {row["category_name"]: row for row in summary["categories"]}


# ---------------------------------------------------------------------------
# Criterion 1
# ---------------------------------------------------------------------------


def test_009_criterion_1_fresh_summary_nocase_sort_validation_and_auth_guards(client):
    """Criterion 1: Fresh DB summary defaults, COLLATE NOCASE order, 422 month validation, and 401 auth."""
    cats_map = _categories_by_name(client)
    travel_id = cats_map["Travel"]["id"]

    summary = _get_summary(client, "2026-03")
    assert summary["month"] == "2026-03"
    assert summary["previous_month"] == "2026-02"
    assert summary["has_saved_budgets"] is False
    assert summary["inherited_from_month"] is None
    assert summary["can_copy_from_previous"] is False
    assert summary["copy_source_month"] is None

    rows = summary["categories"]
    assert len(rows) == 14
    expected_names = sorted(EXPECTED_NON_INCOME_DEFAULT_CATEGORIES, key=lambda s: (s.lower(), s))
    assert [r["category_name"] for r in rows] == expected_names
    assert "Income" not in [r["category_name"] for r in rows]

    for row in rows:
        assert row["category_id"] == cats_map[row["category_name"]]["id"]
        assert row["rollover_enabled"] is False
        assert row["budgeted"] == 0.0
        assert row["is_inherited"] is False
        assert row["inherited_from_month"] is None
        assert row["rollover"] == 0.0
        assert row["rollover_reset"] is False
        assert row["available"] == 0.0
        assert row["actual"] == 0.0
        assert row["remaining"] == 0.0
        assert row["over"] is False
        assert row["progress_pct"] == 0.0

    assert summary["totals"] == {
        "budgeted": 0.0,
        "rollover": 0.0,
        "available": 0.0,
        "actual": 0.0,
        "remaining": 0.0,
        "over": False,
        "progress_pct": 0.0,
    }

    # Year boundary check for previous_month
    jan_summary = _get_summary(client, "2026-01")
    assert jan_summary["previous_month"] == "2025-12"

    # Case-insensitive COLLATE NOCASE sort check with lowercase-leading custom expense category
    ebay_resp = client.post("/api/categories", json={"name": "eBay Deals", "is_income": False})
    assert ebay_resp.status_code == 200, ebay_resp.text
    names_with_custom = [r["category_name"] for r in _get_summary(client, "2026-03")["categories"]]
    assert names_with_custom == sorted(names_with_custom, key=lambda s: (s.lower(), s))
    assert (
        names_with_custom.index("Dining")
        < names_with_custom.index("eBay Deals")
        < names_with_custom.index("Entertainment")
    )

    # Missing or malformed month query parameter returns 422
    assert client.get("/api/budgets/summary").status_code == 422
    for bad_month in ("2026-13", "2026-00", "2026-3", "March", ""):
        bad_resp = client.get("/api/budgets/summary", params={"month": bad_month})
        assert bad_resp.status_code == 422, (
            f"Expected 422 for {bad_month!r}, got {bad_resp.status_code}"
        )

    # Unauthenticated requests return 401 across all four endpoints
    client.cookies.clear()
    assert client.get("/api/budgets/summary", params={"month": "2026-03"}).status_code == 401
    assert (
        client.patch(
            f"/api/budgets/rollover/{travel_id}",
            json={"rollover_enabled": True},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/budgets/rollover/reset",
            json={"category_id": travel_id, "month": "2026-03"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/budgets/copy-previous",
            json={"month": "2026-03"},
        ).status_code
        == 401
    )

    # Sign back in and confirm unauthenticated calls mutated nothing
    relogin = client.post(
        "/api/auth/login",
        json={"username": "shaka", "password": TEST_PIN},
    )
    assert relogin.status_code == 200, relogin.text
    after_auth = _rows_by_name(_get_summary(client, "2026-03"))
    assert after_auth["Travel"]["rollover_enabled"] is False


# ---------------------------------------------------------------------------
# Criterion 2
# ---------------------------------------------------------------------------


def test_009_criterion_2_rollover_toggle_validation_and_categories_contract_preserved(client):
    """Criterion 2: PATCH /api/budgets/rollover/{id} toggles expense categories, rejects income/missing/null, and keeps /api/categories unchanged."""
    gifts_resp = client.post("/api/categories", json={"name": "Gifts", "is_income": False})
    assert gifts_resp.status_code == 200, gifts_resp.text
    gifts_id = gifts_resp.json()["id"]

    rental_resp = client.post("/api/categories", json={"name": "Rental Income", "is_income": True})
    assert rental_resp.status_code == 200, rental_resp.text
    rental_id = rental_resp.json()["id"]

    cats_map = _categories_by_name(client)
    travel_id = cats_map["Travel"]["id"]
    income_id = cats_map["Income"]["id"]

    # Enable rollover on default expense ("Travel") and custom expense ("Gifts")
    r_travel_on = client.patch(
        f"/api/budgets/rollover/{travel_id}",
        json={"rollover_enabled": True},
    )
    assert r_travel_on.status_code == 200, r_travel_on.text
    assert r_travel_on.json() == {
        "category_id": travel_id,
        "category_name": "Travel",
        "rollover_enabled": True,
    }

    r_gifts_on = client.patch(
        f"/api/budgets/rollover/{gifts_id}",
        json={"rollover_enabled": True},
    )
    assert r_gifts_on.status_code == 200, r_gifts_on.text
    assert r_gifts_on.json() == {
        "category_id": gifts_id,
        "category_name": "Gifts",
        "rollover_enabled": True,
    }

    summary_rows = _rows_by_name(_get_summary(client, "2026-03"))
    assert "Income" not in summary_rows
    assert "Rental Income" not in summary_rows
    assert summary_rows["Travel"]["rollover_enabled"] is True
    assert summary_rows["Gifts"]["rollover_enabled"] is True
    for name, row in summary_rows.items():
        if name not in {"Travel", "Gifts"}:
            assert row["rollover_enabled"] is False, f"Expected False for {name}"

    # Toggle "Travel" back to False and verify persistence
    r_travel_off = client.patch(
        f"/api/budgets/rollover/{travel_id}",
        json={"rollover_enabled": False},
    )
    assert r_travel_off.status_code == 200, r_travel_off.text
    assert r_travel_off.json() == {
        "category_id": travel_id,
        "category_name": "Travel",
        "rollover_enabled": False,
    }
    after_off = _rows_by_name(_get_summary(client, "2026-03"))
    assert after_off["Travel"]["rollover_enabled"] is False
    assert after_off["Gifts"]["rollover_enabled"] is True

    # Income categories (default and custom) return 400
    for inc_id in (income_id, rental_id):
        inc_resp = client.patch(
            f"/api/budgets/rollover/{inc_id}",
            json={"rollover_enabled": True},
        )
        assert inc_resp.status_code == 400, inc_resp.text
        assert inc_resp.json().get("detail") == "Income categories cannot use budget rollover"

    # Non-existent category returns 404
    missing_resp = client.patch(
        "/api/budgets/rollover/999999",
        json={"rollover_enabled": True},
    )
    assert missing_resp.status_code == 404, missing_resp.text
    assert missing_resp.json().get("detail") == "Category not found"

    # Omitted or null rollover_enabled returns 422
    for invalid_body in ({}, {"rollover_enabled": None}):
        bad_resp = client.patch(f"/api/budgets/rollover/{travel_id}", json=invalid_body)
        assert bad_resp.status_code == 422, (
            f"Expected 422 for {invalid_body!r}, got {bad_resp.status_code}"
        )

    # Existing /api/categories contract stays untouched
    cat_list = client.get("/api/categories").json()
    for item in cat_list:
        assert set(item.keys()) == {"id", "name", "is_income", "is_default"}

    patch_default = client.patch(f"/api/categories/{travel_id}", json={"name": "Trips"})
    assert patch_default.status_code == 400, patch_default.text
    assert patch_default.json().get("detail") == "Default categories cannot be modified"


# ---------------------------------------------------------------------------
# Criterion 3
# ---------------------------------------------------------------------------


def test_009_criterion_3a_multi_month_rollover_surplus_deficit_zero_pause_and_retroactive_edit(
    client,
):
    """Criterion 3: Multi-month surplus/deficit rollover, $0 pause, pre-budget spending guard, and retroactive budget edits."""
    checking_id = _create_account(client, "Checking", "checking")
    card_id = _create_account(client, "Card", "credit")

    cats_map = _categories_by_name(client)
    travel_id = cats_map["Travel"]["id"]
    dining_id = cats_map["Dining"]["id"]
    groceries_id = cats_map["Groceries"]["id"]

    assert (
        client.patch(
            f"/api/budgets/rollover/{travel_id}", json={"rollover_enabled": True}
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/budgets/rollover/{dining_id}", json={"rollover_enabled": True}
        ).status_code
        == 200
    )

    # Pre-budget spending in 2025-12 (and an explicit $0 budget in 2025-11) before first positive budget in 2026-01
    _set_budget(client, travel_id, "2025-11", 0.0)
    _create_tx(client, card_id, "2025-11-10", "EARLY FLIGHT", 100.0, "Travel")
    _create_tx(client, card_id, "2025-12-20", "HOLIDAY AIRFARE", 500.0, "Travel")

    # 2026-01 budgets and spending
    _set_budget(client, travel_id, "2026-01", 200.0)
    _create_tx(client, card_id, "2026-01-12", "HOTEL DEPOSIT", 50.0, "Travel")

    _set_budget(client, dining_id, "2026-01", 100.0)
    _create_tx(client, checking_id, "2026-01-15", "BISTRO DINNER", -160.0, "Dining")

    _set_budget(client, groceries_id, "2026-01", 300.0)
    _create_tx(client, card_id, "2026-01-18", "FRESH MARKET", 200.0, "Groceries")

    # 2026-02 budgets and spending
    _set_budget(client, travel_id, "2026-02", 200.0)
    _create_tx(client, card_id, "2026-02-08", "RESORT STAY", 280.0, "Travel")

    _set_budget(client, dining_id, "2026-02", 100.0)
    _create_tx(client, checking_id, "2026-02-14", "CAFE LUNCH", -30.0, "Dining")

    _set_budget(client, groceries_id, "2026-02", 300.0)
    _create_tx(client, card_id, "2026-02-20", "WHOLE FOODS", 320.0, "Groceries")

    # 2026-03 budgets ($0 explicit pause on Travel) and spending
    _set_budget(client, travel_id, "2026-03", 0.0)
    _create_tx(client, card_id, "2026-03-05", "AIRPORT TAXI", 50.0, "Travel")

    _set_budget(client, dining_id, "2026-03", 100.0)
    _create_tx(client, checking_id, "2026-03-09", "COFFEE & PASTRY", -25.0, "Dining")

    # Verify 2025-12 pre-budget month has rollover == 0.0
    dec_rows = _rows_by_name(_get_summary(client, "2025-12"))
    assert dec_rows["Travel"]["rollover"] == 0.0

    # Verify 2026-01: pre-budget spending in 2025-12 did NOT leak into 2026-01
    jan_rows = _rows_by_name(_get_summary(client, "2026-01"))
    assert jan_rows["Travel"]["rollover"] == 0.0
    assert jan_rows["Travel"]["available"] == 200.0
    assert jan_rows["Travel"]["actual"] == 50.0
    assert jan_rows["Travel"]["remaining"] == 150.0
    assert jan_rows["Travel"]["over"] is False
    assert jan_rows["Travel"]["progress_pct"] == 25.0

    assert jan_rows["Dining"]["rollover"] == 0.0
    assert jan_rows["Dining"]["available"] == 100.0
    assert jan_rows["Dining"]["actual"] == 160.0
    assert jan_rows["Dining"]["remaining"] == -60.0
    assert jan_rows["Dining"]["over"] is True
    assert jan_rows["Dining"]["progress_pct"] == 100.0

    # Verify 2026-02: Travel carries +150 surplus, Dining carries -60 deficit, Groceries does not roll over
    feb_rows = _rows_by_name(_get_summary(client, "2026-02"))
    assert feb_rows["Travel"]["rollover"] == 150.0
    assert feb_rows["Travel"]["available"] == 350.0
    assert feb_rows["Travel"]["actual"] == 280.0
    assert feb_rows["Travel"]["remaining"] == 70.0
    assert feb_rows["Travel"]["over"] is False
    assert feb_rows["Travel"]["progress_pct"] == 80.0

    assert feb_rows["Dining"]["rollover"] == -60.0
    assert feb_rows["Dining"]["available"] == 40.0
    assert feb_rows["Dining"]["actual"] == 30.0
    assert feb_rows["Dining"]["remaining"] == 10.0
    assert feb_rows["Dining"]["over"] is False
    assert feb_rows["Dining"]["progress_pct"] == 75.0

    assert feb_rows["Groceries"]["rollover_enabled"] is False
    assert feb_rows["Groceries"]["rollover"] == 0.0
    assert feb_rows["Groceries"]["available"] == 300.0
    assert feb_rows["Groceries"]["actual"] == 320.0
    assert feb_rows["Groceries"]["remaining"] == -20.0
    assert feb_rows["Groceries"]["over"] is True
    assert feb_rows["Groceries"]["progress_pct"] == 100.0

    # Verify 2026-03: Travel retains +70 rollover despite $0 budget pause; Dining carries +10
    mar_rows = _rows_by_name(_get_summary(client, "2026-03"))
    assert mar_rows["Travel"]["budgeted"] == 0.0
    assert mar_rows["Travel"]["rollover"] == 70.0
    assert mar_rows["Travel"]["available"] == 70.0
    assert mar_rows["Travel"]["actual"] == 50.0
    assert mar_rows["Travel"]["remaining"] == 20.0
    assert mar_rows["Travel"]["over"] is False
    assert mar_rows["Travel"]["progress_pct"] == 71.4

    assert mar_rows["Dining"]["rollover"] == 10.0
    assert mar_rows["Dining"]["available"] == 110.0
    assert mar_rows["Dining"]["actual"] == 25.0
    assert mar_rows["Dining"]["remaining"] == 85.0
    assert mar_rows["Dining"]["over"] is False
    assert mar_rows["Dining"]["progress_pct"] == 22.7

    # Verify 2026-04 continues forwarding Travel's remaining +20 after the $0 pause month
    apr_rows = _rows_by_name(_get_summary(client, "2026-04"))
    assert apr_rows["Travel"]["budgeted"] == 0.0
    assert apr_rows["Travel"]["rollover"] == 20.0
    assert apr_rows["Travel"]["available"] == 20.0

    # Retroactive update to 2026-01 Travel budget ($200 -> $250) immediately updates 2026-02 and 2026-03
    _set_budget(client, travel_id, "2026-01", 250.0)
    feb_updated = _rows_by_name(_get_summary(client, "2026-02"))
    assert feb_updated["Travel"]["rollover"] == 200.0
    assert feb_updated["Travel"]["available"] == 400.0
    assert feb_updated["Travel"]["remaining"] == 120.0

    mar_updated = _rows_by_name(_get_summary(client, "2026-03"))
    assert mar_updated["Travel"]["rollover"] == 120.0
    assert mar_updated["Travel"]["available"] == 120.0
    assert mar_updated["Travel"]["remaining"] == 70.0


def test_009_criterion_3b_deep_deficit_progress_math_cent_rounding_and_far_future_month(client):
    """Criterion 3 edge cases: available <= 0 progress math, net refunds, inherited rollover walk, cent rounding, and O(1) far-future month."""
    card_id = _create_account(client, "Card", "credit")
    cats_map = _categories_by_name(client)
    ent_id = cats_map["Entertainment"]["id"]
    shop_id = cats_map["Shopping"]["id"]
    util_id = cats_map["Utilities"]["id"]

    for cid in (ent_id, shop_id, util_id):
        assert (
            client.patch(
                f"/api/budgets/rollover/{cid}", json={"rollover_enabled": True}
            ).status_code
            == 200
        )

    # 1. Deep deficit where prior overspending exceeds current budget (available < 0 and available == 0)
    _set_budget(client, ent_id, "2026-01", 100.0)
    _create_tx(client, card_id, "2026-01-10", "CONCERT TICKETS", 250.0, "Entertainment")
    _set_budget(client, ent_id, "2026-02", 100.0)
    _set_budget(client, ent_id, "2026-03", 50.0)

    feb_ent = _rows_by_name(_get_summary(client, "2026-02"))["Entertainment"]
    assert feb_ent["budgeted"] == 100.0
    assert feb_ent["rollover"] == -150.0
    assert feb_ent["available"] == -50.0
    assert feb_ent["actual"] == 0.0
    assert feb_ent["remaining"] == -50.0
    assert feb_ent["over"] is True
    assert feb_ent["progress_pct"] == 100.0

    mar_ent = _rows_by_name(_get_summary(client, "2026-03"))["Entertainment"]
    assert mar_ent["budgeted"] == 50.0
    assert mar_ent["rollover"] == -50.0
    assert mar_ent["available"] == 0.0
    assert mar_ent["actual"] == 0.0
    assert mar_ent["remaining"] == 0.0
    assert str(mar_ent["remaining"]) == "0.0"
    assert mar_ent["over"] is False
    assert mar_ent["progress_pct"] == 0.0

    # Spending $10 when available == 0.0 marks over=True and progress_pct=100.0 without ZeroDivisionError
    _create_tx(client, card_id, "2026-03-15", "MOVIE RENTAL", 10.0, "Entertainment")
    mar_ent_spent = _rows_by_name(_get_summary(client, "2026-03"))["Entertainment"]
    assert mar_ent_spent["available"] == 0.0
    assert mar_ent_spent["remaining"] == -10.0
    assert mar_ent_spent["over"] is True
    assert mar_ent_spent["progress_pct"] == 100.0

    # 2. Net refund (actual < 0) clamps progress_pct at 0.0, and unsaved intermediate month inherits budget in rollover walk
    _set_budget(client, shop_id, "2026-01", 100.0)
    _create_tx(client, card_id, "2026-01-12", "STORE RETURN", -20.0, "Shopping")
    _create_tx(client, card_id, "2026-02-12", "JACKET", 70.0, "Shopping")

    jan_shop = _rows_by_name(_get_summary(client, "2026-01"))["Shopping"]
    assert jan_shop["actual"] == -20.0
    assert jan_shop["remaining"] == 120.0
    assert jan_shop["over"] is False
    assert jan_shop["progress_pct"] == 0.0

    # 2026-02 has no saved Shopping row, so it inherits $100 -> 120 + 100 - 70 = 150 carried into 2026-03
    mar_shop = _rows_by_name(_get_summary(client, "2026-03"))["Shopping"]
    assert mar_shop["budgeted"] == 100.0
    assert mar_shop["is_inherited"] is True
    assert mar_shop["rollover"] == 150.0
    assert mar_shop["available"] == 250.0

    # 3. Cent-exact rounding (no -0.0 or floating-point drift)
    _set_budget(client, util_id, "2026-01", 100.0)
    _create_tx(client, card_id, "2026-01-03", "UTIL A", 33.33, "Utilities")
    _create_tx(client, card_id, "2026-01-04", "UTIL B", 33.33, "Utilities")
    _create_tx(client, card_id, "2026-01-05", "UTIL C", 33.34, "Utilities")
    jan_util = _rows_by_name(_get_summary(client, "2026-01"))["Utilities"]
    assert jan_util["actual"] == 100.0
    assert jan_util["remaining"] == 0.0
    assert str(jan_util["remaining"]) == "0.0"
    assert _rows_by_name(_get_summary(client, "2026-02"))["Utilities"]["rollover"] == 0.0

    # 4. Far-future month query (9999-12) fast-forwards empty months cleanly
    far_shop = _rows_by_name(_get_summary(client, "9999-12"))["Shopping"]
    months_from_2026_03_to_9999_11 = (9999 - 2026) * 12 + (11 - 3) + 1
    assert far_shop["rollover"] == 150.0 + months_from_2026_03_to_9999_11 * 100.0

    # 5. Negative budget amount on POST /api/budgets returns 422
    neg_bgt = client.post(
        "/api/budgets",
        json={"category_id": util_id, "month": "2026-04", "amount": -10.0},
    )
    assert neg_bgt.status_code == 422, neg_bgt.text


# ---------------------------------------------------------------------------
# Criterion 4
# ---------------------------------------------------------------------------


def test_009_criterion_4_rollover_reset_lifecycle_idempotency_history_and_errors(client):
    """Criterion 4: POST /api/budgets/rollover/reset zeroes month rollover, starts next month fresh, preserves history, and validates inputs."""
    card_id = _create_account(client, "Card", "credit")

    rental_resp = client.post("/api/categories", json={"name": "Rental Income", "is_income": True})
    assert rental_resp.status_code == 200, rental_resp.text
    rental_id = rental_resp.json()["id"]

    cats_map = _categories_by_name(client)
    travel_id = cats_map["Travel"]["id"]
    income_id = cats_map["Income"]["id"]

    assert (
        client.patch(
            f"/api/budgets/rollover/{travel_id}", json={"rollover_enabled": True}
        ).status_code
        == 200
    )

    # 2026-01: $200 budget, $50 spent -> carries +$150 into 2026-02
    _set_budget(client, travel_id, "2026-01", 200.0)
    _create_tx(client, card_id, "2026-01-10", "TRAIN TICKET", 50.0, "Travel")

    # 2026-02: $200 budget, $100 spent -> carries +$250 into 2026-03
    _set_budget(client, travel_id, "2026-02", 200.0)
    _create_tx(client, card_id, "2026-02-12", "HOTEL NIGHT", 100.0, "Travel")

    # 2026-03: $200 budget, $120 spent; 2026-04: $200 budget
    _set_budget(client, travel_id, "2026-03", 200.0)
    _create_tx(client, card_id, "2026-03-14", "CAR RENTAL", 120.0, "Travel")
    _set_budget(client, travel_id, "2026-04", 200.0)

    before_reset = _rows_by_name(_get_summary(client, "2026-03"))["Travel"]
    assert before_reset["rollover"] == 250.0
    assert before_reset["rollover_reset"] is False
    assert before_reset["budgeted"] == 200.0
    assert before_reset["available"] == 450.0
    assert before_reset["remaining"] == 330.0

    # Reset rollover for Travel in 2026-03
    reset_resp = client.post(
        "/api/budgets/rollover/reset",
        json={"category_id": travel_id, "month": "2026-03"},
    )
    assert reset_resp.status_code == 200, reset_resp.text
    assert reset_resp.json() == {
        "category_id": travel_id,
        "category_name": "Travel",
        "month": "2026-03",
        "rollover_reset": True,
    }

    # 2026-03 now reports rollover == 0.0, rollover_reset is True, available == 200.0, remaining == 80.0
    mar_travel = _rows_by_name(_get_summary(client, "2026-03"))["Travel"]
    assert mar_travel["rollover"] == 0.0
    assert mar_travel["rollover_reset"] is True
    assert mar_travel["available"] == 200.0
    assert mar_travel["actual"] == 120.0
    assert mar_travel["remaining"] == 80.0

    # 2026-04 rolls forward fresh from 2026-03 (+80.0), not restoring the wiped +250.0
    apr_travel = _rows_by_name(_get_summary(client, "2026-04"))["Travel"]
    assert apr_travel["rollover"] == 80.0
    assert apr_travel["rollover_reset"] is False
    assert apr_travel["available"] == 280.0

    # 2026-02 historical rollover remains intact (+150.0)
    feb_travel = _rows_by_name(_get_summary(client, "2026-02"))["Travel"]
    assert feb_travel["rollover"] == 150.0
    assert feb_travel["rollover_reset"] is False

    # Idempotent repeat call for (travel_id, "2026-03") returns 200 and preserves figures
    repeat_resp = client.post(
        "/api/budgets/rollover/reset",
        json={"category_id": travel_id, "month": "2026-03"},
    )
    assert repeat_resp.status_code == 200, repeat_resp.text
    assert repeat_resp.json() == {
        "category_id": travel_id,
        "category_name": "Travel",
        "month": "2026-03",
        "rollover_reset": True,
    }
    assert _rows_by_name(_get_summary(client, "2026-04"))["Travel"]["rollover"] == 80.0

    # Resetting again in a later month (2026-05) preserves the earlier 2026-03 reset marker
    later_reset = client.post(
        "/api/budgets/rollover/reset",
        json={"category_id": travel_id, "month": "2026-05"},
    )
    assert later_reset.status_code == 200, later_reset.text
    assert _rows_by_name(_get_summary(client, "2026-03"))["Travel"]["rollover_reset"] is True
    assert _rows_by_name(_get_summary(client, "2026-03"))["Travel"]["rollover"] == 0.0
    assert _rows_by_name(_get_summary(client, "2026-04"))["Travel"]["rollover"] == 80.0
    assert _rows_by_name(_get_summary(client, "2026-05"))["Travel"]["rollover"] == 0.0
    assert _rows_by_name(_get_summary(client, "2026-05"))["Travel"]["rollover_reset"] is True

    # Error handling: 404 unknown category, 400 income categories, 422 invalid month
    unknown_resp = client.post(
        "/api/budgets/rollover/reset",
        json={"category_id": 999999, "month": "2026-03"},
    )
    assert unknown_resp.status_code == 404, unknown_resp.text
    assert unknown_resp.json().get("detail") == "Category not found"

    for inc_id in (income_id, rental_id):
        inc_reset = client.post(
            "/api/budgets/rollover/reset",
            json={"category_id": inc_id, "month": "2026-03"},
        )
        assert inc_reset.status_code == 400, inc_reset.text
        assert inc_reset.json().get("detail") == "Income categories cannot use budget rollover"

    for bad_month in ("2026-13", "2026-3", "March", ""):
        bad_reset = client.post(
            "/api/budgets/rollover/reset",
            json={"category_id": travel_id, "month": bad_month},
        )
        assert bad_reset.status_code == 422, (
            f"Expected 422 for {bad_month!r}, got {bad_reset.status_code}"
        )


# ---------------------------------------------------------------------------
# Criterion 5
# ---------------------------------------------------------------------------


def test_009_criterion_5_readonly_auto_inheritance_partial_edit_and_explicit_zero_stop(client):
    """Criterion 5: Read-only per-category auto-inheritance, partial edits, explicit $0 stop, and earlier month."""
    checking_id = _create_account(client, "Checking", "checking")
    _create_tx(client, checking_id, "2026-11-01", "PAYROLL", 5000.0, "Income")

    cats_map = _categories_by_name(client)
    groceries_id = cats_map["Groceries"]["id"]
    dining_id = cats_map["Dining"]["id"]
    utilities_id = cats_map["Utilities"]["id"]

    _set_budget(client, groceries_id, "2026-11", 600.0)
    _set_budget(client, dining_id, "2026-11", 200.0)
    _set_budget(client, utilities_id, "2026-11", 300.0)

    # 1. Viewing untouched 2026-12 auto-inherits 2026-11 targets without mutating DB
    dec_summary = _get_summary(client, "2026-12")
    assert dec_summary["has_saved_budgets"] is False
    assert dec_summary["inherited_from_month"] == "2026-11"
    assert dec_summary["can_copy_from_previous"] is True
    assert dec_summary["copy_source_month"] == "2026-11"
    assert dec_summary["totals"]["budgeted"] == 1100.0
    assert dec_summary["totals"]["available"] == 1100.0

    dec_rows = _rows_by_name(dec_summary)
    for name, expected_amt in (("Groceries", 600.0), ("Dining", 200.0), ("Utilities", 300.0)):
        assert dec_rows[name]["budgeted"] == expected_amt
        assert dec_rows[name]["is_inherited"] is True
        assert dec_rows[name]["inherited_from_month"] == "2026-11"

    for name, row in dec_rows.items():
        if name not in {"Groceries", "Dining", "Utilities"}:
            assert row["budgeted"] == 0.0
            assert row["is_inherited"] is False
            assert row["inherited_from_month"] is None

    # GET /api/budgets and GET /api/home remain unchanged (no rows written on GET)
    raw_budgets = client.get("/api/budgets", params={"month": "2026-12"})
    assert raw_budgets.status_code == 200, raw_budgets.text
    assert raw_budgets.json() == []

    home_dec = client.get("/api/home", params={"month": "2026-12"})
    assert home_dec.status_code == 200, home_dec.text
    assert home_dec.json()["budget"]["budgeted"] == 0
    assert home_dec.json()["budget"]["categories"] == []

    # 2. Saving Groceries: $650 in 2026-12 keeps Dining and Utilities inheriting
    _set_budget(client, groceries_id, "2026-12", 650.0)
    dec_after_edit = _get_summary(client, "2026-12")
    assert dec_after_edit["has_saved_budgets"] is True
    assert dec_after_edit["inherited_from_month"] == "2026-11"
    assert dec_after_edit["can_copy_from_previous"] is True
    assert dec_after_edit["copy_source_month"] == "2026-11"

    edit_rows = _rows_by_name(dec_after_edit)
    assert edit_rows["Groceries"]["budgeted"] == 650.0
    assert edit_rows["Groceries"]["is_inherited"] is False
    assert edit_rows["Groceries"]["inherited_from_month"] is None

    assert edit_rows["Dining"]["budgeted"] == 200.0
    assert edit_rows["Dining"]["is_inherited"] is True
    assert edit_rows["Dining"]["inherited_from_month"] == "2026-11"

    assert edit_rows["Utilities"]["budgeted"] == 300.0
    assert edit_rows["Utilities"]["is_inherited"] is True
    assert edit_rows["Utilities"]["inherited_from_month"] == "2026-11"

    # 3. Saving Dining: $0 in 2026-12 stops inheritance in both 2026-12 and 2027-01
    _set_budget(client, dining_id, "2026-12", 0.0)

    dec_after_zero = _rows_by_name(_get_summary(client, "2026-12"))
    assert dec_after_zero["Dining"]["budgeted"] == 0.0
    assert dec_after_zero["Dining"]["is_inherited"] is False
    assert dec_after_zero["Dining"]["inherited_from_month"] is None

    jan_2027_rows = _rows_by_name(_get_summary(client, "2027-01"))
    assert jan_2027_rows["Dining"]["budgeted"] == 0.0
    assert jan_2027_rows["Dining"]["is_inherited"] is False
    assert jan_2027_rows["Dining"]["inherited_from_month"] is None
    assert jan_2027_rows["Groceries"]["budgeted"] == 650.0
    assert jan_2027_rows["Groceries"]["is_inherited"] is True
    assert jan_2027_rows["Groceries"]["inherited_from_month"] == "2026-12"
    assert jan_2027_rows["Utilities"]["budgeted"] == 300.0
    assert jan_2027_rows["Utilities"]["is_inherited"] is True
    assert jan_2027_rows["Utilities"]["inherited_from_month"] == "2026-11"

    # 4. Month earlier than any saved budget (2026-10) has 0.0 and is_inherited=False everywhere
    oct_summary = _get_summary(client, "2026-10")
    assert oct_summary["has_saved_budgets"] is False
    assert oct_summary["inherited_from_month"] is None
    assert oct_summary["can_copy_from_previous"] is False
    assert oct_summary["copy_source_month"] is None
    for row in oct_summary["categories"]:
        assert row["budgeted"] == 0.0
        assert row["is_inherited"] is False
        assert row["inherited_from_month"] is None


# ---------------------------------------------------------------------------
# Criterion 6
# ---------------------------------------------------------------------------


def test_009_criterion_6a_copy_previous_default_excludes_income_and_zero(client):
    """Criterion 6 (part 1): POST /api/budgets/copy-previous copies positive non-income targets and skips Income and $0."""
    cats_map = _categories_by_name(client)
    groceries_id = cats_map["Groceries"]["id"]
    dining_id = cats_map["Dining"]["id"]
    income_id = cats_map["Income"]["id"]
    utilities_id = cats_map["Utilities"]["id"]

    _set_budget(client, groceries_id, "2026-11", 600.0)
    _set_budget(client, dining_id, "2026-11", 200.0)
    _set_budget(client, income_id, "2026-11", 5000.0)
    _set_budget(client, utilities_id, "2026-11", 0.0)

    copy_resp = client.post("/api/budgets/copy-previous", json={"month": "2026-12"})
    assert copy_resp.status_code == 200, copy_resp.text
    assert copy_resp.json() == {
        "month": "2026-12",
        "source_month": "2026-11",
        "copied_count": 2,
        "overwrite": True,
    }

    saved_dec = client.get("/api/budgets", params={"month": "2026-12"}).json()
    assert {b["category_name"]: b["amount"] for b in saved_dec} == {
        "Groceries": 600.0,
        "Dining": 200.0,
    }

    dec_summary = _get_summary(client, "2026-12")
    assert dec_summary["has_saved_budgets"] is True
    assert dec_summary["inherited_from_month"] is None
    dec_rows = _rows_by_name(dec_summary)
    assert dec_rows["Groceries"]["budgeted"] == 600.0
    assert dec_rows["Groceries"]["is_inherited"] is False
    assert dec_rows["Dining"]["budgeted"] == 200.0
    assert dec_rows["Dining"]["is_inherited"] is False
    assert dec_rows["Utilities"]["budgeted"] == 0.0
    assert dec_rows["Utilities"]["is_inherited"] is False

    # Copying across an untouched intermediate month (2027-02 with 2027-01 empty) copies effective targets
    gap_copy = client.post("/api/budgets/copy-previous", json={"month": "2027-02"})
    assert gap_copy.status_code == 200, gap_copy.text
    assert gap_copy.json() == {
        "month": "2027-02",
        "source_month": "2026-12",
        "copied_count": 2,
        "overwrite": True,
    }


def test_009_criterion_6b_copy_previous_overwrite_modes_and_errors(client):
    """Criterion 6 (part 2): overwrite=False preserves existing targets, overwrite=True replaces them, 400/422 errors."""
    cats_map = _categories_by_name(client)
    groceries_id = cats_map["Groceries"]["id"]
    dining_id = cats_map["Dining"]["id"]
    income_id = cats_map["Income"]["id"]
    utilities_id = cats_map["Utilities"]["id"]

    # Earlier month 2026-09 has ONLY Income and $0 Utilities -> 2026-10 still has no positive non-income budgets
    _set_budget(client, income_id, "2026-09", 4000.0)
    _set_budget(client, utilities_id, "2026-09", 0.0)

    _set_budget(client, groceries_id, "2026-11", 600.0)
    _set_budget(client, dining_id, "2026-11", 200.0)
    _set_budget(client, income_id, "2026-11", 5000.0)
    _set_budget(client, utilities_id, "2026-11", 0.0)

    # Pre-save Groceries: $750 in 2026-12 while Dining is unsaved in 2026-12
    _set_budget(client, groceries_id, "2026-12", 750.0)

    no_overwrite = client.post(
        "/api/budgets/copy-previous",
        json={"month": "2026-12", "overwrite": False},
    )
    assert no_overwrite.status_code == 200, no_overwrite.text
    assert no_overwrite.json() == {
        "month": "2026-12",
        "source_month": "2026-11",
        "copied_count": 1,
        "overwrite": False,
    }
    after_no_overwrite = {
        b["category_name"]: b["amount"]
        for b in client.get("/api/budgets", params={"month": "2026-12"}).json()
    }
    assert after_no_overwrite == {"Groceries": 750.0, "Dining": 200.0}

    # Calling overwrite=False again when all targets already exist writes 0 rows
    second_no_overwrite = client.post(
        "/api/budgets/copy-previous",
        json={"month": "2026-12", "overwrite": False},
    )
    assert second_no_overwrite.status_code == 200, second_no_overwrite.text
    assert second_no_overwrite.json()["copied_count"] == 0
    assert {
        b["category_name"]: b["amount"]
        for b in client.get("/api/budgets", params={"month": "2026-12"}).json()
    } == {"Groceries": 750.0, "Dining": 200.0}

    # Calling with overwrite=True updates Groceries to $600.0 with copied_count == 2
    with_overwrite = client.post(
        "/api/budgets/copy-previous",
        json={"month": "2026-12", "overwrite": True},
    )
    assert with_overwrite.status_code == 200, with_overwrite.text
    assert with_overwrite.json() == {
        "month": "2026-12",
        "source_month": "2026-11",
        "copied_count": 2,
        "overwrite": True,
    }
    after_overwrite = {
        b["category_name"]: b["amount"]
        for b in client.get("/api/budgets", params={"month": "2026-12"}).json()
    }
    assert after_overwrite == {"Groceries": 600.0, "Dining": 200.0}

    # No month before 2026-10 has any positive non-income budget -> 400
    oct_summary = _get_summary(client, "2026-10")
    assert oct_summary["can_copy_from_previous"] is False
    assert oct_summary["copy_source_month"] is None

    no_prev_resp = client.post("/api/budgets/copy-previous", json={"month": "2026-10"})
    assert no_prev_resp.status_code == 400, no_prev_resp.text
    assert no_prev_resp.json().get("detail") == "No previous month budgets found to copy"

    # Malformed or missing month returns 422
    assert client.post("/api/budgets/copy-previous", json={}).status_code == 422
    for bad_month in ("2026-13", "2026-3", "March", ""):
        bad_copy = client.post("/api/budgets/copy-previous", json={"month": bad_month})
        assert bad_copy.status_code == 422, (
            f"Expected 422 for {bad_month!r}, got {bad_copy.status_code}"
        )


# ---------------------------------------------------------------------------
# Criterion 7
# ---------------------------------------------------------------------------


def test_009_criterion_7_multicurrency_custom_categories_totals_fx_rename_income_and_delete(
    client, db_conn
):
    """Criterion 7: Multi-currency actual/rollover, exact totals, live FX update, category rename, is_income exclusion, and delete cascade."""
    fx_resp = client.put("/api/fx-rates/HKD", json={"rate_to_usd": 0.128})
    assert fx_resp.status_code == 200, fx_resp.text

    usd_checking = _create_account(client, "USD Checking", "checking", currency="USD")
    hkd_card = _create_account(client, "HKD Card", "credit", currency="HKD")

    gifts_resp = client.post("/api/categories", json={"name": "Gifts", "is_income": False})
    assert gifts_resp.status_code == 200, gifts_resp.text
    gifts_id = gifts_resp.json()["id"]

    assert (
        client.patch(
            f"/api/budgets/rollover/{gifts_id}", json={"rollover_enabled": True}
        ).status_code
        == 200
    )
    _set_budget(client, gifts_id, "2026-02", 400.0)

    # 2026-02 transactions: 1,000 HKD card charge ($128), -250 HKD card refund (-$32), -$200 USD checking outflow (+$200) -> $296
    _create_tx(client, hkd_card, "2026-02-05", "HK DEPT STORE", 1000.0, "Gifts")
    _create_tx(client, hkd_card, "2026-02-08", "HK DEPT REFUND", -250.0, "Gifts")
    _create_tx(client, usd_checking, "2026-02-12", "GIFT BOUTIQUE", -200.0, "Gifts")
    # Unbudgeted Subscriptions charge: $15.99 USD
    _create_tx(client, usd_checking, "2026-02-15", "STREAMING PLUS", -15.99, "Subscriptions")

    # 1. Verify 2026-02 actuals match /api/spending/summary and totals equal exact row sums
    feb_summary = _get_summary(client, "2026-02")
    feb_rows = _rows_by_name(feb_summary)
    assert feb_rows["Gifts"]["actual"] == 296.0
    assert feb_rows["Gifts"]["remaining"] == 104.0
    assert feb_rows["Gifts"]["over"] is False
    assert feb_rows["Gifts"]["progress_pct"] == 74.0

    assert feb_rows["Subscriptions"]["budgeted"] == 0.0
    assert feb_rows["Subscriptions"]["actual"] == 15.99
    assert feb_rows["Subscriptions"]["remaining"] == -15.99
    assert feb_rows["Subscriptions"]["over"] is False
    assert feb_rows["Subscriptions"]["progress_pct"] == 0.0

    spending_summary = client.get("/api/spending/summary", params={"month": "2026-02"}).json()
    spent_by_cat = {item["category"]: item["spent"] for item in spending_summary["by_category"]}
    assert spent_by_cat["Gifts"] == 296.0
    assert spent_by_cat["Subscriptions"] == 15.99

    totals = feb_summary["totals"]
    assert totals == {
        "budgeted": 400.0,
        "rollover": 0.0,
        "available": 400.0,
        "actual": 311.99,
        "remaining": 88.01,
        "over": False,
        "progress_pct": 78.0,
    }
    for col in ("budgeted", "rollover", "available", "actual", "remaining"):
        assert totals[col] == round(sum(r[col] for r in feb_summary["categories"]), 2)

    # 2. Verify 2026-03 inherits $400 and carries +$104 -> available == $504
    mar_summary = _get_summary(client, "2026-03")
    mar_gifts = _rows_by_name(mar_summary)["Gifts"]
    assert mar_gifts["budgeted"] == 400.0
    assert mar_gifts["is_inherited"] is True
    assert mar_gifts["rollover"] == 104.0
    assert mar_gifts["available"] == 504.0
    assert mar_summary["totals"]["budgeted"] == 400.0
    assert mar_summary["totals"]["rollover"] == 104.0
    assert mar_summary["totals"]["available"] == 504.0

    # 3. Updating HKD FX rate to 0.13 immediately updates 2026-02 actual (297.5) and 2026-03 rollover (102.5)
    fx_update = client.put("/api/fx-rates/HKD", json={"rate_to_usd": 0.13})
    assert fx_update.status_code == 200, fx_update.text

    assert _rows_by_name(_get_summary(client, "2026-02"))["Gifts"]["actual"] == 297.5
    mar_after_fx = _rows_by_name(_get_summary(client, "2026-03"))["Gifts"]
    assert mar_after_fx["rollover"] == 102.5
    assert mar_after_fx["available"] == 502.5

    # 4. Renaming "Gifts" -> "Holiday Gifts" preserves rollover_enabled, budget, and carried rollover
    rename_resp = client.patch(f"/api/categories/{gifts_id}", json={"name": "Holiday Gifts"})
    assert rename_resp.status_code == 200, rename_resp.text

    mar_after_rename = _rows_by_name(_get_summary(client, "2026-03"))
    assert "Gifts" not in mar_after_rename
    assert mar_after_rename["Holiday Gifts"]["rollover_enabled"] is True
    assert mar_after_rename["Holiday Gifts"]["budgeted"] == 400.0
    assert mar_after_rename["Holiday Gifts"]["rollover"] == 102.5
    assert mar_after_rename["Holiday Gifts"]["available"] == 502.5

    # 5. Toggling "Holiday Gifts" to is_income=True excludes it from categories and totals
    to_income = client.patch(f"/api/categories/{gifts_id}", json={"is_income": True})
    assert to_income.status_code == 200, to_income.text

    mar_after_income = _get_summary(client, "2026-03")
    assert "Holiday Gifts" not in _rows_by_name(mar_after_income)
    assert mar_after_income["totals"]["budgeted"] == 0.0
    assert mar_after_income["totals"]["rollover"] == 0.0
    assert mar_after_income["totals"]["available"] == 0.0

    feb_after_income = _get_summary(client, "2026-02")
    assert "Holiday Gifts" not in _rows_by_name(feb_after_income)
    assert feb_after_income["totals"]["actual"] == 15.99

    # 6. Deleting an unused custom category with rollover_enabled=True and a recorded reset cascades cleanly
    temp_resp = client.post("/api/categories", json={"name": "Temp Envelope", "is_income": False})
    assert temp_resp.status_code == 200, temp_resp.text
    temp_id = temp_resp.json()["id"]

    assert (
        client.patch(
            f"/api/budgets/rollover/{temp_id}", json={"rollover_enabled": True}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/budgets/rollover/reset",
            json={"category_id": temp_id, "month": "2026-03"},
        ).status_code
        == 200
    )

    reset_count_before = db_conn.execute(
        "SELECT COUNT(*) FROM budget_rollover_resets WHERE category_id = ?",
        (temp_id,),
    ).fetchone()[0]
    assert reset_count_before == 1

    del_resp = client.delete(f"/api/categories/{temp_id}")
    assert del_resp.status_code == 200, del_resp.text
    assert del_resp.json() == {"status": "ok"}

    reset_count_after = db_conn.execute(
        "SELECT COUNT(*) FROM budget_rollover_resets WHERE category_id = ?",
        (temp_id,),
    ).fetchone()[0]
    assert reset_count_after == 0
    assert "Temp Envelope" not in _rows_by_name(_get_summary(client, "2026-03"))


# ---------------------------------------------------------------------------
# Criterion 8
# ---------------------------------------------------------------------------


def _downgrade_to_pre_009_schema(db_file: Path) -> None:
    """Rewrite a SQLite DB into a pre-009 schema (categories without rollover_enabled, no budget_rollover_resets)."""
    with closing(sqlite3.connect(str(db_file))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DROP TABLE IF EXISTS budget_rollover_resets")
        conn.execute(
            """CREATE TABLE categories_pre_009 (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                is_income INTEGER NOT NULL DEFAULT 0
            )"""
        )
        conn.execute(
            "INSERT INTO categories_pre_009 (id, name, is_income) "
            "SELECT id, name, is_income FROM categories"
        )
        conn.execute("DROP TABLE categories")
        conn.execute("ALTER TABLE categories_pre_009 RENAME TO categories")
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def test_009_criterion_8a_legacy_pre_009_migration_via_init_db_and_restore(
    client, test_db, tmp_path
):
    """Criterion 8 (part 1): Pre-009 DBs migrate via POST /api/restore and direct init_db(seed_users=False)."""
    gifts_resp = client.post("/api/categories", json={"name": "Gifts", "is_income": False})
    assert gifts_resp.status_code == 200, gifts_resp.text

    cats_map = _categories_by_name(client)
    travel_id = cats_map["Travel"]["id"]
    groceries_id = cats_map["Groceries"]["id"]
    _set_budget(client, groceries_id, "2026-03", 500.0)

    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200, backup_resp.text

    legacy_path = tmp_path / "legacy_pre_009.db"
    legacy_path.write_bytes(backup_resp.content)
    _downgrade_to_pre_009_schema(legacy_path)

    with closing(sqlite3.connect(str(legacy_path))) as check_conn:
        pre_cols = [r[1] for r in check_conn.execute("PRAGMA table_info(categories)").fetchall()]
        pre_tables = {
            r[0]
            for r in check_conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    assert pre_cols == ["id", "name", "is_income"]
    assert "budget_rollover_resets" not in pre_tables

    # 1. Restoring pre-009 DB via POST /api/restore migrates schema and keeps categories & budgets intact
    restore_legacy = client.post(
        "/api/restore",
        files={"file": ("legacy_pre_009.db", legacy_path.read_bytes(), "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert restore_legacy.status_code == 200, restore_legacy.text

    with closing(sqlite3.connect(str(test_db))) as after_restore_conn:
        cols = {
            r[1] for r in after_restore_conn.execute("PRAGMA table_info(categories)").fetchall()
        }
        tables = {
            r[0]
            for r in after_restore_conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "rollover_enabled" in cols
        assert "budget_rollover_resets" in tables
        flags = {
            r[0]
            for r in after_restore_conn.execute(
                "SELECT rollover_enabled FROM categories"
            ).fetchall()
        }
    assert flags == {0}

    legacy_summary = _rows_by_name(_get_summary(client, "2026-03"))
    assert "Gifts" in legacy_summary
    assert legacy_summary["Gifts"]["rollover_enabled"] is False
    assert legacy_summary["Groceries"]["budgeted"] == 500.0

    # 2. Direct init_db(seed_users=False) on a downgraded pre-009 DB migrates cleanly and is idempotent
    _downgrade_to_pre_009_schema(Path(test_db))
    database.init_db(seed_users=False)

    with closing(sqlite3.connect(str(test_db))) as direct_conn:
        direct_cols = {
            r[1] for r in direct_conn.execute("PRAGMA table_info(categories)").fetchall()
        }
        direct_tables = {
            r[0]
            for r in direct_conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert "rollover_enabled" in direct_cols
        assert "budget_rollover_resets" in direct_tables
        direct_flags = {
            r[0] for r in direct_conn.execute("SELECT rollover_enabled FROM categories").fetchall()
        }
    assert direct_flags == {0}

    direct_summary = _rows_by_name(_get_summary(client, "2026-03"))
    assert "Gifts" in direct_summary
    assert direct_summary["Groceries"]["budgeted"] == 500.0

    # Re-running init_db(seed_users=False) after enabling rollover preserves rollover_enabled=True
    assert (
        client.patch(
            f"/api/budgets/rollover/{travel_id}", json={"rollover_enabled": True}
        ).status_code
        == 200
    )
    database.init_db(seed_users=False)
    assert _rows_by_name(_get_summary(client, "2026-03"))["Travel"]["rollover_enabled"] is True


def test_009_criterion_8b_backup_restore_roundtrip_preserves_rollover_and_resets(client, test_db):
    """Criterion 8 (part 2): GET /api/backup + POST /api/restore preserves rollover_enabled flags and resets."""
    card_id = _create_account(client, "Card", "credit")

    gifts_resp = client.post("/api/categories", json={"name": "Gifts", "is_income": False})
    assert gifts_resp.status_code == 200, gifts_resp.text
    gifts_id = gifts_resp.json()["id"]

    cats_map = _categories_by_name(client)
    travel_id = cats_map["Travel"]["id"]
    groceries_id = cats_map["Groceries"]["id"]

    assert (
        client.patch(
            f"/api/budgets/rollover/{travel_id}", json={"rollover_enabled": True}
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/budgets/rollover/{gifts_id}", json={"rollover_enabled": True}
        ).status_code
        == 200
    )
    _set_budget(client, travel_id, "2026-02", 200.0)
    _create_tx(client, card_id, "2026-02-10", "FLIGHT", 50.0, "Travel")
    _set_budget(client, gifts_id, "2026-02", 150.0)
    _create_tx(client, card_id, "2026-02-14", "FLOWERS", 40.0, "Gifts")
    _set_budget(client, groceries_id, "2026-03", 500.0)
    assert (
        client.post(
            "/api/budgets/rollover/reset",
            json={"category_id": travel_id, "month": "2026-03"},
        ).status_code
        == 200
    )

    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200, backup_resp.text
    full_backup_bytes = backup_resp.content

    # Mutate both rollover_enabled flags and clear budget_rollover_resets before restoring
    assert (
        client.patch(
            f"/api/budgets/rollover/{travel_id}", json={"rollover_enabled": False}
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/budgets/rollover/{gifts_id}", json={"rollover_enabled": False}
        ).status_code
        == 200
    )
    with closing(sqlite3.connect(str(test_db))) as mutate_conn:
        mutate_conn.execute("DELETE FROM budget_rollover_resets")
        mutate_conn.commit()

    mutated_rows = _rows_by_name(_get_summary(client, "2026-03"))
    assert mutated_rows["Travel"]["rollover_enabled"] is False
    assert mutated_rows["Travel"]["rollover_reset"] is False
    assert mutated_rows["Gifts"]["rollover_enabled"] is False

    restore_full = client.post(
        "/api/restore",
        files={"file": ("backup_009.db", full_backup_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert restore_full.status_code == 200, restore_full.text

    restored_rows = _rows_by_name(_get_summary(client, "2026-03"))
    assert restored_rows["Travel"]["rollover_enabled"] is True
    assert restored_rows["Travel"]["rollover_reset"] is True
    assert restored_rows["Travel"]["rollover"] == 0.0
    assert restored_rows["Gifts"]["rollover_enabled"] is True
    assert restored_rows["Gifts"]["rollover"] == 110.0
    assert restored_rows["Groceries"]["budgeted"] == 500.0
