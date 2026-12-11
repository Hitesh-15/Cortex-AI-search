"""Cost controls, public-only OpenRouter routing, and monthly spend tracking."""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Sequence
from urllib.parse import urlparse

import requests

from private_assistant.db import _DB_LOCK, utc_now_iso
from private_assistant.guardrails import OutboundGuard, format_error, is_cloud_calls_enabled
from private_assistant.ollama_client import classify_data_scope


DEFAULT_CHEAP_OPENROUTER_MODEL = "auto"
OPENROUTER_KEY_INFO_URL = "https://openrouter.ai/api/v1/auth/key"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_FALLBACK_MODEL = "openrouter/auto"

DEFAULT_MAX_OPENROUTER_REQUESTS_PER_MIN = 10
DEFAULT_MAX_OPENROUTER_REQUESTS_PER_DAY = 150
DEFAULT_MAX_OPENROUTER_OUTPUT_TOKENS = 1400
DEFAULT_MAX_OPENROUTER_INPUT_CHARS = 24000
OPENROUTER_WEB_SEARCH_COST_PER_RESULT_USD = 0.004
WORST_CASE_PROMPT_PER_M = 15.00
WORST_CASE_COMPLETION_PER_M = 75.00

DEFAULT_OPENROUTER_MODEL_PRICING: dict[str, tuple[float, float]] = {
    "openrouter/auto": (WORST_CASE_PROMPT_PER_M, WORST_CASE_COMPLETION_PER_M),
    "google/gemini-2.5-flash-lite": (0.10, 0.40),
    "openai/gpt-4o-mini": (0.15, 0.60),
}
DEFAULT_OPENROUTER_MODEL_ALLOWLIST: tuple[str, ...] = tuple(DEFAULT_OPENROUTER_MODEL_PRICING.keys())

_REMOTE_USAGE_CHECK_TTL_SECONDS = 300

logger = logging.getLogger(__name__)
_SPEND_GUARD_LOCK = threading.Lock()
_USAGE_CACHE_LOCK = threading.Lock()
_USAGE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}

AUTO_MODEL_SENTINELS = frozenset({"", "auto", "openrouter/auto"})
RETIRED_OPENROUTER_MODELS = frozenset({"google/gemini-2.0-flash-lite-001", "google/gemini-2.5-flash"})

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


