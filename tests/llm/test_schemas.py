"""Extraction schemas v1.0: shape checks (layer 1), L-05 and L-09."""

from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.llm.anthropic_provider import output_schema
from app.schemas.extraction import CustomerMessageExtraction, InvoiceExtraction
from tests.llm.samples import as_json, invoice, message


def test_valid_invoice_keeps_exact_decimals() -> None:
    parsed = InvoiceExtraction.model_validate_json(as_json(invoice()))
    assert parsed.line_items[0].unit_price == Decimal("0.0049")
    # L-09: amounts are stored as the exact decimal strings, never via float.
    dumped = parsed.model_dump(mode="json")
    assert dumped["total"] == "1493.75"
    assert dumped["line_items"][0]["unit_price"] == "0.0049"
    assert dumped["line_items"][0]["amount"] == "1234.50"


def test_l09_numbers_with_many_digits_survive() -> None:
    parsed = InvoiceExtraction.model_validate_json(as_json(invoice(total="0.1000000000000000055")))
    assert parsed.model_dump(mode="json")["total"] == "0.1000000000000000055"


@pytest.mark.parametrize("value", ["NaN", "Infinity", "12,50", "abc"])
def test_amount_rejects_non_numbers(value: str) -> None:
    with pytest.raises(ValidationError):
        InvoiceExtraction.model_validate_json(as_json(invoice(total=value)))


def test_currency_is_normalized_and_must_exist() -> None:
    assert InvoiceExtraction.model_validate_json(as_json(invoice(currency=" eur "))).currency == (
        "EUR"
    )
    for bad in ("EU", "EURO", "ABC"):
        with pytest.raises(ValidationError):
            InvoiceExtraction.model_validate_json(as_json(invoice(currency=bad)))


@pytest.mark.parametrize("kind", ["invoice", "credit_note", "proforma", "receipt", "other"])
@pytest.mark.parametrize("field", ["global_discount", "withholding_total"])
def test_c3_c4_negative_deductions_are_rejected(field: str, kind: str) -> None:
    # U6-30, U6-31 and V-10: also on credit notes, whose sign normalization
    # never negates these two fields.
    with pytest.raises(ValidationError):
        InvoiceExtraction.model_validate_json(
            as_json(invoice(document_kind=kind, **{field: "-5.00"}))
        )


def test_every_key_is_required_and_extra_keys_are_forbidden() -> None:
    data = invoice()
    del data["due_date"]
    with pytest.raises(ValidationError):
        InvoiceExtraction.model_validate_json(as_json(data))
    with pytest.raises(ValidationError):
        InvoiceExtraction.model_validate_json(as_json(invoice(confidence=0.9)))


def test_line_item_limit_and_description() -> None:
    line = invoice()["line_items"][0]
    with pytest.raises(ValidationError):
        InvoiceExtraction.model_validate_json(as_json(invoice(line_items=[line] * 201)))
    with pytest.raises(ValidationError):
        InvoiceExtraction.model_validate_json(
            as_json(invoice(line_items=[{**line, "description": "   "}]))
        )


def test_message_language_is_reduced_to_primary_subtag() -> None:
    assert (
        CustomerMessageExtraction.model_validate_json(as_json(message(language="es-ES"))).language
        == "es"
    )
    with pytest.raises(ValidationError):
        CustomerMessageExtraction.model_validate_json(as_json(message(language="spa")))


@pytest.mark.parametrize("summary", ["", "x" * 401])
def test_message_summary_length(summary: str) -> None:
    with pytest.raises(ValidationError):
        CustomerMessageExtraction.model_validate_json(as_json(message(summary=summary)))


def test_message_enums_and_limits() -> None:
    with pytest.raises(ValidationError):
        CustomerMessageExtraction.model_validate_json(as_json(message(intent="refund")))
    with pytest.raises(ValidationError):
        CustomerMessageExtraction.model_validate_json(as_json(message(products=["p"] * 21)))
    with pytest.raises(ValidationError):
        CustomerMessageExtraction.model_validate_json(
            as_json(message(references=[{"type": "order", "value": ""}]))
        )


# --- L-05: the schema sent to the API ---------------------------------------

# JSON Schema keywords the structured-output schema may contain after
# transform_schema. Anything else (nullable, minLength, pattern...) is a 400
# on recent models or cannot be enforced on a fallback model.
ALLOWED_KEYWORDS = {
    "type",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "anyOf",
    "enum",
    "description",
    "title",
    "$defs",
    "$ref",
    "format",
}


def _walk(node: Any, path: str = "#") -> list[str]:
    problems: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in ALLOWED_KEYWORDS:
                problems.append(f"{path}: {key}")
            if key in ("properties", "$defs"):
                for name, child in value.items():
                    problems += _walk(child, f"{path}/{key}/{name}")
            elif key in ("items",):
                problems += _walk(value, f"{path}/{key}")
            elif key == "anyOf":
                for index, child in enumerate(value):
                    problems += _walk(child, f"{path}/anyOf/{index}")
        if node.get("type") == "object":
            if node.get("additionalProperties") is not False:
                problems.append(f"{path}: additionalProperties is not false")
            if set(node.get("required", [])) != set(node.get("properties", {})):
                problems.append(f"{path}: not every property is required")
    return problems


@pytest.mark.parametrize("model", [InvoiceExtraction, CustomerMessageExtraction])
def test_l05_sent_schema_uses_only_supported_keywords(model: type[BaseModel]) -> None:
    schema = output_schema(model)
    assert _walk(schema) == []
    # The constraints moved out of the schema are still in the descriptions.
    assert "maxItems: 200" in str(schema) or model is not InvoiceExtraction
