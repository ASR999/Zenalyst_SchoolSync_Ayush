"""Starting a build and reporting its progress. The build itself runs in app.worker."""
from __future__ import annotations

from typing import Any
from uuid import UUID

from app.db.store import TenantStore
from app.errors import not_found
from app.services.datasets import find_version


def start_build(store: TenantStore, dataset: str, version: int) -> str:
    """Queue a build of the version's clean table; returns the job ID."""
    registered, saved = find_version(store, dataset, version)
    return str(store.create_job(registered, saved))


def job_status(store: TenantStore, job_id: str) -> dict[str, Any]:
    try:
        job = store.get_job(UUID(job_id))
    except ValueError:
        job = None
    if job is None:
        raise not_found()
    return job
