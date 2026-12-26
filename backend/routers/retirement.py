"""Retirement accounts, assumptions, and tax-aware projection routes."""

import sqlite3
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from backend.deps import get_db, row_to_dict
from backend.projection import (
    ROTH_CONVERSION_STRATEGIES,
    SPENDING_PATTERNS,
    WITHDRAWAL_ORDERS,
    compute_projection,
    rmd_age_for,
    run_monte_carlo,
    summarize_projection,
)
from backend.schemas import (
    ContributionSourceEntry,
    RetirementAccountEntry,
    RetirementAccountsOut,
    RetirementAssumptionsIn,
    RetirementAssumptionsOut,
    RetirementPersonIn,
    RetirementPersonOut,
)

router = APIRouter()


def grant_split_values(row: sqlite3.Row) -> tuple[float, float]:
    from backend.main import _grant_split_values

    return _grant_split_values(row)


# ---------------------------------------------------------------------------
# Retirement accounts, assumptions + tax-aware projection
# (DESIGN_retirement_and_tax_treatment.md §3)
# ---------------------------------------------------------------------------


def _contribution_source_breakdowns(
    conn: sqlite3.Connection,
) -> dict[int, list[sqlite3.Row]]:
    """Latest-month contribution-source rows per account.

    For each account with rows in retirement_contribution_sources, return only
    the rows from that account's most recent month (each account's breakdown
    is a point-in-time split, so mixing months would double-count)."""
    rows = conn.execute(
        """
        SELECT s.account_id, s.source_name, s.tax_bucket, s.balance
        FROM retirement_contribution_sources s
        WHERE s.month = (
            SELECT MAX(s2.month) FROM retirement_contribution_sources s2
            WHERE s2.account_id = s.account_id
        )
        ORDER BY s.account_id, s.id
        """
    ).fetchall()
    by_account: dict[int, list[sqlite3.Row]] = {}
    for r in rows:
        by_account.setdefault(r["account_id"], []).append(r)
    return by_account


def _retirement_buckets(conn: sqlite3.Connection) -> RetirementAccountsOut:
    """Build the retirement account list + tax-treatment bucket totals.

    Lists every type='retirement' account with its LATEST net worth snapshot
    balance — accounts with zero snapshots are included with balance=null and
    needs_snapshot=true (same never-silently-drop rule as /api/networth).

    Accounts with retirement_contribution_sources rows (e.g. a 401(k) holding
    Before-tax + Roth 401(k) + Company Match money in one account) get their
    pretax/roth split from the latest month's source rows instead of lumping
    the whole balance under their single tax_treatment. Accounts without
    breakdown rows keep the original whole-balance behavior.

    taxable_investable_total sums type='investment' accounts (the Northstar
    brokerage): retirement-relevant money even though it isn't tax-advantaged.
    Those accounts contribute to the total but aren't listed individually.
    """
    rows = conn.execute(
        """
        SELECT a.id, a.name, a.type, a.tax_treatment, a.owner,
               (SELECT n.balance FROM net_worth_snapshots n
                WHERE n.account_id = a.id ORDER BY n.month DESC LIMIT 1) AS balance
        FROM accounts a
        WHERE a.type IN ('retirement', 'investment')
        ORDER BY a.name
        """
    ).fetchall()
    breakdowns = _contribution_source_breakdowns(conn)

    accounts: list[RetirementAccountEntry] = []
    pretax_total = roth_total = taxable_total = 0.0
    for r in rows:
        balance = r["balance"]
        if r["type"] == "retirement":
            source_rows = breakdowns.get(r["id"], [])
            if source_rows:
                pretax_balance = round(
                    sum(s["balance"] for s in source_rows if s["tax_bucket"] == "pretax"), 2
                )
                roth_balance = round(
                    sum(s["balance"] for s in source_rows if s["tax_bucket"] == "roth"), 2
                )
                # The source rows ARE the balance; a lump snapshot (if any)
                # would double-count against them, so the account's effective
                # balance is the sum of its sources.
                balance = round(pretax_balance + roth_balance, 2)
            elif balance is not None and r["tax_treatment"] == "roth":
                pretax_balance, roth_balance = 0.0, balance
            elif balance is not None:
                # Default unclassified retirement money to pretax — that's
                # what this household actually holds (401k + Trad IRAs).
                pretax_balance, roth_balance = balance, 0.0
            else:
                pretax_balance = roth_balance = 0.0
            accounts.append(
                RetirementAccountEntry(
                    id=r["id"],
                    name=r["name"],
                    tax_treatment=r["tax_treatment"],
                    owner=r["owner"],
                    balance=balance,
                    needs_snapshot=balance is None,
                    pretax_balance=pretax_balance,
                    roth_balance=roth_balance,
                    has_source_breakdown=bool(source_rows),
                    sources=[
                        ContributionSourceEntry(
                            source_name=s["source_name"],
                            balance=s["balance"],
                            tax_bucket=s["tax_bucket"],
                        )
                        for s in source_rows
                    ],
                )
            )
            pretax_total += pretax_balance
            roth_total += roth_balance
        elif balance is not None:  # type == 'investment'
            taxable_total += balance

    return RetirementAccountsOut(
        accounts=accounts,
        pretax_total=round(pretax_total, 2),
        roth_total=round(roth_total, 2),
        taxable_investable_total=round(taxable_total, 2),
        has_linked_accounts=len(rows) > 0,
    )


