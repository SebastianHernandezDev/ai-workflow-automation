"""Invoice rules other than the reconciliation (stage 8 design, V-4, V-5, V-7, V-9)."""

from datetime import date
from decimal import Decimal, Inexact

import pytest

from app.domain.enums import Profile, Severity, ValidationStatus
from app.services.validation import ValidationService
from app.validators.context import RuleContext
from app.validators.decimal_math import (
    exact_product,
    line_tolerance,
    minor_unit,
    normalize_credit_note,
)
from app.validators.source_match import canonical
from tests.llm.samples import invoice
from tests.validators.factories import invoice_model

TODAY = date(2026, 12, 29)
SOURCE = "Example Supplies SL - NIF B-1234.5678\nFactura F-2026-\n0042"


def codes(data: dict[str, object], source: str = SOURCE, today: date = TODAY) -> list[str]:
    service = ValidationService()
    report = service.validate(Profile.INVOICE, data, service.context(source, today))
    return [issue.code for issue in report.issues]


def line(q: str | None, p: str | None, a: str | None, rate: str | None = "21") -> dict[str, object]:
    return {"description": "x", "quantity": q, "unit_price": p, "amount": a, "tax_rate": rate}


# The sample invoice reconciles; its single line has q x p != amount on purpose.
BASE = invoice(line_items=[line("10", "123.45", "1234.50")])


def test_sample_invoice_has_no_issue() -> None:
    assert codes(BASE) == []


def test_not_an_invoice_stops_every_other_rule() -> None:
    other = invoice(document_kind="other", invoice_number=None, total=None, currency=None)
    service = ValidationService()
    report = service.validate(Profile.INVOICE, other, service.context("", TODAY))
    assert [i.code for i in report.issues] == ["INV_NOT_AN_INVOICE"]
    assert report.status is ValidationStatus.RULE_VIOLATIONS


@pytest.mark.parametrize(
    ("kind", "missing"),
    [
        ("invoice", ["invoice_number", "issue_date", "currency", "total", "supplier.name"]),
        ("credit_note", ["invoice_number", "issue_date", "currency", "total", "supplier.name"]),
        ("proforma", ["issue_date", "currency", "total", "supplier.name"]),
        ("receipt", ["issue_date", "currency", "total", "supplier.name"]),
    ],
)
def test_missing_business_fields_per_kind(kind: str, missing: list[str]) -> None:
    data = invoice(
        document_kind=kind,
        invoice_number=None,
        issue_date=None,
        currency=None,
        total=None,
        supplier={"name": None, "tax_id": None, "address": None, "email": None},
        line_items=[],
    )
    service = ValidationService()
    report = service.validate(Profile.INVOICE, data, service.context(SOURCE, TODAY))
    found = [i.field_path for i in report.issues if i.code == "INV_MISSING_FIELD"]
    assert found == missing
    assert all(i.is_error for i in report.issues if i.code == "INV_MISSING_FIELD")


def test_dates() -> None:
    assert "INV_DUE_BEFORE_ISSUE" in codes({**BASE, "due_date": "2026-03-02"})
    assert "INV_DUE_BEFORE_ISSUE" not in codes({**BASE, "due_date": "2026-03-03"})
    assert codes({**BASE, "issue_date": "2026-12-30"}) == []  # today + 1 day
    assert codes({**BASE, "issue_date": "2026-12-31"}) == ["INV_ISSUE_DATE_IN_FUTURE"]
    assert codes({**BASE, "issue_date": "2016-12-29"}) == []
    assert codes({**BASE, "issue_date": "2016-12-28"}) == ["INV_ISSUE_DATE_TOO_OLD"]
    # 29 February has no counterpart ten years earlier.
    assert codes({**BASE, "issue_date": "2014-02-27"}, today=date(2024, 2, 29)) == [
        "INV_ISSUE_DATE_TOO_OLD"
    ]


def test_negative_total_and_credit_notes() -> None:
    negative = {
        "line_items": [line("10", "-123.45", "-1234.50")],
        "subtotal": "-1234.50",
        "tax_total": "-259.25",
        "total": "-1493.75",
    }
    for kind in ("invoice", "proforma", "receipt"):
        assert "INV_NEGATIVE_AMOUNT" in codes({**BASE, **negative, "document_kind": kind})
    credit = {**BASE, **negative, "document_kind": "credit_note"}
    assert codes(credit) == ["INV_CREDIT_NOTE_WITHOUT_REFERENCE"]
    credit["referenced_invoice_number"] = "F-2026-0042"
    assert codes(credit) == []


def test_credit_note_normalization_keeps_discount_and_withholding() -> None:
    data = invoice_model(
        document_kind="credit_note",
        line_items=[line(None, None, "-110"), line(None, None, "5")],
        subtotal="-105",
        tax_total="-10",
        total="-100",
        global_discount="10",
        withholding_total="15",
    )
    normalized = normalize_credit_note(data)
    assert [li.amount for li in normalized.line_items] == [Decimal(110), Decimal(-5)]
    assert (normalized.subtotal, normalized.tax_total, normalized.total) == tuple(
        Decimal(v) for v in (105, 10, 100)
    )
    assert (normalized.global_discount, normalized.withholding_total) == (Decimal(10), Decimal(15))
    assert data.total == -100  # the stored data never changes
    positive = invoice_model(document_kind="credit_note")
    assert normalize_credit_note(positive) is positive


