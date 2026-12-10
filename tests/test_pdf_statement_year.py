"""Tests for PDF statement period extraction and per-line year assignment.

Covers the bug where import_pdf used datetime.now().year for every file: a
statement from a prior year got all its year-less dates stamped with the
current year, and Dec->Jan statements put December lines in the wrong year.
"""

from datetime import datetime

from backend.main import (
    _extract_pdf_statement_period,
    _parse_pdf_statement_line,
    _year_for_line_month,
)

# ---------------------------------------------------------------------------
# _extract_pdf_statement_period
# ---------------------------------------------------------------------------


def test_extract_period_mmm_d_yyyy_to_format():
    text = "Metro Statement\nJanuary 1, 2024 to January 31, 2024\nAccount ...3333"
    assert _extract_pdf_statement_period(text) == (1, 2024, 1, 2024)


def test_extract_period_abbreviated_months_through():
    text = "Statement Period: Dec 5, 2024 through Jan 4, 2025"
    assert _extract_pdf_statement_period(text) == (12, 2024, 1, 2025)


def test_extract_period_numeric_dash_format():
    text = "Account summary 12/05/2024 - 01/04/2025 page 1 of 4"
    assert _extract_pdf_statement_period(text) == (12, 2024, 1, 2025)


def test_extract_period_numeric_to_format():
    text = "Activity 03/01/2023 to 03/31/2023"
    assert _extract_pdf_statement_period(text) == (3, 2023, 3, 2023)


def test_extract_period_none_when_absent():
    assert _extract_pdf_statement_period("No dates here, just prose.") is None


# ---------------------------------------------------------------------------
# _year_for_line_month (Dec->Jan rollover logic)
# ---------------------------------------------------------------------------


def test_year_single_year_statement():
    period = (3, 2023, 3, 2023)
    assert _year_for_line_month(3, period, default_year=2026) == 2023


def test_year_dec_jan_rollover():
    period = (12, 2024, 1, 2025)
    # A December line belongs to the EARLIER year...
    assert _year_for_line_month(12, period, default_year=2026) == 2024
    # ...and a January line to the later one.
    assert _year_for_line_month(1, period, default_year=2026) == 2025


def test_year_falls_back_to_default_without_period():
    assert _year_for_line_month(6, None, default_year=2022) == 2022


# ---------------------------------------------------------------------------
# _parse_pdf_statement_line with a statement period
# ---------------------------------------------------------------------------


def test_parse_line_uses_statement_year_not_current_year():
    parsed = _parse_pdf_statement_line(
        "03/02 AMAZON.COM (129.99)",
        default_year=datetime.now().year,
        statement_period=(3, 2023, 3, 2023),
    )
    assert parsed is not None
    assert parsed["date"] == "03/02/2023"
    assert parsed["amount"] == "-129.99"


def test_parse_line_dec_jan_statement_assigns_per_line_years():
    period = (12, 2024, 1, 2025)
    dec_line = _parse_pdf_statement_line(
        "12/01 HOLIDAY MARKET -$45.00", default_year=2026, statement_period=period
    )
    jan_line = _parse_pdf_statement_line(
        "01/03 NEW YEAR CAFE -$12.00", default_year=2026, statement_period=period
    )
    assert dec_line["date"] == "12/01/2024"
    assert jan_line["date"] == "01/03/2025"


def test_parse_line_month_name_dec_jan():
    period = (12, 2024, 1, 2025)
    dec_line = _parse_pdf_statement_line(
        "Dec 1 HOLIDAY MARKET -$45.00", default_year=2026, statement_period=period
    )
    jan_line = _parse_pdf_statement_line(
        "Jan 3 NEW YEAR CAFE -$12.00", default_year=2026, statement_period=period
    )
    assert dec_line["date"] == "Dec 1, 2024"
    assert jan_line["date"] == "Jan 3, 2025"


def test_parse_line_no_period_falls_back_to_default_year():
    parsed = _parse_pdf_statement_line(
        "01/15 STARBUCKS #1234 -$5.75", default_year=2022, statement_period=None
    )
    assert parsed["date"] == "01/15/2022"


def test_parse_line_explicit_year_in_line_wins():
    # Lines that carry their own year must be untouched by the period logic.
    parsed = _parse_pdf_statement_line(
        "01/15/2021 STARBUCKS #1234 -$5.75",
        default_year=2026,
        statement_period=(12, 2024, 1, 2025),
    )
    assert parsed["date"] == "01/15/2021"
