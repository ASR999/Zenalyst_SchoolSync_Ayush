"""Errors as application/problem+json (RFC 9457), with a detail a person can act on.

Services raise Problem; the handlers here turn it, and FastAPI's own errors, into a problem
response. Unexpected exceptions are answered by RequestContextMiddleware, which still knows the
request ID. Stack traces go to the logs, never into a response.
"""
from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.logging import request_id_var

PROBLEM_MEDIA_TYPE = "application/problem+json"
PROBLEM_TYPE_PREFIX = "urn:schoolsync:problem:"


class Problem(Exception):
    """An error the client can do something about."""

    def __init__(self, status: int, code: str, title: str, detail: str, **extensions: Any):
        super().__init__(detail)
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.extensions = extensions


def not_found(detail: str = "Nothing was found at this address for your API key.") -> Problem:
    # Also the answer when a key asks for another school group's data: it must not reveal that the
    # data exists, so the wording never depends on what the other group has.
    return Problem(404, "not_found", "Not found", detail)


def invalid(detail: str, **extensions: Any) -> Problem:
    return Problem(422, "invalid_request", "The request is not valid", detail, **extensions)


def conflict(code: str, title: str, detail: str, **extensions: Any) -> Problem:
    return Problem(409, code, title, detail, **extensions)


def internal_error() -> Problem:
    return Problem(500, "internal_error", "Internal error",
                   f"Something went wrong on our side. Quote request ID {request_id_var.get()} if you report it.")


def problem_response(problem: Problem) -> JSONResponse:
    body = {
        "type": PROBLEM_TYPE_PREFIX + problem.code,
        "title": problem.title,
        "status": problem.status,
        "detail": problem.detail,
        **problem.extensions,
    }
    headers = {"X-Request-ID": request_id_var.get() or ""}
    return JSONResponse(body, status_code=problem.status, media_type=PROBLEM_MEDIA_TYPE, headers=headers)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def handle_problem(_: Request, exc: Problem) -> JSONResponse:
        return problem_response(exc)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [{"location": _location(e["loc"]), "message": e["msg"]} for e in exc.errors()]
        summary = "; ".join(f"{e['location']}: {e['message']}" for e in errors[:5])
        return problem_response(invalid(f"Fix these fields and send the request again. {summary}", errors=errors))

    @app.exception_handler(StarletteHTTPException)
    async def handle_http(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            return problem_response(not_found())
        if exc.status_code == 405:
            return problem_response(Problem(405, "method_not_allowed", "Method not allowed",
                                            "This address does not accept that method; see openapi.yaml."))
        return problem_response(Problem(exc.status_code, "http_error", "Request failed", str(exc.detail)))


def _location(loc: tuple) -> str:
    parts = [str(p) for p in loc if p != "body"]
    return ".".join(parts) or "body"
