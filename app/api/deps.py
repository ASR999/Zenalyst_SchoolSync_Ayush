"""Request-scoped dependencies."""
from __future__ import annotations

from collections.abc import Iterator

import psycopg
from fastapi import Request


def current_tenant(request: Request) -> str:
    """The school group RequestContextMiddleware resolved from the API key."""
    tenant = getattr(request.state, "tenant", None)
    if tenant is None:
        # Only reachable if a tenant route is mounted outside /v1/tenants/{tenant}.
        raise RuntimeError("route is not behind the tenant gate")
    return tenant


def connection(request: Request) -> Iterator[psycopg.Connection]:
    """A pooled connection for this request: committed if the request succeeds, rolled back if not."""
    with request.app.state.pool.connection() as conn:
        yield conn
