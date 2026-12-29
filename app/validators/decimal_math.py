"""Exact decimal arithmetic for the invoice rules (stage 8 design, V-4).

- Every computation runs in a local ``Decimal`` context with 60 digits, so no
  sum or product of printed amounts is rounded (hypothesis H6).
- ``exact_product`` traps ``Inexact``: if ``q x p`` ever needed rounding the
  rule fails loudly instead of comparing a rounded value.
- Tolerances are never rounded.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Context, Decimal, Inexact, localcontext

from app.domain.currencies import MINOR_UNITS
from app.schemas.extraction import DocumentKind, InvoiceExtraction

PRECISION = 60
TWO = Decimal(2)


def _context(*, trap_inexact: bool) -> Context:
    context = Context(prec=PRECISION)
    context.traps[Inexact] = trap_inexact
    return context


@contextmanager
def exact() -> Iterator[None]:
    """Run a block with 60-digit precision (no rounding in practice)."""
    with localcontext(_context(trap_inexact=False)):
        yield


def exact_product(a: Decimal, b: Decimal) -> Decimal:
    """``a x b`` with ``Inexact`` trapped (H6)."""
    with localcontext(_context(trap_inexact=True)):
        return a * b


def minor_unit(currency: str | None) -> Decimal | None:
    """u: the smallest unit of the currency, or None when it has none (P-U)."""
    if currency is None:
        return None
    digits = MINOR_UNITS.get(currency)
    if digits is None:
        return None
    return Decimal(1).scaleb(-digits)


def half_unit(u: Decimal, factor: Decimal) -> Decimal:
    """h = u/2 x AMOUNT_TOLERANCE_FACTOR."""
    with localcontext(_context(trap_inexact=True)):
        return u / TWO * factor


def decimal_step(value: Decimal) -> Decimal:
    """Value of one unit in the last printed decimal: 45.457 -> 0.001, 10 -> 1."""
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int):  # NaN or infinity; the schema rejects them
        raise ValueError("not a finite decimal")
    return Decimal(1).scaleb(min(exponent, 0))


def is_integer(value: Decimal) -> bool:
    return value == value.to_integral_value()


def line_tolerance(quantity: Decimal, unit_price: Decimal, u: Decimal, factor: Decimal) -> Decimal:
    """tol_line = u/2 + |q|·ε_p/2 + |p|·ε_q/2 + ε_p·ε_q/4, times the factor (revision 4).

    ε_p = min(decimal step of p, u); ε_q = 0 if q is an integer, else its step.
    """
    eps_p = min(decimal_step(unit_price), u)
    eps_q = Decimal(0) if is_integer(quantity) else decimal_step(quantity)
    with localcontext(_context(trap_inexact=True)):
        tolerance = (
            u / TWO
            + abs(quantity) * eps_p / TWO
            + abs(unit_price) * eps_q / TWO
            + eps_p * eps_q / Decimal(4)
        )
        return tolerance * factor


def normalize_credit_note(data: InvoiceExtraction) -> InvoiceExtraction:
    """Credit note with a negative total: negate lines, subtotal, tax and total.

    ``global_discount`` and ``withholding_total`` are always positive and are
    not negated. Only the reconciliation sees the result; the stored data never
    changes. The per-line check compares q x p with the printed amount and does
    not need it.
    """
    if data.document_kind is not DocumentKind.CREDIT_NOTE or data.total is None or data.total >= 0:
        return data

    def neg(value: Decimal | None) -> Decimal | None:
        return None if value is None else -value

    lines = [line.model_copy(update={"amount": neg(line.amount)}) for line in data.line_items]
    return data.model_copy(
        update={
            "line_items": lines,
            "subtotal": neg(data.subtotal),
            "tax_total": neg(data.tax_total),
            "total": neg(data.total),
        }
    )
