"""Claude adapter for the ``LLMProvider`` port. The only module that imports ``anthropic``.

Design decisions (stage 7 design, revision 2):

- ``AsyncAnthropic``, created on first use inside the worker's event loop, so
  its connection pool belongs to that loop (C-2).
- ``beta.messages.create`` with ``output_config.format`` rather than
  ``messages.parse``: ``parse`` validates inside the SDK and loses the raw
  answer when validation fails (C-5). The beta endpoint is needed for
  server-side fallbacks.
- No ``thinking`` or ``temperature``: thinking is always on for this model
  family and effort is the control; sampling parameters are rejected.
- Transport retries are the SDK's (``max_retries``); this class never loops.
  Errors are classified by the SDK's typed exceptions only (C-4).
- Each call has a hard deadline of (R + 1) x T + R x 8 seconds. The SDK obeys
  any ``retry-after`` the API sends, with no upper bound, so without this
  deadline a single 429 could keep the job locked far beyond the queue's lock
  timeout. A call that hits the deadline is a retryable ``LLM_TIMEOUT``.
"""

import asyncio
import logging
import time
from typing import Any

import anthropic
from pydantic import BaseModel, SecretStr

from app.llm.provider import (
    LLMAttempt,
    LLMError,
    LLMErrorKind,
    LLMRequest,
    LLMResponse,
    call_budget_seconds,
)

logger = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def output_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The JSON Schema sent to the API for ``model`` (generated once per model).

    ``transform_schema`` removes the keywords the API cannot enforce (lengths,
    patterns, item counts) and writes them into the descriptions; our own
    validation still checks them on the answer.
    """
    return anthropic.transform_schema(model)


def classify_error(exc: Exception) -> LLMErrorKind | None:
    """Map an SDK exception to an error kind, most specific class first."""
    # APITimeoutError is a subclass of APIConnectionError, so it goes first.
    if isinstance(exc, anthropic.APITimeoutError):
        return LLMErrorKind.TIMEOUT
    if isinstance(exc, anthropic.APIConnectionError):
        return LLMErrorKind.UNAVAILABLE
    if isinstance(exc, anthropic.RateLimitError):
        return LLMErrorKind.RATE_LIMITED
    # 500, 503, 504 and 529 (OverloadedError) are InternalServerError subclasses.
    if isinstance(exc, anthropic.InternalServerError):
        return LLMErrorKind.UNAVAILABLE
    if isinstance(exc, anthropic.RequestTimeoutError):
        return LLMErrorKind.TIMEOUT
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return LLMErrorKind.AUTH_FAILED
    if isinstance(
        exc,
        anthropic.BadRequestError
        | anthropic.NotFoundError
        | anthropic.UnprocessableEntityError
        | anthropic.ContentTooLargeError,
    ):
        return LLMErrorKind.BAD_REQUEST
    if isinstance(exc, anthropic.APIStatusError | anthropic.APIResponseValidationError):
        return LLMErrorKind.API_ERROR
    # No API key and no signed-in profile: a configuration problem.
    if isinstance(exc, anthropic.CredentialsError):
        return LLMErrorKind.AUTH_FAILED
    return None


class AnthropicProvider:
    name = "anthropic"

    def __init__(
        self,
        *,
        api_key: SecretStr | None,
        model: str,
        effort: str,
        max_tokens: int,
        timeout_seconds: float,
        max_retries: int,
        fallbacks: bool,
        client_options: dict[str, Any] | None = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens
        self.fallbacks = fallbacks
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        # Tests pass a mock HTTP client here.
        self._client_options = client_options or {}
        self._client: anthropic.AsyncAnthropic | None = None
        self.call_budget_seconds = call_budget_seconds(timeout_seconds, max_retries)

    def _get_client(self) -> anthropic.AsyncAnthropic:
        if self._client is None:
            self._client = anthropic.AsyncAnthropic(
                # None lets the SDK resolve credentials itself (ant auth login).
                api_key=self._api_key.get_secret_value() if self._api_key else None,
                timeout=self._timeout,
                max_retries=self._max_retries,
                **self._client_options,
            )
        return self._client

    def request_params(self, request: LLMRequest) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": request.system,
            "messages": [{"role": "user", "content": request.user_content}],
            "output_config": {
                "format": {"type": "json_schema", "schema": output_schema(request.output_model)},
                "effort": self.effort,
            },
        }
        if self.fallbacks:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    async def complete(self, request: LLMRequest) -> LLMResponse:
        client = self._get_client()
        started = time.monotonic()
        try:
            async with asyncio.timeout(self.call_budget_seconds):
                message = await client.beta.messages.create(**self.request_params(request))
        except TimeoutError:
            logger.warning("Anthropic call exceeded its %ss budget", self.call_budget_seconds)
            raise LLMError(LLMErrorKind.TIMEOUT) from None
        except anthropic.AnthropicError as exc:
            kind = classify_error(exc)
            if kind is None:
                raise
            request_id = getattr(exc, "request_id", None)
            # The SDK message can quote the request; only the class and id are logged.
            logger.warning(
                "Anthropic request failed: %s (%s, request_id=%s)",
                kind.value,
                type(exc).__name__,
                request_id,
            )
            raise LLMError(kind, request_id=request_id) from None
        latency_ms = round((time.monotonic() - started) * 1000)
        return self._to_response(message, latency_ms)

    def _to_response(self, message: Any, latency_ms: int) -> LLMResponse:
        text = "".join(block.text for block in message.content if block.type == "text")
        stop_details = getattr(message, "stop_details", None)
        iterations = getattr(message.usage, "iterations", None) or []
        attempts = tuple(
            LLMAttempt(
                kind=item.type,
                model=getattr(item, "model", None),
                input_tokens=item.input_tokens,
                output_tokens=item.output_tokens,
            )
            for item in iterations
        )
        response = LLMResponse(
            text=text,
            stop_reason=message.stop_reason,
            requested_model=self.model,
            model=message.model,
            input_tokens=message.usage.input_tokens,
            output_tokens=message.usage.output_tokens,
            latency_ms=latency_ms,
            request_id=getattr(message, "_request_id", None),
            refusal_category=getattr(stop_details, "category", None),
            attempts=attempts,
        )
        logger.info(
            "Anthropic response: request_id=%s model=%s stop_reason=%s "
            "input_tokens=%s output_tokens=%s latency_ms=%s",
            response.request_id,
            response.model,
            response.stop_reason,
            response.input_tokens,
            response.output_tokens,
            response.latency_ms,
        )
        if response.fallback_used:
            # Declined attempts may be billed by category; logged, not priced (C-3).
            logger.warning(
                "Fallback used: requested %s, answered by %s; attempts=%s",
                self.model,
                response.model,
                [(a.kind, a.model, a.input_tokens, a.output_tokens) for a in attempts],
            )
        return response

    async def retrieve_model(self) -> str:
        """Ask the Models API for ``model`` (used by the manual smoke check)."""
        try:
            info = await self._get_client().models.retrieve(self.model)
        except anthropic.AnthropicError as exc:
            kind = classify_error(exc)
            if kind is None:
                raise
            raise LLMError(kind, request_id=getattr(exc, "request_id", None)) from None
        return f"{info.id} ({info.display_name})"

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None
