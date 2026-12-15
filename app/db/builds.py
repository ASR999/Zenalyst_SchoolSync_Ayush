"""Build a version's clean table from the raw rows, set-based, in one transaction.

A build writes a new table, clean.b_<build id>, and records every value it could not load. Nothing
is visible until the transaction commits; at commit the new build becomes the version's current
build and the previous one is retired. Readers therefore see the old complete build or the new
complete build, never part of one. Retired tables are dropped later (drop_retired_builds), once
readers that looked one up just before the switch have finished.

Clean tables are named from our own build id and their columns from the fixed list of meanings,
so nothing a school sent ever becomes a table or column name.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

import psycopg
from psycopg import IsolationLevel, sql

from app.db.casts import Params, sql_type
from app.db.facts import cannot_convert
from app.db.staging import column, staged_rows
from app.rules.design import Column, Design

log = logging.getLogger(__name__)

STAGE = sql.Identifier("build_rows")


@dataclass(frozen=True)
class BuildResult:
    build_id: int
    rows_received: int
    rows_loaded: int
    rows_rejected: int


class BuildError(RuntimeError):
    """The build broke one of its own guarantees; nothing was committed."""


def clean_table(build_id: int) -> sql.Identifier:
    return sql.Identifier("clean", f"b_{int(build_id)}")


def build_version(conn: psycopg.Connection, *, tenant: str, dataset: str, version_id: int, design: Design,
                  on_received: Callable[[int], None] | None = None) -> BuildResult:
    """Build the clean table for one version. `conn` must be in autocommit mode (each step below
    opens its own transaction). Builds of the same version wait for each other."""
    lock_key = sql.SQL("hashtextextended('schoolsync.build', {})").format(sql.Literal(int(version_id)))
    conn.execute(sql.SQL("SELECT pg_advisory_lock({})").format(lock_key))
    try:
        # REPEATABLE READ: every statement sees the same raw rows, so the counts add up even if a
        # new file arrives mid-build. The snapshot starts after the lock, so it also sees the
        # previous build of this version.
        conn.isolation_level = IsolationLevel.REPEATABLE_READ
        with conn.transaction(), conn.cursor() as cur:
            return _build(cur, tenant, dataset, version_id, design, on_received)
    finally:
        conn.isolation_level = None
        conn.execute(sql.SQL("SELECT pg_advisory_unlock({})").format(lock_key))


def _build(cur: psycopg.Cursor, tenant: str, dataset: str, version_id: int, design: Design,
           on_received: Callable[[int], None] | None) -> BuildResult:
    build_id = cur.execute("INSERT INTO registry.builds (version_id, status) VALUES (%s, 'building') RETURNING id",
                           [version_id]).fetchone()[0]

    _stage(cur, tenant, dataset, design)
    received, raw_max_id = cur.execute(sql.SQL("SELECT count(*), max(raw_id) FROM {}").format(STAGE)).fetchone()
    if on_received:
        on_received(received)

    _record_rejected_values(cur, build_id, design)
    loaded = _load_clean_table(cur, build_id, design)
    rejected = cur.execute("SELECT count(DISTINCT raw_id) FROM registry.rejected_values WHERE build_id = %s",
                           [build_id]).fetchone()[0]
    if received != loaded + rejected:
        raise BuildError(f"rows do not add up: received {received}, loaded {loaded}, rejected {rejected}")

    cur.execute("UPDATE registry.builds SET status = 'retired', retired_at = now() "
                "WHERE version_id = %s AND status = 'current'", [version_id])
    cur.execute("UPDATE registry.builds SET status = 'current', rows_received = %s, rows_loaded = %s, "
                "rows_rejected = %s, raw_max_id = %s WHERE id = %s", [received, loaded, rejected, raw_max_id, build_id])
    return BuildResult(build_id, received, loaded, rejected)


def _stage(cur: psycopg.Cursor, tenant: str, dataset: str, design: Design) -> None:
    """Staged rows plus `ok` (every value loads) and `id_rank` (1 for the first row with its ID).

    Rows that fail any value are left out of the ID ranking, so a broken row cannot take an ID from
    a good one. Among the rest, the lowest source position keeps each ID. IDs are compared as
    converted values: 01 and 1 are the same integer ID.
    """
    params = Params(tenant=tenant, dataset=dataset)
    reasons = [r for r in (_reason(i, c) for i, c in enumerate(design)) if r is not None]
    ok = sql.SQL("NOT ({})").format(sql.SQL(" OR ").join(sql.SQL("{} IS NOT NULL").format(r) for r in reasons)) \
        if reasons else sql.SQL("true")
    id_keys = [sql.SQL('{} COLLATE "C"').format(column("t", i)) if c.type == "text" else column("t", i)
               for i, c in enumerate(design) if c.part_of_id]
    rank = (sql.SQL("CASE WHEN ok THEN row_number() OVER (PARTITION BY ok, {} ORDER BY ord) END")
            .format(sql.SQL(", ").join(id_keys)) if id_keys else sql.SQL("CASE WHEN ok THEN 1 END"))
    cur.execute(sql.SQL("DROP TABLE IF EXISTS pg_temp.{}").format(STAGE))
    cur.execute(sql.SQL("""
        CREATE TEMP TABLE {stage} ON COMMIT DROP AS
        SELECT *, {rank} AS id_rank FROM (SELECT *, {ok} AS ok FROM ({rows}) staged OFFSET 0) checked
    """).format(stage=STAGE, rank=rank, ok=ok, rows=staged_rows(params, design)), params.values)


def _reason(i: int, c: Column) -> sql.Composable | None:
    """Why column i's staged value cannot be loaded, or NULL if it can. None if it always can."""
    whens = []
    if c.type != "text":
        whens.append(sql.SQL("WHEN {} THEN 'cannot_convert'").format(cannot_convert(i)))
    if not c.can_be_empty or c.part_of_id:
        whens.append(sql.SQL("WHEN {} IS NULL THEN 'empty_not_allowed'").format(column("v", i)))
    return sql.SQL("(CASE {} END)").format(sql.SQL(" ").join(whens)) if whens else None


