"""Business rules of the ``customer_message`` profile (stage 8 design, V-8)."""

import re

from app.domain.languages import ISO_639_1_CODES
from app.schemas.extraction import (
    CustomerMessageExtraction,
    Intent,
    SuggestedAction,
    Urgency,
)
from app.validators.context import Issue, Rule, RuleContext, error, warning
from app.validators.source_match import MESSAGE_REFERENCE_DROP, appears_in

# Conservative syntax check, enough for a warning: a local part, one "@" and a
# domain with at least one dot, with no whitespace anywhere.
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s.]+(\.[^@\s.]+)+$")

ANY_INTENT = frozenset(Intent)
# Approved compatibility table: profile configuration, reviewed in stage 9.
ACTION_INTENTS: dict[SuggestedAction, frozenset[Intent]] = {
    SuggestedAction.ANSWER_QUESTION: frozenset(
        {
            Intent.PRODUCT_QUESTION,
            Intent.TECHNICAL_SUPPORT,
            Intent.ORDER_STATUS,
            Intent.BILLING_ISSUE,
            Intent.ACCOUNT_CHANGE,
            Intent.OTHER,
        }
    ),
    SuggestedAction.CHECK_ORDER: frozenset(
        {Intent.ORDER_STATUS, Intent.COMPLAINT, Intent.RETURN_OR_REFUND, Intent.CANCELLATION}
    ),
    SuggestedAction.START_RETURN: frozenset({Intent.RETURN_OR_REFUND, Intent.COMPLAINT}),
    SuggestedAction.REVIEW_BILLING: frozenset(
        {Intent.BILLING_ISSUE, Intent.RETURN_OR_REFUND, Intent.CANCELLATION, Intent.COMPLAINT}
    ),
    SuggestedAction.ESCALATE_TO_HUMAN: ANY_INTENT,
    SuggestedAction.NO_ACTION: ANY_INTENT,
}


def references_in_source(data: CustomerMessageExtraction, ctx: RuleContext) -> list[Issue]:
    return [
        error(
            "MSG_REFERENCE_NOT_IN_SOURCE",
            f"Reference '{reference.value}' does not appear in the subject or body.",
            f"references[{index}].value",
        )
        for index, reference in enumerate(data.references)
        if not appears_in(reference.value, [ctx.subject, ctx.source_text], MESSAGE_REFERENCE_DROP)
    ]


def customer_fields_in_source(data: CustomerMessageExtraction, ctx: RuleContext) -> list[Issue]:
    sources = [ctx.source_text, ctx.subject, ctx.sender]
    issues = []
    for name in ("email", "phone", "customer_id"):
        value = getattr(data.customer, name)
        if value is not None and not appears_in(value, sources, MESSAGE_REFERENCE_DROP):
            issues.append(
                warning(
                    "MSG_CUSTOMER_FIELD_NOT_IN_SOURCE",
                    f"customer.{name} does not appear in the body, subject or sender.",
                    f"customer.{name}",
                )
            )
    return issues


def email_syntax(data: CustomerMessageExtraction, ctx: RuleContext) -> list[Issue]:
    email = data.customer.email
    if email is not None and not EMAIL_PATTERN.fullmatch(email):
        return [
            warning(
                "MSG_INVALID_EMAIL",
                f"customer.email '{email}' is not a valid email address.",
                "customer.email",
            )
        ]
    return []


def critical_escalated(data: CustomerMessageExtraction, ctx: RuleContext) -> list[Issue]:
    if data.urgency is Urgency.CRITICAL and data.suggested_action is not (
        SuggestedAction.ESCALATE_TO_HUMAN
    ):
        return [
            warning(
                "MSG_CRITICAL_NOT_ESCALATED",
                "Urgency is critical but the suggested action is "
                f"'{data.suggested_action.value}', not escalate_to_human.",
                "suggested_action",
            )
        ]
    return []


def action_matches_intent(data: CustomerMessageExtraction, ctx: RuleContext) -> list[Issue]:
    if data.intent not in ACTION_INTENTS[data.suggested_action]:
        return [
            warning(
                "MSG_ACTION_INTENT_MISMATCH",
                f"Suggested action '{data.suggested_action.value}' does not fit intent "
                f"'{data.intent.value}'.",
                "suggested_action",
            )
        ]
    return []


def intent_other(data: CustomerMessageExtraction, ctx: RuleContext) -> list[Issue]:
    if data.intent is Intent.OTHER:
        return [warning("MSG_INTENT_OTHER", "The intent could not be classified.", "intent")]
    return []


def language_known(data: CustomerMessageExtraction, ctx: RuleContext) -> list[Issue]:
    if data.language is not None and data.language not in ISO_639_1_CODES:
        return [
            warning(
                "MSG_LANGUAGE_UNKNOWN",
                f"Language '{data.language}' is not an ISO 639-1 code.",
                "language",
            )
        ]
    return []


MESSAGE_RULES: tuple[Rule, ...] = (
    Rule("references_in_source", references_in_source),
    Rule("customer_fields_in_source", customer_fields_in_source),
    Rule("email_syntax", email_syntax),
    Rule("critical_escalated", critical_escalated),
    Rule("action_matches_intent", action_matches_intent),
    Rule("intent_other", intent_other),
    Rule("language_known", language_known),
)
