"""Household drawdown projection (DESIGN_retirement_drawdown_and_household.md).

Most cases use 0% return and 0% inflation so expected values can be worked
out by hand. Ages are calendar-year ages: projection row i is year
THIS_YEAR + i, and a person is (year - birth_year) in it.
"""

from datetime import datetime

import backend.database as database

THIS_YEAR = datetime.utcnow().year


def _account(client, name, type_, tax_treatment, owner, balance):
    resp = client.post(
        "/api/accounts",
        json={"name": name, "type": type_, "tax_treatment": tax_treatment, "owner": owner},
    )
    assert resp.status_code == 200, resp.text
    acct = resp.json()
    resp = client.post(
        "/api/networth",
        json={"month": "2026-11", "account_id": acct["id"], "balance": balance},
    )
    assert resp.status_code == 200, resp.text
    return acct


def _person(name, age, retirement_age, **extra):
    return {"name": name, "birth_year": THIS_YEAR - age, "retirement_age": retirement_age, **extra}


def _plan(client, people, spending=None, **extra):
    body = {
        "annual_return_pct": 0.0,
        "inflation_pct": 0.0,
        "effective_tax_rate_pct": 22.0,
        "retirement_spending_monthly": spending,
        "return_volatility_pct": 0.0,
        "people": people,
        **extra,
    }
    resp = client.post("/api/retirement", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _row(data, year_offset):
    row = data["projection"][year_offset]
    assert row["year"] == THIS_YEAR + year_offset
    return row


def test_money_runs_out_after_100_months_of_spending(client):
    # $100k taxable, $1,000/mo, nothing else: 8 full years, then $4k of the
    # 9th year's $12k → shortfall of $8k in the 9th drawdown year.
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    data = _plan(client, [_person("Shaka", 60, 60)], spending=1000.0)

    assert _row(data, 1)["phase"] == "drawdown"
    assert _row(data, 8)["shortfall"] == 0.0
    assert _row(data, 9)["withdrawal_taxable"] == 4000.0
    assert _row(data, 9)["shortfall"] == 8000.0
    summary = data["summary"]
    assert summary["depletion_year"] == THIS_YEAR + 9
    assert summary["depletion_ages"] == {"Shaka": 69}
    assert summary["first_retirement_year"] == THIS_YEAR
    assert summary["balance_at_first_retirement"] == 100000.0


def test_withdrawal_order_and_pretax_gross_up(client):
    # Need $12,000: $4,200 from taxable, then $7,800 net from pretax at a 22%
    # rate = $10,000 gross. Roth untouched.
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 4200.0)
    _account(client, "401k", "retirement", "pretax", "Shaka", 100000.0)
    _account(client, "Roth IRA", "retirement", "roth", "Shaka", 50000.0)
    data = _plan(client, [_person("Shaka", 64, 60)], spending=1000.0)

    row = _row(data, 1)
    assert row["withdrawal_taxable"] == 4200.0
    assert row["withdrawal_pretax"] == 10000.0
    assert row["taxes"] == 2200.0
    assert row["withdrawal_roth"] == 0.0
    assert row["pretax_balance"] == 90000.0
    assert row["roth_balance"] == 50000.0
    assert row["flags"] == []
    # Year 2 has no taxable left: the full $12k comes from pretax.
    assert _row(data, 2)["withdrawal_pretax"] == round(12000 / 0.78, 2)


def test_roth_used_only_after_pretax_is_empty(client):
    _account(client, "401k", "retirement", "pretax", "Shaka", 7800.0)
    _account(client, "Roth IRA", "retirement", "roth", "Shaka", 50000.0)
    data = _plan(client, [_person("Shaka", 64, 60)], spending=1000.0)

    row = _row(data, 1)
    # $7,800 pretax nets $6,084; the remaining $5,916 comes from Roth tax-free.
    assert row["withdrawal_pretax"] == 7800.0
    assert row["withdrawal_roth"] == 5916.0
    assert row["shortfall"] == 0.0


def test_early_withdrawal_penalty_before_the_year_you_turn_60(client):
    _account(client, "401k", "retirement", "pretax", "Shaka", 100000.0)

    # Turns 59 in year 1: 22% tax + 10% penalty → $12,000 / 0.68.
    early = _plan(client, [_person("Shaka", 58, 55)], spending=1000.0)
    row = _row(early, 1)
    assert row["withdrawal_pretax"] == round(12000 / 0.68, 2)
    assert row["penalties"] == round(12000 / 0.68 * 0.10, 2)
    assert row["flags"] == ["Shaka: 10% early-withdrawal penalty"]
    assert early["summary"]["first_penalty_year"] == THIS_YEAR + 1

    # Turns 60 in year 1: no penalty.
    on_time = _plan(client, [_person("Shaka", 59, 55)], spending=1000.0)
    row = _row(on_time, 1)
    assert row["withdrawal_pretax"] == round(12000 / 0.78, 2)
    assert row["penalties"] == 0.0
    assert row["flags"] == []
    assert on_time["summary"]["first_penalty_year"] is None


