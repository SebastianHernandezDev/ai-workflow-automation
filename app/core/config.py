"""Application settings, read once from environment variables (and ``.env`` locally).

Secrets are ``SecretStr``: they print as ``'**********'`` in ``repr``, logs and
tracebacks, and validation errors never echo the raw input
(``hide_input_in_errors``), so a malformed URL cannot leak its password.
"""

import os
import socket
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.llm.provider import call_budget_seconds

MIB = 1024 * 1024
DATABASE_URL_PREFIX = "postgresql+psycopg://"
# The stage 8 repair attempt is a second call with the same limits.
LLM_CALLS_PER_ATTEMPT = 2
# Models with no server-side fallback: there LLM_FALLBACKS must be false.
MODELS_WITHOUT_FALLBACKS = frozenset({"claude-haiku-5-5", "claude-haiku-4-5"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    database_url: SecretStr
    # Clients send it in the X-API-Key header. Generate one with:
    #   python -c "import secrets; print(secrets.token_urlsafe(32))"
    api_key: SecretStr = Field(min_length=32)
    app_env: Literal["local", "test", "production"] = "local"
    # Required by the worker when LLM_PROVIDER=anthropic.
    anthropic_api_key: SecretStr | None = None
    # Maximum size of an uploaded file or of a message body.
    max_upload_bytes: int = Field(default=10 * MIB, ge=1, le=20 * MIB)
    # Root directory for original uploaded files (local storage).
    storage_dir: Path = Path("storage")

    # --- LLM (stage 7) ---
    # "fake" answers with canned data and needs no key; results say llm_provider=fake.
    llm_provider: Literal["fake", "anthropic"] = "fake"
    llm_model: str = Field(default="claude-opus-5-6", min_length=1, max_length=128)
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    # Thinking counts inside max_tokens, so it is set well above the JSON size.
    llm_max_tokens: int = Field(default=16_000, ge=1024, le=128_000)
    llm_timeout_seconds: float = Field(default=120.0, gt=0, le=600)
    # SDK transport retries per call; the queue adds its own spaced retries.
    llm_sdk_max_retries: int = Field(default=1, ge=0, le=5)
    llm_fallbacks: bool = True

    # --- Validation (stage 8) ---
    # Multiplies every amount tolerance (h = u/2 x factor). Raise it only with
    # evidence from evaluation data, e.g. 2 if issuers truncate instead of round.
    amount_tolerance_factor: Decimal = Field(default=Decimal(1), gt=0, le=10, allow_inf_nan=False)

    # --- Worker (stage 6) ---
    worker_id: str = Field(
        default_factory=lambda: f"{socket.gethostname()}:{os.getpid()}", max_length=128
    )
    worker_poll_interval_seconds: float = Field(default=1.0, gt=0, le=60)
    job_lock_timeout_seconds: int = Field(default=900, ge=30)
    retry_base_delay_seconds: float = Field(default=10.0, gt=0)
    retry_max_delay_seconds: float = Field(default=600.0, gt=0)
    pdf_max_pages: int = Field(default=50, ge=1, le=1000)
    pdf_extraction_timeout_seconds: float = Field(default=30.0, gt=0, le=600)
    pdf_extraction_memory_mb: int = Field(default=512, ge=64)
    max_text_chars: int = Field(default=100_000, ge=1)

    @field_validator("database_url")
    @classmethod
    def _check_driver(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(DATABASE_URL_PREFIX):
            # The message names the expected format, never the received value.
            raise ValueError(f"must start with '{DATABASE_URL_PREFIX}'")
        return value

    @model_validator(mode="after")
    def _check_llm(self) -> "Settings":
        if self.llm_provider == "anthropic" and self.anthropic_api_key is None:
            raise ValueError("ANTHROPIC_API_KEY is required when LLM_PROVIDER=anthropic")
        if self.llm_fallbacks and self.llm_model in MODELS_WITHOUT_FALLBACKS:
            raise ValueError(
                f"{self.llm_model} has no server-side fallback; set LLM_FALLBACKS=false"
            )
        needed = self.min_job_lock_timeout_seconds()
        if self.job_lock_timeout_seconds <= needed:
            raise ValueError(
                f"JOB_LOCK_TIMEOUT_SECONDS must be greater than {needed:g} for the "
                "configured LLM timeout and retries"
            )
        return self

    def min_job_lock_timeout_seconds(self) -> float:
        """Longest time one queue attempt can take (design C-4).

        2 x ((R + 1) x T + R x 8) + PDF: up to two calls (initial and the stage 8
        repair), each bounded by the provider's call budget.
        """
        per_call = call_budget_seconds(self.llm_timeout_seconds, self.llm_sdk_max_retries)
        return LLM_CALLS_PER_ATTEMPT * per_call + self.pdf_extraction_timeout_seconds


@lru_cache
def get_settings() -> Settings:
    """Settings singleton. Tests call ``get_settings.cache_clear()`` after changing env."""
    return Settings()
