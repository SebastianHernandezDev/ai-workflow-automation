"""P1 to P7 with Hypothesis (revision 4, revision 6 section 10 and revision 6.1 section 7.3).

The documents come from ``generator.py``, an accounting engine that shares no
formula with the rule. Only the thresholds that the design states for P6 and
P6b (A* and tol_max, limitation L1) are written here.
"""

import random
from collections import Counter
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.schemas.extraction import InvoiceExtraction
from app.validators.decimal_math import half_unit, line_tolerance, minor_unit, normalize_credit_note
from app.validators.reconciliation import Reconciliation, reconcile
from tests.validators.generator import UNITS, Generated, generate

UNDETERMINED = "INV_DISCOUNT_TAX_UNDETERMINED"
INCONCLUSIVE = "INV_RECONCILIATION_INCONCLUSIVE"


def check(data: dict[str, object], currency: str) -> Reconciliation:
    model = normalize_credit_note(InvoiceExtraction.model_validate(data))
    u = minor_unit(currency)
    assert u is not None
    return reconcile(model, half_unit(u, Decimal(1)))


documents = st.randoms(use_true_random=False).map(generate)


# --- P5 and P5b: valid documents ----------------------------------------------------


@given(documents)
def test_p5_valid_documents_never_get_an_error(doc: Generated) -> None:
    result = check(doc.data, doc.currency)
    assert not [i for i in result.issues if i.is_error], result.codes


@given(documents)
def test_p5b_every_warning_has_its_cause_in_the_document(doc: Generated) -> None:
    result = check(doc.data, doc.currency)
    if UNDETERMINED in result.codes:
        assert doc.rates_hidden
        assert doc.discount_location != "none"
    if INCONCLUSIVE in result.codes:
        # The chain cannot be closed: no tax printed, or neither lines nor subtotal.
        no_lines_nor_subtotal = not doc.data["line_items"] and doc.data["subtotal"] is None
        assert doc.data["tax_total"] is None or no_lines_nor_subtotal


# --- P6 and P6b: corrupted documents ------------------------------------------------


def a_star(doc: Generated, n: int) -> Decimal:
    """A* = D·(1 + r_max) + 2·tol_max, tol_max = (2n + 6 + r_max)·h (revision 6.1, L1)."""
    h = UNITS[doc.currency] / 2
    rates = [line["tax_rate"] for line in doc.data["line_items"]]
    r_max = max(Decimal(r) for r in rates) / 100 if rates and None not in rates else Decimal(1)
    discount = Decimal(str(doc.data["global_discount"] or 0))
    return discount * (1 + r_max) + 2 * (2 * n + 6 + r_max) * h


def line_check_possible(doc: Generated) -> bool:
    data = doc.data
    if doc.printed_f is None or not data["line_items"]:
        return False
    if doc.printed_f:
        return data["total"] is not None
    return data["subtotal"] is not None or data["tax_total"] is not None


@given(documents, st.booleans(), st.integers(min_value=0))
def test_p6_omitted_or_duplicated_large_line_never_passes(
    doc: Generated, duplicate: bool, pick: int
) -> None:
    if not line_check_possible(doc):
        return
    lines: list[dict[str, object]] = list(doc.data["line_items"])
    threshold = a_star(doc, len(lines) + 1)
    large = [i for i, line in enumerate(lines) if abs(Decimal(str(line["amount"]))) > threshold]
    if not large:
        return
    if not duplicate and len(lines) == 1:
        return  # no line left to check (INV_NO_LINE_ITEMS reports it)
    k = large[pick % len(large)]
    changed = [*lines, lines[k]] if duplicate else lines[:k] + lines[k + 1 :]
    result = check({**doc.data, "line_items": changed}, doc.currency)
    assert result.issues, "corrupted document passed without an issue"


@given(documents, st.booleans())
def test_p6b_total_shifted_beyond_every_tolerance_never_passes(doc: Generated, up: bool) -> None:
    data = doc.data
    if doc.printed_f is None or data["total"] is None:
        return
    if not data["line_items"] and data["subtotal"] is None and data["tax_total"] is None:
        return  # only the total is printed: nothing to compare it with
    shift = a_star(doc, len(data["line_items"])) + UNITS[doc.currency]
    total = Decimal(str(data["total"]))
    shifted = total + shift if up else total - shift
    result = check({**data, "total": str(shifted)}, doc.currency)
    assert result.issues


