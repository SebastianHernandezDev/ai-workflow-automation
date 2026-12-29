"""L-07: cost from tokens and per-million prices."""

from decimal import Decimal

from app.llm.pricing import estimate_cost_usd


def test_cost_divides_by_one_million() -> None:
    # 1,000,000 input tokens at 4 USD/MTok and 500,000 output at 20 USD/MTok.
    assert estimate_cost_usd("claude-opus-5-6", 1_000_000, 500_000) == Decimal("14.000000")
    # 412 x 4 / 1e6 + 264 x 20 / 1e6 = 0.001648 + 0.00528
    assert estimate_cost_usd("claude-opus-5-6", 412, 264) == Decimal("0.006928")


def test_fallback_model_uses_its_own_price() -> None:
    assert estimate_cost_usd("claude-opus-4-8", 1_000_000, 0) == Decimal("5.000000")


def test_unknown_model_has_unknown_cost() -> None:
    assert estimate_cost_usd("claude-unknown-9", 1000, 1000) is None


def test_cost_is_exact_decimal() -> None:
    cost = estimate_cost_usd("claude-sonnet-5-6", 3, 7)
    assert isinstance(cost, Decimal) and cost == Decimal("0.000076")
