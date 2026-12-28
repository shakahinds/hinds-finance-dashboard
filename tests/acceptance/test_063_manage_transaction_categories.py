"""Acceptance tests for Spec 063: Add and manage transaction categories from the dashboard.

Covers API acceptance criteria 1-8 from specs/063-manage-transaction-categories.md
through the HTTP API client fixture.
"""

from __future__ import annotations

import csv
import io
from datetime import date

import pytest

EXPECTED_DEFAULT_CATEGORIES = (
    "Dining",
    "Entertainment",
    "Fees/Interest",
    "Groceries",
    "Healthcare",
    "Income",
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


def _previous_calendar_month() -> str:
    today = date.today()
    if today.month == 1:
        return f"{today.year - 1:04d}-12"
    return f"{today.year:04d}-{today.month - 1:02d}"


def _create_account(client, name: str, acct_type: str) -> int:
    resp = client.post("/api/accounts", json={"name": name, "type": acct_type})
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]


def _create_transaction(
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
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_063_criterion_1_defaults_nocase_sort_and_auth_guard(client):
    """Criterion 1: 15 defaults with is_default, COLLATE NOCASE ordering, and 401 when signed out."""
    resp = client.get("/api/categories")
    assert resp.status_code == 200, resp.text
    rows = resp.json()

    assert len(rows) == 15
    expected_sorted = sorted(EXPECTED_DEFAULT_CATEGORIES, key=lambda s: (s.lower(), s))
    assert [r["name"] for r in rows] == expected_sorted

    for item in rows:
        assert set(item.keys()) == {"id", "name", "is_income", "is_default"}
        assert type(item["id"]) is int and item["id"] > 0
        assert type(item["name"]) is str
        assert type(item["is_income"]) is bool
        assert item["is_income"] is (item["name"] == "Income")
        assert item["is_default"] is True

    create_resp = client.post(
        "/api/categories",
        json={"name": "eBay Sales", "is_income": True},
    )
    assert create_resp.status_code == 200, create_resp.text
    ebay = create_resp.json()
    ebay_id = ebay["id"]
    assert ebay["is_default"] is False
    assert ebay["is_income"] is True

    after_rows = client.get("/api/categories").json()
    assert len(after_rows) == 16
    names = [r["name"] for r in after_rows]
    assert names == sorted(names, key=lambda s: (s.lower(), s))
    assert names.index("Dining") < names.index("eBay Sales") < names.index("Entertainment")

    ebay_entry = next(r for r in after_rows if r["id"] == ebay_id)
    assert ebay_entry == {
        "id": ebay_id,
        "name": "eBay Sales",
        "is_income": True,
        "is_default": False,
    }

    client.cookies.clear()
    assert client.get("/api/categories").status_code == 401
    assert client.post("/api/categories", json={"name": "Unauthorized"}).status_code == 401
    assert client.patch(f"/api/categories/{ebay_id}", json={"name": "Hacked"}).status_code == 401
    assert client.delete(f"/api/categories/{ebay_id}").status_code == 401

    login_resp = client.post(
        "/api/auth/login",
        json={"username": "shaka", "password": "test-pin-1234"},
    )
    assert login_resp.status_code == 200, login_resp.text
    final_names = [r["name"] for r in client.get("/api/categories").json()]
    assert "eBay Sales" in final_names
    assert "Unauthorized" not in final_names
    assert "Hacked" not in final_names


def test_063_criterion_2_create_valid_categories_trim_defaults_and_special_chars(client):
    """Criterion 2: POST /api/categories trims whitespace, defaults is_income=False, keeps special chars."""
    r_income = client.post(
        "/api/categories",
        json={"name": "  Rental Income  ", "is_income": True},
    )
    assert r_income.status_code == 200, r_income.text
    rental = r_income.json()
    assert type(rental["id"]) is int and rental["id"] > 0
    assert rental["name"] == "Rental Income"
    assert rental["is_income"] is True
    assert rental["is_default"] is False

    cats_after_rental = client.get("/api/categories").json()
    assert rental in cats_after_rental

    r_pet = client.post("/api/categories", json={"name": "Pet Care"})
    assert r_pet.status_code == 200, r_pet.text
    pet = r_pet.json()
    assert type(pet["id"]) is int and pet["id"] > 0
    assert pet["name"] == "Pet Care"
    assert pet["is_income"] is False
    assert pet["is_default"] is False

    r_special = client.post(
        "/api/categories",
        json={"name": "  O'Brien & Co <Misc>  ", "is_income": False},
    )
    assert r_special.status_code == 200, r_special.text
    special = r_special.json()
    assert special["name"] == "O'Brien & Co <Misc>"
    assert special["is_income"] is False
    assert special["is_default"] is False

    max_len_name = "C" * 80
    r_max = client.post("/api/categories", json={"name": max_len_name})
    assert r_max.status_code == 200, r_max.text
    assert r_max.json()["name"] == max_len_name

    all_by_id = {c["id"]: c for c in client.get("/api/categories").json()}
    assert all_by_id[pet["id"]]["name"] == "Pet Care"
    assert all_by_id[special["id"]]["name"] == "O'Brien & Co <Misc>"
    assert all_by_id[r_max.json()["id"]]["name"] == max_len_name


@pytest.mark.parametrize(
    "bad_name",
    [
        "",
        "   ",
        "Bad\nName",
        "Bad\tName",
        "Bad\rName",
        "Bad\x00Name",
        "Bad\x7fName",
        "a" * 81,
    ],
)
def test_063_criterion_3a_create_rejects_invalid_names_with_422(client, bad_name):
    """Criterion 3 (invalid names): empty, whitespace, control chars, or >80 chars return 422."""
    before = client.get("/api/categories").json()
    resp = client.post("/api/categories", json={"name": bad_name, "is_income": False})
    assert resp.status_code == 422, resp.text
    detail = resp.json().get("detail")
    assert isinstance(detail, str) and len(detail.strip()) > 0
    assert client.get("/api/categories").json() == before


def test_063_criterion_3b_create_rejects_duplicates_case_insensitively_with_400(client):
    """Criterion 3 (duplicates): exact, case-different, or whitespace-padded duplicates return 400."""
    seed_resp = client.post(
        "/api/categories",
        json={"name": "Rental Income", "is_income": True},
    )
    assert seed_resp.status_code == 200, seed_resp.text
    before = client.get("/api/categories").json()

    for dup_name in (
        "Income",
        "Rental Income",
        "income",
        "RENTAL INCOME",
        "groceries",
        "  groceries  ",
        "  rental income  ",
    ):
        resp = client.post("/api/categories", json={"name": dup_name, "is_income": False})
        assert resp.status_code == 400, f"Expected 400 for {dup_name!r}, got {resp.status_code}"
        assert resp.json().get("detail") == "Category name already exists"
        assert client.get("/api/categories").json() == before


def test_063_criterion_4_rename_updates_transactions_budgets_rules_and_casing(client):
    """Criterion 4: PATCH rename trims and updates transactions, budgets, rules, and case-only renames."""
    checking_id = _create_account(client, "Checking", "checking")

    cat_resp = client.post(
        "/api/categories",
        json={"name": "Rental Income", "is_income": True},
    )
    assert cat_resp.status_code == 200, cat_resp.text
    cat_id = cat_resp.json()["id"]

    tx1 = _create_transaction(
        client, checking_id, "2026-03-02", "UNIT A RENT", 1800.0, "Rental Income"
    )
    tx2 = _create_transaction(
        client, checking_id, "2026-03-05", "UNIT B RENT", 1400.0, "Rental Income"
    )
    control_tx = _create_transaction(
        client, checking_id, "2026-03-06", "CORNER GROCER", -45.0, "Groceries"
    )

    bgt_resp = client.post(
        "/api/budgets",
        json={"category_id": cat_id, "month": "2026-03", "amount": 3000.0},
    )
    assert bgt_resp.status_code == 200, bgt_resp.text

    rule_resp = client.post(
        "/api/category-rules",
        json={"keyword": "TENANT ZELLE", "category_id": cat_id},
    )
    assert rule_resp.status_code == 200, rule_resp.text

    patch_resp = client.patch(
        f"/api/categories/{cat_id}",
        json={"name": "  Property Rent  "},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    assert patch_resp.json() == {
        "id": cat_id,
        "name": "Property Rent",
        "is_income": True,
        "is_default": False,
    }

    renamed_txs = client.get("/api/transactions", params={"category": "Property Rent"}).json()
    assert {t["id"] for t in renamed_txs} == {tx1["id"], tx2["id"]}
    assert all(t["category"] == "Property Rent" for t in renamed_txs)
    assert client.get("/api/transactions", params={"category": "Rental Income"}).json() == []

    groc_txs = client.get("/api/transactions", params={"category": "Groceries"}).json()
    assert [t["id"] for t in groc_txs] == [control_tx["id"]]

    budgets = client.get("/api/budgets", params={"month": "2026-03"}).json()
    cat_budget = next(b for b in budgets if b["category_id"] == cat_id)
    assert cat_budget["category_name"] == "Property Rent"

    auto_tx = _create_transaction(client, checking_id, "2026-03-20", "TENANT ZELLE MARCH", 950.0)
    assert auto_tx["category"] == "Property Rent"

    case_resp = client.patch(
        f"/api/categories/{cat_id}",
        json={"name": "PROPERTY RENT"},
    )
    assert case_resp.status_code == 200, case_resp.text
    assert case_resp.json() == {
        "id": cat_id,
        "name": "PROPERTY RENT",
        "is_income": True,
        "is_default": False,
    }

    upper_txs = client.get("/api/transactions", params={"category": "PROPERTY RENT"}).json()
    assert {t["id"] for t in upper_txs} == {tx1["id"], tx2["id"], auto_tx["id"]}
    assert all(t["category"] == "PROPERTY RENT" for t in upper_txs)
    assert client.get("/api/transactions", params={"category": "Property Rent"}).json() == []


def test_063_criterion_5_patch_validation_duplicates_defaults_and_not_found(client):
    """Criterion 5: PATCH rejects invalid inputs (422), duplicates (400), defaults (400), missing (404)."""
    checking_id = _create_account(client, "Checking", "checking")

    pet_resp = client.post("/api/categories", json={"name": "Pet Care", "is_income": False})
    assert pet_resp.status_code == 200, pet_resp.text
    pet_id = pet_resp.json()["id"]

    side_resp = client.post("/api/categories", json={"name": "Side Gig", "is_income": True})
    assert side_resp.status_code == 200, side_resp.text

    pet_tx = _create_transaction(
        client, checking_id, "2026-03-10", "VET CLINIC", -120.0, "Pet Care"
    )

    invalid_payloads = [
        {"name": ""},
        {"name": "   "},
        {"name": None},
        {"name": "Bad\nName"},
        {"name": "Bad\tName"},
        {"name": "Bad\rName"},
        {"name": "Bad\x7fName"},
        {"name": "p" * 81},
        {"is_income": None},
        {"name": "Valid Rename", "is_income": None},
    ]
    for payload in invalid_payloads:
        resp = client.patch(f"/api/categories/{pet_id}", json=payload)
        assert resp.status_code == 422, f"Expected 422 for {payload!r}, got {resp.status_code}"
        cats_by_id = {c["id"]: c for c in client.get("/api/categories").json()}
        assert cats_by_id[pet_id]["name"] == "Pet Care"
        assert cats_by_id[pet_id]["is_income"] is False
        tx_rows = client.get("/api/transactions", params={"category": "Pet Care"}).json()
        assert [t["id"] for t in tx_rows] == [pet_tx["id"]]

    for dup_name in ("income", "Groceries", "SIDE GIG", "  side gig  "):
        resp = client.patch(
            f"/api/categories/{pet_id}",
            json={"name": dup_name, "is_income": True},
        )
        assert resp.status_code == 400, f"Expected 400 for {dup_name!r}, got {resp.status_code}"
        assert resp.json().get("detail") == "Category name already exists"
        cats_by_id = {c["id"]: c for c in client.get("/api/categories").json()}
        assert cats_by_id[pet_id]["name"] == "Pet Care"
        assert cats_by_id[pet_id]["is_income"] is False
        tx_rows = client.get("/api/transactions", params={"category": "Pet Care"}).json()
        assert [t["id"] for t in tx_rows] == [pet_tx["id"]]

    cats_by_name = {c["name"]: c for c in client.get("/api/categories").json()}
    for default_name in EXPECTED_DEFAULT_CATEGORIES:
        default_id = cats_by_name[default_name]["id"]
        for payload in (
            {"name": f"Custom {default_name}"},
            {"is_income": not cats_by_name[default_name]["is_income"]},
        ):
            resp = client.patch(f"/api/categories/{default_id}", json=payload)
            assert resp.status_code == 400, resp.text
            assert resp.json().get("detail") == "Default categories cannot be modified"

    missing_resp = client.patch("/api/categories/999999", json={"name": "Ghost"})
    assert missing_resp.status_code == 404


def test_063_criterion_6_delete_unused_zero_budget_referential_guards_defaults_and_404(client):
    """Criterion 6: DELETE removes unused/zero-budget custom categories and guards references/defaults."""
    checking_id = _create_account(client, "Checking", "checking")

    # 1. Unused custom category succeeds.
    temp_id = client.post(
        "/api/categories", json={"name": "Temp Category", "is_income": False}
    ).json()["id"]
    del_temp = client.delete(f"/api/categories/{temp_id}")
    assert del_temp.status_code == 200, del_temp.text
    assert del_temp.json() == {"status": "ok"}
    assert "Temp Category" not in {c["name"] for c in client.get("/api/categories").json()}

    # 2. Custom category with only a $0.00 budget row succeeds and cascades out the budget row.
    zero_bgt_id = client.post(
        "/api/categories", json={"name": "Zero Budget Cat", "is_income": False}
    ).json()["id"]
    bgt_zero_resp = client.post(
        "/api/budgets",
        json={"category_id": zero_bgt_id, "month": "2026-03", "amount": 0},
    )
    assert bgt_zero_resp.status_code == 200, bgt_zero_resp.text
    assert any(
        b["category_id"] == zero_bgt_id
        for b in client.get("/api/budgets", params={"month": "2026-03"}).json()
    )

    del_zero = client.delete(f"/api/categories/{zero_bgt_id}")
    assert del_zero.status_code == 200, del_zero.text
    assert del_zero.json() == {"status": "ok"}
    assert "Zero Budget Cat" not in {c["name"] for c in client.get("/api/categories").json()}
    assert all(
        b["category_id"] != zero_bgt_id
        for b in client.get("/api/budgets", params={"month": "2026-03"}).json()
    )

    # 3. Custom category referenced by transactions returns 400 naming count and entity.
    tx_cat_id = client.post(
        "/api/categories", json={"name": "Used By Tx", "is_income": False}
    ).json()["id"]
    _create_transaction(client, checking_id, "2026-03-04", "PET STORE 1", -30.0, "Used By Tx")
    _create_transaction(client, checking_id, "2026-03-05", "PET STORE 2", -45.0, "Used By Tx")

    del_tx_cat = client.delete(f"/api/categories/{tx_cat_id}")
    assert del_tx_cat.status_code == 400
    tx_detail = del_tx_cat.json().get("detail", "")
    assert tx_detail.startswith("Cannot delete:")
    assert "2" in tx_detail and "transaction" in tx_detail.lower()
    assert "Used By Tx" in {c["name"] for c in client.get("/api/categories").json()}

    # 4. Custom category referenced by a positive budget returns 400 until cleared to $0.00.
    pos_bgt_id = client.post(
        "/api/categories", json={"name": "Used By Budget", "is_income": False}
    ).json()["id"]
    client.post(
        "/api/budgets",
        json={"category_id": pos_bgt_id, "month": "2026-03", "amount": 125.0},
    )

    del_pos_bgt = client.delete(f"/api/categories/{pos_bgt_id}")
    assert del_pos_bgt.status_code == 400
    bgt_detail = del_pos_bgt.json().get("detail", "")
    assert bgt_detail.startswith("Cannot delete:")
    assert "1" in bgt_detail and "budget" in bgt_detail.lower()
    assert "Used By Budget" in {c["name"] for c in client.get("/api/categories").json()}

    client.post(
        "/api/budgets",
        json={"category_id": pos_bgt_id, "month": "2026-03", "amount": 0.0},
    )
    del_cleared_bgt = client.delete(f"/api/categories/{pos_bgt_id}")
    assert del_cleared_bgt.status_code == 200, del_cleared_bgt.text
    assert del_cleared_bgt.json() == {"status": "ok"}

    # 5. Custom category referenced by a category rule returns 400 naming count and entity.
    rule_cat_id = client.post(
        "/api/categories", json={"name": "Used By Rule", "is_income": False}
    ).json()["id"]
    client.post("/api/category-rules", json={"keyword": "CHEWY", "category_id": rule_cat_id})

    del_rule_cat = client.delete(f"/api/categories/{rule_cat_id}")
    assert del_rule_cat.status_code == 400
    rule_detail = del_rule_cat.json().get("detail", "")
    assert rule_detail.startswith("Cannot delete:")
    assert "1" in rule_detail and "rule" in rule_detail.lower()
    assert "Used By Rule" in {c["name"] for c in client.get("/api/categories").json()}

    # 6. Default categories cannot be deleted.
    cats_by_name = {c["name"]: c for c in client.get("/api/categories").json()}
    for default_name in EXPECTED_DEFAULT_CATEGORIES:
        default_id = cats_by_name[default_name]["id"]
        del_default = client.delete(f"/api/categories/{default_id}")
        assert del_default.status_code == 400
        assert del_default.json().get("detail") == "Default categories cannot be deleted"

    # 7. Non-existent category returns 404.
    assert client.delete("/api/categories/999999").status_code == 404


def test_063_criterion_7_custom_income_end_to_end_across_dashboard_endpoints(client):
    """Criterion 7: Custom income category counts as income across cashflow, txns, export, home, baseline."""
    checking_id = _create_account(client, "Checking", "checking")
    savings_id = _create_account(client, "Savings", "savings")
    card_id = _create_account(client, "Credit Card", "credit")

    ach_tx = _create_transaction(
        client, checking_id, "2026-03-10", "TENANT ACH DEPOSIT", 2200.0, "Uncategorized"
    )
    payroll_tx = _create_transaction(
        client, checking_id, "2026-03-01", "ACME PAYROLL", 6000.0, "Income"
    )
    savings_tx = _create_transaction(
        client, savings_id, "2026-03-15", "SIDE SAVINGS DEPOSIT", 150.0, "Uncategorized"
    )
    groceries_tx = _create_transaction(
        client, card_id, "2026-03-12", "FRESH MARKET", 85.0, "Groceries"
    )

    rental_resp = client.post(
        "/api/categories",
        json={"name": "Rental Income", "is_income": True},
    )
    assert rental_resp.status_code == 200, rental_resp.text
    rental_cat = rental_resp.json()

    for tx_id in (ach_tx["id"], savings_tx["id"]):
        patch_tx = client.patch(
            f"/api/transactions/{tx_id}",
            json={"category": "Rental Income"},
        )
        assert patch_tx.status_code == 200, patch_tx.text

    # Cash Flow summary & drill-down
    cf = client.get("/api/cashflow", params={"month": "2026-03"}).json()
    assert cf["months"][-1]["month"] == "2026-03"
    assert cf["months"][-1]["income"] == 8350.0
    assert cf["months"][-1]["spending"] == 85.0
    assert {"category": "Rental Income", "amount": 2350.0, "count": 2} in cf["categories"]["income"]
    assert {"category": "Income", "amount": 6000.0, "count": 1} in cf["categories"]["income"]
    assert "Rental Income" not in [c["category"] for c in cf["categories"]["spending"]]

    cf_txs = client.get(
        "/api/cashflow/transactions",
        params={"month": "2026-03", "kind": "income", "category": "Rental Income"},
    )
    assert cf_txs.status_code == 200, cf_txs.text
    cf_txs_body = cf_txs.json()
    assert cf_txs_body["total"] == 2350.0
    assert {t["id"] for t in cf_txs_body["transactions"]} == {ach_tx["id"], savings_tx["id"]}

    # Transactions type filtering & CSV export
    inc_txs = client.get("/api/transactions", params={"month": "2026-03", "type": "income"}).json()
    assert {t["id"] for t in inc_txs} == {payroll_tx["id"], ach_tx["id"], savings_tx["id"]}

    spend_txs = client.get(
        "/api/transactions", params={"month": "2026-03", "type": "spending"}
    ).json()
    assert [t["id"] for t in spend_txs] == [groceries_tx["id"]]

    csv_resp = client.get("/api/transactions/export", params={"month": "2026-03", "type": "income"})
    assert csv_resp.status_code == 200, csv_resp.text
    csv_rows = list(csv.DictReader(io.StringIO(csv_resp.text, newline="")))
    assert len(csv_rows) == 3
    rental_csv_rows = [r for r in csv_rows if r["category"] == "Rental Income"]
    assert len(rental_csv_rows) == 2
    assert all(r["type"] == "income" for r in rental_csv_rows)

    # Home overview (including budget exclusion even if a budget row is saved for Rental Income)
    cats_by_name = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    client.post(
        "/api/budgets",
        json={"category_id": rental_cat["id"], "month": "2026-03", "amount": 2000.0},
    )
    client.post(
        "/api/budgets",
        json={"category_id": cats_by_name["Groceries"], "month": "2026-03", "amount": 200.0},
    )

    home = client.get("/api/home", params={"month": "2026-03"}).json()
    assert home["cash_flow"]["income"] == 8350.0
    assert home["cash_flow"]["spending"] == 85.0
    assert all(item["kind"] != "uncategorized_transactions" for item in home["attention"])
    assert [c["category"] for c in home["budget"]["categories"]] == ["Groceries"]

    # Spending baseline (when 2026-03 is in the 12-month window, plus guaranteed in-window check)
    baseline = client.get("/api/spending/baseline").json()
    assert "Rental Income" not in [c["category"] for c in baseline["by_category"]]
    if baseline["window_start"] <= "2026-03" <= baseline["window_end"]:
        march_entry = next(m for m in baseline["months"] if m["month"] == "2026-03")
        assert march_entry["total"] == 85.0
    else:
        recent_month = _previous_calendar_month()
        _create_transaction(
            client, checking_id, f"{recent_month}-10", "RECENT RENT", 2200.0, "Rental Income"
        )
        _create_transaction(
            client, card_id, f"{recent_month}-12", "RECENT GROCERIES", 85.0, "Groceries"
        )
        recent_baseline = client.get("/api/spending/baseline").json()
        assert "Rental Income" not in [c["category"] for c in recent_baseline["by_category"]]
        recent_entry = next(m for m in recent_baseline["months"] if m["month"] == recent_month)
        assert recent_entry["total"] == 85.0

    # New CategoryOut contract on custom category
    assert rental_cat.get("is_default") is False


def test_063_criterion_8_toggle_is_income_updates_cashflow_home_transactions_and_spending(client):
    """Criterion 8: Toggling is_income via PATCH immediately updates income/spending/budget views."""
    checking_id = _create_account(client, "Checking", "checking")
    card_id = _create_account(client, "Credit Card", "credit")

    # Part A: Side Income created as expense, toggled to income, then back to expense.
    side_resp = client.post("/api/categories", json={"name": "Side Income", "is_income": False})
    assert side_resp.status_code == 200, side_resp.text
    side_id = side_resp.json()["id"]

    side_tx = _create_transaction(
        client, checking_id, "2026-03-10", "CLIENT RETAINER", 2200.0, "Side Income"
    )

    assert (
        client.get("/api/cashflow", params={"month": "2026-03"}).json()["months"][-1]["income"]
        == 0.0
    )
    assert client.get("/api/home", params={"month": "2026-03"}).json()["cash_flow"]["income"] == 0.0
    assert (
        client.get("/api/transactions", params={"month": "2026-03", "type": "income"}).json() == []
    )

    toggle_on = client.patch(f"/api/categories/{side_id}", json={"is_income": True})
    assert toggle_on.status_code == 200, toggle_on.text
    assert toggle_on.json() == {
        "id": side_id,
        "name": "Side Income",
        "is_income": True,
        "is_default": False,
    }

    cf_on = client.get("/api/cashflow", params={"month": "2026-03"}).json()
    assert cf_on["months"][-1]["income"] == 2200.0
    assert {"category": "Side Income", "amount": 2200.0, "count": 1} in cf_on["categories"][
        "income"
    ]
    assert (
        client.get("/api/home", params={"month": "2026-03"}).json()["cash_flow"]["income"] == 2200.0
    )
    inc_rows = client.get("/api/transactions", params={"month": "2026-03", "type": "income"}).json()
    assert [t["id"] for t in inc_rows] == [side_tx["id"]]

    toggle_off = client.patch(f"/api/categories/{side_id}", json={"is_income": False})
    assert toggle_off.status_code == 200, toggle_off.text
    assert toggle_off.json()["is_income"] is False

    cf_off = client.get("/api/cashflow", params={"month": "2026-03"}).json()
    assert cf_off["months"][-1]["income"] == 0.0
    assert "Side Income" not in [c["category"] for c in cf_off["categories"]["income"]]
    assert client.get("/api/home", params={"month": "2026-03"}).json()["cash_flow"]["income"] == 0.0
    assert (
        client.get("/api/transactions", params={"month": "2026-03", "type": "income"}).json() == []
    )

    # Part B: Pet Care created as expense with credit card charge + budget, then toggled to income.
    pet_resp = client.post("/api/categories", json={"name": "Pet Care", "is_income": False})
    assert pet_resp.status_code == 200, pet_resp.text
    pet_id = pet_resp.json()["id"]

    _create_transaction(client, card_id, "2026-03-14", "HAPPY PAWS VET", 85.0, "Pet Care")
    client.post(
        "/api/budgets",
        json={"category_id": pet_id, "month": "2026-03", "amount": 100.0},
    )

    summary_before = client.get("/api/spending/summary", params={"month": "2026-03"}).json()
    pet_summary = next(c for c in summary_before["by_category"] if c["category"] == "Pet Care")
    assert pet_summary["spent"] == 85.0

    home_before = client.get("/api/home", params={"month": "2026-03"}).json()
    assert {"category": "Pet Care", "budget": 100.0, "spent": 85.0, "over": False} in home_before[
        "budget"
    ]["categories"]
    cf_before = client.get("/api/cashflow", params={"month": "2026-03"}).json()
    assert cf_before["months"][-1]["spending"] == 85.0

    pet_to_income = client.patch(f"/api/categories/{pet_id}", json={"is_income": True})
    assert pet_to_income.status_code == 200, pet_to_income.text
    assert pet_to_income.json()["is_income"] is True

    home_after = client.get("/api/home", params={"month": "2026-03"}).json()
    assert "Pet Care" not in [c["category"] for c in home_after["budget"]["categories"]]
    assert home_after["cash_flow"]["spending"] == 0.0

    cf_after = client.get("/api/cashflow", params={"month": "2026-03"}).json()
    assert cf_after["months"][-1]["spending"] == 0.0
    assert "Pet Care" not in [c["category"] for c in cf_after["categories"]["spending"]]

    # Combined rename + is_income update in one PATCH (matching Manage Categories Save payload).
    both_resp = client.patch(
        f"/api/categories/{side_id}",
        json={"name": "  Consulting Income  ", "is_income": True},
    )
    assert both_resp.status_code == 200, both_resp.text
    assert both_resp.json() == {
        "id": side_id,
        "name": "Consulting Income",
        "is_income": True,
        "is_default": False,
    }
    cf_both = client.get("/api/cashflow", params={"month": "2026-03"}).json()
    assert cf_both["months"][-1]["income"] == 2200.0
    assert {"category": "Consulting Income", "amount": 2200.0, "count": 1} in cf_both["categories"][
        "income"
    ]
