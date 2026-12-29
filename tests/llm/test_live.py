"""L-10: the synthetic invoice with the real provider. Never runs in CI.

    RUN_LLM_TESTS=1 uv run pytest -m llm --no-cov

Uses ANTHROPIC_API_KEY or an ``ant auth login`` session, and LLM_MODEL if set.
"""

import asyncio
import os
from decimal import Decimal
from pathlib import Path

import pytest

from app.domain.enums import Profile, ValidationStatus
from app.processing.normalization import normalize_text
from app.services.extraction import LLMExtractor

ROOT = Path(__file__).resolve().parents[2]

pytestmark = [
    pytest.mark.llm,
    pytest.mark.skipif(
        os.environ.get("RUN_LLM_TESTS") != "1", reason="real API test: set RUN_LLM_TESTS=1"
    ),
]


def test_l10_synthetic_invoice_with_the_real_provider() -> None:
    from scripts.llm_smoke import DEFAULT_DOCUMENT, build_provider

    provider = build_provider()
    text = normalize_text(DEFAULT_DOCUMENT.read_text(encoding="utf-8"))
    with asyncio.Runner() as runner:
        try:
            runner.run(provider.retrieve_model())
            outcome = LLMExtractor(provider, runner.run).extract(Profile.INVOICE, text).final
        finally:
            runner.run(provider.aclose())

    assert outcome.validation_status is ValidationStatus.VALID, outcome.issue
    assert outcome.data is not None
    assert outcome.data["invoice_number"] == "F-2026-0042"
    assert outcome.data["currency"] == "EUR"
    assert Decimal(outcome.data["total"]) == Decimal("1439.90")
    assert Decimal(outcome.data["tax_total"]) == Decimal("249.90")
    assert outcome.llm_provider == "anthropic"
