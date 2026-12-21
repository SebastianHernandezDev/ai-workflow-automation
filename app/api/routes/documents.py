import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, status

from app.api.deps import get_document_service, get_ingestion_service
from app.db.models import Document
from app.domain.enums import DocumentStatus, Profile
from app.schemas.api import (
    AcceptedDocumentOut,
    DocumentDetailOut,
    DocumentOut,
    DocumentPageOut,
    ErrorSummaryOut,
    ProblemOut,
    ResultSummaryOut,
)
from app.services.documents import DocumentService
from app.services.ingestion import IngestionResult, IngestionService

router = APIRouter(prefix="/documents", tags=["documents"])

IngestionDep = Annotated[IngestionService, Depends(get_ingestion_service)]
DocumentsDep = Annotated[DocumentService, Depends(get_document_service)]

PROBLEMS: dict[int | str, dict[str, Any]] = {
    code: {"model": ProblemOut, "content": {"application/problem+json": {}}}
    for code in (400, 401, 404, 409, 413, 415, 422)
}


def accepted_response(
    result: IngestionResult, request: Request, response: Response
) -> AcceptedDocumentOut:
    """202 with Location for a new document; 200 for a duplicate (no new job)."""
    document = result.document
    if result.duplicate:
        response.status_code = status.HTTP_200_OK
    else:
        response.status_code = status.HTTP_202_ACCEPTED
        response.headers["Location"] = str(
            request.url_for("get_document", document_id=document.id).path
        )
    return AcceptedDocumentOut(
        **DocumentOut.model_validate(document).model_dump(), duplicate=result.duplicate
    )


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AcceptedDocumentOut,
    responses={200: {"description": "Duplicate of an existing document"}, **PROBLEMS},
)
def upload_document(
    request: Request,
    response: Response,
    service: IngestionDep,
    file: Annotated[UploadFile, File(description="PDF with text, or UTF-8 text")],
    profile: Annotated[Profile, Form()],
) -> AcceptedDocumentOut:
    """Accept a file for extraction. Processing happens in the background."""
    result = service.ingest_file(file.file, file.filename, profile)
    return accepted_response(result, request, response)


@router.get("", response_model=DocumentPageOut, responses=PROBLEMS)
def list_documents(
    service: DocumentsDep,
    status_filter: Annotated[DocumentStatus | None, Query(alias="status")] = None,
    profile: Profile | None = None,
    cursor: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> DocumentPageOut:
    """Newest first. Pass ``next_cursor`` from a page as ``cursor`` to get the next one."""
    page = service.list(status=status_filter, profile=profile, cursor=cursor, limit=limit)
    return DocumentPageOut(
        items=[DocumentOut.model_validate(item) for item in page.items],
        next_cursor=page.next_cursor,
    )


@router.get("/{document_id}", response_model=DocumentDetailOut, responses=PROBLEMS)
def get_document(document_id: uuid.UUID, service: DocumentsDep) -> DocumentDetailOut:
    details = service.get(document_id)
    document = details.document
    return DocumentDetailOut(
        **DocumentOut.model_validate(document).model_dump(),
        current_result=(
            ResultSummaryOut.model_validate(document.current_result)
            if document.current_result is not None
            else None
        ),
        last_error=(
            ErrorSummaryOut.model_validate(details.last_error)
            if details.last_error is not None
            else None
        ),
    )


@router.post(
    "/{document_id}/reprocess",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DocumentOut,
    responses=PROBLEMS,
)
def reprocess_document(
    document_id: uuid.UUID, service: DocumentsDep, request: Request, response: Response
) -> Document:
    """Queue the document again. 409 while a job is already queued or running."""
    document = service.reprocess(document_id)
    response.headers["Location"] = str(
        request.url_for("get_document", document_id=document.id).path
    )
    return document
