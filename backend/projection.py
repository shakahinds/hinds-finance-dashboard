"""Deterministic household retirement projection and Monte Carlo engine."""

import math
import random
from datetime import datetime, timezone
from functools import lru_cache
from typing import Optional

# ---------------------------------------------------------------------------
# Retirement projection (DESIGN_retirement_drawdown_and_household.md)
#
# Ages are calendar-year ages: in projection year Y a person is
# Y - birth_year. "Retire at R" means the last working (contributing) year is
# the year they turn R; drawdown starts the next year.
# ---------------------------------------------------------------------------

# IRS Uniform Lifetime Table (Pub 590-B, Appendix B, Table III), 2022+.
RMD_UNIFORM_LIFETIME = {
    72: 27.4,
    73: 26.5,
    74: 25.5,
    75: 24.6,
    76: 23.7,
    77: 22.9,
    78: 22.0,
    79: 21.1,
    80: 20.2,
    81: 19.4,
    82: 18.5,
    83: 17.7,
    84: 16.8,
    85: 16.0,
    86: 15.2,
    87: 14.4,
    88: 13.7,
    89: 12.9,
    90: 12.2,
    91: 11.5,
    92: 10.8,
    93: 10.1,
    94: 9.5,
    95: 8.9,
    96: 8.4,
    97: 7.8,
    98: 7.3,
    99: 6.8,
    100: 6.4,
    101: 6.0,
    102: 5.6,
    103: 5.2,
    104: 4.9,
    105: 4.6,
    106: 4.3,
    107: 4.1,
    108: 3.9,
    109: 3.7,
    110: 3.5,
    111: 3.4,
    112: 3.3,
    113: 3.1,
    114: 3.0,
    115: 2.9,
    116: 2.8,
    117: 2.7,
    118: 2.5,
    119: 2.3,
    120: 2.0,
}

EARLY_WITHDRAWAL_PENALTY = 0.10
# 59½ is always reached by the end of the year you turn 60, so pretax
# withdrawals in any earlier calendar year are treated as penalized
# (conservative; no Rule of 55 / 72(t) exceptions).
PENALTY_FREE_AGE = 60
# Pre-Medicare health insurance is paid in retired years before the calendar
# year a person turns 65.
MEDICARE_AGE = 65


def rmd_age_for(birth_year: int) -> int:
    """RMD starting age under SECURE 2.0 (born 1960+ → 75)."""
    if birth_year <= 1950:
        return 72
    if birth_year <= 1959:
        return 73
    return 75


def _draw(
    balances: list[float], net_factors: list[float], needed_net: float
) -> tuple[list[float], float]:
    """Withdraw from several balances so that sum(gross * net_factor) covers
    needed_net: first in proportion to balance, then sequentially for whatever
    is left once a balance runs dry. Returns (gross per balance, net obtained)."""
    gross = [0.0] * len(balances)
    total = sum(balances)
    if needed_net <= 0 or total <= 0:
        return gross, 0.0
    got = 0.0
    for k, bal in enumerate(balances):
        gross[k] = min(bal, needed_net * bal / total / net_factors[k])
        got += gross[k] * net_factors[k]
    for k, bal in enumerate(balances):
        left = needed_net - got
        if left <= 1e-9:
            break
        extra = min(bal - gross[k], left / net_factors[k])
        gross[k] += extra
        got += extra * net_factors[k]
    return gross, got


