"""Measure a design against a dataset's raw rows, in a few set-based statements.

The raw rows are staged once (app.db.staging) into a temporary table. One aggregate query then
counts every column condition with its first failing rows, and one more handles the ID. The rules
in app.rules.checks turn the result into checks.
"""
from __future__ import annotations

from uuid import UUID

import psycopg
from psycopg import sql

from app.db import casts
from app.db.casts import Params
from app.db.staging import column, staged_rows
from app.rules.checks import SAMPLE_LIMIT, ColumnFacts, Count, RowRef, TableFacts
from app.rules.design import NUMERIC_TYPES, Design
from app.rules.values import DATE_FORMATS

STAGE = sql.Identifier("facts_rows")


def gather_facts(conn: psycopg.Connection, tenant: str, dataset: str, design: Design,
                 record_failures_for: UUID | None = None) -> TableFacts:
    """Facts for every check. Runs inside the caller's transaction (the staging table lives until commit).

    If record_failures_for is given, every value that fails to convert is stored against that
    suggestion (rule 1: record every failed value, whether or not the column passes).
    """
    with conn.cursor() as cur:
        params = Params(tenant=tenant, dataset=dataset)
        cur.execute(sql.SQL("DROP TABLE IF EXISTS pg_temp.{}").format(STAGE))
        cur.execute(sql.SQL("CREATE TEMP TABLE {} ON COMMIT DROP AS {}").format(STAGE, staged_rows(params, design)),
                    params.values)
        totals = _column_totals(cur, design) | _id_totals(cur, design)
        refs = _row_refs(cur, {o for value in totals.values() if isinstance(value, tuple) for o in value[1]})
        if record_failures_for is not None:
            _record_cast_failures(cur, design, record_failures_for)

    def counted(name: str) -> Count:
        """Count() for a condition the column's type does not have."""
        n, ords = totals.get(name, (0, []))
        return Count(n, tuple(refs[o] for o in ords))

    columns = {
        c.source_name: ColumnFacts(
            present=totals[f"has{i}"],
            non_empty=totals[f"non_empty{i}"],
            empty=counted(f"empty{i}"),
            cast_failed=counted(f"bad{i}"),
            leading_zero=counted(f"lz{i}"),
            date_valid=totals.get(f"date_valid{i}", 0),
            date_ambiguous=counted(f"amb{i}"),
        )
        for i, c in enumerate(design)
    }
    return TableFacts(rows=totals["rows"], columns=columns, id_empty=counted("id_empty"),
                      id_complete=totals.get("id_complete", 0), id_repeated=counted("id_repeated"))


def cannot_convert(i: int) -> sql.Composable:
    """Column i has a value that does not convert to its type."""
    return sql.SQL("({} IS NOT NULL AND {} IS NULL)").format(column("v", i), column("t", i))


def _column_totals(cur: psycopg.Cursor, design: Design) -> dict:
    """Per column: present, non_empty, date_valid as numbers; the rest as (count, first ords)."""
    select: list[sql.Composable] = [sql.SQL("count(*) AS rows")]
    numbers, counted = ["rows"], []

    def number(name: str, expr: sql.Composable) -> None:
        select.append(sql.SQL("{} AS {}").format(expr, sql.Identifier(name)))
        numbers.append(name)

    def count(name: str, condition: sql.Composable) -> None:
        select.append(sql.SQL("count(*) FILTER (WHERE {}) AS {}").format(condition, sql.Identifier(name)))
        select.append(sql.SQL("{} AS {}").format(_first_ords(condition), sql.Identifier(f"{name}_ords")))
        counted.append(name)

    for i, c in enumerate(design):
        v, t = column("v", i), column("t", i)
        number(f"has{i}", sql.SQL("coalesce(bool_or({}), false)").format(column("has", i)))
        number(f"non_empty{i}", sql.SQL("count({})").format(v))
        count(f"empty{i}", sql.SQL("{} IS NULL").format(v))
        if c.type != "text":
            count(f"bad{i}", cannot_convert(i))
        if c.type in NUMERIC_TYPES:
            count(f"lz{i}", casts.has_leading_zero(v))
        if c.type == "date":
            number(f"date_valid{i}", sql.SQL("count({})").format(t))
            if DATE_FORMATS[c.format].may_be_ambiguous:
                count(f"amb{i}", sql.SQL("{} IS NOT NULL AND {}").format(t, casts.is_also_a_date_swapped(v, c)))

    cur.execute(sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(select), STAGE))
    row = dict(zip([d.name for d in cur.description], cur.fetchone(), strict=True))
    return {name: row[name] for name in numbers} | {name: (row[name], row[f"{name}_ords"] or []) for name in counted}


