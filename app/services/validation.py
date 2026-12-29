"""Runs a profile's business rules on a valid extraction (stage 8 design, V-1, V-2)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from app.domain.enums import Profile, ValidationStatus
from app.domain.profiles import PROFILES
from app.llm.prompts import SourceContext
from app.validators.context import Issue, RuleContext


@dataclass(frozen=True, slots=True)
class ValidationReport:
    issues: tuple[Issue, ...]

    @property
    def status(self) -> ValidationStatus:
        """``rule_violations`` with at least one error; warnings alone stay ``valid``."""
        if any(issue.is_error for issue in self.issues):
            return ValidationStatus.RULE_VIOLATIONS
        return ValidationStatus.VALID


class ValidationService:
    def __init__(self, tolerance_factor: Decimal = Decimal(1)) -> None:
        self.tolerance_factor = tolerance_factor

    def context(
        self, source_text: str, today: date, source: SourceContext | None = None
    ) -> RuleContext:
        return RuleContext(
            source_text=source_text,
            today=today,
            tolerance_factor=self.tolerance_factor,
            sender=source.sender if source else None,
            subject=source.subject if source else None,
            received_at=source.received_at if source else None,
        )

    def validate(
        self, profile: Profile, data: dict[str, Any], ctx: RuleContext
    ) -> ValidationReport:
        """``data`` is the stored JSON payload; it is parsed again into its model."""
        definition = PROFILES[profile]
        parsed = definition.output_model.model_validate(data)
        issues: list[Issue] = []
        for rule in definition.rules:
            found: Sequence[Issue] = rule.check(parsed, ctx)
            issues.extend(found)
            if rule.halts and found:
                break
        return ValidationReport(tuple(issues))
