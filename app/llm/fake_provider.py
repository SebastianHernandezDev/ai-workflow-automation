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

# Demo invoice: the extraction of scripts/samples/invoice_synthetic.txt, a
# synthetic document. Run against that file, a demo reaches ``completed``;
# against any other invoice, the rules report the identifiers that do not
# appear in it (INV_VALUE_NOT_IN_SOURCE) and the document goes to review.
DEMO_INVOICE: dict[str, Any] = {
    "document_kind": "invoice",
    "invoice_number": "F-2026-0042",
    "referenced_invoice_number": None,
    "issue_date": "2026-03-03",
    "due_date": "2026-04-02",
    "currency": "EUR",
    "supplier": {
        "name": "Ejemplo Servicios Digitales SL",
        "tax_id": "B00000000",
        "address": "Calle Inventada 12, 28000 Madrid",
        "email": "facturacion@ejemplo.invalid",
    },
    "customer": {
        "name": "Cliente de Prueba SA",
        "tax_id": "A00000000",
        "address": "Avenida Ficticia 5, 08000 Barcelona",
        "email": None,
    },
    "line_items": [
        {
            "description": "Desarrollo backend (horas)",
            "quantity": "10",
            "unit_price": "95.00",
            "amount": "950.00",
            "tax_rate": "21",
        },
        {
            "description": "Revisión de arquitectura",
            "quantity": "2",
            "unit_price": "120.00",
            "amount": "240.00",
            "tax_rate": "21",
        },
    ],
    "line_amounts_include_tax": False,
    "subtotal": "1190.00",
    "global_discount": None,
    "tax_total": "249.90",
    "withholding_total": None,
    "total": "1439.90",
}

# Valid against the v1.0 schemas, synthetic and never real data: every result
# is stored with llm_provider="fake" and llm_model="fake-llm-v1".
CANNED_OUTPUTS: dict[str, dict[str, Any]] = {
    "InvoiceExtraction": DEMO_INVOICE,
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
