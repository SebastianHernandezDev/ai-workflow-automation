from fastapi import APIRouter, Request, Response, status

from app.api.routes.documents import PROBLEMS, IngestionDep, accepted_response
from app.schemas.api import AcceptedDocumentOut, MessageIn
from app.services.ingestion import MessageInput

router = APIRouter(prefix="/messages", tags=["messages"])


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=AcceptedDocumentOut,
    responses={200: {"description": "Duplicate of an existing message"}, **PROBLEMS},
)
def submit_message(
    message: MessageIn, request: Request, response: Response, service: IngestionDep
) -> AcceptedDocumentOut:
    """Accept a customer message (profile ``customer_message``) for extraction."""
    result = service.ingest_message(
        MessageInput(sender=message.sender, subject=message.subject, body=message.body)
    )
    return accepted_response(result, request, response)
