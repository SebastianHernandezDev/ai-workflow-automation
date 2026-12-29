"""Catalog of accounting scenarios for the invoice reconciliation, as data.

This is the table of the extraction schema design, revision 6.1, sections 3.1,
3.2, 4.1 and 5.2, written as it appears there. The evaluator in
``reconciliation.py`` walks it with no condition of its own per scenario, so
the tests can inspect the catalog directly (U-INV-1 to U-INV-3, U61-13).

Symbols (revision 6, section 2.1):

- ``A`` sum of line amounts (exists only if n >= 1 and every amount is present)
- ``S`` subtotal, ``T`` tax_total, ``W`` withholding_total (null counts as 0)
- ``G`` total, ``D`` global_discount

Every tolerance is ``P x h`` with ``P = const + n_coef·n + g_coef·g + w_coef·w``.
The equations with ``tau`` (G-SEP-NET) accept ``Δ`` in
``[D·r_min - tol, D·r_max + tol]`` with ``tol = (P + r_max)·h``.
"""

from dataclasses import dataclass
from enum import StrEnum


class Family(StrEnum):
    NET_LINES = "net_lines"  # F = false: line amounts before tax
    GROSS_LINES = "gross_lines"  # F = true: line amounts include tax


class EquationKind(StrEnum):
    LINES = "lines"  # E_L, E_LT, E_LG: INV_LINES_SUM_MISMATCH
    TOTAL = "total"  # E_T: INV_TOTAL_MISMATCH


# Field each symbol reads, for messages and field paths.
SYMBOL_FIELDS = {
    "A": "line_items",
    "S": "subtotal",
    "T": "tax_total",
    "W": "withholding_total",
    "G": "total",
    "D": "global_discount",
}
# A missing withholding is 0, not a missing value (revision 6.1, section 3).
OPTIONAL_SYMBOLS = frozenset({"W"})


@dataclass(frozen=True, slots=True)
class Tolerance:
    """P = const + n_coef·n + g_coef·g + w_coef·w (table 4.1)."""

    const: int
    n_coef: int = 0
    g_coef: int = 0
    w_coef: int = 0

    def units(self, n: int, g: int, w: int) -> int:
        return self.const + self.n_coef * n + self.g_coef * g + self.w_coef * w


@dataclass(frozen=True, slots=True)
class Equation:
    name: str
    kind: EquationKind
    # Δ = Σ coefficient · value of the symbol.
    delta: tuple[tuple[str, int], ...]
    tolerance: Tolerance
    # Fields this equation links, for the chain coverage (table 5.2).
    covers: frozenset[str]
    # E_LT: evaluated only when S is null.
    only_without_subtotal: bool = False
    # E_LG of G-SEP-NET: Δ is compared with [D·r_min, D·r_max] and needs V1.
    tau: bool = False

    @property
    def symbols(self) -> frozenset[str]:
        return frozenset(symbol for symbol, _ in self.delta)

    @property
    def required(self) -> frozenset[str]:
        """Values that must be printed for the equation to be evaluable."""
        return self.symbols - OPTIONAL_SYMBOLS

    def coefficient(self, symbol: str) -> int:
        return sum(coef for name, coef in self.delta if name == symbol)


@dataclass(frozen=True, slots=True)
class Scenario:
    name: str
    family: Family
    # True for SEP scenarios: they subtract D once, and D is part of the chain.
    separate_discount: bool
    # True for the scenarios that exist also when D is null or 0.
    without_discount: bool
    equations: tuple[Equation, ...]


def _eq(
    name: str,
    kind: EquationKind,
    delta: dict[str, int],
    tolerance: Tolerance,
    covers: str,
    *,
    only_without_subtotal: bool = False,
    tau: bool = False,
) -> Equation:
    return Equation(
        name=name,
        kind=kind,
        delta=tuple(delta.items()),
        tolerance=tolerance,
        covers=frozenset(covers.split()),
        only_without_subtotal=only_without_subtotal,
        tau=tau,
    )


L = EquationKind.LINES
T = EquationKind.TOTAL

# --- shared equations --------------------------------------------------------

# E_T, S posterior or no discount: S + T - W - G, ±(2 + g + w)·h.
E_T = _eq("E_T", T, {"S": 1, "T": 1, "W": -1, "G": -1}, Tolerance(2, g_coef=1, w_coef=1), "S T W G")
# E_T, S previous to the discount: S - D + T - W - G, ±(3 + g + w)·h.
E_T_PRE = _eq(
    "E_T",
    T,
    {"S": 1, "D": -1, "T": 1, "W": -1, "G": -1},
    Tolerance(3, g_coef=1, w_coef=1),
    "S T W G D",
)

# Net lines (F = false).
E_L = _eq("E_L", L, {"A": 1, "S": -1}, Tolerance(1, n_coef=1), "A S")
E_L_POST = _eq("E_L", L, {"A": 1, "D": -1, "S": -1}, Tolerance(2, n_coef=1), "A S D")
E_LT = _eq(
    "E_LT",
    L,
    {"A": 1, "T": 1, "W": -1, "G": -1},
    Tolerance(2, n_coef=1, g_coef=1, w_coef=1),
    "A T W G",
    only_without_subtotal=True,
)
E_LT_SEP = _eq(
    "E_LT",
    L,
    {"A": 1, "D": -1, "T": 1, "W": -1, "G": -1},
    Tolerance(3, n_coef=1, g_coef=1, w_coef=1),
    "A T W G D",
    only_without_subtotal=True,
)

# Gross lines (F = true).
E_LG = _eq(
    "E_LG",
    L,
    {"A": 1, "G": -1, "W": -1},
    Tolerance(1, n_coef=1, g_coef=1, w_coef=2),
    "A W G",
)
E_LG_NET = _eq(
    "E_LG",
    L,
    {"A": 1, "D": -1, "G": -1, "W": -1},
    Tolerance(2, n_coef=1, g_coef=1, w_coef=2),
    "A W G D",
    tau=True,
)
E_LG_GROSS = _eq(
    "E_LG",
    L,
    {"A": 1, "D": -1, "G": -1, "W": -1},
    Tolerance(2, n_coef=1, g_coef=1, w_coef=2),
    "A W G D",
)

N = Family.NET_LINES
G = Family.GROSS_LINES

SCENARIOS: tuple[Scenario, ...] = (
    Scenario("N-NONE", N, False, True, (E_L, E_T, E_LT)),
    Scenario("N-SEP-POST", N, True, False, (E_L_POST, E_T, E_LT_SEP)),
    Scenario("N-SEP-PRE", N, True, False, (E_L, E_T_PRE, E_LT_SEP)),
    Scenario("N-IN", N, False, False, (E_L, E_T, E_LT)),
    Scenario("G-NONE", G, False, True, (E_LG, E_T)),
    Scenario("G-SEP-NET-POST", G, True, False, (E_LG_NET, E_T)),
    Scenario("G-SEP-NET-PRE", G, True, False, (E_LG_NET, E_T_PRE)),
    Scenario("G-SEP-GROSS", G, True, False, (E_LG_GROSS, E_T)),
    Scenario("G-IN", G, False, False, (E_LG, E_T)),
)
