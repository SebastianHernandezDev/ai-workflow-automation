"""``validation_issues``: business-rule findings for one extraction result."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, StrEnumType, created_at_column, enum_check, uuid_pk
from app.domain.enums import Severity

if TYPE_CHECKING:
    from app.db.models.extraction_result import ExtractionResult


class ValidationIssue(Base):
    __tablename__ = "validation_issues"

    id: Mapped[uuid.UUID] = uuid_pk()
    created_at: Mapped[datetime] = created_at_column()
    result_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("extraction_results.id", ondelete="CASCADE")
    )
    field_path: Mapped[str | None] = mapped_column(String(255))
    code: Mapped[str] = mapped_column(String(64))
    severity: Mapped[Severity] = mapped_column(StrEnumType(Severity, 8))
    message: Mapped[str] = mapped_column(String(1000))
    # Structured context, e.g. expected/actual amounts and tolerance (D-6).
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))

    __table_args__ = (
        enum_check("severity", Severity),
        CheckConstraint("code ~ '^[A-Z][A-Z0-9_]{2,63}$'", name="code_format"),
        Index("ix_validation_issues_result_id", "result_id"),
        Index("ix_validation_issues_code", "code"),
    )

    result: Mapped["ExtractionResult"] = relationship(back_populates="issues", lazy="raise")
