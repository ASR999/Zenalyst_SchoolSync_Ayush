from typing import Any

from fastapi import APIRouter, BackgroundTasks, Request

from app.api.deps import Store
from app.api.schemas import BuildIn
from app.services import builds

router = APIRouter(prefix="/v1/tenants/{tenant}")


@router.post("/datasets/{dataset}/builds", status_code=202)
def start_build(dataset: str, body: BuildIn, store: Store, request: Request,
                background: BackgroundTasks) -> dict[str, str]:
    job_id = builds.start_build(store, dataset, body.version)
    # Runs after the response, by which time the job is committed and a worker can claim it.
    background.add_task(request.app.state.workers.wake)
    return {"job_id": job_id}


@router.get("/jobs/{job_id}")
def get_job(job_id: str, store: Store) -> dict[str, Any]:
    return builds.job_status(store, job_id)
