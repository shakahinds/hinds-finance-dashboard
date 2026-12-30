"""Household drawdown projection (DESIGN_retirement_drawdown_and_household.md).

Most cases use 0% return, 0% inflation, no state tax, and no capital gains
tax so expected values can be worked out by hand from the 2026 federal
brackets (single: $16,100 deduction, then 10% to $12,400 of taxable income,
12% to $50,400; joint: $32,200 deduction, 10% to $24,800, 12% to $100,800).
Ages are calendar-year ages: projection row i is year THIS_YEAR + i, and a
person is (year - birth_year) in it.
"""

from datetime import datetime, timezone

import pytest

import backend.database as database

THIS_YEAR = datetime.now(timezone.utc).year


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
        "state_tax_rate_pct": 0.0,
        "capital_gains_tax_rate_pct": 0.0,
        "taxable_dividend_yield_pct": 0.0,
        "heir_tax_rate_pct": 22.0,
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


def test_withdrawal_order_and_pretax_gross_up_through_brackets(client):
    # Need $36,000: $4,200 from taxable, then $31,800 net from pretax. Single age 65:
    # $18,150 tax-free ($16,100 + $2,050 65+ deduction), $12,400 at 10% (nets $11,160),
    # rest at 12%: $2,490 / 0.88 = $2,829.55 → $33,379.55 gross, $1,579.55 tax. Roth untouched.
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 4200.0)
    _account(client, "401k", "retirement", "pretax", "Shaka", 100000.0)
    _account(client, "Roth IRA", "retirement", "roth", "Shaka", 50000.0)
    data = _plan(client, [_person("Shaka", 64, 60)], spending=3000.0)

    row = _row(data, 1)
    assert row["withdrawal_taxable"] == 4200.0
    assert row["withdrawal_pretax"] == 33379.55
    assert row["taxes"] == 1579.55
    assert row["federal_marginal_rate"] == 12.0
    assert row["withdrawal_roth"] == 0.0
    assert row["pretax_balance"] == 66620.45
    assert row["roth_balance"] == 50000.0
    assert row["flags"] == []
    # Year 2 has no taxable left: $18,150 + $12,400 + $6,690 / 0.88.
    assert _row(data, 2)["withdrawal_pretax"] == round(18150 + 12400 + 6690 / 0.88, 2)


def test_state_tax_applies_to_pretax_withdrawals(client):
    # Within the federal deduction, so only the 5% state tax: $12,000 / 0.95.
    _account(client, "401k", "retirement", "pretax", "Shaka", 100000.0)
    data = _plan(client, [_person("Shaka", 64, 60)], spending=1000.0, state_tax_rate_pct=5.0)

    row = _row(data, 1)
    assert row["withdrawal_pretax"] == round(12000 / 0.95, 2)
    assert row["taxes"] == round(12000 / 0.95 * 0.05, 2)


def test_roth_used_only_after_pretax_is_empty(client):
    _account(client, "401k", "retirement", "pretax", "Shaka", 7800.0)
    _account(client, "Roth IRA", "retirement", "roth", "Shaka", 50000.0)
    data = _plan(client, [_person("Shaka", 64, 60)], spending=1000.0)

    row = _row(data, 1)
    # $7,800 pretax is all within the deduction; the other $4,200 is Roth.
    assert row["withdrawal_pretax"] == 7800.0
    assert row["withdrawal_roth"] == 4200.0
    assert row["shortfall"] == 0.0


def test_early_withdrawal_penalty_before_the_year_you_turn_60(client):
    _account(client, "401k", "retirement", "pretax", "Shaka", 100000.0)

    # Turns 59 in year 1: within the deduction, but 10% penalty → $12,000 / 0.9.
    early = _plan(client, [_person("Shaka", 58, 55)], spending=1000.0)
    row = _row(early, 1)
    assert row["withdrawal_pretax"] == round(12000 / 0.9, 2)
    assert row["penalties"] == round(12000 / 0.9 * 0.10, 2)
    assert row["flags"] == ["Shaka: 10% early-withdrawal penalty"]
    assert early["summary"]["first_penalty_year"] == THIS_YEAR + 1

    # Turns 60 in year 1: no penalty.
    on_time = _plan(client, [_person("Shaka", 59, 55)], spending=1000.0)
    row = _row(on_time, 1)
    assert row["withdrawal_pretax"] == 12000.0
    assert row["penalties"] == 0.0
    assert row["flags"] == []
    assert on_time["summary"]["first_penalty_year"] is None


