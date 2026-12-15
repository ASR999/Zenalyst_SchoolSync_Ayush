"""The conversion rules as PostgreSQL runs them: the same SQL the checks and builds use."""
import datetime as dt
from decimal import Decimal

import pytest
from psycopg import sql

from app.db import casts
from app.db.casts import Params
from app.rules.design import make_design
from app.rules.values import WHITESPACE


def column(typ, fmt=None, empty_values=()):
    extra = {"format": fmt} if fmt else {}
    (c,) = make_design([{"source_name": "x", "meaning": "other", "type": typ, "can_be_empty": True,
                         "part_of_id": False, "empty_values": list(empty_values), **extra}])
    return c


def convert(conn, value, typ, fmt=None, empty_values=()):
    """Run the full pipeline on one value: trim, empty values, then convert."""
    c = column(typ, fmt, empty_values)
    params = Params()
    cleaned = casts.without_empty_values(params, casts.trimmed(params, params.add(value)), c)
    query = sql.SQL("SELECT {} FROM (SELECT {} AS v OFFSET 0) s").format(casts.typed(sql.Identifier("v"), c), cleaned)
    return conn.execute(query, params.values).fetchone()[0]


@pytest.mark.parametrize(("value", "expected"), [
    ("78", 78), ("0078", 78), ("-12", -12), ("+5", 5), (" 42 ", 42),
    ("99999999999999999999999", 99999999999999999999999),
    ("AB", None), ("78.5", None), ("1,000", None), ("1e3", None), ("", None), ("   ", None),
])
def test_integer(conn, value, expected):
    assert convert(conn, value, "integer") == expected


@pytest.mark.parametrize(("value", "expected"), [
    ("78.5", Decimal("78.5")), (".5", Decimal("0.5")), ("100", Decimal("100")), ("-0.25", Decimal("-0.25")),
    ("78.", None), (".", None), ("1e3", None), ("NaN", None), ("Infinity", None),
])
def test_decimal(conn, value, expected):
    assert convert(conn, value, "decimal") == expected


@pytest.mark.parametrize(("value", "expected"), [
    ("Y", True), ("yes", True), ("TRUE", True), ("t", True), ("1", True),
    ("N", False), ("No", False), ("false", False), ("F", False), ("0", False),
    ("P", None), ("2", None), ("", None),
])
def test_boolean(conn, value, expected):
    assert convert(conn, value, "boolean") is expected


@pytest.mark.parametrize(("fmt", "value", "expected"), [
    ("DD/MM/YYYY", "15/06/2026", dt.date(2026, 6, 15)),
    ("MM/DD/YYYY", "06/15/2026", dt.date(2026, 6, 15)),
    ("DD-MM-YYYY", "15-06-2026", dt.date(2026, 6, 15)),
    ("MM-DD-YYYY", "06-15-2026", dt.date(2026, 6, 15)),
    ("YYYY-MM-DD", "2026-06-15", dt.date(2026, 6, 15)),
    ("DD-Mon-YYYY", "05-Jul-2026", dt.date(2026, 7, 5)),
    ("DD/MM/YYYY", "29/02/2024", dt.date(2024, 2, 29)),   # leap year
    ("DD/MM/YYYY", "29/02/2026", None),                   # not a real date
    ("DD/MM/YYYY", "31/04/2026", None),
    ("DD/MM/YYYY", "00/01/2026", None),
    ("DD/MM/YYYY", "15/13/2026", None),
    ("DD/MM/YYYY", "01/01/0000", None),
    ("DD/MM/YYYY", "2026-06-15", None),                   # another format
    ("DD/MM/YYYY", "5/6/2026", None),                     # not two digits
    ("MM/DD/YYYY", "15/06/2026", None),                   # no month 15
    ("DD-Mon-YYYY", "05-JUL-2026", None),
    ("DD-Mon-YYYY", "05-Jux-2026", None),
])
def test_date(conn, fmt, value, expected):
    assert convert(conn, value, "date", fmt) == expected


def test_dates_ignore_the_session_datestyle(conn):
    conn.execute("SET DateStyle = 'SQL, DMY'")
    assert convert(conn, "06/15/2026", "date", "MM/DD/YYYY") == dt.date(2026, 6, 15)
    conn.execute("SET DateStyle = 'ISO, MDY'")
    assert convert(conn, "15/06/2026", "date", "DD/MM/YYYY") == dt.date(2026, 6, 15)


@pytest.mark.parametrize(("value", "expected"), [
    ("05/06/2026", True),   # 5 June or 6 May
    ("06/06/2026", True),   # reads the same both ways, but still could be either
    ("13/06/2026", False),  # no month 13
])
def test_a_date_that_also_reads_swapped(conn, value, expected):
    c = column("date", "DD/MM/YYYY")
    query = sql.SQL("SELECT {}").format(casts.is_also_a_date_swapped(sql.Placeholder("v"), c))
    assert conn.execute(query, {"v": value}).fetchone()[0] is expected


def test_text_is_trimmed_of_all_whitespace(conn):
    assert convert(conn, WHITESPACE + "Maths" + WHITESPACE, "text") == "Maths"


def test_inner_whitespace_is_kept(conn):
    assert convert(conn, "  Unit  Test 1 ", "text") == "Unit  Test 1"


@pytest.mark.parametrize(("value", "expected"), [("AB", None), (" AB ", None), ("78", 78)])
def test_empty_values_count_as_empty(conn, value, expected):
    assert convert(conn, value, "integer", empty_values=["AB"]) == expected


def test_empty_values_are_case_sensitive(conn):
    assert convert(conn, "ab", "text", empty_values=["AB"]) == "ab"


def test_hostile_values_are_only_values(conn):
    value = "1'); DROP TABLE raw_records; --"
    assert convert(conn, value, "text") == value
    assert conn.execute("SELECT to_regclass('raw_records')").fetchone()[0] is not None