def test_rmd_amount_and_excess_reinvested_after_tax(client):
    # Age 75: $246,000 / 24.6 = $10,000 RMD. Spending $500/mo = $6,000, so the
    # $7,800 after-tax RMD leaves $1,800 reinvested in taxable.
    _account(client, "Trad IRA", "retirement", "pretax", "Shaka", 246000.0)
    data = _plan(client, [_person("Shaka", 74, 65)], spending=500.0)

    row = _row(data, 1)
    assert row["ages"] == {"Shaka": 75}
    assert row["rmd"] == 10000.0
    assert row["taxes"] == 2200.0
    assert row["withdrawal_pretax"] == 0.0
    assert row["pretax_balance"] == 236000.0
    assert row["taxable_balance"] == 1800.0


def test_rmds_start_at_75_for_people_born_1960_or_later(client):
    _account(client, "Trad IRA", "retirement", "pretax", "Shaka", 100000.0)
    data = _plan(client, [{"name": "Shaka", "birth_year": 1960, "retirement_age": 65}])

    by_age = {r["ages"]["Shaka"]: r for r in data["projection"]}
    assert by_age[73]["rmd"] == 0.0
    assert by_age[74]["rmd"] == 0.0
    assert by_age[75]["rmd"] == round(100000.0 / 24.6, 2)


def test_rmd_and_penalty_use_the_account_owners_age(client):
    # Shaka turns 58 and Candy 60 in year 1. Candy's IRA pays the $12k net
    # need with no penalty even though Shaka is under 59½.
    _account(client, "Candy IRA", "retirement", "pretax", "Candy", 100000.0)
    people = [_person("Shaka", 57, 55), _person("Candy", 59, 55)]
    data = _plan(client, people, spending=1000.0)

    row = _row(data, 1)
    assert row["withdrawal_pretax"] == round(12000 / 0.78, 2)
    assert row["penalties"] == 0.0
    assert row["pretax_by_person"]["Candy"] == round(100000 - 12000 / 0.78, 2)
    assert row["pretax_by_person"]["Shaka"] == 0.0

    by_name = {p["name"]: p for p in data["people"]}
    assert by_name["Candy"]["pretax_total"] == 100000.0
    assert by_name["Shaka"]["pretax_total"] == 0.0


def test_contributions_route_to_each_persons_buckets_until_they_retire(client):
    # Shaka works through the year he turns 47 (one more year); Candy is
    # already retired. 0% return, so year 1 just adds 12 months.
    people = [
        _person("Shaka", 46, 47, contrib_pretax_monthly=1000, contrib_roth_monthly=200,
                contrib_taxable_monthly=300),
        _person("Candy", 46, 40, contrib_pretax_monthly=999),
    ]
    data = _plan(client, people, current_balance=0.0)

    year1, year2 = _row(data, 1), _row(data, 2)
    assert year1["pretax_by_person"] == {"Shaka": 12000.0, "Candy": 0.0}
    assert year1["roth_by_person"] == {"Shaka": 2400.0, "Candy": 0.0}
    assert year1["taxable_balance"] == 3600.0
    assert year1["contributions"] == 18000.0
    assert year2["contributions"] == 0.0


def test_social_security_starts_at_claim_age_and_inflates(client):
    # Benefits are in today's dollars, inflated to the start of each year.
    people = [_person("Shaka", 60, 60, ss_claim_age=67, ss_monthly_benefit=2000)]
    data = _plan(client, people, spending=0.0, inflation_pct=3.0, current_balance=0.0)

    by_age = {r["ages"]["Shaka"]: r for r in data["projection"]}
    assert by_age[66]["ss_income"] == 0.0
    # Age 67 is row 7 → 6 years of inflation.
    assert by_age[67]["ss_income"] == round(24000 * 1.03 ** 6, 2)


def test_social_security_reduces_withdrawals_and_coverage_is_reported(client):
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    people = [_person("Shaka", 66, 60, ss_claim_age=62, ss_monthly_benefit=750)]
    data = _plan(client, people, spending=1000.0, other_income_monthly=50.0)

    row = _row(data, 1)
    assert row["ss_income"] == 9000.0
    assert row["other_income"] == 600.0
    assert row["withdrawal_taxable"] == 2400.0
    assert data["summary"]["income_coverage_pct"] == 80.0


