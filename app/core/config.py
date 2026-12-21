"""Application settings, read once from environment variables (and ``.env`` locally).

Secrets are ``SecretStr``: they print as ``'**********'`` in ``repr``, logs and
tracebacks, and validation errors never echo the raw input
(``hide_input_in_errors``), so a malformed URL cannot leak its password.
"""

import os
import socket
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIB = 1024 * 1024
DATABASE_URL_PREFIX = "postgresql+psycopg://"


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
    # Required from stage 7 (LLM integration); optional until then.
    anthropic_api_key: SecretStr | None = None
    # Maximum size of an uploaded file or of a message body.
    max_upload_bytes: int = Field(default=10 * MIB, ge=1, le=20 * MIB)
    # Root directory for original uploaded files (local storage).
    storage_dir: Path = Path("storage")

    # --- Worker (stage 6) ---
    # Extraction step. Only "fake" exists until the LLM integration (stage 7).
    extractor: Literal["fake"] = "fake"
    worker_id: str = Field(
        default_factory=lambda: f"{socket.gethostname()}:{os.getpid()}", max_length=128
    )
    worker_poll_interval_seconds: float = Field(default=1.0, gt=0, le=60)
    job_lock_timeout_seconds: int = Field(default=300, ge=30)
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


@lru_cache
def get_settings() -> Settings:
    """Settings singleton. Tests call ``get_settings.cache_clear()`` after changing env."""
    return Settings()
