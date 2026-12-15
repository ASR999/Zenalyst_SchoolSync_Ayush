"""The request's transaction commits before the response is sent."""
from contextlib import contextmanager
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.deps import Store
from app.config import Settings
from app.main import create_app
from app.tenants import TenantKeys


def test_commit_happens_before_the_response_starts():
    events = []

    class FakePool:
        @contextmanager
        def connection(self):
            yield object()
            events.append("commit")

    settings = Settings(database_url="postgresql://unused", tenants_file=Path("unused"), host="127.0.0.1", port=0,
                        log_level="INFO", build_workers=1, db_pool_size=2, retired_build_grace_seconds=0)
    app = create_app(settings, TenantKeys({"key": "green_valley"}))
    app.state.pool = FakePool()

    @app.get("/v1/tenants/{tenant}/probe")
    def probe(store: Store):
        events.append("handled")
        return {}

    inner = app.build_middleware_stack()

    async def recording_app(scope, receive, send):
        async def recording_send(message):
            if message["type"] == "http.response.start":
                events.append("response")
            await send(message)
        await inner(scope, receive, recording_send)

    app.build_middleware_stack = lambda: recording_app
    TestClient(app).get("/v1/tenants/green_valley/probe", headers={"X-Api-Key": "key"})
    assert events == ["handled", "commit", "response"]