def test_rmd_amount_and_excess_reinvested(client):
    # Age 75: $246,000 / 24.6 = $10,000 RMD, under the deduction so untaxed.
    # Spending $500/mo = $6,000 leaves $4,000 reinvested in taxable.
    _account(client, "Trad IRA", "retirement", "pretax", "Shaka", 246000.0)
    data = _plan(client, [_person("Shaka", 74, 65)], spending=500.0)

    row = _row(data, 1)
    assert row["ages"] == {"Shaka": 75}
    assert row["rmd"] == 10000.0
    assert row["taxes"] == 0.0
    assert row["withdrawal_pretax"] == 0.0
    assert row["pretax_balance"] == 236000.0
    assert row["taxable_balance"] == 4000.0


def test_rmds_start_at_75_for_people_born_1960_or_later(client):
    _account(client, "Trad IRA", "retirement", "pretax", "Shaka", 100000.0)
    data = _plan(client, [{"name": "Shaka", "birth_year": 1960, "retirement_age": 65}])

    by_age = {r["ages"]["Shaka"]: r for r in data["projection"]}
    assert by_age[73]["rmd"] == 0.0
    assert by_age[74]["rmd"] == 0.0
    assert by_age[75]["rmd"] == round(100000.0 / 24.6, 2)


def test_rmd_and_penalty_use_the_account_owners_age(client):
    # Shaka turns 58 and Candy 60 in year 1. Candy's IRA pays the $12k need
    # (inside the joint deduction) with no penalty though Shaka is under 59½.
    _account(client, "Candy IRA", "retirement", "pretax", "Candy", 100000.0)
    people = [_person("Shaka", 57, 55), _person("Candy", 59, 55)]
    data = _plan(client, people, spending=1000.0)

    row = _row(data, 1)
    assert row["withdrawal_pretax"] == 12000.0
    assert row["penalties"] == 0.0
    assert row["pretax_by_person"] == {"Shaka": 0.0, "Candy": 88000.0}

    by_name = {p["name"]: p for p in data["people"]}
    assert by_name["Candy"]["pretax_total"] == 100000.0
    assert by_name["Shaka"]["pretax_total"] == 0.0


def test_contributions_route_to_each_persons_buckets_until_they_retire(client):
    # Shaka works through the year he turns 47 (one more year); Candy is
    # already retired. 0% return, so year 1 just adds 12 months.
    people = [
        _person(
            "Shaka",
            46,
            47,
            contrib_pretax_monthly=1000,
            contrib_roth_monthly=200,
            contrib_taxable_monthly=300,
        ),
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
    assert by_age[67]["ss_income"] == round(24000 * 1.03**6, 2)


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
        "Shaka": 40000.0,
        "Candy": 0.0,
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
        resp = client.post("/api/retirement", json={"annual_return_pct": 6.0, "people": people})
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
    kwargs = dict(
        spending=3500.0, annual_return_pct=6.0, inflation_pct=2.5, return_volatility_pct=15.0
    )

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


# ---------------------------------------------------------------------------
# Pre-Medicare health insurance, capital gains, Roth conversions
# ---------------------------------------------------------------------------


def test_pre_medicare_health_insurance_from_household_retirement_until_65(client):
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 1000000.0)
    people = [
        _person("Shaka", 60, 60, pre_medicare_health_monthly=1000),
        _person("Candy", 60, 62, pre_medicare_health_monthly=800),
    ]
    data = _plan(client, people, spending=0.0, healthcare_inflation_pct=10.0)

    by_age = {r["ages"]["Shaka"]: r for r in data["projection"]}
    # Ages 61-62: Candy still works, so the family is on her employer plan
    # and the household isn't drawing down yet.
    assert by_age[61]["phase"] == "accumulation"
    assert by_age[62]["healthcare"] == 0.0
    # Age 63-64: both retired; premiums inflate from today (10%/yr).
    assert by_age[63]["phase"] == "drawdown"
    assert by_age[63]["healthcare"] == round((12000 + 9600) * 1.1**2, 2)
    assert by_age[64]["need"] == round((12000 + 9600) * 1.1**3, 2)
    # Medicare from the year they turn 65.
    assert by_age[65]["healthcare"] == 0.0


