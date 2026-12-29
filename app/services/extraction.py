"""Extraction step: turns normalized text into structured data through an LLM.

``LLMExtractor`` builds the prompt, calls the ``LLMProvider`` port once, and
decides what the answer means (stage 7 design, revision 2, C-5):

- ``end_turn`` and valid against the schema: a ``valid`` result.
- ``end_turn`` but invalid (local Pydantic validation): an ``invalid_schema``
  result that keeps the raw text, plus a non-retryable issue.
- ``max_tokens``: an ``invalid_schema`` result with the partial text.
- ``schema_enforcement_failed``: no result; the queue retries.
- ``refusal``, ``model_context_window_exceeded`` or any other stop: no result,
  permanent failure.

The model's answer is never assumed correct: it is parsed and validated here,
on the raw text, with the same Pydantic model whose schema was sent.
"""

import logging
from collections.abc import Callable, Coroutine
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from pydantic import ValidationError

from app.domain.enums import CallKind, ErrorStage, Profile, ValidationStatus
from app.domain.profiles import PROFILES, ProfileDefinition
from app.llm.pricing import estimate_cost_usd
from app.llm.prompts import SourceContext, system_prompt, user_message
from app.llm.provider import LLMError, LLMProvider, LLMRequest, LLMResponse
from app.processing.errors import ProcessingFailure

logger = logging.getLogger(__name__)

MAX_ISSUE_MESSAGE_CHARS = 1000  # processing_errors.message is VARCHAR(1000)


@dataclass(frozen=True, slots=True)
class OutcomeIssue:
    """A non-retryable problem recorded next to a stored (unusable) result."""

    code: str
    stage: ErrorStage
    message: str


@dataclass(frozen=True, slots=True)
class ExtractionOutcome:
    """Everything persisted in ``extraction_results`` for one call."""

    llm_provider: str
    llm_model: str
    schema_version: str
    prompt_version: str
    call_kind: CallKind
    raw_output: str
    data: dict[str, Any] | None
    validation_status: ValidationStatus
    stop_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: int | None = None
    estimated_cost_usd: Decimal | None = None
    issue: OutcomeIssue | None = None


class Extractor(Protocol):
    def extract(
        self, profile: Profile, text: str, context: SourceContext | None = None
    ) -> ExtractionOutcome: ...


def describe_validation_error(error: ValidationError) -> str:
    """Which fields failed and why, without any of the values (they come from the document)."""
    parts = [
        f"{'.'.join(str(part) for part in item['loc']) or '<root>'} ({item['type']})"
        for item in error.errors(include_input=False, include_url=False)
    ]
    message = "The model output does not match the schema: " + "; ".join(parts)
    if len(message) > MAX_ISSUE_MESSAGE_CHARS:
        message = message[: MAX_ISSUE_MESSAGE_CHARS - 3] + "..."
    return message


def _llm_failure(code: str, message: str, *, retryable: bool) -> ProcessingFailure:
    return ProcessingFailure(code, ErrorStage.LLM, message, retryable=retryable)


class LLMExtractor:
    """Synchronous ``Extractor`` over an asynchronous provider.

    ``run`` executes a coroutine to completion; the worker passes the ``run``
    method of its single ``asyncio.Runner``.
    """

    def __init__(
        self,
        provider: LLMProvider,
        run: Callable[[Coroutine[Any, Any, LLMResponse]], LLMResponse],
    ) -> None:
        self.provider = provider
        self.run = run

    def extract(
        self, profile: Profile, text: str, context: SourceContext | None = None
    ) -> ExtractionOutcome:
        definition = PROFILES[profile]
        request = LLMRequest(
            system=system_prompt(profile, definition.prompt_version),
            user_content=user_message(text, context),
            output_model=definition.output_model,
        )
        try:
            response = self.run(self.provider.complete(request))
        except LLMError as exc:
            raise _llm_failure(
                exc.kind.value, _ERROR_MESSAGES[exc.kind.value], retryable=exc.retryable
            ) from None
        return self._interpret(definition, response)

    def _interpret(self, definition: ProfileDefinition, response: LLMResponse) -> ExtractionOutcome:
        stop = response.stop_reason
        if stop == "end_turn":
            try:
                parsed = definition.output_model.model_validate_json(response.text)
            except ValidationError as exc:
                issue = OutcomeIssue(
                    "LLM_LOCAL_VALIDATION_FAILED",
                    ErrorStage.VALIDATION,
                    describe_validation_error(exc),
                )
                return self._outcome(definition, response, None, issue)
            return self._outcome(definition, response, parsed.model_dump(mode="json"), None)
        if stop == "max_tokens":
            issue = OutcomeIssue(
                "LLM_OUTPUT_TRUNCATED",
                ErrorStage.LLM,
                "The model output was cut off at the output token limit.",
            )
            return self._outcome(definition, response, None, issue)
        if stop == "schema_enforcement_failed":
            raise _llm_failure(
                "LLM_SCHEMA_ENFORCEMENT_FAILED",
                "The provider could not enforce the output schema; the request is retried.",
                retryable=True,
            )
        if stop == "refusal":
            category = response.refusal_category or "unspecified"
            raise _llm_failure(
                "LLM_REFUSED",
                f"The model declined to process the document (category: {category}).",
                retryable=False,
            )
        if stop == "model_context_window_exceeded":
            raise _llm_failure(
                "LLM_CONTEXT_EXCEEDED",
                "The document is too long for the model's context window.",
                retryable=False,
            )
        raise _llm_failure(
            "LLM_UNEXPECTED_STOP",
            f"The model stopped for an unexpected reason ({stop}).",
            retryable=False,
        )

    def _outcome(
        self,
        definition: ProfileDefinition,
        response: LLMResponse,
        data: dict[str, Any] | None,
        issue: OutcomeIssue | None,
    ) -> ExtractionOutcome:
        if self.provider.name == "fake":
            cost: Decimal | None = Decimal("0")
        else:
            cost = estimate_cost_usd(response.model, response.input_tokens, response.output_tokens)
        return ExtractionOutcome(
            llm_provider=self.provider.name,
            llm_model=response.model,
            schema_version=definition.schema_version,
            prompt_version=definition.prompt_version,
            call_kind=CallKind.INITIAL,
            raw_output=response.text,
            data=data,
            validation_status=(
                ValidationStatus.VALID if data is not None else ValidationStatus.INVALID_SCHEMA
            ),
            stop_reason=response.stop_reason,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            latency_ms=response.latency_ms,
            estimated_cost_usd=cost,
            issue=issue,
        )


_ERROR_MESSAGES = {
    "LLM_TIMEOUT": "The language model did not answer in time.",
    "LLM_UNAVAILABLE": "The language model service is unavailable.",
    "LLM_RATE_LIMITED": "The language model rate limit was reached.",
    "LLM_AUTH_FAILED": "The language model credentials were rejected (configuration error).",
    "LLM_BAD_REQUEST": "The language model rejected the request.",
    "LLM_API_ERROR": "The language model returned an unexpected error.",
}
