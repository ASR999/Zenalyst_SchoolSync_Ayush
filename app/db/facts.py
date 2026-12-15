"""Measure a design against a dataset's raw rows, in a few set-based statements.

Each raw row is read once into a temporary table holding, per column, the value as received, the
cleaned value and the flags the checks need. Counts and the first failing rows then come from
aggregates over that table. The rules in app.rules.checks turn the result into checks.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import psycopg
from psycopg import sql

from app.db import casts
from app.db.casts import Params
from app.rules.checks import SAMPLE_LIMIT, ColumnFacts, Count, RowRef, TableFacts
from app.rules.design import NUMERIC_TYPES, Column, Design
from app.rules.values import DATE_FORMATS

STAGE = sql.Identifier("facts_rows")


@dataclass(frozen=True)
class _Flags:
    """Which per-row flags a column needs, given its type."""

    cast: bool
    leading_zero: bool
    date: bool
    ambiguous: bool

    @classmethod
    def of(cls, column: Column) -> _Flags:
        is_date = column.type == "date"
        return cls(
            cast=column.type != "text",
            leading_zero=column.type in NUMERIC_TYPES,
            date=is_date,
            ambiguous=is_date and DATE_FORMATS[column.format].may_be_ambiguous,
        )


def gather_facts(conn: psycopg.Connection, tenant: str, dataset: str, design: Design,
                 record_failures_for: UUID | None = None) -> TableFacts:
    """Facts for every check. Must run inside a transaction (the staging table lives until commit).

    If record_failures_for is given, every value that fails to convert is stored against that
    suggestion (rule 1: record every failed value, whether or not the column passes).
    """
    with conn.cursor() as cur:
        _stage_rows(cur, tenant, dataset, design)
        totals = _column_totals(cur, design) | _id_totals(cur, design)
        refs = _row_refs(cur, {o for value in totals.values() if isinstance(value, tuple) for o in value[1]})
        if record_failures_for is not None:
            _record_cast_failures(cur, design, record_failures_for)

    def counted(name: str) -> Count:
        """Count() for a check the column's type does not have."""
        n, ords = totals.get(name, (0, []))
        return Count(n, tuple(refs[o] for o in ords))

    columns = {
        column.source_name: ColumnFacts(
            present=totals[f"has{i}"],
            non_empty=totals[f"non_empty{i}"],
            empty=counted(f"empty{i}"),
            cast_failed=counted(f"bad{i}"),
            leading_zero=counted(f"lz{i}"),
            date_valid=totals.get(f"date_valid{i}", 0),
            date_ambiguous=counted(f"amb{i}"),
        )
        for i, column in enumerate(design)
    }
    return TableFacts(rows=totals["rows"], columns=columns, id_empty=counted("id_empty"),
                      id_complete=totals.get("id_complete", 0), id_repeated=counted("id_repeated"))


def _stage_rows(cur: psycopg.Cursor, tenant: str, dataset: str, design: Design) -> None:
    """One row per raw row, in source order (ord), with per column i:
    raw{i} as received, has{i} (the key is present), v{i} cleaned (NULL when empty) and the flags.

    Built in layers (received, cleaned, typed, flags), each fenced with OFFSET 0 so PostgreSQL
    computes every expression once per row rather than copying it into each place it is used.
    """
    params = Params(tenant=tenant, dataset=dataset)
    received, cleaned, typed = [], [], []
    flags: list[sql.Composable] = [sql.SQL("ord, source_file, source_row")]
    for i, column in enumerate(design):
        raw, has, v, t = (sql.Identifier(f"{name}{i}") for name in ("raw", "has", "v", "t"))
        received.append(sql.SQL("{} AS {}").format(casts.raw_value(params, "r", column), raw))
        received.append(sql.SQL("{} AS {}").format(casts.has_key(params, "r", column), has))
        cleaned.append(sql.SQL("{} AS {}").format(
            casts.without_empty_values(params, casts.trimmed(params, raw), column), v))
        typed.append(sql.SQL("{} AS {}").format(casts.typed(v, column), t))

        flags += [raw, has, v]
        need = _Flags.of(column)
        if need.cast:
            flags.append(sql.SQL("({} IS NOT NULL AND {} IS NULL) AS {}").format(v, t, sql.Identifier(f"bad{i}")))
        if need.leading_zero:
            flags.append(sql.SQL("coalesce({}, false) AS {}").format(
                casts.has_leading_zero(v), sql.Identifier(f"lz{i}")))
        if need.date:
            flags.append(sql.SQL("({} IS NOT NULL) AS {}").format(t, sql.Identifier(f"date_valid{i}")))
        if need.ambiguous:
            flags.append(sql.SQL("({} IS NOT NULL AND {}) AS {}").format(
                t, casts.is_also_a_date_swapped(v, column), sql.Identifier(f"amb{i}")))

    def join(items: list[sql.Composable]) -> sql.Composable:
        return sql.SQL(", ").join(items)

    query = sql.SQL("""
        CREATE TEMP TABLE {stage} ON COMMIT DROP AS
        SELECT {flags} FROM (
            SELECT *, {typed} FROM (
                SELECT *, {cleaned} FROM (
                    SELECT row_number() OVER (ORDER BY r.source_file COLLATE "C", r.source_row, r.id) AS ord,
                           r.source_file, r.source_row, {received}
                    FROM raw_records r
                    WHERE r.tenant_id = %(tenant)s AND r.dataset = %(dataset)s
                    OFFSET 0
                ) received OFFSET 0
            ) cleaned OFFSET 0
        ) typed
    """).format(stage=STAGE, flags=join(flags), typed=join(typed), cleaned=join(cleaned), received=join(received))
    cur.execute(sql.SQL("DROP TABLE IF EXISTS pg_temp.{}").format(STAGE))
    cur.execute(query, params.values)


