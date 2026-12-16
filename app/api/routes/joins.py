from typing import Any

from fastapi import APIRouter

from app.api.deps import Store
from app.api.schemas import JoinIn
from app.services import joins

router = APIRouter(prefix="/v1/tenants/{tenant}")


@router.post("/joins/check")
def check_join(body: JoinIn, store: Store) -> dict[str, Any]:
    return joins.check_join(store, body.left.model_dump(), body.right.model_dump())
