"""The numeric cases of the extraction schema design, revisions 6 and 6.1.

Each case keeps the values of the design document and the result it
expects. The unit tests run them against the approved rule, and the mutation
tests run them against each defective variant (revision 6.1, section 7.4).
EUR unless stated: u = 0.01, h = 0.005; rates 10 % and 21 %.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from app.schemas.extraction import InvoiceExtraction
from app.validators.decimal_math import half_unit, minor_unit, normalize_credit_note
from tests.validators.factories import amounts

UNDETERMINED = "INV_DISCOUNT_TAX_UNDETERMINED"
INCONCLUSIVE = "INV_RECONCILIATION_INCONCLUSIVE"
LINES = "INV_LINES_SUM_MISMATCH"
TOTAL = "INV_TOTAL_MISMATCH"
INCONSISTENT = "INV_AMOUNTS_INCONSISTENT"


@dataclass(frozen=True)
class Case:
    id: str
    data: InvoiceExtraction
    expected: tuple[str, ...] = ()
    factor: Decimal = field(default=Decimal(1))

    @property
    def h(self) -> Decimal:
        u = minor_unit(self.data.currency)
        assert u is not None
        return half_unit(u, self.factor)

    @property
    def normalized(self) -> InvoiceExtraction:
        return normalize_credit_note(self.data)


A_LINES = ("110", "121")  # bases 100 + 100 at 10 % and 21 %


def a_case(**changes: object) -> InvoiceExtraction:
    """Scenario A of the design: D 20 net, S 180, T 27.90, G 207.90."""
    values: dict[str, object] = {"D": "20", "S": "180", "T": "27.90", "G": "207.90"}
    values.update(changes)
    lines = values.pop("lines", A_LINES)
    return amounts(lines, **values)  # type: ignore[arg-type]


# --- revision 6, section 9.1, with revision 6.1 values (section 6) ------------

VALID = [
    Case("U6-01", amounts(["121.00"], D="10", S="90", T="18.90", G="108.90", rates=["21"])),
    Case("U6-02", a_case()),
    Case("U6-03", a_case(W="27.00", G="180.90")),
    Case("U6-04", a_case(T="26.80", G="206.80")),  # all of D on the 21 % line
    Case("U6-05", a_case(T="29.00", G="209.00")),  # all of D on the 10 % line
    Case("U6-06", a_case(T="28.12", G="208.12")),  # split 12/8
    Case("U6-07", a_case(lines=("99", "108.90"))),  # discount inside the lines
    Case("U6-10", a_case(D="23.10")),  # discount printed with tax
    Case("U6-11-post", amounts(["100", "100"], F=False, D="20", S="180", T="27.90", G="207.90")),
    Case("U6-11-pre", amounts(["100", "100"], F=False, D="20", S="200", T="27.90", G="207.90")),
    Case("U6-11-null", amounts(["100", "100"], F=False, D="20", T="27.90", G="207.90")),
    Case(
        "U6-17",
        a_case(lines=("-110", "-121"), S="-180", T="-27.90", G="-207.90", kind="credit_note"),
    ),
    # U61-01: N1, where g is needed (section 2.3).
    Case("U61-01", amounts(["68.15", "11.68"], S="71.62", T="8.23", G="79.85")),
    # N5a: three lines, all of D on the 21 % line.
    Case(
        "N5a",
        amounts(
            ["110", "121", "1.10"], D="20", S="181", T="26.90", G="207.90", rates=["10", "21", "10"]
        ),
    ),
    # U61-12: N5b, an omitted line below A* is not detectable (limitation L1).
    Case("U61-12", amounts(["110", "121"], D="20", S="181", T="26.90", G="207.90")),
    # Tax rounded per line: 5 x 0.294 printed as 0.29; G computed with exact tax.
    Case(
        "G1-per-line-tax",
        amounts(["1.40"] * 5, F=False, S="7.00", T="1.45", G="8.47", rates=["21"] * 5),
    ),
]

WARNINGS = [
    Case("U6-08", a_case(rates=[None, None]), (UNDETERMINED,)),
    Case("U6-09", a_case(rates=["10", None]), (UNDETERMINED,)),
    Case("U6-16", amounts(["100", "100"], F=None, D="20", G="207.90"), (INCONCLUSIVE,)),
    Case("U61-07", amounts(["100", "100"], F=False, S="200", G="242.00"), (INCONCLUSIVE,)),
    Case("U61-10", amounts(["100", "100"], F=False, G="242"), (INCONCLUSIVE,)),
    Case("U6-32", a_case(rates=["10", "150"]), (UNDETERMINED,)),
    Case(
        "U6-36",
        amounts(["110", "121"], F=None, D="20", G="207.90", rates=[None, None]),
        (UNDETERMINED,),
    ),
]

ERRORS = [
    Case("U6-12", a_case(lines=("110",), rates=["10"]), (LINES,)),
    Case("U6-13", a_case(lines=("110", "121", "110"), rates=["10", "21", "10"]), (LINES,)),
    Case("U6-14", a_case(G="187.90"), (LINES,)),
    Case("U6-15", a_case(G="212.90"), (LINES, TOTAL)),
    Case("U61-08", amounts(["100"], F=False, S="200", G="231", rates=["21"]), (LINES,)),
    Case("U61-09", a_case(G="217.90", rates=[None, None]), (TOTAL,)),
    # Lines fail where E_T passes and vice versa: no single field to blame.
    Case(
        "U6-35",
        amounts(["100", "100"], F=False, D="20", S="180", T="37.80", G="197.80"),
        (INCONSISTENT,),
    ),
]

STRUCTURE = [
    Case("U6-33", amounts([], F=None, G="100"), ()),
    Case("U61-11", amounts([], F=False, G="100"), ()),
    # U6-34: no lines, only E_T; never INV_LINES_SUM_MISMATCH.
    Case("U6-34-pass", amounts([], F=True, S="100", T="21", G="121"), ()),
    Case("U6-34-fail", amounts([], F=True, S="100", T="21", G="125"), (TOTAL,)),
    # U6-33 second part: lines and G but nothing evaluable.
    Case("U6-33-lines", amounts(["100", "100"], F=False, G="200"), (INCONCLUSIVE,)),
]


def _boundary(id_: str, expected: tuple[str, ...], **changes: object) -> Case:
    return Case(id_, a_case(**changes), expected)


# --- boundaries built by hand at the exact limit -------------------------------

# U6-20/21: scenario A without S and T, E_LG of G-SEP-NET only.
# Δ = 231 - 20 - G must lie in [2 - 0.03105, 4.2 + 0.03105].
BOUNDARIES = [
    _boundary("U6-20-high", (), S=None, T=None, G="206.77"),  # Δ 4.23
    _boundary("U6-21-high", (LINES,), S=None, T=None, G="206.76"),  # Δ 4.24
    _boundary("U6-20-low", (), S=None, T=None, G="209.03"),  # Δ 1.97
    _boundary("U6-21-low", (LINES,), S=None, T=None, G="209.04"),  # Δ 1.96
    # U6-22: E_T alone (two lines without amount, so g = 2): ±0.02.
    Case("U6-22-pass", amounts([None, None], S="100", T="21", G="121.02"), ()),
    Case("U6-22-fail", amounts([None, None], S="100", T="21", G="121.03"), (TOTAL,)),
    # U6-23: the same E_T boundary in JPY (u = 1) and KWD (u = 0.001).
    Case("U6-23-JPY-pass", amounts([None, None], S="100", T="21", G="123", currency="JPY"), ()),
    Case(
        "U6-23-JPY-fail",
        amounts([None, None], S="100", T="21", G="124", currency="JPY"),
        (TOTAL,),
    ),
    Case("U6-23-KWD-pass", amounts([None, None], S="100", T="21", G="121.002", currency="KWD"), ()),
    Case(
        "U6-23-KWD-fail",
        amounts([None, None], S="100", T="21", G="121.003", currency="KWD"),
        (TOTAL,),
    ),
    # U6-24: factor 2 doubles every term, 2w and r_max·h included:
    # tol = 8.21 x 0.01 = 0.0821 around [2, 4.2] with W 27.
    Case("U6-24-high", a_case(S=None, T=None, W="27", G="179.72"), (), Decimal(2)),  # 4.28
    Case("U6-24-high-out", a_case(S=None, T=None, W="27", G="179.71"), (LINES,), Decimal(2)),
    Case("U6-24-low", a_case(S=None, T=None, W="27", G="182.08"), (), Decimal(2)),  # 1.92
    Case("U6-24-low-out", a_case(S=None, T=None, W="27", G="182.09"), (LINES,), Decimal(2)),
    # U61-05: E_LG uses 2w. W 27, tol = 8.21 h = 0.04105.
    _boundary("U61-05-high", (), S=None, T=None, W="27", G="179.76"),  # Δ 4.24
    _boundary("U61-05-low", (), S=None, T=None, W="27", G="182.04"),  # Δ 1.96
    _boundary("U61-05-high-out", (LINES,), S=None, T=None, W="27", G="179.75"),  # Δ 4.25
    _boundary("U61-05-low-out", (LINES,), S=None, T=None, W="27", G="182.05"),  # Δ 1.95
    # U61-06: E_LT uses +2. Net lines, no discount, n = 2, S null: ±0.03.
    Case("U61-06-pass", amounts(["100", "100"], F=False, T="42", G="241.97"), ()),
    Case("U61-06-fail", amounts(["100", "100"], F=False, T="42", G="241.96"), (LINES,)),
    # U61-14: D 20.19, Δ 4.27 passes only with r_max·h; 4.28 fails.
    _boundary("U61-14-pass", (), D="20.19", S=None, T=None, G="206.54"),
    _boundary("U61-14-fail", (LINES,), D="20.19", S=None, T=None, G="206.53"),
]
# U61-03: rows of table 4.2 with zero slack: the observed maximum passes and one
# more unit fails.
SLACK_ZERO = [
    Case("U61-03-EL-pass", amounts(["100", "100.01"], F=False, S="200"), ()),
    Case("U61-03-EL-fail", amounts(["100", "100.02"], F=False, S="200"), (LINES,)),
    Case("U61-03-ET-W-pass", amounts([None, None], S="100", T="21", W="15", G="106.02"), ()),
    Case(
        "U61-03-ET-W-fail",
        amounts([None, None], S="100", T="21", W="15", G="106.03"),
        (TOTAL,),
    ),
    Case("U61-03-ELG-pass", amounts(["110", "121"], G="230.98"), ()),
    Case("U61-03-ELG-fail", amounts(["110", "121"], G="230.97"), (LINES,)),
]

ALL_CASES = VALID + WARNINGS + ERRORS + STRUCTURE + BOUNDARIES + SLACK_ZERO
