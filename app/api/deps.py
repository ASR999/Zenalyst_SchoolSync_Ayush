"""Request-scoped dependencies."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

import psycopg
from fastapi import Depends, Request

from app.db.store import TenantStore


def current_tenant(request: Request) -> str:
    """The school group RequestContextMiddleware resolved from the API key."""
    tenant = getattr(request.state, "tenant", None)
    if tenant is None:
        # Only reachable if a tenant route is mounted outside /v1/tenants/{tenant}.
        raise RuntimeError("route is not behind the tenant gate")
    return tenant


def connection(request: Request) -> Iterator[psycopg.Connection]:
    """A pooled connection for this request: committed if the request succeeds, rolled back if not.

    Used with scope="function" (below), so the commit happens before the response is sent: a client
    told "saved" can rely on it, and its next request sees the change.
    """
    with request.app.state.pool.connection() as conn:
        yield conn


Tenant = Annotated[str, Depends(current_tenant)]


Connection = Annotated[psycopg.Connection, Depends(connection, scope="function")]


def tenant_store(tenant: Tenant, conn: Connection) -> TenantStore:
    """The only way a route reaches the database: a store bound to the request's school group."""
    return TenantStore(conn, tenant)


Store = Annotated[TenantStore, Depends(tenant_store)]
