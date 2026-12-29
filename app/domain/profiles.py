"""Extraction profiles: what each accepts and which schema and prompt it uses.

A third profile is a new entry here plus its schema and prompt files; the
pipeline does not change. Business rules join each profile in stage 8.
"""

from dataclasses import dataclass

from pydantic import BaseModel

from app.domain.enums import Profile
from app.schemas.extraction import SCHEMA_VERSION, CustomerMessageExtraction, InvoiceExtraction

PDF = "application/pdf"
TEXT = "text/plain"


@dataclass(frozen=True, slots=True)
class ProfileDefinition:
    name: Profile
    description: str
    accepted_mime_types: tuple[str, ...]
    output_model: type[BaseModel]
    schema_version: str
    prompt_version: str


PROFILES: dict[Profile, ProfileDefinition] = {
    Profile.INVOICE: ProfileDefinition(
        name=Profile.INVOICE,
        description="Supplier invoice: parties, dates, line items, taxes and totals.",
        accepted_mime_types=(PDF, TEXT),
        output_model=InvoiceExtraction,
        schema_version=SCHEMA_VERSION,
        prompt_version="v1",
    ),
    Profile.CUSTOMER_MESSAGE: ProfileDefinition(
        name=Profile.CUSTOMER_MESSAGE,
        description="Customer message: intent, urgency, order references and requested action.",
        accepted_mime_types=(TEXT,),
        output_model=CustomerMessageExtraction,
        schema_version=SCHEMA_VERSION,
        prompt_version="v1",
    ),
}
