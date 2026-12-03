"""Tests for the accounts.tax_treatment column, migration, and API validation."""

import sqlite3

import backend.database as database


def test_migration_adds_tax_treatment_column(test_db):
    conn = sqlite3.connect(test_db)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(accounts)")}
    finally:
        conn.close()
    assert "tax_treatment" in columns


def test_migration_is_idempotent(test_db):
    # init_db() ran once via the fixture; run it again — must not raise.
    database.init_db()
    conn = sqlite3.connect(test_db)
    try:
        columns = [row[1] for row in conn.execute("PRAGMA table_info(accounts)")]
    finally:
        conn.close()
    assert columns.count("tax_treatment") == 1


def test_create_account_with_tax_treatment(client):
    resp = client.post(
        "/api/accounts",
        json={"name": "Roth IRA Test", "type": "retirement", "tax_treatment": "roth"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["tax_treatment"] == "roth"

    listed = client.get("/api/accounts").json()
    match = [a for a in listed if a["id"] == body["id"]]
    assert match and match[0]["tax_treatment"] == "roth"


def test_create_account_without_tax_treatment_defaults_null(client):
    resp = client.post(
        "/api/accounts",
        json={"name": "Plain Checking", "type": "checking"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["tax_treatment"] is None


def test_create_account_rejects_invalid_tax_treatment(client):
    resp = client.post(
        "/api/accounts",
        json={"name": "Bad", "type": "retirement", "tax_treatment": "tax-free-magic"},
    )
    assert resp.status_code == 400


def test_patch_account_tax_treatment(client):
    created = client.post(
        "/api/accounts", json={"name": "401k Test", "type": "retirement"}
    ).json()
    resp = client.patch(
        f"/api/accounts/{created['id']}", json={"tax_treatment": "pretax"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["tax_treatment"] == "pretax"


def test_patch_account_rejects_invalid_tax_treatment(client):
    created = client.post(
        "/api/accounts", json={"name": "401k Test 2", "type": "retirement"}
    ).json()
    resp = client.patch(
        f"/api/accounts/{created['id']}", json={"tax_treatment": "sideways"}
    )
    assert resp.status_code == 400


def test_patch_account_can_clear_tax_treatment(client):
    created = client.post(
        "/api/accounts",
        json={"name": "Clearable", "type": "savings", "tax_treatment": "taxable"},
    ).json()
    resp = client.patch(
        f"/api/accounts/{created['id']}", json={"tax_treatment": None}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["tax_treatment"] is None
