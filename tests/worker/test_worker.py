"""W-01 to W-08, W-11 to W-13: queue, pipeline and worker against PostgreSQL 18."""

import asyncio
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.db.job_queue import PostgresJobQueue
from app.db.models import Document, ExtractionResult, ProcessingError, ProcessingJob
from app.domain.enums import DocumentStatus, ErrorStage, JobStatus, Profile
from app.llm.fake_provider import FakeLLMProvider
from app.llm.provider import LLMError, LLMErrorKind, LLMRequest, LLMResponse
from app.processing.errors import ProcessingFailure
from app.services.extraction import LLMExtractor
from app.services.ingestion import IngestionResult
from app.services.pipeline import Pipeline
from app.worker.runner import Worker
from tests.worker.pdfs import text_pdf

ROOT = Path(__file__).resolve().parents[2]
QueueFactory = Callable[[str], PostgresJobQueue]
Submit = Callable[..., IngestionResult]


@dataclass
class State:
    document: Document
    jobs: list[ProcessingJob]
    errors: list[ProcessingError]
    results: list[ExtractionResult]


def state(factory: sessionmaker[Session], document_id: uuid.UUID) -> State:
    with factory() as db:
        return State(
            document=db.get_one(Document, document_id),
            jobs=list(
                db.scalars(
                    select(ProcessingJob)
                    .where(ProcessingJob.document_id == document_id)
                    .order_by(ProcessingJob.created_at)
                )
            ),
            errors=list(
                db.scalars(
                    select(ProcessingError)
                    .where(ProcessingError.document_id == document_id)
                    .order_by(ProcessingError.created_at, ProcessingError.id)
                )
            ),
            results=list(
                db.scalars(
                    select(ExtractionResult).where(ExtractionResult.document_id == document_id)
                )
            ),
        )


def transient() -> LLMError:
    return LLMError(LLMErrorKind.TIMEOUT)


def transient_failure() -> ProcessingFailure:
    return ProcessingFailure("LLM_TIMEOUT", ErrorStage.LLM, "The model timed out.", retryable=True)


# --------------------------------------------------------------- W-01, W-02


@pytest.mark.parametrize(
    "content",
    [
        "  Invoice  2026-001\r\n\r\n\r\nTotal:\t110.00 EUR \u200b".encode(),
        text_pdf(["Invoice 2026-001", "Total: 110.00 EUR"]),
    ],
    ids=["txt", "pdf"],
)
def test_w01_w02_file_is_processed_to_a_result(
    worker: Worker, submit_file: Submit, session_factory: sessionmaker[Session], content: bytes
) -> None:
    document_id = submit_file(content).document.id

    assert worker.run_once() is True

    s = state(session_factory, document_id)
    # The fake provider answers document_kind "other" (demo mode): INV_NOT_AN_INVOICE.
    assert s.document.status is DocumentStatus.NEEDS_REVIEW
    assert s.document.normalized_text is not None
    assert "Invoice 2026-001" in s.document.normalized_text
    assert "Total: 110.00 EUR" in s.document.normalized_text
    assert "\u200b" not in s.document.normalized_text
    assert [job.status for job in s.jobs] == [JobStatus.SUCCEEDED]
    assert s.jobs[0].locked_by is None and s.jobs[0].attempts == 1
    assert len(s.results) == 1
    assert s.results[0].llm_provider == "fake"  # never presented as a real extraction
    assert s.document.current_result_id == s.results[0].id
    assert worker.run_once() is False  # queue is empty


# --------------------------------------------------------------------- W-03


def test_w03_two_workers_take_different_jobs(
    make_queue: QueueFactory, submit_message: Callable[[str], IngestionResult]
) -> None:
    submit_message("first message")
    submit_message("second message")
    queue_a, queue_b = make_queue("worker-a"), make_queue("worker-b")

    claimed_a, claimed_b = queue_a.claim(), queue_b.claim()

    assert claimed_a is not None and claimed_b is not None
    assert claimed_a.job_id != claimed_b.job_id
    assert queue_a.claim() is None and queue_b.claim() is None


