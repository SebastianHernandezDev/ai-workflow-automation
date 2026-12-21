"""Exception handlers: every error leaves the API as problem+json with a request id."""

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from app.api.problems import problem_response
from app.core.errors import (
    AppError,
    AuthenticationError,
    ConflictError,
    EmptyFileError,
    FileTooLargeError,
    NotFoundError,
    ServiceUnavailableError,
    UnsupportedFileTypeError,
)

logger = logging.getLogger(__name__)

STATUS_BY_ERROR: dict[type[AppError], int] = {
    EmptyFileError: 400,
    AuthenticationError: 401,
    NotFoundError: 404,
    ConflictError: 409,
    FileTooLargeError: 413,
    UnsupportedFileTypeError: 415,
    ServiceUnavailableError: 503,
}


class ValidationFailed(AppError):
    code = "VALIDATION_ERROR"
    title = "Invalid request"


class HttpError(AppError):
    code = "HTTP_ERROR"
    title = "Request error"


class InternalError(AppError):
    code = "INTERNAL_ERROR"
    title = "Internal server error"


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def _status_for(error: AppError) -> int:
    for cls in type(error).__mro__:
        if cls in STATUS_BY_ERROR:
            return STATUS_BY_ERROR[cls]
    return 400


async def handle_app_error(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, AppError):  # registered for this type only
        raise exc
    headers = {"WWW-Authenticate": "ApiKey"} if isinstance(exc, AuthenticationError) else None
    return problem_response(
        exc, status=_status_for(exc), request_id=_request_id(request), headers=headers
    )


async def handle_validation_error(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, RequestValidationError):  # registered for this type only
        raise exc
    # Field and reason only: the rejected value is not echoed back, since it
    # may contain personal data from a document or message.
    errors = [
        {
            "field": ".".join(str(part) for part in error.get("loc", ())),
            "message": str(error.get("msg", "Invalid value")),
        }
        for error in exc.errors()
    ]
    return problem_response(
        ValidationFailed("The request is not valid."),
        status=422,
        request_id=_request_id(request),
        errors=errors,
    )


async def handle_http_error(request: Request, exc: Exception) -> Response:
    if not isinstance(exc, StarletteHTTPException):  # registered for this type only
        raise exc
    error = HttpError(str(exc.detail) if exc.status_code < 500 else "Request failed.")
    error.title = {404: "Not found", 405: "Method not allowed"}.get(exc.status_code, error.title)
    error.code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, error.code)
    return problem_response(error, status=exc.status_code, request_id=_request_id(request))


async def handle_unexpected_error(request: Request, exc: Exception) -> Response:
    request_id = _request_id(request)
    # Full detail goes to the log only, correlated by request id.
    logger.exception("Unhandled error (request_id=%s)", request_id)
    return problem_response(
        InternalError("An unexpected error occurred."), status=500, request_id=request_id
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, handle_app_error)
    app.add_exception_handler(RequestValidationError, handle_validation_error)
    app.add_exception_handler(StarletteHTTPException, handle_http_error)
    app.add_exception_handler(Exception, handle_unexpected_error)
