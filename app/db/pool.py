from __future__ import annotations

from psycopg_pool import ConnectionPool

from app.config import Settings


def open_pool(settings: Settings) -> ConnectionPool:
    """Open the connection pool, failing at start-up (not on the first request) if the database is unreachable."""
    pool = ConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=settings.db_pool_size,
        kwargs={"application_name": "schoolsync"},
        open=False,
    )
    pool.open(wait=True, timeout=15)
    return pool
