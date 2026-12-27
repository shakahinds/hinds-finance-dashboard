"""Acceptance tests for Spec 019: Transaction search, filters, and CSV export.

Covers API acceptance criteria 1-12 from specs/019-transaction-search-filters-and-c.md
strictly through the HTTP client fixture.
"""

from __future__ import annotations

import csv
import io
import re
from datetime import date

import pytest


def _previous_calendar_month(today: date | None = None) -> str:
    """Return L (YYYY-MM for the calendar month before today)."""
    d = today or date.today()
    if d.month == 1:
        return f"{d.year - 1:04d}-12"
    return f"{d.year:04d}-{d.month - 1:02d}"


def _parse_csv_rows(csv_text: str) -> tuple[list[str] | None, list[dict[str, str]]]:
    """Parse RFC-4180 CSV text preserving embedded CR/LF characters."""
    reader = csv.DictReader(io.StringIO(csv_text, newline=""))
    rows = list(reader)
    return list(reader.fieldnames) if reader.fieldnames is not None else None, rows


SEARCH_TRANSACTIONS_SPEC = [
    # (num, account_key, date_str, description, amount, category)
    (1, "Checking", "2026-02-01", "ACME PAYROLL", 4800.00, "Income"),
    (2, "Card", "2026-02-10", "FRESH MARKET", 210.50, "Groceries"),
    (3, "Checking", "2026-03-01", "ACME PAYROLL", 5000.00, "Income"),
    (4, "Checking", "2026-03-03", "MORTGAGE CO", -2000.00, "Rent/Mortgage"),
    (5, "Card", "2026-03-04", "FRESH MARKET", 300.00, "Groceries"),
    (6, "Checking", "2026-03-06", "DEBIT FRESH MARKET", -100.00, "Groceries"),
    (7, "Card", "2026-03-08", "50% OFF OUTLET", 45.00, "Shopping"),
    (8, "Card", "2026-03-09", "CLUB_CAFE", 22.00, "Dining"),
    (9, "Card", "2026-03-10", "FRESH MARKET REFUND", -25.50, "Groceries"),
    (10, "Card", "2026-03-11", "UNKNOWN MERCHANT", 19.99, "Uncategorized"),
    (11, "Checking", "2026-03-12", "TRANSFER TO SAVINGS", -500.00, "Transfer"),
    (12, "Savings", "2026-03-12", "TRANSFER FROM CHECKING", 500.00, "Transfer"),
    (13, "Checking", "2026-03-15", "ZELLE PAYMENT TO JORDAN", -80.00, "Transfer"),
    (14, "Checking", "2026-03-18", "CLINIC", -200.00, "Healthcare"),
    (15, "Checking", "2026-03-20", "PAYMENT TO CARD ENDING 1234", -900.00, "Uncategorized"),
    (16, "Card", "2026-03-20", "PAYMENT THANK YOU", -900.00, "Transfer"),
    (17, "Checking", "2026-03-22", "MYSTERY DEPOSIT", 75.00, None),
    (18, "Checking", "2026-03-25", "HEALTH PLAN CLAIM", 150.00, "Medical Claim Reimbursement"),
    (19, "Checking", "2026-03-26", "HARDWARE STORE", -40.00, None),
    (20, "Checking", "2026-03-27", "PLUMBER FOR RENTAL", -300.00, "Rental Property Expenses"),
    (21, "Savings", "2026-03-28", "INTEREST PAID", 12.50, "Income"),
    (22, "Rental House", "2026-03-28", "rent - March", 1800.00, "Rental Income"),
    (23, "Card", "2026-03-29", 'ACME, "DELI" & CO', 35.00, "Dining"),
    (24, "Checking", "2026-03-30", "ZERO VOID", 0.00, "Shopping"),
]


