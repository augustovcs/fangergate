"""One error format for every response: {"error": {"code", "message"}}."""

from http import HTTPStatus

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException


def _error(status: int, message: str, headers: dict | None = None) -> JSONResponse:
    code = HTTPStatus(status).name.lower()
    return JSONResponse({"error": {"code": code, "message": message}}, status, headers)


def _http_error(request: Request, exc: HTTPException) -> JSONResponse:
    return _error(exc.status_code, str(exc.detail), exc.headers)


def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Only location and reason: the submitted values may hold secrets.
    problems = (f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
    return _error(422, "; ".join(problems))


def _unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    return _error(500, "Internal error")


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(Exception, _unexpected_error)
