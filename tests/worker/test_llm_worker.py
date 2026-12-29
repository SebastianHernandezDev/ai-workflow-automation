"""L-01, L-03 and L-04 through the queue: what each kind of answer leaves in PostgreSQL."""

import asyncio
from collections.abc import Callable

from sqlalchemy.orm import Session, sessionmaker

from app.domain.enums import (
    CallKind,
    DocumentStatus,
    ErrorStage,
    JobStatus,
    Profile,
    ValidationStatus,
)
from app.llm.fake_provider import FakeLLMProvider, fake_response
from app.services.extraction import LLMExtractor
from app.services.ingestion import IngestionResult
from app.services.pipeline import Pipeline
from app.worker.runner import Worker
from tests.llm.mock_api import MockAPI, error_body, json_response
from tests.llm.samples import as_json, invoice
from tests.worker.test_worker import QueueFactory, state

Submit = Callable[..., IngestionResult]
# Contains the identifiers of the sample invoice, so INV_VALUE_NOT_IN_SOURCE stays quiet.
INVOICE_TEXT = b"Example Supplies SL, NIF B12345678\nInvoice F-2026-0042\nTotal: 1493.75 EUR"


def test_l01_invoice_reaches_completed_with_validated_data(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_file: Submit,
    session_factory: sessionmaker[Session],
) -> None:
    fake_provider.responses.append(fake_response(as_json(invoice())))
    document_id = submit_file(INVOICE_TEXT).document.id

    worker.run_once()

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.COMPLETED
    [result] = s.results
    assert result.validation_status is ValidationStatus.VALID
    assert result.llm_provider == "fake" and result.schema_version == "1.0"
    assert result.prompt_version == "v1" and result.stop_reason == "end_turn"
    assert result.data is not None and result.data["total"] == "1493.75"  # L-09
    assert result.data["line_items"][0]["unit_price"] == "0.0049"
    assert s.errors == []
    # The prompt carried the normalized text between the delimiters.
    assert "Invoice F-2026-0042" in fake_provider.requests[0].user_content


