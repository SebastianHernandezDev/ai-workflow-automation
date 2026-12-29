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

_DELIMITER = re.compile(
    r"<(\s*/?\s*)(document|message_metadata|previous_answer|validation_errors)", re.IGNORECASE
)
REPAIR_PROMPT_VERSION = "v1"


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
    """Turn ``<document>``, ``</document>`` and the other block tags into inert text."""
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


@cache
def repair_instructions(version: str = REPAIR_PROMPT_VERSION) -> str:
    return (
        resources.files("app.llm")
        .joinpath("prompts", f"repair_{version}.md")
        .read_text(encoding="utf-8")
    )


def repair_system_prompt(profile: Profile, version: str) -> str:
    """The profile's own instructions followed by the repair instructions."""
    return system_prompt(profile, version) + "\n\n" + repair_instructions()


def repair_message(
    text: str, previous_answer: str, errors: list[str], context: SourceContext | None = None
) -> str:
    """Single-turn repair request (stage 8 design, V-3): every block is neutralized."""
    first = user_message(text, context)
    answer = neutralize_delimiters(previous_answer)
    error_lines = "\n".join(neutralize_delimiters(" ".join(line.split())) for line in errors)
    return (
        f"{first}\n\n<previous_answer>\n{answer}\n</previous_answer>"
        f"\n\n<validation_errors>\n{error_lines}\n</validation_errors>"
    )