@pytest.fixture()
def search_household(client):
    """Seed the 4-account, 24-transaction Search household defined in Spec 019."""
    accounts_spec = [
        ("Checking", "checking"),
        ("Savings", "savings"),
        ("Card", "credit"),
        ("Rental House", "real_estate"),
    ]
    accounts: dict[str, int] = {}
    for name, acct_type in accounts_spec:
        resp = client.post("/api/accounts", json={"name": name, "type": acct_type})
        assert resp.status_code in (200, 201), resp.text
        accounts[name] = resp.json()["id"]

    added_categories = [
        ("Medical Claim Reimbursement", True),
        ("Rental Income", True),
        ("Rental Property Expenses", False),
    ]
    for cat_name, is_income in added_categories:
        resp = client.post(
            "/api/categories",
            json={"name": cat_name, "is_income": is_income},
        )
        assert resp.status_code in (200, 201), resp.text

    txns_by_num: dict[int, dict] = {}
    created_responses: list[tuple[str, dict]] = []
    for num, acct_name, tx_date, description, amount, category in SEARCH_TRANSACTIONS_SPEC:
        payload: dict = {
            "account_id": accounts[acct_name],
            "date": tx_date,
            "description": description,
            "amount": amount,
        }
        if category is not None:
            payload["category"] = category
        resp = client.post("/api/transactions", json=payload)
        assert resp.status_code in (200, 201), resp.text
        body = resp.json()
        txns_by_num[num] = body
        created_responses.append((acct_name, body))

    return {
        "accounts": accounts,
        "txns": txns_by_num,
        "created_responses": created_responses,
    }


def test_019_criterion_1_empty_db_and_unauthenticated(client):
    """Criterion 1: empty DB responses for JSON and CSV export, plus 401 when signed out."""
    resp = client.get("/api/transactions")
    assert resp.status_code == 200
    assert resp.json() == []

    export_resp = client.get("/api/transactions/export")
    assert export_resp.status_code == 200
    assert export_resp.headers["content-type"].startswith("text/csv")
    assert export_resp.headers["content-disposition"].startswith("attachment;")
    assert export_resp.text.splitlines() == [
        "date,description,account_name,account_type,category,type,amount"
    ]

    client.cookies.clear()
    assert client.get("/api/transactions").status_code == 401
    assert client.get("/api/transactions/export").status_code == 401


