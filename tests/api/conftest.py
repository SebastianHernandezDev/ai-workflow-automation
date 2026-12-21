"""Fixtures for API tests: an app wired to the rolled-back test session."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from app.api.deps import get_session
from app.core.config import Settings
from app.main import create_app
from app.processing.storage import LocalFileStorage

API_KEY = "test-api-key-0123456789-abcdefghijklmnop"
MAX_UPLOAD_BYTES = 4096


@pytest.fixture
def storage_dir(tmp_path: Path) -> Path:
    return tmp_path / "storage"


@pytest.fixture
def settings(database_url: str, storage_dir: Path) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        api_key=API_KEY,
        app_env="test",
        max_upload_bytes=MAX_UPLOAD_BYTES,
        storage_dir=storage_dir,
    )


@pytest.fixture
def app(settings: Settings, engine: Engine, session: Session, storage_dir: Path) -> FastAPI:
    application = create_app(settings, engine=engine, storage=LocalFileStorage(storage_dir))

    def test_session() -> Iterator[Session]:
        yield session

    application.dependency_overrides[get_session] = test_session
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, headers={"X-API-Key": API_KEY}) as test_client:
        yield test_client
