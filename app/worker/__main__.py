"""Run the worker: ``python -m app.worker``."""

import asyncio

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.job_queue import PostgresJobQueue, RetryPolicy
from app.db.session import create_db_engine, create_session_factory
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.fake_provider import FakeLLMProvider
from app.llm.provider import LLMProvider
from app.processing.storage import LocalFileStorage
from app.processing.text_extraction import PdfLimits
from app.services.extraction import LLMExtractor
from app.services.pipeline import Pipeline
from app.services.validation import ValidationService
from app.worker.runner import Worker


def build_provider(settings: Settings) -> LLMProvider:
    match settings.llm_provider:
        case "fake":
            return FakeLLMProvider()
        case "anthropic":
            return AnthropicProvider(
                api_key=settings.anthropic_api_key,
                model=settings.llm_model,
                effort=settings.llm_effort,
                max_tokens=settings.llm_max_tokens,
                timeout_seconds=settings.llm_timeout_seconds,
                max_retries=settings.llm_sdk_max_retries,
                fallbacks=settings.llm_fallbacks,
            )


def build_worker(settings: Settings, provider: LLMProvider, runner: asyncio.Runner) -> Worker:
    engine = create_db_engine(settings.database_url.get_secret_value())
    queue = PostgresJobQueue(
        create_session_factory(engine),
        worker_id=settings.worker_id,
        retry=RetryPolicy(settings.retry_base_delay_seconds, settings.retry_max_delay_seconds),
        lock_timeout_seconds=settings.job_lock_timeout_seconds,
    )
    pipeline = Pipeline(
        LocalFileStorage(settings.storage_dir),
        LLMExtractor(provider, runner.run),
        validator=ValidationService(settings.amount_tolerance_factor),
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
    settings = get_settings()
    provider = build_provider(settings)
    # One event loop for the whole process: the async client and its connection
    # pool live in it. The database work stays synchronous, outside the loop.
    with asyncio.Runner() as runner:
        worker = build_worker(settings, provider, runner)
        # Installed before the first runner.run(): the runner then leaves SIGINT alone.
        worker.install_signal_handlers()
        try:
            worker.run_forever()
        finally:
            runner.run(provider.aclose())


if __name__ == "__main__":
    main()
