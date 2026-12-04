"""Cost controls, public-only OpenRouter routing, and monthly spend tracking."""

from __future__ import annotations

from typing import Any, Callable

import requests

from private_assistant.db import utc_now_iso
from private_assistant.guardrails import OutboundGuard, format_error
from private_assistant.ollama_client import classify_data_scope


DEFAULT_CHEAP_OPENROUTER_MODEL = "google/gemini-2.0-flash-lite-001"
OPENROUTER_KEY_INFO_URL = "https://openrouter.ai/api/v1/auth/key"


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

    cheap_model = str(settings.get("openrouter_model") or DEFAULT_CHEAP_OPENROUTER_MODEL).strip() or DEFAULT_CHEAP_OPENROUTER_MODEL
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