def validate_openrouter_model_allowlist(
    requested_model: str | None,
    allowed_models: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Validate that a requested OpenRouter model is in the configured allowlist."""
    raw = (requested_model or "").strip()
    if not raw or is_auto_openrouter_model(raw):
        normalized = OPENROUTER_FALLBACK_MODEL
    else:
        normalized = raw
    effective_allowlist = [
        (OPENROUTER_FALLBACK_MODEL if str(m).strip().lower() == "auto" else str(m).strip())
        for m in (allowed_models if allowed_models else DEFAULT_OPENROUTER_MODEL_ALLOWLIST)
        if str(m).strip()
    ]
    if not effective_allowlist:
        effective_allowlist = list(DEFAULT_OPENROUTER_MODEL_ALLOWLIST)
    allowed_lower = {m.lower(): m for m in effective_allowlist}
    if normalized.lower() not in allowed_lower:
        return {
            "allowed": False,
            "code": "OPENROUTER_MODEL_NOT_ALLOWED",
            "model": normalized,
            "allowed_models": effective_allowlist,
            "error": (
                f"Model `{normalized}` is not on the OpenRouter allowlist "
                f"({', '.join(effective_allowlist)})."
            ),
            "next_step": "Use `openrouter/auto` or an explicitly allowlisted cheap model in config.",
        }
    return {
        "allowed": True,
        "model": allowed_lower[normalized.lower()],
        "allowed_models": effective_allowlist,
    }


def get_openrouter_model_rates(
    model: str | None = None,
    catalog_meta: dict[str, Any] | None = None,
) -> tuple[float, float]:
    """Return `(prompt_per_m, completion_per_m)` from allowlist pricing, catalog metadata, or worst-case rates."""
    clean = (model or "").strip().lower()
    if clean in DEFAULT_OPENROUTER_MODEL_PRICING:
        return DEFAULT_OPENROUTER_MODEL_PRICING[clean]
    if isinstance(catalog_meta, dict):
        try:
            p = float(catalog_meta.get("prompt_per_m") or 0.0)
            c = float(catalog_meta.get("completion_per_m") or 0.0)
            if p > 0.0 and c > 0.0:
                return (p, c)
        except (TypeError, ValueError):
            pass
    return (WORST_CASE_PROMPT_PER_M, WORST_CASE_COMPLETION_PER_M)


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
    allowed_models: Sequence[str] | None = None,
    cloud_calls_enabled: bool | None = None,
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

    allow_filter: set[str] | None = None
    if allowed_models is not None:
        allow_filter = {
            str(m).strip().lower()
            for m in allowed_models
            if str(m).strip() and str(m).strip().lower() not in AUTO_MODEL_SENTINELS
        }

    use_cache = http_get is None and not force_refresh and allow_filter is None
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
            cloud_calls_enabled=cloud_calls_enabled,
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
                if allow_filter is not None and candidate["id"].lower() not in allow_filter:
                    continue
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
    cloud_calls_enabled: bool | None = None,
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

    OutboundGuard.validate_url(
        OPENROUTER_KEY_INFO_URL,
        purpose="openrouter_usage",
        data_scope="public",
        method="GET",
        cloud_calls_enabled=cloud_calls_enabled,
    )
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
    except Exception as exc:
        return format_error(
            "OPENROUTER_UNREACHABLE",
            f"Could not reach or parse OpenRouter usage API: {exc}",
            "Check internet connection or ignore if using local Ollama only.",
        )


def invalidate_openrouter_usage_cache() -> None:
    """Clear the cached remote OpenRouter /auth/key usage check."""
    with _USAGE_CACHE_LOCK:
        _USAGE_CACHE.clear()


def estimate_openrouter_call_cost_usd(
    prompt_tokens: int,
    completion_tokens: int,
    prompt_per_m: float | None = None,
    completion_per_m: float | None = None,
    web_search_results: int = 0,
    model: str | None = None,
    catalog_meta: dict[str, Any] | None = None,
) -> float:
    """Estimate USD cost for an OpenRouter call using model allowlist rates or worst-case pricing."""
    in_tok = max(0, int(prompt_tokens or 0))
    out_tok = max(0, int(completion_tokens or 0))
    fallback_in, fallback_out = get_openrouter_model_rates(model, catalog_meta)
    in_rate = float(prompt_per_m) if (prompt_per_m or 0.0) > 0 else fallback_in
    out_rate = float(completion_per_m) if (completion_per_m or 0.0) > 0 else fallback_out
    search_cost = max(0, int(web_search_results or 0)) * OPENROUTER_WEB_SEARCH_COST_PER_RESULT_USD
    raw_cost = (in_tok / 1_000_000.0) * in_rate + (out_tok / 1_000_000.0) * out_rate + search_cost
    return round(max(0.0005, raw_cost), 6)


def extract_openrouter_citations(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Extract clean unique http(s) url_citation annotations from an OpenRouter response payload."""
    if not isinstance(payload, dict):
        return []
    choices = payload.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return []
    msg = choices[0].get("message") or {}
    annotations = msg.get("annotations") or []
    if not isinstance(annotations, list):
        return []

    citations: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for ann in annotations:
        if not isinstance(ann, dict) or ann.get("type") != "url_citation":
            continue
        uc = ann.get("url_citation") if isinstance(ann.get("url_citation"), dict) else ann
        url = str(uc.get("url") or "").strip()
        if not url:
            continue
        try:
            parsed = urlparse(url)
        except Exception:
            continue
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        dedup_key = url.split("#", 1)[0].rstrip("/").lower()
        if dedup_key in seen_urls:
            continue
        seen_urls.add(dedup_key)

        domain = parsed.netloc.lower()
        if domain.startswith("www."):
            domain = domain[4:]
        title = str(uc.get("title") or domain).strip() or domain
        snippet = " ".join(str(uc.get("content") or "").split())[:300]
        citations.append(
            {
                "title": title,
                "url": url,
                "domain": domain,
                "snippet": snippet or f"Verified live web source from {domain}.",
            }
        )
        if len(citations) >= 6:
            break
    return citations


def record_openrouter_spend(
    conn: Any,
    user_id: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    estimated_usd: float,
    created_at: str | None = None,
) -> None:
    """Persist an OpenRouter call record immediately into SQLite for zero-lag spend tracking."""
    ts = (created_at or "").strip() or utc_now_iso()
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO openrouter_spend_log (user_id, model, prompt_tokens, completion_tokens, estimated_usd, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                str(user_id or "unknown"),
                str(model or "unknown"),
                max(0, int(prompt_tokens or 0)),
                max(0, int(completion_tokens or 0)),
                max(0.0, float(estimated_usd or 0.0)),
                ts,
            ),
        )
        conn.commit()


