"""Code-enforced guardrails: outbound domain allowlist, rate limiting, actionable errors, state summaries."""

from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from typing import Any
from urllib.parse import urlparse


OLLAMA_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
GMAIL_HOSTS = frozenset({"gmail.googleapis.com", "oauth2.googleapis.com", "accounts.google.com"})
DISCORD_HOSTS = frozenset({"discord.com", "discordapp.com"})
FIREBASE_AUTH_HOSTS = frozenset({
    "www.googleapis.com",
    "securetoken.google.com",
    "identitytoolkit.googleapis.com",
})
PUBLIC_AI_AND_MARKET_HOSTS = frozenset({
    "openrouter.ai",
    "query1.finance.yahoo.com",
    "stooq.com",
    "feeds.reuters.com",
    "feeds.finance.yahoo.com",
    "www.sec.gov",
    "sec.gov",
    "data.sec.gov",
    "api.stlouisfed.org",
})


CLOUD_LLM_HOSTS = frozenset({
    "openrouter.ai",
    "api.openai.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
})


def is_cloud_calls_enabled(override: bool | None = None) -> bool:
    """Return True only when the global CLOUD_CALLS_ENABLED kill switch allows cloud LLM calls."""
    if override is not None:
        return bool(override)
    return os.environ.get("CLOUD_CALLS_ENABLED", "false").strip().lower() in ("1", "true", "yes", "on")


class GuardrailBlockedError(PermissionError):
    """Raised when an outbound request or rate limit violates code guardrails."""

    def __init__(self, error: str, next_step: str, code: str = "GUARDRAIL_BLOCKED"):
        super().__init__(error)
        self.code = code
        self.error = error
        self.next_step = next_step

    def to_dict(self) -> dict[str, Any]:
        return format_error(self.code, self.error, self.next_step)


def format_error(code: str, reason: str, next_step: str) -> dict[str, Any]:
    """Always return a plain-English reason and next step, never a bare error."""
    return {
        "ok": False,
        "code": code,
        "error": reason,
        "next_step": next_step,
    }


def format_sync_summary(synced_count: int, last_sync_display: str, alerts_sent: int) -> str:
    """Return stateful plain-English summary so the assistant needs no follow-up call."""
    noun = "email" if synced_count == 1 else "emails"
    alert_noun = "alert" if alerts_sent == 1 else "alerts"
    return f"synced {synced_count} new {noun}, last sync {last_sync_display}, {alerts_sent} {alert_noun} sent"


class OutboundGuard:
    """Strict allowlist validator for every outbound HTTP request."""

    @staticmethod
    def validate_url(
        url: str,
        purpose: str = "ollama",
        data_scope: str = "personal",
        method: str = "GET",
        cloud_calls_enabled: bool | None = None,
    ) -> str:
        parsed = urlparse((url or "").strip())
        host = (parsed.hostname or "").lower()
        scheme = (parsed.scheme or "").lower()
        path = parsed.path or "/"
        m = (method or "GET").upper()

        if scheme not in ("http", "https") or not host:
            raise GuardrailBlockedError(
                f"Blocked malformed outbound URL `{url}`.",
                "Provide a valid HTTP/HTTPS URL on an allowlisted domain.",
                code="INVALID_URL",
            )

        if host in OLLAMA_HOSTS:
            return url

        if scheme != "https":
            raise GuardrailBlockedError(
                f"Blocked insecure non-HTTPS request to `{host}`.",
                "Only localhost Ollama may use HTTP; all allowlisted external services must use HTTPS.",
                code="HTTPS_REQUIRED",
            )

        if host in GMAIL_HOSTS:
            if host == "gmail.googleapis.com" and m != "GET":
                raise GuardrailBlockedError(
                    f"Blocked {m} request to Gmail API (`{url}`).",
                    "Gmail integration is strictly read-only (`gmail.readonly`); only GET requests are permitted.",
                    code="GMAIL_WRITE_BLOCKED",
                )
            return url

        if host in DISCORD_HOSTS:
            if not path.startswith("/api/webhooks/"):
                raise GuardrailBlockedError(
                    f"Blocked Discord URL outside /api/webhooks/ (`{path}`).",
                    "Set DISCORD_WEBHOOK_URL to a valid Discord webhook URL under https://discord.com/api/webhooks/...",
                    code="DISCORD_PATH_BLOCKED",
                )
            return url

        if host in FIREBASE_AUTH_HOSTS:
            return url

        if host in CLOUD_LLM_HOSTS:
            if not is_cloud_calls_enabled(cloud_calls_enabled):
                raise GuardrailBlockedError(
                    f"Blocked cloud LLM call to `{host}`: CLOUD_CALLS_ENABLED is false.",
                    "Set CLOUD_CALLS_ENABLED=true in .env to allow public cloud LLM calls, or use free Local Ollama.",
                    code="CLOUD_CALLS_DISABLED",
                )
            if (data_scope or "personal").strip().lower() != "public":
                raise GuardrailBlockedError(
                    f"Blocked sending personal data to external domain `{host}`.",
                    "Keep personal email, notes, threads, vault, and holdings on local Ollama only.",
                    code="PERSONAL_DATA_CLOUD_BLOCKED",
                )
            return url

        if host in PUBLIC_AI_AND_MARKET_HOSTS:
            if (data_scope or "personal").strip().lower() != "public":
                raise GuardrailBlockedError(
                    f"Blocked sending personal data to external domain `{host}`.",
                    "Keep personal email, notes, threads, vault, and holdings on local Ollama only.",
                    code="PERSONAL_DATA_CLOUD_BLOCKED",
                )
            return url

        raise GuardrailBlockedError(
            f"Outbound domain `{host}` is not on the Cortex allowlist (purpose: {purpose}).",
            "Only localhost Ollama, Gmail API, Discord webhooks, Firebase Auth, and public-only OpenRouter/market sources are allowed.",
            code="DOMAIN_NOT_ALLOWLISTED",
        )


class PerUserRateLimiter:
    """Thread-safe sliding-window per-user rate limiter."""

    def __init__(self, max_requests: int = 30, window_seconds: float = 60.0):
        self.max_requests = max(1, int(max_requests))
        self.window_seconds = max(1.0, float(window_seconds))
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, user_id: str, bucket: str = "default", now: float | None = None) -> tuple[bool, dict[str, Any]]:
        ts = time.monotonic() if now is None else float(now)
        key = (user_id or "anonymous", bucket)
        cutoff = ts - self.window_seconds
        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                retry_after = max(1, int(round((dq[0] + self.window_seconds) - ts)))
                return False, {
                    **format_error(
                        "RATE_LIMITED",
                        f"Too many requests for `{bucket}` ({self.max_requests} per {int(self.window_seconds)}s limit reached).",
                        f"Wait {retry_after} seconds and try again.",
                    ),
                    "retry_after_seconds": retry_after,
                }
            dq.append(ts)
            remaining = self.max_requests - len(dq)
            return True, {"ok": True, "remaining": remaining}
