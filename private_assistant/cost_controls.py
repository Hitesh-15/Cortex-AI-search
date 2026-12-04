"""Cost controls, public-only OpenRouter routing, and monthly spend tracking."""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

import requests

from private_assistant.db import utc_now_iso
from private_assistant.guardrails import OutboundGuard, format_error
from private_assistant.ollama_client import classify_data_scope


DEFAULT_CHEAP_OPENROUTER_MODEL = "auto"
OPENROUTER_KEY_INFO_URL = "https://openrouter.ai/api/v1/auth/key"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_FALLBACK_MODEL = "openrouter/auto"

AUTO_MODEL_SENTINELS = frozenset({"", "auto", "openrouter/auto"})
RETIRED_OPENROUTER_MODELS = frozenset({"google/gemini-2.0-flash-lite-001"})

_CATALOG_TTL_SECONDS = 6 * 3600
_TRANSIENT_FAILURE_TTL_SECONDS = 60
_MODEL_CACHE_LOCK = threading.Lock()
_MODEL_CACHE: dict[str, Any] = {"expires_at": 0.0, "result": None}

_EXCLUDED_SLUG_PARTS = (
    "preview",
    "beta",
    "alpha",
    "audio",
    "image",
    "embed",
    "realtime",
    "guard",
    "codex",
    "whisper",
    "tts",
    "vision",
    "vl-",
    "ocr",
    "moderation",
    "safeguard",
    "deep-research",
    "nano",
    "thinking",
    "o1-",
    "o3-",
)
_TRUSTED_PROVIDER_PREFIXES = (
    "google/gemini-",
    "anthropic/claude-",
    "openai/gpt-",
    "deepseek/deepseek-",
    "qwen/qwen",
    "x-ai/grok",
    "meta-llama/",
)
_LARGE_TIER_MARKERS = ("-max", "-pro", "-sonnet", "-plus", "-terra", "-hydrogen", "405b", "235b", "120b", "70b")
_SMALL_OR_MOE_MARKERS = ("a3b", "-lite", "-mini", "-micro", "-8b", "-7b", "-3b")
_BALANCED_TIER_MARKERS = ("-flash", "-haiku", "-luna", "deepseek-v", "grok", "-mini", "35b", "27b")
_TINY_TIER_MARKERS = ("-8b", "-7b", "-3b")


def is_auto_openrouter_model(model: str | None) -> bool:
    """Return True when the configured OpenRouter model requests auto-selection or is retired."""
    cleaned = (model or "").strip().lower()
    return cleaned in AUTO_MODEL_SENTINELS or cleaned in RETIRED_OPENROUTER_MODELS


def invalidate_openrouter_model_cache() -> None:
    """Clear the cached auto-selected OpenRouter model."""
    with _MODEL_CACHE_LOCK:
        _MODEL_CACHE["expires_at"] = 0.0
        _MODEL_CACHE["result"] = None


def _capability_score(model_id_lower: str) -> float:
    has_small = any(marker in model_id_lower for marker in _SMALL_OR_MOE_MARKERS)
    if any(marker in model_id_lower for marker in _LARGE_TIER_MARKERS) and not has_small:
        return 32.0
    if any(marker in model_id_lower for marker in _BALANCED_TIER_MARKERS) and not any(
        marker in model_id_lower for marker in ("a3b", "-lite", "-8b", "-7b", "-3b")
    ):
        return 24.0
    if any(marker in model_id_lower for marker in _TINY_TIER_MARKERS):
        return 12.0
    if any(marker in model_id_lower for marker in ("a3b", "-lite", "-micro", "27b", "35b")):
        return 16.0
    return 20.0


