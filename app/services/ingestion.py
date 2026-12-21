"""Accepting files and messages: checks, de-duplication, storage and enqueueing.

A document and its first job are created in one transaction, so an accepted
document always has work queued for it.
"""

import hashlib
import json
from dataclasses import dataclass
from typing import BinaryIO

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import FileTooLargeError, UnsupportedFileTypeError
from app.db import repositories
from app.db.models import Document
from app.domain.enums import Profile, SourceType
from app.domain.profiles import PROFILES
from app.processing.file_checks import detect_type, read_limited, sanitize_filename
from app.processing.storage import FileStorage

DUPLICATE_CONSTRAINT = "uq_documents_profile_content_sha256"


@dataclass(frozen=True, slots=True)
class IngestionResult:
    document: Document
    duplicate: bool


@dataclass(frozen=True, slots=True)
class MessageInput:
    sender: str
    subject: str | None
    body: str


class IngestionService:
    def __init__(self, db: Session, storage: FileStorage, max_bytes: int) -> None:
        self.db = db
        self.storage = storage
        self.max_bytes = max_bytes

    def ingest_file(
        self, stream: BinaryIO, filename: str | None, profile: Profile
    ) -> IngestionResult:
        content = read_limited(stream, self.max_bytes)
        detected = detect_type(content)
        if detected.mime_type not in PROFILES[profile].accepted_mime_types:
            raise UnsupportedFileTypeError(
                f"Profile '{profile.value}' does not accept {detected.mime_type} files."
            )
        sha256 = hashlib.sha256(content).hexdigest()

        existing = repositories.find_by_content(self.db, profile, sha256)
        if existing is not None:
            return IngestionResult(existing, duplicate=True)

        stored = self.storage.save(
            content, profile=profile, sha256=sha256, extension=detected.extension
        )
        document = Document(
            source_type=SourceType.FILE,
            profile=profile,
            original_filename=sanitize_filename(filename),
            mime_type=detected.mime_type,
            size_bytes=len(content),
            content_sha256=sha256,
            storage_path=stored.path,
        )
        try:
            return self._persist(document, profile, sha256)
        except BaseException:
            # Only remove a file this request created: an existing one may
            # belong to a document committed by another request.
            if stored.created:
                self.storage.delete(stored.path)
            raise

    def ingest_message(self, message: MessageInput) -> IngestionResult:
        body_bytes = message.body.encode("utf-8")
        if len(body_bytes) > self.max_bytes:
            raise FileTooLargeError(f"The message body exceeds {self.max_bytes} bytes.")
        profile = Profile.CUSTOMER_MESSAGE
        canonical = json.dumps(
            {"sender": message.sender, "subject": message.subject, "body": message.body},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        sha256 = hashlib.sha256(canonical).hexdigest()

        existing = repositories.find_by_content(self.db, profile, sha256)
        if existing is not None:
            return IngestionResult(existing, duplicate=True)

        document = Document(
            source_type=SourceType.MESSAGE,
            profile=profile,
            size_bytes=len(canonical),
            content_sha256=sha256,
            # Normalization (stage 6) will clean this text before extraction.
            normalized_text=message.body,
            source_metadata={"sender": message.sender, "subject": message.subject},
        )
        return self._persist(document, profile, sha256)

    def _persist(self, document: Document, profile: Profile, sha256: str) -> IngestionResult:
        try:
            repositories.add_document_with_job(self.db, document)
            self.db.commit()
        except IntegrityError as exc:
            self.db.rollback()
            # A concurrent request stored the same content first.
            if DUPLICATE_CONSTRAINT not in str(exc.orig):
                raise
            existing = repositories.find_by_content(self.db, profile, sha256)
            if existing is None:
                raise
            return IngestionResult(existing, duplicate=True)
        except BaseException:
            self.db.rollback()
            raise
        return IngestionResult(document, duplicate=False)