def _load_people(conn: sqlite3.Connection) -> list[dict]:
    return [
        row_to_dict(r)
        for r in conn.execute("SELECT * FROM retirement_people ORDER BY id").fetchall()
    ]


def _match_person(owner: Optional[str], names: list[str]) -> Optional[str]:
    key = (owner or "").strip().lower()
    return next((nm for nm in names if nm.strip().lower() == key), None)


def _assign_owners(
    buckets: RetirementAccountsOut, names: list[str]
) -> tuple[dict[str, float], dict[str, float]]:
    """Split pretax/Roth balances by account owner. Accounts whose owner
    matches no person still count, under the first person, and are flagged
    needs_owner (never silently dropped)."""
    pretax_by = {nm: 0.0 for nm in names}
    roth_by = {nm: 0.0 for nm in names}
    for a in buckets.accounts:
        owner = _match_person(a.owner, names)
        a.needs_owner = bool(names) and owner is None
        owner = owner or (names[0] if names else None)
        if owner is not None:
            pretax_by[owner] += a.pretax_balance
            roth_by[owner] += a.roth_balance
    return pretax_by, roth_by


@router.get("/api/retirement/accounts", response_model=RetirementAccountsOut)
def get_retirement_accounts(conn: sqlite3.Connection = Depends(get_db)):
    buckets = _retirement_buckets(conn)
    _assign_owners(buckets, [p["name"] for p in _load_people(conn)])
    return buckets


_PERSON_FIELDS = list(RetirementPersonIn.model_fields)
# Household assumptions stored on retirement_assumptions; all but
# return_volatility_pct are compute_projection keyword arguments.
_HOUSEHOLD_FIELDS = [
    f for f in RetirementAssumptionsIn.model_fields if f not in ("current_balance", "people")
]


