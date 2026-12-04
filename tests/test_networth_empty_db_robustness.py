"""Regression tests: GET /api/networth must be robust immediately after a
fresh init_db() with zero accounts/snapshots.

Context: the Net Worth tab's loadNetWorthData() used to swallow fetch
failures silently, permanently blanking the Total Assets / Liabilities /
Net Worth stat boxes. The frontend now shows an error state with retry,
but the backend-adjacent risk remains: if /api/networth ever 500s (or
returns a payload missing `totals`) right after a migration/restart, the
UI degrades. These tests pin the contract: 200 + sane zeroed totals,
never an error, on an empty database and for every query shape the
frontend actually sends.
"""


def test_networth_empty_db_returns_200_with_zeroed_totals(client):
    resp = client.get("/api/networth")
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["totals"] == {"assets": 0.0, "liabilities": 0.0, "net_worth": 0.0}
    assert data["snapshots"] == []
    assert data["accounts"] == []
    assert data["net_worth_by_month"] == []
    assert data["by_type"] == []


def test_networth_empty_db_with_range_params_returns_200(client):
    # Exact query shape the frontend sends on tab load (1-year default range).
    resp = client.get(
        "/api/networth", params={"start_month": "2025-01", "end_month": "2025-12"}
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["totals"] == {"assets": 0.0, "liabilities": 0.0, "net_worth": 0.0}
    assert data["by_type"] == []


def test_networth_empty_db_single_month_returns_200(client):
    resp = client.get("/api/networth", params={"month": "2025-06"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["totals"]["net_worth"] == 0.0


def test_networth_totals_key_always_present_and_well_formed(client):
    """The frontend's renderNetWorthSummary defensively guards against a
    missing/malformed `totals` object; the backend must still never produce
    one. All three keys must exist and be numeric."""
    data = client.get("/api/networth").json()
    totals = data.get("totals")
    assert isinstance(totals, dict)
    for key in ("assets", "liabilities", "net_worth"):
        assert key in totals
        assert isinstance(totals[key], (int, float))