def test_proforma_and_out_of_range_rate() -> None:
    proforma = {**BASE, "document_kind": "proforma", "invoice_number": None}
    assert codes(proforma) == ["INV_NON_FISCAL_DOCUMENT"]
    rate = invoice(line_items=[line("10", "123.45", "1234.50", rate="-1")])
    assert codes(rate) == ["INV_TAX_RATE_OUT_OF_RANGE"]


def test_unknown_currency_means_no_minor_unit() -> None:
    gold = {**BASE, "currency": "XAU"}
    assert codes(gold) == ["INV_UNKNOWN_CURRENCY"]
    # Without u neither the reconciliation nor the line check is evaluated.
    assert codes({**gold, "total": "1"}) == ["INV_UNKNOWN_CURRENCY"]
    assert minor_unit("KWD") == Decimal("0.001") and minor_unit("JPY") == Decimal(1)
    assert minor_unit(None) is None


def test_lines_incomplete_and_no_lines() -> None:
    assert codes(invoice(line_items=[line(None, None, None)])) == ["INV_LINES_INCOMPLETE"]
    assert codes(invoice(line_items=[])) == ["INV_NO_LINE_ITEMS"]


def test_value_not_in_source_ignores_case_spacing_dashes_and_dots() -> None:
    assert codes(BASE, source=SOURCE.lower()) == []
    found = codes({**BASE, "invoice_number": "F-2026-0043"})
    assert found == ["INV_VALUE_NOT_IN_SOURCE"]
    credit = {**BASE, "document_kind": "credit_note", "referenced_invoice_number": "F-1999-1"}
    assert codes(credit) == ["INV_VALUE_NOT_IN_SOURCE"]
    tax = {**BASE, "supplier": {**BASE["supplier"], "tax_id": "B99999999"}}
    assert codes(tax) == ["INV_VALUE_NOT_IN_SOURCE"]
    # An identifier made only of separators proves nothing: reported.
    assert codes({**BASE, "invoice_number": "--"}) == ["INV_VALUE_NOT_IN_SOURCE"]
    assert canonical("F-2026 .0042\n") == "f20260042"


def test_warnings_keep_the_result_valid() -> None:
    service = ValidationService()
    report = service.validate(
        Profile.INVOICE,
        {**BASE, "document_kind": "proforma", "invoice_number": None},
        service.context(SOURCE, TODAY),
    )
    assert [i.severity for i in report.issues] == [Severity.WARNING]
    assert report.status is ValidationStatus.VALID


# --- line tolerance (revision 4) --------------------------------------------------


def line_codes(q: str, p: str, a: str, currency: str = "EUR") -> list[str]:
    data = invoice(currency=currency, line_items=[line(q, p, a)], subtotal=None, tax_total=None)
    data["total"] = None if currency != "EUR" else data["total"]
    return [c for c in codes(data) if c == "INV_LINE_AMOUNT_MISMATCH"]


def test_fractional_quantity_and_price() -> None:
    # 1.333 h at 45.4567 printed as 1.33 x 45.457 = 60.45781; amount 60.59.
    tol = line_tolerance(Decimal("1.33"), Decimal("45.457"), Decimal("0.01"), Decimal(1))
    assert tol == Decimal("0.2329525")
    assert line_codes("1.33", "45.457", "60.59") == []


def test_jpy_cases() -> None:
    assert line_tolerance(Decimal(3), Decimal("33.3"), Decimal(1), Decimal(1)) == Decimal("0.65")
    assert line_codes("3", "33.3", "100", "JPY") == []
    # Interaction term: 0.5 + 1.25 + 5 + 0.025.
    tol = line_tolerance(Decimal("2.5"), Decimal(100), Decimal(1), Decimal(1))
    assert tol == Decimal("6.775")
    assert line_codes("2.5", "100", "256", "JPY") == []


def test_exact_limit_passes_and_one_unit_more_warns() -> None:
    # Integer quantity, price at the currency precision: tol = 0.005 + 0.005 = 0.01.
    assert line_codes("1", "10.00", "10.01") == []
    assert line_codes("1", "10.00", "10.02") == ["INV_LINE_AMOUNT_MISMATCH"]


def test_h2_price_printed_with_fewer_decimals_warns() -> None:
    # "10 €" printed, 10.40 used: diff 2.00 against 0.005 + 5 x 0.01 / 2 = 0.03.
    assert line_codes("5", "10", "52.00") == ["INV_LINE_AMOUNT_MISMATCH"]


def test_factor_multiplies_the_line_tolerance() -> None:
    one = line_tolerance(Decimal(5), Decimal(10), Decimal("0.01"), Decimal(1))
    two = line_tolerance(Decimal(5), Decimal(10), Decimal("0.01"), Decimal(2))
    assert two == 2 * one


def test_product_is_exact_or_raises() -> None:
    assert exact_product(Decimal("1.33"), Decimal("45.457")) == Decimal("60.45781")
    huge = Decimal("1." + "1" * 40)
    with pytest.raises(Inexact):
        exact_product(huge, huge)


def test_rule_context_defaults() -> None:
    ctx = RuleContext(source_text="", today=TODAY)
    assert ctx.tolerance_factor == 1 and ctx.sender is None
