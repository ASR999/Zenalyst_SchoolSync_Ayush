"""Build workers: threads inside the service that run queued build jobs.

Each worker has its own two connections (one for the build's transaction, one for progress), so
builds never take connections from the request pool. The queue itself is in PostgreSQL, so jobs
survive a restart and several service processes can share it.
"""
from __future__ import annotations

import logging
import threading
import time

import psycopg

from app.config import Settings
from app.db import builds, jobs
from app.logging import tenant_var
from app.rules.design import Design

log = logging.getLogger(__name__)

POLL_SECONDS = 1.0         # how long an idle worker waits before looking again, if not woken
MAINTENANCE_SECONDS = 10.0  # how often worker 0 requeues orphaned jobs and drops retired tables


class BuildWorkers:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._threads = [threading.Thread(target=self._run, args=(n,), name=f"build-worker-{n}", daemon=True)
                         for n in range(settings.build_workers)]

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def wake(self) -> None:
        """A job was queued: look now instead of at the next poll."""
        self._wake.set()

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._wake.set()
        for thread in self._threads:
            thread.join(timeout)

    def build_now(self, *, tenant: str, dataset: str, version_id: int, design: Design) -> builds.BuildResult:
        """Build in the calling thread, on its own connection (activation waits for its build)."""
        with self._connect() as conn:
            result = builds.build_version(conn, tenant=tenant, dataset=dataset, version_id=version_id, design=design)
        log.info("build succeeded", extra={"dataset": dataset, "build_id": result.build_id,
                                           "rows_received": result.rows_received, "for": "activation"})
        return result

    def _run(self, n: int) -> None:
        last_maintenance = 0.0
        while not self._stop.is_set():
            try:
                with self._connect() as build_conn, self._connect() as status_conn:
                    while not self._stop.is_set():
                        if n == 0 and time.monotonic() - last_maintenance > MAINTENANCE_SECONDS:
                            self._maintain(status_conn)
                            last_maintenance = time.monotonic()
                        self._wake.clear()
                        job = jobs.claim_next(build_conn)
                        if job is None:
                            self._wake.wait(POLL_SECONDS)
                        else:
                            self._run_job(job, build_conn, status_conn)
            except Exception:
                # Usually the database went away; reconnect after a pause. A job this worker was
                # running is requeued by maintenance once its lock is gone.
                log.exception("build worker error; reconnecting")
                self._stop.wait(2.0)

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.settings.database_url, autocommit=True,
                               application_name="schoolsync-build-worker")

    def _run_job(self, job: jobs.ClaimedJob, build_conn: psycopg.Connection,
                 status_conn: psycopg.Connection) -> None:
        token = tenant_var.set(job.tenant)
        context = {"job_id": str(job.id), "dataset": job.dataset, "version": job.version}
        started = time.perf_counter()
        try:
            log.info("build started", extra=context)
            result = builds.build_version(
                build_conn, tenant=job.tenant, dataset=job.dataset, version_id=job.version_id, design=job.design,
                on_received=lambda n: jobs.record_received(status_conn, job.id, n))
        except Exception as e:
            log.exception("build failed", extra=context)
            detail = str(e) if isinstance(e, builds.BuildError) else type(e).__name__
            jobs.finish(build_conn, job.id, error=f"The build stopped ({detail}) and nothing was saved. "
                                                  f"Start it again; if it fails again, quote job {job.id}.")
        else:
            jobs.finish(build_conn, job.id, build_id=result.build_id, rows_received=result.rows_received,
                        rows_loaded=result.rows_loaded, rows_rejected=result.rows_rejected)
            log.info("build succeeded", extra={**context, "build_id": result.build_id,
                                               "rows_received": result.rows_received,
                                               "rows_loaded": result.rows_loaded,
                                               "rows_rejected": result.rows_rejected,
                                               "seconds": round(time.perf_counter() - started, 2)})
        finally:
            tenant_var.reset(token)

    def _maintain(self, conn: psycopg.Connection) -> None:
        requeued = jobs.requeue_orphans(conn)
        if requeued:
            log.warning("requeued abandoned build jobs", extra={"jobs": requeued})
            self.wake()
        builds.drop_retired_builds(conn, self.settings.retired_build_grace_seconds)