def test_019_criterion_2_core_filters_schema_and_uncategorized(client, search_household):
    """Criterion 2: default order, account_name field, month/account_id/category/Uncategorized."""
    accounts = search_household["accounts"]
    txns = search_household["txns"]
    id_to_acct_name = {acct_id: name for name, acct_id in accounts.items()}

    # POST /api/transactions also populates account_name on TransactionOut.
    for expected_acct_name, created_body in search_household["created_responses"]:
        assert created_body.get("account_name") == expected_acct_name

    # Unfiltered: all 24 rows ordered by date DESC, id DESC with all 8 fields.
    resp = client.get("/api/transactions")
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 24
    expected_keys = {
        "id",
        "account_id",
        "account_name",
        "date",
        "description",
        "amount",
        "category",
        "import_batch_id",
    }
    for row in rows:
        assert expected_keys.issubset(row.keys())
        assert row["account_name"] == id_to_acct_name[row["account_id"]]

    expected_default_ids = [txns[n]["id"] for n in range(24, 0, -1)]
    assert [r["id"] for r in rows] == expected_default_ids

    # month=2026-03 -> 22 March transactions (#3..#24).
    mar_resp = client.get("/api/transactions", params={"month": "2026-03"})
    assert mar_resp.status_code == 200
    mar_rows = mar_resp.json()
    assert len(mar_rows) == 22
    assert all(r["date"].startswith("2026-03") for r in mar_rows)

    # account_id=<card_id> -> 8 Card transactions.
    card_resp = client.get("/api/transactions", params={"account_id": accounts["Card"]})
    assert card_resp.status_code == 200
    card_rows = card_resp.json()
    assert len(card_rows) == 8
    assert all(
        r["account_id"] == accounts["Card"] and r["account_name"] == "Card" for r in card_rows
    )

    # Non-existent account_id returns 200 empty list (not 404).
    missing_acct_resp = client.get("/api/transactions", params={"account_id": 999999})
    assert missing_acct_resp.status_code == 200
    assert missing_acct_resp.json() == []

    # category=Groceries -> 4 Groceries transactions (#2, #5, #6, #9).
    groc_resp = client.get("/api/transactions", params={"category": "Groceries"})
    assert groc_resp.status_code == 200
    groc_rows = groc_resp.json()
    assert {r["id"] for r in groc_rows} == {
        txns[2]["id"],
        txns[5]["id"],
        txns[6]["id"],
        txns[9]["id"],
    }

    # Empty category query param is ignored -> all 24 rows.
    empty_cat_resp = client.get("/api/transactions", params={"category": ""})
    assert empty_cat_resp.status_code == 200
    assert len(empty_cat_resp.json()) == 24

    # Combined month=2026-03, account_id=<checking_id>, category=Groceries -> only DEBIT FRESH MARKET.
    combo_resp = client.get(
        "/api/transactions",
        params={
            "month": "2026-03",
            "account_id": accounts["Checking"],
            "category": "Groceries",
        },
    )
    assert combo_resp.status_code == 200
    combo_rows = combo_resp.json()
    assert [r["description"] for r in combo_rows] == ["DEBIT FRESH MARKET"]

    # Set one transaction's category to "" via PATCH (#24 ZERO VOID), then filter Uncategorized.
    patch_resp = client.patch(
        f"/api/transactions/{txns[24]['id']}",
        json={"category": ""},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json().get("account_name") == "Checking"

    uncat_resp = client.get("/api/transactions", params={"category": "Uncategorized"})
    assert uncat_resp.status_code == 200
    uncat_rows = uncat_resp.json()
    # Matches stored "Uncategorized" (#10, #15), null (#17, #19), and "" (#24), and no others.
    assert {r["id"] for r in uncat_rows} == {
        txns[10]["id"],
        txns[15]["id"],
        txns[17]["id"],
        txns[19]["id"],
        txns[24]["id"],
    }


def test_019_criterion_3_keyword_search_wildcards_and_injection(client, search_household):
    """Criterion 3: case-insensitive description-only q search, whitespace trim, LIKE escaping."""
    txns = search_household["txns"]
    expected_fresh_ids = [txns[9]["id"], txns[6]["id"], txns[5]["id"], txns[2]["id"]]

    fresh_resp = client.get("/api/transactions", params={"q": "fresh"})
    assert fresh_resp.status_code == 200
    assert [r["id"] for r in fresh_resp.json()] == expected_fresh_ids

    padded_resp = client.get("/api/transactions", params={"q": "  fresh  "})
    assert padded_resp.status_code == 200
    assert [r["id"] for r in padded_resp.json()] == expected_fresh_ids

    ws_resp = client.get("/api/transactions", params={"q": "   "})
    assert ws_resp.status_code == 200
    assert len(ws_resp.json()) == 24

    cat_q_resp = client.get("/api/transactions", params={"q": "groceries"})
    assert cat_q_resp.status_code == 200
    assert cat_q_resp.json() == []

    acct_q_resp = client.get("/api/transactions", params={"q": "savings"})
    assert acct_q_resp.status_code == 200
    assert [r["description"] for r in acct_q_resp.json()] == ["TRANSFER TO SAVINGS"]

    pct_resp = client.get("/api/transactions", params={"q": "%"})
    assert pct_resp.status_code == 200
    assert [r["description"] for r in pct_resp.json()] == ["50% OFF OUTLET"]

    under_resp = client.get("/api/transactions", params={"q": "_"})
    assert under_resp.status_code == 200
    assert [r["description"] for r in under_resp.json()] == ["CLUB_CAFE"]

    backslash_resp = client.get("/api/transactions", params={"q": "\\"})
    assert backslash_resp.status_code == 200
    assert backslash_resp.json() == []

    sqli_resp = client.get("/api/transactions", params={"q": "' OR '1'='1"})
    assert sqli_resp.status_code == 200
    assert sqli_resp.json() == []


def test_019_criterion_4_date_range_filters(client, search_household):
    """Criterion 4: inclusive start_date and end_date bounds and intersection with month."""
    txns = search_household["txns"]

    mid_resp = client.get(
        "/api/transactions",
        params={"start_date": "2026-03-04", "end_date": "2026-03-12"},
    )
    assert mid_resp.status_code == 200
    assert [r["id"] for r in mid_resp.json()] == [txns[n]["id"] for n in range(12, 4, -1)]

    start_only_resp = client.get("/api/transactions", params={"start_date": "2026-03-27"})
    assert start_only_resp.status_code == 200
    assert [r["id"] for r in start_only_resp.json()] == [txns[n]["id"] for n in range(24, 19, -1)]

    end_only_resp = client.get("/api/transactions", params={"end_date": "2026-02-28"})
    assert end_only_resp.status_code == 200
    assert [r["id"] for r in end_only_resp.json()] == [txns[2]["id"], txns[1]["id"]]

    month_and_start_resp = client.get(
        "/api/transactions",
        params={"month": "2026-03", "start_date": "2026-03-28"},
    )
    assert month_and_start_resp.status_code == 200
    assert [r["id"] for r in month_and_start_resp.json()] == [
        txns[24]["id"],
        txns[23]["id"],
        txns[22]["id"],
        txns[21]["id"],
    ]


def test_019_criterion_5_derived_type_filtering(client, search_household):
    """Criterion 5: derived type filtering (income, spending, transfer, all) and disjointness."""
    txns = search_household["txns"]

    inc_resp = client.get("/api/transactions", params={"type": "income"})
    assert inc_resp.status_code == 200
    inc_ids = {r["id"] for r in inc_resp.json()}
    assert inc_ids == {txns[1]["id"], txns[3]["id"], txns[21]["id"]}

    spend_resp = client.get("/api/transactions", params={"type": "spending"})
    assert spend_resp.status_code == 200
    spend_ids = {r["id"] for r in spend_resp.json()}
    expected_spend_nums = [2, 4, 5, 6, 7, 8, 9, 10, 13, 14, 18, 19, 20, 23, 24]
    assert spend_ids == {txns[n]["id"] for n in expected_spend_nums}
    assert len(spend_ids) == 15

    xfer_resp = client.get("/api/transactions", params={"type": "transfer"})
    assert xfer_resp.status_code == 200
    xfer_ids = {r["id"] for r in xfer_resp.json()}
    assert xfer_ids == {txns[11]["id"], txns[12]["id"], txns[15]["id"], txns[16]["id"]}

    all_resp = client.get("/api/transactions", params={"type": "all"})
    assert all_resp.status_code == 200
    all_ids = {r["id"] for r in all_resp.json()}
    assert len(all_ids) == 24
    assert {txns[17]["id"], txns[22]["id"]}.issubset(all_ids)

    # Pairwise disjointness across income, spending, and transfer.
    assert inc_ids.isdisjoint(spend_ids)
    assert inc_ids.isdisjoint(xfer_ids)
    assert spend_ids.isdisjoint(xfer_ids)


def test_019_criterion_6_amount_magnitude_filters(client, search_household):
    """Criterion 6: min_amount and max_amount match inclusive ABS(amount) bounds."""
    txns = search_household["txns"]

    band_resp = client.get(
        "/api/transactions",
        params={"min_amount": 100, "max_amount": 300},
    )
    assert band_resp.status_code == 200
    band_rows = band_resp.json()
    assert {r["id"] for r in band_rows} == {
        txns[2]["id"],
        txns[5]["id"],
        txns[6]["id"],
        txns[14]["id"],
        txns[18]["id"],
        txns[20]["id"],
    }

    zero_resp = client.get("/api/transactions", params={"min_amount": 0, "max_amount": 0})
    assert zero_resp.status_code == 200
    assert [r["description"] for r in zero_resp.json()] == ["ZERO VOID"]

    min_only_resp = client.get("/api/transactions", params={"min_amount": 1000})
    assert min_only_resp.status_code == 200
    min_only_rows = min_only_resp.json()
    assert len(min_only_rows) == 4
    assert sorted(r["amount"] for r in min_only_rows) == [-2000.0, 1800.0, 4800.0, 5000.0]

    max_only_resp = client.get("/api/transactions", params={"max_amount": 50})
    assert max_only_resp.status_code == 200
    max_only_rows = max_only_resp.json()
    assert {r["id"] for r in max_only_rows} == {
        txns[7]["id"],
        txns[8]["id"],
        txns[9]["id"],
        txns[10]["id"],
        txns[19]["id"],
        txns[21]["id"],
        txns[23]["id"],
        txns[24]["id"],
    }


def test_019_criterion_7_sorting_and_tie_breakers(client, search_household):
    """Criterion 7: whitelisted sort_by columns, case-insensitivity, Uncategorized normalization, id tie-breakers."""
    accounts = search_household["accounts"]
    id_to_acct_name = {acct_id: name for name, acct_id in accounts.items()}
    txns = search_household["txns"]

    default_resp = client.get("/api/transactions")
    assert default_resp.status_code == 200
    default_rows = default_resp.json()
    default_ids = [r["id"] for r in default_rows]

    # date asc is exact reverse of default (date DESC, id DESC).
    date_asc_resp = client.get(
        "/api/transactions",
        params={"sort_by": "date", "sort_dir": "asc"},
    )
    assert date_asc_resp.status_code == 200
    assert [r["id"] for r in date_asc_resp.json()] == list(reversed(default_ids))

    # description asc / desc: case-insensitive, id ASC tie-break.
    desc_asc_resp = client.get(
        "/api/transactions",
        params={"sort_by": "description", "sort_dir": "asc"},
    )
    assert desc_asc_resp.status_code == 200
    desc_asc_rows = desc_asc_resp.json()
    desc_asc_ids = [r["id"] for r in desc_asc_rows]
    assert desc_asc_rows[0]["description"] == "50% OFF OUTLET"
    assert desc_asc_rows[-1]["description"] == "ZERO VOID"
    descriptions = [r["description"] for r in desc_asc_rows]
    rent_idx = descriptions.index("rent - March")
    assert descriptions[rent_idx - 1] == "PLUMBER FOR RENTAL"
    assert descriptions[rent_idx + 1] == "TRANSFER FROM CHECKING"
    expected_desc_asc_ids = [
        r["id"] for r in sorted(default_rows, key=lambda r: (r["description"].lower(), r["id"]))
    ]
    assert desc_asc_ids == expected_desc_asc_ids

    desc_desc_resp = client.get(
        "/api/transactions",
        params={"sort_by": "description", "sort_dir": "desc"},
    )
    assert desc_desc_resp.status_code == 200
    assert [r["id"] for r in desc_desc_resp.json()] == list(reversed(desc_asc_ids))

    # account asc / desc: case-insensitive by account_name, id ASC tie-break.
    acct_asc_resp = client.get(
        "/api/transactions",
        params={"sort_by": "account", "sort_dir": "asc"},
    )
    assert acct_asc_resp.status_code == 200
    acct_asc_rows = acct_asc_resp.json()
    acct_asc_ids = [r["id"] for r in acct_asc_rows]
    expected_acct_asc_ids = [
        r["id"]
        for r in sorted(
            default_rows,
            key=lambda r: (id_to_acct_name[r["account_id"]].lower(), r["id"]),
        )
    ]
    assert acct_asc_ids == expected_acct_asc_ids
    acct_groups = list(dict.fromkeys(r.get("account_name") for r in acct_asc_rows))
    assert acct_groups == ["Card", "Checking", "Rental House", "Savings"]

    acct_desc_resp = client.get(
        "/api/transactions",
        params={"sort_by": "account", "sort_dir": "desc"},
    )
    assert acct_desc_resp.status_code == 200
    assert [r["id"] for r in acct_desc_resp.json()] == list(reversed(acct_asc_ids))

    # amount asc / desc: signed numeric amount, id ASC tie-break (#15 before #16 at -900.0).
    amt_asc_resp = client.get(
        "/api/transactions",
        params={"sort_by": "amount", "sort_dir": "asc"},
    )
    assert amt_asc_resp.status_code == 200
    amt_asc_rows = amt_asc_resp.json()
    amt_asc_ids = [r["id"] for r in amt_asc_rows]
    assert [r["amount"] for r in amt_asc_rows[:3]] == [-2000.0, -900.0, -900.0]
    assert [r["id"] for r in amt_asc_rows[1:3]] == [txns[15]["id"], txns[16]["id"]]
    assert [r["amount"] for r in amt_asc_rows[-2:]] == [4800.0, 5000.0]
    expected_amt_asc_ids = [
        r["id"] for r in sorted(default_rows, key=lambda r: (r["amount"], r["id"]))
    ]
    assert amt_asc_ids == expected_amt_asc_ids

    amt_desc_resp = client.get(
        "/api/transactions",
        params={"sort_by": "amount", "sort_dir": "desc"},
    )
    assert amt_desc_resp.status_code == 200
    assert [r["id"] for r in amt_desc_resp.json()] == list(reversed(amt_asc_ids))

    # category asc / desc: treats null and "" as "Uncategorized", case-insensitive, id ASC tie-break.
    patch_resp = client.patch(
        f"/api/transactions/{txns[15]['id']}",
        json={"category": ""},
    )
    assert patch_resp.status_code == 200

    cat_asc_resp = client.get(
        "/api/transactions",
        params={"sort_by": "category", "sort_dir": "asc"},
    )
    assert cat_asc_resp.status_code == 200
    cat_asc_rows = cat_asc_resp.json()
    cat_asc_ids = [r["id"] for r in cat_asc_rows]
    assert cat_asc_rows[0]["category"] == "Dining"
    assert [r["id"] for r in cat_asc_rows[-4:]] == [
        txns[10]["id"],
        txns[15]["id"],
        txns[17]["id"],
        txns[19]["id"],
    ]
    expected_cat_asc_ids = [
        r["id"]
        for r in sorted(
            cat_asc_rows,
            key=lambda r: ((r["category"] or "Uncategorized").lower(), r["id"]),
        )
    ]
    assert cat_asc_ids == expected_cat_asc_ids

    cat_desc_resp = client.get(
        "/api/transactions",
        params={"sort_by": "category", "sort_dir": "desc"},
    )
    assert cat_desc_resp.status_code == 200
    assert [r["id"] for r in cat_desc_resp.json()] == list(reversed(cat_asc_ids))


def test_019_criterion_8_combined_filters_and_sort(client, search_household):
    """Criterion 8: combined keyword, type, date range, amount range, and sort."""
    resp = client.get(
        "/api/transactions",
        params={
            "q": "fresh",
            "type": "spending",
            "start_date": "2026-03-01",
            "end_date": "2026-03-31",
            "min_amount": 50,
            "max_amount": 400,
            "sort_by": "amount",
            "sort_dir": "asc",
        },
    )
    assert resp.status_code == 200
    rows = resp.json()
    assert [(r["description"], r["amount"]) for r in rows] == [
        ("DEBIT FRESH MARKET", -100.0),
        ("FRESH MARKET", 300.0),
    ]


@pytest.mark.parametrize(
    "invalid_params",
    [
        {"month": "2026-13"},
        {"month": "2026-3"},
        {"month": "March"},
        {"start_date": "2026-02-30"},
        {"start_date": "2026-3-01"},
        {"end_date": "not-a-date"},
        {"start_date": "2026-03-15", "end_date": "2026-03-01"},
        {"type": "refund"},
        {"type": "expense"},
        {"min_amount": "-1"},
        {"max_amount": "-0.01"},
        {"min_amount": "500", "max_amount": "100"},
        {"sort_by": "balance"},
        {"sort_by": "id; DROP TABLE transactions"},
        {"sort_dir": "up"},
        {"sort_dir": "descending"},
    ],
)
@pytest.mark.parametrize("endpoint", ["/api/transactions", "/api/transactions/export"])
def test_019_criterion_9_invalid_parameters_return_422(client, endpoint, invalid_params):
    """Criterion 9: invalid query parameters return 422 on both JSON and CSV endpoints."""
    resp = client.get(endpoint, params=invalid_params)
    assert resp.status_code == 422, f"{endpoint} with {invalid_params} returned {resp.status_code}"


def test_019_criterion_10_csv_export_format_parity_and_filenames(client, search_household):
    """Criterion 10: RFC-4180 CSV headers, CRLF, no BOM, quoting, 2-decimal amounts, JSON parity, filenames."""
    query_params = {"type": "spending", "sort_by": "amount", "sort_dir": "asc"}
    json_resp = client.get("/api/transactions", params=query_params)
    assert json_resp.status_code == 200
    json_rows = json_resp.json()
    assert len(json_rows) == 15

    csv_resp = client.get("/api/transactions/export", params=query_params)
    assert csv_resp.status_code == 200
    assert csv_resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert csv_resp.headers["content-disposition"] == 'attachment; filename="transactions.csv"'

    raw = csv_resp.content
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert raw.endswith(b"\r\n")
    assert b"\n" not in raw.replace(b"\r\n", b"")

    fieldnames, csv_rows = _parse_csv_rows(csv_resp.text)
    assert fieldnames == [
        "date",
        "description",
        "account_name",
        "account_type",
        "category",
        "type",
        "amount",
    ]
    assert len(csv_rows) == 15

    for json_row, csv_row in zip(json_rows, csv_rows):
        assert csv_row["date"] == json_row["date"]
        assert csv_row["description"] == json_row["description"]
        assert csv_row["account_name"] == json_row["account_name"]
        assert csv_row["category"] == (json_row["category"] or "")
        assert csv_row["type"] == "spending"
        assert re.fullmatch(r"-?\d+\.\d{2}", csv_row["amount"])
        assert csv_row["amount"] != "-0.00"
        assert float(csv_row["amount"]) == pytest.approx(json_row["amount"])

    by_desc = {r["description"]: r for r in csv_rows}
    assert by_desc['ACME, "DELI" & CO']["account_type"] == "credit"
    assert by_desc['ACME, "DELI" & CO']["category"] == "Dining"
    assert by_desc['ACME, "DELI" & CO']["type"] == "spending"
    assert by_desc['ACME, "DELI" & CO']["amount"] == "35.00"

    assert by_desc["HARDWARE STORE"]["category"] == ""
    assert by_desc["HARDWARE STORE"]["type"] == "spending"
    assert by_desc["HARDWARE STORE"]["amount"] == "-40.00"

    assert by_desc["MORTGAGE CO"]["amount"] == "-2000.00"
    assert by_desc["ZERO VOID"]["amount"] == "0.00"

    # Unfiltered export: unclassified rows export empty string "" in type column.
    all_csv_resp = client.get("/api/transactions/export")
    assert all_csv_resp.status_code == 200
    _, all_csv_rows = _parse_csv_rows(all_csv_resp.text)
    assert len(all_csv_rows) == 24
    all_by_desc = {r["description"]: r for r in all_csv_rows}
    assert all_by_desc["MYSTERY DEPOSIT"]["type"] == ""
    assert all_by_desc["rent - March"]["type"] == ""
    assert all_by_desc["INTEREST PAID"]["type"] == "income"
    assert all_by_desc["PAYMENT TO CARD ENDING 1234"]["type"] == "transfer"

    # Content-Disposition filenames for month and start_date..end_date.
    month_csv = client.get("/api/transactions/export", params={"month": "2026-03"})
    assert month_csv.status_code == 200
    assert (
        month_csv.headers["content-disposition"]
        == 'attachment; filename="transactions-2026-03.csv"'
    )

    range_csv = client.get(
        "/api/transactions/export",
        params={"start_date": "2026-03-01", "end_date": "2026-03-31"},
    )
    assert range_csv.status_code == 200
    assert (
        range_csv.headers["content-disposition"]
        == 'attachment; filename="transactions-2026-03-01-to-2026-03-31.csv"'
    )


def test_019_criterion_11_csv_formula_injection_protection(client):
    """Criterion 11: formula-triggering string cells are prefixed with ', while numeric amounts stay clean."""
    acct_resp = client.post(
        "/api/accounts",
        json={"name": "=EVIL_ACCT", "type": "checking"},
    )
    assert acct_resp.status_code in (200, 201), acct_resp.text
    acct_id = acct_resp.json()["id"]

    cat_resp = client.post(
        "/api/categories",
        json={"name": "@BADCAT", "is_income": False},
    )
    assert cat_resp.status_code in (200, 201), cat_resp.text

    dangerous_descriptions = [
        "=SUM(A1:A10)",
        "+CMD|' /C calc'!A0",
        "-2+3",
        "@SUM(1+1)",
        "\t=1+1",
        "\r=1+1",
        "  =1+1",
    ]
    for idx, desc in enumerate(dangerous_descriptions, start=1):
        resp = client.post(
            "/api/transactions",
            json={
                "account_id": acct_id,
                "date": f"2026-03-{idx:02d}",
                "description": desc,
                "amount": 10.00,
                "category": "Shopping",
            },
        )
        assert resp.status_code in (200, 201), resp.text

    safe_resp = client.post(
        "/api/transactions",
        json={
            "account_id": acct_id,
            "date": "2026-03-15",
            "description": "FRESH MARKET",
            "amount": -125.50,
            "category": "@BADCAT",
        },
    )
    assert safe_resp.status_code in (200, 201), safe_resp.text

    export_resp = client.get(
        "/api/transactions/export",
        params={"sort_by": "date", "sort_dir": "asc"},
    )
    assert export_resp.status_code == 200
    _, rows = _parse_csv_rows(export_resp.text)
    assert len(rows) == 8

    for row in rows:
        assert row["account_name"] == "'=EVIL_ACCT"

    exported_descriptions = [r["description"] for r in rows[:7]]
    assert exported_descriptions == [f"'{d}" for d in dangerous_descriptions]

    fresh_row = rows[7]
    assert fresh_row["description"] == "FRESH MARKET"
    assert fresh_row["category"] == "'@BADCAT"
    assert fresh_row["amount"] == "-125.50"


def test_019_criterion_12_demo_seed_queries_and_export(client):
    """Criterion 12: seeded demo household returns expected counts across JSON and CSV export."""
    from scripts.seed_demo_db import seed

    seed(client)
    prev_month = _previous_calendar_month()

    # No parameters -> all 156 transactions in both JSON and CSV export.
    all_json = client.get("/api/transactions")
    assert all_json.status_code == 200
    assert len(all_json.json()) == 156

    all_csv = client.get("/api/transactions/export")
    assert all_csv.status_code == 200
    _, all_csv_rows = _parse_csv_rows(all_csv.text)
    assert len(all_csv_rows) == 156

    # month=<L> across type=all (13), income (2), spending (9), transfer (2).
    for tx_type, expected_count in [
        ("all", 13),
        ("income", 2),
        ("spending", 9),
        ("transfer", 2),
    ]:
        resp = client.get(
            "/api/transactions",
            params={"month": prev_month, "type": tx_type},
        )
        assert resp.status_code == 200
        assert len(resp.json()) == expected_count

        csv_resp = client.get(
            "/api/transactions/export",
            params={"month": prev_month, "type": tx_type},
        )
        assert csv_resp.status_code == 200
        _, type_csv_rows = _parse_csv_rows(csv_resp.text)
        assert len(type_csv_rows) == expected_count

    # q=fresh (no month) -> 48 FRESH MARKET rows in both JSON and CSV.
    fresh_json = client.get("/api/transactions", params={"q": "fresh"})
    assert fresh_json.status_code == 200
    fresh_json_rows = fresh_json.json()
    assert len(fresh_json_rows) == 48
    assert all(r["description"] == "FRESH MARKET" for r in fresh_json_rows)

    fresh_csv = client.get("/api/transactions/export", params={"q": "fresh"})
    assert fresh_csv.status_code == 200
    _, fresh_csv_rows = _parse_csv_rows(fresh_csv.text)
    assert len(fresh_csv_rows) == 48
    assert all(r["description"] == "FRESH MARKET" for r in fresh_csv_rows)

    # month=<L>&min_amount=100&max_amount=300 -> 6 rows (4 FRESH MARKET, 1 CORNER BISTRO, 1 CITY POWER & WATER on Demo Checking).
    band_params = {"month": prev_month, "min_amount": 100, "max_amount": 300}
    band_json = client.get("/api/transactions", params=band_params)
    assert band_json.status_code == 200
    band_rows = band_json.json()
    assert len(band_rows) == 6
    assert sum(1 for r in band_rows if r["description"] == "FRESH MARKET") == 4
    assert sum(1 for r in band_rows if r["description"] == "CORNER BISTRO") == 1
    city_rows = [r for r in band_rows if r["description"] == "CITY POWER & WATER"]
    assert len(city_rows) == 1
    assert city_rows[0]["account_name"] == "Demo Checking"

    band_csv = client.get("/api/transactions/export", params=band_params)
    assert band_csv.status_code == 200
    _, band_csv_rows = _parse_csv_rows(band_csv.text)
    assert len(band_csv_rows) == 6
