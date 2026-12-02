"""Password hashing and session management for the Hinds Finance Dashboard.

Uses stdlib-only PBKDF2-HMAC-SHA256 (no extra dependency) with a random salt
per user, 260,000 iterations (OWASP 2023 baseline for PBKDF2-SHA256).
"""

import hashlib
import os
import secrets
import sqlite3
from datetime import datetime, timedelta
from typing import Optional

PBKDF2_ITERATIONS = 260_000
SESSION_TTL_HOURS = 24 * 14  # 2 weeks — this is a local family tool, not a bank


def hash_password(password: str, salt: Optional[str] = None) -> tuple[str, str]:
    """Return (password_hash_hex, salt_hex). Generates a new salt if none given."""
    salt_bytes = bytes.fromhex(salt) if salt else os.urandom(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt_bytes, PBKDF2_ITERATIONS
    )
    return digest.hex(), salt_bytes.hex()


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    candidate_hash, _ = hash_password(password, salt)
    return secrets.compare_digest(candidate_hash, password_hash) if hasattr(
        secrets, "compare_digest"
    ) else candidate_hash == password_hash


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
    expires_at = (datetime.utcnow() + timedelta(hours=SESSION_TTL_HOURS)).isoformat()
    conn.execute(
        "INSERT INTO sessions (token, username, created_at, expires_at) "
        "VALUES (?, ?, datetime('now'), ?)",
        (token, username, expires_at),
    )
    return token


def get_session_user(conn: sqlite3.Connection, token: Optional[str]) -> Optional[str]:
    """Return the username for a valid, non-expired session token, else None."""
    if not token:
        return None
    row = conn.execute(
        "SELECT username, expires_at FROM sessions WHERE token = ?", (token,)
    ).fetchone()
    if row is None:
        return None
    if datetime.fromisoformat(row["expires_at"]) < datetime.utcnow():
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        return None
    return row["username"]


def delete_session(conn: sqlite3.Connection, token: Optional[str]) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
