"""Deterministic provider for tests and for running the system without a key.

Every result it produces is stored with ``llm_provider="fake"``, so it can never
be mistaken for a real extraction.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.llm.provider import LLMRequest, LLMResponse

FAKE_MODEL = "fake-llm-v1"

_EMPTY_PARTY = {"name": None, "tax_id": None, "address": None, "email": None}

# Valid against the v1.0 schemas, and obviously not real data.
CANNED_OUTPUTS: dict[str, dict[str, Any]] = {
    "InvoiceExtraction": {
        "document_kind": "other",
        "invoice_number": None,
        "referenced_invoice_number": None,
        "issue_date": None,
        "due_date": None,
        "currency": None,
        "supplier": _EMPTY_PARTY,
        "customer": _EMPTY_PARTY,
        "line_items": [],
        "line_amounts_include_tax": None,
        "subtotal": None,
        "global_discount": None,
        "tax_total": None,
        "withholding_total": None,
        "total": None,
    },
    "CustomerMessageExtraction": {
        "language": None,
        "intent": "other",
        "urgency": "low",
        "sentiment": "neutral",
        "customer": {"name": None, "email": None, "phone": None, "customer_id": None},
        "references": [],
        "products": [],
        "summary": "Fake extraction: no language model was called.",
        "suggested_action": "no_action",
    },
}


def fake_response(
    text: str,
    *,
    stop_reason: str | None = "end_turn",
    model: str = FAKE_MODEL,
    input_tokens: int = 0,
    output_tokens: int = 0,
    **extra: Any,
) -> LLMResponse:
    return LLMResponse(
        text=text,
        stop_reason=stop_reason,
        requested_model=extra.pop("requested_model", model),
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        latency_ms=0,
        **extra,
    )


def canned_response(request: LLMRequest) -> LLMResponse:
    return fake_response(json.dumps(CANNED_OUTPUTS[request.output_model.__name__]))


@dataclass
class FakeLLMProvider:
    """Answers with ``responder`` (canned valid JSON by default).

    ``failures`` makes the next calls raise, one exception per call, and
    ``responses`` makes them return a given answer; both are consumed first.
    """

    responder: Callable[[LLMRequest], LLMResponse] = canned_response
    failures: list[Exception] = field(default_factory=list)
    responses: list[LLMResponse] = field(default_factory=list)
    requests: list[LLMRequest] = field(default_factory=list)
    name: str = "fake"
    model: str = FAKE_MODEL

    @property
    def calls(self) -> int:
        return len(self.requests)

    async def complete(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        if self.failures:
            raise self.failures.pop(0)
        if self.responses:
            return self.responses.pop(0)
        return self.responder(request)

    async def aclose(self) -> None:
        return None
