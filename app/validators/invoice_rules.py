"""Business rules of the ``invoice`` profile (stage 8 design, V-7).

Order matters only for ``INV_NOT_AN_INVOICE``: it runs first and stops the
rest. Severities, conditions and the required fields per document kind are
those of the approved extraction schema design.
"""

from datetime import date, timedelta
from decimal import Decimal

from app.domain.currencies import ISO_4217_CODES
from app.schemas.extraction import DocumentKind, InvoiceExtraction
from app.validators.context import Issue, Rule, RuleContext, error, warning
from app.validators.decimal_math import (
    exact_product,
    half_unit,
    line_tolerance,
    minor_unit,
    normalize_credit_note,
)
from app.validators.reconciliation import reconcile
from app.validators.source_match import appears_in

HUNDRED = Decimal(100)
TOO_OLD_YEARS = 10

_INVOICE_FIELDS = ("invoice_number", "issue_date", "currency", "total", "supplier.name")
_NO_NUMBER_FIELDS = ("issue_date", "currency", "total", "supplier.name")
REQUIRED_FIELDS: dict[DocumentKind, tuple[str, ...]] = {
    DocumentKind.INVOICE: _INVOICE_FIELDS,
    DocumentKind.CREDIT_NOTE: _INVOICE_FIELDS,
    DocumentKind.PROFORMA: _NO_NUMBER_FIELDS,
    DocumentKind.RECEIPT: _NO_NUMBER_FIELDS,
}
NEGATIVE_TOTAL_NOT_ALLOWED = frozenset(
    {DocumentKind.INVOICE, DocumentKind.PROFORMA, DocumentKind.RECEIPT}
)
SOURCE_CHECKED_FIELDS = ("invoice_number", "referenced_invoice_number", "supplier.tax_id")


def _get(data: InvoiceExtraction, path: str) -> object:
    value: object = data
    for part in path.split("."):
        value = getattr(value, part)
    return value