# Federal income tax, 2026 (IRS Rev. Proc. 2025-32, after the OBBBA). Brackets
# are (top of bracket in taxable income, rate); thresholds and the standard
# deduction are indexed to the plan's inflation rate after 2026. Not modeled:
# the 65+ extra standard deduction and senior deduction, NIIT, AMT, IRMAA.
TAX_BASE_YEAR = 2026
FEDERAL_BRACKETS = {
    "mfj": [
        (24800, 0.10),
        (100800, 0.12),
        (211400, 0.22),
        (403550, 0.24),
        (512450, 0.32),
        (768700, 0.35),
        (float("inf"), 0.37),
    ],
    "single": [
        (12400, 0.10),
        (50400, 0.12),
        (105700, 0.22),
        (201775, 0.24),
        (256225, 0.32),
        (640600, 0.35),
        (float("inf"), 0.37),
    ],
}
STANDARD_DEDUCTION = {"mfj": 32200, "single": 16100}
# Social Security counted as federal ordinary income (the maximum share; this
# household's other retirement income puts it there). States like NJ don't tax it.
SS_TAXABLE_SHARE = 0.85
ROTH_CONVERSION_STRATEGIES = {"none", "fill_bracket", "fixed"}
WITHDRAWAL_ORDERS = {"pretax_first", "roth_first"}
SPENDING_PATTERNS = {"constant", "smile"}


def spending_smile_change(age: float, annual_spending: float) -> float:
    """Blanchett (2014) "retirement spending smile": the real (after-inflation)
    change in spending from one year to the next, by household age and annual
    spending in today's dollars, capped at ±1% a year as planners using it do.
    The research covers ages 60–90; below 60 spending is held flat rather than
    extrapolating the curve (which would have it rise)."""
    if age < 60:
        return 0.0
    change = 0.00008 * age**2 - 0.0125 * age - 0.0066 * math.log(max(annual_spending, 1.0)) + 0.546
    return max(-0.01, min(0.01, change))


@lru_cache(maxsize=512)
def _ordinary_segments(status: str, scale: float) -> tuple[tuple[float, float], ...]:
    """(top of segment in ordinary income, federal marginal rate): 0% up to
    the standard deduction, then each bracket, all scaled for inflation."""
    deduction = STANDARD_DEDUCTION[status] * scale
    return ((deduction, 0.0),) + tuple(
        (deduction + top * scale, rate) for top, rate in FEDERAL_BRACKETS[status]
    )


def federal_tax(ordinary_income: float, status: str, scale: float) -> float:
    tax, floor = 0.0, 0.0
    for top, rate in _ordinary_segments(status, scale):
        if ordinary_income <= floor:
            break
        tax += (min(ordinary_income, top) - floor) * rate
        floor = top
    return tax


def federal_marginal_rate(ordinary_income: float, status: str, scale: float) -> float:
    """Rate on the last dollar of ordinary_income (0 within the deduction)."""
    return next(rate for top, rate in _ordinary_segments(status, scale) if ordinary_income <= top)


def bracket_room(ordinary_income: float, bracket_rate: float, status: str, scale: float) -> float:
    """Ordinary income that can be added before leaving the bracket_rate bracket."""
    top = next(
        t for t, rate in _ordinary_segments(status, scale) if abs(rate - bracket_rate) < 1e-9
    )
    return max(0.0, top - ordinary_income)


def _gross_for_net(
    needed_net: float,
    base_income: float,
    status: str,
    scale: float,
    other_rate: float,
    cap: float,
) -> float:
    """Smallest pretax withdrawal W (≤ cap) whose after-tax amount
    W − (federal tax increase) − other_rate·W covers needed_net, walking the
    federal brackets up from base_income. other_rate = state tax + penalty."""
    withdrawn, income, left = 0.0, base_income, needed_net
    for top, rate in _ordinary_segments(status, scale):
        if left <= 1e-9 or withdrawn >= cap:
            break
        if income >= top:
            continue
        per_dollar = 1 - rate - other_rate
        if per_dollar <= 0:
            break
        take = min(top - income, left / per_dollar, cap - withdrawn)
        withdrawn += take
        income += take
        left -= take * per_dollar
    return withdrawn


_FLOW_KEYS = (
    "contributions",
    "need",
    "healthcare",
    "ss_income",
    "other_income",
    "rmd",
    "rsu_vest",
    "rsu_vest_after_tax",
    "roth_conversion",
    "ordinary_income",
    "withdrawal_taxable",
    "withdrawal_pretax",
    "withdrawal_roth",
    "taxes",
    "capital_gains_tax",
    "penalties",
    "shortfall",
)


