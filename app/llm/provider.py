"""The ``LLMProvider`` port: a neutral request and response, and typed errors.

The provider sends one request and reports what came back, without judging it.
Interpreting the stop reason and validating the output against the schema is
the extractor's job (``app.services.extraction``), so that logic is the same
for every provider.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel

# Longest wait of the Anthropic SDK between two retries when the API sends no
# retry-after header. The adapter enforces this bound (see call_budget_seconds).
SDK_MAX_RETRY_DELAY_SECONDS = 8.0


def call_budget_seconds(timeout_seconds: float, max_retries: int) -> float:
    """Hard limit for one provider call: (R + 1) x T + R x 8 seconds (design C-4)."""
    return (max_retries + 1) * timeout_seconds + max_retries * SDK_MAX_RETRY_DELAY_SECONDS


@dataclass(frozen=True, slots=True)
class LLMRequest:
    system: str
    user_content: str
    # The answer must follow this model's JSON Schema. Each adapter converts it
    # to its provider's dialect; validation stays with the caller.
    output_model: type[BaseModel]


@dataclass(frozen=True, slots=True)
class LLMAttempt:
    """One model run inside a request (a declined attempt or the one that answered)."""

    kind: str
    model: str | None
    input_tokens: int
    output_tokens: int


@dataclass(frozen=True, slots=True)
class LLMResponse:
    # Text blocks joined; kept even when it fails validation.
    text: str
    # Provider-neutral values: end_turn, max_tokens, refusal,
    # schema_enforcement_failed, model_context_window_exceeded, or other.
    stop_reason: str | None
    requested_model: str
    # The model that produced the answer, which differs after a fallback.
    model: str
    # Tokens of the attempt that produced the answer.
    input_tokens: int
    output_tokens: int
    latency_ms: int
    request_id: str | None = None
    refusal_category: str | None = None
    attempts: tuple[LLMAttempt, ...] = field(default_factory=tuple)

    @property
    def fallback_used(self) -> bool:
        return any(attempt.kind == "fallback_message" for attempt in self.attempts)


class LLMErrorKind(StrEnum):
    TIMEOUT = "LLM_TIMEOUT"
    UNAVAILABLE = "LLM_UNAVAILABLE"
    RATE_LIMITED = "LLM_RATE_LIMITED"
    AUTH_FAILED = "LLM_AUTH_FAILED"
    BAD_REQUEST = "LLM_BAD_REQUEST"
    API_ERROR = "LLM_API_ERROR"


RETRYABLE_KINDS = frozenset(
    {LLMErrorKind.TIMEOUT, LLMErrorKind.UNAVAILABLE, LLMErrorKind.RATE_LIMITED}
)


class LLMError(Exception):
    """A request that got no usable HTTP answer, after the SDK's own retries."""

    def __init__(self, kind: LLMErrorKind, *, request_id: str | None = None) -> None:
        super().__init__(kind.value)
        self.kind = kind
        self.request_id = request_id

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE_KINDS


class LLMProvider(Protocol):
    name: str
    model: str

    async def complete(self, request: LLMRequest) -> LLMResponse: ...

    async def aclose(self) -> None: ...
