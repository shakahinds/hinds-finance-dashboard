"""Unit and integration tests for backup, restore, and printable plan report."""

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.responses import Response
from starlette.datastructures import UploadFile as StarletteUploadFile
from starlette.requests import Request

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


def _allowed_db_files(db_path: Path) -> set[str]:
    return {
        db_path.name,
        f"{db_path.name}-wal",
        f"{db_path.name}-shm",
        f"{db_path.name}-journal",
    }


def _rebuild_table_without_columns(conn: sqlite3.Connection, table: str, drop_cols: set[str]):
    cols = conn.execute(f'PRAGMA table_info("{table}")').fetchall()
    kept_cols = [col for col in cols if col[1] not in drop_cols]
    col_defs = []
    for _cid, name, col_type, notnull, dflt_value, pk in kept_cols:
        parts = [f'"{name}"', col_type or "TEXT"]
        if pk:
            parts.append("PRIMARY KEY")
        if notnull:
            parts.append("NOT NULL")
        if dflt_value is not None:
            parts.append(f"DEFAULT {dflt_value}")
        col_defs.append(" ".join(parts))
    conn.execute(f'DROP TABLE "{table}"')
    conn.execute(f'CREATE TABLE "{table}" ({", ".join(col_defs)})')


def test_restore_rejects_zero_or_blank_users_even_with_env_pins(
    client, test_db, tmp_path, monkeypatch
):
    monkeypatch.setenv("FINANCE_PIN_SHAKA", "env-pin-should-not-seed")
    db_path = Path(test_db)
    db_dir = db_path.parent
    backups_dir = db_dir / "backups"

    assert (
        client.post("/api/accounts", json={"name": "Keep Me", "type": "checking"}).status_code
        == 200
    )

    zero_users_db = tmp_path / "zero_users.db"
    _snapshot_db(db_path, zero_users_db)
    with closing(sqlite3.connect(str(zero_users_db))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM users")
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")

    blank_user_db = tmp_path / "blank_user.db"
    _snapshot_db(db_path, blank_user_db)
    with closing(sqlite3.connect(str(blank_user_db))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM users")
        conn.execute(
            "INSERT INTO users (username, display_name, password_hash, salt, created_at) "
            "VALUES ('   ', 'Blank', 'h', 's', datetime('now'))"
        )
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")

    for bad_path in (zero_users_db, blank_user_db):
        resp = client.post(
            "/api/restore",
            files={"file": (bad_path.name, bad_path.read_bytes(), "application/x-sqlite3")},
            data={"pin": TEST_PIN},
        )
        assert resp.status_code == 400
        assert "no user accounts" in resp.json()["detail"].lower()
        assert not backups_dir.exists() or list(backups_dir.iterdir()) == []
        assert {p.name for p in db_dir.iterdir()} <= _allowed_db_files(db_path)
        assert [a["name"] for a in client.get("/api/accounts").json()] == ["Keep Me"]


def test_restore_does_not_seed_env_users_during_migration(client, test_db, tmp_path, monkeypatch):
    monkeypatch.setenv("FINANCE_PIN_SHAKA", "env-pin-should-not-seed")
    db_path = Path(test_db)

    candy_old_db = tmp_path / "candy_old.db"
    _snapshot_db(db_path, candy_old_db)
    with closing(sqlite3.connect(str(candy_old_db))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("DROP TABLE IF EXISTS equity_grants")
        conn.execute("DELETE FROM sessions")
        conn.execute("DELETE FROM users WHERE username != 'shaka'")
        conn.execute("UPDATE users SET username = 'candy', display_name = 'Candy'")
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")

    resp = client.post(
        "/api/restore",
        files={"file": ("candy_old.db", candy_old_db.read_bytes(), "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["session_preserved"] is False

    with closing(sqlite3.connect(str(db_path))) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        usernames = [row[0] for row in conn.execute("SELECT username FROM users").fetchall()]
    assert "equity_grants" in tables
    assert usernames == ["candy"]


def test_restore_validates_every_required_table_and_column_in_schema(client, test_db, tmp_path):
    db_path = Path(test_db)

    for table in main_mod._REQUIRED_RESTORE_SCHEMA:
        bad_db = tmp_path / f"drop_{table}.db"
        _snapshot_db(db_path, bad_db)
        with closing(sqlite3.connect(str(bad_db))) as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute(f'DROP TABLE "{table}"')
            conn.commit()
            conn.execute("PRAGMA journal_mode = DELETE")
        resp = client.post(
            "/api/restore",
            files={"file": (bad_db.name, bad_db.read_bytes(), "application/x-sqlite3")},
            data={"pin": TEST_PIN},
        )
        assert resp.status_code == 400
        assert table in resp.json()["detail"]

    multi_col_db = tmp_path / "missing_multi_cols.db"
    _snapshot_db(db_path, multi_col_db)
    with closing(sqlite3.connect(str(multi_col_db))) as conn:
        conn.execute("PRAGMA foreign_keys = OFF")
        _rebuild_table_without_columns(conn, "accounts", {"type"})
        _rebuild_table_without_columns(conn, "users", {"salt"})
        conn.commit()
        conn.execute("PRAGMA journal_mode = DELETE")
    multi_resp = client.post(
        "/api/restore",
        files={"file": ("multi.db", multi_col_db.read_bytes(), "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert multi_resp.status_code == 400
    multi_detail = multi_resp.json()["detail"]
    assert "accounts" in multi_detail
    assert "type" in multi_detail
    assert "users" in multi_detail
    assert "salt" in multi_detail

    for table, required_cols in main_mod._REQUIRED_RESTORE_SCHEMA.items():
        dropped_col = required_cols[-1]
        bad_col_db = tmp_path / f"drop_{table}_{dropped_col}.db"
        _snapshot_db(db_path, bad_col_db)
        with closing(sqlite3.connect(str(bad_col_db))) as conn:
            conn.execute("PRAGMA foreign_keys = OFF")
            _rebuild_table_without_columns(conn, table, {dropped_col})
            conn.commit()
            conn.execute("PRAGMA journal_mode = DELETE")
        col_resp = client.post(
            "/api/restore",
            files={"file": (bad_col_db.name, bad_col_db.read_bytes(), "application/x-sqlite3")},
            data={"pin": TEST_PIN},
        )
        assert col_resp.status_code == 400
        col_detail = col_resp.json()["detail"]
        assert table in col_detail
        assert dropped_col in col_detail


def test_restore_cleans_up_temp_and_upload_on_all_error_paths(
    client, test_db, tmp_path, monkeypatch
):
    db_path = Path(test_db)
    db_dir = db_path.parent
    backups_dir = db_dir / "backups"
    assert (
        client.post("/api/accounts", json={"name": "Still Here", "type": "checking"}).status_code
        == 200
    )
    valid_bytes = _snapshot_db(db_path, tmp_path / "valid.db")

    close_calls = 0
    orig_close = StarletteUploadFile.close

    async def tracking_close(self):
        nonlocal close_calls
        close_calls += 1
        return await orig_close(self)

    monkeypatch.setattr(StarletteUploadFile, "close", tracking_close)

    # 422: file provided without pin
    r_422 = client.post(
        "/api/restore",
        files={"file": ("backup.db", valid_bytes, "application/x-sqlite3")},
    )
    assert r_422.status_code == 422
    assert close_calls == 1

    # 403: wrong PIN
    r_403 = client.post(
        "/api/restore",
        files={"file": ("backup.db", valid_bytes, "application/x-sqlite3")},
        data={"pin": "wrong-pin"},
    )
    assert r_403.status_code == 403
    assert close_calls == 2

    # 413: oversized upload
    monkeypatch.setattr(main_mod, "MAX_RESTORE_BYTES", 64)
    r_413 = client.post(
        "/api/restore",
        files={"file": ("huge.db", SQLITE_HEADER + (b"x" * 128), "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r_413.status_code == 413
    assert close_calls == 3

    assert not backups_dir.exists() or list(backups_dir.iterdir()) == []
    assert {p.name for p in db_dir.iterdir()} <= _allowed_db_files(db_path)

    # Simulated failure mid-swap after staged_path creation and validation
    monkeypatch.setattr(main_mod, "MAX_RESTORE_BYTES", 100 * 1024 * 1024)

    def boom(_src_path: Path, _dst_path: Path) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(main_mod, "_snapshot_db_to_file", boom)

    with pytest.raises(RuntimeError, match="boom"):
        client.post(
            "/api/restore",
            files={"file": ("valid.db", valid_bytes, "application/x-sqlite3")},
            data={"pin": TEST_PIN},
        )
    assert close_calls == 4
    assert not any(p.name.startswith(".restore-") for p in db_dir.iterdir())
    assert {p.name for p in db_dir.iterdir()} <= (_allowed_db_files(db_path) | {"backups"})
    if backups_dir.exists():
        assert list(backups_dir.iterdir()) == []
    assert [a["name"] for a in client.get("/api/accounts").json()] == ["Still Here"]


def test_restore_rejects_malformed_multipart_with_422(client, test_db):
    db_path = Path(test_db)
    db_dir = db_path.parent
    backups_dir = db_dir / "backups"

    resp = client.post(
        "/api/restore",
        content=b"--not-valid-multipart",
        headers={"Content-Type": "multipart/form-data"},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"] == "Malformed multipart form data"
    assert not backups_dir.exists() or list(backups_dir.iterdir()) == []
    assert {p.name for p in db_dir.iterdir()} <= _allowed_db_files(db_path)


def test_backup_restore_and_plan_report_require_authentication(client, test_db, tmp_path):
    db_path = Path(test_db)
    db_dir = db_path.parent
    backups_dir = db_dir / "backups"

    for path in ("/api/backup", "/api/restore", "/api/report/plan"):
        assert path not in main_mod._AUTH_EXEMPT_PATHS

    assert (
        client.post(
            "/api/accounts", json={"name": "Protected Checking", "type": "checking"}
        ).status_code
        == 200
    )
    valid_bytes = _snapshot_db(db_path, tmp_path / "valid.db")

    client.cookies.clear()

    r_backup = client.get("/api/backup")
    assert r_backup.status_code == 401
    assert r_backup.json()["detail"] == "Not authenticated"

    r_restore = client.post(
        "/api/restore",
        files={"file": ("backup.db", valid_bytes, "application/x-sqlite3")},
        data={"pin": TEST_PIN},
    )
    assert r_restore.status_code == 401
    assert r_restore.json()["detail"] == "Not authenticated"

    r_report = client.get("/api/report/plan")
    assert r_report.status_code == 401
    assert r_report.json()["detail"] == "Not authenticated"

    assert not backups_dir.exists() or list(backups_dir.iterdir()) == []
    assert {p.name for p in db_dir.iterdir()} <= _allowed_db_files(db_path)


def test_restore_database_defensive_401_without_request_state_username():
    sentinel = object()
    for state_username in (sentinel, None, "", "   "):
        req = Request({"type": "http", "method": "POST", "path": "/api/restore", "headers": []})
        if state_username is not sentinel:
            req.state.username = state_username
        with pytest.raises(HTTPException) as exc_info:
            asyncio.run(main_mod.restore_database(req, Response()))
        assert exc_info.value.status_code == 401
        assert exc_info.value.detail == "Authentication required"
