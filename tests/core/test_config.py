"""C-01 to C-05: settings validation and secret handling."""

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
