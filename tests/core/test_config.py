"""C-01 to C-05 and L-08: settings validation and secret handling."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.core.config import MIB, Settings

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "s3cr3t-Pa55word"  # noqa: S105 - test value, not a credential
API_KEY = "sk-test-0123456789abcdef"
APP_API_KEY = "app-key-for-tests-0123456789-abcdefghij"
VALID_URL = f"postgresql+psycopg://app:{PASSWORD}@localhost:5432/app"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "DATABASE_URL",
        "API_KEY",
        "APP_ENV",
        "ANTHROPIC_API_KEY",
        "MAX_UPLOAD_BYTES",
        "STORAGE_DIR",
        "LLM_PROVIDER",
        "LLM_MODEL",
        "LLM_FALLBACKS",
        "LLM_TIMEOUT_SECONDS",
        "LLM_SDK_MAX_RETRIES",
        "JOB_LOCK_TIMEOUT_SECONDS",
        "PDF_EXTRACTION_TIMEOUT_SECONDS",
        "AMOUNT_TOLERANCE_FACTOR",
    ):
        monkeypatch.delenv(name, raising=False)
    # Required everywhere; individual tests override or remove it.
    monkeypatch.setenv("API_KEY", APP_API_KEY)


def _settings() -> Settings:
    # _env_file=None: a developer's local .env must not influence the tests.
    return Settings(_env_file=None)


def test_c01_missing_database_url_names_the_variable() -> None:
    with pytest.raises(ValidationError) as excinfo:
        _settings()
    assert "database_url" in str(excinfo.value).lower()


def test_c01_valid_settings_and_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    settings = _settings()
    assert settings.database_url.get_secret_value() == VALID_URL
    assert settings.app_env == "local"
    assert settings.anthropic_api_key is None
    assert settings.max_upload_bytes == 10 * MIB
    assert settings.storage_dir == Path("storage")


@pytest.mark.parametrize(
    "url",
    [
        "mysql://app:pw@localhost/app",
        "postgresql://app:pw@localhost/app",  # driver must be explicit
        "sqlite:///app.db",
    ],
)
def test_c02_other_drivers_are_rejected(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("DATABASE_URL", url)
    with pytest.raises(ValidationError, match="postgresql\\+psycopg://"):
        _settings()


def test_c03_secrets_do_not_appear_in_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("ANTHROPIC_API_KEY", API_KEY)
    settings = _settings()
    for text in (repr(settings), str(settings), str(settings.model_dump())):
        assert PASSWORD not in text
        assert API_KEY not in text
        assert APP_API_KEY not in text


def test_c03_secrets_do_not_appear_in_validation_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", f"mysql://app:{PASSWORD}@localhost/app")
    monkeypatch.setenv("ANTHROPIC_API_KEY", API_KEY)
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "0")
    with pytest.raises(ValidationError) as excinfo:
        _settings()
    message = str(excinfo.value)
    assert PASSWORD not in message
    assert API_KEY not in message


def test_c06_api_key_is_required_and_long_enough(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.delenv("API_KEY")
    with pytest.raises(ValidationError, match="api_key"):
        _settings()
    monkeypatch.setenv("API_KEY", "short-key")
    with pytest.raises(ValidationError, match="api_key") as excinfo:
        _settings()
    assert "short-key" not in str(excinfo.value)


@pytest.mark.parametrize("value", ["0", "-1", str(20 * MIB + 1), "five"])
def test_c04_upload_limit_out_of_range_is_rejected(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("MAX_UPLOAD_BYTES", value)
    with pytest.raises(ValidationError, match="max_upload_bytes"):
        _settings()


def test_c05_database_tests_fail_instead_of_skipping_in_ci() -> None:
    env = {k: v for k, v in os.environ.items() if k != "TEST_DATABASE_URL"}
    env["CI"] = "true"
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--no-cov",
            "tests/db/test_models.py::test_t11_job_defaults",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode != 0
    assert "TEST_DATABASE_URL must be set when CI=true" in completed.stdout


# --------------------------------------------------------------------- L-08


def test_l08_llm_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    settings = _settings()
    assert settings.llm_provider == "fake"
    assert settings.llm_model == "claude-opus-5-6"
    assert settings.llm_effort == "medium"
    assert settings.llm_fallbacks is True
    assert settings.job_lock_timeout_seconds == 900
    # 2 x ((1 + 1) x 120 + 1 x 8) + 30 = 526
    assert settings.min_job_lock_timeout_seconds() == 526


def test_l08_anthropic_provider_requires_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    with pytest.raises(ValidationError, match="ANTHROPIC_API_KEY is required"):
        _settings()
    monkeypatch.setenv("ANTHROPIC_API_KEY", API_KEY)
    settings = _settings()
    assert settings.anthropic_api_key is not None
    assert API_KEY not in repr(settings) and API_KEY not in str(settings)


def test_l08_lock_timeout_must_cover_the_llm_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("JOB_LOCK_TIMEOUT_SECONDS", "526")
    with pytest.raises(ValidationError, match="greater than 526"):
        _settings()
    monkeypatch.setenv("JOB_LOCK_TIMEOUT_SECONDS", "527")
    assert _settings().job_lock_timeout_seconds == 527
    monkeypatch.setenv("LLM_SDK_MAX_RETRIES", "3")  # 2 x (4 x 120 + 24) + 30 = 1038
    with pytest.raises(ValidationError, match="greater than 1038"):
        _settings()


def test_l08_model_without_fallbacks_needs_them_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("LLM_MODEL", "claude-haiku-5-5")
    with pytest.raises(ValidationError, match="LLM_FALLBACKS=false"):
        _settings()
    monkeypatch.setenv("LLM_FALLBACKS", "false")
    assert _settings().llm_fallbacks is False


def test_l08_llm_errors_never_echo_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    monkeypatch.setenv("ANTHROPIC_API_KEY", API_KEY)
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    with pytest.raises(ValidationError) as excinfo:
        _settings()
    assert API_KEY not in str(excinfo.value)


def test_amount_tolerance_factor(monkeypatch: pytest.MonkeyPatch) -> None:
    from decimal import Decimal

    monkeypatch.setenv("DATABASE_URL", VALID_URL)
    assert _settings().amount_tolerance_factor == Decimal(1)
    monkeypatch.setenv("AMOUNT_TOLERANCE_FACTOR", "2.5")
    assert _settings().amount_tolerance_factor == Decimal("2.5")
    for bad in ("0", "-1", "10.01", "nan", "inf"):
        monkeypatch.setenv("AMOUNT_TOLERANCE_FACTOR", bad)
        with pytest.raises(ValidationError, match="amount_tolerance_factor"):
            _settings()