def get_local_openrouter_spend_summary(conn: Any) -> dict[str, Any]:
    """Compute zero-lag per-minute, daily, and month-to-date OpenRouter spend from local SQLite."""
    now_dt = datetime.now(timezone.utc)
    minute_cutoff = (now_dt - timedelta(seconds=60)).isoformat(timespec="seconds").replace("+00:00", "Z")
    day_cutoff = now_dt.strftime("%Y-%m-%dT00:00:00Z")
    month_cutoff = now_dt.strftime("%Y-%m-01T00:00:00Z")

    with _DB_LOCK:
        calls_last_min = conn.execute(
            "SELECT COUNT(*) FROM openrouter_spend_log WHERE created_at >= ?",
            (minute_cutoff,),
        ).fetchone()[0]
        calls_today = conn.execute(
            "SELECT COUNT(*) FROM openrouter_spend_log WHERE created_at >= ?",
            (day_cutoff,),
        ).fetchone()[0]
        mtd_sum = conn.execute(
            "SELECT COALESCE(SUM(estimated_usd), 0.0) FROM openrouter_spend_log WHERE created_at >= ?",
            (month_cutoff,),
        ).fetchone()[0]

    return {
        "calls_last_minute": int(calls_last_min or 0),
        "calls_today": int(calls_today or 0),
        "local_mtd_usd": round(float(mtd_sum or 0.0), 6),
    }


