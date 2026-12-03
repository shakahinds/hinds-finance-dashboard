"""Tests for the tax-aware Retirement tab backend (DESIGN section 3):

- GET /api/retirement/accounts: lists type='retirement' accounts with latest
  snapshot balance (null + needs_snapshot when none), plus pretax/roth/taxable
  bucket totals.
- /api/retirement: current_balance is DERIVED from the buckets when any
  retirement/investment account exists; manual entry is a fallback only when
  there are zero such accounts.
- compute_projection grows pretax/roth/taxable as separate buckets, reports
  the per-year split and an after-tax pretax figure, and surfaces RMD timing.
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


# ---------------------------------------------------------------------------
# GET /api/retirement/accounts
# ---------------------------------------------------------------------------

def test_retirement_accounts_includes_account_without_snapshot(client):
    acct = _create_account(client, "Summit Trad IRA", "retirement", "pretax", "Shaka")

    data = client.get("/api/retirement/accounts").json()
    entries = {a["id"]: a for a in data["accounts"]}
    assert acct["id"] in entries, "snapshot-less retirement account was dropped"
    entry = entries[acct["id"]]
    assert entry["balance"] is None
    assert entry["needs_snapshot"] is True
    assert entry["tax_treatment"] == "pretax"
    assert entry["owner"] == "Shaka"


def test_retirement_accounts_bucket_totals(client):
    k401 = _create_account(client, "Acme 401k", "retirement", "pretax")
    ira = _create_account(client, "Summit Rollover IRA", "retirement", "pretax")
    roth = _create_account(client, "Roth IRA", "retirement", "roth")
    brokerage = _create_account(client, "Northstar Brokerage", "investment", "taxable")
    # A checking account must NOT leak into any bucket.
    checking = _create_account(client, "Metro Checking", "checking", "taxable")

    _snapshot(client, k401["id"], 100000.0)
    _snapshot(client, ira["id"], 50000.0)
    _snapshot(client, roth["id"], 20000.0)
    _snapshot(client, brokerage["id"], 30000.0)
    _snapshot(client, checking["id"], 5000.0)

    data = client.get("/api/retirement/accounts").json()
    assert data["pretax_total"] == 150000.0
    assert data["roth_total"] == 20000.0
    assert data["taxable_investable_total"] == 30000.0
    # Only retirement accounts are listed individually.
    listed_ids = {a["id"] for a in data["accounts"]}
    assert brokerage["id"] not in listed_ids
    assert checking["id"] not in listed_ids


def test_retirement_accounts_uses_latest_snapshot(client):
    acct = _create_account(client, "401k", "retirement", "pretax")
    _snapshot(client, acct["id"], 90000.0, month="2025-01")
    _snapshot(client, acct["id"], 110000.0, month="2025-11")

    data = client.get("/api/retirement/accounts").json()
    entry = next(a for a in data["accounts"] if a["id"] == acct["id"])
    assert entry["balance"] == 110000.0
    assert data["pretax_total"] == 110000.0


# ---------------------------------------------------------------------------
# Derived current_balance in /api/retirement
# ---------------------------------------------------------------------------

ASSUMPTIONS = {
    "monthly_contribution": 1000.0,
    "annual_return_pct": 6.0,
    "current_age": 50,
    "retirement_age": 65,
}


def test_current_balance_derived_from_buckets(client):
    k401 = _create_account(client, "401k", "retirement", "pretax")
    roth = _create_account(client, "Roth IRA", "retirement", "roth")
    brokerage = _create_account(client, "Brokerage", "investment", "taxable")
    _snapshot(client, k401["id"], 100000.0)
    _snapshot(client, roth["id"], 20000.0)
    _snapshot(client, brokerage["id"], 30000.0)

    resp = client.post("/api/retirement", json=ASSUMPTIONS)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["balance_derived"] is True
    assert data["current_balance"] == 150000.0
    assert data["pretax_total"] == 100000.0
    assert data["roth_total"] == 20000.0
    assert data["taxable_investable_total"] == 30000.0
    assert data["projection"][0]["balance"] == 150000.0
    assert data["projection"][0]["pretax_balance"] == 100000.0
    assert data["projection"][0]["roth_balance"] == 20000.0

    # GET re-derives the same way.
    got = client.get("/api/retirement").json()
    assert got["balance_derived"] is True
    assert got["current_balance"] == 150000.0


def test_derived_balance_ignores_manual_current_balance(client):
    acct = _create_account(client, "401k", "retirement", "pretax")
    _snapshot(client, acct["id"], 80000.0)

    resp = client.post(
        "/api/retirement", json={**ASSUMPTIONS, "current_balance": 999999.0}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["balance_derived"] is True
    assert data["current_balance"] == 80000.0


def test_manual_fallback_when_no_retirement_or_investment_accounts(client):
    # A checking account exists but no retirement/investment accounts at all.
    _create_account(client, "Metro Checking", "checking", "taxable")

    resp = client.post(
        "/api/retirement", json={**ASSUMPTIONS, "current_balance": 5000.0}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["balance_derived"] is False
    assert data["current_balance"] == 5000.0
    assert data["projection"][0]["balance"] == 5000.0

    got = client.get("/api/retirement").json()
    assert got["balance_derived"] is False
    assert got["current_balance"] == 5000.0


# ---------------------------------------------------------------------------
# Tax-aware projection: buckets, effective tax rate, RMD timing
# ---------------------------------------------------------------------------

def test_projection_reports_bucket_split_and_after_tax(client):
    k401 = _create_account(client, "401k", "retirement", "pretax")
    roth = _create_account(client, "Roth IRA", "retirement", "roth")
    _snapshot(client, k401["id"], 100000.0)
    _snapshot(client, roth["id"], 50000.0)

    resp = client.post(
        "/api/retirement", json={**ASSUMPTIONS, "effective_tax_rate_pct": 25.0}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["effective_tax_rate_pct"] == 25.0

    for year in data["projection"]:
        # Buckets always sum to the total (taxable bucket is zero here).
        assert abs(year["pretax_balance"] + year["roth_balance"] - year["balance"]) < 0.02
        # After-tax figure is purely display math on the pretax bucket.
        assert abs(
            year["pretax_balance_after_tax"] - year["pretax_balance"] * 0.75
        ) < 0.02

    # Roth bucket receives no contributions; it only compounds.
    first, second = data["projection"][0], data["projection"][1]
    expected_roth = 50000.0 * (1 + 0.06 / 12) ** 12
    assert abs(second["roth_balance"] - expected_roth) < 0.02
    assert first["roth_balance"] == 50000.0


def test_effective_tax_rate_defaults_to_22(client):
    resp = client.post(
        "/api/retirement", json={**ASSUMPTIONS, "current_balance": 1000.0}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["effective_tax_rate_pct"] == 22.0


def test_years_until_rmd(client):
    for age, expected in [(50, 23), (63, 10), (73, 0), (80, -7)]:
        resp = client.post(
            "/api/retirement",
            json={
                **ASSUMPTIONS,
                "current_age": age,
                "retirement_age": max(age, ASSUMPTIONS["retirement_age"]),
                "current_balance": 1000.0,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["rmd_age"] == 73
        assert data["years_until_rmd"] == expected, f"age {age}"


def test_nominal_projection_math_unchanged_by_tax_rate(client):
    """effective_tax_rate_pct must NOT alter the nominal balance projection."""
    acct = _create_account(client, "401k", "retirement", "pretax")
    _snapshot(client, acct["id"], 100000.0)

    low = client.post(
        "/api/retirement", json={**ASSUMPTIONS, "effective_tax_rate_pct": 10.0}
    ).json()
    high = client.post(
        "/api/retirement", json={**ASSUMPTIONS, "effective_tax_rate_pct": 40.0}
    ).json()
    assert [y["balance"] for y in low["projection"]] == [
        y["balance"] for y in high["projection"]
    ]
