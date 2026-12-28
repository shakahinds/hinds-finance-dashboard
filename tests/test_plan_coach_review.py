"""Reviewer edge-case and backup/restore tests for Plan Coach (Spec 022)."""

import sqlite3
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

TEST_PIN = "test-pin-1234"


def _snapshot_without_plan_coach_table(src_path: Path, dst_path: Path) -> bytes:
    with (
        closing(sqlite3.connect(str(src_path))) as src,
        closing(sqlite3.connect(str(dst_path))) as dst,
    ):
        src.backup(dst)
    with closing(sqlite3.connect(str(dst_path))) as dst:
        dst.execute("DROP TABLE IF EXISTS plan_coach_rule_states")
        dst.commit()
        dst.execute("PRAGMA journal_mode = DELETE")
    return dst_path.read_bytes()


def test_plan_coach_backup_restore_round_trip_and_legacy_db(
    client: TestClient, test_db: Path, tmp_path: Path
) -> None:
    """Old backups missing plan_coach_rule_states restore cleanly, and new backups preserve states."""
    # Trigger a high-APR debt alert to dismiss/snooze
    debt_id = client.post("/api/accounts", json={"name": "Card A", "type": "credit"}).json()["id"]
    client.post("/api/networth", json={"month": "2026-11", "account_id": debt_id, "balance": 5000})
    client.put(
        f"/api/networth/trackers/debts/{debt_id}",
        json={"apr_pct": 19.5, "monthly_payment": 200},
    )
    rule_key = f"high_apr_debt:{debt_id}"

    # 1. Legacy backup without plan_coach_rule_states restores without error
    legacy_bytes = _snapshot_without_plan_coach_table(Path(test_db), tmp_path / "legacy.db")
    r_legacy = client.post(
        "/api/restore",
        files={"file": ("legacy.db", legacy_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r_legacy.status_code == 200
    coach_after_legacy = client.get("/api/plan-coach?as_of=2026-12-28").json()
    assert any(item["rule_key"] == rule_key for item in coach_after_legacy["active"])

    # 2. Persist dismissed state, download backup, clear state, restore backup -> state returns
    r_put = client.put(
        f"/api/plan-coach/rules/{rule_key}",
        json={"action": "snooze", "as_of": "2026-12-28"},
    )
    assert r_put.status_code == 200
    backup_resp = client.get("/api/backup")
    assert backup_resp.status_code == 200

    assert client.delete(f"/api/plan-coach/rules/{rule_key}").status_code == 200
    assert any(
        item["rule_key"] == rule_key
        for item in client.get("/api/plan-coach?as_of=2026-12-28").json()["active"]
    )

    r_restore = client.post(
        "/api/restore",
        files={"file": ("backup.db", backup_resp.content, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r_restore.status_code == 200
    restored = client.get("/api/plan-coach?as_of=2026-12-28").json()
    assert all(item["rule_key"] != rule_key for item in restored["active"])
    snoozed_match = [item for item in restored["dismissed"] if item["rule_key"] == rule_key]
    assert len(snoozed_match) == 1
    assert snoozed_match[0]["state"] == "snoozed"
    assert snoozed_match[0]["snoozed_until"] == "2027-03-28"


def test_plan_coach_rule_edge_cases(client: TestClient, test_db: Path) -> None:
    """Exercise shares*price holdings fallback, source breakdowns, retired household, and RMD window."""
    # All-retired household with manual current_balance (no linked retirement/investment accounts)
    # and < 2 years to RMD (birth_year 1953 -> RMD age 75 -> age 74 in 2027 -> window 1 yr < 2)
    r_ret = client.post(
        "/api/retirement",
        json={
            "current_balance": 250000.0,
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "retirement_spending_monthly": 5000.0,
            "roth_conversion_strategy": "none",
            "people": [
                {
                    "name": "Pat",
                    "birth_year": 1953,
                    "retirement_age": 65,
                    "life_expectancy": 90,
                    "contrib_pretax_monthly": 0.0,
                    "contrib_roth_monthly": 0.0,
                    "contrib_taxable_monthly": 0.0,
                    "ss_claim_age": 67,
                    "ss_monthly_benefit": 2500.0,
                    "pre_medicare_health_monthly": 0.0,
                }
            ],
        },
    )
    assert r_ret.status_code == 200

    res = client.get("/api/plan-coach?as_of=2027-06-01").json()
    passing_by_key = {item["rule_key"]: item for item in res["passing"]}
    assert passing_by_key["retirement_contrib_room"]["has_data"] is True
    assert passing_by_key["roth_conversion_window"]["has_data"] is True
    assert passing_by_key["roth_conversion_window"]["metrics"]["window_years"] == 0

    # Add an investment account with holdings where value is NULL (uses shares * price)
    # and a retirement account with contribution_sources breakdown (no holdings)
    brok_id = client.post(
        "/api/accounts",
        json={"name": "Taxable", "type": "investment", "tax_treatment": "taxable"},
    ).json()["id"]
    ret_id = client.post(
        "/api/accounts",
        json={"name": "Work 401k", "type": "retirement", "owner": "Pat"},
    ).json()["id"]
    with closing(sqlite3.connect(str(test_db))) as conn:
        conn.execute(
            """
            INSERT INTO holdings (account_id, symbol, description, shares, price, value, as_of_date)
            VALUES (?, 'NVDA', 'NVIDIA Corp', 100.0, 200.0, NULL, '2026-12-01'),
                   (?, 'VTI', 'Vanguard Total Stock ETF', 100.0, 300.0, 30000.0, '2026-12-01'),
                   (?, 'BAD', 'Zero val', 10.0, 0.0, 0.0, '2026-12-01'),
                   (?, 'MISS', 'Missing val', NULL, NULL, NULL, '2026-12-01')
            """,
            (brok_id, brok_id, brok_id, brok_id),
        )
        conn.execute(
            """
            INSERT INTO retirement_contribution_sources
                (account_id, source_name, balance, tax_bucket, month)
            VALUES (?, 'Pre-tax', 150000.0, 'pretax', '2026-12')
            """,
            (ret_id,),
        )
        conn.commit()

    # Portfolio = $20k (NVDA via shares*price) + $30k (VTI) + $150k (401k sources) = $200k
    # NVDA is $20k / $200k = 10.0% <= 15% -> should NOT trigger single-stock concentration!
    res2 = client.get("/api/plan-coach?as_of=2027-06-01").json()
    active_keys = {item["rule_key"] for item in res2["active"]}
    assert "single_stock_concentration:nvda" not in active_keys
    assert any(
        item["rule_key"] == "single_stock_concentration" and item["has_data"] is True
        for item in res2["passing"]
    )
    # Also test unconfigured APR debt does not trigger and reports has_data=False
    loan_id = client.post("/api/accounts", json={"name": "Auto Loan", "type": "loan"}).json()["id"]
    client.post(
        "/api/networth", json={"month": "2026-12", "account_id": loan_id, "balance": -12000}
    )
    res3 = client.get("/api/plan-coach?as_of=2027-06-01").json()
    passing3 = {item["rule_key"]: item for item in res3["passing"]}
    assert passing3["high_apr_debt"]["has_data"] is False
