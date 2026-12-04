"""Tests for unvested equity compensation (equity_grants).

Unvested RSUs are real future wealth but not owned yet: GET /api/equity-grants
exposes the grants + summary, and GET /api/networth reports the unvested value
as a SEPARATE figure (unvested_equity_value) that must never leak into
totals.net_worth. Vested value counts in net worth only via the normal
net_worth_snapshot mechanism on the equity account.
"""


def _create_account(client, name, type_, tax_treatment=None):
    resp = client.post(
        "/api/accounts",
        json={"name": name, "type": type_, "tax_treatment": tax_treatment},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _snapshot(client, account_id, balance, month="2025-11"):
    resp = client.post(
        "/api/networth",
        json={"month": month, "account_id": account_id, "balance": balance},
    )
    assert resp.status_code == 200, resp.text


def _seed_grant(
    db_conn,
    account_id,
    award_year,
    grant_price,
    vested_quantity,
    unvested_quantity,
    current_value,
    next_vest_date,
    as_of_date="2025-11-30",
):
    db_conn.execute(
        """
        INSERT INTO equity_grants
            (account_id, award_year, grant_price, vested_quantity,
             unvested_quantity, current_value, next_vest_date, as_of_date)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            account_id,
            award_year,
            grant_price,
            vested_quantity,
            unvested_quantity,
            current_value,
            next_vest_date,
            as_of_date,
        ),
    )
    db_conn.commit()


def test_equity_grants_endpoint_totals(client, db_conn):
    equity = _create_account(client, "Company RSU Plan", "investment", "taxable")

    # Grant A: partially vested. current_value covers vested+unvested;
    # per-share value = current_value / total qty, so vested value =
    # 40 * (12000/120) = 4000 and unvested = 80 * 100 = 8000.
    _seed_grant(db_conn, equity["id"], 2023, 85.0, 40.0, 80.0, 12000.0, "2026-01-15")
    # Grant B: fully unvested.
    _seed_grant(db_conn, equity["id"], 2024, 110.0, 0.0, 50.0, 6500.0, "2025-12-10")

    data = client.get("/api/equity-grants").json()

    # Grouped by account.
    assert len(data["accounts"]) == 1
    acct = data["accounts"][0]
    assert acct["account_id"] == equity["id"]
    assert acct["account_name"] == "Company RSU Plan"
    grants = {g["award_year"]: g for g in acct["grants"]}
    assert set(grants) == {2023, 2024}

    g23 = grants[2023]
    assert g23["grant_price"] == 85.0
    assert g23["vested_quantity"] == 40.0
    assert g23["unvested_quantity"] == 80.0
    assert g23["current_value"] == 12000.0
    assert g23["vested_value"] == 4000.0
    assert g23["unvested_value"] == 8000.0
    assert g23["next_vest_date"] == "2026-01-15"

    g24 = grants[2024]
    assert g24["vested_value"] == 0.0
    assert g24["unvested_value"] == 6500.0

    summary = data["summary"]
    assert summary["total_vested_value"] == 4000.0
    assert summary["total_unvested_value"] == 8000.0 + 6500.0
    # Earliest upcoming vest date across all grants.
    assert summary["next_vest_date"] == "2025-12-10"


def test_networth_excludes_unvested_but_includes_vested_via_snapshot(client, db_conn):
    """net_worth must NOT include the unvested portion. Vested value counts via
    the account's normal net_worth_snapshot, like every other investment."""
    checking = _create_account(client, "Metro Checking", "checking", "taxable")
    equity = _create_account(client, "Company RSU Plan", "investment", "taxable")

    _snapshot(client, checking["id"], 5000.0)
    # Vested portion recorded as a plain snapshot on the equity account.
    _snapshot(client, equity["id"], 4000.0)

    _seed_grant(db_conn, equity["id"], 2023, 85.0, 40.0, 80.0, 12000.0, "2026-01-15")
    _seed_grant(db_conn, equity["id"], 2024, 110.0, 0.0, 50.0, 6500.0, "2025-12-10")

    data = client.get("/api/networth").json()

    # Vested (snapshot) money IS in net worth; unvested is NOT.
    assert data["totals"]["assets"] == 9000.0
    assert data["totals"]["net_worth"] == 9000.0
    by_type = {e["type"]: e["total"] for e in data["by_type"]}
    assert by_type["investment"] == 4000.0

    # Unvested value is its own clearly separate figure.
    assert data["unvested_equity_value"] == 14500.0


def test_networth_unvested_zero_when_no_grants(client):
    acct = _create_account(client, "Plain Checking", "checking")
    _snapshot(client, acct["id"], 100.0)
    data = client.get("/api/networth").json()
    assert data["unvested_equity_value"] == 0.0
    assert data["totals"]["net_worth"] == 100.0


def test_equity_grants_endpoint_empty(client):
    data = client.get("/api/equity-grants").json()
    assert data["accounts"] == []
    assert data["summary"]["total_unvested_value"] == 0.0
    assert data["summary"]["total_vested_value"] == 0.0
    assert data["summary"]["next_vest_date"] is None
