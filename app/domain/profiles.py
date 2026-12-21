"""Extraction profiles offered by the API.

The extraction schemas themselves (Pydantic models sent to the LLM) arrive in
stage 8; this module only describes what each profile accepts.
"""

from dataclasses import dataclass

from app.domain.enums import Profile

PDF = "application/pdf"
TEXT = "text/plain"


@dataclass(frozen=True, slots=True)
class ProfileDefinition:
    name: Profile
    description: str
    accepted_mime_types: tuple[str, ...]


PROFILES: dict[Profile, ProfileDefinition] = {
    Profile.INVOICE: ProfileDefinition(
        name=Profile.INVOICE,
        description="Supplier invoice: parties, dates, line items, taxes and totals.",
        accepted_mime_types=(PDF, TEXT),
    ),
    Profile.CUSTOMER_MESSAGE: ProfileDefinition(
        name=Profile.CUSTOMER_MESSAGE,
        description="Customer message: intent, urgency, order references and requested action.",
        accepted_mime_types=(TEXT,),
    ),
}