# --- P7: discount subtracted twice (measured, not required at 100 %) ----------------


def test_p7_discount_subtracted_twice_is_measured(record_property: object) -> None:
    outcome: Counter[str] = Counter()
    rng = random.Random(20261229)  # noqa: S311 - reproducible test data
    while sum(outcome.values()) < 2000:
        doc = generate(rng)
        if doc.discount_location != "net" or doc.data["total"] is None:
            continue
        total = Decimal(str(doc.data["total"]))
        discount = Decimal(str(doc.data["global_discount"]))
        sign = -1 if total < 0 else 1
        corrupted = {**doc.data, "total": str(total - sign * discount)}
        result = check(corrupted, doc.currency)
        kind = (
            "error"
            if any(i.is_error for i in result.issues)
            else ("warning" if result.issues else "none")
        )
        outcome[f"{'with' if doc.tax_printed else 'without'}_tax:{kind}"] += 1
    record_property("p7", dict(outcome))  # type: ignore[operator]
    # Measured, as approved. Without T and with F known, revision 6.1 lets none
    # pass silently; F null may still be explained by the other family (L2).
    detected = sum(v for k, v in outcome.items() if not k.endswith(":none"))
    assert detected / sum(outcome.values()) > 0.9


# --- P1 to P4: line tolerance (revision 4) -------------------------------------------

line_units = st.sampled_from([Decimal(1), Decimal("0.01"), Decimal("0.001")])
modes = st.sampled_from([ROUND_HALF_UP, ROUND_HALF_EVEN])


@st.composite
def printed_lines(draw: st.DrawFn) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    """(q, p, a, u): true Q and P rounded to their printed steps, a rounded to u."""
    u = draw(line_units)
    mode = draw(modes)
    q_decimals = draw(st.integers(0, 3))
    true_q = Decimal(draw(st.integers(-5000, 5000))) / Decimal(10) ** (q_decimals + 2)
    if q_decimals == 0:
        true_q = Decimal(draw(st.integers(-500, 500)))
    q = true_q.quantize(Decimal(1).scaleb(-q_decimals), rounding=mode)
    if q == q.to_integral_value():
        true_q = q  # H3: a quantity printed as an integer value ("3", "0.0") is exact
    p_extra = draw(st.integers(0, 3))
    p_step = u.scaleb(-p_extra)
    true_p = Decimal(draw(st.integers(1, 10**7))) * p_step / 1000
    p = true_p.quantize(p_step, rounding=mode)
    computed = true_q * true_p if draw(st.booleans()) else q * p
    a = computed.quantize(u, rounding=mode)
    return q, p, a, u


@given(printed_lines())
def test_p1_p2_rounding_never_exceeds_the_line_tolerance(
    line: tuple[Decimal, Decimal, Decimal, Decimal],
) -> None:
    q, p, a, u = line
    tolerance = line_tolerance(q, p, u, Decimal(1))
    assert abs(q * p - a) <= tolerance  # P1: no warning; P2: ratio <= 1


@given(printed_lines())
def test_p3_dropping_trailing_zeros_never_reduces_the_tolerance(
    line: tuple[Decimal, Decimal, Decimal, Decimal],
) -> None:
    q, p, _, u = line
    base = line_tolerance(q, p, u, Decimal(1))
    assert line_tolerance(q.normalize(), p, u, Decimal(1)) >= base
    assert line_tolerance(q, p.normalize(), u, Decimal(1)) >= base


@given(printed_lines(), st.integers(1, 100))
def test_p4_a_shift_beyond_the_tolerance_warns(
    line: tuple[Decimal, Decimal, Decimal, Decimal], extra: int
) -> None:
    q, p, a, u = line
    tolerance = line_tolerance(q, p, u, Decimal(1))
    steps = int((tolerance + abs(q * p - a)) / u) + extra
    shifted = a + steps * u
    assert abs(q * p - shifted) > tolerance


@pytest.mark.parametrize("seed", range(3))
def test_generator_is_deterministic(seed: int) -> None:
    first, second = random.Random(seed), random.Random(seed)  # noqa: S311
    assert generate(first).data == generate(second).data
