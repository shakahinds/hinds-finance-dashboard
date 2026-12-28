"""Regression tests for side-by-side retirement scenarios (Issue #2)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _utc_year() -> int:
    return datetime.now(timezone.utc).year


def _setup_two_person_plan(client: Any) -> int:
    y = _utc_year()
    acct = client.post(
        "/api/accounts",
        json={
            "name": "Brokerage",
            "type": "investment",
            "tax_treatment": "taxable",
            "owner": "Shaka",
        },
    )
    assert acct.status_code == 200, acct.text
    nw = client.post(
        "/api/networth",
        json={"month": f"{y}-11", "account_id": acct.json()["id"], "balance": 600000.0},
    )
    assert nw.status_code == 200, nw.text
    base = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 4000.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 55,
                    "retirement_age": 62,
                    "life_expectancy": 92,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 2500.0,
                },
                {
                    "name": "Partner",
                    "birth_year": y - 53,
                    "retirement_age": 60,
                    "life_expectancy": 92,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 1800.0,
                },
            ],
        },
    )
    assert base.status_code == 200, base.text
    return y


def test_patch_and_promote_ignore_stale_person_overrides_after_removal(client: Any) -> None:
    y = _setup_two_person_plan(client)
    scen_resp = client.post(
        "/api/retirement/scenarios",
        json={
            "name": "Delay Both",
            "annual_return_pct": 6.5,
            "people": [
                {"name": "Shaka", "retirement_age": 65, "ss_claim_age": 70},
                {"name": "Partner", "retirement_age": 64, "ss_claim_age": 70},
            ],
        },
    )
    assert scen_resp.status_code == 200, scen_resp.text
    scen_id = scen_resp.json()["custom_id"]

    # Remove Partner from Base Plan so Partner becomes a stale override.
    update_base = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "return_volatility_pct": 0.0,
            "retirement_spending_monthly": 4000.0,
            "people": [
                {
                    "name": "Shaka",
                    "birth_year": y - 55,
                    "retirement_age": 62,
                    "life_expectancy": 92,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 2500.0,
                }
            ],
        },
    )
    assert update_base.status_code == 200, update_base.text

    # Promote must ignore the removed person's override and promote Shaka cleanly.
    promote_resp = client.post(f"/api/retirement/scenarios/{scen_id}/promote")
    assert promote_resp.status_code == 200, promote_resp.text
    promoted = promote_resp.json()
    assert len(promoted["people"]) == 1
    assert promoted["people"][0]["name"] == "Shaka"
    assert promoted["people"][0]["retirement_age"] == 65
    assert promoted["people"][0]["ss_claim_age"] == 70
    assert promoted["annual_return_pct"] == 6.5

    # PATCH omitting people must also ignore the stale override and preserve Shaka's levers.
    patch_resp = client.patch(
        f"/api/retirement/scenarios/{scen_id}",
        json={"notes": "Updated after person removal"},
    )
    assert patch_resp.status_code == 200, patch_resp.text
    patched = patch_resp.json()
    assert patched["notes"] == "Updated after person removal"
    assert patched["retirement_ages"] == {"Shaka": 65}
    assert patched["ss_claim_ages"] == {"Shaka": 70}