def check_openrouter_hard_limits(
    conn: Any,
    api_key: str,
    budget_usd: float = 10.0,
    max_per_min: int = DEFAULT_MAX_OPENROUTER_REQUESTS_PER_MIN,
    max_per_day: int = DEFAULT_MAX_OPENROUTER_REQUESTS_PER_DAY,
    http_get: Callable[..., Any] | None = None,
    cloud_calls_enabled: bool | None = None,
) -> dict[str, Any]:
    """
    Zero-lag hard circuit breaker for OpenRouter requests:
    blocks immediately on global CLOUD_CALLS_ENABLED kill switch, per-minute velocity,
    daily call count, local SQLite MTD spend, or remote OpenRouter /auth/key spend.
    """
    budget = max(0.0001, float(budget_usd or 10.0))
    rpm_cap = max(1, int(max_per_min or DEFAULT_MAX_OPENROUTER_REQUESTS_PER_MIN))
    daily_cap = max(1, int(max_per_day or DEFAULT_MAX_OPENROUTER_REQUESTS_PER_DAY))
    summary = get_local_openrouter_spend_summary(conn)

    if not is_cloud_calls_enabled(cloud_calls_enabled):
        return {
            "allowed": False,
            "status": 403,
            "code": "CLOUD_CALLS_DISABLED",
            "error": "Cloud LLM calls are disabled by global kill switch CLOUD_CALLS_ENABLED=false.",
            "next_step": "Set CLOUD_CALLS_ENABLED=true in .env to enable public cloud AI, or use free Local Ollama.",
            **summary,
            "budget_usd": round(budget, 4),
        }

    if summary["calls_last_minute"] >= rpm_cap:
        return {
            "allowed": False,
            "status": 429,
            "code": "OPENROUTER_RATE_LIMIT_MINUTE",
            "error": f"OpenRouter per-minute rate limit ({rpm_cap} req/min) reached.",
            "next_step": "Wait 60 seconds before issuing another cloud search or use Local Ollama.",
            **summary,
            "budget_usd": round(budget, 4),
        }

    if summary["calls_today"] >= daily_cap:
        return {
            "allowed": False,
            "status": 429,
            "code": "OPENROUTER_DAILY_CAP_REACHED",
            "error": f"OpenRouter daily request cap ({daily_cap} req/day) reached.",
            "next_step": "Adjust OPENROUTER_MAX_DAILY_REQUESTS in .env or switch to Local Ollama.",
            **summary,
            "budget_usd": round(budget, 4),
        }

    if summary["local_mtd_usd"] >= budget:
        return {
            "allowed": False,
            "status": 429,
            "code": "OPENROUTER_BUDGET_EXCEEDED",
            "error": (
                f"Local OpenRouter spend guard halted requests: ${summary['local_mtd_usd']:.4f} "
                f">= ${budget:.2f} monthly hard cap."
            ),
            "next_step": "Raise OPENROUTER_MONTHLY_BUDGET_USD in .env or use free Local Ollama.",
            **summary,
            "budget_usd": round(budget, 4),
        }

    key = (api_key or "").strip()
    if key:
        usage: dict[str, Any] | None = None
        if http_get is None:
            key_hash = hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]
            now_epoch = time.time()
            with _USAGE_CACHE_LOCK:
                cached_entry = _USAGE_CACHE.get(key_hash)
                if cached_entry and now_epoch < cached_entry[0]:
                    usage = dict(cached_entry[1])
            if usage is None:
                usage = fetch_openrouter_usage(key, budget_usd=budget, cloud_calls_enabled=cloud_calls_enabled)
                if usage.get("ok"):
                    with _USAGE_CACHE_LOCK:
                        _USAGE_CACHE[key_hash] = (now_epoch + _REMOTE_USAGE_CHECK_TTL_SECONDS, dict(usage))
        else:
            usage = fetch_openrouter_usage(key, budget_usd=budget, http_get=http_get, cloud_calls_enabled=cloud_calls_enabled)

        if not usage or not usage.get("ok"):
            reason = str((usage or {}).get("error") or "OpenRouter usage verification failed.")
            code = str((usage or {}).get("code") or "OPENROUTER_USAGE_CHECK_FAILED")
            logger.warning("OpenRouter spend check failed closed (%s): %s", code, reason)
            return {
                "allowed": False,
                "status": 503,
                "code": code,
                "error": f"Blocked OpenRouter call (fail-closed usage verification): {reason}",
                "next_step": str((usage or {}).get("next_step") or "Verify OpenRouter usage endpoint connectivity or use Local Ollama."),
                **summary,
                "budget_usd": round(budget, 4),
            }

        remote_mtd = float(usage.get("month_to_date_usd") or 0.0)
        if usage.get("over_budget") or remote_mtd >= budget:
            return {
                "allowed": False,
                "status": 429,
                "code": "OPENROUTER_BUDGET_EXCEEDED",
                "error": (
                    f"OpenRouter monthly spend (${remote_mtd:.2f}) exceeded your "
                    f"${budget:.2f} hard cap."
                ),
                "next_step": "Raise OPENROUTER_MONTHLY_BUDGET_USD or wait for the next billing cycle.",
                **summary,
                "remote_mtd_usd": remote_mtd,
                "budget_usd": round(budget, 4),
            }

    return {
        "allowed": True,
        **summary,
        "budget_usd": round(budget, 4),
        "max_per_min": rpm_cap,
        "max_per_day": daily_cap,
    }


