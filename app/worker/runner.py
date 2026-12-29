"""Worker loop: claim, process, close; recover orphans; stop gracefully."""

import logging
import signal
import threading
import time
from collections.abc import Callable
from types import FrameType

from sqlalchemy.exc import OperationalError

from app.db.job_queue import JobQueue
from app.processing.errors import ProcessingFailure
from app.services.pipeline import Pipeline

logger = logging.getLogger(__name__)

ORPHAN_CHECK_INTERVAL_SECONDS = 30.0
MAX_DB_BACKOFF_SECONDS = 30.0


class Worker:
    def __init__(
        self,
        queue: JobQueue,
        pipeline: Pipeline,
        *,
        poll_interval_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.queue = queue
        self.pipeline = pipeline
        self.poll_interval = poll_interval_seconds
        self.clock = clock
        self.stop_event = threading.Event()
        self._next_orphan_check = 0.0

    def run_once(self) -> bool:
        """Process at most one job. Returns True if a job was claimed."""
        job = self.queue.claim()
        if job is None:
            return False
        logger.info(
            "Claimed job %s (document %s, attempt %s)", job.job_id, job.document_id, job.attempt
        )
        try:
            output = self.pipeline.process(job)
        except ProcessingFailure as failure:
            logger.warning(
                "Job %s failed with %s (retryable=%s)", job.job_id, failure.code, failure.retryable
            )
            if not self.queue.fail(job, failure):
                logger.warning(
                    "Job %s is no longer owned by this worker; failure discarded", job.job_id
                )
            return True
        if self.queue.complete(job, output.normalized_text, output.run, output.report):
            logger.info("Job %s succeeded", job.job_id)
        else:
            logger.warning("Job %s is no longer owned by this worker; result discarded", job.job_id)
        return True

    def recover_orphans_if_due(self) -> None:
        now = self.clock()
        if now < self._next_orphan_check:
            return
        self._next_orphan_check = now + ORPHAN_CHECK_INTERVAL_SECONDS
        recovered = self.queue.requeue_orphans()
        if recovered:
            logger.warning("Recovered %s orphaned job(s)", recovered)

    def run_forever(self) -> None:
        backoff = 1.0
        while not self.stop_event.is_set():
            try:
                self.recover_orphans_if_due()
                processed = self.run_once()
                backoff = 1.0
            except OperationalError:
                logger.exception("Database unavailable; retrying in %.0f s", backoff)
                self.stop_event.wait(backoff)
                backoff = min(backoff * 2, MAX_DB_BACKOFF_SECONDS)
                continue
            if not processed:
                self.stop_event.wait(self.poll_interval)
        logger.info("Worker stopped")

    def install_signal_handlers(self) -> None:
        """SIGTERM/SIGINT: finish the current job, then leave the loop."""

        def request_stop(signum: int, _frame: FrameType | None) -> None:
            logger.info("Received %s; stopping after the current job", signal.Signals(signum).name)
            self.stop_event.set()

        signal.signal(signal.SIGTERM, request_stop)
        signal.signal(signal.SIGINT, request_stop)
