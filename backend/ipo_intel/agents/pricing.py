"""Claude price table (USD per million tokens). The single place where LLM costs are defined.

Source: the bundled Claude API reference (shared/models.md and shared/model-migration.md), read 2026-12-15.
If Anthropic changes prices, edit this table only. Unknown models are costed at the most expensive known
rate (a conservative upper bound) and flagged, never silently costed at zero.
"""
from __future__ import annotations

from dataclasses import dataclass

PRICE_TABLE_VERSION = "2026-12-15"


@dataclass(frozen=True)
class ModelPrice:
    input: float            # uncached input tokens
    output: float           # output tokens (includes thinking)
    cache_write_5m: float   # 1.25x input
    cache_write_1h: float   # 2x input
    cache_read: float


# (max prompt tokens for this rate card or None for "any length", price). First matching card wins.
MODEL_PRICES: dict[str, list[tuple[int | None, ModelPrice]]] = {
    "claude-opus-5-5": [(None, ModelPrice(4.00, 20.00, 5.00, 8.00, 0.20))],
    "claude-sonnet-5-5": [(None, ModelPrice(2.00, 10.00, 2.50, 4.00, 0.10))],
    # Haiku 5.5 has two rate cards chosen by total prompt length (<=100K tokens vs longer).
    "claude-haiku-5-5": [(100_000, ModelPrice(0.10, 0.50, 0.125, 0.20, 0.01)),
                         (None, ModelPrice(0.50, 2.50, 0.625, 1.00, 0.05))],
}
WEB_SEARCH_USD_PER_REQUEST = 10.0 / 1000      # $10 per 1,000 searches
WEB_FETCH_USD_PER_REQUEST = 0.0               # web fetch bills tokens only

_FALLBACK = ModelPrice(*(max(getattr(card, f) for cards in MODEL_PRICES.values() for _, card in cards)
                         for f in ("input", "output", "cache_write_5m", "cache_write_1h", "cache_read")))


def price_for(model: str, prompt_tokens: int) -> tuple[ModelPrice, bool]:
    """Rate card for a model at a given total prompt size. Returns (price, known)."""
    cards = MODEL_PRICES.get(model)
    if not cards:
        return _FALLBACK, False
    for limit, card in cards:
        if limit is None or prompt_tokens <= limit:
            return card, True
    return cards[-1][1], True


def cost_usd(model: str, *, input_tokens: int = 0, output_tokens: int = 0, cache_read_tokens: int = 0,
             cache_write_5m_tokens: int = 0, cache_write_1h_tokens: int = 0,
             web_search_requests: int = 0, web_fetch_requests: int = 0) -> tuple[float, bool]:
    """Cost of one call in USD. Returns (cost, price_known)."""
    prompt = input_tokens + cache_read_tokens + cache_write_5m_tokens + cache_write_1h_tokens
    p, known = price_for(model, prompt)
    usd = (input_tokens * p.input + output_tokens * p.output + cache_read_tokens * p.cache_read
           + cache_write_5m_tokens * p.cache_write_5m + cache_write_1h_tokens * p.cache_write_1h) / 1_000_000
    usd += web_search_requests * WEB_SEARCH_USD_PER_REQUEST + web_fetch_requests * WEB_FETCH_USD_PER_REQUEST
    return round(usd, 6), known


def estimate_cost(model: str, *, prompt_tokens: int, output_tokens: int, web_searches: int = 0) -> float:
    """Upper-bound style estimate used for the pre-call budget check (no cache discount assumed)."""
    p, _ = price_for(model, prompt_tokens)
    return (prompt_tokens * p.input + output_tokens * p.output) / 1_000_000 + web_searches * WEB_SEARCH_USD_PER_REQUEST