def test_survivor_inherits_balances_and_plan_runs_to_last_life_expectancy(client):
    _account(client, "Shaka IRA", "retirement", "pretax", "Shaka", 50000.0)
    people = [
        _person("Shaka", 60, 60, life_expectancy=62),
        _person("Candy", 60, 60, life_expectancy=65),
    ]
    data = _plan(client, people)

    assert data["projection"][-1]["year"] == THIS_YEAR + 5
    assert data["summary"]["plan_end_year"] == THIS_YEAR + 5
    by_shaka_age = {r["ages"]["Shaka"]: r for r in data["projection"]}
    assert by_shaka_age[62]["pretax_by_person"]["Shaka"] == 50000.0
    assert by_shaka_age[63]["pretax_by_person"] == {"Shaka": 0.0, "Candy": 50000.0}


def test_no_spending_goal_means_no_withdrawals(client):
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    data = _plan(client, [_person("Shaka", 60, 55)])

    assert data["summary"]["drawdown_configured"] is False
    assert data["summary"]["depletion_year"] is None
    assert all(r["withdrawal_taxable"] == 0 for r in data["projection"])
    assert data["projection"][-1]["balance"] == 100000.0
    assert data["monte_carlo"] is None


def test_account_with_unknown_owner_counts_under_first_person(client):
    joint = _account(client, "Joint IRA?", "retirement", "pretax", "Shaka & Candy", 40000.0)
    data = _plan(client, [_person("Shaka", 50, 60), _person("Candy", 50, 60)])

    assert {p["name"]: p["pretax_total"] for p in data["people"]} == {
        "Shaka": 40000.0, "Candy": 0.0,
    }
    accounts = client.get("/api/retirement/accounts").json()["accounts"]
    entry = next(a for a in accounts if a["id"] == joint["id"])
    assert entry["needs_owner"] is True


def test_post_replaces_people_and_marks_them_reviewed(client):
    _plan(client, [_person("Shaka", 50, 60), _person("Candy", 48, 60)], current_balance=0.0)
    data = _plan(client, [_person("Candy", 48, 62)], current_balance=0.0)

    assert [(p["name"], p["retirement_age"], p["needs_review"]) for p in data["people"]] == [
        ("Candy", 62, False)
    ]
    assert client.get("/api/retirement").json()["people"][0]["name"] == "Candy"


def test_invalid_people_are_rejected(client):
    bad = [
        [_person("Shaka", 50, 60), _person("shaka", 50, 60)],  # duplicate name
        [_person("Shaka", 50, 60, ss_claim_age=61)],
        [_person("Shaka", 50, 60, life_expectancy=40)],
    ]
    for people in bad:
        resp = client.post(
            "/api/retirement", json={"annual_return_pct": 6.0, "people": people}
        )
        assert resp.status_code == 400, people


def test_legacy_assumptions_row_migrates_to_two_people(test_db, db_conn):
    db_conn.execute(
        "INSERT INTO retirement_assumptions (current_balance, monthly_contribution, "
        "annual_return_pct, current_age, retirement_age, updated_at) "
        "VALUES (0, 1500, 7, 44, 57, '2026-12-04')"
    )
    db_conn.commit()

    database.init_db()
    database.init_db()  # second run is a no-op

    rows = db_conn.execute(
        "SELECT name, birth_year, retirement_age, contrib_pretax_monthly, reviewed "
        "FROM retirement_people ORDER BY id"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        ("Shaka", THIS_YEAR - 44, 57, 1500.0, 1),
        ("Candy", THIS_YEAR - 44, 57, 0.0, 0),
    ]


# ---------------------------------------------------------------------------
# Monte Carlo
# ---------------------------------------------------------------------------

def test_zero_volatility_monte_carlo_matches_deterministic_result(client):
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    person = [_person("Shaka", 60, 60, life_expectancy=70)]

    lasts = _plan(client, person, spending=500.0)  # 10 years × $6k = $60k
    assert lasts["summary"]["depletion_year"] is None
    assert lasts["monte_carlo"]["success_pct"] == 100.0
    final = lasts["monte_carlo"]["bands_real"][-1]
    assert final["p10"] == final["p50"] == final["p90"] == 40000.0

    runs_out = _plan(client, person, spending=1000.0)  # needs $120k
    assert runs_out["summary"]["depletion_year"] is not None
    assert runs_out["monte_carlo"]["success_pct"] == 0.0


def test_volatility_produces_partial_success_reproducibly(client):
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 1000000.0)
    person = [_person("Shaka", 60, 60, life_expectancy=95)]
    # ~4% initial withdrawal with a 6% mean return: survives on average but
    # not in bad sequences.
    kwargs = dict(spending=3500.0, annual_return_pct=6.0, inflation_pct=2.5,
                  return_volatility_pct=15.0)

    first = _plan(client, person, **kwargs)
    second = _plan(client, person, **kwargs)
    mc = first["monte_carlo"]
    assert first["summary"]["depletion_year"] is None
    assert 0.0 < mc["success_pct"] < 100.0
    assert mc["runs"] == 1000
    assert mc == second["monte_carlo"]
    end = mc["bands_real"][-1]
    assert end["p10"] <= end["p50"] <= end["p90"]
    assert end["p10"] < end["p90"]
