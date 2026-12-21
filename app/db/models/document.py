"""``documents``: one row per received file or message."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    StrEnumType,
    created_at_column,
    enum_check,
    updated_at_column,
    uuid_pk,
)
from app.domain.enums import DocumentStatus, Profile, SourceType

if TYPE_CHECKING:
    from app.db.models.extraction_result import ExtractionResult
    from app.db.models.processing_error import ProcessingError
    from app.db.models.processing_job import ProcessingJob


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = uuid_pk()
    created_at: Mapped[datetime] = created_at_column()
    source_type: Mapped[SourceType] = mapped_column(StrEnumType(SourceType, 16))
    profile: Mapped[Profile] = mapped_column(StrEnumType(Profile, 32))
    original_filename: Mapped[str | None] = mapped_column(String(255))
    mime_type: Mapped[str | None] = mapped_column(String(127))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    content_sha256: Mapped[str] = mapped_column(CHAR(64))
    # Relative path inside the storage root; never an absolute host path.
    storage_path: Mapped[str | None] = mapped_column(String(512))
    normalized_text: Mapped[str | None] = mapped_column(Text)
    # "metadata" is reserved by SQLAlchemy's declarative API (decision D-3).
    source_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text("'{}'::jsonb")
    )
    status: Mapped[DocumentStatus] = mapped_column(
        StrEnumType(DocumentStatus, 16), server_default=DocumentStatus.RECEIVED.value
    )
    current_result_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        enum_check("source_type", SourceType),
        enum_check("profile", Profile),
        enum_check("status", DocumentStatus),
        CheckConstraint("size_bytes > 0", name="size_bytes_positive"),
        CheckConstraint(
            "content_sha256 ~ '^[0-9a-f]{64}$'", name="content_sha256_format"
        ),
        CheckConstraint(
            "(source_type = 'file' AND original_filename IS NOT NULL"
            " AND mime_type IS NOT NULL AND storage_path IS NOT NULL)"
            " OR (source_type = 'message' AND storage_path IS NULL)",
            name="source_fields",
        ),
        CheckConstraint(
            "status NOT IN ('completed', 'needs_review') OR current_result_id IS NOT NULL",
            name="result_required",
        ),
        UniqueConstraint("profile", "content_sha256"),
        # The current result must belong to this same document (composite FK).
        # Created after extraction_results exists (circular dependency).
        ForeignKeyConstraint(
            ["current_result_id", "id"],
            ["extraction_results.id", "extraction_results.document_id"],
            name="fk_documents_current_result_id_extraction_results",
            use_alter=True,
        ),
        Index("ix_documents_status_created_at", "status", "created_at"),
    )

    jobs: Mapped[list["ProcessingJob"]] = relationship(
        back_populates="document",
        lazy="raise",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    results: Mapped[list["ExtractionResult"]] = relationship(
        back_populates="document",
        lazy="raise",
        cascade="all, delete-orphan",
        passive_deletes=True,
        primaryjoin="Document.id == foreign(ExtractionResult.document_id)",
    )
    errors: Mapped[list["ProcessingError"]] = relationship(
        back_populates="document",
        lazy="raise",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    current_result: Mapped["ExtractionResult | None"] = relationship(
        lazy="raise",
        # Read-only: services write current_result_id directly, in the same
        # UPDATE as status. A writable relationship would need post_update,
        # which issues a second UPDATE and so violates ck_documents_result_required
        # when status becomes 'completed' in the same flush (found by T-05).
        viewonly=True,
        primaryjoin=(
            "and_(foreign(Document.current_result_id) == ExtractionResult.id,"
            " Document.id == ExtractionResult.document_id)"
        ),
    )