def test_household_retirement_waits_for_the_working_spouse(client):
    # Candy already retired; Shaka works through the year he turns 47. No
    # spending withdrawals or conversions until year 2.
    _account(client, "Candy IRA", "retirement", "pretax", "Candy", 500000.0)
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 500000.0)
    people = [_person("Shaka", 46, 47), _person("Candy", 45, 40)]
    data = _plan(
        client,
        people,
        spending=1000.0,
        roth_conversion_strategy="fill_bracket",
        roth_conversion_bracket_pct=12,
    )

    year1, year2 = _row(data, 1), _row(data, 2)
    assert (year1["phase"], year1["need"], year1["roth_conversion"]) == ("accumulation", 0.0, 0.0)
    assert year2["phase"] == "drawdown"
    assert year2["need"] == 12000.0
    assert year2["roth_conversion"] > 0
    assert data["summary"]["first_retirement_year"] == THIS_YEAR + 1


def test_capital_gains_tax_on_the_gain_share_of_brokerage_withdrawals(client):
    # Half of the $100k is gain: each $1 withdrawn nets 1 − 0.5 × 20% = $0.90.
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    data = _plan(
        client,
        [_person("Shaka", 64, 60)],
        spending=750.0,
        capital_gains_tax_rate_pct=20.0,
        taxable_cost_basis_pct=50.0,
    )

    row = _row(data, 1)
    assert row["withdrawal_taxable"] == 10000.0
    assert row["capital_gains_tax"] == 1000.0
    assert row["taxes"] == 1000.0
    assert row["taxable_balance"] == 90000.0
    assert row["taxable_basis"] == 45000.0  # basis leaves in proportion


def test_fill_bracket_conversion_single_vs_joint(client):
    _account(client, "Shaka 401k", "retirement", "pretax", "Shaka", 1000000.0)
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    plan = dict(
        spending=0.0,
        roth_conversion_strategy="fill_bracket",
        roth_conversion_bracket_pct=12,
        taxable_cost_basis_pct=100.0,
    )

    single = _plan(client, [_person("Shaka", 60, 55)], **plan)
    row = _row(single, 1)
    # $16,100 deduction + $50,400 top of the 12% bracket = $66,500, taxed
    # $1,240 + $38,000 × 12% = $5,800, paid from the brokerage.
    assert row["roth_conversion"] == 66500.0
    assert row["taxes"] == 5800.0
    assert row["withdrawal_taxable"] == 5800.0
    assert row["federal_marginal_rate"] == 12.0
    assert row["roth_by_person"]["Shaka"] == 66500.0
    assert row["pretax_by_person"]["Shaka"] == 933500.0

    joint = _plan(client, [_person("Shaka", 60, 55), _person("Candy", 60, 55)], **plan)
    row = _row(joint, 1)
    # $32,200 + $100,800 = $133,000; tax $2,480 + $76,000 × 12% = $11,600.
    assert row["roth_conversion"] == 133000.0
    assert row["taxes"] == 11600.0


def test_conversions_leave_room_for_social_security_and_stop_at_stop_age(client):
    _account(client, "401k", "retirement", "pretax", "Shaka", 1000000.0)
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    person = _person("Shaka", 60, 55, ss_claim_age=62, ss_monthly_benefit=1000)
    data = _plan(
        client,
        [person],
        spending=0.0,
        roth_conversion_strategy="fill_bracket",
        roth_conversion_bracket_pct=12,
        roth_conversion_stop_age=63,
    )

    by_age = {r["ages"]["Shaka"]: r for r in data["projection"]}
    assert by_age[61]["roth_conversion"] == 66500.0
    # SS from 62 uses 85% × $12,000 = $10,200 of the room.
    assert by_age[62]["roth_conversion"] == 66500.0 - 10200.0
    assert by_age[63]["roth_conversion"] == 0.0


def test_fixed_conversion_splits_by_pretax_balance(client):
    _account(client, "Shaka 401k", "retirement", "pretax", "Shaka", 300000.0)
    _account(client, "Candy IRA", "retirement", "pretax", "Candy", 100000.0)
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    people = [_person("Shaka", 60, 55), _person("Candy", 60, 55)]
    data = _plan(
        client, people, spending=0.0, roth_conversion_strategy="fixed", roth_conversion_annual=40000
    )

    row = _row(data, 1)
    assert row["roth_conversion"] == 40000.0
    assert row["roth_by_person"] == {"Shaka": 30000.0, "Candy": 10000.0}