def compute_projection(
    people: list[dict],
    pretax_by_person: dict[str, float],
    roth_by_person: dict[str, float],
    taxable_total: float,
    annual_return_pct: float,
    state_tax_rate_pct: float = 0.0,
    inflation_pct: float = 2.5,
    retirement_spending_monthly: Optional[float] = None,
    other_income_monthly: float = 0.0,
    healthcare_inflation_pct: float = 5.0,
    capital_gains_tax_rate_pct: float = 0.0,
    taxable_cost_basis_pct: float = 100.0,
    roth_conversion_strategy: str = "none",
    roth_conversion_bracket_pct: float = 22.0,
    roth_conversion_annual: float = 0.0,
    roth_conversion_stop_age: Optional[int] = None,
    withdrawal_order: str = "pretax_first",
    spending_pattern: str = "constant",
    guardrail_trigger_pct: float = 20.0,
    guardrail_cut_pct: float = 0.0,
    heir_tax_rate_pct: float = 22.0,
    rsu_vests: Optional[list[tuple[int, float]]] = None,
    rsu_vest_tax_rate_pct: float = 40.0,
    annual_returns: Optional[list[float]] = None,
    this_year: Optional[int] = None,
    mc_only: bool = False,
) -> list:
    """Deterministic year-by-year household projection from today until the
    last person reaches their life expectancy.

    Row 0 is today's balances. Each later row is one calendar year:
      1. A person past their life expectancy rolls their pretax/Roth money
         into the first surviving person's (spousal rollover). Two people
         alive file jointly, one files single.
      2. Start of year:
         - RMDs (pretax ÷ Uniform Lifetime divisor, from the RMD age).
         - Taxes on base income: federal brackets on RMDs, other income, and
           85% of SS, plus state_tax_rate_pct on all but SS.
         - In drawdown years the need is retirement_spending_monthly × 12
           (inflated; with spending_pattern="smile" also scaled each year by
           spending_smile_change at the living people's average age) plus
           each retired person's pre_medicare_health_monthly before
           MEDICARE_AGE (inflated at healthcare_inflation_pct). With a
           guardrail_cut_pct, the spending goal (not health insurance) is cut
           by that much in any drawdown year that starts with the portfolio,
           after inflation, more than guardrail_trigger_pct below its value at
           the start of the first drawdown year. The
           need plus base taxes, less SS, other income, and RMDs, is
           withdrawn taxable (grossed up for capital gains tax on the gain
           share) → pretax (grossed up through the federal brackets, state
           tax, and the 10% penalty before PENALTY_FREE_AGE) → Roth, or with
           withdrawal_order="roth_first", taxable → Roth → pretax. A
           surplus is reinvested in taxable; an uncovered gap is a shortfall.
         - Then Roth conversions, in retired years before each person's RMD
           age (or roth_conversion_stop_age): "fill_bracket" converts up to
           the top of the roth_conversion_bracket_pct federal bracket on top
           of everything above, including that year's pretax spending
           withdrawals; "fixed" converts roth_conversion_annual (today's
           dollars). Both split by pretax balance. The conversion's tax is
           paid from taxable, then withheld from the converted Roth money,
           then from pretax.
      3. Growth compounds monthly at return/12, and each working person's
         monthly contributions go into their pretax/Roth buckets and the
         household taxable bucket.

    Drawdown starts in the first year everyone still alive is retired: while
    one person works, their salary is assumed to cover living costs and their
    employer plan the family's health insurance, and conversions would stack
    on top of that salary. Without a
    retirement_spending_monthly, only RMDs, conversions, and their taxes move
    money. Salaries aren't modeled, so working-year taxes are not either.

    The taxable bucket tracks cost basis with the average-cost method: it
    starts at taxable_cost_basis_pct of today's balance, contributions and
    reinvested money add basis dollar for dollar, growth adds none, and each
    withdrawal removes basis in proportion. Dividends taxed along the way and
    the step-up in basis at death are not modeled.

    rsu_vests are unvested stock grants as (vest year, value today). Each grows
    at the year's return until its vest year; at the start of that year it is
    taxed at rsu_vest_tax_rate_pct (sell-to-cover, on top of salary) and the
    rest goes into the taxable bucket with that amount as its basis.

    pretax_balance_after_tax values leftover pretax money at heir_tax_rate_pct.
    annual_returns (one % per projected year) lets Monte Carlo reuse this
    function; by default every year earns annual_return_pct.
    """
    this_year = this_year or datetime.now(timezone.utc).year
    names = [p["name"] for p in people]
    n = len(people)
    cur_age = [this_year - p["birth_year"] for p in people]
    rmd_ages = [rmd_age_for(p["birth_year"]) for p in people]
    stop_ages = [
        min(rmd_ages[k], roth_conversion_stop_age) if roth_conversion_stop_age else rmd_ages[k]
        for k in range(n)
    ]
    pretax = [float(pretax_by_person.get(nm, 0.0)) for nm in names]
    roth = [float(roth_by_person.get(nm, 0.0)) for nm in names]
    taxable = float(taxable_total)
    basis = taxable * taxable_cost_basis_pct / 100.0
    state = state_tax_rate_pct / 100.0
    cg_tax_rate = capital_gains_tax_rate_pct / 100.0
    heir_rate = heir_tax_rate_pct / 100.0
    infl = 1 + inflation_pct / 100.0
    health_infl = 1 + healthcare_inflation_pct / 100.0
    years = max(max(p["life_expectancy"] - a for p, a in zip(people, cur_age)), 0)
    returns = annual_returns if annual_returns is not None else [annual_return_pct] * years

    def row(i: int, ages: list[int], phase: str, flows: dict) -> dict:
        total = sum(pretax) + sum(roth) + taxable
        out = {
            "year": this_year + i,
            "age": ages[0],
            "ages": dict(zip(names, ages)),
            "phase": phase,
            "balance": round(total, 2),
            "balance_real": round(total / infl**i, 2),
            "pretax_balance": round(sum(pretax), 2),
            "roth_balance": round(sum(roth), 2),
            "taxable_balance": round(taxable, 2),
            "taxable_basis": round(basis, 2),
            "pretax_by_person": {nm: round(v, 2) for nm, v in zip(names, pretax)},
            "roth_by_person": {nm: round(v, 2) for nm, v in zip(names, roth)},
            "pretax_balance_after_tax": round(sum(pretax) * (1 - heir_rate), 2),
            "federal_marginal_rate": flows.pop("federal_marginal_rate", 0.0),
            "flags": flows.pop("flags", []),
        }
        out.update({k: round(flows.get(k, 0.0), 2) for k in _FLOW_KEYS})
        return out

    pending_rsus = [[max(year, this_year + 1), float(value)] for year, value in (rsu_vests or [])]
    if mc_only:
        rows: list = [(this_year, round(sum(pretax) + sum(roth) + taxable, 2), False)]
    else:
        rows = [row(0, cur_age, "accumulation", {})]
    smile = 1.0  # real spending multiplier, starting at the first drawdown year
    guardrail_start: Optional[float] = None  # real portfolio at household retirement
    for i in range(1, years + 1):
        ages = [a + i for a in cur_age]
        alive = [ages[k] <= people[k]["life_expectancy"] for k in range(n)]
        survivors = [k for k in range(n) if alive[k]]
        for k in range(n):
            if not alive[k] and survivors:
                s = survivors[0]
                pretax[s] += pretax[k]
                roth[s] += roth[k]
                pretax[k] = roth[k] = 0.0
        status = "mfj" if len(survivors) >= 2 else "single"
        scale = infl ** max(this_year + i - TAX_BASE_YEAR, 0)
        working = [alive[k] and ages[k] <= people[k]["retirement_age"] for k in range(n)]
        retired = [alive[k] and not working[k] for k in range(n)]
        retired_year = all(retired[k] for k in survivors) if survivors else False
        in_drawdown = retired_year and retirement_spending_monthly is not None
        t = infl ** (i - 1)  # flows happen at the start of the year
        flags: list[str] = []

        healthcare = sum(
            people[k].get("pre_medicare_health_monthly", 0.0) * 12 * health_infl ** (i - 1)
            for k in range(n)
            if in_drawdown and retired[k] and ages[k] < MEDICARE_AGE
        )
        guardrail = False
        if in_drawdown and guardrail_cut_pct > 0:
            start_real = (sum(pretax) + sum(roth) + taxable) / infl ** (i - 1)
            if guardrail_start is None:
                guardrail_start = start_real
            guardrail = start_real < guardrail_start * (1 - guardrail_trigger_pct / 100.0)
            if guardrail:
                flags.append(f"Guardrail: spending cut {guardrail_cut_pct:g}%")
        cut = 1 - guardrail_cut_pct / 100.0 if guardrail else 1.0
        need = (
            retirement_spending_monthly * 12 * t * smile * cut + healthcare if in_drawdown else 0.0
        )
        if in_drawdown and spending_pattern == "smile":
            household_age = sum(ages[k] for k in survivors) / len(survivors)
            smile *= 1 + spending_smile_change(household_age, retirement_spending_monthly * 12)
        other = other_income_monthly * 12 * t if in_drawdown else 0.0
        ss = sum(
            people[k]["ss_monthly_benefit"] * 12 * t
            for k in range(n)
            if alive[k]
            and people[k].get("ss_claim_age") is not None
            and people[k].get("ss_monthly_benefit")
            and ages[k] >= people[k]["ss_claim_age"]
        )

        rmd_total = 0.0
        for k in range(n):
            if alive[k] and ages[k] >= rmd_ages[k] and pretax[k] > 0:
                amount = pretax[k] / RMD_UNIFORM_LIFETIME[min(ages[k], 120)]
                pretax[k] -= amount
                rmd_total += amount

        income = rmd_total + other + SS_TAXABLE_SHARE * ss
        taxes = federal_tax(income, status, scale) + state * (rmd_total + other)
        penalties = cg_tax = wd_taxable = wd_pretax = wd_roth = 0.0
        penalized: set[str] = set()

        def draw_taxable(gap: float) -> float:
            nonlocal taxable, basis, taxes, cg_tax, wd_taxable
            if gap <= 0 or taxable <= 0:
                return gap
            gain_share = max(0.0, 1 - basis / taxable)
            net_factor = 1 - gain_share * cg_tax_rate
            w = min(taxable, gap / net_factor)
            basis -= w * basis / taxable
            taxable -= w
            taxes += w * gain_share * cg_tax_rate
            cg_tax += w * gain_share * cg_tax_rate
            wd_taxable += w
            return gap - w * net_factor

        def draw_pretax(gap: float) -> float:
            nonlocal income, taxes, penalties, wd_pretax
            total_pretax = sum(pretax)
            if gap <= 0 or total_pretax <= 0:
                return gap
            shares = [pretax[k] / total_pretax for k in range(n)]
            pen = [
                EARLY_WITHDRAWAL_PENALTY if ages[k] < PENALTY_FREE_AGE else 0.0 for k in range(n)
            ]
            pen_rate = sum(s * p for s, p in zip(shares, pen))
            w = _gross_for_net(gap, income, status, scale, state + pen_rate, total_pretax)
            extra = (
                federal_tax(income + w, status, scale)
                - federal_tax(income, status, scale)
                + state * w
            )
            for k in range(n):
                pretax[k] -= w * shares[k]
                if w > 0 and pen[k] and shares[k] > 0:
                    penalized.add(names[k])
            income += w
            taxes += extra
            penalties += w * pen_rate
            wd_pretax += w
            return gap - (w - extra - w * pen_rate)

        def draw_roth(gap: float) -> float:
            nonlocal wd_roth
            if gap <= 0:
                return gap
            gross, got = _draw(roth, [1.0] * n, gap)
            for k in range(n):
                roth[k] -= gross[k]
            wd_roth += sum(gross)
            return gap - got

        # RSUs vesting this year land in the brokerage after sell-to-cover tax.
        rsu_vest = sum(v for year, v in pending_rsus if year == this_year + i)
        pending_rsus = [[year, v] for year, v in pending_rsus if year != this_year + i]
        rsu_tax = rsu_vest * rsu_vest_tax_rate_pct / 100.0  # withheld from the shares
        if rsu_vest:
            taxable += rsu_vest - rsu_tax
            basis += rsu_vest - rsu_tax
            flags.append(f"RSUs vest: {round(rsu_vest):,} before tax")

        # 1. Spending (plus tax on RMDs and other income): taxable first, then
        #    pretax and Roth in withdrawal_order.
        gap = need + taxes - ss - other - rmd_total
        taxes += rsu_tax
        if gap < 0:
            taxable += -gap
            basis += -gap
            gap = 0.0
        gap = draw_taxable(gap)
        if withdrawal_order == "roth_first":
            gap = draw_pretax(draw_roth(gap))
        else:
            gap = draw_roth(draw_pretax(gap))

        # 2. Roth conversion sized on top of the spending withdrawals, so
        #    "fill the bracket" means total ordinary income tops out there.
        eligible = [
            k
            for k in range(n)
            if retired_year and retired[k] and ages[k] < stop_ages[k] and pretax[k] > 0
        ]
        eligible_pretax = sum(pretax[k] for k in eligible)
        conversion = 0.0
        if eligible and roth_conversion_strategy == "fill_bracket":
            conversion = bracket_room(income, roth_conversion_bracket_pct / 100.0, status, scale)
        elif eligible and roth_conversion_strategy == "fixed":
            conversion = roth_conversion_annual * t
        conversion = min(conversion, eligible_pretax)
        if conversion > 0:
            for k in eligible:
                moved = conversion * pretax[k] / eligible_pretax
                pretax[k] -= moved
                roth[k] += moved
            conversion_tax = (
                federal_tax(income + conversion, status, scale)
                - federal_tax(income, status, scale)
                + state * conversion
            )
            income += conversion
            taxes += conversion_tax
            # Pay it from taxable, else withhold it from the converted Roth
            # money; pretax last, since that would push income past the bracket.
            gap += draw_pretax(draw_roth(draw_taxable(conversion_tax)))
        ordinary_income = income
        for name in names:
            if name in penalized:
                flags.append(f"{name}: 10% early-withdrawal penalty")

        shortfall = gap if gap > 0.005 else 0.0
        if shortfall:
            flags.append("shortfall")

        g = 1 + max(returns[i - 1], -99.0) / 100.0 / 12.0
        growth = g**12
        annuity = (growth - 1) / (g - 1) if g != 1 else 12.0
        contributions = 0.0
        taxable_contrib = 0.0
        for k in range(n):
            p = people[k]
            c_pre = p["contrib_pretax_monthly"] if working[k] else 0.0
            c_roth = p["contrib_roth_monthly"] if working[k] else 0.0
            c_tax = p["contrib_taxable_monthly"] if working[k] else 0.0
            pretax[k] = pretax[k] * growth + c_pre * annuity
            roth[k] = roth[k] * growth + c_roth * annuity
            taxable_contrib += c_tax
            contributions += 12 * (c_pre + c_roth + c_tax)
        taxable = taxable * growth + taxable_contrib * annuity
        basis += taxable_contrib * 12
        for pending in pending_rsus:
            pending[1] *= growth

        if mc_only:
            total = sum(pretax) + sum(roth) + taxable
            rows.append((this_year + i, round(total / infl**i, 2), round(shortfall, 2) > 0))
            continue

        rows.append(
            row(
                i,
                ages,
                "drawdown" if retired_year else "accumulation",
                {
                    "contributions": contributions,
                    "need": need,
                    "healthcare": healthcare,
                    "ss_income": ss,
                    "other_income": other,
                    "rmd": rmd_total,
                    "rsu_vest": rsu_vest,
                    "rsu_vest_after_tax": rsu_vest - rsu_tax,
                    "roth_conversion": conversion,
                    "ordinary_income": ordinary_income,
                    "withdrawal_taxable": wd_taxable,
                    "withdrawal_pretax": wd_pretax,
                    "withdrawal_roth": wd_roth,
                    "taxes": taxes,
                    "capital_gains_tax": cg_tax,
                    "penalties": penalties,
                    "shortfall": shortfall,
                    "federal_marginal_rate": round(
                        100 * federal_marginal_rate(ordinary_income, status, scale), 1
                    )
                    if retired_year
                    else 0.0,
                    "flags": flags,
                },
            )
        )
    return rows


