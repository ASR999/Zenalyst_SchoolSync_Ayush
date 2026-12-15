"""Read a dataset's raw rows through a design: the first step of both checks and builds.

staged_rows() gives a SELECT with one row per raw row, in source order:
    ord          position in source order (source_file, then source_row, bytewise)
    raw_id, source_file, source_row
    raw{i}       column i's value exactly as received (NULL if the row lacks it)
    has{i}       the row has column i's key
    v{i}         the cleaned value: trimmed, NULL when empty or one of the empty values
    t{i}         v{i} converted to the column's type; NULL if empty or it does not convert
Columns are numbered by their position in the design; no client name becomes SQL text.
"""
from __future__ import annotations

from psycopg import sql

from app.db import casts
from app.db.casts import Params
from app.rules.design import Design


def staged_rows(params: Params, design: Design) -> sql.Composable:
    """Expects params to hold `tenant` and `dataset`.

    Built in layers (received, cleaned, typed), each fenced with OFFSET 0 so PostgreSQL computes
    every expression once per row rather than copying it into each place the next layer uses it.
    """
    received, cleaned, typed = [], [], []
    for i, column in enumerate(design):
        raw, has, v, t = (sql.Identifier(f"{name}{i}") for name in ("raw", "has", "v", "t"))
        received.append(sql.SQL("{} AS {}").format(casts.raw_value(params, "r", column), raw))
        received.append(sql.SQL("{} AS {}").format(casts.has_key(params, "r", column), has))
        cleaned.append(sql.SQL("{} AS {}").format(
            casts.without_empty_values(params, casts.trimmed(params, raw), column), v))
        typed.append(sql.SQL("{} AS {}").format(casts.typed(v, column), t))

    return sql.SQL("""
        SELECT *, {typed} FROM (
            SELECT *, {cleaned} FROM (
                SELECT row_number() OVER (ORDER BY r.source_file COLLATE "C", r.source_row, r.id) AS ord,
                       r.id AS raw_id, r.source_file, r.source_row, {received}
                FROM raw_records r
                WHERE r.tenant_id = %(tenant)s AND r.dataset = %(dataset)s
                OFFSET 0
            ) received OFFSET 0
        ) cleaned OFFSET 0
    """).format(typed=_join(typed), cleaned=_join(cleaned), received=_join(received))


def column(name: str, i: int) -> sql.Identifier:
    """The staged column `name` (raw, has, v or t) of design column i."""
    return sql.Identifier(f"{name}{i}")


def _join(items: list[sql.Composable]) -> sql.Composable:
    return sql.SQL(", ").join(items)