def test_w03_locked_job_is_skipped_not_waited_for(
    make_queue: QueueFactory,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    submit_message("only message")
    queue_b = make_queue("worker-b")
    outcome: dict[str, object] = {}

    with session_factory.begin() as holder:
        # Another worker's claim transaction is holding the row lock.
        holder.execute(text("SELECT id FROM processing_jobs FOR UPDATE"))
        thread = threading.Thread(target=lambda: outcome.update(claim=queue_b.claim()))
        thread.start()
        thread.join(timeout=5)
        assert not thread.is_alive(), "claim waited for the lock instead of skipping it"

    assert outcome["claim"] is None
    assert queue_b.claim() is not None  # free again once the lock is released


# --------------------------------------------------------------------- W-04


def test_w04_future_run_after_is_not_claimed(
    worker: Worker,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    document_id = submit_message("later").document.id
    with session_factory.begin() as db:
        db.execute(text("UPDATE processing_jobs SET run_after = now() + interval '1 hour'"))

    assert worker.run_once() is False
    assert state(session_factory, document_id).jobs[0].status is JobStatus.QUEUED


# --------------------------------------------------------------- W-05, W-06


def test_w05_transient_failures_retry_then_fail(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    document_id = submit_message("retry me").document.id
    fake_provider.failures = [transient(), transient(), transient()]

    assert worker.run_once() is True
    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.QUEUED
    assert s.jobs[0].status is JobStatus.QUEUED and s.jobs[0].locked_by is None
    assert [(e.error_code, e.retryable) for e in s.errors] == [("LLM_TIMEOUT", True)]

    assert worker.run_once() is True
    assert worker.run_once() is True  # third and last attempt
    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.FAILED
    assert s.jobs[0].status is JobStatus.FAILED and s.jobs[0].attempts == 3
    assert len(s.errors) == 3 and s.results == []
    assert s.errors[-1].details == {"attempt": 3, "max_attempts": 3}
    assert worker.run_once() is False


def test_w05_retry_then_success(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    document_id = submit_message("flaky").document.id
    fake_provider.failures = [transient()]

    worker.run_once()
    worker.run_once()

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.COMPLETED
    assert s.jobs[0].attempts == 2 and len(s.errors) == 1


def test_w05_retry_delay_is_applied(
    make_queue: QueueFactory,
    pipeline: Pipeline,
    fake_provider: FakeLLMProvider,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    queue = make_queue("worker-a")
    queue.retry = type(queue.retry)(base_delay_seconds=60, max_delay_seconds=600)
    worker = Worker(queue, pipeline, poll_interval_seconds=0.01)
    document_id = submit_message("delayed").document.id
    fake_provider.failures = [transient()]

    worker.run_once()

    with session_factory() as db:
        seconds = db.scalar(
            text("SELECT EXTRACT(EPOCH FROM run_after - now()) FROM processing_jobs")
        )
    assert seconds is not None and 59 <= float(seconds) <= 73  # 60 s plus up to 20 % jitter
    assert worker.run_once() is False
    assert state(session_factory, document_id).document.status is DocumentStatus.QUEUED


def test_w06_permanent_failure_fails_at_once(
    worker: Worker, submit_file: Submit, session_factory: sessionmaker[Session]
) -> None:
    # Only invisible characters: valid UTF-8 for the API, empty after normalization.
    document_id = submit_file("\u200b\u200b\u200b".encode()).document.id

    worker.run_once()

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.FAILED
    assert s.jobs[0].attempts == 1
    assert [(e.error_code, e.stage, e.retryable) for e in s.errors] == [
        ("EMPTY_DOCUMENT", ErrorStage.INGESTION, False)
    ]


def test_w06_missing_file(
    worker: Worker, submit_file: Submit, session_factory: sessionmaker[Session], tmp_path: Path
) -> None:
    document_id = submit_file(b"Invoice text").document.id
    for path in (tmp_path / "storage").rglob("*.txt"):
        path.unlink()

    worker.run_once()

    s = state(session_factory, document_id)
    assert [e.error_code for e in s.errors] == ["FILE_MISSING"]
    assert s.document.status is DocumentStatus.FAILED


# --------------------------------------------------------------------- W-07


def _expire_lock(factory: sessionmaker[Session]) -> None:
    with factory.begin() as db:
        db.execute(text("UPDATE processing_jobs SET locked_at = now() - interval '1 hour'"))


def test_w07_orphan_is_requeued_then_failed(
    make_queue: QueueFactory,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    document_id = submit_message("orphan").document.id
    queue = make_queue("worker-dead")
    with session_factory.begin() as db:
        db.execute(text("UPDATE processing_jobs SET max_attempts = 2"))

    assert queue.claim() is not None  # the worker "dies" here
    assert queue.requeue_orphans() == 0  # lock still fresh
    _expire_lock(session_factory)
    assert queue.requeue_orphans() == 1

    s = state(session_factory, document_id)
    assert s.jobs[0].status is JobStatus.QUEUED
    assert s.document.status is DocumentStatus.QUEUED
    assert [(e.error_code, e.retryable) for e in s.errors] == [("WORKER_LOST", True)]

    assert queue.claim() is not None  # second and last attempt also dies
    _expire_lock(session_factory)
    assert queue.requeue_orphans() == 1
    s = state(session_factory, document_id)
    assert s.jobs[0].status is JobStatus.FAILED
    assert s.document.status is DocumentStatus.FAILED


def test_w07_worker_loop_recovers_orphans(
    worker: Worker,
    make_queue: QueueFactory,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    document_id = submit_message("recover me").document.id
    assert make_queue("worker-dead").claim() is not None
    _expire_lock(session_factory)

    worker.recover_orphans_if_due()
    worker.run_once()

    assert state(session_factory, document_id).document.status is DocumentStatus.COMPLETED


# --------------------------------------------------------------------- W-08


def test_w08_stale_worker_cannot_write(
    make_queue: QueueFactory,
    extractor: LLMExtractor,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    document_id = submit_message("slow worker").document.id
    slow, fast = make_queue("worker-slow"), make_queue("worker-fast")
    slow_job = slow.claim()
    assert slow_job is not None
    _expire_lock(session_factory)
    fast.requeue_orphans()
    fast_job = fast.claim()
    assert fast_job is not None

    run = extractor.extract(Profile.CUSTOMER_MESSAGE, "x")
    assert slow.complete(slow_job, "late text", run, None) is False
    assert slow.fail(slow_job, transient_failure()) is False
    assert fast.complete(fast_job, "fresh text", run, None) is True

    s = state(session_factory, document_id)
    assert len(s.results) == 1 and s.results[0].job_id == fast_job.job_id
    assert s.document.normalized_text == "fresh text"


# --------------------------------------------------------------------- W-11

# On Windows, SIGTERM is not delivered as a catchable signal: os.kill and
# Popen.send_signal terminate the process outright (only Ctrl+C is graceful).
posix_signals = pytest.mark.skipif(
    sys.platform == "win32", reason="SIGTERM terminates the process on Windows"
)


@posix_signals
def test_w11_l11_sigterm_finishes_the_current_job(
    make_queue: QueueFactory,
    pipeline: Pipeline,
    runner: asyncio.Runner,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    first = submit_message("first").document.id
    second = submit_message("second").document.id
    handlers_during_call: list[object] = []

    class SignalDuringCall(FakeLLMProvider):
        async def complete(self, request: LLMRequest) -> LLMResponse:
            # L-11: the event loop runner has not replaced the worker's handler.
            handlers_during_call.append(signal.getsignal(signal.SIGINT))
            os.kill(os.getpid(), signal.SIGTERM)  # arrives in the middle of the LLM call
            await asyncio.sleep(0)
            return await super().complete(request)

    # The runner's loop starts on its first call, after the handlers are installed,
    # which is the order the worker process uses.
    pipeline.extractor = LLMExtractor(SignalDuringCall(), runner.run)
    worker = Worker(make_queue("worker-a"), pipeline, poll_interval_seconds=0.01)
    previous = signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)
    try:
        worker.install_signal_handlers()
        worker.run_forever()  # returns only because of the signal
    finally:
        signal.signal(signal.SIGTERM, previous[0])
        signal.signal(signal.SIGINT, previous[1])

    statuses = {state(session_factory, doc).document.status for doc in (first, second)}
    assert statuses == {DocumentStatus.COMPLETED, DocumentStatus.QUEUED}
    assert len(handlers_during_call) == 1
    assert handlers_during_call[0] not in (signal.default_int_handler, signal.SIG_DFL)


@posix_signals
def test_w11_worker_process_exits_cleanly_on_sigterm(database_url: str, tmp_path: Path) -> None:
    env = {
        **os.environ,
        "DATABASE_URL": database_url,
        "API_KEY": "worker-test-key-0123456789-abcdefghijk",
        "STORAGE_DIR": str(tmp_path),
        "WORKER_POLL_INTERVAL_SECONDS": "0.1",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "app.worker"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        time.sleep(3)  # let the worker start and reach its polling loop
        assert process.poll() is None, process.stdout.read() if process.stdout else ""
        process.send_signal(signal.SIGTERM)
        output, _ = process.communicate(timeout=15)
    finally:
        if process.poll() is None:
            process.kill()
    assert process.returncode == 0, output
    assert "Worker stopped" in output


# --------------------------------------------------------------------- W-12


def test_w12_stored_errors_are_safe(
    worker: Worker,
    fake_provider: FakeLLMProvider,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
    caplog: pytest.LogCaptureFixture,
) -> None:
    sensitive = "IBAN ES9121000418450200051332"
    document_id = submit_message(f"Please refund to {sensitive}").document.id
    fake_provider.failures = [RuntimeError(f"crash while handling {sensitive}")]

    worker.run_once()

    s = state(session_factory, document_id)
    assert [(e.error_code, e.stage, e.retryable) for e in s.errors] == [
        ("INTERNAL_ERROR", ErrorStage.LLM, True)
    ]
    stored = s.errors[0].message + str(s.errors[0].details)
    assert sensitive not in stored and "Traceback" not in stored
    assert "RuntimeError" in caplog.text  # the detail is only in the log
    assert str(document_id) in caplog.text


# --------------------------------------------------------------------- W-13


def test_w13_message_is_normalized_and_completed(
    worker: Worker,
    submit_message: Callable[[str], IngestionResult],
    session_factory: sessionmaker[Session],
) -> None:
    document_id = submit_message("  Hello,\r\n\r\n\r\n\r\nmy order   is late.\u202e ").document.id

    worker.run_once()

    s = state(session_factory, document_id)
    assert s.document.status is DocumentStatus.COMPLETED
    assert s.document.normalized_text == "Hello,\n\nmy order is late."
    assert s.document.storage_path is None
