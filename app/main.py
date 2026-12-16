"""Builds the FastAPI application."""
from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.middleware import RequestContextMiddleware
from app.api.routes import builds, datasets, joins, reading, suggestions
from app.config import Settings
from app.db.pool import open_pool
from app.errors import install_error_handlers
from app.tenants import TenantKeys
from app.worker import BuildWorkers


def create_app(settings: Settings | None = None, tenant_keys: TenantKeys | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    tenant_keys = tenant_keys or TenantKeys.from_file(settings.tenants_file)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.pool = open_pool(settings)
        app.state.workers = BuildWorkers(settings)
        app.state.workers.start()
        try:
            yield
        finally:
            app.state.workers.stop()
            app.state.pool.close()

    app = FastAPI(title="SchoolSync", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.add_middleware(RequestContextMiddleware, tenant_keys=tenant_keys)
    install_error_handlers(app)
    app.include_router(suggestions.router)
    app.include_router(datasets.router)
    app.include_router(builds.router)
    app.include_router(reading.router)
    app.include_router(joins.router)

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
