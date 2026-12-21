from fastapi import APIRouter

from app.domain.profiles import PROFILES
from app.schemas.api import ProfileOut

router = APIRouter(prefix="/profiles", tags=["profiles"])


@router.get("", response_model=list[ProfileOut])
def list_profiles() -> list[ProfileOut]:
    return [
        ProfileOut(
            name=definition.name,
            description=definition.description,
            accepted_mime_types=list(definition.accepted_mime_types),
        )
        for definition in PROFILES.values()
    ]
