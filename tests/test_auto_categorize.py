"""Tests for auto_categorize rule matching semantics the seed script relies on."""

import sqlite3

from backend.main import auto_categorize, suggest_merchant_keyword


def _conn(test_db):
    conn = sqlite3.connect(test_db)
    conn.row_factory = sqlite3.Row
    return conn


def _add_rule(conn, keyword, category_name):
    cat = conn.execute("SELECT id FROM categories WHERE name = ?", (category_name,)).fetchone()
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


def test_auto_categorize_longest_keyword_wins(test_db):
    """Longer (more specific) rules beat shorter generic ones regardless of
    insertion order, and equal-length rules break ties by lowest id."""
    conn = _conn(test_db)
    try:
        _add_rule(conn, "amazon", "Shopping")
        _add_rule(conn, "amazon prime", "Subscriptions")
        _add_rule(conn, "coffee", "Dining")
        _add_rule(conn, "bakery", "Groceries")
        conn.commit()
        assert auto_categorize(conn, "AMAZON PRIME VIDEO 03/14") == "Subscriptions"
        assert auto_categorize(conn, "AMAZON MKTPL*VS2J28R93 Amzn.com/bill WA") == "Shopping"
        assert auto_categorize(conn, "COFFEE BAKERY") == "Dining"
    finally:
        conn.close()


def test_auto_categorize_no_match_returns_none(test_db):
    conn = _conn(test_db)
    try:
        assert auto_categorize(conn, "SOME NEVER SEEN MERCHANT") is None
    finally:
        conn.close()


def test_suggest_merchant_keyword_blank_and_fallback():
    assert suggest_merchant_keyword("") == ""
    assert suggest_merchant_keyword("   ") == ""
    assert suggest_merchant_keyword("#12345 03/14") == "#12345 03/14"
    assert suggest_merchant_keyword("POS DEBIT SQ *BLUE BOTTLE COFFEE 2026-03-10") == (
        "BLUE BOTTLE COFFEE"
    )
