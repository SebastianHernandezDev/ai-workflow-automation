"""Request and response models of the public API (v1)."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import (
    DocumentStatus,
    ErrorStage,
    Profile,
    Severity,
    SourceType,
    ValidationStatus,
)


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    sender: str = Field(min_length=1, max_length=320)
    subject: str | None = Field(default=None, max_length=998)
    body: str = Field(min_length=1)


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    profile: Profile
    source_type: SourceType
    status: DocumentStatus
    original_filename: str | None
    mime_type: str | None
    size_bytes: int
    content_sha256: str
    created_at: datetime
    updated_at: datetime


class AcceptedDocumentOut(DocumentOut):
    duplicate: bool = Field(
        description="True when identical content was already submitted for this profile; "
        "no new job was created."
    )


class IssueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    code: str
    severity: Severity
    field_path: str | None
    message: str


class ResultSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    validation_status: ValidationStatus
    created_at: datetime
    data: dict[str, Any] | None = Field(
        description="Validated extraction; amounts are decimal strings, never floats. "
        "null when the output did not match the schema."
    )
    issues: list[IssueOut] = Field(description="Business-rule findings, in rule order.")


class ErrorSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    stage: ErrorStage
    error_code: str
    message: str
    retryable: bool
    created_at: datetime


class DocumentDetailOut(DocumentOut):
    current_result: ResultSummaryOut | None
    last_error: ErrorSummaryOut | None


class DocumentPageOut(BaseModel):
    items: list[DocumentOut]
    next_cursor: uuid.UUID | None


class ProfileOut(BaseModel):
    name: Profile
    description: str
    accepted_mime_types: list[str]


class HealthOut(BaseModel):
    status: str
    database: str


class ProblemOut(BaseModel):
    """RFC 9457 problem details, extended with ``code`` and ``request_id``."""

    type: str = "about:blank"
    title: str
    status: int
    code: str
    detail: str
    request_id: str | None = None
    errors: list[dict[str, str]] | None = None