def _sample(condition: sql.Composable) -> sql.Composable:
    """The source positions (ord) of the first failing rows."""
    return sql.SQL("(array_agg(ord ORDER BY ord) FILTER (WHERE {}))[1:{}]").format(condition, sql.Literal(SAMPLE_LIMIT))


def _counted(name: str, condition: sql.Composable) -> list[sql.Composable]:
    return [
        sql.SQL("count(*) FILTER (WHERE {}) AS {}").format(condition, sql.Identifier(name)),
        sql.SQL("{} AS {}").format(_sample(condition), sql.Identifier(f"{name}_sample")),
    ]


def _column_totals(cur: psycopg.Cursor, design: Design) -> dict:
    select: list[sql.Composable] = [sql.SQL("count(*) AS rows")]
    counted: list[str] = []
    plain: list[str] = []
    for i, column in enumerate(design):
        v = sql.Identifier(f"v{i}")
        select.append(sql.SQL("coalesce(bool_or({}), false) AS {}").format(sql.Identifier(f"has{i}"),
                                                                          sql.Identifier(f"has{i}")))
        select.append(sql.SQL("count({}) AS {}").format(v, sql.Identifier(f"non_empty{i}")))
        plain += [f"has{i}", f"non_empty{i}"]
        select += _counted(f"empty{i}", sql.SQL("{} IS NULL").format(v))
        counted.append(f"empty{i}")
        need = _Flags.of(column)
        for name, wanted in ((f"bad{i}", need.cast), (f"lz{i}", need.leading_zero), (f"amb{i}", need.ambiguous)):
            if wanted:
                select += _counted(name, sql.Identifier(name))
                counted.append(name)
        if need.date:
            select.append(sql.SQL("count(*) FILTER (WHERE {0}) AS {0}").format(sql.Identifier(f"date_valid{i}")))
            plain.append(f"date_valid{i}")

    cur.execute(sql.SQL("SELECT {} FROM {}").format(sql.SQL(", ").join(select), STAGE))
    row = dict(zip([d.name for d in cur.description], cur.fetchone(), strict=True))
    out: dict = {name: row[name] for name in ["rows", *plain]}
    out.update({name: (row[name], row[f"{name}_sample"] or []) for name in counted})
    return out


def _id_totals(cur: psycopg.Cursor, design: Design) -> dict:
    """Rows with an empty ID value, and rows whose (trimmed) ID repeats an earlier row's."""
    ids = [sql.Identifier(f"v{i}") for i, column in enumerate(design) if column.part_of_id]
    if not ids:
        return {}
    any_empty = sql.SQL(" OR ").join(sql.SQL("{} IS NULL").format(v) for v in ids)
    # Repeats only need equality, and byte comparison ("C") gives the same equality much faster
    # than the database's locale collation.
    keys = sql.SQL(", ").join(sql.SQL('{} COLLATE "C"').format(v) for v in ids)
    cur.execute(sql.SQL("""
        SELECT count(*) FILTER (WHERE id_empty), {empty_sample},
               count(*) FILTER (WHERE NOT id_empty),
               count(*) FILTER (WHERE repeat_no > 1), {repeat_sample}
        FROM (
            SELECT ord, ({any_empty}) AS id_empty,
                   CASE WHEN NOT ({any_empty})
                        THEN row_number() OVER (PARTITION BY ({any_empty}), {keys} ORDER BY ord) END AS repeat_no
            FROM {stage}
        ) keyed
    """).format(empty_sample=_sample(sql.SQL("id_empty")), repeat_sample=_sample(sql.SQL("repeat_no > 1")),
                any_empty=any_empty, keys=keys, stage=STAGE))
    empty_n, empty_sample, complete, repeated_n, repeated_sample = cur.fetchone()
    return {"id_empty": (empty_n, empty_sample or []), "id_complete": complete,
            "id_repeated": (repeated_n, repeated_sample or [])}


def _row_refs(cur: psycopg.Cursor, ords: set[int]) -> dict[int, RowRef]:
    if not ords:
        return {}
    cur.execute(sql.SQL("SELECT ord, source_file, source_row FROM {} WHERE ord = ANY(%s)").format(STAGE),
                [sorted(ords)])
    return {ord_: RowRef(source_file, source_row) for ord_, source_file, source_row in cur}


def _record_cast_failures(cur: psycopg.Cursor, design: Design, suggestion_id: UUID) -> None:
    cur.execute("DELETE FROM registry.check_failures WHERE suggestion_id = %s", [suggestion_id])
    for i, column in enumerate(design):
        if not _Flags.of(column).cast:
            continue
        cur.execute(sql.SQL("""
            INSERT INTO registry.check_failures (suggestion_id, column_name, source_file, source_row, value)
            SELECT %(suggestion)s, %(column)s, source_file, source_row, {raw}
            FROM {stage} WHERE {bad}
        """).format(raw=sql.Identifier(f"raw{i}"), stage=STAGE, bad=sql.Identifier(f"bad{i}")),
            {"suggestion": suggestion_id, "column": column.source_name})
