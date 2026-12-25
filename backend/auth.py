"""Password hashing and session management for the Hinds Finance Dashboard.

Uses stdlib-only PBKDF2-HMAC-SHA256 (no extra dependency) with a random salt
per user, 260,000 iterations (OWASP 2023 baseline for PBKDF2-SHA256).
"""

import hashlib
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

PBKDF2_ITERATIONS = 260_000
SESSION_TTL_HOURS = 24 * 14  # 2 weeks — absolute outer bound on any session
IDLE_TIMEOUT_MINUTES = 5  # sliding inactivity window — real financial data lives here


def _utcnow() -> datetime:
    """Naive UTC timestamp matching SQLite datetime('now') and existing DB rows."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def hash_password(password: str, salt: Optional[str] = None) -> tuple[str, str]:
    """Return (password_hash_hex, salt_hex). Generates a new salt if none given."""
    salt_bytes = bytes.fromhex(salt) if salt else os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, PBKDF2_ITERATIONS)
    return digest.hex(), salt_bytes.hex()


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    candidate_hash, _ = hash_password(password, salt)
    return (
        secrets.compare_digest(candidate_hash, password_hash)
        if hasattr(secrets, "compare_digest")
        else candidate_hash == password_hash
    )


def authenticate(conn: sqlite3.Connection, username: str, password: str) -> bool:
    """Check username/password against the users table."""
    row = conn.execute(
        "SELECT password_hash, salt FROM users WHERE username = ?", (username,)
    ).fetchone()
    if row is None:
        return False
    return verify_password(password, row["password_hash"], row["salt"])


def create_session(conn: sqlite3.Connection, username: str) -> str:
    """Create a new session token for an authenticated user. Returns the token."""
    token = secrets.token_urlsafe(32)
    now = _utcnow()
    expires_at = (now + timedelta(hours=SESSION_TTL_HOURS)).isoformat()
    conn.execute(
        "INSERT INTO sessions (token, username, created_at, expires_at, last_active_at) "
        "VALUES (?, ?, datetime('now'), ?, ?)",
        (token, username, expires_at, now.isoformat()),
    )
    return token


def get_session_user(conn: sqlite3.Connection, token: Optional[str]) -> Optional[str]:
    """Return the username for a valid session token, else None.

    A session is valid only if BOTH hold:
      (a) now <= expires_at           — absolute bound (SESSION_TTL_HOURS), and
      (b) now - last_active_at <= IDLE_TIMEOUT_MINUTES — sliding idle window.
    Either failure deletes the session and returns None (caller 401s), so an
    idle-expired session behaves identically to an absolutely-expired one.
    On success, last_active_at is bumped to now, resetting the idle clock.
    """
    if not token:
        return None
    row = conn.execute(
        "SELECT username, expires_at, last_active_at FROM sessions WHERE token = ?",
        (token,),
    ).fetchone()
    if row is None:
        return None
    now = _utcnow()
    expired_absolute = datetime.fromisoformat(row["expires_at"]) < now
    expired_idle = now - datetime.fromisoformat(row["last_active_at"]) > timedelta(
        minutes=IDLE_TIMEOUT_MINUTES
    )
    if expired_absolute or expired_idle:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        return None
    conn.execute(
        "UPDATE sessions SET last_active_at = ? WHERE token = ?",
        (now.isoformat(), token),
    )
    return row["username"]


def delete_session(conn: sqlite3.Connection, token: Optional[str]) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
