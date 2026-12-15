"""The tenant gate, problem+json errors and JSON logs, with no database."""
import json
import logging
from pathlib import Path

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.api.deps import current_tenant
from app.config import Settings
from app.errors import PROBLEM_MEDIA_TYPE, conflict
from app.logging import JsonFormatter
from app.main import create_app
from app.tenants import TenantKeys

KEYS = {"gv_key": "green_valley", "sr_key": "sunrise"}


class Body(BaseModel):
    n: int


@pytest.fixture
def client():
    settings = Settings(database_url="postgresql://unused", tenants_file=Path("unused"), host="127.0.0.1", port=0,
                        log_level="INFO", build_workers=1, db_pool_size=2, retired_build_grace_seconds=0)
    app = create_app(settings, TenantKeys(KEYS))

    @app.get("/v1/tenants/{tenant}/whoami")
    def whoami(tenant: str = Depends(current_tenant)):
        return {"tenant": tenant}

    @app.post("/v1/tenants/{tenant}/echo")
    def echo(body: Body, tenant: str = Depends(current_tenant)):
        return body

    @app.get("/v1/tenants/{tenant}/boom")
    def boom(tenant: str = Depends(current_tenant)):
        raise RuntimeError("secret internals")

    @app.get("/v1/tenants/{tenant}/busy")
    def busy(tenant: str = Depends(current_tenant)):
        raise conflict("not_built", "Not built", "Build version 1 first.")

    # No `with`: the lifespan (which opens the database pool) does not run.
    return TestClient(app, raise_server_exceptions=False)


def assert_problem(response, status, code):
    assert response.status_code == status
    assert response.headers["content-type"].startswith(PROBLEM_MEDIA_TYPE)
    body = response.json()
    assert {"type", "title", "status", "detail"} <= body.keys()
    assert body["status"] == status and body["type"].endswith(code)
    assert body["detail"]
    return body


def test_the_key_decides_the_tenant(client):
    r = client.get("/v1/tenants/green_valley/whoami", headers={"X-Api-Key": "gv_key"})
    assert r.status_code == 200 and r.json() == {"tenant": "green_valley"}


@pytest.mark.parametrize("headers", [{}, {"X-Api-Key": ""}, {"X-Api-Key": "nope"}])
def test_missing_or_unknown_key_is_401(client, headers):
    assert_problem(client.get("/v1/tenants/green_valley/whoami", headers=headers), 401, "unauthorized")


@pytest.mark.parametrize("path", [
    "/v1/tenants/sunrise/whoami",            # another group's route
    "/v1/tenants/sunrise/does/not/exist",    # another group, any path
    "/v1/tenants/nobody/whoami",             # a group that does not exist
])
def test_another_groups_path_is_404_and_reveals_nothing(client, path):
    body = assert_problem(client.get(path, headers={"X-Api-Key": "gv_key"}), 404, "not_found")
    own_missing = client.get("/v1/tenants/green_valley/does/not/exist", headers={"X-Api-Key": "gv_key"}).json()
    assert body == own_missing


def test_the_gate_runs_before_the_body_is_read(client):
    r = client.post("/v1/tenants/green_valley/echo", content=b"{not json", headers={"X-Api-Key": "nope"})
    assert_problem(r, 401, "unauthorized")
    r = client.post("/v1/tenants/green_valley/echo", content=b"{not json", headers={"X-Api-Key": "sr_key"})
    assert_problem(r, 404, "not_found")


def test_invalid_body_is_422_problem_naming_the_field(client):
    r = client.post("/v1/tenants/green_valley/echo", json={"n": "x"}, headers={"X-Api-Key": "gv_key"})
    body = assert_problem(r, 422, "invalid_request")
    assert "n" in body["detail"]


def test_service_errors_become_problems(client):
    assert_problem(client.get("/v1/tenants/green_valley/busy", headers={"X-Api-Key": "gv_key"}), 409, "not_built")


def test_wrong_method_is_405_problem(client):
    assert_problem(client.delete("/v1/tenants/green_valley/whoami", headers={"X-Api-Key": "gv_key"}),
                   405, "method_not_allowed")


def test_unexpected_errors_are_500_without_internals(client):
    r = client.get("/v1/tenants/green_valley/boom", headers={"X-Api-Key": "gv_key", "X-Request-ID": "req-123"})
    body = assert_problem(r, 500, "internal_error")
    assert "secret internals" not in r.text and "Traceback" not in r.text
    assert "req-123" in body["detail"]


def test_every_response_has_a_request_id(client):
    r = client.get("/healthz")
    assert len(r.headers["x-request-id"]) == 32
    r = client.get("/healthz", headers={"X-Request-ID": "abc-1"})
    assert r.headers["x-request-id"] == "abc-1"
    r = client.get("/healthz", headers={"X-Request-ID": "bad id\nwith newline"})
    assert r.headers["x-request-id"] != "bad id\nwith newline"


def test_logs_are_json_with_request_id_and_tenant(client):
    lines = []

    class Capture(logging.Handler):
        def emit(self, record):
            lines.append(JsonFormatter().format(record))

    handler = Capture()
    logging.getLogger("app.access").addHandler(handler)
    logging.getLogger("app.access").setLevel(logging.INFO)
    try:
        client.get("/v1/tenants/green_valley/whoami", headers={"X-Api-Key": "gv_key", "X-Request-ID": "log-1"})
    finally:
        logging.getLogger("app.access").removeHandler(handler)
    entry = json.loads(lines[-1])
    assert entry["request_id"] == "log-1" and entry["tenant"] == "green_valley"
    assert entry["status"] == 200 and entry["path"] == "/v1/tenants/green_valley/whoami"
