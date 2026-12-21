"""Run the worker: ``python -m app.worker``."""

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.job_queue import PostgresJobQueue, RetryPolicy
from app.db.session import create_db_engine, create_session_factory
from app.processing.storage import LocalFileStorage
from app.processing.text_extraction import PdfLimits
from app.services.extraction import Extractor, FakeExtractor
from app.services.pipeline import Pipeline
from app.worker.runner import Worker


def build_extractor(settings: Settings) -> Extractor:
    # Stage 6 only offers the fake extractor; stage 7 adds the LLM-based one.
    match settings.extractor:
        case "fake":
            return FakeExtractor()


def build_worker(settings: Settings) -> Worker:
    engine = create_db_engine(settings.database_url.get_secret_value())
    queue = PostgresJobQueue(
        create_session_factory(engine),
        worker_id=settings.worker_id,
        retry=RetryPolicy(settings.retry_base_delay_seconds, settings.retry_max_delay_seconds),
        lock_timeout_seconds=settings.job_lock_timeout_seconds,
    )
    pipeline = Pipeline(
        LocalFileStorage(settings.storage_dir),
        build_extractor(settings),
        pdf_limits=PdfLimits(
            max_pages=settings.pdf_max_pages,
            timeout_seconds=settings.pdf_extraction_timeout_seconds,
            memory_mb=settings.pdf_extraction_memory_mb,
        ),
        max_text_chars=settings.max_text_chars,
    )
    return Worker(queue, pipeline, poll_interval_seconds=settings.worker_poll_interval_seconds)


def main() -> None:
    configure_logging()
    worker = build_worker(get_settings())
    worker.install_signal_handlers()
    worker.run_forever()


if __name__ == "__main__":
    main()
