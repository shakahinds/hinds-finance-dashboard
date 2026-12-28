"""Acceptance tests for Spec 026: Category rules editor.

Covers API acceptance criteria 1-8 from specs/026-category-rules-editor.md
through the HTTP client fixture.
"""

from __future__ import annotations

from typing import Any


def _categories_by_name(client) -> dict[str, int]:
    resp = client.get("/api/categories")
    assert resp.status_code == 200, resp.text
    return {row["name"]: row["id"] for row in resp.json()}


def _create_account(client, name: str = "Checking", acct_type: str = "checking") -> int:
    resp = client.post("/api/accounts", json={"name": name, "type": acct_type})
    assert resp.status_code in (200, 201), resp.text
    return resp.json()["id"]


def _create_tx(
    client,
    account_id: int,
    tx_date: str,
    description: str,
    amount: float = -10.0,
    *,
    include_category: bool = False,
    category: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "account_id": account_id,
        "date": tx_date,
        "description": description,
        "amount": amount,
    }
    if include_category:
        payload["category"] = category
    resp = client.post("/api/transactions", json=payload)
    assert resp.status_code in (200, 201), resp.text
    return resp.json()


def _transactions_by_id(client) -> dict[int, dict[str, Any]]:
    resp = client.get("/api/transactions")
    assert resp.status_code == 200, resp.text
    return {row["id"]: row for row in resp.json()}


