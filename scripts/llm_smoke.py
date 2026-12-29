"""Manual check with the real provider (test L-10). It costs money: run it yourself.

    uv run python scripts/llm_smoke.py [path/to/document.txt] [invoice|customer_message]

Credentials: ANTHROPIC_API_KEY, or a Console sign-in made with ``ant auth login``.
LLM_MODEL, LLM_EFFORT, LLM_MAX_TOKENS, LLM_TIMEOUT_SECONDS, LLM_SDK_MAX_RETRIES
and LLM_FALLBACKS are read like the worker reads them. The database is not used.

It first asks the Models API whether LLM_MODEL exists for your account, then
extracts the document with the same LLMExtractor the worker uses (including
the repair attempt) and prints each call, the validated data and the business
rule findings of stage 8.
"""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from pydantic import SecretStr

from app.core.config import Settings
from app.domain.enums import Profile
from app.llm.anthropic_provider import AnthropicProvider
from app.processing.normalization import normalize_text
from app.services.extraction import LLMExtractor
from app.services.validation import ValidationService

DEFAULT_DOCUMENT = Path(__file__).parent / "samples" / "invoice_synthetic.txt"


def _setting(name: str) -> str:
    default = Settings.model_fields[name].default
    return os.environ.get(name.upper(), str(default))


def build_provider() -> AnthropicProvider:
    key = os.environ.get("ANTHROPIC_API_KEY") or None
    return AnthropicProvider(
        api_key=SecretStr(key) if key else None,  # None: the SDK uses `ant auth login`
        model=_setting("llm_model"),
        effort=_setting("llm_effort"),
        max_tokens=int(_setting("llm_max_tokens")),
        timeout_seconds=float(_setting("llm_timeout_seconds")),
        max_retries=int(_setting("llm_sdk_max_retries")),
        fallbacks=_setting("llm_fallbacks").lower() in ("1", "true", "yes"),
    )


def main() -> int:
    document = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_DOCUMENT
    profile = Profile(sys.argv[2]) if len(sys.argv) > 2 else Profile.INVOICE
    text = normalize_text(document.read_text(encoding="utf-8"))
    provider = build_provider()
    with asyncio.Runner() as runner:
        try:
            model = runner.run(provider.retrieve_model())
            print(f"Model available: {model}")
            run = LLMExtractor(provider, runner.run).extract(profile, text)
        finally:
            runner.run(provider.aclose())
    for outcome in run.outcomes:
        print(f"[{outcome.call_kind.value}] status: {outcome.validation_status.value}")
        print(f"  Answered by: {outcome.llm_model} (stop_reason={outcome.stop_reason})")
        print(f"  Tokens: {outcome.input_tokens} in, {outcome.output_tokens} out")
        print(f"  Estimated cost (USD): {outcome.estimated_cost_usd}")
        print(f"  Latency: {outcome.latency_ms} ms")
        if outcome.issue is not None:
            print(f"  Issue: {outcome.issue.code}: {outcome.issue.message}")
    final = run.final
    if final.data is None:
        print(final.raw_output)
        return 1
    print(json.dumps(final.data, indent=2, ensure_ascii=False))
    service = ValidationService()
    report = service.validate(profile, final.data, service.context(text, datetime.now(UTC).date()))
    print(f"Business rules: {report.status.value}")
    for issue in report.issues:
        print(f"  {issue.severity.value} {issue.code} ({issue.field_path}): {issue.message}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
