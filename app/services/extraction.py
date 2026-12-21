"""Extraction step: turns normalized text into structured data.

Stage 6 only has ``FakeExtractor``. Stage 7 adds an extractor built on the
``LLMProvider`` port; the worker picks one through the EXTRACTOR setting.
"""

import json
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Protocol

from app.domain.enums import CallKind, Profile, ValidationStatus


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


class Extractor(Protocol):
    def extract(self, profile: Profile, text: str) -> ExtractionOutcome: ...


FAKE_DATA: dict[Profile, dict[str, Any]] = {
    Profile.INVOICE: {"note": "Fake extraction: no language model was called."},
    Profile.CUSTOMER_MESSAGE: {"note": "Fake extraction: no language model was called."},
}


@dataclass
class FakeExtractor:
    """Deterministic stand-in, clearly marked as ``fake`` in every stored result.

    ``failures`` lets tests make the next calls raise, one exception per call.
    """

    failures: list[Exception] = field(default_factory=list)
    calls: int = 0

    def extract(self, profile: Profile, text: str) -> ExtractionOutcome:
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        data = FAKE_DATA[profile]
        return ExtractionOutcome(
            llm_provider="fake",
            llm_model="fake-extractor-v1",
            schema_version="0",
            prompt_version="0",
            call_kind=CallKind.INITIAL,
            raw_output=json.dumps(data),
            data=data,
            validation_status=ValidationStatus.VALID,
            stop_reason="end_turn",
            input_tokens=0,
            output_tokens=0,
            latency_ms=0,
            estimated_cost_usd=Decimal("0"),
        )
