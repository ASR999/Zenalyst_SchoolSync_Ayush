"""The one place that decides which school group a request belongs to.

Every path under /v1/tenants/{tenant} passes through here before routing, body parsing or any
database work. A missing or unknown key gets 401. A key for another school group gets 404, with
the same body as any other missing resource, so it learns nothing about that group's data.
The school group is then put on the request for the route to use; routes never read the path's
tenant themselves.
"""
from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.errors import Problem, internal_error, not_found, problem_response
from app.logging import request_id_var, tenant_var
from app.tenants import TenantKeys

log = logging.getLogger("app.access")

TENANT_PATH = re.compile(r"^/v1/tenants/([^/]+)(?:/|$)")
CLIENT_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, tenant_keys: TenantKeys):
        self.app = app
        self.tenant_keys = tenant_keys

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        given_id = headers.get("x-request-id", "")
        request_id = given_id if CLIENT_REQUEST_ID.match(given_id) else uuid.uuid4().hex
        request_token = request_id_var.set(request_id)
        tenant_token = tenant_var.set(None)
        status = 500
        response_started = False
        started = time.perf_counter()

        async def send_with_request_id(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
                message.setdefault("headers", [])
                if not any(k.lower() == b"x-request-id" for k, _ in message["headers"]):
                    message["headers"].append((b"x-request-id", request_id.encode()))
            await send(message)

        try:
            match = TENANT_PATH.match(scope["path"])
            if match:
                tenant = self.tenant_keys.tenant_for(headers.get("x-api-key"))
                if tenant is None:
                    refusal = Problem(401, "unauthorized", "API key needed",
                                      "Send your school group's API key in the X-Api-Key header.")
                    await problem_response(refusal)(scope, receive, send_with_request_id)
                    return
                tenant_var.set(tenant)  # logged even when refused: which group's key asked
                if tenant != match.group(1):
                    await problem_response(not_found())(scope, receive, send_with_request_id)
                    return
                scope.setdefault("state", {})["tenant"] = tenant
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            log.exception("unhandled error")
            if response_started:
                raise
            await problem_response(internal_error())(scope, receive, send_with_request_id)
        finally:
            log.info("request", extra={
                "method": scope["method"], "path": scope["path"], "status": status,
                "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            })
            tenant_var.reset(tenant_token)
            request_id_var.reset(request_token)
