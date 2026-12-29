"""Versioned prompts and the construction of the user message.

The system prompts live in ``app/llm/prompts/<profile>_<version>.md``, separate
from code. The document goes into the user message between delimiters, and any
delimiter-like text inside the document is neutralized so the document cannot
close its own block (design H-7, layers 1 and 2).
"""

import re
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from importlib import resources

from app.domain.enums import Profile

_DELIMITER = re.compile(r"<(\s*/?\s*)(document|message_metadata)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class SourceContext:
    """Metadata that reaches the prompt besides the text (messages only)."""

    sender: str | None = None
    subject: str | None = None
    received_at: datetime | None = None


@cache
def system_prompt(profile: Profile, version: str) -> str:
    name = f"{profile.value}_{version}.md"
    return resources.files("app.llm").joinpath("prompts", name).read_text(encoding="utf-8")


def neutralize_delimiters(text: str) -> str:
    """Turn ``<document>``, ``</document>`` and the metadata tags into inert text."""
    return _DELIMITER.sub(lambda match: f"&lt;{match.group(1)}{match.group(2)}", text)


def _metadata_value(value: str | None) -> str:
    # One line per field: a line break in a subject cannot forge another field.
    return neutralize_delimiters(" ".join((value or "").split()))


def user_message(text: str, context: SourceContext | None = None) -> str:
    parts: list[str] = []
    if context is not None and any(
        value is not None for value in (context.sender, context.subject, context.received_at)
    ):
        lines = [
            f"sender: {_metadata_value(context.sender)}",
            f"subject: {_metadata_value(context.subject)}",
            f"received_at: {context.received_at.isoformat() if context.received_at else ''}",
        ]
        parts.append("<message_metadata>\n" + "\n".join(lines) + "\n</message_metadata>")
    parts.append(f"<document>\n{neutralize_delimiters(text)}\n</document>")
    return "\n\n".join(parts)
