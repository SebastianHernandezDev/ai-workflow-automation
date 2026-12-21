"""Failures of the processing pipeline, classified for the retry policy.

``message`` is stored in ``processing_errors`` and shown by the API, so it
must be safe: no document text, paths, credentials or stack traces.
"""

from app.domain.enums import ErrorStage


class ProcessingFailure(Exception):
    def __init__(self, code: str, stage: ErrorStage, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.message = message
        self.retryable = retryable


def ingestion_failure(code: str, message: str) -> ProcessingFailure:
    """Problems with the document itself: retrying would give the same result."""
    return ProcessingFailure(code, ErrorStage.INGESTION, message, retryable=False)


def internal_failure(stage: ErrorStage) -> ProcessingFailure:
    """Unexpected error: may be transient, so it is retried up to max_attempts."""
    return ProcessingFailure(
        "INTERNAL_ERROR", stage, "An unexpected error occurred while processing.", retryable=True
    )