def after_tax_wealth(
    row: dict, capital_gains_tax_rate_pct: float, heir_tax_rate_pct: float
) -> float:
    """What a row's balances are worth after tax: pretax at the heirs' rate,
    taxable less capital gains tax on its unrealized gain, Roth in full."""
    gain = max(row["taxable_balance"] - row["taxable_basis"], 0.0)
    return (
        row["pretax_balance"] * (1 - heir_tax_rate_pct / 100.0)
        + row["taxable_balance"]
        - gain * capital_gains_tax_rate_pct / 100.0
        + row["roth_balance"]
    )


def summarize_projection(
    rows: list[dict],
    drawdown_configured: bool,
    inflation_pct: float,
    capital_gains_tax_rate_pct: float,
    heir_tax_rate_pct: float,
) -> dict:
    """Headline results; totals are in today's dollars (row i ÷ inflation^i)."""
    infl = 1 + inflation_pct / 100.0
    real = lambda key: [r[key] / infl**i for i, r in enumerate(rows)]
    first_dd = next((i for i, r in enumerate(rows) if r["phase"] == "drawdown"), None)
    at_retirement = rows[first_dd - 1] if first_dd else None
    depleted = next((r for r in rows if r["shortfall"] > 0), None)
    penalty = next((r for r in rows if r["penalties"] > 0), None)
    # SS and other income inflate with spending, so the highest ratio is the
    # one once every person's SS has started.
    coverage = [(r["ss_income"] + r["other_income"]) / r["need"] for r in rows if r["need"] > 0]
    end = rows[-1]
    return {
        "drawdown_configured": drawdown_configured,
        "first_retirement_year": at_retirement["year"] if at_retirement else None,
        "balance_at_first_retirement": at_retirement["balance"] if at_retirement else None,
        "balance_at_first_retirement_real": at_retirement["balance_real"]
        if at_retirement
        else None,
        "depletion_year": depleted["year"] if depleted else None,
        "depletion_ages": depleted["ages"] if depleted else None,
        "plan_end_year": end["year"],
        "balance_at_plan_end": end["balance"],
        "balance_at_plan_end_real": end["balance_real"],
        "first_penalty_year": penalty["year"] if penalty else None,
        "income_coverage_pct": round(min(max(coverage), 1.0) * 100, 1) if coverage else None,
        "lifetime_taxes_real": round(sum(real("taxes")) + sum(real("penalties")), 2),
        "total_rmds_real": round(sum(real("rmd")), 2),
        "peak_rmd_real": round(max(real("rmd")), 2),
        "total_roth_conversions_real": round(sum(real("roth_conversion")), 2),
        "guardrail_years": sum(any(f.startswith("Guardrail") for f in r["flags"]) for r in rows),
        "after_tax_wealth_at_plan_end_real": round(
            after_tax_wealth(end, capital_gains_tax_rate_pct, heir_tax_rate_pct)
            / infl ** (len(rows) - 1),
            2,
        ),
    }


