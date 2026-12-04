"""Tests for life insurance policy tracking (insurance_policies).

Two policy kinds modeled deliberately differently:
  - TERM: pure coverage. Zero cash value, zero net-worth asset. face_amount
    is informational coverage only and must NEVER appear in net worth.
  - WHOLE LIFE: cash value is a real net-worth asset tracked via the normal
    net_worth_snapshots mechanism on the policy's 'insurance' account; the
    death benefit (face_amount) is still coverage-only and must never be
    added to net worth.

GET /api/insurance-policies groups policies by account, reporting each
account's current cash value (latest snapshot, 0 if none) clearly separate
from face_amount, plus a summary of term coverage / whole-life coverage /
total whole-life cash value.
"""


def _create_account(client, name, type_="insurance"):
    resp = client.post("/api/accounts", json={"name": name, "type": type_})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _snapshot(client, account_id, balance, month="2025-11"):
    resp = client.post(
        "/api/networth",
        json={"month": month, "account_id": account_id, "balance": balance},
    )
    assert resp.status_code == 200, resp.text


def _seed_policy(
    db_conn,
    account_id,
    policy_number,
    insured_name,
    policy_type,
    face_amount,
    beneficiary=None,
    annual_premium=None,
    effective_date=None,
    status=None,
    as_of_date="2025-11-30",
    monthly_benefit=None,
):
    db_conn.execute(
        """
        INSERT INTO insurance_policies
            (account_id, policy_number, insured_name, policy_type, face_amount,
             monthly_benefit, beneficiary, annual_premium, effective_date,
             status, as_of_date)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            account_id,
            policy_number,
            insured_name,
            policy_type,
            face_amount,
            monthly_benefit,
            beneficiary,
            annual_premium,
            effective_date,
            status,
            as_of_date,
        ),
    )
    db_conn.commit()


def test_insurance_account_type_accepted(client):
    acct = _create_account(client, "MassMutual Whole Life")
    assert acct["type"] == "insurance"


def test_policy_type_check_constraint(client, db_conn):
    import sqlite3

    import pytest

    acct = _create_account(client, "Bad Policy Account")
    with pytest.raises(sqlite3.IntegrityError):
        _seed_policy(db_conn, acct["id"], "X-1", "Shaka", "universal", 100000.0)


def test_insurance_policies_endpoint_grouping_and_summary(client, db_conn):
    whole = _create_account(client, "MassMutual Whole Life")
    term = _create_account(client, "Banner Term Life")

    # Whole-life cash value is a normal snapshot on the insurance account.
    _snapshot(client, whole["id"], 18500.0, month="2025-10")
    _snapshot(client, whole["id"], 19000.0, month="2025-11")  # latest wins

    _seed_policy(
        db_conn,
        whole["id"],
        "WL-123",
        "Shaka",
        "whole_life",
        500000.0,
        beneficiary="Candy",
        annual_premium=6000.0,
        effective_date="2015-06-01",
        status="premium_paying",
    )
    _seed_policy(
        db_conn,
        term["id"],
        "T-789",
        "Candy",
        "term",
        2000000.0,
        beneficiary="Shaka",
        annual_premium=950.0,
        effective_date="2022-01-15",
        status="premium_paying",
    )

    data = client.get("/api/insurance-policies").json()

    accounts = {a["account_id"]: a for a in data["accounts"]}
    assert set(accounts) == {whole["id"], term["id"]}

    wl_acct = accounts[whole["id"]]
    assert wl_acct["account_name"] == "MassMutual Whole Life"
    # Cash value comes from the LATEST snapshot and is labeled as its own field.
    assert wl_acct["cash_value"] == 19000.0
    assert len(wl_acct["policies"]) == 1
    wl = wl_acct["policies"][0]
    assert wl["policy_number"] == "WL-123"
    assert wl["insured_name"] == "Shaka"
    assert wl["policy_type"] == "whole_life"
    assert wl["face_amount"] == 500000.0
    assert wl["beneficiary"] == "Candy"
    assert wl["annual_premium"] == 6000.0
    assert wl["effective_date"] == "2015-06-01"
    assert wl["status"] == "premium_paying"

    term_acct = accounts[term["id"]]
    # Term has no snapshots: cash value is 0, never null/missing.
    assert term_acct["cash_value"] == 0.0
    tp = term_acct["policies"][0]
    assert tp["policy_type"] == "term"
    assert tp["face_amount"] == 2000000.0

    summary = data["summary"]
    assert summary["total_term_coverage"] == 2000000.0
    assert summary["total_whole_life_coverage"] == 500000.0
    assert summary["total_whole_life_cash_value"] == 19000.0


def test_disability_policy_round_trip_and_summary(client, db_conn):
    """Disability (long-term disability income insurance):
    - face_amount is NULL (no lump-sum death benefit) — must not crash anything;
    - monthly_benefit carries the income-replacement figure;
    - cash value is $0 (same mechanism as term — no snapshots, no asset);
    - EXCLUDED from term and whole-life coverage totals;
    - INCLUDED in its own summary figure: total_disability_monthly_benefit.
    """
    term = _create_account(client, "Banner Term Life")
    ltd = _create_account(client, "Guardian LTD")

    _seed_policy(
        db_conn,
        term["id"],
        "T-789",
        "Candy",
        "term",
        2000000.0,
        annual_premium=950.0,
        status="premium_paying",
    )
    _seed_policy(
        db_conn,
        ltd["id"],
        "LTD-42",
        "Shaka",
        "disability",
        None,  # no face amount for disability
        beneficiary=None,
        annual_premium=1200.0,
        effective_date="2024-03-01",
        status="premium_paying",
        monthly_benefit=7500.0,
    )

    data = client.get("/api/insurance-policies").json()
    accounts = {a["account_id"]: a for a in data["accounts"]}

    ltd_acct = accounts[ltd["id"]]
    # Same mechanism as term: no snapshots -> $0 cash value, never null/missing.
    assert ltd_acct["cash_value"] == 0.0
    dp = ltd_acct["policies"][0]
    assert dp["policy_type"] == "disability"
    assert dp["monthly_benefit"] == 7500.0
    assert dp["face_amount"] is None
    assert dp["annual_premium"] == 1200.0
    assert dp["effective_date"] == "2024-03-01"
    assert dp["status"] == "premium_paying"

    # Term/whole-life policies carry monthly_benefit as null, not missing.
    tp = accounts[term["id"]]["policies"][0]
    assert tp["monthly_benefit"] is None

    summary = data["summary"]
    # Disability must not leak into the coverage totals...
    assert summary["total_term_coverage"] == 2000000.0
    assert summary["total_whole_life_coverage"] == 0.0
    assert summary["total_whole_life_cash_value"] == 0.0
    # ...but gets its own figure.
    assert summary["total_disability_monthly_benefit"] == 7500.0


def test_insurance_policies_endpoint_empty(client):
    data = client.get("/api/insurance-policies").json()
    assert data["accounts"] == []
    assert data["summary"]["total_term_coverage"] == 0.0
    assert data["summary"]["total_whole_life_coverage"] == 0.0
    assert data["summary"]["total_whole_life_cash_value"] == 0.0
    assert data["summary"]["total_disability_monthly_benefit"] == 0.0


def test_networth_counts_whole_life_cash_value_but_never_face_amount(client, db_conn):
    """The core net-worth guarantee:
    - whole-life cash value (a normal snapshot on an 'insurance' account)
      IS counted in totals and by_type under 'insurance';
    - a term-only account with no snapshot contributes exactly $0;
    - face_amount (coverage) appears NOWHERE in net worth totals."""
    checking = _create_account(client, "Metro Checking", type_="checking")
    whole = _create_account(client, "MassMutual Whole Life")
    term = _create_account(client, "Banner Term Life")

    _snapshot(client, checking["id"], 5000.0)
    _snapshot(client, whole["id"], 19000.0)  # cash value — real asset
    # term account: deliberately NO snapshot.

    _seed_policy(db_conn, whole["id"], "WL-123", "Shaka", "whole_life", 500000.0)
    _seed_policy(db_conn, term["id"], "T-789", "Candy", "term", 2000000.0)

    data = client.get("/api/networth").json()

    # Cash value in, face amounts out: 5000 checking + 19000 whole-life cash.
    assert data["totals"]["assets"] == 24000.0
    assert data["totals"]["net_worth"] == 24000.0

    by_type = {e["type"]: e["total"] for e in data["by_type"]}
    assert by_type["insurance"] == 19000.0
    assert by_type["checking"] == 5000.0

    # Neither face amount (500k / 2M) leaks into ANY net worth figure.
    flat = [data["totals"]["assets"], data["totals"]["net_worth"]]
    flat += [e["total"] for e in data["by_type"]]
    flat += [m["net_worth"] for m in data["net_worth_by_month"]]
    assert 500000.0 not in flat
    assert 2000000.0 not in flat
    assert 2500000.0 not in flat

    # The term account is still visible in the per-account view (needs a
    # snapshot), it just contributes nothing to totals.
    acct_view = {a["account_id"]: a for a in data["accounts"]}
    assert acct_view[term["id"]]["balance"] is None
    assert acct_view[term["id"]]["needs_snapshot"] is True