def test_conversion_comparison_depends_on_the_heirs_tax_rate(client):
    # One year: convert all $66,500 at an average 8.7% (tax $5,800 from the
    # brokerage), or leave it pretax and value it at the heirs' rate.
    _account(client, "401k", "retirement", "pretax", "Shaka", 66500.0)
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    person = [_person("Shaka", 60, 55, life_expectancy=61)]
    plan = dict(
        spending=0.0,
        roth_conversion_strategy="fill_bracket",
        roth_conversion_bracket_pct=12,
        taxable_cost_basis_pct=100.0,
    )

    heirs_22 = _plan(client, person, heir_tax_rate_pct=22.0, **plan)
    assert heirs_22["summary"]["after_tax_wealth_at_plan_end_real"] == 160700.0  # 66,500 + 94,200
    assert heirs_22["without_conversions"]["after_tax_wealth_at_plan_end_real"] == 151870.0
    assert heirs_22["summary"]["lifetime_taxes_real"] == 5800.0
    assert heirs_22["without_conversions"]["total_roth_conversions_real"] == 0.0

    heirs_0 = _plan(client, person, heir_tax_rate_pct=0.0, **plan)
    assert heirs_0["without_conversions"]["after_tax_wealth_at_plan_end_real"] == 166500.0
    assert heirs_0["summary"]["after_tax_wealth_at_plan_end_real"] == 160700.0

    none = _plan(client, person)
    assert none["without_conversions"] is None


def test_bracket_fill_leaves_room_for_pretax_spending_withdrawals(client):
    # No brokerage: the $24,000 need comes from pretax first — $18,150
    # tax-free (includes $2,050 65+ deduction) plus $5,850 net at 10% = $24,650.00 gross.
    # The 12% fill then converts only what's left below $68,550 ($43,900.00), and its
    # $5,150.00 tax is withheld from the converted money, so income tops out at the
    # 12% bracket instead of stacking into 22%.
    _account(client, "401k", "retirement", "pretax", "Shaka", 1000000.0)
    data = _plan(
        client,
        [_person("Shaka", 64, 60)],
        spending=2000.0,
        roth_conversion_strategy="fill_bracket",
        roth_conversion_bracket_pct=12,
    )

    row = _row(data, 1)
    assert row["withdrawal_pretax"] == 24650.0
    assert row["roth_conversion"] == 43900.0
    assert row["ordinary_income"] == 68550.0
    assert row["federal_marginal_rate"] == 12.0
    assert row["taxes"] == 5800.0  # federal tax on $50,400 of taxable income
    assert row["withdrawal_roth"] == 5150.0
    assert row["roth_balance"] == 38750.0
    assert row["pretax_balance"] == 931450.0


def test_roth_first_withdrawal_order(client):
    _account(client, "401k", "retirement", "pretax", "Shaka", 100000.0)
    _account(client, "Roth IRA", "retirement", "roth", "Shaka", 5000.0)
    data = _plan(client, [_person("Shaka", 64, 60)], spending=1000.0, withdrawal_order="roth_first")

    row = _row(data, 1)
    # $5,000 of the $12,000 from Roth, the other $7,000 from pretax (untaxed,
    # inside the deduction).
    assert row["withdrawal_roth"] == 5000.0
    assert row["withdrawal_pretax"] == 7000.0
    assert data["withdrawal_order"] == "roth_first"

    resp = client.post(
        "/api/retirement",
        json={
            "annual_return_pct": 0.0,
            "withdrawal_order": "pretax_last",
            "people": [_person("Shaka", 64, 60)],
        },
    )
    assert resp.status_code == 400


def test_spending_smile_follows_blanchett_and_caps_at_one_percent(client):
    # $100,000/yr at age 65: 0.00008·65² − 0.0125·65 − 0.0066·ln(100,000)
    # + 0.546 = −0.44853%, so the next year's need is $99,551.47. By 75 the
    # formula is below −1% and is capped there.
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 5000000.0)
    spend = 100000 / 12
    data = _plan(client, [_person("Shaka", 64, 60)], spending=spend, spending_pattern="smile")
    by_age = {r["ages"]["Shaka"]: r["need"] for r in data["projection"]}
    assert by_age[65] == 100000.0
    assert by_age[66] == 99551.47
    assert round(by_age[77] / by_age[76], 6) == 0.99

    flat = _plan(client, [_person("Shaka", 64, 60)], spending=spend)
    assert {r["need"] for r in flat["projection"][1:]} == {100000.0}
    assert data["summary"]["balance_at_plan_end"] > flat["summary"]["balance_at_plan_end"]


def test_spending_smile_holds_flat_before_60_and_uses_average_age(client):
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 5000000.0)
    spend = 100000 / 12
    # Years 1–2 average 58.5 and 59.5: no change. Year 3 averages 60.5:
    # 0.00008·60.5² − 0.0125·60.5 − 0.0066·ln(100,000) + 0.546 = +0.658%,
    # applied to year 4.
    people = [_person("Shaka", 56, 50), _person("Candy", 59, 50)]
    data = _plan(client, people, spending=spend, spending_pattern="smile")
    needs = [r["need"] for r in data["projection"][1:5]]
    assert needs == [100000.0, 100000.0, 100000.0, 100658.47]


