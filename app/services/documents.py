"""Reading, listing and reprocessing documents."""

import uuid
from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import ConflictError, NotFoundError
from app.db import repositories
from app.db.models import Document, ProcessingError
from app.domain.enums import DocumentStatus, Profile

ACTIVE_JOB_INDEX = "uq_processing_jobs_document_id_active"


@dataclass(frozen=True, slots=True)
class DocumentDetails:
    document: Document
    last_error: ProcessingError | None


@dataclass(frozen=True, slots=True)
class DocumentPage:
    items: list[Document]
    next_cursor: uuid.UUID | None


class DocumentService:
    def __init__(self, db: Session) -> None:
        self.db = db

    def get(self, document_id: uuid.UUID) -> DocumentDetails:
        document = repositories.get_document_with_result(self.db, document_id)
        if document is None:
            raise NotFoundError("Document not found.")
        return DocumentDetails(document, repositories.latest_error(self.db, document_id))

    def list(
        self,
        *,
        status: DocumentStatus | None,
        profile: Profile | None,
        cursor: uuid.UUID | None,
        limit: int,
    ) -> DocumentPage:
        # Fetch one extra row to know whether another page exists.
        rows = repositories.list_documents(
            self.db, status=status, profile=profile, before_id=cursor, limit=limit + 1
        )
        items = rows[:limit]
        next_cursor = items[-1].id if len(rows) > limit else None
        return DocumentPage(items, next_cursor)

    def reprocess(self, document_id: uuid.UUID) -> Document:
        """Queue a new job; fails with ConflictError while one is queued or running."""
        try:
            document = repositories.get_document(self.db, document_id, for_update=True)
            if document is None:
                raise NotFoundError("Document not found.")
            if repositories.has_active_job(self.db, document_id):
                raise ConflictError("The document already has a queued or running job.")
            repositories.add_job(self.db, document)
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            if ACTIVE_JOB_INDEX in str(exc.orig):
                raise ConflictError("The document already has a queued or running job.") from None
            raise
        except BaseException:
            self.db.rollback()
            raise
        return document
