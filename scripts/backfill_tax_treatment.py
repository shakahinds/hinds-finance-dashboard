"""One-time backfill of accounts.tax_treatment for existing accounts.

Per DESIGN_retirement_and_tax_treatment.md section 1:
  - Acme 401(k) and both Summit IRAs (Traditional + Rollover)
    -> 'pretax' (a rollover from a prior 401k is still pre-tax money).
  - real_estate / credit / loan accounts -> 'n/a' (not withdrawable
    retirement assets).
  - checking / savings / investment accounts -> 'taxable'.

Idempotent: only fills NULL tax_treatment values; never overwrites a value
someone has set by hand. Run from the repo root:

    .venv/bin/python scripts/backfill_tax_treatment.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.database import get_db, init_db

# Fallback for retirement accounts not matched by name below. This family's
# current retirement accounts are all traditional/pre-tax; a future Roth
# account should be created with tax_treatment='roth' explicitly.
TYPE_DEFAULTS = {
    "real_estate": "n/a",
    "credit": "n/a",
    "loan": "n/a",
    "checking": "taxable",
    "savings": "taxable",
    "investment": "taxable",
    "retirement": "pretax",
}


def backfill() -> None:
    init_db()  # ensure the tax_treatment column/migration exists
    with get_db() as conn:
        rows = conn.execute(
            "SELECT id, name, type, tax_treatment FROM accounts ORDER BY id"
        ).fetchall()
        changed = 0
        for row in rows:
            if row["tax_treatment"] is not None:
                print(f"  skip (already set): {row['name']} -> {row['tax_treatment']}")
                continue
            treatment = TYPE_DEFAULTS.get(row["type"])
            if treatment is None:
                print(f"  skip (unknown type {row['type']!r}): {row['name']}")
                continue
            conn.execute(
                "UPDATE accounts SET tax_treatment = ? WHERE id = ?",
                (treatment, row["id"]),
            )
            changed += 1
            print(f"  set: {row['name']} ({row['type']}) -> {treatment}")
        print(f"Backfilled tax_treatment on {changed} account(s).")


if __name__ == "__main__":
    backfill()
