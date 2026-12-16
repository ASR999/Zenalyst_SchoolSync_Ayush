from typing import Any

from fastapi import APIRouter

from app.api.deps import Store
from app.api.schemas import ApprovalIn, SuggestionIn
from app.services import suggestions

router = APIRouter(prefix="/v1/tenants/{tenant}")


@router.post("/suggestions", status_code=201)
def submit_suggestion(body: SuggestionIn, store: Store) -> dict[str, Any]:
    columns = [c.model_dump(exclude_none=True) for c in body.columns]
    return suggestions.submit(store, dataset=body.dataset, columns=columns, tenant_id=body.tenant_id)


@router.get("/suggestions/{suggestion_id}")
def get_suggestion(suggestion_id: str, store: Store) -> dict[str, Any]:
    return suggestions.get(store, suggestion_id)


@router.post("/suggestions/{suggestion_id}/approve")
def approve_suggestion(suggestion_id: str, store: Store, body: ApprovalIn | None = None) -> dict[str, Any]:
    body = body or ApprovalIn()  # approving without changes needs no body
    changes = [c.model_dump(exclude_unset=True) for c in body.columns]
    return suggestions.approve(store, suggestion_id, changes=changes, approved_by=body.approved_by)
