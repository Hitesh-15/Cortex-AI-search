"""Spend-safe HTTP client with OutboundGuard validation, bounded backoff retries, and per-run/per-day caps."""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Callable

import requests

from private_assistant.db import _DB_LOCK, utc_now_iso
from private_assistant.guardrails import OutboundGuard


class MarketsCallCapExceeded(RuntimeError):
    """Raised when per-run or per-day market HTTP call limits are reached."""

    def __init__(self, message: str, scope: str = "run"):
        super().__init__(message)
        self.scope = scope


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class MarketsHttpClient:
    """Bounded, audited public market HTTP GET client."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        max_calls_per_run: int = 40,
        max_calls_per_day: int = 300,
        max_retries: int = 2,
        base_backoff_sec: float = 0.5,
        timeout_sec: float = 10.0,
        http_get: Callable[..., Any] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ):
        self.conn = conn
        self.max_calls_per_run = max(1, int(max_calls_per_run))
        self.max_calls_per_day = max(1, int(max_calls_per_day))
        self.max_retries = max(0, int(max_retries))
        self.base_backoff_sec = max(0.0, float(base_backoff_sec))
        self.timeout_sec = max(1.0, float(timeout_sec))
        self._http_get = http_get or requests.get
        self._sleep = sleep_fn or time.sleep
        self.calls_this_run = 0

    def get_daily_call_count(self, day_utc: str | None = None) -> int:
        target_day = day_utc or _today_utc()
        row = self.conn.execute(
            "SELECT COUNT(*) FROM markets_http_calls WHERE day_utc = ?",
            (target_day,),
        ).fetchone()
        return int(row[0]) if row else 0

    def _record_call(self, provider: str, url: str, status_code: int) -> None:
        safe_url = url.split("api_key=")[0].rstrip("?&")
        now = utc_now_iso()
        day = now[:10]
        with _DB_LOCK:
            self.conn.execute(
                "INSERT INTO markets_http_calls(day_utc, provider, url, status_code, created_at) VALUES (?, ?, ?, ?, ?)",
                (day, provider, safe_url[:240], int(status_code), now),
            )
            self.conn.commit()

    def get(
        self,
        url: str,
        provider: str,
        purpose: str = "markets_public_fetch",
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> Any:
        validated = OutboundGuard.validate_url(url, purpose=purpose, data_scope="public", method="GET")

        if self.calls_this_run >= self.max_calls_per_run:
            raise MarketsCallCapExceeded(
                f"Per-run HTTP call cap reached ({self.calls_this_run}/{self.max_calls_per_run}).",
                scope="run",
            )
        daily_count = self.get_daily_call_count()
        if daily_count >= self.max_calls_per_day:
            raise MarketsCallCapExceeded(
                f"Per-day HTTP call cap reached ({daily_count}/{self.max_calls_per_day}).",
                scope="day",
            )

        last_exc: Exception | None = None
        last_resp: Any = None
        for attempt in range(self.max_retries + 1):
            if self.calls_this_run >= self.max_calls_per_run:
                raise MarketsCallCapExceeded(
                    f"Per-run HTTP call cap reached ({self.calls_this_run}/{self.max_calls_per_run}).",
                    scope="run",
                )
            self.calls_this_run += 1
            try:
                resp = self._http_get(
                    validated,
                    headers=headers or {"User-Agent": "CortexMarkets/1.0"},
                    params=params,
                    timeout=self.timeout_sec,
                )
                code = int(getattr(resp, "status_code", 0) or 0)
                self._record_call(provider, validated, code)
                last_resp = resp
                if code == 200:
                    return resp
                if code not in (429, 500, 502, 503, 504):
                    return resp
            except requests.RequestException as exc:
                self._record_call(provider, validated, 0)
                last_exc = exc

            if attempt < self.max_retries:
                self._sleep(self.base_backoff_sec * (2**attempt))

        if last_resp is not None:
            return last_resp
        raise RuntimeError(f"HTTP fetch failed after {self.max_retries + 1} attempts for {provider}: {last_exc}")
