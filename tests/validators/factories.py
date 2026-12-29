"""Builders for validated extractions used by the rule tests."""

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from app.schemas.extraction import CustomerMessageExtraction, InvoiceExtraction
from tests.llm.samples import invoice, message

Num = str | int | Decimal | None


def _s(value: Num) -> str | None:
    return None if value is None else str(value)


def amounts(
    lines: Sequence[Num],
    *,
    F: bool | None = True,
    D: Num = None,
    S: Num = None,
    T: Num = None,
    W: Num = None,
    G: Num = None,
    rates: Sequence[Num] | None = None,
    currency: str = "EUR",
    kind: str = "invoice",
    **changes: Any,
) -> InvoiceExtraction:
    """An invoice that carries only the amounts under test (revision 6 symbols).

    ``rates`` defaults to 10 % and 21 % alternately, as in the design examples.
    """
    rates = rates if rates is not None else [("10", "21")[i % 2] for i in range(len(lines))]
    data = invoice(
        document_kind=kind,
        currency=currency,
        line_items=[
            {
                "description": f"Line {i}",
                "quantity": None,
                "unit_price": None,
                "amount": _s(amount),
                "tax_rate": _s(rate),
            }
            for i, (amount, rate) in enumerate(zip(lines, rates, strict=True))
        ],
        line_amounts_include_tax=F,
        subtotal=_s(S),
        global_discount=_s(D),
        tax_total=_s(T),
        withholding_total=_s(W),
        total=_s(G),
        **changes,
    )
    return InvoiceExtraction.model_validate(data)


def invoice_model(**changes: Any) -> InvoiceExtraction:
    return InvoiceExtraction.model_validate(invoice(**changes))


def message_model(**changes: Any) -> CustomerMessageExtraction:
    return CustomerMessageExtraction.model_validate(message(**changes))
