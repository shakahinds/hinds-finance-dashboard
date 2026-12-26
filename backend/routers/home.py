"""Home overview endpoint aggregating net worth, cash flow, attention items, and retirement."""

import sqlite3
from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query

from backend.deps import get_db
from backend.routers.retirement import _saved_retirement

router = APIRouter()


_BANK_TYPES_SQL = "('checking', 'savings', 'credit')"
INCOME = "income"
SPENDING = "spending"
TRANSFER = "transfer"


def counted_transactions(*args, **kwargs):
    from backend.main import counted_transactions as _counted_transactions

    return _counted_transactions(*args, **kwargs)


def _net_worth_totals(rows):
    from backend.main import net_worth_totals

    return net_worth_totals(rows)


def _get_income_categories(conn):
    from backend.main import _income_categories

    return _income_categories(conn)


def _get_reimbursement_categories():
    from backend.main import REIMBURSEMENT_CATEGORIES

    return REIMBURSEMENT_CATEGORIES


def _spending_by_month(*args, **kwargs):
    from backend.main import spending_by_month

    return spending_by_month(*args, **kwargs)


# ---------------------------------------------------------------------------
# Home overview
# ---------------------------------------------------------------------------


def _shift_month(month: str, delta: int) -> str:
    """The YYYY-MM `delta` months after `month` (before, when negative)."""
    index = int(month[:4]) * 12 + int(month[5:7]) - 1 + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _month_range(month: str) -> tuple[str, str]:
    """Bounds for ISO dates in `month`, the second exclusive. The upper bound
    stays inside the month's prefix: the first of the next month would not
    after 9999-12, since "10000-01-01" sorts before "9999-12-05"."""
    return f"{month}-01", f"{month}-32"


def _home_net_worth(conn: sqlite3.Connection) -> Optional[dict]:
    rows = conn.execute(
        """
        SELECT n.account_id, n.month, n.balance, a.type AS account_type
        FROM net_worth_snapshots n JOIN accounts a ON a.id = n.account_id
        ORDER BY n.month, a.name
        """
    ).fetchall()
    if not rows:
        return None
    as_of = rows[-1]["month"]

    def worth_at(month: str) -> Optional[float]:
        # Each account at its latest balance dated `month` or earlier, so an
        # account not yet updated this month still counts at its last one.
        # Rows come in GET /api/networth's order, so the sums match it.
        latest = {r["account_id"]: r for r in rows if r["month"] <= month}
        if not latest:
            return None
        assets, liabilities, _ = _net_worth_totals(list(latest.values()))
        return assets - liabilities

    total = worth_at(as_of) or 0.0

    def change(months: int) -> Optional[float]:
        before = worth_at(_shift_month(as_of, -months))
        return None if before is None else round(total - before, 2)

    return {
        "as_of_month": as_of,
        "total": round(total, 2),
        "change_1m": change(1),
        "change_12m": change(12),
    }


def _has_bank_transactions(conn: sqlite3.Connection, month: str) -> bool:
    return (
        conn.execute(
            f"""
            SELECT 1 FROM transactions t JOIN accounts a ON a.id = t.account_id
            WHERE a.type IN {_BANK_TYPES_SQL} AND t.date >= ? AND t.date < ? LIMIT 1
            """,
            _month_range(month),
        ).fetchone()
        is not None
    )


class _MonthFlow:
    """One month's income, spending per category, and whether any bank
    account has a transaction in it, added up by Home's rules."""

    def __init__(self) -> None:
        self.income = 0.0
        self.spending: dict[str, float] = {}
        self.has_transactions = False
        # Per kind, each category's counted sum and number of transactions.
        self.by_category: dict[str, dict[str, float]] = {INCOME: {}, SPENDING: self.spending}
        self.counts: dict[str, dict[str, int]] = {INCOME: {}, SPENDING: {}}


def _cash_flow_by_month(
    conn: sqlite3.Connection, last: str, count: int = 1
) -> dict[str, _MonthFlow]:
    """The `count` months ending with `last` (YYYY-MM), oldest first, by
    Home's rules, with the rental property's costs counted."""
    months = [_shift_month(last, i - count + 1) for i in range(count)]
    flows = {m: _MonthFlow() for m in months}
    for r, counted in counted_transactions(conn, f"{months[0]}-01", f"{last}-32"):
        flow = flows.setdefault(r["date"][:7], _MonthFlow())
        flow.has_transactions = True
        if counted is None or counted.kind == TRANSFER:
            continue
        if counted.kind == INCOME:
            flow.income += counted.amount
        sums, counts = flow.by_category[counted.kind], flow.counts[counted.kind]
        sums[counted.category] = sums.get(counted.category, 0.0) + counted.amount
        counts[counted.category] = counts.get(counted.category, 0) + 1
    return flows