def test_l01_message_prompt_carries_its_metadata(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    document_id = submit_message("Where is my order A-1001?").document.id

    worker.run_once()

    assert state(session_factory, document_id).document.status is DocumentStatus.COMPLETED
    content = fake_provider.requests[0].user_content
    assert "sender: customer@example.com" in content and "subject: Order" in content
    assert "received_at: 20" in content


def test_v02_repair_that_fails_again_ends_failed(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_file: Submit,
    session_factory: sessionmaker[Session],
) -> None:
    """V-02: two invalid answers give two invalid_schema results and a failed document."""
    first = fake_response(as_json(invoice(currency="XYZ")))
    second = fake_response(as_json(invoice(currency="ABC")))
    fake_provider.responses += [first, second]
    document_id = submit_file(INVOICE_TEXT).document.id

    worker.run_once()

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.FAILED
    initial, repair = sorted(s.results, key=lambda r: r.id)
    assert [r.call_kind for r in (initial, repair)] == [CallKind.INITIAL, CallKind.REPAIR]
    assert {r.validation_status for r in s.results} == {ValidationStatus.INVALID_SCHEMA}
    assert (initial.raw_output, repair.raw_output) == (first.text, second.text)
    assert repair.prompt_version == "v1/repair_v1"
    assert s.document.current_result_id == repair.id
    assert [(e.error_code, e.stage, e.retryable) for e in s.errors] == [
        ("LLM_LOCAL_VALIDATION_FAILED", ErrorStage.VALIDATION, False)
    ]
    assert s.errors[0].details["result_id"] == str(repair.id)
    assert s.jobs[0].status is JobStatus.FAILED and s.jobs[0].attempts == 1
    assert fake_provider.calls == 2
    assert worker.run_once() is False  # not retried


def test_v03_truncated_output_is_not_repaired(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_file: Submit,
    session_factory: sessionmaker[Session],
) -> None:
    """V-03: max_tokens gives one result, no repair call and a failed document."""
    response = fake_response('{"document_kind": "inv', stop_reason="max_tokens")
    fake_provider.responses.append(response)
    document_id = submit_file(INVOICE_TEXT).document.id

    worker.run_once()

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.FAILED
    [result] = s.results
    assert result.validation_status is ValidationStatus.INVALID_SCHEMA and result.data is None
    assert result.raw_output == response.text
    assert s.document.current_result_id == result.id
    assert [(e.error_code, e.stage) for e in s.errors] == [("LLM_OUTPUT_TRUNCATED", ErrorStage.LLM)]
    assert fake_provider.calls == 1


def test_l03_schema_enforcement_failure_is_retried_by_the_queue(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_file: Submit,
    session_factory: sessionmaker[Session],
) -> None:
    fake_provider.responses += [
        fake_response("", stop_reason="schema_enforcement_failed"),
        fake_response(as_json(invoice())),
    ]
    document_id = submit_file(INVOICE_TEXT).document.id

    worker.run_once()
    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.QUEUED and s.results == []
    worker.run_once()

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.COMPLETED
    assert [e.error_code for e in s.errors] == ["LLM_SCHEMA_ENFORCEMENT_FAILED"]
    assert s.jobs[0].attempts == 2


def test_l03_refusal_fails_without_retry(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_file: Submit,
    session_factory: sessionmaker[Session],
) -> None:
    fake_provider.responses.append(fake_response("", stop_reason="refusal", refusal_category="bio"))
    document_id = submit_file(INVOICE_TEXT).document.id

    worker.run_once()

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.FAILED and s.results == []
    assert [(e.error_code, e.retryable) for e in s.errors] == [("LLM_REFUSED", False)]
    assert worker.run_once() is False


def test_l04_api_calls_per_document_are_bounded(
    make_queue: QueueFactory,
    pipeline: Pipeline,
    runner: asyncio.Runner,
    submit_file: Submit,
    session_factory: sessionmaker[Session],
) -> None:
    """A persistent 429: 2 HTTP requests per queue attempt, 3 attempts, 6 in total."""
    api = MockAPI(lambda _r: json_response(429, error_body(429), **{"retry-after-ms": "1"}))
    provider = api.provider(max_retries=1)
    pipeline.extractor = LLMExtractor(provider, runner.run)
    worker = Worker(make_queue("worker-a"), pipeline, poll_interval_seconds=0.01)
    document_id = submit_file(INVOICE_TEXT).document.id

    for _ in range(3):
        assert worker.run_once() is True
    assert worker.run_once() is False
    runner.run(provider.aclose())

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.FAILED
    assert [(e.error_code, e.retryable) for e in s.errors] == [("LLM_RATE_LIMITED", True)] * 3
    assert len(api.requests) == 6


def test_l04_transient_errors_retry_then_complete(
    make_queue: QueueFactory,
    pipeline: Pipeline,
    runner: asyncio.Runner,
    submit_file: Submit,
    session_factory: sessionmaker[Session],
) -> None:
    """429 and 500 on the first two queue attempts; the third completes the document."""
    answers = iter(
        [
            json_response(429, error_body(429)),
            json_response(500, error_body(500)),
            json_response(
                200,
                {
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": "claude-opus-5-6",
                    "content": [{"type": "text", "text": as_json(invoice())}],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 412, "output_tokens": 264},
                },
            ),
        ]
    )
    api = MockAPI(lambda _r: next(answers))
    provider = api.provider(max_retries=0)
    pipeline.extractor = LLMExtractor(provider, runner.run)
    worker = Worker(make_queue("worker-a"), pipeline, poll_interval_seconds=0.01)
    document_id = submit_file(INVOICE_TEXT, Profile.INVOICE).document.id

    for _ in range(3):
        worker.run_once()
    runner.run(provider.aclose())

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.COMPLETED
    assert [e.error_code for e in s.errors] == ["LLM_RATE_LIMITED", "LLM_UNAVAILABLE"]
    [result] = s.results
    assert result.llm_provider == "anthropic" and result.llm_model == "claude-opus-5-6"
    assert (result.input_tokens, result.output_tokens) == (412, 264)
    assert str(result.estimated_cost_usd) == "0.006928"
    assert len(api.requests) == 3
