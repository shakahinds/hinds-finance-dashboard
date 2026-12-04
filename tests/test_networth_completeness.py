"""Tests for net worth completeness: snapshot-less accounts must never be
silently dropped from GET /api/networth, and GET /api/accounts/missing-snapshot
lists them."""


def _create_account(client, name, type_, tax_treatment=None):
    resp = client.post(
        "/api/accounts",
        json={"name": name, "type": type_, "tax_treatment": tax_treatment},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_account_with_snapshot_shows_balance(client):
    acct = _create_account(client, "Snap Checking", "checking", "taxable")
    resp = client.post(
        "/api/networth",
        json={"month": "2025-11", "account_id": acct["id"], "balance": 1234.56},
    )
    assert resp.status_code == 200, resp.text

    data = client.get("/api/networth").json()
    entries = {a["account_id"]: a for a in data["accounts"]}
    entry = entries[acct["id"]]
    assert entry["balance"] == 1234.56
    assert entry["needs_snapshot"] is False
    assert entry["month"] == "2025-11"


def test_account_without_snapshot_is_not_dropped(client):
    with_snap = _create_account(client, "Has Snapshot", "savings")
    without_snap = _create_account(client, "No Snapshot Yet", "credit")
    client.post(
        "/api/networth",
        json={"month": "2025-11", "account_id": with_snap["id"], "balance": 500.0},
    )

    data = client.get("/api/networth").json()
    entries = {a["account_id"]: a for a in data["accounts"]}

    assert with_snap["id"] in entries
    assert without_snap["id"] in entries, "snapshot-less account was silently dropped"
    missing_entry = entries[without_snap["id"]]
    assert missing_entry["balance"] is None
    assert missing_entry["needs_snapshot"] is True


def test_account_without_snapshot_in_queried_range_flagged(client):
    acct = _create_account(client, "Old Snapshot Only", "investment")
    client.post(
        "/api/networth",
        json={"month": "2024-01", "account_id": acct["id"], "balance": 9000.0},
    )

    # Query a range that excludes the account's only snapshot.
    data = client.get("/api/networth", params={"month": "2025-06"}).json()
    entries = {a["account_id"]: a for a in data["accounts"]}
    entry = entries[acct["id"]]
    assert entry["balance"] is None
    assert entry["needs_snapshot"] is True


def test_missing_snapshot_endpoint(client):
    with_snap = _create_account(client, "Covered Account", "checking")
    without_snap = _create_account(client, "Uncovered Account", "savings")
    client.post(
        "/api/networth",
        json={"month": "2025-10", "account_id": with_snap["id"], "balance": 42.0},
    )

    resp = client.get("/api/accounts/missing-snapshot")
    assert resp.status_code == 200, resp.text
    missing_ids = {a["id"] for a in resp.json()}
    assert without_snap["id"] in missing_ids
    assert with_snap["id"] not in missing_ids


def test_totals_include_accounts_whose_latest_snapshot_is_an_older_month(client):
    """Regression: an account whose own most recent snapshot is from an earlier
    month than some other account's latest snapshot must still be counted in
    the current totals and by_type breakdown.

    Real-world scenario: Acme 401(k) has snapshots through 2026-11,
    while real estate and two Summit IRAs have 2026-12 snapshots. The old
    code picked one global latest_month (2026-12) and summed only snapshots
    exactly matching it, silently dropping the 401(k)'s $1,250,000.00.
    """
    k401 = _create_account(client, "Acme 401k", "retirement", "pretax")
    house = _create_account(client, "Primary Residence", "real_estate")
    ira_a = _create_account(client, "Summit IRA A", "retirement", "pretax")
    ira_b = _create_account(client, "Summit IRA B", "retirement", "roth")

    # 401(k)'s latest snapshot is month M (2026-11)...
    client.post(
        "/api/networth",
        json={"month": "2026-11", "account_id": k401["id"], "balance": 1250000.00},
    )
    # ...while every other account's latest snapshot is month M+1 (2026-12).
    client.post(
        "/api/networth",
        json={"month": "2026-12", "account_id": house["id"], "balance": 850000.0},
    )
    client.post(
        "/api/networth",
        json={"month": "2026-12", "account_id": ira_a["id"], "balance": 500000.0},
    )
    client.post(
        "/api/networth",
        json={"month": "2026-12", "account_id": ira_b["id"], "balance": 212500.00},
    )

    data = client.get("/api/networth").json()

    expected_retirement = 1250000.00 + 500000.0 + 212500.00
    expected_assets = expected_retirement + 850000.0

    by_type = {e["type"]: e["total"] for e in data["by_type"]}
    assert by_type["retirement"] == round(expected_retirement, 2), (
        "401(k) with an older latest snapshot was dropped from by_type"
    )
    assert by_type["real_estate"] == 850000.0
    assert data["totals"]["assets"] == round(expected_assets, 2)
    assert data["totals"]["net_worth"] == round(expected_assets, 2)


def test_networth_totals_unaffected_by_missing_accounts(client):
    asset = _create_account(client, "Asset Acct", "checking")
    _create_account(client, "Snapshot-less Acct", "loan")
    client.post(
        "/api/networth",
        json={"month": "2025-11", "account_id": asset["id"], "balance": 100.0},
    )

    data = client.get("/api/networth").json()
    assert data["totals"]["assets"] == 100.0
    assert data["totals"]["net_worth"] == 100.0
