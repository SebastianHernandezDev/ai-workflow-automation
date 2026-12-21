"""``processing_jobs``: the PostgreSQL-backed work queue (claimed with SKIP LOCKED)."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import (
    Base,
    StrEnumType,
    created_at_column,
    enum_check,
    updated_at_column,
    uuid_pk,
)
from app.domain.enums import JobStatus

if TYPE_CHECKING:
    from app.db.models.document import Document


class ProcessingJob(Base):
    __tablename__ = "processing_jobs"

    id: Mapped[uuid.UUID] = uuid_pk()
    created_at: Mapped[datetime] = created_at_column()
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE")
    )
    status: Mapped[JobStatus] = mapped_column(
        StrEnumType(JobStatus, 16), server_default=JobStatus.QUEUED.value
    )
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(SmallInteger, server_default=text("3"))
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    locked_by: Mapped[str | None] = mapped_column(String(128))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        enum_check("status", JobStatus),
        CheckConstraint(
            "attempts >= 0 AND attempts <= max_attempts", name="attempts_range"
        ),
        CheckConstraint("max_attempts >= 1", name="max_attempts_positive"),
        # A running job always has an owner and a lock time; other states never do.
        CheckConstraint(
            "(status = 'running') = (locked_by IS NOT NULL AND locked_at IS NOT NULL)",
            name="lock_consistent",
        ),
        # Target of the composite FKs from extraction_results and processing_errors.
        UniqueConstraint("id", "document_id"),
        # At most one active (queued or running) job per document.
        Index(
            "uq_processing_jobs_document_id_active",
            "document_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running')"),
        ),
        # Worker claim query: oldest eligible queued job.
        Index(
            "ix_processing_jobs_run_after_queued",
            "run_after",
            postgresql_where=text("status = 'queued'"),
        ),
        # Reaper query: running jobs whose lock expired.
        Index(
            "ix_processing_jobs_locked_at_running",
            "locked_at",
            postgresql_where=text("status = 'running'"),
        ),
        Index("ix_processing_jobs_document_id", "document_id"),
    )

    document: Mapped["Document"] = relationship(back_populates="jobs", lazy="raise")