def _record_rejected_values(cur: psycopg.Cursor, build_id: int, design: Design) -> None:
    """Every value that cannot be loaded, then every row that repeats an earlier row's ID."""
    params = Params(build=build_id)
    values = []
    for i, c in enumerate(design):
        reason = _reason(i, c)
        if reason is not None:
            values.append(sql.SQL("({}, {}, {})").format(params.add(c.source_name), column("raw", i), reason))
    if values:
        cur.execute(sql.SQL("""
            INSERT INTO registry.rejected_values (build_id, raw_id, source_file, source_row, column_name, value, reason)
            SELECT %(build)s, s.raw_id, s.source_file, s.source_row, f.column_name, f.value, f.reason
            FROM {stage} s CROSS JOIN LATERAL (VALUES {values}) AS f (column_name, value, reason)
            WHERE NOT s.ok AND f.reason IS NOT NULL
        """).format(stage=STAGE, values=sql.SQL(", ").join(values)), params.values)
    cur.execute(sql.SQL("""
        INSERT INTO registry.rejected_values (build_id, raw_id, source_file, source_row, column_name, value, reason)
        SELECT %s, raw_id, source_file, source_row, NULL, NULL, 'duplicate_id' FROM {} WHERE id_rank > 1
    """).format(STAGE), [build_id])


def _load_clean_table(cur: psycopg.Cursor, build_id: int, design: Design) -> int:
    table = clean_table(build_id)
    columns = [sql.SQL("{} {}").format(sql.Identifier(c.meaning), sql_type(c)) for c in design]
    cur.execute(sql.SQL("""
        CREATE TABLE {table} (
            _raw_id     bigint  NOT NULL,
            source_file text    COLLATE "C" NOT NULL,
            source_row  integer NOT NULL,
            {columns}
        )
    """).format(table=table, columns=sql.SQL(", ").join(columns)))
    cur.execute(sql.SQL("INSERT INTO {} SELECT raw_id, source_file, source_row, {} FROM {} WHERE id_rank = 1")
                .format(table, sql.SQL(", ").join(column("t", i) for i in range(len(design))), STAGE))
    loaded = cur.rowcount
    # Paging reads rows in this order, so this key is the index readers use.
    cur.execute(sql.SQL("ALTER TABLE {} ADD PRIMARY KEY (source_file, source_row, _raw_id)").format(table))
    cur.execute(sql.SQL("ANALYZE {}").format(table))
    return loaded


def drop_retired_builds(conn: psycopg.Connection, grace_seconds: int) -> int:
    """Drop the tables of builds replaced more than grace_seconds ago. `conn` in autocommit mode."""
    dropped = 0
    rows = conn.execute("SELECT id FROM registry.builds WHERE status = 'retired' "
                        "AND retired_at < now() - make_interval(secs => %s) ORDER BY id",
                        [grace_seconds]).fetchall()
    for (build_id,) in rows:
        try:
            with conn.transaction():
                conn.execute("SET LOCAL lock_timeout = '2s'")  # a reader still on it: try next time
                conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(clean_table(build_id)))
                conn.execute("DELETE FROM registry.rejected_values WHERE build_id = %s", [build_id])
                conn.execute("UPDATE registry.builds SET status = 'dropped' WHERE id = %s", [build_id])
            dropped += 1
        except psycopg.errors.LockNotAvailable:
            log.info("retired build still in use; will drop later", extra={"build_id": build_id})
    return dropped
