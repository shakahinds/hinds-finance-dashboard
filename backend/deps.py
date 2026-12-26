"""Shared FastAPI dependencies and SQLite row helpers."""

import sqlite3

import backend.database as database


def get_db():
    """FastAPI dependency: yields a sqlite3 connection, commits on success, always closes."""
    conn = database.get_connection()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def row_to_dict(row: sqlite3.Row) -> dict:
    return dict(row) if row is not None else {}
