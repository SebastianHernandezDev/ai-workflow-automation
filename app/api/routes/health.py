from fastapi import APIRouter
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.responses import Response

from app.api.deps import SessionDep
from app.core.errors import ServiceUnavailableError
from app.schemas.api import HealthOut

router = APIRouter(tags=["health"])


@router.get(
    "/health",
    response_model=HealthOut,
    responses={503: {"description": "The database is not reachable"}},
)
def health(db: SessionDep, response: Response) -> HealthOut:
    """Liveness and database readiness. Does not require an API key."""
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise ServiceUnavailableError("The database is not reachable.") from None
    response.headers["Cache-Control"] = "no-store"
    return HealthOut(status="ok", database="ok")
