"""``processing_errors``: technical failures (ingestion, LLM, validation, persistence).

``message`` must be a sanitized, user-safe text: no stack traces, credentials
or document content. Internal detail goes to logs, not to this table.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, StrEnumType, created_at_column, enum_check, uuid_pk
from app.domain.enums import ErrorStage

if TYPE_CHECKING:
    from app.db.models.document import Document


class ProcessingError(Base):
    __tablename__ = "processing_errors"

    id: Mapped[uuid.UUID] = uuid_pk()
    created_at: Mapped[datetime] = created_at_column()
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE")
    )
    # NULL when the failure happened before any job existed (e.g. ingestion).
    job_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    stage: Mapped[ErrorStage] = mapped_column(StrEnumType(ErrorStage, 16))
    error_code: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(String(1000))
    retryable: Mapped[bool] = mapped_column(Boolean)
    details: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )

    __table_args__ = (
        enum_check("stage", ErrorStage),
        CheckConstraint("error_code ~ '^[A-Z][A-Z0-9_]{2,63}$'", name="error_code_format"),
        ForeignKeyConstraint(
            ["job_id", "document_id"],
            ["processing_jobs.id", "processing_jobs.document_id"],
            ondelete="CASCADE",
            name="fk_processing_errors_job_id_processing_jobs",
        ),
        Index("ix_processing_errors_document_id_created_at", "document_id", "created_at"),
        Index("ix_processing_errors_job_id", "job_id"),
    )

    document: Mapped["Document"] = relationship(back_populates="errors", lazy="raise")
