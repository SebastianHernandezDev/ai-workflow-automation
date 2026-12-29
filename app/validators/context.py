"""What a business rule receives and what it returns (stage 8 design, V-1).

A rule is a pure function ``(data, ctx) -> list[Issue]``: it reads the
validated extraction and the context, and touches neither the database nor
the LLM, so it is tested without infrastructure.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.domain.enums import Severity

MAX_MESSAGE_CHARS = 1000  # validation_issues.message is VARCHAR(1000)


@dataclass(frozen=True, slots=True)
class Issue:
    """One business-rule finding, stored in ``validation_issues``."""

    code: str
    severity: Severity
    message: str
    field_path: str | None = None
    details: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if len(self.message) > MAX_MESSAGE_CHARS:
            object.__setattr__(self, "message", self.message[: MAX_MESSAGE_CHARS - 3] + "...")

    @property
    def is_error(self) -> bool:
        return self.severity is Severity.ERROR


def error(code: str, message: str, field_path: str | None = None, **details: Any) -> Issue:
    return Issue(code, Severity.ERROR, message, field_path, details or None)


def warning(code: str, message: str, field_path: str | None = None, **details: Any) -> Issue:
    return Issue(code, Severity.WARNING, message, field_path, details or None)


@dataclass(frozen=True, slots=True)
class RuleContext:
    """Everything a rule needs besides the extraction itself.

    ``today`` is injected (UTC) so that no rule depends on the clock.
    """

    source_text: str
    today: date
    tolerance_factor: Decimal = Decimal(1)
    sender: str | None = None
    subject: str | None = None
    received_at: datetime | None = None


RuleCheck = Callable[[Any, RuleContext], list[Issue]]


@dataclass(frozen=True, slots=True)
class Rule:
    """A named rule. ``halts``: when it reports anything, later rules are skipped."""

    name: str
    check: RuleCheck
    halts: bool = False
