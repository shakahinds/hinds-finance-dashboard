from datetime import datetime, timezone

import pytest


@pytest.fixture
def year():
    return datetime.now(timezone.utc).year


@pytest.fixture
def grant(client, db_conn):
    account = client.post(
        "/api/accounts", json={"name": "Stock Units", "type": "investment", "owner": "Shaka"}
    )
    assert account.status_code == 200, account.text
    account_id = account.json()["id"]

    def insert(value, vest_date, *, fully_vested=False):
        vested, unvested = (100, 0) if fully_vested else (0, 100)
        db_conn.execute(
            """INSERT INTO equity_grants (account_id, award_year, grant_price, vested_quantity,
                   unvested_quantity, current_value, next_vest_date, as_of_date)
               VALUES (?, 2025, 1, ?, ?, ?, ?, '2026-12-03')""",
            (account_id, vested, unvested, value, vest_date),
        )
        db_conn.commit()

    return insert


def save_plan(client, year, **overrides):
    response = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 0.0,
            "inflation_pct": 0.0,
            "state_tax_rate_pct": 0.0,
            "capital_gains_tax_rate_pct": 0.0,
            "return_volatility_pct": 0.0,
            "people": [{"name": "Shaka", "birth_year": year - 50, "retirement_age": 60}],
            **overrides,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["projection"]


def read_plan(client):
    response = client.get("/api/retirement")
    assert response.status_code == 200, response.text
    return response.json()["projection"]


def assert_vests(rows, expected):
    # Require each vest year once and an explicit zero in all other rows.
    assert rows
    assert sorted(row["year"] for row in rows if row["year"] in expected) == sorted(expected)
    for row in rows:
        assert row.get("rsu_vest_after_tax") == expected.get(row["year"], 0.0), row["year"]


def test_default_tax_on_save_and_read(client, grant, year):
    grant(10000, f"{year + 1}-01-27")
    for rows in (save_plan(client, year), read_plan(client)):
        assert rows[0]["year"] == year
        assert [r["rsu_vest"] for r in rows if r["year"] == year + 1] == [10000.0]
        assert_vests(rows, {year + 1: 6000.0})


def test_growth_before_custom_tax(client, grant, year):
    grant(10000, f"{year + 2}-01-27")
    rows = save_plan(client, year, annual_return_pct=12, rsu_vest_tax_rate_pct=25)
    vest = [row for row in rows if row["year"] == year + 2]
    assert len(vest) == 1
    assert vest[0]["rsu_vest"] == pytest.approx(11268.25, abs=0.01)
    assert vest[0].get("rsu_vest_after_tax") == pytest.approx(8451.19, abs=0.01)


def test_same_year_grants_combine(client, grant, year):
    grant(5000, f"{year + 2}-01-27")
    grant(7000, f"{year + 2}-06-27")
    save_plan(client, year)
    assert_vests(read_plan(client), {year + 2: 7200.0})


def test_stale_and_undated_grants_vest_next_year(client, grant, year):
    grant(10000, f"{year - 1}-01-27")
    grant(2000, None)
    save_plan(client, year)
    assert_vests(read_plan(client), {year + 1: 7200.0})


@pytest.mark.parametrize("fully_vested", [False, True], ids=["no-grants", "fully-vested"])
def test_no_unvested_units(client, grant, year, fully_vested):
    if fully_vested:
        grant(10000, f"{year + 1}-01-27", fully_vested=True)
    save_plan(client, year)
    assert_vests(read_plan(client), {})


def test_demo_vests_and_unvested_value(client, year):
    from scripts.seed_demo_db import seed

    seed(client)
    assert_vests(
        read_plan(client),
        {year + 1: pytest.approx(18000.0, abs=0.01), year + 2: pytest.approx(25480.27, abs=0.01)},
    )
    response = client.get("/api/equity-grants")
    assert response.status_code == 200, response.text
    assert response.json()["summary"]["total_unvested_value"] == 70000.0
