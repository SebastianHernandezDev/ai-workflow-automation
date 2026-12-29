"""The worker builds the provider the settings ask for."""

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.fake_provider import FakeLLMProvider
from app.worker.__main__ import build_provider

BASE = {
    "database_url": SecretStr("postgresql+psycopg://app@localhost/app"),
    "api_key": SecretStr("x" * 32),
}


def test_fake_is_the_default() -> None:
    assert isinstance(build_provider(Settings(_env_file=None, **BASE)), FakeLLMProvider)  # type: ignore[arg-type]


def test_anthropic_provider_uses_the_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("LLM_MODEL", "LLM_EFFORT", "LLM_FALLBACKS"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(
        _env_file=None,
        llm_provider="anthropic",
        anthropic_api_key=SecretStr("sk-ant-test"),
        llm_effort="low",
        **BASE,  # type: ignore[arg-type]
    )
    provider = build_provider(settings)
    assert isinstance(provider, AnthropicProvider)
    assert (provider.model, provider.effort, provider.fallbacks) == ("claude-opus-5-6", "low", True)
    assert provider.call_budget_seconds == 248
