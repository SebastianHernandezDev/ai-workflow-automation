"""Building RFC 9457 ``application/problem+json`` responses."""

from typing import Any

from starlette.responses import JSONResponse

from app.core.errors import AppError
from app.schemas.api import ProblemOut

PROBLEM_MEDIA_TYPE = "application/problem+json"


def problem_response(
    error: AppError,
    *,
    status: int,
    request_id: str | None,
    errors: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = ProblemOut(
        title=error.title,
        status=status,
        code=error.code,
        detail=error.message,
        request_id=request_id,
        errors=errors,
    ).model_dump(exclude_none=True)
    response_headers = dict(headers or {})
    if request_id:
        response_headers["X-Request-ID"] = request_id
    return JSONResponse(
        body, status_code=status, media_type=PROBLEM_MEDIA_TYPE, headers=response_headers
    )
