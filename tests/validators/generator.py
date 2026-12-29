"""Independent accounting engine for the property tests (revision 6, section 10.2).

It builds an invoice from its facts (line bases, rates, how the discount is
split, how tax is rounded, withholding) and computes every amount the way an
issuer would. It imports no formula and no tolerance from ``app.validators``:
the expected result comes from how the document was built (an oracle by
construction), never from evaluating the rule.

Covered dimensions (section 10.3): JPY, EUR and KWD; half-up and half-even;
1 to 25 lines or none; bases with more decimals than the currency; single or
mixed rates from 0, 4, 5, 10, 16, 21 %; no discount, percentage or fixed;
proportional, single-line or random split; separate net, separate with tax or
inside the lines; tax per line or per rate group; subtotal after, before or
absent; tax present or absent; withholding 0, 7, 15, 19 %; total from printed
or exact values in any combination; F true, false or null; rates all, none or
some hidden; invoice or credit note; and the "gross first" retail model.

Hypotheses respected: H1 (one rounding per printed value), H7 (the discount is
split into shares d_i >= 0 at each line's rate), H8 (net lines: D is net), H9
(discount with tax: S after or absent), H11 (withholding subtracts), H12 (one
rate per line), H13 (tax computed on discounted bases).
"""

import random
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, localcontext
from typing import Any

UNITS = {"JPY": Decimal(1), "EUR": Decimal("0.01"), "KWD": Decimal("0.001")}
RATES = [Decimal(r) for r in (0, 4, 5, 10, 16, 21)]
WITHHOLDING = [Decimal(0), Decimal("0.07"), Decimal("0.15"), Decimal("0.19")]


@dataclass
class Generated:
    """A generated document and the facts it was built from."""

    data: dict[str, Any]
    currency: str
    gross_lines: bool  # amounts printed with tax
    discount_location: str  # none | net | gross | inside
    subtotal_position: str  # post | pre | null
    rates_hidden: bool
    printed_f: bool | None
    tax_printed: bool
    line_amounts: list[Decimal] = field(default_factory=list)


def _round(value: Decimal, unit: Decimal, mode: str) -> Decimal:
    with localcontext() as ctx:
        ctx.prec = 80
        return value.quantize(unit, rounding=mode)


def generate(rng: random.Random) -> Generated:
    with localcontext() as ctx:
        ctx.prec = 80
        return _generate(rng)


