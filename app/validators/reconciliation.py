"""Generic evaluator of the reconciliation catalog (revision 6.1, sections 3 to 5).

For each scenario of the family that ``line_amounts_include_tax`` selects:

1. evaluate every equation whose values are present;
2. derive the scenario state (refuted, unresolved, empty, partial, consistent)
   with the chain coverage rule of section 5.2;

and then apply the decision order of section 5.4 once over all scenarios.
There is no condition specific to a scenario here: everything a scenario says
is in ``reconciliation_table``.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from app.schemas.extraction import InvoiceExtraction
from app.validators.context import Issue, warning
from app.validators.context import error as error_issue
from app.validators.decimal_math import exact
from app.validators.reconciliation_table import (
    SCENARIOS,
    SYMBOL_FIELDS,
    Equation,
    EquationKind,
    Family,
    Scenario,
)

HUNDRED = Decimal(100)


class ScenarioState(StrEnum):
    REFUTED = "refuted"
    UNRESOLVED = "unresolved"
    EMPTY = "empty"
    PARTIAL = "partial"
    CONSISTENT = "consistent"


class EquationStatus(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    NOT_EVALUABLE = "not_evaluable"
    # Values present but V1 fails: the tax effect of the discount is unbounded.
    UNRESOLVED = "unresolved"
    NOT_APPLICABLE = "not_applicable"  # E_LT when S is printed


@dataclass(frozen=True, slots=True)
class Amounts:
    """The printed values the catalog reads (revision 6, section 2.1)."""

    n: int
    A: Decimal | None
    S: Decimal | None
    T: Decimal | None
    W: Decimal | None
    G: Decimal | None
    D: Decimal | None
    F: bool | None
    # (r_min, r_max) as fractions, only when V1 holds.
    rates: tuple[Decimal, Decimal] | None
    tax_rates: tuple[Decimal | None, ...] = ()

    def value(self, symbol: str) -> Decimal | None:
        value: Decimal | None = getattr(self, symbol)
        return value

    def present(self, symbol: str) -> bool:
        return self.value(symbol) is not None

    @property
    def g(self) -> int:
        return self.n if self.n >= 1 else 1

    @property
    def w(self) -> int:
        return 1 if self.W is not None else 0

    @property
    def has_discount(self) -> bool:
        return self.D is not None and self.D > 0


def amounts_of(data: InvoiceExtraction) -> Amounts:
    """Read the symbols from an extraction already normalized for credit notes."""
    lines = data.line_items
    n = len(lines)
    line_amounts = [line.amount for line in lines]
    with exact():
        total_lines = (
            sum((amount for amount in line_amounts if amount is not None), Decimal(0))
            if n >= 1 and all(amount is not None for amount in line_amounts)
            else None
        )
    tax_rates = tuple(line.tax_rate for line in lines)
    rates: tuple[Decimal, Decimal] | None = None
    # V1: n >= 1 and every tax_rate present and within 0..100.
    if n >= 1 and all(rate is not None and 0 <= rate <= HUNDRED for rate in tax_rates):
        known = [rate for rate in tax_rates if rate is not None]
        with exact():
            rates = (min(known) / HUNDRED, max(known) / HUNDRED)
    return Amounts(
        n=n,
        A=total_lines,
        S=data.subtotal,
        T=data.tax_total,
        W=data.withholding_total,
        G=data.total,
        D=data.global_discount,
        F=data.line_amounts_include_tax,
        rates=rates,
        tax_rates=tax_rates,
    )


# --- variants for the design mutation tests (revision 6.1, section 7.4) -------


def lines_count_g(amounts: Amounts) -> int:
    """g = n, or 1 without lines (approved rule, R6-3)."""
    return amounts.g


@dataclass(frozen=True, slots=True)
class Model:
    """The approved rule by default. Tests build defective variants from it."""

    scenarios: Sequence[Scenario] = SCENARIOS
    g_of: Callable[[Amounts], int] = lines_count_g
    # E_T may use its own g (mutation "g = 1 in E_T").
    g_of_total: Callable[[Amounts], int] | None = None
    # "interval": [D·r_min, D·r_max]; "mean": a single average rate (defective).
    tau_mode: str = "interval"
    rmax_term: bool = True
    chain_coverage: bool = True


APPROVED = Model()


# --- evaluation --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EquationResult:
    name: str
    kind: EquationKind
    status: EquationStatus
    delta: Decimal | None = None
    low: Decimal | None = None
    high: Decimal | None = None
    covers: frozenset[str] = frozenset()

    def as_details(self) -> dict[str, Any]:
        out: dict[str, Any] = {"equation": self.name, "status": self.status.value}
        if self.delta is not None:
            out.update(delta=str(self.delta), low=str(self.low), high=str(self.high))
        return out


@dataclass(frozen=True, slots=True)
class ScenarioResult:
    name: str
    state: ScenarioState
    equations: tuple[EquationResult, ...]
    missing_links: tuple[str, ...] = field(default=())

    def failed(self, kind: EquationKind) -> bool:
        return any(e.kind is kind and e.status is EquationStatus.FAILED for e in self.equations)

    def as_details(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "scenario": self.name,
            "state": self.state.value,
            "equations": [e.as_details() for e in self.equations],
        }
        if self.missing_links:
            out["missing_links"] = list(self.missing_links)
        return out


def evaluate_equation(
    equation: Equation, amounts: Amounts, h: Decimal, model: Model = APPROVED
) -> EquationResult:
    def result(status: EquationStatus, **values: Any) -> EquationResult:
        return EquationResult(
            equation.name, equation.kind, status, covers=equation.covers, **values
        )

    if equation.only_without_subtotal and amounts.S is not None:
        return result(EquationStatus.NOT_APPLICABLE)
    if not all(amounts.present(symbol) for symbol in equation.required):
        return result(EquationStatus.NOT_EVALUABLE)
    if equation.tau and amounts.rates is None:
        return result(EquationStatus.UNRESOLVED)

    g = model.g_of(amounts)
    if equation.kind is EquationKind.TOTAL and model.g_of_total is not None:
        g = model.g_of_total(amounts)
    units = equation.tolerance.units(amounts.n, g, amounts.w)
    with exact():
        delta = sum(
            (coef * (amounts.value(symbol) or Decimal(0)) for symbol, coef in equation.delta),
            Decimal(0),
        )
        tolerance = units * h
        if equation.tau and amounts.rates is not None and amounts.D is not None:
            r_min, r_max = amounts.rates
            if model.rmax_term:
                tolerance += r_max * h
            if model.tau_mode == "mean":
                known = [rate for rate in amounts.tax_rates if rate is not None]
                r_mean = sum(known, Decimal(0)) / len(known) / HUNDRED
                r_min = r_max = r_mean
            low = amounts.D * r_min - tolerance
            high = amounts.D * r_max + tolerance
        else:
            low, high = -tolerance, tolerance
    status = EquationStatus.PASSED if low <= delta <= high else EquationStatus.FAILED
    return result(status, delta=delta, low=low, high=high)


def chain_of(scenario: Scenario, amounts: Amounts) -> frozenset[str]:
    """A (if P-A holds), G and W if printed, and D if the scenario subtracts it."""
    chain = {symbol for symbol in ("A", "G", "W") if amounts.present(symbol)}
    if scenario.separate_discount:
        chain.add("D")
    return frozenset(chain)


def evaluate_scenario(
    scenario: Scenario, amounts: Amounts, h: Decimal, model: Model = APPROVED
) -> ScenarioResult:
    results = tuple(evaluate_equation(eq, amounts, h, model) for eq in scenario.equations)
    statuses = {r.status for r in results}
    evaluated = [r for r in results if r.status in (EquationStatus.PASSED, EquationStatus.FAILED)]
    if EquationStatus.FAILED in statuses:
        return ScenarioResult(scenario.name, ScenarioState.REFUTED, results)
    if EquationStatus.UNRESOLVED in statuses:
        return ScenarioResult(scenario.name, ScenarioState.UNRESOLVED, results)
    chain = chain_of(scenario, amounts)
    if not evaluated:
        return ScenarioResult(scenario.name, ScenarioState.EMPTY, results, _fields(chain))
    covered = frozenset().union(*(r.covers for r in evaluated))
    missing = chain - covered
    if missing and model.chain_coverage:
        return ScenarioResult(scenario.name, ScenarioState.PARTIAL, results, _fields(missing))
    return ScenarioResult(scenario.name, ScenarioState.CONSISTENT, results)


def _fields(symbols: frozenset[str]) -> tuple[str, ...]:
    order = list(SYMBOL_FIELDS)
    return tuple(SYMBOL_FIELDS[s] for s in sorted(symbols, key=order.index))


def scenarios_for(amounts: Amounts, model: Model = APPROVED) -> list[Scenario]:
    """F selects the family (null: both); without a discount only the NONE scenarios."""
    families = {
        True: {Family.GROSS_LINES},
        False: {Family.NET_LINES},
        None: {Family.GROSS_LINES, Family.NET_LINES},
    }[amounts.F]
    return [
        s
        for s in model.scenarios
        if s.family in families and (amounts.has_discount or s.without_discount)
    ]


@dataclass(frozen=True, slots=True)
class Reconciliation:
    scenarios: tuple[ScenarioResult, ...]
    issues: tuple[Issue, ...]

    @property
    def codes(self) -> list[str]:
        return [issue.code for issue in self.issues]


def reconcile(data: InvoiceExtraction, h: Decimal, model: Model = APPROVED) -> Reconciliation:
    """``data`` must already be normalized for credit notes."""
    amounts = amounts_of(data)
    results = tuple(evaluate_scenario(s, amounts, h, model) for s in scenarios_for(amounts, model))
    return Reconciliation(results, tuple(decide(results, amounts)))


def decide(results: Sequence[ScenarioResult], amounts: Amounts) -> list[Issue]:
    """Decision order of revision 6.1, section 5.4. The first case that holds decides."""
    states = {r.state for r in results}
    details = {"scenarios": [r.as_details() for r in results]}
    # 1. Some scenario is consistent.
    if ScenarioState.CONSISTENT in states:
        return []
    # 2. All empty and at most one of A, S, T, G printed: nothing to reconcile.
    printed = sum(amounts.present(symbol) for symbol in ("A", "S", "T", "G"))
    if states <= {ScenarioState.EMPTY} and printed <= 1:
        return []
    # 3. Some scenario unresolved: tax rates are missing.
    if ScenarioState.UNRESOLVED in states:
        lines = [
            str(index)
            for index, rate in enumerate(amounts.tax_rates)
            if rate is None or not 0 <= rate <= HUNDRED
        ]
        return [
            warning(
                "INV_DISCOUNT_TAX_UNDETERMINED",
                "Line amounts may include tax and there is a separate discount; without "
                "a valid tax_rate on every line the tax effect of the discount cannot be "
                "checked. Lines with a missing or out-of-range tax_rate: "
                + (", ".join(lines) or "none"),
                "global_discount",
                **details,
            )
        ]
    # 4. Some scenario partial or empty: the chain could not be closed.
    if states & {ScenarioState.PARTIAL, ScenarioState.EMPTY}:
        missing = sorted(
            {f for r in results for f in r.missing_links},
            key=list(SYMBOL_FIELDS.values()).index,
        )
        return [
            warning(
                "INV_RECONCILIATION_INCONCLUSIVE",
                "No accounting reading of the amounts could be fully checked. Amounts "
                "that could not be linked: " + ", ".join(missing),
                "line_amounts_include_tax",
                **details,
            )
        ]
    # 5. Every scenario refuted.
    total_failed = all(r.failed(EquationKind.TOTAL) for r in results)
    lines_failed = all(r.failed(EquationKind.LINES) for r in results)
    issues: list[Issue] = []
    if lines_failed:
        issues.append(
            error_issue(
                "INV_LINES_SUM_MISMATCH",
                "The line amounts do not add up to the subtotal or total under any "
                "accounting reading of the document.",
                "line_items",
                **details,
            )
        )
    if total_failed:
        issues.append(
            error_issue(
                "INV_TOTAL_MISMATCH",
                "Subtotal, tax, withholding and discount do not add up to the total under "
                "any accounting reading of the document.",
                "total",
                **details,
            )
        )
    if not issues:
        issues.append(
            error_issue(
                "INV_AMOUNTS_INCONSISTENT",
                "Every accounting reading of the amounts fails, each for a different "
                "equation, so no single field can be blamed.",
                "total",
                **details,
            )
        )
    return issues
