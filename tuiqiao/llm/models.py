"""What Tuiqiao needs to know about Claude models: capabilities and prices.

The table covers the models a deployment is likely to configure through
``TUIQIAO_MODEL``.  Unknown model ids are treated conservatively: thinking and
effort are left at the API defaults, refusal fallbacks are not requested, and
costs are estimated with the default model's prices (and flagged as such).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens."""

    input: float
    output: float
    cache_read: float

    @property
    def cache_write(self) -> float:
        """Five-minute cache writes cost 1.25× the input price."""
        return self.input * 1.25


PRICES: Dict[str, Price] = {
    "claude-opus-5-5": Price(4.00, 20.00, 0.20),
    "claude-fable-5-2": Price(8.00, 40.00, 0.20),
    "claude-mythos-5-2": Price(8.00, 40.00, 0.20),
    "claude-fable-5-1": Price(10.00, 50.00, 0.25),
    "claude-mythos-5-1": Price(10.00, 50.00, 0.25),
    "claude-fable-5": Price(10.00, 50.00, 1.00),
    "claude-opus-5": Price(5.00, 25.00, 0.50),
    "claude-opus-4-8": Price(5.00, 25.00, 0.50),
    "claude-opus-4-7": Price(5.00, 25.00, 0.50),
    "claude-opus-4-6": Price(5.00, 25.00, 0.50),
    "claude-sonnet-5-5": Price(2.00, 10.00, 0.10),
    "claude-sonnet-5": Price(2.00, 10.00, 0.20),
    "claude-sonnet-4-6": Price(3.00, 15.00, 0.30),
    "claude-haiku-5-5": Price(0.10, 0.50, 0.01),
    "claude-haiku-4-5": Price(1.00, 5.00, 0.10),
}

DEFAULT_PRICE_MODEL = "claude-opus-5-5"

#: Models on which adaptive thinking is available (and, for the 4.7/4.8
#: generation, must be requested explicitly because omission disables it).
_ADAPTIVE_PREFIXES: Tuple[str, ...] = (
    "claude-opus-5", "claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6",
    "claude-sonnet-5", "claude-sonnet-4-6", "claude-fable-", "claude-mythos-",
    "claude-haiku-5",
)

#: Models that reject ``output_config.effort``.
_NO_EFFORT_PREFIXES: Tuple[str, ...] = ("claude-haiku-4-5", "claude-sonnet-4-5")

#: Models for which the server-side ``fallbacks`` parameter is recommended.
_FALLBACK_MODELS = frozenset({
    "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5",
    "claude-sonnet-5-5",
})

#: Largest ``max_tokens`` a single request may ask for.
MAX_OUTPUT_TOKENS = 128_000

FALLBACK_BETA = "server-side-fallback-2026-07-01"


def base_id(model: str) -> str:
    """Strip a context-window suffix such as ``[1m]``."""
    return model.split("[", 1)[0].strip()


def price(model: str) -> Tuple[Price, bool]:
    """Return ``(price, exact)``; ``exact`` is False for an unknown model."""
    mid = base_id(model)
    if mid in PRICES:
        return PRICES[mid], True
    for known in sorted(PRICES, key=len, reverse=True):
        if mid.startswith(known + "-"):          # dated snapshot ids
            return PRICES[known], True
    return PRICES[DEFAULT_PRICE_MODEL], False


def supports_adaptive_thinking(model: str) -> bool:
    return base_id(model).startswith(_ADAPTIVE_PREFIXES)


def supports_effort(model: str) -> bool:
    return not base_id(model).startswith(_NO_EFFORT_PREFIXES)


def supports_server_fallbacks(model: str) -> bool:
    return base_id(model) in _FALLBACK_MODELS


def cost_usd(model: str, *, input_tokens: int = 0, output_tokens: int = 0,
             cache_read: int = 0, cache_write: int = 0) -> Tuple[float, bool]:
    p, exact = price(model)
    total = (input_tokens * p.input + output_tokens * p.output
             + cache_read * p.cache_read + cache_write * p.cache_write) / 1_000_000
    return total, exact


def describe(model: str) -> Dict[str, object]:
    p, exact = price(model)
    return {
        "model": model,
        "adaptive_thinking": supports_adaptive_thinking(model),
        "effort": supports_effort(model),
        "server_fallbacks": supports_server_fallbacks(model),
        "price_per_mtok": {"input": p.input, "output": p.output, "cache_read": p.cache_read,
                           "cache_write_5m": p.cache_write},
        "price_known": exact,
    }


def known_model(model: Optional[str]) -> bool:
    return bool(model) and price(model or "")[1]
