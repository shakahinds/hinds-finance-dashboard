"""Tests for the 401(k) contribution-source breakdown (retirement_contribution_sources).

A real 401(k) can hold Before-tax, Roth, Company Match, and Profit Sharing
money in ONE account. When breakdown rows exist for an account's latest
available month, GET /api/retirement/accounts must derive that account's
pretax/roth split from the source rows — while plain accounts (no breakdown
rows) keep the existing whole-balance-by-tax_treatment behavior, and the
overall totals combine both kinds correctly.
"""


def _create_account(client, name, type_, tax_treatment=None, owner=None):
    resp = client.post(
        "/api/accounts",
        json={"name": name, "type": type_, "tax_treatment": tax_treatment, "owner": owner},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _snapshot(client, account_id, balance, month="2025-11"):
    resp = client.post(
        "/api/networth",
        json={"month": month, "account_id": account_id, "balance": balance},
    )
    assert resp.status_code == 200, resp.text


def _seed_source(db_conn, account_id, month, source_name, tax_bucket, balance):
    db_conn.execute(
        """
        INSERT INTO retirement_contribution_sources
            (account_id, month, source_name, tax_bucket, balance)
        VALUES (?, ?, ?, ?, ?)
        """,
        (account_id, month, source_name, tax_bucket, balance),
    )
    db_conn.commit()


def test_source_breakdown_drives_account_and_overall_buckets(client, db_conn):
    """An account with source rows gets its pretax/roth split from the LATEST
    month of breakdown rows; a plain account keeps the lump behavior; the
    overall totals fold both together."""
    k401 = _create_account(client, "Acme 401k", "retirement", "pretax")
    plain_ira = _create_account(client, "Summit Rollover IRA", "retirement", "pretax")
    plain_roth = _create_account(client, "Summit Roth IRA", "retirement", "roth")

    # Snapshot on the 401k is deliberately DIFFERENT from the source-row sum,
    # proving the buckets come from the breakdown rows, not the lump snapshot.
    _snapshot(client, k401["id"], 1400000.0)
    _snapshot(client, plain_ira["id"], 50000.0)
    _snapshot(client, plain_roth["id"], 20000.0)

    # Older month rows must be ignored in favor of the latest month.
    _seed_source(db_conn, k401["id"], "2025-10", "Before-tax", "pretax", 900000.0)
    _seed_source(db_conn, k401["id"], "2025-10", "Roth 401(k)", "roth", 40000.0)

    # Latest month ('2025-11') — the rows that must drive the split.
    _seed_source(db_conn, k401["id"], "2025-11", "Before-tax", "pretax", 812000.0)
    _seed_source(db_conn, k401["id"], "2025-11", "Roth 401(k)", "roth", 38000.0)
    _seed_source(db_conn, k401["id"], "2025-11", "Company Match", "pretax", 301000.0)
    _seed_source(db_conn, k401["id"], "2025-11", "Profit Sharing", "pretax", 41000.0)

    data = client.get("/api/retirement/accounts").json()
    entries = {a["id"]: a for a in data["accounts"]}

    # --- Per-account split for the breakdown account ---
    k401_entry = entries[k401["id"]]
    expected_pretax = 812000.0 + 301000.0 + 41000.0  # 1,154,000
    assert k401_entry["pretax_balance"] == expected_pretax
    assert k401_entry["roth_balance"] == 38000.0
    assert k401_entry["has_source_breakdown"] is True

    # Raw breakdown exposed for the frontend, latest month only.
    sources = {s["source_name"]: s for s in k401_entry["sources"]}
    assert set(sources) == {"Before-tax", "Roth 401(k)", "Company Match", "Profit Sharing"}
    assert sources["Before-tax"]["balance"] == 812000.0
    assert sources["Before-tax"]["tax_bucket"] == "pretax"
    assert sources["Roth 401(k)"]["balance"] == 38000.0
    assert sources["Roth 401(k)"]["tax_bucket"] == "roth"
    assert sources["Company Match"]["balance"] == 301000.0
    assert sources["Profit Sharing"]["balance"] == 41000.0

    # --- Plain accounts keep today's behavior exactly ---
    ira_entry = entries[plain_ira["id"]]
    assert ira_entry["has_source_breakdown"] is False
    assert ira_entry["sources"] == []
    assert ira_entry["pretax_balance"] == 50000.0
    assert ira_entry["roth_balance"] == 0.0

    roth_entry = entries[plain_roth["id"]]
    assert roth_entry["pretax_balance"] == 0.0
    assert roth_entry["roth_balance"] == 20000.0

    # --- Overall totals combine breakdown + plain accounts ---
    assert data["pretax_total"] == expected_pretax + 50000.0
    assert data["roth_total"] == 38000.0 + 20000.0


def test_accounts_without_breakdown_unchanged(client):
    """Pure regression guard: with zero breakdown rows anywhere, the endpoint
    behaves exactly as before (whole balance assigned by tax_treatment)."""
    k401 = _create_account(client, "Plain 401k", "retirement", "pretax")
    roth = _create_account(client, "Roth IRA", "retirement", "roth")
    _snapshot(client, k401["id"], 100000.0)
    _snapshot(client, roth["id"], 25000.0)

    data = client.get("/api/retirement/accounts").json()
    assert data["pretax_total"] == 100000.0
    assert data["roth_total"] == 25000.0
    entries = {a["id"]: a for a in data["accounts"]}
    assert entries[k401["id"]]["balance"] == 100000.0
    assert entries[k401["id"]]["has_source_breakdown"] is False


def test_breakdown_account_without_snapshot_still_counted(client, db_conn):
    """An account whose balance exists only as source rows (no net worth
    snapshot yet) must still contribute to the bucket totals and not be
    flagged as needing a snapshot-blocked balance."""
    k401 = _create_account(client, "Breakdown Only 401k", "retirement", "pretax")
    _seed_source(db_conn, k401["id"], "2025-11", "Before-tax", "pretax", 10000.0)
    _seed_source(db_conn, k401["id"], "2025-11", "Roth 401(k)", "roth", 2000.0)

    data = client.get("/api/retirement/accounts").json()
    entry = {a["id"]: a for a in data["accounts"]}[k401["id"]]
    assert entry["pretax_balance"] == 10000.0
    assert entry["roth_balance"] == 2000.0
    assert entry["balance"] == 12000.0  # derived from sources
    assert entry["needs_snapshot"] is False
    assert data["pretax_total"] == 10000.0
    assert data["roth_total"] == 2000.0