def test_response_includes_the_other_spending_pattern(client):
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 1000000.0)
    person = [_person("Shaka", 64, 60, life_expectancy=90)]

    smile = _plan(client, person, spending=6000.0, spending_pattern="smile")
    constant = _plan(client, person, spending=6000.0)

    assert smile["other_spending_pattern"]["spending_pattern"] == "constant"
    assert constant["other_spending_pattern"]["spending_pattern"] == "smile"
    # Each side matches running that pattern directly.
    assert smile["other_spending_pattern"]["summary"] == constant["summary"]
    assert smile["other_spending_pattern"]["success_pct"] == constant["monte_carlo"]["success_pct"]
    assert constant["other_spending_pattern"]["summary"] == smile["summary"]
    assert _plan(client, person)["other_spending_pattern"] is None


def _grant(db_conn, account_id, unvested_value, vest_year, vested_qty=0.0, unvested_qty=100.0):
    db_conn.execute(
        "INSERT INTO equity_grants (account_id, award_year, grant_price, vested_quantity, "
        "unvested_quantity, current_value, next_vest_date, as_of_date) VALUES (?, 2025, 1, ?, ?, ?, ?, '2026-12-03')",
        (
            account_id,
            vested_qty,
            unvested_qty,
            unvested_value * (vested_qty + unvested_qty) / unvested_qty,
            f"{vest_year}-01-27",
        ),
    )
    db_conn.commit()


def test_rsus_vest_into_the_brokerage_after_tax(client, db_conn):
    units = client.post(
        "/api/accounts", json={"name": "Stock Units", "type": "investment", "owner": "Shaka"}
    ).json()
    _grant(db_conn, units["id"], 10000.0, THIS_YEAR + 1)
    # Half vested already: only the unvested $5,000 counts (vested value
    # belongs in a normal balance snapshot).
    _grant(db_conn, units["id"], 5000.0, THIS_YEAR + 2, vested_qty=100.0, unvested_qty=100.0)
    data = _plan(client, [_person("Shaka", 50, 60)], current_balance=0.0)

    assert data["rsu_vests"] == [
        {"year": THIS_YEAR + 1, "value": 10000.0},
        {"year": THIS_YEAR + 2, "value": 5000.0},
    ]
    year1, year2 = _row(data, 1), _row(data, 2)
    assert year1["rsu_vest"] == 10000.0
    assert year1["taxes"] == 4000.0  # 40% withheld
    assert year1["taxable_balance"] == 6000.0
    assert year1["taxable_basis"] == 6000.0
    assert year1["flags"] == ["RSUs vest: 10,000 before tax"]
    assert year2["taxable_balance"] == 9000.0
    assert year2["withdrawal_taxable"] == 0.0  # the vest tax isn't paid twice


def test_unvested_rsus_grow_with_returns_until_they_vest(client, db_conn):
    units = client.post(
        "/api/accounts", json={"name": "Stock Units", "type": "investment", "owner": "Shaka"}
    ).json()
    _grant(db_conn, units["id"], 10000.0, THIS_YEAR + 2)
    data = _plan(
        client,
        [_person("Shaka", 50, 60)],
        current_balance=0.0,
        annual_return_pct=12.0,
        rsu_vest_tax_rate_pct=30.0,
    )
    # One year of growth at 1%/month before the year-2 vest.
    assert _row(data, 2)["rsu_vest"] == round(10000 * 1.01**12, 2)
    assert _row(data, 2)["taxes"] == round(10000 * 1.01**12 * 0.3, 2)


def test_guardrail_cuts_spending_while_portfolio_is_below_trigger(client):
    # $100k start, $12k/yr spending + $1,200 health, 0% return: year 2 starts
    # at $86.8k (above the $80k line), year 3 at $73.6k (below) → the $12k
    # spending goal is cut 10% to $10,800; health insurance isn't cut.
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100000.0)
    person = [_person("Shaka", 60, 60, pre_medicare_health_monthly=100)]
    data = _plan(
        client,
        person,
        spending=1000.0,
        guardrail_trigger_pct=20,
        guardrail_cut_pct=10,
        healthcare_inflation_pct=0.0,
    )

    assert [_row(data, i)["need"] for i in (1, 2, 3)] == [13200.0, 13200.0, 12000.0]
    assert _row(data, 3)["flags"] == ["Guardrail: spending cut 10%"]
    assert data["summary"]["guardrail_years"] > 0

    off = _plan(client, person, spending=1000.0, healthcare_inflation_pct=0.0)
    assert _row(off, 3)["need"] == 13200.0
    assert off["summary"]["guardrail_years"] == 0