def _build_retirement_out(
    data: dict, people: list[dict], conn: sqlite3.Connection, comparisons: bool = True
) -> RetirementAssumptionsOut:
    """Map account balances onto people, run the household projection (and
    Monte Carlo when a spending goal is set), and assemble the response.
    With zero retirement/investment accounts, the manual current_balance is
    used as the first person's pretax money (conservative). With Roth
    conversions on, the same plan is also run without them for comparison,
    and with a spending goal, with the other spending pattern; `comparisons`
    False skips both runs (Home needs only the plan itself)."""
    this_year = datetime.now(timezone.utc).year
    names = [p["name"] for p in people]
    buckets = _retirement_buckets(conn)
    pretax_by, roth_by = _assign_owners(buckets, names)
    if buckets.has_linked_accounts:
        taxable = buckets.taxable_investable_total
        current_balance = round(buckets.pretax_total + buckets.roth_total + taxable, 2)
        balance_derived = True
    else:
        current_balance = data["current_balance"] or 0.0
        pretax_by[names[0]] = current_balance
        taxable = 0.0
        balance_derived = False

    household = {f: data[f] for f in _HOUSEHOLD_FIELDS}
    spending = household["retirement_spending_monthly"]
    # Each grant's unvested units are assumed to vest in full on its next
    # vest date (the statements list one date per award).
    rsu_by_year: dict[int, float] = {}
    for g in conn.execute("SELECT * FROM equity_grants WHERE unvested_quantity > 0").fetchall():
        year = int((g["next_vest_date"] or str(this_year + 1))[:4])
        rsu_by_year[year] = rsu_by_year.get(year, 0.0) + grant_split_values(g)[1]
    rsu_vests = sorted(rsu_by_year.items())
    projection_kwargs = dict(
        people=[{f: p[f] for f in _PERSON_FIELDS} for p in people],
        pretax_by_person=pretax_by,
        roth_by_person=roth_by,
        taxable_total=taxable,
        this_year=this_year,
        rsu_vests=rsu_vests,
        **{f: v for f, v in household.items() if f != "return_volatility_pct"},
    )

    def run(kwargs: dict) -> tuple[list[dict], dict, Optional[dict]]:
        rows = compute_projection(**kwargs)
        summary = summarize_projection(
            rows,
            spending is not None,
            household["inflation_pct"],
            household["capital_gains_tax_rate_pct"],
            household["heir_tax_rate_pct"],
        )
        mc = (
            run_monte_carlo(
                kwargs,
                years=len(rows) - 1,
                mean_return_pct=household["annual_return_pct"],
                volatility_pct=household["return_volatility_pct"],
            )
            if spending is not None
            else None
        )
        return rows, summary, mc

    projection, summary, monte_carlo = run(projection_kwargs)
    without, without_success = None, None
    if comparisons and household["roth_conversion_strategy"] != "none":
        _, without, without_mc = run({**projection_kwargs, "roth_conversion_strategy": "none"})
        without_success = without_mc["success_pct"] if without_mc else None
    other_pattern = None
    if comparisons and spending is not None:
        pattern = "constant" if household["spending_pattern"] == "smile" else "smile"
        _, pattern_summary, pattern_mc = run({**projection_kwargs, "spending_pattern": pattern})
        other_pattern = {
            "spending_pattern": pattern,
            "summary": pattern_summary,
            "success_pct": pattern_mc["success_pct"],
        }

    people_out = []
    for p in people:
        current_age = this_year - p["birth_year"]
        rmd_age = rmd_age_for(p["birth_year"])
        people_out.append(
            RetirementPersonOut(
                **{f: p[f] for f in _PERSON_FIELDS},
                current_age=current_age,
                rmd_age=rmd_age,
                years_until_rmd=rmd_age - current_age,
                needs_review=not p["reviewed"],
                pretax_total=round(pretax_by[p["name"]], 2),
                roth_total=round(roth_by[p["name"]], 2),
            )
        )

    return RetirementAssumptionsOut(
        id=data["id"],
        updated_at=data["updated_at"],
        current_balance=current_balance,
        balance_derived=balance_derived,
        **household,
        pretax_total=buckets.pretax_total,
        roth_total=buckets.roth_total,
        taxable_investable_total=buckets.taxable_investable_total,
        people=people_out,
        summary=summary,
        projection=projection,
        monte_carlo=monte_carlo,
        without_conversions=without,
        without_conversions_success_pct=without_success,
        other_spending_pattern=other_pattern,
        rsu_vests=[{"year": y, "value": round(v, 2)} for y, v in rsu_vests],
    )


def _saved_retirement(
    conn: sqlite3.Connection, comparisons: bool = True
) -> Optional[RetirementAssumptionsOut]:
    row = conn.execute("SELECT * FROM retirement_assumptions ORDER BY id DESC LIMIT 1").fetchone()
    people = _load_people(conn)
    if row is None or not people:
        return None
    return _build_retirement_out(row_to_dict(row), people, conn, comparisons)


@router.get("/api/retirement", response_model=Optional[RetirementAssumptionsOut])
def get_retirement(conn: sqlite3.Connection = Depends(get_db)):
    return _saved_retirement(conn)


