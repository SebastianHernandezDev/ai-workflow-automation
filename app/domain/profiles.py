"""Extraction profiles: what each accepts and which schema and prompt it uses.

A third profile is a new entry here plus its schema and prompt files; the
pipeline does not change. ``rules`` run in order on every valid result
(stage 8 design, V-1).
"""

from dataclasses import dataclass

from pydantic import BaseModel

from app.domain.enums import Profile
from app.schemas.extraction import SCHEMA_VERSION, CustomerMessageExtraction, InvoiceExtraction
from app.validators.context import Rule
from app.validators.invoice_rules import INVOICE_RULES
from app.validators.message_rules import MESSAGE_RULES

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
    rules: tuple[Rule, ...] = ()


PROFILES: dict[Profile, ProfileDefinition] = {
    Profile.INVOICE: ProfileDefinition(
        name=Profile.INVOICE,
        description="Supplier invoice: parties, dates, line items, taxes and totals.",
        accepted_mime_types=(PDF, TEXT),
        output_model=InvoiceExtraction,
        schema_version=SCHEMA_VERSION,
        prompt_version="v1",
        rules=INVOICE_RULES,
    ),
    Profile.CUSTOMER_MESSAGE: ProfileDefinition(
        name=Profile.CUSTOMER_MESSAGE,
        description="Customer message: intent, urgency, order references and requested action.",
        accepted_mime_types=(TEXT,),
        output_model=CustomerMessageExtraction,
        schema_version=SCHEMA_VERSION,
        prompt_version="v1",
        rules=MESSAGE_RULES,
    ),
}
