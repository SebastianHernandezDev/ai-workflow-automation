"""L-03 and L-07: how LLMExtractor interprets each kind of answer (design C-5)."""

import asyncio
from collections.abc import Iterator
from decimal import Decimal

import pytest

from app.domain.enums import ErrorStage, Profile, ValidationStatus
from app.llm.fake_provider import FakeLLMProvider, fake_response
from app.llm.provider import LLMError, LLMErrorKind, LLMResponse
from app.processing.errors import ProcessingFailure
from app.schemas.extraction import InvoiceExtraction
from app.services.extraction import ExtractionOutcome, LLMExtractor
from tests.llm.samples import as_json, invoice

SENSITIVE = "IBAN ES9121000418450200051332"


@pytest.fixture
def runner() -> Iterator[asyncio.Runner]:
    with asyncio.Runner() as event_loop_runner:
        yield event_loop_runner


class PricedFake(FakeLLMProvider):
    """A fake that is priced like a real provider (L-07)."""

    def __init__(self) -> None:
        super().__init__(name="anthropic", model="claude-opus-5-6")


def extract(
    runner: asyncio.Runner, response: LLMResponse | Exception, *, priced: bool = False
) -> tuple[ExtractionOutcome, FakeLLMProvider]:
    provider = PricedFake() if priced else FakeLLMProvider()
    if isinstance(response, Exception):
        provider.failures.append(response)
    else:
        provider.responses.append(response)
    run = LLMExtractor(provider, runner.run).extract(Profile.INVOICE, "Invoice text")
    # The first call; repair attempts are covered in tests/llm/test_repair.py.
    return run.outcomes[0], provider


def test_l03_end_turn_valid(runner: asyncio.Runner) -> None:
    outcome, provider = extract(runner, fake_response(as_json(invoice())))
    assert outcome.validation_status is ValidationStatus.VALID
    assert outcome.data is not None and outcome.data["total"] == "1493.75"
    assert outcome.issue is None
    assert outcome.schema_version == "1.0" and outcome.prompt_version == "v1"
    request = provider.requests[0]
    assert request.output_model is InvoiceExtraction
    assert request.user_content.startswith("<document>")


def test_l03_local_validation_failure_keeps_the_raw_text(runner: asyncio.Runner) -> None:
    raw = as_json(invoice(currency="XYZ", supplier={"name": SENSITIVE}))
    outcome, _ = extract(runner, fake_response(raw))
    assert outcome.validation_status is ValidationStatus.INVALID_SCHEMA
    assert outcome.data is None
    assert outcome.raw_output == raw  # nothing lost
    assert outcome.issue is not None
    assert outcome.issue.code == "LLM_LOCAL_VALIDATION_FAILED"
    assert outcome.issue.stage is ErrorStage.VALIDATION
    assert "currency" in outcome.issue.message and "supplier" in outcome.issue.message
    assert "XYZ" not in outcome.issue.message and SENSITIVE not in outcome.issue.message


def test_l03_invalid_json_is_a_local_validation_failure(runner: asyncio.Runner) -> None:
    outcome, _ = extract(runner, fake_response('{"document_kind": "invoice", '))
    assert outcome.validation_status is ValidationStatus.INVALID_SCHEMA
    assert outcome.raw_output == '{"document_kind": "invoice", '
    assert outcome.issue is not None and outcome.issue.code == "LLM_LOCAL_VALIDATION_FAILED"


def test_l03_truncated_output_is_stored_for_review(runner: asyncio.Runner) -> None:
    outcome, _ = extract(runner, fake_response('{"document_kind": "inv', stop_reason="max_tokens"))
    assert outcome.validation_status is ValidationStatus.INVALID_SCHEMA
    assert outcome.raw_output == '{"document_kind": "inv'
    assert outcome.stop_reason == "max_tokens"
    assert outcome.issue is not None and outcome.issue.code == "LLM_OUTPUT_TRUNCATED"


@pytest.mark.parametrize(
    ("stop_reason", "code", "retryable"),
    [
        ("schema_enforcement_failed", "LLM_SCHEMA_ENFORCEMENT_FAILED", True),
        ("refusal", "LLM_REFUSED", False),
        ("model_context_window_exceeded", "LLM_CONTEXT_EXCEEDED", False),
        ("tool_use", "LLM_UNEXPECTED_STOP", False),
        ("pause_turn", "LLM_UNEXPECTED_STOP", False),
        (None, "LLM_UNEXPECTED_STOP", False),
    ],
)
def test_l03_stops_without_a_result(
    runner: asyncio.Runner, stop_reason: str | None, code: str, retryable: bool
) -> None:
    with pytest.raises(ProcessingFailure) as caught:
        extract(runner, fake_response(as_json(invoice()), stop_reason=stop_reason))
    assert (caught.value.code, caught.value.retryable, caught.value.stage) == (
        code,
        retryable,
        ErrorStage.LLM,
    )


def test_l03_refusal_reports_the_category(runner: asyncio.Runner) -> None:
    response = fake_response("", stop_reason="refusal", refusal_category="cyber")
    with pytest.raises(ProcessingFailure, match="category: cyber"):
        extract(runner, response)


@pytest.mark.parametrize("kind", list(LLMErrorKind))
def test_l03_provider_errors_keep_their_classification(
    runner: asyncio.Runner, kind: LLMErrorKind
) -> None:
    with pytest.raises(ProcessingFailure) as caught:
        extract(runner, LLMError(kind, request_id="req_1"))
    assert caught.value.code == kind.value
    assert caught.value.retryable is (
        kind in {LLMErrorKind.TIMEOUT, LLMErrorKind.UNAVAILABLE, LLMErrorKind.RATE_LIMITED}
    )


def test_l07_outcome_records_model_tokens_latency_and_cost(runner: asyncio.Runner) -> None:
    response = fake_response(
        as_json(invoice()),
        model="claude-opus-5-6",
        input_tokens=412,
        output_tokens=264,
    )
    outcome, _ = extract(runner, response, priced=True)
    assert outcome.llm_provider == "anthropic" and outcome.llm_model == "claude-opus-5-6"
    assert (outcome.input_tokens, outcome.output_tokens) == (412, 264)
    assert outcome.estimated_cost_usd == Decimal("0.006928")
    assert outcome.latency_ms == 0


def test_l07_fallback_answer_is_priced_with_the_fallback_model(runner: asyncio.Runner) -> None:
    response = fake_response(
        as_json(invoice()),
        model="claude-opus-4-8",
        requested_model="claude-opus-5-6",
        input_tokens=1_000_000,
        output_tokens=0,
    )
    outcome, _ = extract(runner, response, priced=True)
    assert outcome.llm_model == "claude-opus-4-8"
    assert outcome.estimated_cost_usd == Decimal("5.000000")


def test_l07_unknown_model_price_is_stored_as_unknown(runner: asyncio.Runner) -> None:
    response = fake_response(as_json(invoice()), model="claude-new-model", output_tokens=10)
    outcome, _ = extract(runner, response, priced=True)
    assert outcome.estimated_cost_usd is None


def test_fake_provider_results_are_marked_fake(runner: asyncio.Runner) -> None:
    outcome = (
        LLMExtractor(FakeLLMProvider(), runner.run).extract(Profile.CUSTOMER_MESSAGE, "hi").final
    )
    assert outcome.llm_provider == "fake" and outcome.llm_model == "fake-llm-v1"
    assert outcome.validation_status is ValidationStatus.VALID