def _month_cash_flow(conn: sqlite3.Connection, month: str) -> tuple[float, dict[str, float]]:
    """Income for `month` and its spending per category, by Home's rules."""
    flow = _cash_flow_by_month(conn, month)[month]
    return flow.income, flow.spending


def _default_report_month(conn: sqlite3.Connection) -> Optional[str]:
    """The latest month before the current one with a transaction on a
    checking, savings, or credit account, so a month still in progress never
    sets it; None when there is none."""
    today = date.today()
    current = f"{today.year:04d}-{today.month:02d}"
    return conn.execute(
        f"""
        SELECT MAX(SUBSTR(t.date, 1, 7)) FROM transactions t
        JOIN accounts a ON a.id = t.account_id
        WHERE a.type IN {_BANK_TYPES_SQL} AND t.date < ?
        """,
        (f"{current}-01",),
    ).fetchone()[0]


def _home_budget(conn: sqlite3.Connection, month: str, spending: dict[str, float]) -> dict:
    rows = conn.execute(
        """
        SELECT c.name, b.amount FROM budgets b JOIN categories c ON c.id = b.category_id
        WHERE b.month = ? AND b.amount > 0 AND c.is_income = 0
        """,
        (month,),
    ).fetchall()
    # A budget that rounds to $0.00, such as 0.001, counts as a zero budget.
    rows = [r for r in rows if round(r["amount"], 2) > 0]
    categories = []
    for r in rows:
        budget = round(r["amount"], 2)
        spent = round(spending.get(r["name"], 0.0), 2)
        categories.append(
            {"category": r["name"], "budget": budget, "spent": spent, "over": spent > budget}
        )
    categories.sort(key=lambda c: (-c["spent"] / c["budget"], c["category"]))
    return {
        "budgeted": round(sum(r["amount"] for r in rows), 2),
        "spent": round(sum(spending.get(r["name"], 0.0) for r in rows), 2),
        "over_count": sum(c["over"] for c in categories),
        "categories": categories,
    }


def _home_attention(
    conn: sqlite3.Connection, last_full_month: str, as_of: Optional[str], month: Optional[str]
) -> list[dict]:
    without_balance = conn.execute(
        """
        SELECT COUNT(*) FROM accounts a
        WHERE NOT EXISTS (SELECT 1 FROM net_worth_snapshots n WHERE n.account_id = a.id)
        """
    ).fetchone()[0]
    cutoff = max(as_of, last_full_month) if as_of else last_full_month
    stale = conn.execute(
        """
        SELECT COUNT(*) FROM accounts a
        WHERE EXISTS (SELECT 1 FROM net_worth_snapshots n WHERE n.account_id = a.id)
          AND NOT EXISTS (
              SELECT 1 FROM net_worth_snapshots n WHERE n.account_id = a.id AND n.month >= ?
          )
        """,
        (cutoff,),
    ).fetchone()[0]
    uncategorized = 0
    if month is not None:
        uncategorized = conn.execute(
            f"""
            SELECT COUNT(*) FROM transactions t JOIN accounts a ON a.id = t.account_id
            WHERE a.type IN {_BANK_TYPES_SQL} AND t.date >= ? AND t.date < ?
              AND COALESCE(t.category, '') IN ('', 'Uncategorized')
            """,
            _month_range(month),
        ).fetchone()[0]
    items = [
        ("accounts_without_balance", without_balance, None),
        ("stale_balances", stale, cutoff),
        ("uncategorized_transactions", uncategorized, month),
    ]
    return [{"kind": k, "count": n, "month": m} for k, n, m in items if n > 0]


