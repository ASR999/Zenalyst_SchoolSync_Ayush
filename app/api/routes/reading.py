from typing import Annotated, Any

from fastapi import APIRouter, Query, Response

from app.api.deps import Store
from app.services import reading

router = APIRouter(prefix="/v1/tenants/{tenant}/datasets/{dataset}")

Limit = Annotated[int, Query(ge=1, le=1000)]


@router.get("/rows")
def clean_rows(dataset: str, store: Store, version: int | None = None, limit: Limit = 100,
               cursor: str | None = None) -> Response:
    page = reading.rows_page(store, dataset, version, limit, cursor)
    return Response(page, media_type="application/json")


@router.get("/rejected")
def rejected_values(dataset: str, version: int, store: Store, limit: Limit = 100,
                    cursor: str | None = None) -> dict[str, Any]:
    return reading.rejected_page(store, dataset, version, limit, cursor)
