"""Processing of one claimed job: read, extract text, normalize, extract data, validate."""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from app.db.job_queue import ClaimedJob
from app.domain.enums import ErrorStage, SourceType
from app.processing.errors import ProcessingFailure, ingestion_failure, internal_failure
from app.processing.normalization import checked_normalized_text
from app.processing.storage import FileStorage
from app.processing.text_extraction import PdfLimits, extract_text
from app.services.extraction import ExtractionRun, Extractor
from app.services.validation import ValidationReport, ValidationService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PipelineOutput:
    normalized_text: str
    run: ExtractionRun
    # Business-rule findings on the final result; None when it is invalid_schema.
    report: ValidationReport | None = None


def utc_today() -> date:
    return datetime.now(UTC).date()


class Pipeline:
    def __init__(
        self,
        storage: FileStorage,
        extractor: Extractor,
        *,
        pdf_limits: PdfLimits,
        max_text_chars: int,
        validator: ValidationService | None = None,
        today: Callable[[], date] = utc_today,
    ) -> None:
        self.storage = storage
        self.extractor = extractor
        self.validator = validator or ValidationService()
        self.today = today
        self.pdf_limits = pdf_limits
        self.max_text_chars = max_text_chars

    def process(self, job: ClaimedJob) -> PipelineOutput:
        """Raises ProcessingFailure; any other exception becomes INTERNAL_ERROR."""
        stage = ErrorStage.INGESTION
        try:
            text = self._source_text(job)
            normalized = checked_normalized_text(text, self.max_text_chars)
            stage = ErrorStage.LLM
            run = self.extractor.extract(job.profile, normalized, job.context)
            stage = ErrorStage.VALIDATION
            report = None
            if run.final.data is not None:
                ctx = self.validator.context(normalized, self.today(), job.context)
                report = self.validator.validate(job.profile, run.final.data, ctx)
        except ProcessingFailure:
            raise
        except Exception as exc:
            # Detail goes to the log only; the stored message stays generic.
            logger.exception(
                "Unexpected error in stage %s (document_id=%s, job_id=%s)",
                stage.value,
                job.document_id,
                job.job_id,
            )
            raise internal_failure(stage) from exc
        return PipelineOutput(normalized, run, report)

    def _source_text(self, job: ClaimedJob) -> str:
        if job.source_type is SourceType.MESSAGE:
            return job.message_text or ""
        if job.storage_path is None or job.mime_type is None:
            raise ingestion_failure("FILE_MISSING", "The original file is not available.")
        try:
            content = self.storage.read(job.storage_path)
        except FileNotFoundError:
            raise ingestion_failure("FILE_MISSING", "The original file is not available.") from None
        return extract_text(content, job.mime_type, self.pdf_limits)
