"""Tests for auto_categorize rule matching semantics the seed script relies on."""

import sqlite3

from backend.database import get_connection
from backend.main import auto_categorize


def _conn(test_db):
    conn = sqlite3.connect(test_db)
    conn.row_factory = sqlite3.Row
    return conn


def _add_rule(conn, keyword, category_name):
    cat = conn.execute(
        "SELECT id FROM categories WHERE name = ?", (category_name,)
    ).fetchone()
    assert cat is not None, f"category {category_name} missing"
    conn.execute(
        "INSERT INTO category_rules (keyword, category_id) VALUES (?, ?)",
        (keyword, cat["id"]),
    )


def test_auto_categorize_case_insensitive_substring(test_db):
    conn = _conn(test_db)
    try:
        _add_rule(conn, "starbucks", "Dining")
        conn.commit()
        assert auto_categorize(conn, "STARBUCKS COFFEE (4380) WEST KOWLOON") == "Dining"
        assert auto_categorize(conn, "Starbucks Store 22258 New York NY") == "Dining"
    finally:
        conn.close()


def test_auto_categorize_first_rule_wins(test_db):
    """Earlier-inserted (more specific) rules beat later generic ones —
    the ordering contract the seed script depends on (e.g. Audible before Amazon)."""
    conn = _conn(test_db)
    try:
        _add_rule(conn, "audible", "Subscriptions")
        _add_rule(conn, "amzn.com", "Shopping")
        conn.commit()
        assert (
            auto_categorize(conn, "Audible*Q33TP3UK3 Amzn.com/bill NJ")
            == "Subscriptions"
        )
        assert (
            auto_categorize(conn, "AMAZON MKTPL*VS2J28R93 Amzn.com/bill WA")
            == "Shopping"
        )
    finally:
        conn.close()


def test_auto_categorize_no_match_returns_none(test_db):
    conn = _conn(test_db)
    try:
        assert auto_categorize(conn, "SOME NEVER SEEN MERCHANT") is None
    finally:
        conn.close()
