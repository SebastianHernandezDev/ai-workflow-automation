"""U6, U61 and U-INV: the reconciliation of revision 6.1 on the design's own numbers."""

from decimal import Decimal

import pytest

from app.domain.enums import Severity
from app.validators.reconciliation import (
    ScenarioState,
    amounts_of,
    evaluate_scenario,
    reconcile,
)
from app.validators.reconciliation_table import (
    SCENARIOS,
    SYMBOL_FIELDS,
    EquationKind,
    Family,
)
from tests.validators.cases import (
    ALL_CASES,
    INCONCLUSIVE,
    TOTAL,
    UNDETERMINED,
    Case,
    a_case,
)
from tests.validators.factories import amounts

H = Decimal("0.005")


@pytest.mark.parametrize("case", ALL_CASES, ids=lambda case: case.id)
def test_design_cases(case: Case) -> None:
    result = reconcile(case.normalized, case.h)
    assert tuple(result.codes) == case.expected


def scenario(case_data: object, name: str) -> object:
    result = reconcile(case_data, H)  # type: ignore[arg-type]
    return next(s for s in result.scenarios if s.name == name)


def equation(case_data: object, scenario_name: str, name: str) -> object:
    found = scenario(case_data, scenario_name)
    return next(e for e in found.equations if e.name == name)  # type: ignore[attr-defined]


# --- intervals and deltas of section 6 -----------------------------------------


@pytest.mark.parametrize(
    ("data", "low", "high", "delta"),
    [
        (
            amounts(["121.00"], D="10", S="90", T="18.90", G="108.90", rates=["21"]),
            "2.07895",
            "2.12105",
            "2.10",
        ),
        (a_case(), "1.96895", "4.23105", "3.10"),
        (a_case(W="27.00", G="180.90"), "1.95895", "4.24105", "3.10"),
    ],
    ids=["U6-01", "U6-02", "U6-03"],
)
def test_g_sep_net_intervals(data: object, low: str, high: str, delta: str) -> None:
    found = equation(data, "G-SEP-NET-POST", "E_LG")
    assert (found.low, found.high, found.delta) == (  # type: ignore[attr-defined]
        Decimal(low),
        Decimal(high),
        Decimal(delta),
    )


def test_u6_11_null_subtotal_uses_e_lt_with_its_6_1_tolerance() -> None:
    found = equation(
        amounts(["100", "100"], F=False, D="20", T="27.90", G="207.90"), "N-SEP-POST", "E_LT"
    )
    # (n + g + w + 3)·h with n = g = 2, w = 0: 0.035 (revision 6 had 0.030).
    assert (found.low, found.high) == (Decimal("-0.035"), Decimal("0.035"))  # type: ignore[attr-defined]


def test_u61_04_discount_error_counted_once_in_pre() -> None:
    data = a_case(S="200")
    pre = equation(data, "G-SEP-NET-PRE", "E_LG")
    post = equation(data, "G-SEP-NET-POST", "E_LG")
    assert (pre.low, pre.high) == (post.low, post.high)  # type: ignore[attr-defined]


def test_u6_08_undetermined_is_a_warning_with_the_lines() -> None:
    [issue] = reconcile(a_case(rates=["10", None]), H).issues
    assert issue.code == UNDETERMINED and issue.severity is Severity.WARNING
    assert issue.field_path == "global_discount"
    assert "rate: 1" in issue.message


def test_u6_16_inconclusive_names_the_unlinked_amounts() -> None:
    [issue] = reconcile(amounts(["100", "100"], F=None, D="20", G="207.90"), H).issues
    assert issue.code == INCONCLUSIVE and issue.severity is Severity.WARNING
    assert issue.field_path == "line_amounts_include_tax"
    assert "line_items, total, global_discount" in issue.message


def test_errors_carry_every_scenario_state_and_equation() -> None:
    [lines, total] = reconcile(a_case(G="212.90"), H).issues
    assert (lines.field_path, total.field_path) == ("line_items", "total")
    assert lines.severity is Severity.ERROR
    assert lines.details is not None
    states = {s["scenario"]: s["state"] for s in lines.details["scenarios"]}
    assert set(states.values()) == {"refuted"}
    post = next(s for s in lines.details["scenarios"] if s["scenario"] == "G-SEP-NET-POST")
    assert post["equations"][0] == {
        "equation": "E_LG",
        "status": "failed",
        "delta": "-1.90",
        "low": "1.96895",
        "high": "4.23105",
    }