def not_an_invoice(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    if data.document_kind is DocumentKind.OTHER:
        return [
            error(
                "INV_NOT_AN_INVOICE",
                "The document is not a billing document (document_kind is 'other').",
                "document_kind",
            )
        ]
    return []


def missing_fields(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    return [
        error(
            "INV_MISSING_FIELD",
            f"{path} is required for a document of kind '{data.document_kind.value}'.",
            path,
        )
        for path in REQUIRED_FIELDS.get(data.document_kind, ())
        if _get(data, path) is None
    ]


def due_before_issue(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    due, issued = data.due_date, data.issue_date
    if due is not None and issued is not None and due < issued:
        return [
            error(
                "INV_DUE_BEFORE_ISSUE",
                f"due_date {due} is before issue_date {issued}.",
                "due_date",
            )
        ]
    return []


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


def issue_date_plausible(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    issued = data.issue_date
    if issued is None:
        return []
    if issued > ctx.today + timedelta(days=1):
        return [
            warning(
                "INV_ISSUE_DATE_IN_FUTURE",
                f"issue_date {issued} is in the future (today is {ctx.today}).",
                "issue_date",
            )
        ]
    if issued < _years_before(ctx.today, TOO_OLD_YEARS):
        return [
            warning(
                "INV_ISSUE_DATE_TOO_OLD",
                f"issue_date {issued} is more than {TOO_OLD_YEARS} years ago.",
                "issue_date",
            )
        ]
    return []


def line_amounts(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    u = minor_unit(data.currency)
    if u is None:
        return []
    issues = []
    for index, line in enumerate(data.line_items):
        q, p, a = line.quantity, line.unit_price, line.amount
        if q is None or p is None or a is None:
            continue
        difference = abs(exact_product(q, p) - a)
        tolerance = line_tolerance(q, p, u, ctx.tolerance_factor)
        if difference > tolerance:  # strict: the exact limit passes
            issues.append(
                warning(
                    "INV_LINE_AMOUNT_MISMATCH",
                    f"Line {index}: quantity x unit_price = {exact_product(q, p)} but "
                    f"amount is {a} (tolerance {tolerance}).",
                    f"line_items[{index}].amount",
                    difference=str(difference),
                    tolerance=str(tolerance),
                )
            )
    return issues


def line_list(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    if not data.line_items:
        return [
            warning(
                "INV_NO_LINE_ITEMS",
                "The document has no line items; the line sum is not checked.",
                "line_items",
            )
        ]
    missing = [str(i) for i, line in enumerate(data.line_items) if line.amount is None]
    if missing:
        return [
            warning(
                "INV_LINES_INCOMPLETE",
                "Some lines have no amount, so the line sum is not checked. Lines: "
                + ", ".join(missing),
                "line_items",
            )
        ]
    return []


def negative_amount(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    total = data.total
    if data.document_kind in NEGATIVE_TOTAL_NOT_ALLOWED and total is not None and total < 0:
        return [
            error(
                "INV_NEGATIVE_AMOUNT",
                f"total is negative ({total}) on a document of kind '{data.document_kind.value}'.",
                "total",
            )
        ]
    return []


def credit_note_reference(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    if data.document_kind is DocumentKind.CREDIT_NOTE and data.referenced_invoice_number is None:
        return [
            warning(
                "INV_CREDIT_NOTE_WITHOUT_REFERENCE",
                "The credit note does not state which invoice it credits.",
                "referenced_invoice_number",
            )
        ]
    return []


def non_fiscal(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    if data.document_kind is DocumentKind.PROFORMA:
        return [
            warning(
                "INV_NON_FISCAL_DOCUMENT",
                "A proforma is not a tax document and must not be booked as an invoice.",
                "document_kind",
            )
        ]
    return []


def currency_unit(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    # Redefined in the stage 8 design (V-5): an ISO code with no minor unit.
    if data.currency in ISO_4217_CODES and minor_unit(data.currency) is None:
        return [
            warning(
                "INV_UNKNOWN_CURRENCY",
                f"Currency {data.currency} has no minor unit in ISO 4217; the amounts "
                "are not reconciled.",
                "currency",
            )
        ]
    return []


def tax_rates(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    return [
        warning(
            "INV_TAX_RATE_OUT_OF_RANGE",
            f"Line {index}: tax_rate {line.tax_rate} is outside 0 to 100.",
            f"line_items[{index}].tax_rate",
        )
        for index, line in enumerate(data.line_items)
        if line.tax_rate is not None and not 0 <= line.tax_rate <= HUNDRED
    ]


def values_in_source(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    issues = []
    for path in SOURCE_CHECKED_FIELDS:
        value = _get(data, path)
        if isinstance(value, str) and not appears_in(value, [ctx.source_text]):
            issues.append(
                error(
                    "INV_VALUE_NOT_IN_SOURCE",
                    f"{path} '{value}' does not appear in the document text.",
                    path,
                )
            )
    return issues


def amounts_reconcile(data: InvoiceExtraction, ctx: RuleContext) -> list[Issue]:
    u = minor_unit(data.currency)
    if u is None:  # P-U
        return []
    result = reconcile(normalize_credit_note(data), half_unit(u, ctx.tolerance_factor))
    return list(result.issues)


INVOICE_RULES: tuple[Rule, ...] = (
    Rule("not_an_invoice", not_an_invoice, halts=True),
    Rule("missing_fields", missing_fields),
    Rule("due_before_issue", due_before_issue),
    Rule("issue_date_plausible", issue_date_plausible),
    Rule("line_amounts", line_amounts),
    Rule("line_list", line_list),
    Rule("negative_amount", negative_amount),
    Rule("credit_note_reference", credit_note_reference),
    Rule("non_fiscal", non_fiscal),
    Rule("currency_unit", currency_unit),
    Rule("tax_rates", tax_rates),
    Rule("values_in_source", values_in_source),
    Rule("amounts_reconcile", amounts_reconcile),
)
