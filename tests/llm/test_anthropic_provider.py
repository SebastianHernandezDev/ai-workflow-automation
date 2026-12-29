"""L-02, L-04 (adapter part) and L-12: the Anthropic adapter against a mock API."""

import asyncio
from typing import Any

import httpx2
import pytest

from app.domain.enums import Profile
from app.llm.anthropic_provider import FALLBACK_BETA, output_schema
from app.llm.provider import LLMError, LLMErrorKind, LLMRequest, LLMResponse
from app.schemas.extraction import InvoiceExtraction
from tests.llm.mock_api import MockAPI, error_body, json_response, message_body
from tests.llm.samples import as_json, invoice

REQUEST = LLMRequest(
    system="system prompt",
    user_content="<document>\nx\n</document>",
    output_model=InvoiceExtraction,
)


def complete(api: MockAPI, **overrides: Any) -> LLMResponse:
    provider = api.provider(**overrides)

    async def call() -> LLMResponse:
        try:
            return await provider.complete(REQUEST)
        finally:
            await provider.aclose()

    return asyncio.run(call())


def ok(_request: httpx2.Request) -> httpx2.Response:
    return json_response(200, message_body(as_json(invoice())))


def test_l02_request_shape() -> None:
    api = MockAPI(ok)
    response = complete(api)

    [request] = api.requests
    body = api.bodies[0]
    assert request.url.path == "/v1/messages"
    # SDK 2.25 sends the API key as a bearer token.
    assert request.headers["authorization"] == "Bearer sk-ant-test-not-a-real-key"
    assert FALLBACK_BETA in request.headers["anthropic-beta"]
    assert body["model"] == "claude-opus-5-6"
    assert body["max_tokens"] == 16_000
    assert body["system"] == "system prompt"
    assert body["messages"] == [{"role": "user", "content": REQUEST.user_content}]
    assert body["output_config"] == {
        "format": {"type": "json_schema", "schema": output_schema(InvoiceExtraction)},
        "effort": "medium",
    }
    assert body["fallbacks"] == "default"
    for forbidden in ("temperature", "top_p", "top_k", "thinking", "tools"):
        assert forbidden not in body
    assert response.text == as_json(invoice())
    assert response.request_id == "req_test"
    assert (response.input_tokens, response.output_tokens) == (100, 50)


def test_l02_fallbacks_can_be_turned_off() -> None:
    api = MockAPI(ok)
    complete(api, fallbacks=False)
    assert "fallbacks" not in api.bodies[0]
    assert FALLBACK_BETA not in api.requests[0].headers.get("anthropic-beta", "")


def test_l02_fallback_answer_reports_the_model_that_answered() -> None:
    def fallback(_request: httpx2.Request) -> httpx2.Response:
        body = message_body(as_json(invoice()), model="claude-opus-5-5", input_tokens=412)
        body["content"] = [
            {
                "type": "fallback",
                "from": {"model": "claude-opus-5-6"},
                "to": {"model": "claude-opus-5-5"},
            },
            *body["content"],
        ]
        body["usage"]["iterations"] = [
            {
                "type": "message",
                "model": "claude-opus-5-6",
                "input_tokens": 535,
                "output_tokens": 0,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
            },
            {
                "type": "fallback_message",
                "model": "claude-opus-5-5",
                "input_tokens": 412,
                "output_tokens": 50,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
            },
        ]
        return json_response(200, body)

    response = complete(MockAPI(fallback))
    assert response.model == "claude-opus-5-5"
    assert response.requested_model == "claude-opus-5-6"
    assert response.fallback_used
    assert response.text == as_json(invoice())  # the fallback block is not text
    assert response.input_tokens == 412
    assert [(a.kind, a.model) for a in response.attempts] == [
        ("message", "claude-opus-5-6"),
        ("fallback_message", "claude-opus-5-5"),
    ]


def test_l02_refusal_category_and_stop_reasons_pass_through() -> None:
    def refusal(_request: httpx2.Request) -> httpx2.Response:
        body = message_body(
            "",
            stop_reason="refusal",
            stop_details={"type": "refusal", "category": "cyber", "explanation": None},
        )
        body["content"] = []
        return json_response(200, body)

    response = complete(MockAPI(refusal))
    assert response.stop_reason == "refusal"
    assert response.refusal_category == "cyber"
    assert response.text == ""


