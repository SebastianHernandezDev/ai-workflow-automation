"""Design mutation tests (revision 6.1, section 7.4).

Each defective variant is the approved model with one change: an alternate
table or an alternate evaluator setting. A variant is detected when it changes
the result of at least one design case, or breaks a catalog invariant.
"""

from collections.abc import Callable
from dataclasses import replace

import pytest

from app.validators.reconciliation import APPROVED, Amounts, Model, reconcile
from app.validators.reconciliation_table import (
    E_L,
    E_L_POST,
    E_LG,
    E_LG_GROSS,
    E_LG_NET,
    E_LT,
    E_LT_SEP,
    E_T,
    E_T_PRE,
    SCENARIOS,
    Equation,
    Scenario,
)
from tests.validators.cases import ALL_CASES


def changed_cases(model: Model) -> list[str]:
    return [
        case.id
        for case in ALL_CASES
        if tuple(reconcile(case.normalized, case.h, model).codes) != case.expected
    ]


def with_equations(swap: Callable[[Equation], Equation]) -> Model:
    scenarios = tuple(replace(s, equations=tuple(swap(e) for e in s.equations)) for s in SCENARIOS)
    return replace(APPROVED, scenarios=scenarios)


def tol(eq: Equation, **changes: int) -> Equation:
    return replace(eq, tolerance=replace(eq.tolerance, **changes))


def distinct_rates(amounts: Amounts) -> int:
    known = {r for r in amounts.tax_rates if r is not None}
    return max(len(known), 1)


def revision_5_forms() -> Model:
    """Line and total forms chosen independently: E_L (a)/(b) x E_T (a)/(b)."""
    combos = [
        Scenario(f"R5-{i}-{j}", s.family, s.separate_discount, s.without_discount, (el, et, elt))
        for s in SCENARIOS[:1]
        for i, el in enumerate((E_L, E_L_POST))
        for j, et in enumerate((E_T, E_T_PRE))
        for elt in (E_LT,)
    ]
    return replace(APPROVED, scenarios=tuple(combos) + SCENARIOS[4:], g_of=distinct_rates)


VARIANTS: dict[str, Model] = {
    "revision 5 (independent forms)": revision_5_forms(),
    "g = number of distinct rates": replace(APPROVED, g_of=distinct_rates),
    "no g in E_LG": with_equations(
        lambda e: tol(e, g_coef=0) if e in (E_LG, E_LG_NET, E_LG_GROSS) else e
    ),
    "g = 1 in E_T": replace(APPROVED, g_of_total=lambda _a: 1),
    "mean rate instead of [r_min, r_max]": replace(APPROVED, tau_mode="mean"),
    "no tau": with_equations(lambda e: replace(e, tau=False) if e is E_LG_NET else e),
    "D also in E_T with S after": replace(
        APPROVED,
        scenarios=tuple(
            replace(s, equations=tuple(E_T_PRE if e is E_T else e for e in s.equations))
            if s.name.endswith("POST")
            else s
            for s in SCENARIOS
        ),
    ),
    "revision 6 states (no coverage)": replace(APPROVED, chain_coverage=False),
    "no r_max·h": replace(APPROVED, rmax_term=False),
    "E_LG with w instead of 2w": with_equations(
        lambda e: tol(e, w_coef=1) if e in (E_LG, E_LG_NET, E_LG_GROSS) else e
    ),
    "E_LT with +1": with_equations(
        lambda e: tol(e, const=e.tolerance.const - 1) if e in (E_LT, E_LT_SEP) else e
    ),
}


def discount_subtracted_once(model: Model) -> bool:
    """U-INV-1 on a variant's catalog."""
    for s in model.scenarios:
        expected = 1 if s.separate_discount else 0
        eqs = {e.name: e for e in s.equations}
        if "E_L" in eqs:
            if abs(eqs["E_L"].coefficient("D")) + abs(eqs["E_T"].coefficient("D")) != expected:
                return False
        elif abs(eqs["E_LG"].coefficient("D")) != expected:
            return False
    return True


@pytest.mark.parametrize("name", list(VARIANTS))
def test_every_variant_is_detected(name: str) -> None:
    model = VARIANTS[name]
    assert changed_cases(model) or not discount_subtracted_once(model), name


def test_approved_model_changes_no_case() -> None:
    assert changed_cases(APPROVED) == []
    assert discount_subtracted_once(APPROVED)


@pytest.mark.parametrize(
    ("name", "case_id"),
    [
        ("no g in E_LG", "U61-01"),  # U61-02: g cannot be removed
        ("g = number of distinct rates", "G1-per-line-tax"),
        ("g = 1 in E_T", "G1-per-line-tax"),
        ("no tau", "U6-01"),
        ("revision 6 states (no coverage)", "U61-07"),
        ("no r_max·h", "U61-14-pass"),
        ("E_LG with w instead of 2w", "U61-05-high"),
        ("E_LT with +1", "U61-06-pass"),
    ],
)
def test_named_case_catches_variant(name: str, case_id: str) -> None:
    assert case_id in changed_cases(VARIANTS[name])
