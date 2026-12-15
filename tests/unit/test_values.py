"""The value grammars. PostgreSQL uses these same patterns; here they are checked with Python's re."""
import re

import pytest

from app.rules.values import (
    DATE_FORMATS,
    DECIMAL_PATTERN,
    INTEGER_PATTERN,
    LEADING_ZERO_PATTERN,
    WHITESPACE,
)


def test_whitespace_is_what_str_strip_removes():
    assert set(WHITESPACE) == {chr(c) for c in range(0x110000) if chr(c).isspace()}


@pytest.mark.parametrize("value", ["0", "78", "-12", "+5", "0078", "000123", "99999999999999999999999"])
def test_integer_accepts(value):
    assert re.search(INTEGER_PATTERN, value)


@pytest.mark.parametrize("value", ["", "AB", "78.5", "1,000", "1e3", "- 1", "12-", "+", "٣"])
def test_integer_refuses(value):
    assert not re.search(INTEGER_PATTERN, value)


@pytest.mark.parametrize("value", ["78.5", ".5", "100", "-0.25", "+3.0", "0078"])
def test_decimal_accepts(value):
    assert re.search(DECIMAL_PATTERN, value)


@pytest.mark.parametrize("value", ["", "AB", "78.", ".", "1,5", "1e3", "1.2.3", "--1"])
def test_decimal_refuses(value):
    assert not re.search(DECIMAL_PATTERN, value)


@pytest.mark.parametrize("value", ["000123", "07.5", "-01", "00"])
def test_leading_zero_found(value):
    assert re.search(LEADING_ZERO_PATTERN, value)


@pytest.mark.parametrize("value", ["0", "0.5", "123", "10", "-0", ".05"])
def test_leading_zero_not_found(value):
    assert not re.search(LEADING_ZERO_PATTERN, value)


@pytest.mark.parametrize(("fmt", "value"), [
    ("DD/MM/YYYY", "15/06/2026"), ("MM/DD/YYYY", "06/15/2026"), ("DD-MM-YYYY", "15-06-2026"),
    ("MM-DD-YYYY", "06-15-2026"), ("YYYY-MM-DD", "2026-06-15"), ("DD-Mon-YYYY", "05-Jul-2026"),
])
def test_date_formats_match_their_shape(fmt, value):
    assert re.search(DATE_FORMATS[fmt].pattern, value)


@pytest.mark.parametrize(("fmt", "value"), [
    ("DD/MM/YYYY", "5/6/2026"),     # day and month must have two digits
    ("DD/MM/YYYY", "15-06-2026"),   # wrong separator
    ("DD/MM/YYYY", "2026-06-15"),   # another format altogether
    ("DD/MM/YYYY", "15/06/26"),     # two-digit year
    ("DD-Mon-YYYY", "05-JUL-2026"),  # month names are written exactly as Jan..Dec
    ("DD-Mon-YYYY", "05-07-2026"),
])
def test_date_formats_refuse_other_shapes(fmt, value):
    assert not re.search(DATE_FORMATS[fmt].pattern, value)


@pytest.mark.parametrize(("fmt", "value", "day", "month", "year"), [
    ("DD/MM/YYYY", "15/06/2026", "15", "06", "2026"),
    ("MM/DD/YYYY", "06/15/2026", "15", "06", "2026"),
    ("DD-MM-YYYY", "15-06-2026", "15", "06", "2026"),
    ("MM-DD-YYYY", "06-15-2026", "15", "06", "2026"),
    ("YYYY-MM-DD", "2026-06-15", "15", "06", "2026"),
    ("DD-Mon-YYYY", "05-Jul-2026", "05", "Jul", "2026"),
])
def test_each_part_of_a_date_sits_at_a_fixed_position(fmt, value, day, month, year):
    def part(name):
        start, length = DATE_FORMATS[fmt].position(name)
        return value[start - 1:start - 1 + length]
    assert (part("day"), part("month"), part("year")) == (day, month, year)


def test_only_numeric_day_month_formats_can_be_ambiguous():
    assert {f for f, d in DATE_FORMATS.items() if d.may_be_ambiguous} == {
        "DD/MM/YYYY", "MM/DD/YYYY", "DD-MM-YYYY", "MM-DD-YYYY"}