def test_migrate_retirement_healthcare_columns_adds_missing_columns():
    import sqlite3

    from backend.database import _migrate_retirement_healthcare_columns

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE retirement_assumptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            current_balance REAL NOT NULL
        )
        """
    )
    conn.execute("INSERT INTO retirement_assumptions (current_balance) VALUES (100000)")
    conn.execute(
        """
        CREATE TABLE retirement_people (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        )
        """
    )
    conn.execute("INSERT INTO retirement_people (name) VALUES ('Shaka')")

    _migrate_retirement_healthcare_columns(conn)
    _migrate_retirement_healthcare_columns(conn)  # idempotent

    a_row = dict(conn.execute("SELECT * FROM retirement_assumptions").fetchone())
    p_row = dict(conn.execute("SELECT * FROM retirement_people").fetchone())
    assert a_row["ltc_enabled"] == 0
    assert a_row["ltc_annual_cost"] == 85000.0
    assert a_row["ltc_duration_years"] == 2
    assert p_row["medicare_monthly"] == 0.0
    conn.close()


def test_spending_smile_does_not_scale_medicare_or_ltc(client):
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 2_000_000.0)
    person = [_person("Shaka", 64, 64, life_expectancy=68, medicare_monthly=500.0)]
    common = dict(
        spending=5000.0,
        healthcare_inflation_pct=5.0,
        ltc_enabled=True,
        ltc_annual_cost=85000.0,
        ltc_duration_years=2,
    )
    constant = _plan(client, person, spending_pattern="constant", **common)
    smile = _plan(client, person, spending_pattern="smile", **common)

    assert _row(smile, 2)["living_spending"] != _row(constant, 2)["living_spending"]
    for i in range(1, 5):
        assert _row(smile, i)["healthcare_medicare"] == _row(constant, i)["healthcare_medicare"]
        assert _row(smile, i)["healthcare_ltc"] == _row(constant, i)["healthcare_ltc"]
        assert _row(smile, i)["healthcare"] == _row(constant, i)["healthcare"]
    assert (
        smile["summary"]["lifetime_healthcare_real"]
        == (constant["summary"]["lifetime_healthcare_real"])
    )


def test_ltc_duration_one_year_boundary_and_stress_description(client):
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 1_000_000.0)
    person = [_person("Shaka", 92, 65, life_expectancy=95, medicare_monthly=500.0)]
    data = _plan(
        client,
        person,
        spending=1000.0,
        healthcare_inflation_pct=0.0,
        ltc_enabled=True,
        ltc_annual_cost=85000.0,
        ltc_duration_years=1,
    )
    # Ages 93 (i=1) and 94 (i=2) must not incur LTC; only age 95 (i=3) does.
    assert _row(data, 1)["healthcare_ltc"] == 0.0
    assert _row(data, 2)["healthcare_ltc"] == 0.0
    assert _row(data, 3)["healthcare_ltc"] == 85000.0
    assert "LTC: Shaka" in _row(data, 3)["flags"]

    st = client.get("/api/retirement/stress-tests").json()
    assert st["ltc_duration_years_tested"] == 1
    assert "final 1 year of each spouse's plan" in st["ltc_scenario"]["description"]


def test_migrate_retirement_tax_detail_columns_idempotent():
    import sqlite3

    from backend.database import _migrate_retirement_tax_detail_columns

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE retirement_assumptions (id INTEGER PRIMARY KEY)")
    conn.execute("INSERT INTO retirement_assumptions (id) VALUES (1)")

    _migrate_retirement_tax_detail_columns(conn)
    _migrate_retirement_tax_detail_columns(conn)  # idempotent

    row = dict(conn.execute("SELECT * FROM retirement_assumptions").fetchone())
    assert row["taxable_dividend_yield_pct"] == 1.5
    assert row["senior_bonus_deduction_enabled"] == 0
    conn.close()


def test_tax_detail_helpers_boundaries():
    from backend.main import (
        compute_niit,
        irmaa_tier_and_surcharge,
        senior_bonus_deduction,
    )

    # Senior bonus: year window, disabled, zero seniors, and full phaseout floor
    assert senior_bonus_deduction(2024, "single", 1, 50_000.0, True) == 0.0
    assert senior_bonus_deduction(2025, "single", 1, 50_000.0, True) == 6000.0
    assert senior_bonus_deduction(2028, "mfj", 2, 150_000.0, True) == 12000.0
    assert senior_bonus_deduction(2029, "single", 1, 50_000.0, True) == 0.0
    assert senior_bonus_deduction(2027, "single", 1, 50_000.0, False) == 0.0
    assert senior_bonus_deduction(2027, "single", 0, 50_000.0, True) == 0.0
    assert senior_bonus_deduction(2027, "single", 1, 200_000.0, True) == 0.0

    # NIIT: non-positive NII, below threshold, excess-limited, NII-limited
    assert compute_niit(0.0, 300_000.0, "single") == 0.0
    assert compute_niit(-100.0, 300_000.0, "single") == 0.0
    assert compute_niit(20_000.0, 200_000.0, "single") == 0.0
    assert compute_niit(50_000.0, 230_000.0, "single") == pytest.approx(1140.0)
    assert compute_niit(20_000.0, 300_000.0, "mfj") == pytest.approx(760.0)

    # IRMAA strict Tier 4 / Tier 5 boundaries (Single: 500k, MFJ: 750k)
    assert irmaa_tier_and_surcharge(499_999.99, "single", 1.0) == (4, 6355.20)
    assert irmaa_tier_and_surcharge(500_000.0, "single", 1.0) == (5, 6936.00)
    assert irmaa_tier_and_surcharge(749_999.99, "mfj", 1.0) == (4, 6355.20)
    assert irmaa_tier_and_surcharge(750_000.0, "mfj", 1.0) == (5, 6936.00)


def test_life_event_magi_nii_and_prog_event_tax_reconciliation(client):
    y = datetime.now(timezone.utc).year
    _account(client, "Brokerage", "investment", "taxable", "Shaka", 100_000.0)
    person = [_person("Shaka", 64, 64, life_expectancy=68)]

    # Flat-override ordinary inflow -> enters MAGI, NOT NII
    # Capital gains inflow -> enters both MAGI and NII
    r1 = client.post(
        "/api/retirement/life-events",
        json={
            "name": "Flat bonus",
            "direction": "inflow",
            "amount": 180_000.0,
            "start_year": y + 1,
            "end_year": y + 1,
            "inflation_adjusted": False,
            "tax_mode": "ordinary_income",
            "tax_rate_override_pct": 25.0,
        },
    )
    assert r1.status_code in (200, 201), r1.text
    r2 = client.post(
        "/api/retirement/life-events",
        json={
            "name": "Property sale",
            "direction": "inflow",
            "amount": 50_000.0,
            "start_year": y + 1,
            "end_year": y + 1,
            "inflation_adjusted": False,
            "tax_mode": "capital_gains",
            "tax_rate_override_pct": 15.0,
        },
    )
    assert r2.status_code in (200, 201), r2.text

    data = _plan(
        client,
        person,
        spending=0.0,
        annual_return_pct=0.0,
        inflation_pct=0.0,
        state_tax_rate_pct=0.0,
        capital_gains_tax_rate_pct=0.0,
        taxable_cost_basis_pct=100.0,
        taxable_dividend_yield_pct=0.0,
        senior_bonus_deduction_enabled=True,
    )
    row1 = _row(data, 1)
    assert row1["magi"] == pytest.approx(230_000.0, abs=0.02)
    # Only the $50k capital gains inflow is NII; excess over $200k Single is $30k
    assert row1["niit_tax"] == pytest.approx(0.038 * 30_000.0, abs=0.02)
    assert row1["ordinary_income"] == pytest.approx(0.0, abs=0.02)


def test_migrate_retirement_bond_tent_columns_idempotent():
    import sqlite3

    from backend.database import _migrate_retirement_bond_tent_columns

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE retirement_assumptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            current_balance REAL NOT NULL
        )
        """
    )
    conn.execute("INSERT INTO retirement_assumptions (current_balance) VALUES (123456.0)")

    _migrate_retirement_bond_tent_columns(conn)
    _migrate_retirement_bond_tent_columns(conn)  # idempotent

    row = dict(conn.execute("SELECT * FROM retirement_assumptions").fetchone())
    assert row["current_balance"] == 123456.0
    assert row["bond_tent_enabled"] == 0
    assert row["bond_tent_sleeve_type"] == "treasury_ladder"
    assert row["bond_tent_years_before"] == 5
    assert row["bond_tent_years_after"] == 10
    assert row["bond_tent_peak_shift_pct"] == 40.0
    assert row["bond_tent_bond_return_pct"] == 4.0
    assert row["bond_tent_tips_real_yield_pct"] == 2.0
    assert row["bond_tent_bond_volatility_pct"] == 2.0
    assert row["bond_tent_state_tax_exempt"] == 1
    conn.close()


