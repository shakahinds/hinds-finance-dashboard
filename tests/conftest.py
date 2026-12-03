"""Shared pytest fixtures: isolated temp database per test + authenticated client.

backend.database resolves DB_PATH at import time, so tests monkeypatch both
DB_DIR and DB_PATH before init_db() runs. Each test gets a fresh database file
in tmp_path, so tests never touch data/finance.db.
"""

import os
import sqlite3

import pytest
from fastapi.testclient import TestClient

import backend.database as database


@pytest.fixture()
def test_db(tmp_path, monkeypatch):
    """Point backend.database at a fresh temp SQLite file and initialize schema."""
    db_dir = tmp_path / "data"
    db_path = db_dir / "finance.db"
    monkeypatch.setattr(database, "DB_DIR", str(db_dir))
    monkeypatch.setattr(database, "DB_PATH", str(db_path))
    # Seed a known test user so login works.
    monkeypatch.setenv("FINANCE_PIN_SHAKA", "test-pin-1234")
    database.init_db()
    return str(db_path)


@pytest.fixture()
def client(test_db):
    """Authenticated TestClient against the FastAPI app using the temp DB."""
    from backend.main import app

    with TestClient(app) as c:
        resp = c.post(
            "/api/auth/login",
            json={"username": "shaka", "password": "test-pin-1234"},
        )
        assert resp.status_code == 200, resp.text
        yield c


@pytest.fixture()
def db_conn(test_db):
    """Direct sqlite3 connection to the temp database (for seeding/assertions)."""
    conn = sqlite3.connect(test_db)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    yield conn
    conn.close()