def score_openrouter_candidate(model_obj: dict[str, Any], newest_created: int) -> dict[str, Any] | None:
    """Filter and score an OpenRouter model entry for recency, capability, cost efficiency, and context."""
    if not isinstance(model_obj, dict):
        return None
    model_id = str(model_obj.get("id") or "").strip()
    if not model_id or ":" in model_id:
        return None
    model_id_lower = model_id.lower()
    if not any(model_id_lower.startswith(prefix) for prefix in _TRUSTED_PROVIDER_PREFIXES):
        return None
    if any(part in model_id_lower for part in _EXCLUDED_SLUG_PARTS):
        return None

    context_length = int(model_obj.get("context_length") or 0)
    if context_length < 128_000:
        return None

    pricing = model_obj.get("pricing") if isinstance(model_obj.get("pricing"), dict) else {}
    try:
        prompt_per_m = float(pricing.get("prompt") or 0.0) * 1_000_000.0
        completion_per_m = float(pricing.get("completion") or 0.0) * 1_000_000.0
    except (TypeError, ValueError):
        return None

    if not (0.0 < prompt_per_m <= 1.50 and 0.0 < completion_per_m <= 6.00):
        return None
    blended_per_m = prompt_per_m + 3.0 * completion_per_m
    if blended_per_m > 18.0:
        return None

    created = int(model_obj.get("created") or 0)
    age_days = max(0.0, (max(newest_created, created) - created) / 86400.0)
    recency = max(0.0, 45.0 * (1.0 - min(age_days, 365.0) / 365.0))
    capability = _capability_score(model_id_lower)

    if blended_per_m <= 2.50:
        efficiency = 25.0
    elif blended_per_m <= 6.00:
        efficiency = 18.0
    elif blended_per_m <= 12.00:
        efficiency = 11.0
    else:
        efficiency = 5.0

    context_bonus = 5.0 if context_length >= 1_000_000 else (3.0 if context_length >= 256_000 else 1.0)
    total_score = round(recency + capability + efficiency + context_bonus, 2)

    return {
        "id": model_id,
        "score": total_score,
        "created": created,
        "context_length": context_length,
        "prompt_per_m": prompt_per_m,
        "completion_per_m": completion_per_m,
        "blended_per_m": blended_per_m,
    }


