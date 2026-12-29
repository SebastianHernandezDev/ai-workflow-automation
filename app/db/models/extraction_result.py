"""``extraction_results``: append-only record of each LLM call and its validation."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, StrEnumType, created_at_column, enum_check, uuid_pk
from app.domain.enums import CallKind, Profile, ValidationStatus

if TYPE_CHECKING:
    from app.db.models.document import Document
    from app.db.models.processing_job import ProcessingJob
    from app.db.models.validation_issue import ValidationIssue


class ExtractionResult(Base):
    __tablename__ = "extraction_results"

    id: Mapped[uuid.UUID] = uuid_pk()
    created_at: Mapped[datetime] = created_at_column()
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    job_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    profile: Mapped[Profile] = mapped_column(StrEnumType(Profile, 32))
    schema_version: Mapped[str] = mapped_column(String(16))
    prompt_version: Mapped[str] = mapped_column(String(16))
    llm_provider: Mapped[str] = mapped_column(String(32))
    llm_model: Mapped[str] = mapped_column(String(128))
    call_kind: Mapped[CallKind] = mapped_column(StrEnumType(CallKind, 16))
    # Exactly what the model returned, kept even when it does not parse (D-5).
    raw_output: Mapped[str] = mapped_column(Text)
    # Validated payload; amounts are JSON strings, never floats (D-9).
    # none_as_null: Python None must be SQL NULL, not the JSON value null, or
    # ck_extraction_results_data_matches_status rejects invalid_schema results.
    data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    validation_status: Mapped[ValidationStatus] = mapped_column(StrEnumType(ValidationStatus, 16))
    stop_reason: Mapped[str | None] = mapped_column(String(32))
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))

    __table_args__ = (
        enum_check("profile", Profile),
        enum_check("call_kind", CallKind),
        enum_check("validation_status", ValidationStatus),
        CheckConstraint(
            "(data IS NULL) = (validation_status = 'invalid_schema')",
            name="data_matches_status",
        ),
        CheckConstraint(
            "input_tokens IS NULL OR input_tokens >= 0", name="input_tokens_non_negative"
        ),
        CheckConstraint(
            "output_tokens IS NULL OR output_tokens >= 0",
            name="output_tokens_non_negative",
        ),
        CheckConstraint("latency_ms IS NULL OR latency_ms >= 0", name="latency_ms_non_negative"),
        CheckConstraint(
            "estimated_cost_usd IS NULL OR estimated_cost_usd >= 0",
            name="estimated_cost_usd_non_negative",
        ),
        # The job must belong to the same document as the result.
        ForeignKeyConstraint(
            ["job_id", "document_id"],
            ["processing_jobs.id", "processing_jobs.document_id"],
            ondelete="CASCADE",
            name="fk_extraction_results_job_id_processing_jobs",
        ),
        # Target of documents.current_result_id's composite FK.
        UniqueConstraint("id", "document_id"),
        Index("ix_extraction_results_document_id_created_at", "document_id", "created_at"),
        Index("ix_extraction_results_job_id", "job_id"),
    )

    document: Mapped["Document"] = relationship(
        back_populates="results",
        lazy="raise",
        primaryjoin="foreign(ExtractionResult.document_id) == Document.id",
    )
    job: Mapped["ProcessingJob"] = relationship(
        lazy="raise",
        primaryjoin=(
            "and_(foreign(ExtractionResult.job_id) == ProcessingJob.id,"
            " ExtractionResult.document_id == ProcessingJob.document_id)"
        ),
        viewonly=True,
    )
    issues: Mapped[list["ValidationIssue"]] = relationship(
        back_populates="result",
        lazy="raise",
        # uuidv7 ids follow insertion order: issues come back in rule order.
        order_by="ValidationIssue.id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
