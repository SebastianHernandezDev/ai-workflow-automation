"""Importing this package registers every model on ``Base.metadata``."""

from app.db.models.document import Document
from app.db.models.extraction_result import ExtractionResult
from app.db.models.processing_error import ProcessingError
from app.db.models.processing_job import ProcessingJob
from app.db.models.validation_issue import ValidationIssue

__all__ = [
    "Document",
    "ExtractionResult",
    "ProcessingError",
    "ProcessingJob",
    "ValidationIssue",
]
