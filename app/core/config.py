"""Application settings, read once from environment variables (and ``.env`` locally).

Secrets are ``SecretStr``: they print as ``'**********'`` in ``repr``, logs and
tracebacks, and validation errors never echo the raw input
(``hide_input_in_errors``), so a malformed URL cannot leak its password.
"""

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
