"""Valid answers for the v1.0 schemas, as the model would write them."""

import copy
import json
from typing import Any

INVOICE: dict[str, Any] = {
    "document_kind": "invoice",
    "invoice_number": "F-2026-0042",
    "referenced_invoice_number": None,
    "issue_date": "2026-03-03",
    "due_date": None,
    "currency": "EUR",
    "supplier": {
        "name": "Example Supplies SL",
        "tax_id": "B12345678",
        "address": "Calle Mayor 1, 28001 Madrid",
        "email": None,
    },
    "customer": {"name": "Acme SA", "tax_id": None, "address": None, "email": None},
    "line_items": [
        {
            "description": "Consulting hours",
            "quantity": "10",
            "unit_price": "0.0049",
            "amount": "1234.50",
            "tax_rate": "21",
        }
    ],
    "line_amounts_include_tax": False,
    "subtotal": "1234.50",
    "global_discount": None,
    "tax_total": "259.25",
    "withholding_total": None,
    "total": "1493.75",
}

MESSAGE: dict[str, Any] = {
    "language": "es",
    "intent": "order_status",
    "urgency": "medium",
    "sentiment": "neutral",
    "customer": {"name": "Ana", "email": "ana@example.com", "phone": None, "customer_id": None},
    "references": [{"type": "order", "value": "A-1001"}],
    "products": [],
    "summary": "La clienta pregunta por el estado del pedido A-1001.",
    "suggested_action": "check_order",
}


def invoice(**changes: Any) -> dict[str, Any]:
    data = copy.deepcopy(INVOICE)
    data.update(changes)
    return data


def message(**changes: Any) -> dict[str, Any]:
    data = copy.deepcopy(MESSAGE)
    data.update(changes)
    return data


def as_json(data: dict[str, Any]) -> str:
    return json.dumps(data)