def resolve_best_openrouter_model(
    configured_default: str | None = None,
    http_get: Callable[..., Any] | None = None,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Resolve either an explicitly pinned model or the best live cost-efficient OpenRouter model."""
    raw = (configured_default or "").strip()
    if not is_auto_openrouter_model(raw):
        return {
            "model": raw,
            "mode": "pinned",
            "source": "config",
            "reason": "Explicitly pinned OpenRouter model.",
        }

    use_cache = http_get is None and not force_refresh
    if use_cache:
        with _MODEL_CACHE_LOCK:
            cached = _MODEL_CACHE.get("result")
            if cached is not None and time.time() < float(_MODEL_CACHE.get("expires_at") or 0.0):
                return dict(cached)

    fallback_result = {
        "model": OPENROUTER_FALLBACK_MODEL,
        "mode": "auto_fallback",
        "source": "fallback",
        "reason": "OpenRouter catalog unavailable; using openrouter/auto router.",
    }

    try:
        OutboundGuard.validate_url(
            OPENROUTER_MODELS_URL,
            purpose="openrouter_catalog",
            data_scope="public",
            method="GET",
        )
        getter = http_get or requests.get
        resp = getter(
            OPENROUTER_MODELS_URL,
            headers={"User-Agent": "Cortex/1.0"},
            timeout=8,
        )
        if getattr(resp, "status_code", 500) != 200:
            if http_get is None:
                with _MODEL_CACHE_LOCK:
                    _MODEL_CACHE["result"] = dict(fallback_result)
                    _MODEL_CACHE["expires_at"] = time.time() + _TRANSIENT_FAILURE_TTL_SECONDS
            return fallback_result

        payload = resp.json() or {}
        models = payload.get("data") if isinstance(payload, dict) else []
        if not isinstance(models, list) or not models:
            if http_get is None:
                with _MODEL_CACHE_LOCK:
                    _MODEL_CACHE["result"] = dict(fallback_result)
                    _MODEL_CACHE["expires_at"] = time.time() + _TRANSIENT_FAILURE_TTL_SECONDS
            return fallback_result

        newest_created = max((int(m.get("created") or 0) for m in models if isinstance(m, dict)), default=0)
        scored = []
        for m in models:
            candidate = score_openrouter_candidate(m, newest_created)
            if candidate is not None:
                scored.append(candidate)

        if not scored:
            if http_get is None:
                with _MODEL_CACHE_LOCK:
                    _MODEL_CACHE["result"] = dict(fallback_result)
                    _MODEL_CACHE["expires_at"] = time.time() + _TRANSIENT_FAILURE_TTL_SECONDS
            return fallback_result

        scored.sort(key=lambda item: (item["score"], item["created"], item["context_length"]), reverse=True)
        top = scored[0]
        resolved = {
            "model": top["id"],
            "mode": "auto",
            "source": "openrouter_catalog",
            "score": top["score"],
            "context_length": top["context_length"],
            "prompt_per_m": round(top["prompt_per_m"], 4),
            "completion_per_m": round(top["completion_per_m"], 4),
            "created": top["created"],
            "reason": "Auto-selected latest cost-efficient frontier model from OpenRouter catalog.",
        }
        if http_get is None:
            with _MODEL_CACHE_LOCK:
                _MODEL_CACHE["result"] = dict(resolved)
                _MODEL_CACHE["expires_at"] = time.time() + _CATALOG_TTL_SECONDS
        return resolved
    except Exception:
        if http_get is None:
            with _MODEL_CACHE_LOCK:
                _MODEL_CACHE["result"] = dict(fallback_result)
                _MODEL_CACHE["expires_at"] = time.time() + _TRANSIENT_FAILURE_TTL_SECONDS
        return fallback_result


def route_model(
    data_scope: str,
    requested_tier: str = "default",
    explicit_premium_model: str | None = None,
    user_settings: dict[str, Any] | None = None,
    local_default: str = "gpt-oss:20b",
) -> dict[str, Any]:
    """
    Route AI requests deterministically:
    - Personal data -> ALWAYS local Ollama (never OpenRouter).
    - Public data -> cheap OpenRouter default; premium ONLY when explicitly chosen.
    """
    scope = classify_data_scope(data_scope)
    settings = user_settings or {}
    local_model = str(settings.get("ollama_model") or local_default or "gpt-oss:20b").strip()

    if scope != "public":
        return {
            "provider": "ollama_local",
            "model": local_model,
            "tier": "local",
            "cloud_blocked": True,
            "reason": "Personal data routes exclusively to local Ollama.",
        }

    tier = (requested_tier or "default").strip().lower()
    if tier == "local":
        return {
            "provider": "ollama_local",
            "model": local_model,
            "tier": "local",
            "cloud_blocked": False,
            "reason": "User chose local inference for public query.",
        }

    if tier == "premium" and explicit_premium_model and str(explicit_premium_model).strip():
        return {
            "provider": "openrouter_public",
            "model": str(explicit_premium_model).strip(),
            "tier": "premium",
            "cloud_blocked": False,
            "reason": "Explicitly selected premium model for public-only research.",
        }

    raw_setting = str(settings.get("openrouter_model") or "").strip()
    cheap_model = DEFAULT_CHEAP_OPENROUTER_MODEL if is_auto_openrouter_model(raw_setting) else raw_setting
    return {
        "provider": "openrouter_public",
        "model": cheap_model,
        "tier": "cheap_default",
        "cloud_blocked": False,
        "reason": "Default cost-controlled public model.",
    }


def fetch_openrouter_usage(
    api_key: str,
    budget_usd: float = 10.0,
    http_get: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Query OpenRouter key usage endpoint and compare against user's monthly budget."""
    budget = max(0.01, float(budget_usd or 10.0))
    key = (api_key or "").strip()
    now = utc_now_iso()
    if not key:
        return {
            "ok": True,
            "configured": False,
            "month_to_date_usd": 0.0,
            "limit_usd": None,
            "budget_usd": budget,
            "pct_used": 0.0,
            "over_budget": False,
            "warning": "",
            "note": "No OpenRouter API key set — running $0.00 local Ollama only.",
            "source": "local_config",
            "fetched_at": now,
        }

    OutboundGuard.validate_url(OPENROUTER_KEY_INFO_URL, purpose="openrouter_usage", data_scope="public", method="GET")
    getter = http_get or requests.get
    try:
        resp = getter(
            OPENROUTER_KEY_INFO_URL,
            headers={"Authorization": f"Bearer {key}"},
            timeout=10,
        )
        if getattr(resp, "status_code", 500) != 200:
            return format_error(
                "OPENROUTER_USAGE_ERROR",
                f"OpenRouter usage API returned HTTP {getattr(resp, 'status_code', 'error')}.",
                "Verify OPENROUTER_API_KEY in .env or continue using free local Ollama.",
            )
        raw = resp.json() or {}
        data = raw.get("data") if isinstance(raw.get("data"), dict) else raw
        mtd = float(data.get("usage_monthly") if data.get("usage_monthly") is not None else (data.get("usage") or 0.0))
        limit_val = data.get("limit")
        pct = round((mtd / budget) * 100.0, 1)
        over_budget = mtd >= budget
        warning = ""
        if over_budget:
            warning = f"Monthly OpenRouter spend (${mtd:.2f}) exceeded your ${budget:.2f} budget!"
        elif mtd >= (0.8 * budget):
            warning = f"Approaching monthly OpenRouter budget: ${mtd:.2f} of ${budget:.2f} ({pct}%)."
        return {
            "ok": True,
            "configured": True,
            "month_to_date_usd": round(mtd, 4),
            "limit_usd": float(limit_val) if limit_val is not None else None,
            "budget_usd": round(budget, 2),
            "pct_used": pct,
            "over_budget": over_budget,
            "warning": warning,
            "source": OPENROUTER_KEY_INFO_URL,
            "fetched_at": now,
        }
    except requests.RequestException as exc:
        return format_error(
            "OPENROUTER_UNREACHABLE",
            f"Could not reach OpenRouter usage API: {exc}",
            "Check internet connection or ignore if using local Ollama only.",
        )
