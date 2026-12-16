"""The build queue, kept in PostgreSQL (registry.jobs).

Workers claim the oldest queued job with FOR UPDATE SKIP LOCKED, so two workers, in one process or
several, never take the same job. While a worker runs a job it holds a session advisory lock on
it. If the worker's process dies, PostgreSQL releases that lock with the connection, which is how
requeue_orphans() tells an abandoned 'running' job from a live one.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

import psycopg
from psycopg import sql

from app.rules.design import Design, make_design


@dataclass(frozen=True)
class ClaimedJob:
    id: UUID
    tenant: str
    dataset: str
    version_id: int
    version: int
    design: Design


def _lock_key(job_id: UUID) -> sql.Composable:
    return sql.SQL("hashtextextended({}, 0)").format(sql.Literal(str(job_id)))


def claim_next(conn: psycopg.Connection) -> ClaimedJob | None:
    """Take the oldest queued job and mark it running. `conn` is in autocommit mode."""
    with conn.transaction():
        row = conn.execute("""
            SELECT j.id, j.tenant_id, d.name, v.id, v.version, v.columns
            FROM registry.jobs j
            JOIN registry.datasets d ON d.id = j.dataset_id AND d.tenant_id = j.tenant_id
            JOIN registry.schema_versions v ON v.id = j.version_id
            WHERE j.status = 'queued'
            ORDER BY j.created_at
            FOR UPDATE OF j SKIP LOCKED
            LIMIT 1
        """).fetchone()
        if row is None:
            return None
        job_id = row[0]
        conn.execute(sql.SQL("SELECT pg_advisory_lock({})").format(_lock_key(job_id)))  # held until finish()
        conn.execute("UPDATE registry.jobs SET status = 'running', started_at = now() WHERE id = %s", [job_id])
    return ClaimedJob(job_id, row[1], row[2], row[3], row[4], make_design(row[5]))


def record_received(conn: psycopg.Connection, job_id: UUID, rows_received: int) -> None:
    """Progress: the build has read the raw rows. Written on a separate connection from the build's."""
    conn.execute("UPDATE registry.jobs SET rows_received = %s WHERE id = %s", [rows_received, job_id])


def finish(conn: psycopg.Connection, job_id: UUID, *, build_id: int | None = None, rows_received: int | None = None,
           rows_loaded: int | None = None, rows_rejected: int | None = None, error: str | None = None) -> None:
    status = "failed" if error else "succeeded"
    conn.execute("""
        UPDATE registry.jobs
        SET status = %s, build_id = %s, rows_received = coalesce(%s, rows_received), rows_loaded = %s,
            rows_rejected = %s, error = %s, finished_at = now()
        WHERE id = %s
    """, [status, build_id, rows_received, rows_loaded, rows_rejected, error, job_id])
    conn.execute(sql.SQL("SELECT pg_advisory_unlock({})").format(_lock_key(job_id)))


def requeue_orphans(conn: psycopg.Connection) -> int:
    """Put back 'running' jobs whose worker is gone (nobody holds their lock)."""
    requeued = 0
    for (job_id,) in conn.execute("SELECT id FROM registry.jobs WHERE status = 'running'").fetchall():
        if conn.execute(sql.SQL("SELECT pg_try_advisory_lock({})").format(_lock_key(job_id))).fetchone()[0]:
            try:
                cur = conn.execute("""
                    UPDATE registry.jobs SET status = 'queued', started_at = NULL, rows_received = NULL
                    WHERE id = %s AND status = 'running'
                """, [job_id])
                requeued += cur.rowcount
            finally:
                conn.execute(sql.SQL("SELECT pg_advisory_unlock({})").format(_lock_key(job_id)))
    return requeued
