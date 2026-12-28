"""Regression tests for retirement life events API."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    "payload",
    [
        {"amount": None},
        {"start_year": None},
        {"direction": None},
        {"name": None},
        {"inflation_adjusted": None},
        {"tax_mode": None},
        {"use_529_first": None},
        {"enabled": None},
    ],
)
def test_patch_life_event_rejects_null_for_non_nullable_fields(
    client: TestClient, payload: dict
) -> None:
    y = datetime.now(timezone.utc).year
    created = client.post(
        "/api/retirement/life-events",
        json={
            "name": "College",
            "preset": "college",
            "direction": "outflow",
            "amount": 40000,
            "start_year": y + 2,
            "end_year": y + 5,
            "use_529_first": True,
        },
    )
    assert created.status_code == 200, created.text
    event_id = created.json()["id"]

    resp = client.patch(f"/api/retirement/life-events/{event_id}", json=payload)
    assert resp.status_code == 422, (
        f"Expected 422 for {payload}, got {resp.status_code}: {resp.text}"
    )
