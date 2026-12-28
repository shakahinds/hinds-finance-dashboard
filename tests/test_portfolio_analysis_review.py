"""Stage 5 reviewer regression tests for Portfolio Analysis (Spec 003)."""

import re
import sqlite3

from fastapi.testclient import TestClient


def _create_account(
    client: TestClient,
    name: str,
    acct_type: str = "investment",
    tax_treatment: str = "taxable",
) -> int:
    resp = client.post(
        "/api/accounts",
        json={"name": name, "type": acct_type, "tax_treatment": tax_treatment},
    )
    assert resp.status_code in (200, 201), resp.text
    return int(resp.json()["id"])


def test_patch_holding_recomputes_null_value_and_validates_fields(client: TestClient) -> None:
    """PATCH recomputes value only when existing value was NULL, and validates as_of_date."""
    acct_id = _create_account(client, "Taxable Brokerage")
    created = client.post(
        "/api/holdings",
        json={"account_id": acct_id, "symbol": "VOO", "shares": 10},
    )
    assert created.status_code == 200, created.text
    hid = created.json()["id"]
    assert created.json()["value"] is None

    # Adding price when existing value was NULL computes shares * price
    patched = client.patch(f"/api/holdings/{hid}", json={"price": 450.25})
    assert patched.status_code == 200, patched.text
    assert patched.json()["value"] == 4502.5

    # Updating shares when existing value is non-NULL leaves value untouched
    patched2 = client.patch(f"/api/holdings/{hid}", json={"shares": 12})
    assert patched2.status_code == 200, patched2.text
    assert patched2.json()["shares"] == 12.0
    assert patched2.json()["value"] == 4502.5

    # Blank or invalid as_of_date returns 422
    assert client.patch(f"/api/holdings/{hid}", json={"as_of_date": ""}).status_code == 422
    assert (
        client.patch(f"/api/holdings/{hid}", json={"as_of_date": "not-a-date"}).status_code == 422
    )

    # Description update and 404 on unknown DELETE
    desc_resp = client.patch(f"/api/holdings/{hid}", json={"description": "  Custom Name  "})
    assert desc_resp.status_code == 200
    assert desc_resp.json()["description"] == "Custom Name"
    assert client.delete("/api/holdings/999999").status_code == 404


def test_asset_location_cent_rounding_remainder_and_zero_qty_rsu(
    client: TestClient, db_conn: sqlite3.Connection
) -> None:
    """Mixed 401(k) cent-rounding remainder keeps bucket sums exact; 0-qty RSUs are ignored."""
    k401_id = _create_account(client, "Mixed 401k", acct_type="retirement", tax_treatment="pretax")
    rsu_acct_id = _create_account(
        client, "Zero RSU", acct_type="investment", tax_treatment="taxable"
    )

    # 1/3 pretax + 2/3 roth split on $100.00 -> $33.33 + $66.67 == $100.00 exactly
    db_conn.execute(
        "INSERT INTO retirement_contribution_sources "
        "(account_id, month, source_name, tax_bucket, balance) "
        "VALUES (?, '2026-03', 'Before-tax', 'pretax', 100.0)",
        (k401_id,),
    )
    db_conn.execute(
        "INSERT INTO retirement_contribution_sources "
        "(account_id, month, source_name, tax_bucket, balance) "
        "VALUES (?, '2026-03', 'Roth 401k', 'roth', 200.0)",
        (k401_id,),
    )
    db_conn.execute(
        "INSERT INTO equity_grants "
        "(account_id, award_year, grant_price, vested_quantity, unvested_quantity, "
        "current_value, as_of_date) "
        "VALUES (?, 2026, 10.0, 0.0, 0.0, 0.0, '2026-03-01')",
        (rsu_acct_id,),
    )
    db_conn.commit()

    h = client.post(
        "/api/holdings",
        json={"account_id": k401_id, "symbol": "VTI", "value": 100.0},
    )
    assert h.status_code == 200, h.text

    res = client.get("/api/portfolio/analysis?include_unvested_rsu=true")
    assert res.status_code == 200, res.text
    data = res.json()
    row = data["asset_location"]["rows"][0]
    assert row["tax_deferred_usd"] == 33.33
    assert row["roth_usd"] == 66.67
    assert round(row["tax_deferred_usd"] + row["roth_usd"], 2) == 100.0
    assert data["concentration"]["unvested_rsu_value_usd"] == 0.0
    assert data["concentration"]["positions"] == []


def test_frontend_add_holding_state_and_mobile_alloc_grid_guards(client: TestClient) -> None:
    """Regression guard for PR #77 blocking findings: declared modal account state & mobile grid."""
    html = client.get("/").text
    assert "let currentHoldingsAccountId = null;" in html
    assert "lastAccountId" not in html.split("function openAddHoldingModal")[1]

    load_holdings_match = re.search(
        r"async function loadHoldings\(accountId\)\s*\{(?P<body>.{0,200})",
        html,
        re.DOTALL,
    )
    assert load_holdings_match is not None
    assert "currentHoldingsAccountId = accountId;" in load_holdings_match.group("body")

    assert ".portfolio-alloc-grid > * { min-width: 0; }" in html
    assert "grid-template-columns: minmax(0, 1fr);" in html
