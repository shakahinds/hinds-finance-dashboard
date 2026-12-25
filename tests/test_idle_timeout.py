"""Idle-timeout (inactivity auto-logout) tests for session validation.

The sessions table has two clocks:
  - expires_at: absolute outer bound (SESSION_TTL_HOURS = 14 days) — unchanged.
  - last_active_at: sliding idle clock (IDLE_TIMEOUT_MINUTES = 5) — new.

A session is valid only if BOTH now <= expires_at AND
now - last_active_at <= 5 minutes. Tests manipulate the timestamps directly
in the test DB to simulate time passing (no real sleeping).
"""

import sqlite3
from datetime import datetime, timedelta, timezone

import backend.database as database
from backend.auth import IDLE_TIMEOUT_MINUTES, SESSION_TTL_HOURS


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _get_session_row(db_path: str, token: str = None) -> sqlite3.Row:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        if token:
            return conn.execute("SELECT * FROM sessions WHERE token = ?", (token,)).fetchone()
        return conn.execute("SELECT * FROM sessions").fetchone()
    finally:
        conn.close()


def _set_last_active(db_path: str, delta: timedelta) -> None:
    """Rewind every session's last_active_at by `delta` (simulates idle time)."""
    past = (_utcnow() - delta).isoformat()
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("UPDATE sessions SET last_active_at = ?", (past,))
        conn.commit()
    finally:
        conn.close()


def test_constants():
    assert IDLE_TIMEOUT_MINUTES == 5
    assert SESSION_TTL_HOURS == 24 * 14  # absolute outer bound unchanged


def test_sessions_table_has_last_active_at(client, test_db):
    row = _get_session_row(test_db)
    assert row is not None
    assert "last_active_at" in row.keys()
    assert row["last_active_at"] is not None


def test_migration_defaults_last_active_at_to_created_at(tmp_path, monkeypatch):
    """Existing sessions rows (pre-migration) get last_active_at = created_at."""
    db_dir = tmp_path / "data"
    db_path = db_dir / "finance.db"
    monkeypatch.setattr(database, "DB_DIR", str(db_dir))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    monkeypatch.setenv("FINANCE_PIN_SHAKA", "test-pin-1234")

    # Build an old-schema database: sessions without last_active_at.
    db_dir.mkdir(parents=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE sessions (
            token TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            FOREIGN KEY (username) REFERENCES users (username) ON DELETE CASCADE
        );
        INSERT INTO users (username, display_name, password_hash, salt, created_at)
            VALUES ('old', 'Old', 'x', 'y', '2025-01-01 00:00:00');
        INSERT INTO sessions (token, username, created_at, expires_at)
            VALUES ('old-token', 'old', '2025-01-01 00:00:00', '2025-01-15T00:00:00');
        """
    )
    conn.commit()
    conn.close()

    database.init_db()

    row = _get_session_row(str(db_path), "old-token")
    assert row["last_active_at"] == row["created_at"]


def test_idle_session_rejected_within_absolute_ttl(client, test_db):
    """Idle > 5 min is rejected even though well inside the 14-day TTL."""
    _set_last_active(test_db, timedelta(minutes=6))
    resp = client.get("/api/accounts")
    assert resp.status_code == 401


def test_recent_activity_just_under_five_minutes_still_valid(client, test_db):
    _set_last_active(test_db, timedelta(minutes=4, seconds=30))
    resp = client.get("/api/accounts")
    assert resp.status_code == 200


def test_authenticated_request_bumps_last_active_at(client, test_db):
    _set_last_active(test_db, timedelta(minutes=3))
    before = _get_session_row(test_db)["last_active_at"]

    resp = client.get("/api/accounts")
    assert resp.status_code == 200

    after = _get_session_row(test_db)["last_active_at"]
    assert after != before
    assert datetime.fromisoformat(after) > datetime.fromisoformat(before)
    # Bumped to (roughly) now — resets the idle clock.
    assert _utcnow() - datetime.fromisoformat(after) < timedelta(seconds=30)


def test_idle_clock_reset_allows_continued_use(client, test_db):
    """Activity at 4 min idle resets the clock: another 4 min later is still OK."""
    _set_last_active(test_db, timedelta(minutes=4))
    assert client.get("/api/accounts").status_code == 200  # bumps last_active_at
    _set_last_active(test_db, timedelta(minutes=4))  # 4 more idle minutes
    assert client.get("/api/accounts").status_code == 200


def test_absolute_ttl_expiry_still_enforced(client, test_db):
    """Regression guard: expired expires_at rejects even with recent activity."""
    past = (_utcnow() - timedelta(hours=1)).isoformat()
    conn = sqlite3.connect(test_db)
    try:
        conn.execute("UPDATE sessions SET expires_at = ?", (past,))
        conn.commit()
    finally:
        conn.close()

    resp = client.get("/api/accounts")
    assert resp.status_code == 401


def test_absolute_ttl_is_14_days(client, test_db):
    """Fresh session expires_at is ~14 days out — the outer bound is unchanged."""
    row = _get_session_row(test_db)
    expires = datetime.fromisoformat(row["expires_at"])
    delta = expires - _utcnow()
    assert timedelta(days=13, hours=23) < delta <= timedelta(days=14, minutes=1)


def test_login_sets_last_active_at_to_now(client, test_db):
    row = _get_session_row(test_db)
    last_active = datetime.fromisoformat(row["last_active_at"])
    assert _utcnow() - last_active < timedelta(seconds=30)


def test_expired_idle_session_is_deleted(client, test_db):
    """Idle-expired sessions are cleaned up like absolutely-expired ones."""
    _set_last_active(test_db, timedelta(minutes=10))
    assert client.get("/api/accounts").status_code == 401
    assert _get_session_row(test_db) is None