def reserve_openrouter_spend(
    conn: Any,
    user_id: str,
    api_key: str,
    model: str,
    estimated_usd: float,
    budget_usd: float = 10.0,
    max_per_min: int = DEFAULT_MAX_OPENROUTER_REQUESTS_PER_MIN,
    max_per_day: int = DEFAULT_MAX_OPENROUTER_REQUESTS_PER_DAY,
    http_get: Callable[..., Any] | None = None,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    cloud_calls_enabled: bool | None = None,
) -> dict[str, Any]:
    """Atomically verify hard limits (including projected spend) and insert a spend reservation row."""
    reserve_usd = max(0.0, round(float(estimated_usd or 0.0), 6))
    with _SPEND_GUARD_LOCK:
        guard = check_openrouter_hard_limits(
            conn,
            api_key,
            budget_usd=budget_usd,
            max_per_min=max_per_min,
            max_per_day=max_per_day,
            http_get=http_get,
            cloud_calls_enabled=cloud_calls_enabled,
        )
        if not guard.get("allowed"):
            return guard

        budget = float(guard.get("budget_usd") or max(0.0001, float(budget_usd or 10.0)))
        local_mtd = float(guard.get("local_mtd_usd") or 0.0)
        if (local_mtd + reserve_usd) > budget:
            return {
                "allowed": False,
                "status": 429,
                "code": "OPENROUTER_BUDGET_EXCEEDED",
                "error": (
                    f"Reserved call cost (${reserve_usd:.4f}) plus local MTD spend "
                    f"(${local_mtd:.4f}) exceeds ${budget:.2f} monthly cap."
                ),
                "next_step": "Wait for the next billing cycle or use free Local Ollama.",
                "local_mtd_usd": local_mtd,
                "calls_today": int(guard.get("calls_today") or 0),
                "calls_last_minute": int(guard.get("calls_last_minute") or 0),
                "budget_usd": round(budget, 4),
            }

        remote_mtd = guard.get("remote_mtd_usd")
        if remote_mtd is not None and (float(remote_mtd) + reserve_usd) > budget:
            return {
                "allowed": False,
                "status": 429,
                "code": "OPENROUTER_BUDGET_EXCEEDED",
                "error": (
                    f"Reserved call cost (${reserve_usd:.4f}) plus OpenRouter MTD spend "
                    f"(${float(remote_mtd):.4f}) exceeds ${budget:.2f} monthly cap."
                ),
                "next_step": "Wait for the next billing cycle or use free Local Ollama.",
                "local_mtd_usd": local_mtd,
                "remote_mtd_usd": float(remote_mtd),
                "calls_today": int(guard.get("calls_today") or 0),
                "calls_last_minute": int(guard.get("calls_last_minute") or 0),
                "budget_usd": round(budget, 4),
            }

        ts = utc_now_iso()
        with _DB_LOCK:
            cur = conn.execute(
                """
                INSERT INTO openrouter_spend_log (user_id, model, prompt_tokens, completion_tokens, estimated_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(user_id or "unknown"),
                    str(model or "unknown"),
                    max(0, int(prompt_tokens or 0)),
                    max(0, int(completion_tokens or 0)),
                    reserve_usd,
                    ts,
                ),
            )
            conn.commit()
            reservation_id = int(cur.lastrowid or 0)

        return {
            **guard,
            "allowed": True,
            "reservation_id": reservation_id,
            "reserved_usd": reserve_usd,
        }


def settle_openrouter_spend(
    conn: Any,
    reservation_id: int | None,
    prompt_tokens: int,
    completion_tokens: int,
    actual_usd: float,
    model: str | None = None,
) -> None:
    """Update an existing reservation row in `openrouter_spend_log` with settled token/dollar actuals."""
    if not reservation_id or int(reservation_id) <= 0:
        return
    settled_usd = max(0.0, round(float(actual_usd or 0.0), 6))
    with _SPEND_GUARD_LOCK:
        with _DB_LOCK:
            if model:
                conn.execute(
                    """
                    UPDATE openrouter_spend_log
                    SET model = ?, prompt_tokens = ?, completion_tokens = ?, estimated_usd = ?
                    WHERE id = ?
                    """,
                    (
                        str(model),
                        max(0, int(prompt_tokens or 0)),
                        max(0, int(completion_tokens or 0)),
                        settled_usd,
                        int(reservation_id),
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE openrouter_spend_log
                    SET prompt_tokens = ?, completion_tokens = ?, estimated_usd = ?
                    WHERE id = ?
                    """,
                    (
                        max(0, int(prompt_tokens or 0)),
                        max(0, int(completion_tokens or 0)),
                        settled_usd,
                        int(reservation_id),
                    ),
                )
            conn.commit()