def test_026_criterion_1_empty_db_and_unauthenticated(client):
    """Criterion 1: empty DB responses and 401 across all 7 category-rule / similar endpoints."""
    list_resp = client.get("/api/category-rules")
    assert list_resp.status_code == 200, list_resp.text
    assert list_resp.json() == []

    run_resp = client.post("/api/category-rules/run")
    assert run_resp.status_code == 200, run_resp.text
    assert run_resp.json() == {
        "checked": 0,
        "updated": 0,
        "remaining_uncategorized": 0,
        "updates_by_category": [],
    }

    client.cookies.clear()
    assert client.get("/api/category-rules").status_code == 401
    assert (
        client.post(
            "/api/category-rules",
            json={"keyword": "starbucks", "category_id": 1},
        ).status_code
        == 401
    )
    assert (
        client.patch(
            "/api/category-rules/1",
            json={"keyword": "starbucks"},
        ).status_code
        == 401
    )
    assert client.delete("/api/category-rules/1").status_code == 401
    assert client.post("/api/category-rules/run").status_code == 401
    assert (
        client.get(
            "/api/transactions/similar",
            params={"keyword": "test"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/transactions/apply-similar",
            json={"keyword": "test", "category": "Dining"},
        ).status_code
        == 401
    )


def test_026_criterion_2_crud_trimming_ordering_and_filtering(client):
    """Criterion 2: rule CRUD, keyword trimming, alphabetical sort, literal filters, and delete."""
    cats = _categories_by_name(client)
    acct_id = _create_account(client)

    seed_rules = [
        ("  starbucks  ", "starbucks", "Dining"),
        ("50% off", "50% off", "Shopping"),
        ("club_cafe", "club_cafe", "Dining"),
        ("Trader Joe's", "Trader Joe's", "Groceries"),
    ]
    created_by_kw: dict[str, dict[str, Any]] = {}
    for raw_kw, expected_kw, cat_name in seed_rules:
        resp = client.post(
            "/api/category-rules",
            json={"keyword": raw_kw, "category_id": cats[cat_name]},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert set(body.keys()) >= {"id", "keyword", "category_id", "category_name"}
        assert isinstance(body["id"], int)
        assert body["keyword"] == expected_kw
        assert body["category_id"] == cats[cat_name]
        assert body["category_name"] == cat_name
        created_by_kw[expected_kw] = body

    # Unfiltered GET orders case-insensitively alphabetically.
    all_resp = client.get("/api/category-rules")
    assert all_resp.status_code == 200, all_resp.text
    assert [r["keyword"] for r in all_resp.json()] == [
        "50% off",
        "club_cafe",
        "starbucks",
        "Trader Joe's",
    ]

    # Keyword substring filter (case-insensitive, trimmed, literal SQL wildcards).
    q_star = client.get("/api/category-rules", params={"q": "STAR"})
    assert q_star.status_code == 200
    assert [r["keyword"] for r in q_star.json()] == ["starbucks"]

    q_padded = client.get("/api/category-rules", params={"q": "  STAR  "})
    assert q_padded.status_code == 200
    assert [r["keyword"] for r in q_padded.json()] == ["starbucks"]

    q_pct = client.get("/api/category-rules", params={"q": "%"})
    assert q_pct.status_code == 200
    assert [r["keyword"] for r in q_pct.json()] == ["50% off"]

    q_underscore = client.get("/api/category-rules", params={"q": "_"})
    assert q_underscore.status_code == 200
    assert [r["keyword"] for r in q_underscore.json()] == ["club_cafe"]

    q_backslash = client.get("/api/category-rules", params={"q": "\\"})
    assert q_backslash.status_code == 200
    assert q_backslash.json() == []

    q_blank = client.get("/api/category-rules", params={"q": "   "})
    assert q_blank.status_code == 200
    assert [r["keyword"] for r in q_blank.json()] == [
        "50% off",
        "club_cafe",
        "starbucks",
        "Trader Joe's",
    ]

    # Category filter and combined keyword + category filter.
    by_cat = client.get("/api/category-rules", params={"category_id": cats["Dining"]})
    assert by_cat.status_code == 200
    assert [r["keyword"] for r in by_cat.json()] == ["club_cafe", "starbucks"]

    by_both = client.get(
        "/api/category-rules",
        params={"q": "club", "category_id": cats["Dining"]},
    )
    assert by_both.status_code == 200
    assert [r["keyword"] for r in by_both.json()] == ["club_cafe"]

    missing_cat = client.get("/api/category-rules", params={"category_id": 999999})
    assert missing_cat.status_code == 200
    assert missing_cat.json() == []

    # PATCH: case-only change on the same rule does not self-conflict.
    starbucks_id = created_by_kw["starbucks"]["id"]
    patch_kw = client.patch(
        f"/api/category-rules/{starbucks_id}",
        json={"keyword": "  Starbucks  "},
    )
    assert patch_kw.status_code == 200, patch_kw.text
    assert patch_kw.json() == {
        "id": starbucks_id,
        "keyword": "Starbucks",
        "category_id": cats["Dining"],
        "category_name": "Dining",
    }

    # PATCH: category_id only updates category without touching keyword.
    patch_cat = client.patch(
        f"/api/category-rules/{starbucks_id}",
        json={"category_id": cats["Groceries"]},
    )
    assert patch_cat.status_code == 200, patch_cat.text
    assert patch_cat.json() == {
        "id": starbucks_id,
        "keyword": "Starbucks",
        "category_id": cats["Groceries"],
        "category_name": "Groceries",
    }

    # PATCH: updating both keyword and category_id together updates both.
    patch_both = client.patch(
        f"/api/category-rules/{starbucks_id}",
        json={"keyword": "  Starbucks Coffee  ", "category_id": cats["Dining"]},
    )
    assert patch_both.status_code == 200, patch_both.text
    assert patch_both.json() == {
        "id": starbucks_id,
        "keyword": "Starbucks Coffee",
        "category_id": cats["Dining"],
        "category_name": "Dining",
    }

    # Seed a categorized transaction before deleting the rule; stored category must remain.
    saved_tx = _create_tx(
        client,
        acct_id,
        "2026-03-10",
        "STARBUCKS COFFEE #101",
        -6.50,
    )
    assert saved_tx["category"] == "Dining"

    del_resp = client.delete(f"/api/category-rules/{starbucks_id}")
    assert del_resp.status_code == 200, del_resp.text
    assert del_resp.json() == {"status": "ok"}

    after_del = client.get("/api/category-rules")
    assert after_del.status_code == 200
    assert [r["keyword"] for r in after_del.json()] == [
        "50% off",
        "club_cafe",
        "Trader Joe's",
    ]
    assert _transactions_by_id(client)[saved_tx["id"]]["category"] == "Dining"

    # Subsequent PATCH or DELETE on deleted ID returns 404.
    assert (
        client.patch(
            f"/api/category-rules/{starbucks_id}",
            json={"keyword": "starbucks"},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/category-rules/{starbucks_id}").status_code == 404


def test_026_criterion_3_validation_missing_refs_and_conflicts(client):
    """Criterion 3: 422 blank/overlong/empty patch, 404 unknown IDs, and 409 duplicate keywords."""
    cats = _categories_by_name(client)

    r_star = client.post(
        "/api/category-rules",
        json={"keyword": "starbucks", "category_id": cats["Dining"]},
    )
    assert r_star.status_code == 200, r_star.text
    starbucks_id = r_star.json()["id"]

    r_amz = client.post(
        "/api/category-rules",
        json={"keyword": "amazon", "category_id": cats["Shopping"]},
    )
    assert r_amz.status_code == 200, r_amz.text

    # POST 422 on empty, whitespace-only, or 201-char keyword; 200-char boundary succeeds.
    for invalid_kw in ("", "   ", "k" * 201):
        resp = client.post(
            "/api/category-rules",
            json={"keyword": invalid_kw, "category_id": cats["Dining"]},
        )
        assert resp.status_code == 422, f"Expected 422 for {invalid_kw!r}, got {resp.status_code}"

    max_len_kw = "m" * 200
    r_max = client.post(
        "/api/category-rules",
        json={"keyword": f"  {max_len_kw}  ", "category_id": cats["Dining"]},
    )
    assert r_max.status_code == 200, r_max.text
    assert r_max.json()["keyword"] == max_len_kw
    assert client.delete(f"/api/category-rules/{r_max.json()['id']}").status_code == 200

    # POST 404 on non-existent category_id.
    assert (
        client.post(
            "/api/category-rules",
            json={"keyword": "netflix", "category_id": 999999},
        ).status_code
        == 404
    )

    # POST 409 on case-insensitive / whitespace-padded collision without inserting a duplicate.
    for dup_kw in ("STARBUCKS", "  Starbucks  "):
        dup_resp = client.post(
            "/api/category-rules",
            json={"keyword": dup_kw, "category_id": cats["Groceries"]},
        )
        assert dup_resp.status_code == 409, dup_resp.text

    rules_now = client.get("/api/category-rules").json()
    assert [(r["keyword"], r["category_name"]) for r in rules_now] == [
        ("amazon", "Shopping"),
        ("starbucks", "Dining"),
    ]

    # PATCH 422 on empty body, blank keyword, or 201-char keyword.
    assert client.patch(f"/api/category-rules/{starbucks_id}", json={}).status_code == 422
    assert (
        client.patch(
            f"/api/category-rules/{starbucks_id}",
            json={"keyword": ""},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/category-rules/{starbucks_id}",
            json={"keyword": "   "},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/category-rules/{starbucks_id}",
            json={"keyword": "k" * 201},
        ).status_code
        == 422
    )

    # PATCH 404 on non-existent category_id.
    assert (
        client.patch(
            f"/api/category-rules/{starbucks_id}",
            json={"category_id": 999999},
        ).status_code
        == 404
    )

    # PATCH 409 on case-insensitive collision with another rule leaves original unchanged.
    conflict_patch = client.patch(
        f"/api/category-rules/{starbucks_id}",
        json={"keyword": "AMAZON"},
    )
    assert conflict_patch.status_code == 409, conflict_patch.text

    rules_after_conflict = client.get("/api/category-rules").json()
    assert [(r["keyword"], r["category_name"]) for r in rules_after_conflict] == [
        ("amazon", "Shopping"),
        ("starbucks", "Dining"),
    ]

    # PATCH and DELETE 404 on non-existent rule ID.
    assert (
        client.patch(
            "/api/category-rules/999999",
            json={"keyword": "new-rule"},
        ).status_code
        == 404
    )
    assert client.delete("/api/category-rules/999999").status_code == 404


def test_026_criterion_4_specificity_precedence_and_csv_import(client):
    """Criterion 4: longest keyword wins, id ASC breaks ties, and CSV import uses same precedence."""
    cats = _categories_by_name(client)
    acct_id = _create_account(client, "Checking", "checking")

    # Shorter rule created first, longer more-specific rule created second.
    assert (
        client.post(
            "/api/category-rules",
            json={"keyword": "amazon", "category_id": cats["Shopping"]},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/category-rules",
            json={"keyword": "amazon prime", "category_id": cats["Subscriptions"]},
        ).status_code
        == 200
    )

    tx_prime = _create_tx(client, acct_id, "2026-03-14", "AMAZON PRIME VIDEO 03/14", -14.99)
    tx_mktpl = _create_tx(client, acct_id, "2026-03-15", "AMAZON MKTPL ORDER", -32.10)
    tx_unmatched = _create_tx(client, acct_id, "2026-03-16", "LOCAL HARDWARE", -18.00)

    assert tx_prime["category"] == "Subscriptions"
    assert tx_mktpl["category"] == "Shopping"
    assert tx_unmatched["category"] is None

    # Equal-length rules: "coffee" (6) created before "bakery" (6) -> id ASC tie-breaker wins.
    assert (
        client.post(
            "/api/category-rules",
            json={"keyword": "coffee", "category_id": cats["Dining"]},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/category-rules",
            json={"keyword": "bakery", "category_id": cats["Groceries"]},
        ).status_code
        == 200
    )

    tx_tie = _create_tx(client, acct_id, "2026-03-17", "COFFEE BAKERY", -8.75)
    assert tx_tie["category"] == "Dining"

    # CSV import without a category column applies the same longest-keyword-first matching.
    csv_bytes = (
        b"date,description,amount\n"
        b"2026-03-01,AMAZON PRIME RENEWAL,-14.99\n"
        b"2026-03-02,AMAZON BOOKS,-25.00\n"
    )
    import_resp = client.post(
        "/api/import/csv",
        params={
            "account_id": acct_id,
            "date_column": "date",
            "description_column": "description",
            "amount_column": "amount",
        },
        files={"file": ("tx.csv", csv_bytes, "text/csv")},
    )
    assert import_resp.status_code == 200, import_resp.text

    by_desc = {
        row["description"]: row["category"] for row in client.get("/api/transactions").json()
    }
    assert by_desc["AMAZON PRIME RENEWAL"] == "Subscriptions"
    assert by_desc["AMAZON BOOKS"] == "Shopping"


def test_026_criterion_5_run_rules_on_uncategorized(client):
    """Criterion 5: batch run updates Uncategorized/null/empty rows, skips categorized & Uncategorized rules."""
    cats = _categories_by_name(client)
    acct_id = _create_account(client)

    # Create transactions before rules so omitted category stores NULL on tx_null.
    tx_uncat = _create_tx(
        client,
        acct_id,
        "2026-03-01",
        "AMAZON PRIME VIDEO",
        -14.99,
        include_category=True,
        category="Uncategorized",
    )
    tx_null = _create_tx(
        client,
        acct_id,
        "2026-03-02",
        "AMAZON BOOKS",
        -25.00,
    )
    assert tx_null["category"] is None

    tx_empty = _create_tx(
        client,
        acct_id,
        "2026-03-03",
        "STARBUCKS #12",
        -5.75,
        include_category=True,
        category="Uncategorized",
    )
    patch_empty = client.patch(f"/api/transactions/{tx_empty['id']}", json={"category": ""})
    assert patch_empty.status_code == 200, patch_empty.text
    assert patch_empty.json()["category"] == ""

    tx_already_cat = _create_tx(
        client,
        acct_id,
        "2026-03-04",
        "AMAZON PRIME GIFT",
        -50.00,
        include_category=True,
        category="Entertainment",
    )
    tx_ignore = _create_tx(
        client,
        acct_id,
        "2026-03-05",
        "IGNOREME CHARGE",
        -9.99,
        include_category=True,
        category="Uncategorized",
    )
    tx_mystery = _create_tx(
        client,
        acct_id,
        "2026-03-06",
        "MYSTERY SHOP",
        -12.00,
        include_category=True,
        category="Uncategorized",
    )

    for kw, cat_name in [
        ("amazon", "Shopping"),
        ("amazon prime", "Subscriptions"),
        ("starbucks", "Dining"),
        ("ignoreme", "Uncategorized"),
    ]:
        resp = client.post(
            "/api/category-rules",
            json={"keyword": kw, "category_id": cats[cat_name]},
        )
        assert resp.status_code == 200, resp.text

    run_1 = client.post("/api/category-rules/run")
    assert run_1.status_code == 200, run_1.text
    assert run_1.json() == {
        "checked": 5,
        "updated": 3,
        "remaining_uncategorized": 2,
        "updates_by_category": [
            {"category": "Dining", "count": 1},
            {"category": "Shopping", "count": 1},
            {"category": "Subscriptions", "count": 1},
        ],
    }

    by_id = _transactions_by_id(client)
    assert by_id[tx_uncat["id"]]["category"] == "Subscriptions"
    assert by_id[tx_null["id"]]["category"] == "Shopping"
    assert by_id[tx_empty["id"]]["category"] == "Dining"
    assert by_id[tx_already_cat["id"]]["category"] == "Entertainment"
    assert by_id[tx_ignore["id"]]["category"] == "Uncategorized"
    assert by_id[tx_mystery["id"]]["category"] == "Uncategorized"

    # Immediate second run is a no-op with 2 remaining uncategorized rows.
    run_2 = client.post("/api/category-rules/run")
    assert run_2.status_code == 200, run_2.text
    assert run_2.json() == {
        "checked": 2,
        "updated": 0,
        "remaining_uncategorized": 2,
        "updates_by_category": [],
    }


def test_026_criterion_6_similar_keyword_suggestions_preview_and_errors(client):
    """Criterion 6: noisy merchant keyword suggestion, explicit keyword override, sample cap & order, 404/422."""
    checking_id = _create_account(client, "Checking", "checking")
    card_id = _create_account(client, "Card", "credit")

    expected_suggestions = [
        ("STARBUCKS STORE #12345 03/14/2026", "STARBUCKS"),
        ("TRADER JOE'S #142 03/14", "TRADER JOE'S"),
        ("TARGET T-1234 CARD ENDING 5678", "TARGET"),
        ("SQ *BLUE BOTTLE COFFEE 2026-03-10", "BLUE BOTTLE COFFEE"),
        ("AUDIBLE*Q33TP3UK3", "AUDIBLE"),
        ("NETFLIX.COM CARD XXXX9876", "NETFLIX.COM"),
        ("POS DEBIT WHOLEFDS MKT 10234 03-14", "WHOLEFDS MKT"),
        ("FRESH MARKET", "FRESH MARKET"),
        ("GAS N GO", "GAS N GO"),
        ("7-ELEVEN #4021 03/15", "7-ELEVEN"),
        ("#12345 03/14", "#12345 03/14"),
        ("POS PURCHASE SQ *CORNER BAKERY (4380) CARD ****5678", "CORNER BAKERY"),
    ]

    seeded_suggestion_txs: list[tuple[int, str]] = []
    for idx, (desc, expected_kw) in enumerate(expected_suggestions, start=1):
        acct = checking_id if idx % 2 == 1 else card_id
        tx = _create_tx(
            client,
            acct,
            f"2026-03-{idx:02d}",
            desc,
            -10.0 - idx,
            include_category=True,
            category="Uncategorized",
        )
        seeded_suggestion_txs.append((tx["id"], expected_kw))

    # Each source transaction returns expected suggested_keyword and excludes itself.
    first_starbucks_id = seeded_suggestion_txs[0][0]
    for tx_id, expected_kw in seeded_suggestion_txs:
        resp = client.get("/api/transactions/similar", params={"transaction_id": tx_id})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["suggested_keyword"] == expected_kw
        assert body["keyword"] == expected_kw
        assert tx_id not in [s["id"] for s in body["samples"]]
        if expected_kw == "#12345 03/14":
            # Substring "#12345 03/14" appears inside "STARBUCKS STORE #12345 03/14/2026", while excluding tx_id itself.
            assert body["matching_count"] == 1
            assert [s["id"] for s in body["samples"]] == [first_starbucks_id]
        else:
            assert body["matching_count"] == 0
            assert body["samples"] == []

    # Explicit keyword override while transaction_id is passed keeps suggested_keyword from source tx.
    override_resp = client.get(
        "/api/transactions/similar",
        params={"transaction_id": first_starbucks_id, "keyword": "  blue bottle  "},
    )
    assert override_resp.status_code == 200, override_resp.text
    override_body = override_resp.json()
    assert override_body["suggested_keyword"] == "STARBUCKS"
    assert override_body["keyword"] == "blue bottle"
    assert override_body["matching_count"] == 1
    assert override_body["samples"][0]["description"] == "SQ *BLUE BOTTLE COFFEE 2026-03-10"
    assert set(override_body["samples"][0].keys()) >= {
        "id",
        "date",
        "description",
        "amount",
        "account_name",
        "category",
    }

    # Literal SQL wildcard matching (% and _) on explicit keyword.
    tx_pct = _create_tx(
        client,
        card_id,
        "2026-03-20",
        "50% OFF OUTLET",
        -40.0,
        include_category=True,
        category="Uncategorized",
    )
    tx_under = _create_tx(
        client,
        card_id,
        "2026-03-21",
        "CLUB_CAFE DOWNTOWN",
        -18.0,
        include_category=True,
        category="Uncategorized",
    )

    pct_sim = client.get("/api/transactions/similar", params={"keyword": "%"})
    assert pct_sim.status_code == 200
    assert pct_sim.json()["matching_count"] == 1
    assert [s["id"] for s in pct_sim.json()["samples"]] == [tx_pct["id"]]

    under_sim = client.get("/api/transactions/similar", params={"keyword": "_"})
    assert under_sim.status_code == 200
    assert under_sim.json()["matching_count"] == 1
    assert [s["id"] for s in under_sim.json()["samples"]] == [tx_under["id"]]

    # Sample capping (default 5 and custom sample_limit), date DESC / id DESC order, and target exclusion.
    roast_uncat_ids: list[int] = []
    for day in ("2026-04-01", "2026-04-02", "2026-04-03", "2026-04-04", "2026-04-05", "2026-04-05"):
        tx = _create_tx(
            client,
            checking_id,
            day,
            f"ROAST HOUSE {day}",
            -7.50,
            include_category=True,
            category="Uncategorized",
        )
        roast_uncat_ids.append(tx["id"])

    # Already in target category Dining -> excluded; one in Travel -> counted in other_category_count.
    _create_tx(
        client,
        card_id,
        "2026-04-06",
        "ROAST HOUSE ALREADY DINING",
        -8.00,
        include_category=True,
        category="Dining",
    )
    _create_tx(
        client,
        card_id,
        "2026-04-07",
        "ROAST HOUSE AIRPORT",
        -9.00,
        include_category=True,
        category="Travel",
    )

    roast_sim = client.get(
        "/api/transactions/similar",
        params={"keyword": "roast house", "category": "Dining"},
    )
    assert roast_sim.status_code == 200, roast_sim.text
    roast_body = roast_sim.json()
    assert roast_body["suggested_keyword"] == "roast house"
    assert roast_body["keyword"] == "roast house"
    assert roast_body["safe_count"] == 6
    assert roast_body["other_category_count"] == 1
    assert roast_body["matching_count"] == 6
    assert len(roast_body["samples"]) == 5
    # Ordered by date DESC, id DESC: the two 2026-04-05 rows appear newest-id first, down to 2026-04-02.
    assert [s["id"] for s in roast_body["samples"]] == list(reversed(roast_uncat_ids[1:]))

    roast_limit_2 = client.get(
        "/api/transactions/similar",
        params={"keyword": "roast house", "category": "Dining", "sample_limit": 2},
    )
    assert roast_limit_2.status_code == 200
    assert roast_limit_2.json()["matching_count"] == 6
    assert [s["id"] for s in roast_limit_2.json()["samples"]] == [
        roast_uncat_ids[5],
        roast_uncat_ids[4],
    ]

    # Error handling: non-existent transaction_id -> 404; blank keyword, invalid sample_limit, or neither param -> 422.
    assert (
        client.get("/api/transactions/similar", params={"transaction_id": 999999}).status_code
        == 404
    )
    assert client.get("/api/transactions/similar", params={"keyword": ""}).status_code == 422
    assert client.get("/api/transactions/similar", params={"keyword": "   "}).status_code == 422
    assert (
        client.get(
            "/api/transactions/similar",
            params={"transaction_id": first_starbucks_id, "keyword": "   "},
        ).status_code
        == 422
    )
    for bad_limit in (0, 21):
        assert (
            client.get(
                "/api/transactions/similar",
                params={"keyword": "roast house", "sample_limit": bad_limit},
            ).status_code
            == 422
        )
    assert client.get("/api/transactions/similar").status_code == 422


def test_026_criterion_7_overwrite_safety_and_apply_similar(client):
    """Criterion 7: safe_count vs other_category_count and overwrite_other_categories guardrails."""
    acct_id = _create_account(client, "Demo Credit Card", "credit")

    # #1 source transaction (patched from Shopping to Dining, preserving PATCH response shape).
    tx1_init = _create_tx(
        client,
        acct_id,
        "2026-03-01",
        "STARBUCKS #01",
        -6.10,
        include_category=True,
        category="Shopping",
    )
    patch_tx1 = client.patch(f"/api/transactions/{tx1_init['id']}", json={"category": "Dining"})
    assert patch_tx1.status_code == 200, patch_tx1.text
    assert set(patch_tx1.json().keys()) >= {
        "id",
        "account_id",
        "account_name",
        "date",
        "description",
        "amount",
        "category",
        "import_batch_id",
    }
    tx1_id = tx1_init["id"]

    # #2 Uncategorized, #3 null, #4 empty string "", #5 Shopping, #6 Dining, #7 Travel, #8 FRESH MARKET.
    tx2 = _create_tx(
        client,
        acct_id,
        "2026-03-02",
        "STARBUCKS #02",
        -6.20,
        include_category=True,
        category="Uncategorized",
    )
    tx3 = _create_tx(
        client,
        acct_id,
        "2026-03-03",
        "STARBUCKS #03",
        -6.30,
    )
    assert tx3["category"] is None

    tx4 = _create_tx(
        client,
        acct_id,
        "2026-03-04",
        "STARBUCKS #04",
        -6.40,
        include_category=True,
        category="Uncategorized",
    )
    assert client.patch(f"/api/transactions/{tx4['id']}", json={"category": ""}).status_code == 200

    tx5 = _create_tx(
        client,
        acct_id,
        "2026-03-05",
        "STARBUCKS #05",
        -6.50,
        include_category=True,
        category="Shopping",
    )
    tx6 = _create_tx(
        client,
        acct_id,
        "2026-03-06",
        "STARBUCKS #06",
        -6.60,
        include_category=True,
        category="Dining",
    )
    tx7 = _create_tx(
        client,
        acct_id,
        "2026-03-07",
        "STARBUCKS #07",
        -6.70,
        include_category=True,
        category="Travel",
    )
    tx8 = _create_tx(
        client,
        acct_id,
        "2026-03-08",
        "FRESH MARKET",
        -45.00,
        include_category=True,
        category="Uncategorized",
    )

    # Without previous_category, #5 (Shopping) and #7 (Travel) are both treated as other categories.
    sim_no_prev = client.get(
        "/api/transactions/similar",
        params={"transaction_id": tx1_id, "category": "Dining"},
    )
    assert sim_no_prev.status_code == 200, sim_no_prev.text
    assert sim_no_prev.json()["safe_count"] == 3
    assert sim_no_prev.json()["other_category_count"] == 2
    assert sim_no_prev.json()["matching_count"] == 3

    # With previous_category=Shopping and overwrite_other_categories=false: safe=4 (#2-#5), other=1 (#7).
    sim_safe = client.get(
        "/api/transactions/similar",
        params={
            "transaction_id": tx1_id,
            "category": "Dining",
            "previous_category": "Shopping",
            "overwrite_other_categories": False,
        },
    )
    assert sim_safe.status_code == 200, sim_safe.text
    sim_safe_body = sim_safe.json()
    assert sim_safe_body["safe_count"] == 4
    assert sim_safe_body["other_category_count"] == 1
    assert sim_safe_body["matching_count"] == 4
    assert {s["id"] for s in sim_safe_body["samples"]} == {
        tx2["id"],
        tx3["id"],
        tx4["id"],
        tx5["id"],
    }

    # With overwrite_other_categories=true: matching_count becomes 5 (#2-#5 + #7); #1 and #6 still excluded.
    sim_overwrite = client.get(
        "/api/transactions/similar",
        params={
            "transaction_id": tx1_id,
            "category": "Dining",
            "previous_category": "Shopping",
            "overwrite_other_categories": True,
        },
    )
    assert sim_overwrite.status_code == 200, sim_overwrite.text
    sim_overwrite_body = sim_overwrite.json()
    assert sim_overwrite_body["safe_count"] == 4
    assert sim_overwrite_body["other_category_count"] == 1
    assert sim_overwrite_body["matching_count"] == 5
    assert {s["id"] for s in sim_overwrite_body["samples"]} == {
        tx2["id"],
        tx3["id"],
        tx4["id"],
        tx5["id"],
        tx7["id"],
    }

    # Apply with overwrite_other_categories=false, save_rule=false -> updates #2-#5, skips #7.
    apply_safe = client.post(
        "/api/transactions/apply-similar",
        json={
            "keyword": "STARBUCKS",
            "category": "Dining",
            "exclude_transaction_id": tx1_id,
            "previous_category": "Shopping",
            "overwrite_other_categories": False,
            "save_rule": False,
        },
    )
    assert apply_safe.status_code == 200, apply_safe.text
    assert apply_safe.json() == {
        "keyword": "STARBUCKS",
        "category": "Dining",
        "updated": 4,
        "skipped_other_category": 1,
        "rule_status": None,
        "rule": None,
    }

    by_id = _transactions_by_id(client)
    for dining_id in (tx1_id, tx2["id"], tx3["id"], tx4["id"], tx5["id"], tx6["id"]):
        assert by_id[dining_id]["category"] == "Dining"
    assert by_id[tx7["id"]]["category"] == "Travel"
    assert by_id[tx8["id"]]["category"] == "Uncategorized"
    assert client.get("/api/category-rules").json() == []

    # Second call with overwrite_other_categories=true -> updates #7, skipped_other_category=0.
    apply_overwrite = client.post(
        "/api/transactions/apply-similar",
        json={
            "keyword": "STARBUCKS",
            "category": "Dining",
            "exclude_transaction_id": tx1_id,
            "previous_category": "Shopping",
            "overwrite_other_categories": True,
            "save_rule": False,
        },
    )
    assert apply_overwrite.status_code == 200, apply_overwrite.text
    assert apply_overwrite.json() == {
        "keyword": "STARBUCKS",
        "category": "Dining",
        "updated": 1,
        "skipped_other_category": 0,
        "rule_status": None,
        "rule": None,
    }
    by_id_after = _transactions_by_id(client)
    assert by_id_after[tx7["id"]]["category"] == "Dining"
    assert by_id_after[tx8["id"]]["category"] == "Uncategorized"

    # Literal SQL wildcard safety on apply-similar (% matches only literal %, not FRESH MARKET).
    tx9 = _create_tx(
        client,
        acct_id,
        "2026-03-09",
        "50% OFF PROMO",
        -19.00,
        include_category=True,
        category="Uncategorized",
    )
    apply_pct = client.post(
        "/api/transactions/apply-similar",
        json={"keyword": "%", "category": "Shopping"},
    )
    assert apply_pct.status_code == 200, apply_pct.text
    assert apply_pct.json()["updated"] == 1
    by_id_pct = _transactions_by_id(client)
    assert by_id_pct[tx9["id"]]["category"] == "Shopping"
    assert by_id_pct[tx8["id"]]["category"] == "Uncategorized"

    # Validation & unknown category checks on apply-similar.
    for bad_kw in ("", "   ", "k" * 201):
        assert (
            client.post(
                "/api/transactions/apply-similar",
                json={"keyword": bad_kw, "category": "Dining"},
            ).status_code
            == 422
        )
    assert (
        client.post(
            "/api/transactions/apply-similar",
            json={"keyword": "STARBUCKS", "category": "   "},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/transactions/apply-similar",
            json={"keyword": "STARBUCKS", "category": "NotACategory"},
        ).status_code
        == 404
    )


def test_026_criterion_8_apply_similar_save_rule_upsert(client):
    """Criterion 8: save_rule=true creates, keeps unchanged, and updates category case-insensitively."""
    cats = _categories_by_name(client)

    # Create rule even when updated == 0 (empty transaction table).
    create_resp = client.post(
        "/api/transactions/apply-similar",
        json={
            "keyword": "  STARBUCKS  ",
            "category": "Dining",
            "save_rule": True,
        },
    )
    assert create_resp.status_code == 200, create_resp.text
    create_body = create_resp.json()
    assert create_body["keyword"] == "STARBUCKS"
    assert create_body["category"] == "Dining"
    assert create_body["updated"] == 0
    assert create_body["skipped_other_category"] == 0
    assert create_body["rule_status"] == "created"
    assert create_body["rule"] is not None
    rule_id = create_body["rule"]["id"]
    assert create_body["rule"] == {
        "id": rule_id,
        "keyword": "STARBUCKS",
        "category_id": cats["Dining"],
        "category_name": "Dining",
    }
    assert client.get("/api/category-rules").json() == [create_body["rule"]]

    # Same keyword (different case) + same category -> rule_status == "unchanged", still 1 rule.
    unchanged_resp = client.post(
        "/api/transactions/apply-similar",
        json={
            "keyword": "starbucks",
            "category": "Dining",
            "save_rule": True,
        },
    )
    assert unchanged_resp.status_code == 200, unchanged_resp.text
    unchanged_body = unchanged_resp.json()
    assert unchanged_body["rule_status"] == "unchanged"
    assert unchanged_body["rule"]["id"] == rule_id
    assert unchanged_body["rule"]["category_id"] == cats["Dining"]
    assert unchanged_body["rule"]["category_name"] == "Dining"
    assert len(client.get("/api/category-rules").json()) == 1

    # Same keyword (different case) + new category -> rule_status == "updated", still 1 rule.
    updated_resp = client.post(
        "/api/transactions/apply-similar",
        json={
            "keyword": "Starbucks",
            "category": "Groceries",
            "save_rule": True,
        },
    )
    assert updated_resp.status_code == 200, updated_resp.text
    updated_body = updated_resp.json()
    assert updated_body["rule_status"] == "updated"
    assert updated_body["rule"]["id"] == rule_id
    assert updated_body["rule"]["keyword"].lower() == "starbucks"
    assert updated_body["rule"]["category_id"] == cats["Groceries"]
    assert updated_body["rule"]["category_name"] == "Groceries"

    rules = client.get("/api/category-rules").json()
    assert len(rules) == 1
    assert rules[0]["id"] == rule_id
    assert rules[0]["category_id"] == cats["Groceries"]
    assert rules[0]["category_name"] == "Groceries"


def test_026_legacy_db_rows_and_updates_by_category_sort(client, db_conn):
    """Legacy blank/duplicate category_rules rows do not break boot or act as catch-alls; run sorts by (-count, category)."""
    cats = _categories_by_name(client)

    # Legacy DBs have no UNIQUE index on category_rules and may hold duplicate-case or blank rows.
    db_conn.execute(
        "INSERT INTO category_rules (keyword, category_id) VALUES (?, ?)",
        ("   ", cats["Dining"]),
    )
    db_conn.execute(
        "INSERT INTO category_rules (keyword, category_id) VALUES (?, ?)",
        ("cafe", cats["Dining"]),
    )
    db_conn.execute(
        "INSERT INTO category_rules (keyword, category_id) VALUES (?, ?)",
        ("CAFE", cats["Groceries"]),
    )
    db_conn.commit()

    rules_resp = client.get("/api/category-rules")
    assert rules_resp.status_code == 200, rules_resp.text
    cafe_rules = [r for r in rules_resp.json() if r["keyword"].strip().lower() == "cafe"]
    assert [r.get("category_name") for r in cafe_rules] == ["Dining", "Groceries"]

    acct_id = _create_account(client)
    # Blank legacy rule must not act as a catch-all during POST /api/transactions.
    unmatched_tx = _create_tx(client, acct_id, "2026-03-01", "UNMATCHED HARDWARE", -22.00)
    assert unmatched_tx["category"] is None

    # Seed two Shopping matches and one Dining match to verify (-count, category) sorting on /run.
    tx_m1 = _create_tx(
        client,
        acct_id,
        "2026-03-02",
        "OUTLET MALL #1",
        -30.00,
        include_category=True,
        category="Uncategorized",
    )
    tx_m2 = _create_tx(
        client,
        acct_id,
        "2026-03-03",
        "OUTLET MALL #2",
        -40.00,
        include_category=True,
        category="Uncategorized",
    )
    tx_cafe = _create_tx(
        client,
        acct_id,
        "2026-03-04",
        "CORNER CAFE",
        -11.00,
        include_category=True,
        category="Uncategorized",
    )
    patch_cafe = client.patch(
        f"/api/transactions/{tx_cafe['id']}",
        json={"category": "Uncategorized"},
    )
    assert patch_cafe.status_code == 200, patch_cafe.text
    assert patch_cafe.json()["category"] == "Uncategorized"

    assert (
        client.post(
            "/api/category-rules",
            json={"keyword": "outlet mall", "category_id": cats["Shopping"]},
        ).status_code
        == 200
    )

    run_resp = client.post("/api/category-rules/run")
    assert run_resp.status_code == 200, run_resp.text
    assert run_resp.json() == {
        "checked": 4,
        "updated": 3,
        "remaining_uncategorized": 1,
        "updates_by_category": [
            {"category": "Shopping", "count": 2},
            {"category": "Dining", "count": 1},
        ],
    }

    by_id = _transactions_by_id(client)
    assert by_id[unmatched_tx["id"]]["category"] is None
    assert by_id[tx_m1["id"]]["category"] == "Shopping"
    assert by_id[tx_m2["id"]]["category"] == "Shopping"
    assert by_id[tx_cafe["id"]]["category"] == "Dining"
