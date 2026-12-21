"""Fixtures for database tests against a real PostgreSQL 18.

``TEST_DATABASE_URL`` names a database that the suite drops and recreates;
never point it at a database whose data you want to keep. When the variable is
not set, the database tests are skipped locally, but fail in CI (``CI=true``)
so that a misconfigured pipeline cannot pass by skipping them.
"""

import hashlib
import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, delete, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db.models import Document, ExtractionResult, ProcessingJob
from app.domain.enums import CallKind, Profile, SourceType, ValidationStatus

ROOT = Path(__file__).resolve().parents[2]


def _test_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        if os.environ.get("CI", "").lower() == "true":
            pytest.fail("TEST_DATABASE_URL must be set when CI=true")
        pytest.skip("TEST_DATABASE_URL is not set")
    return url


def recreate_database(url: str) -> None:
    """Drop and create the database named in ``url`` via the ``postgres`` database."""
    parsed = make_url(url)
    name = parsed.database
    assert name, "TEST_DATABASE_URL must name a database"
    admin = create_engine(parsed.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        conn.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        conn.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()


def alembic_config(url: str) -> Config:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", url)
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    return _test_url()


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    """Fresh database migrated to ``head`` with the real migration, not create_all()."""
    recreate_database(database_url)
    command.upgrade(alembic_config(database_url), "head")
    eng = create_engine(database_url)
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """Session inside an outer transaction that is rolled back after the test.

    Tests that expect an IntegrityError wrap the statement in
    ``session.begin_nested()`` so only that savepoint is rolled back.
    """
    with engine.connect() as connection:
        transaction = connection.begin()
        db = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield db
        finally:
            db.close()
            transaction.rollback()


@pytest.fixture
def committed_session(engine: Engine) -> Iterator[Session]:
    """Session that really commits; every document it created is deleted afterwards."""
    db = Session(engine, expire_on_commit=False)
    try:
        yield db
    finally:
        db.rollback()
        db.execute(delete(Document))
        db.commit()
        db.close()


# ---------------------------------------------------------------- factories


def sha256_of(seed: str) -> str:
    return hashlib.sha256(seed.encode()).hexdigest()


def make_message_document(**overrides: Any) -> Document:
    values: dict[str, Any] = {
        "source_type": SourceType.MESSAGE,
        "profile": Profile.CUSTOMER_MESSAGE,
        "size_bytes": 42,
        "content_sha256": sha256_of(str(uuid.uuid4())),
        "normalized_text": "Hello, my order has not arrived.",
    }
    values.update(overrides)
    return Document(**values)


def make_file_document(**overrides: Any) -> Document:
    values: dict[str, Any] = {
        "source_type": SourceType.FILE,
        "profile": Profile.INVOICE,
        "original_filename": "invoice.pdf",
        "mime_type": "application/pdf",
        "size_bytes": 2048,
        "content_sha256": sha256_of(str(uuid.uuid4())),
        "storage_path": f"documents/{uuid.uuid4()}.pdf",
    }
    values.update(overrides)
    return Document(**values)


def make_job(document: Document, **overrides: Any) -> ProcessingJob:
    values: dict[str, Any] = {"document_id": document.id}
    values.update(overrides)
    return ProcessingJob(**values)


def make_result(job: ProcessingJob, **overrides: Any) -> ExtractionResult:
    values: dict[str, Any] = {
        "document_id": job.document_id,
        "job_id": job.id,
        "profile": Profile.INVOICE,
        "schema_version": "1.0",
        "prompt_version": "1.0",
        "llm_provider": "fake",
        "llm_model": "fake-model",
        "call_kind": CallKind.INITIAL,
        "raw_output": '{"total": "110.00"}',
        "data": {"total": "110.00"},
        "validation_status": ValidationStatus.VALID,
    }
    values.update(overrides)
    return ExtractionResult(**values)


def add_document_with_result(db: Session) -> tuple[Document, ProcessingJob, ExtractionResult]:
    """Persist document -> job -> result and flush, returning all three with ids."""
    document = make_file_document()
    db.add(document)
    db.flush()
    job = make_job(document)
    db.add(job)
    db.flush()
    result = make_result(job)
    db.add(result)
    db.flush()
    return document, job, result