MONTE_CARLO_RUNS = 1000
# Fixed seed: the same inputs always give the same odds, so the number only
# moves when an assumption or balance changes.
MONTE_CARLO_SEED = 20261206


def _freeze_projection_value(val):
    if isinstance(val, dict):
        return tuple(sorted((k, _freeze_projection_value(v)) for k, v in val.items()))
    if isinstance(val, (list, tuple)):
        return tuple(_freeze_projection_value(v) for v in val)
    return val


@lru_cache(maxsize=128)
def _run_monte_carlo_cached(
    frozen_kwargs: tuple,
    years: int,
    mean_return_pct: float,
    volatility_pct: float,
    runs: int,
) -> tuple[float, tuple[tuple[int, float, float, float], ...]]:
    kwargs: dict = {}
    for k, v in frozen_kwargs:
        if k == "people":
            kwargs[k] = [dict(person) for person in v]
        elif k in ("pretax_by_person", "roth_by_person"):
            kwargs[k] = dict(v)
        elif k == "rsu_vests" and v is not None:
            kwargs[k] = [tuple(item) for item in v]
        else:
            kwargs[k] = v

    # With 0% volatility, every Gaussian draw equals mean_return_pct identically.
    if volatility_pct == 0.0:
        mc_rows = compute_projection(
            **kwargs, annual_returns=[mean_return_pct] * years, mc_only=True
        )
        success_pct = 0.0 if any(sf for _, _, sf in mc_rows) else 100.0
        bands = tuple((year, bal, bal, bal) for year, bal, _ in mc_rows)
        return success_pct, bands

    rng = random.Random(MONTE_CARLO_SEED)
    successes = 0
    by_year: list[list[float]] = []
    years_out: list[int] = []
    for _ in range(runs):
        returns = [rng.gauss(mean_return_pct, volatility_pct) for _ in range(years)]
        mc_rows = compute_projection(**kwargs, annual_returns=returns, mc_only=True)
        if not any(sf for _, _, sf in mc_rows):
            successes += 1
        if not by_year:
            by_year = [[] for _ in mc_rows]
            years_out = [y for y, _, _ in mc_rows]
        for col, (_, bal, _) in zip(by_year, mc_rows):
            col.append(bal)

    def pct(sorted_col: list[float], q: float) -> float:
        return round(sorted_col[int(q * (len(sorted_col) - 1))], 2)

    bands_list = []
    for year, col in zip(years_out, by_year):
        col.sort()
        bands_list.append((year, pct(col, 0.1), pct(col, 0.5), pct(col, 0.9)))
    return round(100.0 * successes / runs, 1), tuple(bands_list)


def run_monte_carlo(
    projection_kwargs: dict,
    years: int,
    mean_return_pct: float,
    volatility_pct: float,
    runs: int = MONTE_CARLO_RUNS,
) -> dict:
    """Run compute_projection over `runs` random return sequences (normal
    annual returns, mean_return_pct ± volatility_pct). A run succeeds when it
    never has a shortfall. Returns the success rate and 10th/50th/90th
    percentile balances per year in today's dollars."""
    frozen = _freeze_projection_value(projection_kwargs)
    success_pct, bands = _run_monte_carlo_cached(
        frozen, years, mean_return_pct, volatility_pct, runs
    )
    return {
        "runs": runs,
        "success_pct": success_pct,
        "volatility_pct": volatility_pct,
        "bands_real": [
            {"year": year, "p10": p10, "p50": p50, "p90": p90} for year, p10, p50, p90 in bands
        ],
    }