def _id_totals(cur: psycopg.Cursor, design: Design) -> dict:
    """Rows with an empty ID value, and rows whose (trimmed) ID repeats an earlier row's."""
    ids = [column("v", i) for i, c in enumerate(design) if c.part_of_id]
    if not ids:
        return {}
    any_empty = sql.SQL(" OR ").join(sql.SQL("{} IS NULL").format(v) for v in ids)
    # Repeats only need equality, and byte comparison ("C") decides equality far faster than the
    # database's locale collation.
    keys = sql.SQL(", ").join(sql.SQL('{} COLLATE "C"').format(v) for v in ids)
    cur.execute(sql.SQL("""
        SELECT count(*) FILTER (WHERE id_empty), {empty_ords},
               count(*) FILTER (WHERE NOT id_empty),
               count(*) FILTER (WHERE repeat_no > 1), {repeat_ords}
        FROM (
            SELECT ord, ({any_empty}) AS id_empty,
                   CASE WHEN NOT ({any_empty})
                        THEN row_number() OVER (PARTITION BY ({any_empty}), {keys} ORDER BY ord) END AS repeat_no
            FROM {stage}
        ) keyed
    """).format(empty_ords=_first_ords(sql.SQL("id_empty")), repeat_ords=_first_ords(sql.SQL("repeat_no > 1")),
                any_empty=any_empty, keys=keys, stage=STAGE))
    empty_n, empty_ords, complete, repeated_n, repeated_ords = cur.fetchone()
    return {"id_empty": (empty_n, empty_ords or []), "id_complete": complete,
            "id_repeated": (repeated_n, repeated_ords or [])}


def _first_ords(condition: sql.Composable) -> sql.Composable:
    """The source positions of the first rows meeting the condition."""
    return sql.SQL("(array_agg(ord ORDER BY ord) FILTER (WHERE {}))[1:{}]").format(
        condition, sql.Literal(SAMPLE_LIMIT))


def _row_refs(cur: psycopg.Cursor, ords: set[int]) -> dict[int, RowRef]:
    if not ords:
        return {}
    cur.execute(sql.SQL("SELECT ord, source_file, source_row FROM {} WHERE ord = ANY(%s)").format(STAGE),
                [sorted(ords)])
    return {ord_: RowRef(source_file, source_row) for ord_, source_file, source_row in cur}


def _record_cast_failures(cur: psycopg.Cursor, design: Design, suggestion_id: UUID) -> None:
    cur.execute("DELETE FROM registry.check_failures WHERE suggestion_id = %s", [suggestion_id])
    for i, c in enumerate(design):
        if c.type == "text":
            continue
        cur.execute(sql.SQL("""
            INSERT INTO registry.check_failures (suggestion_id, column_name, source_file, source_row, value)
            SELECT %(suggestion)s, %(column)s, source_file, source_row, {raw}
            FROM {stage} WHERE {cannot_convert}
        """).format(raw=column("raw", i), stage=STAGE, cannot_convert=cannot_convert(i)),
            {"suggestion": suggestion_id, "column": c.source_name})
