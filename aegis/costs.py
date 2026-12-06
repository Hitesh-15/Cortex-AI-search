"""Standalone model-tier pricing table and deterministic USD estimation for Aegis."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


MODEL_TIER_ORDER: tuple[str, ...] = ("local", "cheap_cloud", "standard_cloud", "frontier_cloud")


@dataclass(frozen=True)
class ModelTierPricing:
    """Deterministic unit economics definition for an Aegis model tier."""

    tier: str
    default_model: str
    prompt_per_million_usd: float
    completion_per_million_usd: float
    is_cloud: bool


DEFAULT_TIER_PRICING: dict[str, ModelTierPricing] = {
    "local": ModelTierPricing(
        tier="local",
        default_model="gemma4:26b",
        prompt_per_million_usd=0.0,
        completion_per_million_usd=0.0,
        is_cloud=False,
    ),
    "cheap_cloud": ModelTierPricing(
        tier="cheap_cloud",
        default_model="openrouter/cheap",
        prompt_per_million_usd=0.30,
        completion_per_million_usd=1.20,
        is_cloud=True,
    ),
    "standard_cloud": ModelTierPricing(
        tier="standard_cloud",
        default_model="openrouter/standard",
        prompt_per_million_usd=1.50,
        completion_per_million_usd=6.00,
        is_cloud=True,
    ),
    "frontier_cloud": ModelTierPricing(
        tier="frontier_cloud",
        default_model="openrouter/frontier",
        prompt_per_million_usd=5.00,
        completion_per_million_usd=15.00,
        is_cloud=True,
    ),
}


def normalize_tier(tier: str | None) -> str:
    clean = (tier or "").strip().lower()
    if clean not in MODEL_TIER_ORDER:
        raise ValueError(f"Unsupported Aegis model tier `{tier}`; expected one of {MODEL_TIER_ORDER}.")
    return clean


def tier_rank(tier: str) -> int:
    return MODEL_TIER_ORDER.index(normalize_tier(tier))


def is_cloud_tier(tier: str) -> bool:
    return normalize_tier(tier) != "local"


def default_model_for_tier(tier: str, pricing: Mapping[str, ModelTierPricing] | None = None) -> str:
    norm = normalize_tier(tier)
    table = pricing or DEFAULT_TIER_PRICING
    entry = table.get(norm) or DEFAULT_TIER_PRICING[norm]
    return entry.default_model


def estimate_tier_cost_usd(
    tier: str,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    pricing: Mapping[str, ModelTierPricing] | None = None,
) -> float:
    """Compute exact USD cost for a tier from token counts without inventing phantom spend."""
    norm = normalize_tier(tier)
    if norm == "local":
        return 0.0
    in_tok = max(0, int(prompt_tokens or 0))
    out_tok = max(0, int(completion_tokens or 0))
    if in_tok == 0 and out_tok == 0:
        return 0.0
    table = pricing or DEFAULT_TIER_PRICING
    entry = table.get(norm) or DEFAULT_TIER_PRICING[norm]
    cost = (in_tok / 1_000_000.0) * entry.prompt_per_million_usd + (out_tok / 1_000_000.0) * entry.completion_per_million_usd
    return round(cost, 6)
