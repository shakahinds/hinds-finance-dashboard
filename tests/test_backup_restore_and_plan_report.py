"""Unit and integration tests for backup, restore, and printable plan report."""

import sqlite3
from contextlib import closing
from pathlib import Path

import backend.database as database
import backend.main as main_mod

TEST_PIN = "test-pin-1234"
SQLITE_HEADER = b"SQLite format 3\x00"


def _snapshot_db(src_path: Path, dst_path: Path) -> bytes:
    with (
        closing(sqlite3.connect(str(src_path))) as src,
        closing(sqlite3.connect(str(dst_path))) as dst,
    ):
        src.backup(dst)
    with closing(sqlite3.connect(str(dst_path))) as dst:
        dst.execute("PRAGMA journal_mode = DELETE")
    return dst_path.read_bytes()


def test_restore_rejects_oversized_upload_with_413(client, test_db, monkeypatch):
    monkeypatch.setattr(main_mod, "MAX_RESTORE_BYTES", 1024)
    db_path = Path(test_db)
    db_dir = db_path.parent
    backups_dir = db_dir / "backups"

    acct_resp = client.post("/api/accounts", json={"name": "Keep Me", "type": "checking"})
    assert acct_resp.status_code == 200

    oversized = SQLITE_HEADER + (b"x" * 2048)
    resp = client.post(
        "/api/restore",
        files={"file": ("huge.db", oversized, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert resp.status_code == 413
    assert "100 MB" in resp.json()["detail"]
    assert not backups_dir.exists() or list(backups_dir.iterdir()) == []

    allowed = {
        db_path.name,
        f"{db_path.name}-wal",
        f"{db_path.name}-shm",
        f"{db_path.name}-journal",
    }
    assert {p.name for p in db_dir.iterdir()} <= allowed
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Keep Me"]


def test_restore_names_missing_tables_and_columns(client, test_db, tmp_path):
    db_path = Path(test_db)

    missing_tables_db = tmp_path / "missing_tables.db"
    with closing(sqlite3.connect(str(missing_tables_db))) as conn:
        conn.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY, name TEXT, type TEXT)")
        conn.commit()
    r_tables = client.post(
        "/api/restore",
        files={"file": ("bad.db", missing_tables_db.read_bytes(), "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r_tables.status_code == 400
    detail = r_tables.json()["detail"]
    assert "categories" in detail
    assert "transactions" in detail
    assert "users" in detail

    missing_cols_db = tmp_path / "missing_cols.db"
    _snapshot_db(db_path, missing_cols_db)
    with closing(sqlite3.connect(str(missing_cols_db))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DROP TABLE accounts")
        conn.execute("CREATE TABLE accounts (id INTEGER PRIMARY KEY)")
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")
    r_cols = client.post(
        "/api/restore",
        files={"file": ("bad_cols.db", missing_cols_db.read_bytes(), "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r_cols.status_code == 400
    col_detail = r_cols.json()["detail"]
    assert "accounts" in col_detail
    assert "name" in col_detail
    assert "type" in col_detail


def test_restore_handles_sqlite_integrity_failure_and_cleans_sidecars(client, test_db, tmp_path):
    db_path = Path(test_db)
    valid_bytes = _snapshot_db(db_path, tmp_path / "valid.db")

    # Truncated/unreadable SQLite bytes with a valid header trigger integrity check failure.
    bad_sqlite = SQLITE_HEADER + (b"\x00" * 512)
    r_bad = client.post(
        "/api/restore",
        files={"file": ("bad.db", bad_sqlite, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r_bad.status_code == 400
    assert "integrity" in r_bad.json()["detail"].lower()

    # Stale WAL/SHM sidecar files next to the active DB are cleaned up on swap.
    wal_path = Path(f"{db_path}-wal")
    shm_path = Path(f"{db_path}-shm")
    wal_path.write_bytes(b"stale-wal")
    shm_path.write_bytes(b"stale-shm")

    r_ok = client.post(
        "/api/restore",
        files={"file": ("valid.db", valid_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r_ok.status_code == 200, r_ok.text
    assert not wal_path.exists()
    assert not shm_path.exists()


def test_plan_report_without_spending_goal_uses_manual_balance_and_null_mc(client):
    ret_resp = client.post(
        "/api/retirement",
        json={
            "current_balance": 250000.0,
            "annual_return_pct": 6.0,
            "inflation_pct": 2.5,
            "retirement_spending_monthly": None,
            "people": [
                {
                    "name": "Alex",
                    "birth_year": 1985,
                    "retirement_age": 62,
                    "contrib_pretax_monthly": 1000.0,
                }
            ],
        },
    )
    assert ret_resp.status_code == 200, ret_resp.text

    report_resp = client.get("/api/report/plan")
    assert report_resp.status_code == 200, report_resp.text
    ret = report_resp.json()["retirement"]
    assert ret is not None
    assert ret["balances"]["balance_derived"] is False
    assert ret["balances"]["current_balance"] == 250000.0
    assert ret["summary"]["drawdown_configured"] is False
    assert ret["summary"]["monte_carlo_success_pct"] is None
    assert ret["summary"]["monte_carlo_runs"] is None
    assert ret["assumptions"]["retirement_spending_monthly"] is None


def test_init_db_seed_users_flag(tmp_path, monkeypatch):
    db_dir = tmp_path / "seed_flag_data"
    db_path = db_dir / "finance.db"
    monkeypatch.setattr(database, "DB_DIR", str(db_dir))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setenv("FINANCE_PIN_SHAKA", "temp-pin-9999")

    database.init_db(seed_users=False)
    with closing(sqlite3.connect(str(db_path))) as conn:
        count_without_seed = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    assert count_without_seed == 0

    database.init_db(seed_users=True)
    with closing(sqlite3.connect(str(db_path))) as conn:
        usernames = [row[0] for row in conn.execute("SELECT username FROM users").fetchall()]
    assert usernames == ["shaka"]


def test_frontend_includes_backup_report_ui_and_print_css(client):
    html = client.get("/").text
    for marker in (
        'data-tab="backup"',
        'id="tab-backup"',
        'id="plan-report-card"',
        'id="plan-report-view"',
        'id="backup-card"',
        'id="restore-card"',
        'id="restore-form"',
        "@media print",
        "Print Plan Report",
        "Download Backup (.db)",
        "Restore Database",
    ):
        assert marker in html, f"Missing marker in frontend/index.html: {marker}"
