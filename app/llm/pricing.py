"""Prices per million tokens, used for ``estimated_cost_usd`` (design C-3).

Source: https://platform.claude.com/docs/en/about-claude/pricing, base input and
output prices, checked on 2026-12-21. The table covers the default model, the
cheaper alternative and the server-side fallback targets of Claude Opus 5.6.
A model that is not listed gets an unknown cost (``None``), never another
model's price.
"""

import logging
from dataclasses import dataclass
from decimal import Decimal

logger = logging.getLogger(__name__)

PRICES_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"
PRICES_CHECKED_ON = "2026-12-21"
TOKENS_PER_PRICE_UNIT = Decimal(1_000_000)


@dataclass(frozen=True, slots=True)
class ModelPrice:
    input_per_mtok: Decimal
    output_per_mtok: Decimal


PRICES: dict[str, ModelPrice] = {
    "claude-opus-5-6": ModelPrice(Decimal("4"), Decimal("20")),
    "claude-sonnet-5-6": ModelPrice(Decimal("2"), Decimal("10")),
    # Fallback targets of claude-opus-5-6.
    "claude-opus-5-5": ModelPrice(Decimal("4"), Decimal("20")),
    "claude-opus-5": ModelPrice(Decimal("5"), Decimal("25")),
    "claude-opus-4-8": ModelPrice(Decimal("5"), Decimal("25")),
}

COST_QUANTUM = Decimal("0.000001")  # extraction_results.estimated_cost_usd is NUMERIC(12, 6)


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> Decimal | None:
    """Cost of one answered attempt, priced with the model that produced it."""
    price = PRICES.get(model)
    if price is None:
        logger.warning("No price known for model %s; cost stored as unknown", model)
        return None
    cost = (
        Decimal(input_tokens) / TOKENS_PER_PRICE_UNIT * price.input_per_mtok
        + Decimal(output_tokens) / TOKENS_PER_PRICE_UNIT * price.output_per_mtok
    )
    return cost.quantize(COST_QUANTUM)