@pytest.mark.parametrize("stop", ["schema_enforcement_failed", "max_tokens"])
def test_l02_raw_text_is_kept_whatever_the_stop(stop: str) -> None:
    api = MockAPI(lambda _r: json_response(200, message_body('{"partial": ', stop_reason=stop)))
    response = complete(api)
    assert (response.stop_reason, response.text) == (stop, '{"partial": ')


# --- L-12: error classification by typed SDK exception -----------------------


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (400, LLMErrorKind.BAD_REQUEST),
        (401, LLMErrorKind.AUTH_FAILED),
        (403, LLMErrorKind.AUTH_FAILED),
        (404, LLMErrorKind.BAD_REQUEST),
        (408, LLMErrorKind.TIMEOUT),
        (413, LLMErrorKind.BAD_REQUEST),
        (422, LLMErrorKind.BAD_REQUEST),
        (429, LLMErrorKind.RATE_LIMITED),
        (500, LLMErrorKind.UNAVAILABLE),
        (503, LLMErrorKind.UNAVAILABLE),
        (529, LLMErrorKind.UNAVAILABLE),
        (402, LLMErrorKind.API_ERROR),
    ],
)
def test_l12_http_errors(status: int, kind: LLMErrorKind) -> None:
    api = MockAPI(lambda _r: json_response(status, error_body(status)))
    with pytest.raises(LLMError) as caught:
        complete(api)
    assert caught.value.kind is kind
    assert caught.value.request_id == "req_test"
    assert len(api.requests) == 1  # max_retries=0 here


@pytest.mark.parametrize(
    ("exception", "kind"),
    [
        (httpx2.ConnectError("refused"), LLMErrorKind.UNAVAILABLE),
        (httpx2.ReadTimeout("slow"), LLMErrorKind.TIMEOUT),
    ],
)
def test_l12_transport_errors(exception: Exception, kind: LLMErrorKind) -> None:
    def fail(_request: httpx2.Request) -> httpx2.Response:
        raise exception

    with pytest.raises(LLMError) as caught:
        complete(MockAPI(fail))
    assert caught.value.kind is kind
    assert caught.value.retryable


def test_l12_error_does_not_leak_the_request(caplog: pytest.LogCaptureFixture) -> None:
    api = MockAPI(lambda _r: json_response(400, error_body(400)))
    with pytest.raises(LLMError) as caught:
        complete(api)
    assert "document" not in str(caught.value) and "document" not in caplog.text
    assert caught.value.__cause__ is None


# --- L-04, adapter part: retries are bounded ---------------------------------


def test_l04_sdk_makes_at_most_two_requests_per_call() -> None:
    api = MockAPI(lambda _r: json_response(429, error_body(429), **{"retry-after-ms": "1"}))
    with pytest.raises(LLMError) as caught:
        complete(api, max_retries=1)
    assert caught.value.kind is LLMErrorKind.RATE_LIMITED
    assert len(api.requests) == 2


def test_l04_sdk_retry_then_success() -> None:
    answers = iter([json_response(529, error_body(529), **{"retry-after-ms": "1"}), ok(None)])  # type: ignore[arg-type]
    api = MockAPI(lambda _r: next(answers))
    assert complete(api, max_retries=1).stop_reason == "end_turn"
    assert len(api.requests) == 2


def test_l04_long_retry_after_cannot_exceed_the_call_budget() -> None:
    # The SDK obeys retry-after with no upper bound; the adapter's deadline stops it.
    api = MockAPI(lambda _r: json_response(429, error_body(429), **{"retry-after": "3600"}))
    provider = api.provider(max_retries=1)
    provider.call_budget_seconds = 0.3

    async def call() -> None:
        try:
            await provider.complete(REQUEST)
        finally:
            await provider.aclose()

    with pytest.raises(LLMError) as caught:
        asyncio.run(call())
    assert caught.value.kind is LLMErrorKind.TIMEOUT and caught.value.retryable
    assert len(api.requests) == 1


def test_call_budget_matches_the_design_formula() -> None:
    provider = MockAPI(ok).provider(timeout_seconds=120, max_retries=1)
    assert provider.call_budget_seconds == 2 * 120 + 8


def test_profile_schema_is_the_one_sent() -> None:
    assert output_schema(InvoiceExtraction)["additionalProperties"] is False
    assert Profile.INVOICE.value == "invoice"