def test_u61_09_refuted_takes_priority_over_unresolved() -> None:
    found = scenario(a_case(G="217.90", rates=[None, None]), "G-SEP-NET-POST")
    assert found.state is ScenarioState.REFUTED  # type: ignore[attr-defined]


def test_u61_07_partial_scenario() -> None:
    found = scenario(amounts(["100", "100"], F=False, S="200", G="242.00"), "N-NONE")
    assert found.state is ScenarioState.PARTIAL  # type: ignore[attr-defined]
    assert found.missing_links == ("total",)  # type: ignore[attr-defined]


def test_without_discount_only_none_scenarios() -> None:
    for discount in (None, "0"):
        result = reconcile(amounts(["100"], F=None, D=discount, S="100"), H)
        assert [s.name for s in result.scenarios] == ["N-NONE", "G-NONE"]
    assert len(reconcile(a_case(F=None), H).scenarios) == 9


def test_u6_34_no_lines_never_reports_the_line_sum() -> None:
    for g in ("121", "125", "130"):
        result = reconcile(amounts([], F=None, S="100", T="21", G=g, D="5"), H)
        assert "INV_LINES_SUM_MISMATCH" not in result.codes


# --- U-INV and U61-13: inspection of the catalog -------------------------------


def test_u_inv_1_discount_is_subtracted_exactly_once_per_chain() -> None:
    for s in SCENARIOS:
        eqs = {e.name: e for e in s.equations}
        expected = 1 if s.separate_discount else 0
        if s.family is Family.NET_LINES:
            # With S: lines -> S -> total; without S: E_LT.
            through_s = abs(eqs["E_L"].coefficient("D")) + abs(eqs["E_T"].coefficient("D"))
            assert through_s == expected, s.name
            assert abs(eqs["E_LT"].coefficient("D")) == expected, s.name
        else:
            assert abs(eqs["E_LG"].coefficient("D")) == expected, s.name


def test_u_inv_2_withholding_is_never_multiplied_by_a_rate() -> None:
    for s in SCENARIOS:
        for e in s.equations:
            assert e.coefficient("W") in (0, -1), (s.name, e.name)
            # τ bounds only D (lemma 3.3); W enters the equation once, with -1.
            if e.tau:
                assert e.coefficient("W") == -1


def test_u_inv_3_tau_only_in_e_lg() -> None:
    for s in SCENARIOS:
        for e in s.equations:
            if e.tau:
                assert e.name == "E_LG" and s.name.startswith("G-SEP-NET"), (s.name, e.name)


def test_u61_13_declared_coverage_matches_table_5_2() -> None:
    for s in SCENARIOS:
        for e in s.equations:
            base = {"E_L": "A S", "E_T": "S T W G", "E_LT": "A T W G", "E_LG": "A W G"}[e.name]
            expected = set(base.split())
            uses_d = {
                "E_L": s.separate_discount and s.name.endswith("POST"),
                "E_T": s.separate_discount and s.name.endswith("PRE"),
                "E_LT": s.separate_discount,
                "E_LG": s.separate_discount,
            }[e.name]
            if uses_d:
                expected.add("D")
            assert e.covers == expected, (s.name, e.name)
            # Every value that enters Δ is declared, and the symbols are known.
            assert e.symbols <= e.covers <= set(SYMBOL_FIELDS)


def test_catalog_shape() -> None:
    names = [s.name for s in SCENARIOS]
    assert names == [
        "N-NONE",
        "N-SEP-POST",
        "N-SEP-PRE",
        "N-IN",
        "G-NONE",
        "G-SEP-NET-POST",
        "G-SEP-NET-PRE",
        "G-SEP-GROSS",
        "G-IN",
    ]
    for s in SCENARIOS:
        kinds = [e.kind for e in s.equations]
        assert kinds.count(EquationKind.TOTAL) == 1


def test_scenario_state_is_empty_without_evaluable_equations() -> None:
    data = amounts(["100"], F=False, G="100")
    [none] = [s for s in SCENARIOS if s.name == "N-NONE"]
    assert evaluate_scenario(none, amounts_of(data), H).state is ScenarioState.EMPTY


def test_total_mismatch_alone_when_lines_cannot_be_checked() -> None:
    assert reconcile(amounts([None], F=True, S="100", T="21", G="130"), H).codes == [TOTAL]
