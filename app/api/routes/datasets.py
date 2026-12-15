from typing import Any

from fastapi import APIRouter, Request

from app.api.deps import Store
from app.services import activation, datasets

router = APIRouter(prefix="/v1/tenants/{tenant}/datasets/{dataset}")


@router.get("/versions")
def list_versions(dataset: str, store: Store) -> dict[str, Any]:
    return datasets.list_versions(store, dataset)


@router.get("/versions/{version}")
def get_version(dataset: str, version: int, store: Store) -> dict[str, Any]:
    return datasets.version_detail(store, dataset, version)


@router.post("/versions/{version}/activate")
def activate_version(dataset: str, version: int, store: Store, request: Request) -> dict[str, Any]:
    return activation.activate(store, request.app.state.workers, dataset, version)


@router.post("/versions/{version}/rollback")
def rollback_version(dataset: str, version: int, store: Store) -> dict[str, Any]:
    return activation.rollback(store, dataset, version)