def test_bond_tent_helpers_and_schedule_edge_cases():
    import math

    from backend.main import (
        _bond_tent_is_state_tax_exempt,
        bond_tent_peak_year,
        bond_tent_schedule,
    )

    # State-tax exemption normalization by sleeve type
    assert _bond_tent_is_state_tax_exempt("treasury_ladder", False) is True
    assert _bond_tent_is_state_tax_exempt("tips_ladder", False) is True
    assert _bond_tent_is_state_tax_exempt("intermediate_bond", True) is False
    assert _bond_tent_is_state_tax_exempt("cd_money_market", True) is False
    assert _bond_tent_is_state_tax_exempt("custom", True) is True
    assert _bond_tent_is_state_tax_exempt("custom", False) is False

    # Peak year uses the latest retiring person + 1 (Year 1 when all retired)
    people = [
        {"birth_year": 1970, "retirement_age": 60},  # retires end of 2030
        {"birth_year": 1972, "retirement_age": 60},  # retires end of 2032 -> peak 2033
    ]
    assert bond_tent_peak_year(people) == 2033

    # Disabled schedule keeps base return/vol and zero shift
    peak, shifts, means, vols, eff_rets = bond_tent_schedule(
        [{"birth_year": 1970, "retirement_age": 60}],  # peak 2031
        this_year=2028,
        years=4,
        enabled=False,
        sleeve_type="treasury_ladder",
        years_before=2,
        years_after=2,
        peak_shift_pct=50.0,
        base_return_pct=7.0,
        base_volatility_pct=15.0,
        bond_return_pct=4.0,
        bond_volatility_pct=2.0,
    )
    assert peak == 2031
    assert shifts == [0.0, 0.0, 0.0, 0.0]
    assert means == [7.0, 7.0, 7.0, 7.0]
    assert vols == [15.0, 15.0, 15.0, 15.0]
    assert eff_rets == [4.0, 4.0, 4.0, 4.0]

    # TIPS ladder with annual_inflations shorter than years (falls back to inflation_pct),
    # years_before=0, years_after=0, out-of-window negative/positive d, and non-zero vol
    peak, shifts, means, vols, eff_rets = bond_tent_schedule(
        [{"birth_year": 1970, "retirement_age": 60}],  # peak 2031
        this_year=2028,
        years=5,  # years 2029..2033 -> d = [-2, -1, 0, +1, +2]
        enabled=True,
        sleeve_type="tips_ladder",
        years_before=0,
        years_after=0,
        peak_shift_pct=40.0,
        base_return_pct=8.0,
        base_volatility_pct=10.0,
        bond_return_pct=4.0,
        tips_real_yield_pct=2.0,
        bond_volatility_pct=4.0,
        inflation_pct=2.5,
        annual_inflations=[3.0, 4.0, 5.0],
    )
    assert peak == 2031
    assert shifts == [0.0, 0.0, 40.0, 0.0, 0.0]
    assert eff_rets == [5.0, 6.0, 7.0, 4.5, 4.5]
    assert means[2] == pytest.approx(0.6 * 8.0 + 0.4 * 7.0)
    assert vols[2] == pytest.approx(math.hypot(0.6 * 10.0, 0.4 * 4.0))
    assert vols[0] == pytest.approx(10.0)
    assert vols[4] == pytest.approx(10.0)

    # Zero baseline volatility stays strictly 0.0 even at peak, with ramp-in/out window
    peak, shifts, means, vols, eff_rets = bond_tent_schedule(
        [{"birth_year": 1970, "retirement_age": 60}],  # peak 2031
        this_year=2027,
        years=7,  # years 2028..2034 -> d = [-3, -2, -1, 0, +1, +2, +3]
        enabled=True,
        sleeve_type="treasury_ladder",
        years_before=2,
        years_after=2,
        peak_shift_pct=50.0,
        base_return_pct=10.0,
        base_volatility_pct=0.0,
        bond_return_pct=4.0,
        bond_volatility_pct=5.0,
    )
    assert peak == 2031
    assert shifts == [0.0, 0.0, 25.0, 50.0, 25.0, 0.0, 0.0]
    assert means == [10.0, 10.0, 8.5, 7.0, 8.5, 10.0, 10.0]
    assert vols == [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    assert eff_rets == [4.0] * 7
