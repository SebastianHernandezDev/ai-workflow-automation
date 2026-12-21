"""Enumerations shared by the persistence layer, the API schemas and the worker.

They live in ``app.domain`` so that the API can use a status value without
importing the database layer. The database stores each value as ``VARCHAR``
guarded by a ``CHECK`` constraint generated from these classes (see
``app.db.base.enum_check``); test T-08 verifies that both stay in sync.
"""

from enum import StrEnum


class SourceType(StrEnum):
    FILE = "file"
    MESSAGE = "message"


class Profile(StrEnum):
    INVOICE = "invoice"
    CUSTOMER_MESSAGE = "customer_message"


class DocumentStatus(StrEnum):
    RECEIVED = "received"
    QUEUED = "queued"
    PROCESSING = "processing"
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class JobStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ValidationStatus(StrEnum):
    VALID = "valid"
    INVALID_SCHEMA = "invalid_schema"
    RULE_VIOLATIONS = "rule_violations"


class CallKind(StrEnum):
    """Whether a stored LLM output is the first answer or the repair attempt."""

    INITIAL = "initial"
    REPAIR = "repair"


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class ErrorStage(StrEnum):
    """Pipeline stage where a technical failure happened.

    Text extraction and normalization count as ``INGESTION``.
    """

    INGESTION = "ingestion"
    LLM = "llm"
    VALIDATION = "validation"
    PERSISTENCE = "persistence"