@router.get("/api/home")
def home_overview(
    month: Optional[str] = Query(
        None, pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$", description="Report month, YYYY-MM"
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    """The Home tab: net worth and its change, the report month's income,
    spending, and budget progress against the month before, the retirement
    plan's chance of success, and what needs updating.

    The report month defaults to the latest month before the current one with
    a transaction on a checking, savings, or credit account, so a month still
    in progress never sets it."""
    today = date.today()
    current = f"{today.year:04d}-{today.month:02d}"
    last_full_month = _shift_month(current, -1)
    if month is None:
        month = _default_report_month(conn)

    cash_flow = budget = None
    if month is not None:
        income, spending = _month_cash_flow(conn, month)
        previous_month = _shift_month(month, -1)
        previous = None
        if _has_bank_transactions(conn, previous_month):
            previous_income, previous_spending = _month_cash_flow(conn, previous_month)
            previous = {
                "month": previous_month,
                "income": round(previous_income, 2),
                "spending": round(sum(previous_spending.values()), 2),
            }
        cash_flow = {
            "income": round(income, 2),
            "spending": round(sum(spending.values()), 2),
            "previous": previous,
        }
        budget = _home_budget(conn, month, spending)

    net_worth = _home_net_worth(conn)
    plan = _saved_retirement(conn, comparisons=False)
    retirement = None
    if plan is not None:
        retirement = {
            "success_pct": plan.monte_carlo.success_pct if plan.monte_carlo else None,
            "runs": plan.monte_carlo.runs if plan.monte_carlo else None,
            "plan_end_year": plan.summary.plan_end_year,
        }
    return {
        "month": month,
        "net_worth": net_worth,
        "cash_flow": cash_flow,
        "budget": budget,
        "retirement": retirement,
        "attention": _home_attention(
            conn, last_full_month, net_worth and net_worth["as_of_month"], month
        ),
    }


# ---------------------------------------------------------------------------
# Cash flow (Spending tab)
# ---------------------------------------------------------------------------

_MONTH_PATTERN = r"^[0-9]{4}-(0[1-9]|1[0-2])$"


def _cents(value: float) -> float:
    """`value` rounded to cents, never -0.0."""
    return round(value, 2) + 0.0


def _flow_figures(income: float, spending: float) -> dict:
    """Income and spending rounded to cents, and the net and savings rate that
    follow from the rounded values."""
    income, spending = _cents(income), _cents(spending)
    net = _cents(income - spending)
    return {
        "income": income,
        "spending": spending,
        "net": net,
        "savings_rate": round(100 * net / income, 1) + 0.0 if income > 0 else None,
    }


def _category_list(flow: _MonthFlow, kind: str) -> list[dict]:
    """Each category counted toward `kind` in the month, largest first."""
    sums, counts = flow.by_category[kind], flow.counts[kind]
    rows = [{"category": c, "amount": _cents(sums[c]), "count": counts[c]} for c in sums]
    rows.sort(key=lambda row: (-row["amount"], row["category"]))
    return rows


@router.get("/api/cashflow")
def cash_flow(
    month: Optional[str] = Query(
        None, pattern=_MONTH_PATTERN, description="Last month of the window, YYYY-MM"
    ),
    conn: sqlite3.Connection = Depends(get_db),
):
    """Income, spending, net, and savings rate for each of the 12 months
    ending with `month`, by Home's rules, with their totals and the chosen
    month's income and spending by category. `month` defaults to Home's
    report month."""
    if month is None:
        month = _default_report_month(conn)
    if month is None:
        return {"month": None, "months": [], "totals": None, "categories": None}
    flows = _cash_flow_by_month(conn, month, 12)
    months = [
        {
            "month": m,
            **_flow_figures(flow.income, sum(flow.spending.values())),
            "has_transactions": flow.has_transactions,
        }
        for m, flow in list(flows.items())[:12]
    ]
    totals = _flow_figures(sum(e["income"] for e in months), sum(e["spending"] for e in months))
    return {
        "month": month,
        "months": months,
        "totals": totals,
        "categories": {kind: _category_list(flows[month], kind) for kind in (INCOME, SPENDING)},
    }


@router.get("/api/cashflow/transactions")
def cash_flow_transactions(
    month: str = Query(..., pattern=_MONTH_PATTERN, description="YYYY-MM"),
    kind: Literal["income", "spending"] = Query(...),
    category: str = Query(..., min_length=1),
    conn: sqlite3.Connection = Depends(get_db),
):
    """The transactions behind one category's figure in GET /api/cashflow,
    newest first, each with the amount it counts. `Uncategorized` includes
    transactions saved without a category."""
    start, end = _month_range(month)
    matches = [
        (r, counted)
        for r, counted in counted_transactions(conn, start, end)
        if counted is not None and counted.kind == kind and counted.category == category
    ]
    # Added in id order, as GET /api/cashflow adds them, so the totals match.
    total = _cents(sum(counted.amount for _, counted in matches))
    matches.sort(key=lambda match: (match[0]["date"], match[0]["id"]), reverse=True)
    return {
        "month": month,
        "kind": kind,
        "category": category,
        "total": total,
        "transactions": [
            {
                "id": r["id"],
                "date": r["date"],
                "description": r["description"],
                "account_name": r["account_name"],
                "amount": r["amount"],
                "category": r["category"],
                "counted": counted.amount + 0.0,
            }
            for r, counted in matches
        ],
    }
