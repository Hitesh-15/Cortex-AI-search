"""Standalone outbound domain allowlist guard and sliding-window per-agent rate limiter."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from typing import Any, Iterable
from urllib.parse import urlparse


LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})
DEFAULT_PUBLIC_HOSTS: frozenset[str] = frozenset({
    "openrouter.ai",
    "api.stlouisfed.org",
    "data.sec.gov",
    "www.sec.gov",
    "sec.gov",
    "stooq.com",
    "query1.finance.yahoo.com",
    "feeds.reuters.com",
    "feeds.finance.yahoo.com",
})


class OutboundBlockedError(PermissionError):
    """Raised when an outbound request violates Aegis domain or data-scope policy."""

    def __init__(self, reason: str, next_step: str, code: str = "OUTBOUND_BLOCKED"):
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.next_step = next_step


class OutboundPolicyGuard:
    """Fail-closed URL allowlist and HTTPS + private-scope boundary enforcer."""

    def __init__(
        self,
        allowed_public_hosts: Iterable[str] | None = None,
        local_hosts: Iterable[str] | None = None,
    ):
        self.allowed_public_hosts = frozenset(
            h.strip().lower().rstrip(".")
            for h in (allowed_public_hosts if allowed_public_hosts is not None else DEFAULT_PUBLIC_HOSTS)
            if str(h).strip()
        )
        self.local_hosts = frozenset(
            h.strip().lower().rstrip(".")
            for h in (local_hosts if local_hosts is not None else LOCAL_HOSTS)
            if str(h).strip()
        )

    def validate_url(
        self,
        url: str,
        *,
        data_scope: str = "private",
        method: str = "GET",
        allowed_hosts: Iterable[str] | None = None,
    ) -> str:
        """Validate scheme, host allowlist, and private-data egress prohibition."""
        raw = (url or "").strip()
        parsed = urlparse(raw)
        scheme = (parsed.scheme or "").lower()
        host = (parsed.hostname or "").lower().rstrip(".")
        _ = (method or "GET").strip().upper()

        if scheme not in ("http", "https") or not host:
            raise OutboundBlockedError(
                f"Blocked malformed outbound URL `{raw}`.",
                "Provide a valid HTTP/HTTPS URL on an allowlisted host.",
                code="INVALID_URL",
            )

        if host in self.local_hosts:
            return raw

        if scheme != "https":
            raise OutboundBlockedError(
                f"Blocked non-HTTPS request to external host `{host}`.",
                "External requests must use HTTPS; only local loopback hosts may use HTTP.",
                code="HTTPS_REQUIRED",
            )

        effective_hosts = self.allowed_public_hosts
        if allowed_hosts is not None:
            policy_hosts = {str(h).strip().lower().rstrip(".") for h in allowed_hosts if str(h).strip()}
            if policy_hosts:
                effective_hosts = self.allowed_public_hosts & policy_hosts

        if host not in effective_hosts:
            raise OutboundBlockedError(
                f"Outbound domain `{host}` is not on the Aegis allowlist.",
                "Enroll the host in Aegis public allowlist or route through a local tool.",
                code="DOMAIN_NOT_ALLOWLISTED",
            )

        if (data_scope or "private").strip().lower() != "public":
            raise OutboundBlockedError(
                f"Blocked sending private payload to external domain `{host}`.",
                "Keep private/regulated payloads strictly on local models and loopback hosts.",
                code="PRIVATE_DATA_CLOUD_BLOCKED",
            )

        return raw


class SlidingWindowRateLimiter:
    """Thread-safe per-(agent_id, bucket) sliding-window rate limiter."""

    def __init__(self) -> None:
        self._buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(
        self,
        agent_id: str,
        max_requests: int,
        window_seconds: float,
        *,
        bucket: str = "default",
        now: float | None = None,
    ) -> tuple[bool, dict[str, Any]]:
        limit = max(1, int(max_requests))
        window = max(1.0, float(window_seconds))
        ts = time.monotonic() if now is None else float(now)
        key = ((agent_id or "anonymous").strip(), (bucket or "default").strip())
        cutoff = ts - window

        with self._lock:
            dq = self._buckets[key]
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= limit:
                retry_after = max(1, int(round((dq[0] + window) - ts)))
                return False, {
                    "ok": False,
                    "code": "RATE_LIMIT_EXCEEDED",
                    "reason": f"Agent `{key[0]}` exceeded rate limit ({limit} calls per {int(window)}s).",
                    "retry_after_seconds": retry_after,
                }
            dq.append(ts)
            return True, {"ok": True, "remaining": limit - len(dq), "limit": limit, "window_seconds": window}
