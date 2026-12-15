from typing import Any

from fastapi import APIRouter

from app.api.deps import Store
from app.services import datasets

router = APIRouter(prefix="/v1/tenants/{tenant}/datasets/{dataset}")


@router.get("/versions")
def list_versions(dataset: str, store: Store) -> dict[str, Any]:
    return datasets.list_versions(store, dataset)


@router.get("/versions/{version}")
def get_version(dataset: str, version: int, store: Store) -> dict[str, Any]:
    return datasets.version_detail(store, dataset, version)
