"""Data access for documents and jobs. Parameterized SQLAlchemy queries only."""

import uuid

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, joinedload

from app.db.models import Document, ExtractionResult, ProcessingError, ProcessingJob
from app.domain.enums import DocumentStatus, JobStatus, Profile

ACTIVE_JOB_STATUSES = (JobStatus.QUEUED, JobStatus.RUNNING)


def get_document(
    db: Session, document_id: uuid.UUID, *, for_update: bool = False
) -> Document | None:
    query = select(Document).where(Document.id == document_id)
    if for_update:
        query = query.with_for_update()
    return db.scalars(query).one_or_none()


def get_document_with_result(db: Session, document_id: uuid.UUID) -> Document | None:
    return db.scalars(
        select(Document)
        .where(Document.id == document_id)
        .options(joinedload(Document.current_result).selectinload(ExtractionResult.issues))
    ).one_or_none()


def find_by_content(db: Session, profile: Profile, content_sha256: str) -> Document | None:
    return db.scalars(
        select(Document).where(
            Document.profile == profile, Document.content_sha256 == content_sha256
        )
    ).one_or_none()


def list_documents(
    db: Session,
    *,
    status: DocumentStatus | None,
    profile: Profile | None,
    before_id: uuid.UUID | None,
    limit: int,
) -> list[Document]:
    """Newest first. UUIDv7 ids are time-ordered, so ``id`` doubles as the cursor."""
    query = select(Document).order_by(Document.id.desc()).limit(limit)
    if status is not None:
        query = query.where(Document.status == status)
    if profile is not None:
        query = query.where(Document.profile == profile)
    if before_id is not None:
        query = query.where(Document.id < before_id)
    return list(db.scalars(query))


def latest_error(db: Session, document_id: uuid.UUID) -> ProcessingError | None:
    return db.scalars(
        select(ProcessingError)
        .where(ProcessingError.document_id == document_id)
        .order_by(ProcessingError.created_at.desc(), ProcessingError.id.desc())
        .limit(1)
    ).one_or_none()


def has_active_job(db: Session, document_id: uuid.UUID) -> bool:
    return bool(
        db.scalar(
            select(
                exists().where(
                    ProcessingJob.document_id == document_id,
                    ProcessingJob.status.in_(ACTIVE_JOB_STATUSES),
                )
            )
        )
    )


def add_document_with_job(db: Session, document: Document) -> Document:
    """Insert the document and its first queued job (the caller commits)."""
    document.status = DocumentStatus.QUEUED
    db.add(document)
    db.flush()
    db.add(ProcessingJob(document_id=document.id))
    db.flush()
    return document


def add_job(db: Session, document: Document) -> ProcessingJob:
    job = ProcessingJob(document_id=document.id)
    db.add(job)
    document.status = DocumentStatus.QUEUED
    db.flush()
    return job
