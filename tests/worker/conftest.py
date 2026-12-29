"""Worker tests use committed data: the queue opens its own transactions."""

import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, delete
from sqlalchemy.orm import Session, sessionmaker

from app.db.job_queue import PostgresJobQueue, RetryPolicy
from app.db.models import Document
from app.db.session import create_session_factory
from app.domain.enums import Profile
from app.llm.fake_provider import FakeLLMProvider
from app.processing.storage import LocalFileStorage
from app.processing.text_extraction import PdfLimits
from app.services.extraction import LLMExtractor
from app.services.ingestion import IngestionResult, IngestionService, MessageInput
from app.services.pipeline import Pipeline
from app.worker.runner import Worker

PDF_LIMITS = PdfLimits(max_pages=3, timeout_seconds=20, memory_mb=512)
MAX_TEXT_CHARS = 2000
LOCK_TIMEOUT_SECONDS = 60


@pytest.fixture
def session_factory(engine: Engine) -> Iterator[sessionmaker[Session]]:
    factory = create_session_factory(engine)
    yield factory
    with factory.begin() as db:
        db.execute(delete(Document))


@pytest.fixture
def storage(tmp_path: Path) -> LocalFileStorage:
    return LocalFileStorage(tmp_path / "storage")


@pytest.fixture
def runner() -> Iterator[asyncio.Runner]:
    # Same arrangement as the worker process: one event loop for all calls.
    with asyncio.Runner() as event_loop_runner:
        yield event_loop_runner


@pytest.fixture
def fake_provider() -> FakeLLMProvider:
    return FakeLLMProvider()


@pytest.fixture
def extractor(fake_provider: FakeLLMProvider, runner: asyncio.Runner) -> LLMExtractor:
    return LLMExtractor(fake_provider, runner.run)


@pytest.fixture
def make_queue(
    session_factory: sessionmaker[Session],
) -> Callable[[str], PostgresJobQueue]:
    def factory(worker_id: str) -> PostgresJobQueue:
        return PostgresJobQueue(
            session_factory,
            worker_id=worker_id,
            # Zero delay keeps retried jobs claimable immediately in tests.
            retry=RetryPolicy(base_delay_seconds=0.001, max_delay_seconds=0.001),
            lock_timeout_seconds=LOCK_TIMEOUT_SECONDS,
        )

    return factory


@pytest.fixture
def pipeline(storage: LocalFileStorage, extractor: LLMExtractor) -> Pipeline:
    return Pipeline(storage, extractor, pdf_limits=PDF_LIMITS, max_text_chars=MAX_TEXT_CHARS)


@pytest.fixture
def worker(make_queue: Callable[[str], PostgresJobQueue], pipeline: Pipeline) -> Worker:
    return Worker(make_queue("worker-a"), pipeline, poll_interval_seconds=0.01)


@pytest.fixture
def submit_file(
    session_factory: sessionmaker[Session], storage: LocalFileStorage
) -> Callable[..., IngestionResult]:
    def submit(content: bytes, profile: Profile = Profile.INVOICE) -> IngestionResult:
        import io

        with session_factory() as db:
            return IngestionService(db, storage, max_bytes=1_000_000).ingest_file(
                io.BytesIO(content), "upload", profile
            )

    return submit


@pytest.fixture
def submit_message(
    session_factory: sessionmaker[Session], storage: LocalFileStorage
) -> Callable[[str], IngestionResult]:
    def submit(body: str) -> IngestionResult:
        with session_factory() as db:
            return IngestionService(db, storage, max_bytes=1_000_000).ingest_message(
                MessageInput(sender="customer@example.com", subject="Order", body=body)
            )

    return submit
