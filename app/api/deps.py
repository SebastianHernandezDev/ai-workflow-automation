"""FastAPI dependencies: settings, database session, storage, authentication."""

import hmac
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyHeader
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AuthenticationError
from app.processing.storage import FileStorage
from app.services.documents import DocumentService
from app.services.ingestion import IngestionService

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def get_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def get_session(request: Request) -> Iterator[Session]:
    with request.app.state.session_factory() as session:
        yield session


def get_storage(request: Request) -> FileStorage:
    storage: FileStorage = request.app.state.storage
    return storage


SettingsDep = Annotated[Settings, Depends(get_settings)]
SessionDep = Annotated[Session, Depends(get_session)]


def require_api_key(
    settings: SettingsDep, api_key: Annotated[str | None, Security(api_key_header)]
) -> None:
    expected = settings.api_key.get_secret_value().encode()
    # compare_digest takes the same time wherever the first difference is.
    # Same message for a missing and a wrong key.
    if api_key is None or not hmac.compare_digest(api_key.encode(), expected):
        raise AuthenticationError("A valid API key is required in the X-API-Key header.")


def get_ingestion_service(
    db: SessionDep, settings: SettingsDep, storage: Annotated[FileStorage, Depends(get_storage)]
) -> IngestionService:
    return IngestionService(db, storage, settings.max_upload_bytes)


def get_document_service(db: SessionDep) -> DocumentService:
    return DocumentService(db)
