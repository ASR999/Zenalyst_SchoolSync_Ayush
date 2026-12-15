"""Tests against a real PostgreSQL, using TEST_DATABASE_URL.

The test database is emptied and migrated from scratch once per session, so every run also
proves that the migrations work on an empty database.
"""
from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.config import REPO_ROOT, Settings
from app.main import create_app
from tests.db.helpers import Client


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail("Set TEST_DATABASE_URL to an empty PostgreSQL 16 database for the tests.", pytrace=False)
    if url == os.environ.get("DATABASE_URL"):
        pytest.fail("TEST_DATABASE_URL must not be DATABASE_URL: the tests empty their database.", pytrace=False)
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA IF EXISTS clean CASCADE")
        conn.execute("DROP SCHEMA IF EXISTS registry CASCADE")
        conn.execute("DROP TABLE IF EXISTS alembic_version, raw_records")
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.attributes["database_url"] = url
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    return url


@pytest.fixture
def conn(database_url: str) -> Iterator[psycopg.Connection]:
    with psycopg.connect(database_url) as connection:
        yield connection
        connection.rollback()


@pytest.fixture
def add_dataset(database_url: str):
    """Insert raw rows for a new dataset, and return its name.

    rows: dicts (file 'test.csv', rows numbered from 1) or (source_file, source_row, dict) tuples.
    """
    def add(tenant: str, rows: list, name: str | None = None) -> str:
        name = name or f"t_{uuid.uuid4().hex[:12]}"
        data = []
        for i, row in enumerate(rows, 1):
            source_file, source_row, values = row if isinstance(row, tuple) else ("test.csv", i, row)
            data.append((tenant, name, source_file, source_row, Jsonb(values)))
        with psycopg.connect(database_url, autocommit=True) as c, c.cursor() as cur:
            cur.executemany("INSERT INTO raw_records (tenant_id, dataset, source_file, source_row, row_data) "
                            "VALUES (%s, %s, %s, %s, %s)", data)
        return name

    return add


@pytest.fixture(scope="session")
def app_client(database_url: str) -> Iterator[TestClient]:
    """The real app (middleware, routes, pool, worker) on the test database."""
    settings = Settings(database_url=database_url, tenants_file=REPO_ROOT / "seed" / "tenants.json",
                        host="127.0.0.1", port=0, log_level="WARNING", build_workers=2, db_pool_size=8,
                        retired_build_grace_seconds=0)
    with TestClient(create_app(settings), raise_server_exceptions=False) as http:
        yield http


@pytest.fixture
def gv(app_client) -> Client:
    return Client(app_client, "green_valley")


@pytest.fixture
def sr(app_client) -> Client:
    return Client(app_client, "sunrise")