def _validate_retirement(assumptions: RetirementAssumptionsIn) -> None:
    this_year = datetime.now(timezone.utc).year

    def bad(detail: str):
        raise HTTPException(status_code=400, detail=detail)

    names = [p.name.strip() for p in assumptions.people]
    if any(not nm for nm in names) or len({nm.lower() for nm in names}) != len(names):
        bad("people need unique, non-empty names")
    for p in assumptions.people:
        if not 1900 <= p.birth_year <= this_year:
            bad(f"{p.name}: birth_year is out of range")
        if not this_year - p.birth_year <= p.life_expectancy <= 120:
            bad(f"{p.name}: life_expectancy must be between current age and 120")
        if not 0 <= p.retirement_age <= p.life_expectancy:
            bad(f"{p.name}: retirement_age must be <= life_expectancy")
        if p.ss_claim_age is not None and not 62 <= p.ss_claim_age <= 70:
            bad(f"{p.name}: ss_claim_age must be 62–70")
        if p.pre_medicare_health_monthly < 0:
            bad(f"{p.name}: pre_medicare_health_monthly must be >= 0")
    for field in (
        "state_tax_rate_pct",
        "heir_tax_rate_pct",
        "capital_gains_tax_rate_pct",
        "rsu_vest_tax_rate_pct",
    ):
        if not 0 <= getattr(assumptions, field) < 60:
            bad(f"{field} must be 0–60")
    if not 0 <= assumptions.taxable_cost_basis_pct <= 100:
        bad("taxable_cost_basis_pct must be 0–100")
    if (
        assumptions.retirement_spending_monthly is not None
        and assumptions.retirement_spending_monthly < 0
    ):
        bad("retirement_spending_monthly must be >= 0")
    if assumptions.return_volatility_pct < 0:
        bad("return_volatility_pct must be >= 0")
    if assumptions.roth_conversion_strategy not in ROTH_CONVERSION_STRATEGIES:
        bad(f"roth_conversion_strategy must be one of {sorted(ROTH_CONVERSION_STRATEGIES)}")
    if assumptions.roth_conversion_bracket_pct not in {10, 12, 22, 24, 32, 35}:
        bad("roth_conversion_bracket_pct must be a federal bracket: 10, 12, 22, 24, 32, or 35")
    if assumptions.roth_conversion_annual < 0:
        bad("roth_conversion_annual must be >= 0")
    if assumptions.withdrawal_order not in WITHDRAWAL_ORDERS:
        bad(f"withdrawal_order must be one of {sorted(WITHDRAWAL_ORDERS)}")
    if not 0 <= assumptions.guardrail_cut_pct <= 50:
        bad("guardrail_cut_pct must be 0–50")
    if not 0 < assumptions.guardrail_trigger_pct < 100:
        bad("guardrail_trigger_pct must be between 0 and 100")
    if assumptions.spending_pattern not in SPENDING_PATTERNS:
        bad(f"spending_pattern must be one of {sorted(SPENDING_PATTERNS)}")


@router.post("/api/retirement", response_model=RetirementAssumptionsOut)
def create_retirement(
    assumptions: RetirementAssumptionsIn, conn: sqlite3.Connection = Depends(get_db)
):
    """Save the household assumptions (a new versioned row, as before) and
    replace the set of people with the ones posted."""
    _validate_retirement(assumptions)
    now_utc = datetime.now(timezone.utc)
    updated_at = now_utc.replace(tzinfo=None).isoformat()

    names = [p.name.strip() for p in assumptions.people]
    conn.execute(
        f"DELETE FROM retirement_people WHERE name NOT IN ({','.join('?' * len(names))})",
        names,
    )
    for p, name in zip(assumptions.people, names):
        values = {**p.model_dump(), "name": name}
        conn.execute(
            f"""
            INSERT INTO retirement_people ({", ".join(_PERSON_FIELDS)}, reviewed, updated_at)
            VALUES ({", ".join("?" * len(_PERSON_FIELDS))}, 1, ?)
            ON CONFLICT(name) DO UPDATE SET
                {", ".join(f"{f} = excluded.{f}" for f in _PERSON_FIELDS if f != "name")},
                reviewed = 1, updated_at = excluded.updated_at
            """,
            [values[f] for f in _PERSON_FIELDS] + [updated_at],
        )

    # current_age / retirement_age / monthly_contribution are legacy NOT NULL
    # columns; fill them from the first person so older code paths stay sane.
    first = assumptions.people[0]
    columns = {
        "current_balance": assumptions.current_balance or 0.0,
        "monthly_contribution": first.contrib_pretax_monthly
        + first.contrib_roth_monthly
        + first.contrib_taxable_monthly,
        "current_age": now_utc.year - first.birth_year,
        "retirement_age": first.retirement_age,
        **{f: getattr(assumptions, f) for f in _HOUSEHOLD_FIELDS},
        "updated_at": updated_at,
    }
    cur = conn.execute(
        f"INSERT INTO retirement_assumptions ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' * len(columns))})",
        list(columns.values()),
    )
    row = conn.execute(
        "SELECT * FROM retirement_assumptions WHERE id = ?", (cur.lastrowid,)
    ).fetchone()
    return _build_retirement_out(row_to_dict(row), _load_people(conn), conn)
