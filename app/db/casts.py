"""The value rules (app.rules.values) as SQL expressions, shared by checks and builds.

Rules for writing SQL in this package:
- Anything that came from a client (column names, empty values, tenant, dataset) is a bound
  parameter, added through Params. It never becomes SQL text.
- Identifiers are our own: positional column aliases (v0, v1...), clean-table names made from
  build ids, and clean-table columns named from the fixed list of meanings. All are quoted.
- Our own constants (regex patterns, type names) are inlined as quoted literals.
"""
from __future__ import annotations

from typing import Any

from psycopg import sql

from app.rules.design import Column
from app.rules.values import (
    BOOLEAN_FALSE,
    BOOLEAN_TRUE,
    DATE_FORMATS,
    DECIMAL_PATTERN,
    INTEGER_PATTERN,
    LEADING_ZERO_PATTERN,
    MONTH_ABBREVIATIONS,
    WHITESPACE,
    DateFormat,
)

# The column type in a clean table. integer allows any number of digits (the contract sets no
# limit), so it is stored as numeric with no fractional part rather than overflowing a bigint.
SQL_TYPES = {"text": "text", "integer": "numeric", "decimal": "numeric", "date": "date", "boolean": "boolean"}


class Params:
    """The bound parameters of one statement."""

    def __init__(self, **values: Any):
        self.values: dict[str, Any] = dict(values)

    def add(self, value: Any) -> sql.Placeholder:
        name = f"p{len(self.values)}"
        self.values[name] = value
        return sql.Placeholder(name)


def raw_value(params: Params, row: str, column: Column) -> sql.Composable:
    """The value exactly as received, or NULL if the row does not have the column."""
    return sql.SQL("{}.row_data ->> {}").format(sql.Identifier(row), params.add(column.source_name))


def has_key(params: Params, row: str, column: Column) -> sql.Composable:
    return sql.SQL("{}.row_data ? {}").format(sql.Identifier(row), params.add(column.source_name))


def trimmed(params: Params, raw: sql.Composable) -> sql.Composable:
    """Trimmed of surrounding whitespace; NULL if nothing is left."""
    return sql.SQL("NULLIF(btrim({}, {}), '')").format(raw, params.add(WHITESPACE))


def without_empty_values(params: Params, value: sql.Composable, column: Column) -> sql.Composable:
    """NULL when the (trimmed) value is one of the column's values that mean empty, such as "AB"."""
    if not column.empty_values:
        return value
    return sql.SQL("CASE WHEN {v} = ANY({empties}) THEN NULL ELSE {v} END").format(
        v=value, empties=params.add(list(column.empty_values)))


def typed(value: sql.Composable, column: Column) -> sql.Composable:
    """The value converted to the column's type, or NULL if it is empty or does not convert."""
    if column.type == "text":
        return value
    if column.type == "integer":
        return _when_matches(value, INTEGER_PATTERN, sql.SQL("{}::numeric").format(value))
    if column.type == "decimal":
        return _when_matches(value, DECIMAL_PATTERN, sql.SQL("{}::numeric").format(value))
    if column.type == "boolean":
        return sql.SQL(
            "CASE WHEN lower({v}) = ANY({yes}) THEN true WHEN lower({v}) = ANY({no}) THEN false END"
        ).format(v=value, yes=sql.Literal(list(BOOLEAN_TRUE)), no=sql.Literal(list(BOOLEAN_FALSE)))
    if column.type == "date":
        fmt = DATE_FORMATS[column.format]
        iso = _iso_date(value, fmt)
        return sql.SQL("CASE WHEN {v} ~ {shape} AND pg_input_is_valid({iso}, 'date') THEN ({iso})::date END").format(
            v=value, shape=sql.Literal(fmt.pattern), iso=iso)
    raise ValueError(f"unknown type {column.type!r}")


def is_also_a_date_swapped(value: sql.Composable, column: Column) -> sql.Composable:
    """True when the value is also a real date with day and month swapped (e.g. 05/06/2026)."""
    iso = _iso_date(value, DATE_FORMATS[column.format], swap_day_and_month=True)
    return sql.SQL("pg_input_is_valid({}, 'date')").format(iso)


def has_leading_zero(value: sql.Composable) -> sql.Composable:
    return sql.SQL("{} ~ {}").format(value, sql.Literal(LEADING_ZERO_PATTERN))


def sql_type(column: Column) -> sql.Composable:
    return sql.SQL(SQL_TYPES[column.type])


def _when_matches(value: sql.Composable, pattern: str, then: sql.Composable) -> sql.Composable:
    return sql.SQL("CASE WHEN {} ~ {} THEN {} END").format(value, sql.Literal(pattern), then)


def _iso_date(value: sql.Composable, fmt: DateFormat, swap_day_and_month: bool = False) -> sql.Composable:
    """Rearrange a value of this format into YYYY-MM-DD text, which PostgreSQL reads the same way
    whatever its DateStyle. pg_input_is_valid then says whether it is a real calendar date."""
    def part(name: str) -> sql.Composable:
        start, length = fmt.position(name)
        return sql.SQL("substr({}, {}, {})").format(value, sql.Literal(start), sql.Literal(length))

    day, month = part("day"), part("month")
    if fmt.month_by_name:
        month = sql.SQL("lpad(array_position({}, {})::text, 2, '0')").format(
            sql.Literal(list(MONTH_ABBREVIATIONS)), month)
    if swap_day_and_month:
        day, month = month, day
    return sql.SQL("{} || '-' || {} || '-' || {}").format(part("year"), month, day)