def _generate(rng: random.Random) -> Generated:
    currency = rng.choice(list(UNITS))
    u = UNITS[currency]
    mode = rng.choice([ROUND_HALF_UP, ROUND_HALF_EVEN])

    def rnd(value: Decimal) -> Decimal:
        return _round(value, u, mode)

    n = 0 if rng.random() < 0.05 else rng.randint(1, 25)
    single_rate = rng.random() < 0.4
    rate = rng.choice(RATES)
    rates = [rate if single_rate else rng.choice(RATES) for _ in range(n)]
    # Base = quantity x price, the price with up to three decimals more than u.
    bases: list[Decimal] = []
    for _ in range(n):
        quantity = Decimal(rng.randint(1, 20))
        price = Decimal(rng.randint(1, 200_000)) * u / Decimal(10) ** rng.randint(0, 3)
        bases.append(quantity * price)
    gross_first = n >= 1 and rng.random() < 0.1
    gross_lines = gross_first or rng.random() < 0.5

    # Discount and its shares d_i >= 0 (H7).
    location = "none"
    shares = [Decimal(0)] * n
    if n >= 1 and not gross_first and rng.random() < 0.6:
        options = ["net", "inside"] + (["gross"] if gross_lines else [])  # H8
        location = rng.choice(options)
        split = rng.choice(["proportional", "single", "random"])
        pct = Decimal(rng.randint(1, 20)) / 100
        if split == "proportional":
            shares = [b * pct for b in bases]
        elif split == "single":
            k = rng.randrange(n)
            shares[k] = bases[k] * pct
        else:
            weights = [Decimal(rng.randint(0, 10)) for _ in range(n)]
            if not any(weights):
                weights[0] = Decimal(1)
            total_weight = sum(weights)
            pool = sum(bases) * pct
            shares = [min(pool * w / total_weight, b) for w, b in zip(weights, bases, strict=True)]
        if rng.random() < 0.3:  # fixed amount: the exact discount printed at u
            exact_d = sum(shares, Decimal(0))
            fixed = rnd(exact_d)
            if exact_d > 0:
                shares = [s * fixed / exact_d for s in shares]
    exact_discount = sum(shares, Decimal(0))
    if exact_discount == 0:
        location = "none"

    net_bases = [b - d for b, d in zip(bases, shares, strict=True)]
    gross_amounts: list[Decimal] = []
    if gross_first:
        # Retail: gross amounts fixed at u, tax extracted per rate group.
        gross_amounts = [rnd(b * (1 + r)) for b, r in zip(bases, rates, strict=True)]
        groups: dict[Decimal, Decimal] = {}
        for amount, r in zip(gross_amounts, rates, strict=True):
            groups[r] = groups.get(r, Decimal(0)) + amount
        tax_printed_value = sum((rnd(g * r / (1 + r)) for r, g in groups.items()), Decimal(0))
        exact_tax = tax_printed_value
        exact_sub = sum(gross_amounts, Decimal(0)) - tax_printed_value
    else:
        exact_tax = sum((b * r / 100 for b, r in zip(net_bases, rates, strict=True)), Decimal(0))
        if rng.random() < 0.5:  # per line
            tax_printed_value = sum(
                (rnd(b * r / 100) for b, r in zip(net_bases, rates, strict=True)), Decimal(0)
            )
        else:  # per rate group
            groups = {}
            for b, r in zip(net_bases, rates, strict=True):
                groups[r] = groups.get(r, Decimal(0)) + b
            tax_printed_value = sum((rnd(g * r / 100) for r, g in groups.items()), Decimal(0))
        exact_sub = sum(net_bases, Decimal(0))
    if n == 0:
        exact_sub = Decimal(rng.randint(1, 100_000)) * u
        r0 = rng.choice(RATES)
        exact_tax = exact_sub * r0 / 100
        tax_printed_value = rnd(exact_tax)

    # Printed line amounts.
    if gross_first:
        lines = gross_amounts
    else:
        shown = net_bases if location == "inside" else bases
        lines = [
            rnd(b * (1 + r / 100)) if gross_lines else rnd(b)
            for b, r in zip(shown, rates, strict=True)
        ]

    # Printed discount.
    if location == "net" or location == "inside":
        printed_d: Decimal | None = rnd(exact_discount)
    elif location == "gross":
        printed_d = rnd(
            sum((d * (1 + r / 100) for d, r in zip(shares, rates, strict=True)), Decimal(0))
        )
    else:
        printed_d = None

    # Subtotal position: "pre" only for a separate net discount (H9).
    positions = ["post", "null"] + (["pre"] if location == "net" else [])
    position = rng.choice(positions)
    exact_pre = sum(bases, Decimal(0))
    sub_exact = exact_pre if position == "pre" else exact_sub
    sub_printed = rnd(sub_exact)

    w_rate = rng.choice(WITHHOLDING)
    exact_w = exact_sub * w_rate if w_rate else None
    printed_w = rnd(exact_w) if exact_w is not None else None

    # Total from printed or exact values, in any combination (H1 as refined in 6.1).
    s_used = sub_printed if rng.random() < 0.5 else sub_exact
    t_used = tax_printed_value if rng.random() < 0.5 else exact_tax
    w_used = Decimal(0) if exact_w is None else (printed_w if rng.random() < 0.5 else exact_w)
    d_used = Decimal(0)
    if position == "pre":
        assert printed_d is not None
        d_used = printed_d if rng.random() < 0.5 else exact_discount
    total = rnd(s_used - d_used + t_used - (w_used or Decimal(0)))

    tax_shown = rng.random() < 0.7
    hide = rng.choice(["none", "all", "some"]) if n else "none"
    shown_rates: list[Decimal | None] = list(rates)
    if hide == "all":
        shown_rates = [None] * n
    elif hide == "some":
        shown_rates[rng.randrange(n)] = None
    f_choice = rng.random()
    printed_f = None if f_choice < 0.2 else gross_lines

    credit = rng.random() < 0.15
    sign = Decimal(-1) if credit else Decimal(1)

    def s(value: Decimal | None) -> str | None:
        return None if value is None else str(value)

    data = {
        "document_kind": "credit_note" if credit else "invoice",
        "invoice_number": "G-1",
        "referenced_invoice_number": "G-0" if credit else None,
        "issue_date": "2026-06-01",
        "due_date": None,
        "currency": currency,
        "supplier": {"name": "Gen", "tax_id": None, "address": None, "email": None},
        "customer": {"name": None, "tax_id": None, "address": None, "email": None},
        "line_items": [
            {
                "description": f"Line {i}",
                "quantity": None,
                "unit_price": None,
                "amount": s(sign * amount),
                "tax_rate": s(r),
            }
            for i, (amount, r) in enumerate(zip(lines, shown_rates, strict=True))
        ],
        "line_amounts_include_tax": printed_f,
        "subtotal": None if position == "null" else s(sign * sub_printed),
        "global_discount": s(printed_d),
        "tax_total": s(sign * tax_printed_value) if tax_shown else None,
        "withholding_total": s(printed_w),
        "total": s(sign * total),
    }
    return Generated(
        data=data,
        currency=currency,
        gross_lines=gross_lines,
        discount_location=location,
        subtotal_position=position,
        rates_hidden=hide != "none",
        printed_f=printed_f,
        tax_printed=tax_shown,
        line_amounts=lines,
    )
