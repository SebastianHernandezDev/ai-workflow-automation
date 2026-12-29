"""V-07: the customer_message rules, including the whole compatibility table."""

from datetime import date

import pytest

from app.domain.enums import Profile, ValidationStatus
from app.schemas.extraction import Intent, SuggestedAction
from app.services.validation import ValidationService
from app.validators.message_rules import ACTION_INTENTS, EMAIL_PATTERN
from tests.llm.samples import message

TODAY = date(2026, 12, 29)
BODY = "Hola, ¿dónde está mi pedido A 1001? Soy Ana, cliente 77-12, tel. +34 600 111 222."


def codes(data: dict[str, object], body: str = BODY, subject: str | None = "Pedido") -> list[str]:
    from app.llm.prompts import SourceContext

    service = ValidationService()
    ctx = service.context(body, TODAY, SourceContext(sender="ana@example.com", subject=subject))
    return [issue.code for issue in service.validate(Profile.CUSTOMER_MESSAGE, data, ctx).issues]


def test_sample_message_has_no_issue() -> None:
    assert codes(message()) == []


def test_reference_must_appear_in_subject_or_body() -> None:
    # Case, spaces and dashes are ignored: "a-1001" matches "A 1001".
    assert codes(message(references=[{"type": "order", "value": "a-1001"}])) == []
    invented = message(references=[{"type": "order", "value": "A-9999"}])
    assert codes(invented) == ["MSG_REFERENCE_NOT_IN_SOURCE"]
    in_subject = message(references=[{"type": "ticket", "value": "T-55"}])
    assert codes(in_subject, subject="Re: ticket T55") == []
    # Dots are not ignored for references.
    assert codes(message(references=[{"type": "order", "value": "A.1001"}])) == [
        "MSG_REFERENCE_NOT_IN_SOURCE"
    ]


def test_reference_error_sends_to_review() -> None:
    service = ValidationService()
    report = service.validate(
        Profile.CUSTOMER_MESSAGE,
        message(references=[{"type": "order", "value": "Z-1"}]),
        service.context(BODY, TODAY),
    )
    assert report.status is ValidationStatus.RULE_VIOLATIONS


def test_customer_fields_against_body_subject_and_sender() -> None:
    known = {
        "name": "Ana",
        "email": "ana@example.com",
        "phone": "+34600111222",
        "customer_id": "7712",
    }
    assert codes(message(customer=known)) == []
    guessed = {**known, "phone": "+34 999", "customer_id": "X-1"}
    assert codes(message(customer=guessed)) == ["MSG_CUSTOMER_FIELD_NOT_IN_SOURCE"] * 2


@pytest.mark.parametrize(
    ("email", "valid"),
    [
        ("ana@example.com", True),
        ("a.b+c@sub.example.org", True),
        ("ana@example", False),
        ("ana example@x.com", False),
        ("@example.com", False),
        ("ana@@example.com", False),
        ("ana@example..com", False),
    ],
)
def test_email_syntax(email: str, valid: bool) -> None:
    assert bool(EMAIL_PATTERN.fullmatch(email)) is valid


def test_invalid_email_is_a_warning() -> None:
    data = message(
        customer={"name": None, "email": "ana@example", "phone": None, "customer_id": None}
    )
    assert codes(data, body=BODY + " ana@example") == ["MSG_INVALID_EMAIL"]


def test_critical_must_be_escalated() -> None:
    critical = message(urgency="critical", suggested_action="check_order")
    assert codes(critical) == ["MSG_CRITICAL_NOT_ESCALATED"]
    assert codes(message(urgency="critical", suggested_action="escalate_to_human")) == []


COMPATIBLE = {
    "answer_question": {
        "product_question",
        "technical_support",
        "order_status",
        "billing_issue",
        "account_change",
        "other",
    },
    "check_order": {"order_status", "complaint", "return_or_refund", "cancellation"},
    "start_return": {"return_or_refund", "complaint"},
    "review_billing": {"billing_issue", "return_or_refund", "cancellation", "complaint"},
    "escalate_to_human": {i.value for i in Intent},
    "no_action": {i.value for i in Intent},
}


@pytest.mark.parametrize("action", [a.value for a in SuggestedAction])
@pytest.mark.parametrize("intent", [i.value for i in Intent])
def test_whole_compatibility_table(action: str, intent: str) -> None:
    found = codes(message(intent=intent, suggested_action=action))
    mismatch = "MSG_ACTION_INTENT_MISMATCH" in found
    assert mismatch is (intent not in COMPATIBLE[action])
    assert ("MSG_INTENT_OTHER" in found) is (intent == "other")


def test_table_is_the_approved_one() -> None:
    assert {a.value: {i.value for i in v} for a, v in ACTION_INTENTS.items()} == COMPATIBLE


def test_language_must_be_known() -> None:
    assert codes(message(language="xx")) == ["MSG_LANGUAGE_UNKNOWN"]
    assert codes(message(language="pt-BR")) == []  # normalized to "pt" by the schema
    assert codes(message(language=None)) == []
