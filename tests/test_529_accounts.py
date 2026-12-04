"""Tests for 529 education savings accounts: the '529' account type, the
accounts.beneficiary column, and net worth by_type inclusion."""

import sqlite3

import backend.database as database


def test_migration_adds_beneficiary_column(test_db):
    conn = sqlite3.connect(test_db)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(accounts)")}
    finally:
        conn.close()
    assert "beneficiary" in columns


def test_migrations_are_idempotent(test_db):
    # init_db() ran once via the fixture; run it again — must not raise and
    # must not duplicate the beneficiary column.
    database.init_db()
    conn = sqlite3.connect(test_db)
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(accounts)")]
        table_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'accounts'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert columns.count("beneficiary") == 1
    assert "'529'" in table_sql


def test_529_account_type_accepted(client):
    resp = client.post("/api/accounts", json={"name": "NY 529", "type": "529"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["type"] == "529"


def test_beneficiary_round_trips_through_accounts_api(client):
    resp = client.post(
        "/api/accounts",
        json={
            "name": "NY 529 College Savings",
            "type": "529",
            "owner": "Candace",
            "beneficiary": "Caylee",
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["beneficiary"] == "Caylee"
    # beneficiary is distinct from owner — both must survive.
    assert body["owner"] == "Candace"

    listed = client.get("/api/accounts").json()
    match = [a for a in listed if a["id"] == body["id"]]
    assert match, "created 529 account missing from GET /api/accounts"
    assert match[0]["beneficiary"] == "Caylee"
    assert match[0]["owner"] == "Candace"


def test_beneficiary_defaults_null(client):
    resp = client.post(
        "/api/accounts", json={"name": "Plain Checking Ben", "type": "checking"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["beneficiary"] is None


def test_patch_account_beneficiary(client):
    created = client.post(
        "/api/accounts", json={"name": "529 Patchable", "type": "529"}
    ).json()
    resp = client.patch(
        f"/api/accounts/{created['id']}", json={"beneficiary": "Jordan"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["beneficiary"] == "Jordan"

    resp = client.patch(
        f"/api/accounts/{created['id']}", json={"beneficiary": None}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["beneficiary"] is None


def test_529_appears_in_networth_totals_and_by_type(client):
    resp = client.post(
        "/api/accounts",
        json={"name": "NY 529 College Savings", "type": "529", "beneficiary": "Caylee"},
    )
    assert resp.status_code == 200, resp.text
    acct = resp.json()

    resp = client.post(
        "/api/networth",
        json={"month": "2025-11", "account_id": acct["id"], "balance": 15000.0},
    )
    assert resp.status_code == 200, resp.text

    data = client.get("/api/networth").json()

    by_type = {b["type"]: b["total"] for b in data["by_type"]}
    assert by_type.get("529") == 15000.0

    # Counts as a normal asset, not a liability.
    assert data["totals"]["assets"] >= 15000.0
    assert data["totals"]["net_worth"] >= 15000.0

    entries = {a["account_id"]: a for a in data["accounts"]}
    assert acct["id"] in entries
    assert entries[acct["id"]]["balance"] == 15000.0
