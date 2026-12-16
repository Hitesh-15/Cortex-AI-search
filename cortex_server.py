"""Cortex Private Personal Assistant local HTTP server."""

from __future__ import annotations

import hmac
import html as html_lib
import json
import mimetypes
import re
import socketserver
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlparse

import requests

from private_assistant.action_log import answer_log_question, get_user_logs, log_action
from private_assistant.advisor import (
    AdvisorScheduler,
    delete_holding,
    fetch_public_news_cards,
    generate_research_ideas,
    list_advisor_suggestions,
    list_holdings,
    list_news_cards,
    upsert_holding,
)
from private_assistant.auth import (
    DEFAULT_SESSION_MAX_AGE_SECONDS,
    SESSION_COOKIE_NAME,
    SESSION_SLIDING_REFRESH_AFTER_SECONDS,
    AuthError,
    authorize_claims,
    create_session_cookie_value,
    invite_user,
    list_invites_and_users,
    remove_user_and_access,
    revoke_invite,
    verify_firebase_id_token,
    verify_session_cookie_value,
)
from private_assistant.config import REPO_ROOT, AppConfig, load_install_settings, save_install_settings
from private_assistant.cost_controls import (
    DEFAULT_MAX_OPENROUTER_INPUT_CHARS,
    check_openrouter_hard_limits,
    estimate_openrouter_call_cost_usd,
    extract_openrouter_citations,
    fetch_openrouter_usage,
    get_local_openrouter_spend_summary,
    get_openrouter_model_rates,
    invalidate_openrouter_model_cache,
    is_auto_openrouter_model,
    record_openrouter_spend,
    reserve_openrouter_spend,
    resolve_best_openrouter_model,
    route_model,
    settle_openrouter_spend,
    validate_openrouter_model_allowlist,
)
from private_assistant.db import (
    _DB_LOCK,
    delete_note,
    delete_thread,
    delete_user_data,
    ensure_user,
    export_user_data,
    get_connection,
    get_user_settings,
    init_db,
    list_emails,
    list_notes,
    list_threads,
    update_user_settings,
    upsert_note,
    upsert_thread,
    utc_now_iso,
)
from private_assistant.discord_alerts import send_discord_alert
from private_assistant.gmail_service import (
    GmailScheduler,
    TokenCrypto,
    build_auth_url as build_gmail_auth_url,
    exchange_code as exchange_gmail_code,
    set_gmail_schedule,
    sync_user_gmail,
    verify_oauth_state,
)
from private_assistant.guardrails import OutboundGuard, PerUserRateLimiter, format_error
from private_assistant.health import collect_health, render_health_html
from private_assistant.items import build_item_url, create_item, get_item, render_item_page
from private_assistant.llm_queue import OllamaRequestQueue
from private_assistant.markets.attribution import evaluate_attribution_outcomes, list_signal_events, record_human_feedback
from private_assistant.markets.backtest import backtest_rule
from private_assistant.markets.indicators import compute_chart_overlays, load_watchlist, remove_watchlist_ticker, upsert_watchlist_ticker
from private_assistant.markets.worker import MarketsWorker, check_missed_run_and_alert, get_latest_digest, get_latest_heartbeat
from private_assistant.network import is_client_ip_allowed, is_tailscale_ip, validate_bind_host
from private_assistant.ollama_client import OllamaClient, classify_data_scope
from private_assistant.scorecard import (
    evaluate_due_calls,
    get_scorecard_dashboard,
    record_call,
    render_scorecard_html,
    send_monthly_scorecard_summary,
)
from private_assistant.vault_rag import get_vault_status, query_vault, reindex_vault, resolve_user_vault_dir


_TRENDING_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_TICKERS_CACHE: tuple[float, dict[str, Any]] | None = None

_FINANCE_ENTITY_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("nvidia", ("nvidia", "nvda", "jensen")),
    ("oracle", ("oracle", "orcl")),
    ("apple", ("apple", "aapl")),
    ("microsoft", ("microsoft", "msft")),
    ("amazon", ("amazon", "amzn")),
    ("alphabet", ("google", "alphabet", "googl", "goog")),
    ("meta", ("meta", "facebook")),
    ("tesla", ("tesla", "tsla")),
    ("broadcom", ("broadcom", "avgo")),
    ("openai", ("openai", "chatgpt")),
    ("crypto", ("crypto", "bitcoin", "ethereum", "btc")),
)


_TAILNET_HOST_RE = re.compile(r"^[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net$", re.IGNORECASE)


def _resolve_owner_tailnet_host(config: Any) -> str:
    """Resolve the exact configured *.ts.net hostname from owner_tailnet_host or tailscale_base_url."""
    cand = (getattr(config, "owner_tailnet_host", "") or "").strip().lower()
    if cand and _TAILNET_HOST_RE.match(cand):
        return cand
    ts_url = (getattr(config, "tailscale_base_url", "") or "").strip()
    if "://" in ts_url:
        parsed_host = (urlparse(ts_url).hostname or "").strip().lower()
        if parsed_host and _TAILNET_HOST_RE.match(parsed_host):
            return parsed_host
    return ""


def _apply_local_server_csp(html_bytes: bytes, owner_tailnet_host: str = "") -> bytes:
    """Relax only script/connect directives for local server runtimes (Firebase Auth + Ollama + exact owner tailnet host); never allow unsafe-inline/eval."""
    text = html_bytes.decode("utf-8")
    text = text.replace(
        "script-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com;",
        "script-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com https://www.gstatic.com;",
        1,
    )
    clean_host = (owner_tailnet_host or "").strip().lower()
    connect_sources = ["'self'", "https://cortex-demo-proxy.ambulkar.workers.dev"]
    if clean_host and _TAILNET_HOST_RE.match(clean_host):
        connect_sources.append(f"https://{clean_host}")
    connect_sources.extend([
        "https://identitytoolkit.googleapis.com",
        "https://securetoken.googleapis.com",
        "http://localhost:11434",
        "http://127.0.0.1:11434",
    ])
    text = text.replace(
        "connect-src 'self' https://cortex-demo-proxy.ambulkar.workers.dev;",
        f"connect-src {' '.join(connect_sources)};",
        1,
    )
    return text.encode("utf-8")


def _fetch_live_finance_trending_cards() -> list[dict[str, Any]]:
    """Fetch broad live market headlines via Yahoo Finance RSS using the same benchmark basket as the web client (10-min TTL)."""
    now = time.time()
    cached = _TRENDING_CACHE.get("finance")
    if cached and (now - cached[0]) < 600.0:
        return cached[1]

    try:
        url = OutboundGuard.validate_url(
            "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC,%5EIXIC,%5EDJI,%5ETNX,GC=F,CL=F&region=US&lang=en-US",
            purpose="public_trending_finance",
            data_scope="public",
            method="GET",
        )
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=6)
        if resp.status_code != 200 or not resp.text:
            return cached[1] if cached else []
        root = ET.fromstring(resp.text)
    except Exception:
        return cached[1] if cached else []

    raw_cards: list[dict[str, Any]] = []
    seen_titles: set[str] = set()
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        if not title or len(title) < 15 or len(title) > 105:
            continue
        key = title.lower()
        if key in seen_titles:
            continue
        seen_titles.add(key)
        pub_raw = (item.findtext("pubDate") or "").strip()
        pub_short = " ".join(pub_raw.split()[:4]) if pub_raw else "Live Yahoo Finance"
        link = (item.findtext("link") or "").strip()
        raw_cards.append(
            {
                "icon": "fa-chart-line",
                "tagClass": "tag-finance",
                "tagText": "Live Market",
                "title": title,
                "sub": f"{pub_short} • Yahoo Finance",
                "meta": f"{pub_short} • Live Market Signal",
                "query": title,
                "source_url": link,
            }
        )

    # First pass: at most 1 story per major entity bucket so no single ticker dominates all cards
    diversified: list[dict[str, Any]] = []
    used_indices: set[int] = set()
    seen_entities: set[str] = set()
    for idx, card in enumerate(raw_cards):
        t_low = card["title"].lower()
        matched_bucket = ""
        for bucket_name, kws in _FINANCE_ENTITY_GROUPS:
            if any(kw in t_low for kw in kws):
                matched_bucket = bucket_name
                break
        if matched_bucket and matched_bucket in seen_entities:
            continue
        if matched_bucket:
            seen_entities.add(matched_bucket)
        diversified.append(card)
        used_indices.add(idx)
        if len(diversified) >= 6:
            break

    # Second pass: backfill remaining slots up to 6 if needed
    if len(diversified) < 6:
        for idx, card in enumerate(raw_cards):
            if idx in used_indices:
                continue
            diversified.append(card)
            if len(diversified) >= 6:
                break

    if diversified:
        _TRENDING_CACHE["finance"] = (now, diversified)
    return diversified


_MARKET_TICKER_SPECS: tuple[tuple[str, str, str], ...] = (
    ("gold", "GC=F", "currency_oz"),
    ("silver", "SI=F", "currency_oz"),
    ("copper", "HG=F", "currency_lb"),
    ("oil", "CL=F", "currency_bbl"),
    ("sp500", "%5EGSPC", "index"),
    ("nasdaq", "%5EIXIC", "index"),
    ("us10y", "%5ETNX", "yield_bps"),
    ("vix", "%5EVIX", "index"),
)


def _fetch_single_ticker(spec: tuple[str, str, str]) -> tuple[str, dict[str, Any] | None]:
    key, encoded_sym, fmt_kind = spec
    try:
        url = OutboundGuard.validate_url(
            f"https://query1.finance.yahoo.com/v8/finance/chart/{encoded_sym}?interval=1d&range=2d",
            purpose=f"public_ticker_{key}",
            data_scope="public",
            method="GET",
        )
        resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=5)
        if resp.status_code != 200:
            return key, None
        result = (resp.json().get("chart") or {}).get("result") or []
        if not result:
            return key, None
        meta = result[0].get("meta") or {}
        price = meta.get("regularMarketPrice")
        prev = meta.get("chartPreviousClose") or meta.get("previousClose")
        if price is None:
            return key, None
        p_val = float(price)
        prev_val = float(prev) if prev else p_val
        pct = ((p_val - prev_val) / prev_val * 100.0) if prev_val else 0.0
        if fmt_kind == "currency_oz":
            val_str = f"${p_val:,.2f}/oz"
            chg_str = f"{pct:+.2f}%"
            is_up = pct >= 0
        elif fmt_kind == "currency_lb":
            val_str = f"${p_val:,.2f}/lb"
            chg_str = f"{pct:+.2f}%"
            is_up = pct >= 0
        elif fmt_kind == "currency_bbl":
            val_str = f"${p_val:,.2f}/bbl"
            chg_str = f"{pct:+.2f}%"
            is_up = pct >= 0
        elif fmt_kind == "yield_bps":
            bps = round((p_val - prev_val) * 100.0)
            val_str = f"{p_val:.2f}%"
            chg_str = f"{bps:+d} bps"
            is_up = bps >= 0
        else:
            val_str = f"{p_val:,.2f}"
            chg_str = f"{pct:+.2f}%"
            is_up = pct >= 0
        return key, {"val": val_str, "raw": p_val, "change": chg_str, "isUp": is_up}
    except Exception:
        return key, None


def _fetch_live_market_tickers() -> dict[str, Any]:
    """Fetch all 8 live header market tickers in parallel (3-min TTL)."""
    global _TICKERS_CACHE
    now = time.time()
    if _TICKERS_CACHE and (now - _TICKERS_CACHE[0]) < 180.0:
        return _TICKERS_CACHE[1]

    tickers: dict[str, Any] = {}
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for key, payload in pool.map(_fetch_single_ticker, _MARKET_TICKER_SPECS):
                if payload:
                    tickers[key] = payload
    except Exception:
        pass

    if tickers:
        _TICKERS_CACHE = (now, tickers)
        return tickers
    return _TICKERS_CACHE[1] if _TICKERS_CACHE else {}


class ServerContext:
    """Shared runtime dependencies attached to the HTTPServer instance."""

    def __init__(self, config: AppConfig | None = None, repo_root: Path | None = None, token_verifier=None):
        self.config = config or AppConfig.from_env()
        self.repo_root = (repo_root or REPO_ROOT).resolve()
        self.conn = get_connection(self.config.db_path)
        init_db(self.conn)
        self.ollama = OllamaClient(
            base_url=self.config.ollama_base_url,
            default_model=self.config.ollama_default_model,
        )
        self.crypto = TokenCrypto(
            key_str=self.config.token_encryption_key,
            fallback_key_file=self.config.db_path.parent / ".fernet.key",
        )
        self.rate_limiter = PerUserRateLimiter(max_requests=120, window_seconds=60.0)
        self.gmail_scheduler = GmailScheduler(self.conn, self.crypto, self.config, self.ollama)
        self.advisor_scheduler = AdvisorScheduler(self.conn, self.config, self.ollama)
        self.llm_queue = OllamaRequestQueue(self.ollama)
        self.token_verifier = token_verifier
        self.started_at_epoch = time.time()

    def close(self) -> None:
        self.llm_queue.stop()
        self.gmail_scheduler.stop()
        self.advisor_scheduler.stop()
        self.conn.close()


class CortexRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        return

    @property
    def ctx(self) -> ServerContext:
        return self.server.ctx  # type: ignore[attr-defined]

    def _browser_origin_allowed(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        if origin == "https://ai.ambulkar.com":
            return True
        parsed_origin = urlparse(origin)
        host = (parsed_origin.hostname or "").lower()
        if parsed_origin.scheme == "http" and host in {"localhost", "127.0.0.1"}:
            return True
        configured_host = _resolve_owner_tailnet_host(self.ctx.config)
        if parsed_origin.scheme == "https" and configured_host and host == configured_host:
            return True
        return False

    def _owner_cors_headers(self) -> dict[str, str]:
        origin = (self.headers.get("Origin") or "").strip()
        if not origin or not self._browser_origin_allowed():
            return {}
        return {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Methods": "GET, POST, DELETE, OPTIONS",
            "Access-Control-Allow-Headers": "Content-Type, X-Cortex-Owner-Token",
            "Access-Control-Allow-Private-Network": "true",
            "Vary": "Origin, Access-Control-Request-Private-Network",
        }

    def _owner_tailnet_user(self) -> dict[str, Any] | None:
        if not self._browser_origin_allowed():
            self._send_json(
                403,
                format_error(
                    "ORIGIN_NOT_ALLOWED",
                    "This laptop only accepts the configured site origins.",
                    "Open Cortex from ai.ambulkar.com, localhost, or your configured owner tailnet host.",
                ),
            )
            return None
        expected_token = (getattr(self.ctx.config, "owner_api_token", "") or "").strip()
        if not expected_token or len(expected_token) < 32:
            self._send_json(
                503,
                format_error(
                    "OWNER_TOKEN_NOT_CONFIGURED",
                    "Owner device token is not configured (minimum 32 characters required).",
                    "Set CORTEX_OWNER_TOKEN (at least 32 characters) in your local .env and restart cortex_server.py.",
                ),
            )
            return None
        provided_token = (self.headers.get("X-Cortex-Owner-Token") or "").strip()
        if not provided_token:
            self._send_json(
                401,
                format_error(
                    "OWNER_TOKEN_REQUIRED",
                    "Owner device token header (X-Cortex-Owner-Token) is required.",
                    "Enter your Owner Device Token (32+ chars) in Cortex Settings next to your Laptop Tailscale URL.",
                ),
            )
            return None
        if len(provided_token) < 32 or not hmac.compare_digest(provided_token.encode("utf-8"), expected_token.encode("utf-8")):
            self._send_json(
                403,
                format_error(
                    "OWNER_TOKEN_INVALID",
                    "Invalid owner device token.",
                    "Ensure the Owner Device Token (32+ chars) in Settings matches CORTEX_OWNER_TOKEN in .env.",
                ),
            )
            return None
        return ensure_user(self.ctx.conn, "tailnet-owner", "owner@local")

    def do_OPTIONS(self) -> None:
        if not self._reject_unless_tailscale_or_loopback():
            return
        if not self._browser_origin_allowed():
            self._send_json(
                403,
                format_error(
                    "ORIGIN_NOT_ALLOWED",
                    "This laptop only accepts the configured site origins.",
                    "Open Cortex from ai.ambulkar.com, localhost, or your configured owner tailnet host.",
                ),
            )
            return
        self.send_response(204)
        for name, value in self._owner_cors_headers().items():
            self.send_header(name, value)
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def _reject_unless_tailscale_or_loopback(self) -> bool:
        client_ip = (self.client_address[0] or "").strip()
        if is_client_ip_allowed(client_ip, allow_lan=self.ctx.config.allow_lan):
            return True
        self._send_json(
            403,
            format_error(
                "NETWORK_ORIGIN_BLOCKED",
                f"Access denied from non-Tailscale IP `{client_ip}`.",
                "Connect via Tailscale (`100.64.0.0/10`) or localhost (`127.0.0.1`). See docs/TAILSCALE.md.",
            ),
        )
        return False

    def _send_json(
        self,
        status: int,
        payload: dict[str, Any],
        download_filename: str | None = None,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if download_filename:
            self.send_header("Content-Disposition", f'attachment; filename="{download_filename}"')
        if extra_headers:
            for h_name, h_val in extra_headers.items():
                self.send_header(h_name, h_val)
        for h_name, h_val in self._owner_cors_headers().items():
            if not extra_headers or h_name not in extra_headers:
                self.send_header(h_name, h_val)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(
        self,
        status: int,
        html: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        body = html.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for h_name, h_val in extra_headers.items():
                self.send_header(h_name, h_val)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _build_session_cookie_header(self, user: dict[str, Any]) -> str:
        cookie_val = create_session_cookie_value(
            self.ctx.crypto,
            user["user_id"],
            user["email"],
            display_name=user.get("display_name") or "",
        )
        is_https = (self.headers.get("X-Forwarded-Proto") or "").strip().lower() == "https"
        secure_attr = "; Secure" if is_https else ""
        return (
            f"{SESSION_COOKIE_NAME}={cookie_val}; HttpOnly; SameSite=Lax; "
            f"Path=/; Max-Age={DEFAULT_SESSION_MAX_AGE_SECONDS}{secure_attr}"
        )

    def _maybe_sliding_cookie_headers(self, user: dict[str, Any]) -> dict[str, str] | None:
        iat = int(getattr(self, "_session_cookie_iat", 0) or 0)
        if iat > 0 and (int(time.time()) - iat) >= SESSION_SLIDING_REFRESH_AFTER_SECONDS:
            return {"Set-Cookie": self._build_session_cookie_header(user)}
        return None

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return {}
        raw = self.rfile.read(min(length, 10 * 1024 * 1024))
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _resolve_user_from_cookie(self) -> dict[str, Any] | None:
        cookie_header = (self.headers.get("Cookie") or "").strip()
        if not cookie_header:
            return None
        jar = SimpleCookie()
        try:
            jar.load(cookie_header)
        except Exception:
            return None
        morsel = jar.get(SESSION_COOKIE_NAME)
        if not morsel or not morsel.value:
            return None
        claims = verify_session_cookie_value(self.ctx.crypto, morsel.value)
        self._session_cookie_iat = int(claims.get("iat") or 0)
        if self.ctx.config.firebase_project_id or self.ctx.token_verifier is not None:
            return authorize_claims(self.ctx.conn, self.ctx.config, claims)
        return ensure_user(
            self.ctx.conn,
            claims["user_id"],
            claims["email"],
            display_name=claims.get("name", ""),
        )

    def _resolve_user(self) -> dict[str, Any] | None:
        client_ip = (self.client_address[0] or "").strip()
        auth_header = (self.headers.get("Authorization") or "").strip()
        dev_user = (self.headers.get("X-Cortex-User") or "").strip()

        if auth_header.startswith("Bearer "):
            token_val = auth_header[7:].strip()
            if self.ctx.config.firebase_project_id or self.ctx.token_verifier is not None:
                try:
                    claims = verify_firebase_id_token(
                        token_val,
                        self.ctx.config.firebase_project_id,
                        verifier_fn=self.ctx.token_verifier,
                    )
                    return authorize_claims(self.ctx.conn, self.ctx.config, claims)
                except AuthError as exc:
                    # Stale/expired Bearer token still honors an active HttpOnly session cookie,
                    # while 403 INVITE_REQUIRED and missing cookies keep failing closed.
                    if exc.status == 401:
                        cookie_user = self._resolve_user_from_cookie()
                        if cookie_user is not None:
                            return cookie_user
                    raise
            uid = dev_user or f"token_{abs(hash(token_val)) % 100000}"
            return ensure_user(self.ctx.conn, uid, f"{uid}@local")

        cookie_user = self._resolve_user_from_cookie()
        if cookie_user is not None:
            return cookie_user

        if client_ip in ("127.0.0.1", "::1") and not (self.ctx.config.firebase_project_id or self.ctx.token_verifier is not None):
            uid = dev_user or "local-owner"
            return ensure_user(self.ctx.conn, uid, self.ctx.config.admin_email or f"{uid}@local", is_admin=(uid == "local-owner"))
        return None

    def _require_user(self, bucket: str = "api") -> dict[str, Any] | None:
        try:
            user = self._resolve_user()
        except AuthError as exc:
            self._send_json(exc.status, format_error(exc.code, exc.error, exc.next_step))
            return None
        if not user:
            self._send_json(401, format_error("AUTH_REQUIRED", "Sign-in required.", "Sign in with your invited Firebase account first."))
            return None
        allowed, rl_err = self.ctx.rate_limiter.check(user["user_id"], bucket=bucket)
        if not allowed:
            self._send_json(429, rl_err)
            return None
        return user

    def _require_admin(self) -> dict[str, Any] | None:
        user = self._require_user(bucket="admin")
        if not user:
            return None
        if not user.get("is_admin"):
            self._send_json(
                403,
                format_error(
                    "ADMIN_REQUIRED",
                    "Only the server admin can invite or remove users.",
                    "Sign in as the ADMIN_EMAIL configured in .env.",
                ),
            )
            return None
        return user

    def _serve_static(self, rel_path: str) -> None:
        clean = (rel_path or "/").split("?", 1)[0].lstrip("/")
        if not clean:
            clean = "index.html"
        elif clean == "help":
            clean = "help.html"
        target = (self.ctx.repo_root / clean).resolve()
        if not str(target).startswith(str(self.ctx.repo_root)) or target.name.startswith(".env") or "data" == Path(clean).parts[0]:
            self._send_json(403, {"ok": False, "error": "Forbidden path", "next_step": "Request a valid public frontend file."})
            return
        if not target.exists() or not target.is_file():
            self._send_json(404, {"ok": False, "error": "Not found", "next_step": "Verify the URL path."})
            return
        mime, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        if clean == "index.html":
            content = _apply_local_server_csp(content, _resolve_owner_tailnet_host(self.ctx.config))
            content = content.replace(b"</head>", b'<meta name="cortex-backend" content="private-assistant">\n</head>', 1)
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        if not self._reject_unless_tailscale_or_loopback():
            return
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/health":
            qs = parse_qs(parsed.query)
            accept = (self.headers.get("Accept") or "").lower()
            report = collect_health(self.ctx)
            if "json" in (qs.get("format") or []) or "application/json" in accept:
                self._send_json(200, report)
            else:
                self._send_html(200, render_health_html(report))
            return

        if path == "/scorecard":
            next_qs = "/?next=" + quote("/scorecard", safe="/")
            user = None
            try:
                user = self._resolve_user()
            except AuthError as exc:
                signin_target = html_lib.escape(next_qs if exc.status == 401 else "/")
                self._send_html(
                    exc.status,
                    (
                        "<html><body style='background:#090d16;color:#f8fafc;font-family:sans-serif;padding:32px'>"
                        f"<h2>{html_lib.escape(exc.error)}</h2>"
                        f"<p>{html_lib.escape(exc.next_step)}</p>"
                        f"<a href='{signin_target}' style='color:#38bdf8'>Open Cortex</a></body></html>"
                    ),
                )
                return
            if not user:
                self._send_html(
                    401,
                    (
                        "<html><body style='background:#090d16;color:#f8fafc;font-family:sans-serif;padding:32px'>"
                        "<h2>Sign-in required</h2>"
                        "<p>Please sign in on Cortex to view your scorecard.</p>"
                        f"<a href='{html_lib.escape(next_qs)}' style='color:#38bdf8'>Sign in &amp; open Scorecard</a></body></html>"
                    ),
                )
                return
            dash = get_scorecard_dashboard(self.ctx.conn, user["user_id"])
            sig_list = list_signal_events(self.ctx.conn, user["user_id"], limit=25)
            sig_attr = evaluate_attribution_outcomes(self.ctx.conn, user["user_id"])
            self._send_html(
                200,
                render_scorecard_html(dash, markets_signals=sig_list, markets_attribution=sig_attr),
                extra_headers=self._maybe_sliding_cookie_headers(user),
            )
            return

        if path.startswith("/items/"):
            item_id = path.split("/items/", 1)[1].strip("/")
            safe_next_target = f"/items/{quote(item_id, safe='')}"
            next_href = html_lib.escape(f"/?next={quote(safe_next_target, safe='/')}")
            user = None
            try:
                user = self._resolve_user()
            except AuthError as exc:
                signin_target = next_href if exc.status == 401 else "/"
                self._send_html(
                    exc.status,
                    (
                        "<html><body style='background:#090d16;color:#f8fafc;font-family:sans-serif;padding:32px'>"
                        f"<h2>{html_lib.escape(exc.error)}</h2>"
                        f"<p>{html_lib.escape(exc.next_step)}</p>"
                        f"<a href='{signin_target}' style='color:#38bdf8'>Open Cortex</a></body></html>"
                    ),
                )
                return
            if not user:
                self._send_html(
                    401,
                    "<html><body style='background:#090d16;color:#f8fafc;font-family:sans-serif;padding:32px'><h2>Sign-In Required</h2><p>Please sign in on your Cortex dashboard to view this private item.</p>"
                    f"<a href='{next_href}' style='color:#38bdf8'>Sign in &amp; open Item</a></body></html>",
                )
                return
            item = get_item(self.ctx.conn, item_id, user["user_id"])
            status_code, html_doc = render_item_page(item, item_id)
            self._send_html(status_code, html_doc, extra_headers=self._maybe_sliding_cookie_headers(user))
            return

        if not path.startswith("/api/"):
            self._serve_static(path)
            return

        if path == "/api/models":
            models_info = self.ctx.ollama.list_models()
            self._send_json(200 if models_info.get("ok") else 503, models_info)
            return

        if path == "/api/config":
            self._send_json(
                200,
                {
                    "ok": True,
                    "cloud_calls_enabled": bool(getattr(self.ctx.config, "cloud_calls_enabled", False)),
                    "openrouter_configured": bool((self.ctx.config.openrouter_api_key or "").strip()),
                    "openrouter_monthly_budget_usd": round(float(self.ctx.config.openrouter_monthly_budget_usd), 2),
                    "openrouter_max_daily_requests": int(self.ctx.config.openrouter_max_daily_requests),
                    "openrouter_allowed_models": list(getattr(self.ctx.config, "openrouter_allowed_models", ()) or ()),
                },
            )
            return

        if path == "/api/trending":
            qs = parse_qs(parsed.query)
            mode = ((qs.get("mode") or ["finance"])[0] or "finance").strip().lower()
            cards = _fetch_live_finance_trending_cards() if mode == "finance" else []
            self._send_json(200, {"ok": True, "mode": mode, "cards": cards})
            return

        if path == "/api/market/tickers":
            tickers = _fetch_live_market_tickers()
            self._send_json(200, {"ok": True, "tickers": tickers})
            return

        if path == "/api/auth/firebase-config":
            install_data = load_install_settings(self.ctx.config.install_settings_path)
            fb_cfg = install_data.get("firebase_web_config")
            if not isinstance(fb_cfg, dict) or not fb_cfg.get("apiKey") or not fb_cfg.get("projectId"):
                fb_cfg = None
            self._send_json(200, {"ok": True, "configured": bool(fb_cfg), "config": fb_cfg})
            return

        if path == "/api/gmail/callback":
            base = (self.ctx.config.tailscale_base_url or "http://127.0.0.1:8080").rstrip("/")
            home_url = html_lib.escape(f"{base}/")
            health_url = html_lib.escape(f"{base}/health")
            help_url = html_lib.escape(f"{base}/help")
            qs = parse_qs(parsed.query)
            accept = (self.headers.get("Accept") or "").lower()
            wants_json = "application/json" in accept
            oauth_err = (qs.get("error") or [""])[0]
            if oauth_err:
                payload = format_error("GMAIL_OAUTH_DENIED", f"Google sign-in returned `{oauth_err}`.", "Return to Cortex Onboarding/Settings and click Connect Gmail again.")
                if wants_json:
                    self._send_json(400, payload)
                else:
                    self._send_html(400, f"<html><body style='background:#090d16;color:#f8fafc;font-family:sans-serif;padding:32px'><h2>Gmail Connection Cancelled</h2><p>{html_lib.escape(payload['error'])}</p><p>{html_lib.escape(payload['next_step'])}</p><a href='{home_url}' style='color:#38bdf8'>Back to Cortex</a></body></html>")
                return

            state_tok = (qs.get("state") or [""])[0]
            code = (qs.get("code") or [""])[0]
            try:
                resolved_uid = verify_oauth_state(self.ctx.crypto, state_tok)
            except ValueError as exc:
                payload = format_error("GMAIL_OAUTH_BAD_STATE", str(exc), "Return to Cortex and click Connect Gmail again.")
                if wants_json:
                    self._send_json(400, payload)
                else:
                    self._send_html(400, f"<html><body style='background:#090d16;color:#f8fafc;font-family:sans-serif;padding:32px'><h2>Invalid Gmail OAuth State</h2><p>{html_lib.escape(payload['error'])}</p><p>{html_lib.escape(payload['next_step'])}</p><a href='{home_url}' style='color:#38bdf8'>Back to Cortex</a></body></html>")
                return

            if not code:
                payload = format_error("MISSING_CODE", "Missing OAuth authorization code.", "Complete Google consent screen.")
                if wants_json:
                    self._send_json(400, payload)
                else:
                    self._send_html(400, f"<html><body style='background:#090d16;color:#f8fafc;font-family:sans-serif;padding:32px'><h2>Missing Authorization Code</h2><p>{html_lib.escape(payload['error'])}</p><a href='{home_url}' style='color:#38bdf8'>Back to Cortex</a></body></html>")
                return

            res = exchange_gmail_code(self.ctx.conn, self.ctx.crypto, self.ctx.config, resolved_uid, code)
            log_action(
                self.ctx.conn,
                resolved_uid,
                "gmail_oauth",
                "gmail_oauth",
                "success" if res.get("ok") else "failed",
                "Connected secondary Gmail (gmail.readonly)." if res.get("ok") else str(res.get("error") or "OAuth failed"),
            )
            if wants_json:
                self._send_json(200 if res.get("ok") else 400, res)
            elif res.get("ok"):
                self._send_html(200, f"<html><body style='background:#090d16;color:#f8fafc;font-family:sans-serif;padding:32px'><h2 style='color:#34d399'>Gmail Connected (Read-Only)</h2><p>Your secondary Gmail inbox is now linked with encrypted local tokens using <code>gmail.readonly</code> only.</p><p><a href='{home_url}' style='color:#38bdf8'>← Back to Cortex</a> &nbsp;•&nbsp; <a href='{health_url}' style='color:#38bdf8'>Health Check</a></p></body></html>")
            else:
                self._send_html(400, f"<html><body style='background:#090d16;color:#f8fafc;font-family:sans-serif;padding:32px'><h2 style='color:#f87171'>Gmail Connection Failed</h2><p>{html_lib.escape(str(res.get('error', '')))}</p><p>{html_lib.escape(str(res.get('next_step', '')))}</p><a href='{help_url}' style='color:#38bdf8'>Help</a> &nbsp;•&nbsp; <a href='{home_url}' style='color:#38bdf8'>Back to Cortex</a></body></html>")
            return

        if path == "/api/admin/users":
            admin = self._require_admin()
            if not admin:
                return
            self._send_json(200, list_invites_and_users(self.ctx.conn))
            return

        if path == "/api/owner/ping":
            user = self._owner_tailnet_user()
            if not user:
                return
            self._send_json(200, {"ok": True, "authenticated": True})
            return

        if path == "/api/owner/threads":
            user = self._owner_tailnet_user()
            if not user:
                return
            self._send_json(200, {"ok": True, "user_id": user["user_id"], "threads": list_threads(self.ctx.conn, user["user_id"])})
            return

        user = self._require_user(bucket="api_get")
        if not user:
            return
        uid = user["user_id"]

        if path.startswith("/api/items/"):
            item_id = path.split("/api/items/", 1)[1].strip("/")
            item = get_item(self.ctx.conn, item_id, uid)
            if item is None:
                self._send_json(404, format_error("ITEM_NOT_FOUND", "Item Not Found", "Verify the item link ID or check your Action Log."))
                return
            self._send_json(200, {"ok": True, "item": item, "url": build_item_url(item_id, self.ctx.config.tailscale_base_url)})
            return

        if path.startswith("/api/assistant/queue-status/"):
            job_id = path.split("/api/assistant/queue-status/", 1)[1].strip("/")
            snap = self.ctx.llm_queue.get_status(job_id, user_id=uid)
            if snap is None:
                self._send_json(404, format_error("JOB_NOT_FOUND", "Queue job not found for your account.", "Submit a new request."))
                return
            self._send_json(200, snap)
            return

        if path == "/api/threads":
            self._send_json(200, {"ok": True, "user_id": uid, "threads": list_threads(self.ctx.conn, uid)})
            return
        if path == "/api/notes":
            self._send_json(200, {"ok": True, "user_id": uid, "notes": list_notes(self.ctx.conn, uid)})
            return
        if path == "/api/emails":
            self._send_json(200, {"ok": True, "user_id": uid, "emails": list_emails(self.ctx.conn, uid)})
            return
        if path == "/api/gmail/auth-url":
            res = build_gmail_auth_url(self.ctx.config, uid, crypto=self.ctx.crypto)
            self._send_json(200 if res.get("ok") else 400, res)
            return
        if path == "/api/settings":
            settings = get_user_settings(self.ctx.conn, uid)
            if not settings.get("ollama_model"):
                settings["ollama_model"] = self.ctx.config.ollama_default_model
            self._send_json(200, {"ok": True, "settings": settings})
            return
        if path == "/api/data/export":
            log_action(self.ctx.conn, uid, uid, "data_export", "success", "Exported all local user data JSON.")
            bundle = export_user_data(self.ctx.conn, uid)
            self._send_json(200, bundle, download_filename=f"cortex-export-{uid}.json")
            return
        if path == "/api/logs":
            qs = parse_qs(parsed.query)
            limit = int((qs.get("limit") or ["50"])[0] or 50)
            action_filter = (qs.get("action") or [None])[0]
            logs = get_user_logs(self.ctx.conn, uid, limit=limit, action_filter=action_filter)
            self._send_json(200, {"ok": True, "user_id": uid, "logs": logs})
            return
        if path == "/api/onboarding/status":
            name_or_email = user.get("display_name") or user.get("email") or uid
            onboarded = bool(user.get("onboarded"))
            self._send_json(
                200,
                {
                    "ok": True,
                    "onboarded": onboarded,
                    "greeting": f"Welcome to Cortex Private Assistant, {name_or_email}!",
                    "capabilities": [
                        "Private local AI on your laptop via Ollama (personal data never touches the cloud).",
                        "Read-only Gmail summaries & tags (job/career, bills, deliveries, promos, needs-reply) with local-only drafts.",
                        "Short Discord phone alerts with stable /items/<id> deep links over Tailscale.",
                        "Private Vault Q&A across local documents with exact document & page/section citations.",
                        "Per-user isolated storage, SQLite Action Log, and immutable Prove-It Scorecard.",
                    ],
                    "steps": [
                        {"id": "connect_gmail", "title": "1. Connect secondary Gmail (read-only)", "action_endpoint": "/api/gmail/auth-url"},
                        {"id": "configure_alerts", "title": "2. Configure Discord webhook & alert tags", "action_endpoint": "/api/alerts/test"},
                    ],
                },
            )
            return
        if path == "/api/vault/status":
            vdir = resolve_user_vault_dir(self.ctx.conn, uid, self.ctx.config.vault_dir)
            self._send_json(200, get_vault_status(self.ctx.conn, uid, vdir))
            return
        if path == "/api/costs/summary":
            settings = get_user_settings(self.ctx.conn, uid)
            budget = float(settings.get("openrouter_budget_usd") or self.ctx.config.openrouter_monthly_budget_usd)
            cloud_enabled = bool(getattr(self.ctx.config, "cloud_calls_enabled", False))
            if not cloud_enabled:
                local_summary = get_local_openrouter_spend_summary(self.ctx.conn)
                usage = {
                    "ok": True,
                    "configured": bool((self.ctx.config.openrouter_api_key or "").strip()),
                    "cloud_calls_enabled": False,
                    "month_to_date_usd": local_summary["local_mtd_usd"],
                    "calls_today": local_summary["calls_today"],
                    "budget_usd": round(budget, 2),
                    "pct_used": round((local_summary["local_mtd_usd"] / max(0.01, budget)) * 100.0, 1),
                    "over_budget": local_summary["local_mtd_usd"] >= budget,
                    "warning": "",
                    "note": "Cloud LLM calls are disabled (CLOUD_CALLS_ENABLED=false).",
                    "source": "local_sqlite",
                }
            else:
                usage = fetch_openrouter_usage(
                    self.ctx.config.openrouter_api_key,
                    budget_usd=budget,
                    cloud_calls_enabled=True,
                )
            usage["cloud_calls_enabled"] = cloud_enabled
            usage["public_route_default"] = route_model("public", user_settings=settings, local_default=self.ctx.ollama.default_model)
            usage["personal_route"] = route_model("personal", user_settings=settings, local_default=self.ctx.ollama.default_model)
            self._send_json(200 if usage.get("ok") else 502, usage)
            return
        if path == "/api/holdings":
            self._send_json(200, {"ok": True, "user_id": uid, "holdings": list_holdings(self.ctx.conn, uid)})
            return
        if path == "/api/advisor/news":
            self._send_json(200, {"ok": True, "cards": list_news_cards(self.ctx.conn)})
            return
        if path == "/api/advisor/suggestions":
            self._send_json(200, {"ok": True, "user_id": uid, "suggestions": list_advisor_suggestions(self.ctx.conn, uid)})
            return
        if path == "/api/scorecard":
            self._send_json(200, get_scorecard_dashboard(self.ctx.conn, uid))
            return
        if path == "/api/markets/status":
            self._send_json(
                200,
                {
                    "ok": True,
                    "markets_enabled": bool(self.ctx.config.markets_enabled),
                    "watchlist_path": str(self.ctx.config.markets_watchlist_path),
                    "max_alerts_per_day": self.ctx.config.markets_max_alerts_per_day,
                    "cooldown_days": self.ctx.config.markets_cooldown_days,
                    "latest_heartbeat": get_latest_heartbeat(self.ctx.conn),
                },
            )
            return
        if path == "/api/markets/digest":
            dig = get_latest_digest(self.ctx.conn)
            self._send_json(200, {"ok": True, "digest": dig})
            return
        if path == "/api/markets/attribution":
            self._send_json(200, evaluate_attribution_outcomes(self.ctx.conn, uid))
            return
        if path == "/api/markets/signals":
            qs = parse_qs(parsed.query)
            try:
                limit = int((qs.get("limit") or ["25"])[0] or 25)
            except (TypeError, ValueError):
                limit = 25
            ticker = (qs.get("ticker") or [""])[0]
            signals = list_signal_events(self.ctx.conn, uid, limit=limit, ticker=ticker)
            summary = evaluate_attribution_outcomes(self.ctx.conn, uid)
            self._send_json(200, {"ok": True, "signals": signals, "attribution": summary})
            return
        if path == "/api/markets/watchlist":
            wl = load_watchlist(self.ctx.config.markets_watchlist_path)
            self._send_json(200, {"ok": True, "watchlist": wl})
            return
        if path == "/api/markets/chart":
            import re
            qs = parse_qs(parsed.query)
            sym = str((qs.get("symbol") or [""])[0] or "").strip().upper()
            rng = str((qs.get("range") or ["1y"])[0] or "1y").strip().lower()
            if not sym or not re.fullmatch(r"[A-Z0-9^.\-]{1,12}", sym):
                self._send_json(400, format_error("INVALID_SYMBOL", f"Invalid symbol `{sym}`.", "Provide a valid ticker like MU or SPY."))
                return
            if rng not in ("3mo", "6mo", "1y", "2y"):
                rng = "1y"
            worker = MarketsWorker(self.ctx.conn, self.ctx.config, ollama=self.ctx.ollama)
            try:
                series = worker.prices.fetch_history(sym, range_str=rng)
            except Exception as exc:
                self._send_json(503, format_error("CHART_FETCH_FAILED", str(exc), "Try again later or check HTTP call caps."))
                return
            overlays = compute_chart_overlays(series.bars)
            marker_rows = self.ctx.conn.execute(
                """
                SELECT id, created_at, price_timestamp, rule_name, rule_verdict, ollama_verdict, price_at_event
                FROM signal_attribution_ledger
                WHERE user_id = ? AND ticker = ?
                ORDER BY created_at ASC LIMIT 50
                """,
                (uid, sym),
            ).fetchall()
            markers = [
                {
                    "id": r["id"],
                    "time": str(r["price_timestamp"] or r["created_at"] or "")[:10],
                    "rule_name": r["rule_name"],
                    "rule_verdict": r["rule_verdict"],
                    "ollama_verdict": r["ollama_verdict"],
                    "price_at_event": r["price_at_event"],
                }
                for r in marker_rows
                if str(r["price_timestamp"] or r["created_at"] or "")[:10]
            ]
            self._send_json(
                200,
                {
                    "ok": True,
                    "symbol": sym,
                    "range": rng,
                    "price_meta": series.to_dict(),
                    "bars": series.bars,
                    "overlays": overlays,
                    "markers": markers,
                },
            )
            return

        self._send_json(404, format_error("UNKNOWN_ROUTE", f"Unknown API endpoint: {path}", "Check the API route."))

    def do_POST(self) -> None:
        if not self._reject_unless_tailscale_or_loopback():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        body = self._read_json_body()

        if path == "/api/auth/logout":
            self._send_json(
                200,
                {"ok": True, "signed_out": True},
                extra_headers={
                    "Set-Cookie": f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0",
                },
            )
            return

        if path == "/api/auth/firebase-config":
            raw_cfg = body.get("config") if isinstance(body.get("config"), dict) else body
            allowed_keys = ("apiKey", "authDomain", "projectId", "appId", "storageBucket", "messagingSenderId")
            clean_cfg = {k: str(raw_cfg.get(k) or "").strip() for k in allowed_keys if raw_cfg.get(k)}
            if not clean_cfg.get("apiKey") or not clean_cfg.get("authDomain") or not clean_cfg.get("projectId"):
                self._send_json(
                    400,
                    format_error(
                        "INVALID_FIREBASE_CONFIG",
                        "Firebase config must include apiKey, authDomain, and projectId.",
                        "Paste your Firebase Console web config JSON.",
                    ),
                )
                return
            expected_pid = (self.ctx.config.firebase_project_id or "").strip()
            if expected_pid and clean_cfg["projectId"] != expected_pid:
                self._send_json(
                    403,
                    format_error(
                        "PROJECT_MISMATCH",
                        f"Firebase project `{clean_cfg['projectId']}` does not match server FIREBASE_PROJECT_ID (`{expected_pid}`).",
                        "Paste the web config for the Firebase project configured in .env.",
                    ),
                )
                return
            save_install_settings(self.ctx.config.install_settings_path, {"firebase_web_config": clean_cfg})
            self._send_json(200, {"ok": True, "configured": True, "config": clean_cfg})
            return

        if path == "/api/admin/invites":
            admin = self._require_admin()
            if not admin:
                return
            try:
                res = invite_user(self.ctx.conn, admin["user_id"], str(body.get("email") or ""))
                self._send_json(200, res)
            except ValueError as exc:
                self._send_json(400, format_error("INVALID_EMAIL", str(exc), "Provide a valid user email address."))
            return

        owner_user = None
        if path in ("/api/owner/public-chat", "/api/owner/threads"):
            owner_user = self._owner_tailnet_user()
            if not owner_user:
                return
            path = "/api/public/chat" if path == "/api/owner/public-chat" else "/api/threads"

        user = owner_user if owner_user is not None else self._require_user(bucket="api_post")
        if not user:
            return
        uid = user["user_id"]

        if path == "/api/auth/session":
            self._send_json(
                200,
                {"ok": True, "user_id": user["user_id"], "email": user["email"]},
                extra_headers={
                    "Set-Cookie": self._build_session_cookie_header(user),
                },
            )
            return

        if path == "/api/assistant/chat":
            prompt = str(body.get("prompt") or "").strip()
            if not prompt:
                self._send_json(400, format_error("EMPTY_PROMPT", "Prompt cannot be empty.", "Enter a question or instruction."))
                return
            system_prompt = str(body.get("system_prompt") or "").strip()
            utc_now_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            if "Current UTC date/time:" not in system_prompt:
                prefix = (
                    f"Current UTC date/time: {utc_now_str}. "
                    "Answer the public question directly and concisely using the live market snapshot "
                    "and numbered web sources [1]..[N] when provided. Cite sources inline as [1], [2]."
                )
                system_prompt = f"{prefix}\n{system_prompt}".strip() if system_prompt else prefix
            data_scope = str(body.get("data_scope") or "personal")
            model = str(body.get("model") or get_user_settings(self.ctx.conn, uid).get("ollama_model") or self.ctx.config.ollama_default_model)
            wait_sec = float(body.get("wait_seconds") if body.get("wait_seconds") is not None else 0.15)
            snap = self.ctx.llm_queue.submit(uid, prompt, system_prompt=system_prompt, data_scope=data_scope, model=model, wait_seconds=wait_sec)
            status = 200 if snap.get("status") == "completed" else (202 if snap.get("status") in ("queued", "running") else 503)
            self._send_json(status, snap)
            return

        if path == "/api/public/chat":
            data_scope = str(body.get("data_scope") or "public")
            if classify_data_scope(data_scope) != "public":
                self._send_json(
                    403,
                    format_error(
                        "PERSONAL_DATA_CLOUD_BLOCKED",
                        "Blocked sending personal data to OpenRouter.",
                        "Use /api/assistant/chat so personal data stays strictly on local Ollama.",
                    ),
                )
                return
            prompt = str(body.get("prompt") or "").strip()
            if not prompt:
                self._send_json(400, format_error("EMPTY_PROMPT", "Prompt cannot be empty.", "Enter a question or instruction."))
                return
            cloud_enabled = bool(getattr(self.ctx.config, "cloud_calls_enabled", False))
            if not cloud_enabled:
                log_action(
                    self.ctx.conn,
                    uid,
                    uid,
                    "cloud_calls_disabled",
                    "blocked",
                    "Blocked /api/public/chat call because CLOUD_CALLS_ENABLED=false.",
                )
                self._send_json(
                    403,
                    format_error(
                        "CLOUD_CALLS_DISABLED",
                        "Cloud LLM calls are disabled by global kill switch CLOUD_CALLS_ENABLED=false.",
                        "Set CLOUD_CALLS_ENABLED=true in .env to enable public cloud AI, or use Local Ollama.",
                    ),
                )
                return
            api_key = (self.ctx.config.openrouter_api_key or "").strip()
            if not api_key:
                self._send_json(
                    503,
                    format_error(
                        "OPENROUTER_NOT_CONFIGURED",
                        "OPENROUTER_API_KEY is not configured in .env.",
                        "Set OPENROUTER_API_KEY in .env or enter a key in Cortex Settings.",
                    ),
                )
                return
            settings = get_user_settings(self.ctx.conn, uid)
            explicit_model = str(body.get("model") or "").strip() or None
            user_model = str(settings.get("openrouter_model") or "").strip()
            env_model = str(self.ctx.config.openrouter_default_model or "").strip()
            allowed_models = tuple(getattr(self.ctx.config, "openrouter_allowed_models", ()) or ())
            resolved_meta: dict[str, Any] = {}
            if explicit_model:
                chk = validate_openrouter_model_allowlist(explicit_model, allowed_models)
                if not chk.get("allowed"):
                    log_action(
                        self.ctx.conn,
                        uid,
                        uid,
                        "openrouter_model_blocked",
                        "blocked",
                        str(chk.get("error") or "Model not in allowlist."),
                        details={"code": chk.get("code"), "model": explicit_model},
                    )
                    self._send_json(400, format_error(str(chk["code"]), str(chk["error"]), str(chk["next_step"])))
                    return
                chosen_model = str(chk["model"])
                auto_selected = is_auto_openrouter_model(chosen_model)
            elif not is_auto_openrouter_model(user_model):
                chk = validate_openrouter_model_allowlist(user_model, allowed_models)
                if not chk.get("allowed"):
                    log_action(
                        self.ctx.conn,
                        uid,
                        uid,
                        "openrouter_model_blocked",
                        "blocked",
                        str(chk.get("error") or "Model not in allowlist."),
                        details={"code": chk.get("code"), "model": user_model},
                    )
                    self._send_json(400, format_error(str(chk["code"]), str(chk["error"]), str(chk["next_step"])))
                    return
                chosen_model = str(chk["model"])
                auto_selected = False
            elif not is_auto_openrouter_model(env_model):
                chk = validate_openrouter_model_allowlist(env_model, allowed_models)
                if not chk.get("allowed"):
                    log_action(
                        self.ctx.conn,
                        uid,
                        uid,
                        "openrouter_model_blocked",
                        "blocked",
                        str(chk.get("error") or "Model not in allowlist."),
                        details={"code": chk.get("code"), "model": env_model},
                    )
                    self._send_json(400, format_error(str(chk["code"]), str(chk["error"]), str(chk["next_step"])))
                    return
                chosen_model = str(chk["model"])
                auto_selected = False
            else:
                resolved_meta = resolve_best_openrouter_model("auto", allowed_models=allowed_models, cloud_calls_enabled=cloud_enabled)
                chosen_model = str(resolved_meta.get("model") or "openrouter/auto").strip()
                chk = validate_openrouter_model_allowlist(chosen_model, allowed_models)
                if not chk.get("allowed"):
                    chosen_model = "openrouter/auto"
                    resolved_meta = {}
                auto_selected = True
            system_prompt = str(body.get("system_prompt") or "").strip()
            utc_now_str = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            if "Current UTC date/time:" not in system_prompt:
                prefix = (
                    f"Current UTC date/time: {utc_now_str}. "
                    "Answer the public question directly and concisely using the live market snapshot "
                    "and numbered web sources [1]..[N] when provided. Cite sources inline as [1], [2]."
                )
                system_prompt = f"{prefix}\n{system_prompt}".strip() if system_prompt else prefix
            max_prompt_chars = DEFAULT_MAX_OPENROUTER_INPUT_CHARS
            if len(system_prompt) > max_prompt_chars // 2:
                system_prompt = system_prompt[: max_prompt_chars // 2]
            remaining_chars = max(512, max_prompt_chars - len(system_prompt))
            if len(prompt) > remaining_chars:
                prompt = prompt[:remaining_chars]
            max_out_tokens = min(max(128, int(self.ctx.config.openrouter_max_output_tokens)), 2048)
            messages: list[dict[str, str]] = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})
            web_search_enabled = (
                bool(body.get("web_search"))
                if "web_search" in body
                else bool(getattr(self.ctx.config, "openrouter_web_search", True))
            )
            web_max_results = min(5, max(1, int(getattr(self.ctx.config, "openrouter_web_search_max_results", 3) or 3)))
            used_web_plugin = web_search_enabled

            est_prompt_tokens = max(1, (len(system_prompt) + len(prompt)) // 4)
            prompt_rate, completion_rate = get_openrouter_model_rates(chosen_model, resolved_meta)
            reserved_usd = estimate_openrouter_call_cost_usd(
                est_prompt_tokens,
                max_out_tokens,
                prompt_per_m=prompt_rate,
                completion_per_m=completion_rate,
                web_search_results=(web_max_results if used_web_plugin else 0),
                model=chosen_model,
                catalog_meta=resolved_meta,
            )
            effective_budget = min(
                float(settings.get("openrouter_budget_usd") or self.ctx.config.openrouter_monthly_budget_usd),
                float(self.ctx.config.openrouter_monthly_budget_usd),
            )
            guard = reserve_openrouter_spend(
                self.ctx.conn,
                uid,
                api_key,
                chosen_model,
                reserved_usd,
                budget_usd=effective_budget,
                max_per_day=self.ctx.config.openrouter_max_daily_requests,
                prompt_tokens=est_prompt_tokens,
                completion_tokens=max_out_tokens,
                cloud_calls_enabled=cloud_enabled,
            )
            if not guard.get("allowed"):
                log_action(
                    self.ctx.conn,
                    uid,
                    uid,
                    "openrouter_blocked",
                    "blocked",
                    str(guard.get("error") or "OpenRouter spend cap reached."),
                    details={"code": guard.get("code"), "local_mtd_usd": guard.get("local_mtd_usd"), "calls_today": guard.get("calls_today")},
                )
                self._send_json(
                    int(guard.get("status") or 429),
                    format_error(
                        str(guard.get("code") or "OPENROUTER_BUDGET_EXCEEDED"),
                        str(guard.get("error") or "OpenRouter spend cap exceeded."),
                        str(guard.get("next_step") or "Use Local Ollama or adjust budget in .env."),
                    ),
                )
                return
            reservation_id = int(guard.get("reservation_id") or 0)
            settled = False
            try:
                or_url = OutboundGuard.validate_url(
                    "https://openrouter.ai/api/v1/chat/completions",
                    purpose="openrouter_public_chat",
                    data_scope="public",
                    method="POST",
                    cloud_calls_enabled=cloud_enabled,
                )
                or_headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "HTTP-Referer": "https://ai.ambulkar.com",
                    "X-Title": "Cortex Private Assistant",
                }
                req_json: dict[str, Any] = {
                    "model": chosen_model,
                    "messages": messages,
                    "max_tokens": max_out_tokens,
                }
                if used_web_plugin:
                    req_json["plugins"] = [{"id": "web", "max_results": web_max_results}]
                started_at = time.monotonic()
                resp = requests.post(
                    or_url,
                    headers=or_headers,
                    json=req_json,
                    timeout=45 if used_web_plugin else 30,
                )
                if resp.status_code in (400, 404) and auto_selected and chosen_model != "openrouter/auto":
                    invalidate_openrouter_model_cache()
                    chosen_model = "openrouter/auto"
                    req_json["model"] = chosen_model
                    resp = requests.post(
                        or_url,
                        headers=or_headers,
                        json=req_json,
                        timeout=45 if used_web_plugin else 30,
                    )
                if resp.status_code in (400, 404) and used_web_plugin:
                    used_web_plugin = False
                    req_json.pop("plugins", None)
                    resp = requests.post(
                        or_url,
                        headers=or_headers,
                        json=req_json,
                        timeout=30,
                    )
                if resp.status_code != 200:
                    settle_openrouter_spend(self.ctx.conn, reservation_id, 0, 0, 0.0, model=chosen_model)
                    settled = True
                    self._send_json(
                        502,
                        format_error(
                            "OPENROUTER_UPSTREAM_ERROR",
                            f"OpenRouter returned HTTP {resp.status_code}.",
                            "Verify your OpenRouter API key and model selection.",
                        ),
                    )
                    return
                payload = resp.json() if resp.content else {}
                choices = payload.get("choices") or []
                text = ""
                if choices and isinstance(choices[0], dict):
                    msg = choices[0].get("message") or {}
                    text = str(msg.get("content") or "").strip()
                if not text:
                    settle_openrouter_spend(self.ctx.conn, reservation_id, 0, 0, 0.0, model=chosen_model)
                    settled = True
                    self._send_json(
                        502,
                        format_error("OPENROUTER_EMPTY", "OpenRouter returned an empty completion.", "Retry your search query."),
                    )
                    return
                model_used = str(payload.get("model") or chosen_model).strip() or chosen_model
                citations = extract_openrouter_citations(payload)
                usage_obj = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
                prompt_tokens = int(usage_obj.get("prompt_tokens") or est_prompt_tokens)
                completion_tokens = int(usage_obj.get("completion_tokens") or max(1, len(text) // 4))
                used_prompt_rate, used_completion_rate = get_openrouter_model_rates(model_used, resolved_meta)
                est_usd = estimate_openrouter_call_cost_usd(
                    prompt_tokens,
                    completion_tokens,
                    prompt_per_m=used_prompt_rate,
                    completion_per_m=used_completion_rate,
                    web_search_results=(web_max_results if used_web_plugin else 0),
                    model=model_used,
                    catalog_meta=resolved_meta,
                )
                final_usd = est_usd
                cost_source = "estimated"
                reported_cost = usage_obj.get("cost")
                if reported_cost is not None and reported_cost != "":
                    try:
                        c_val = float(reported_cost)
                        if c_val >= 0 and c_val == c_val and c_val != float("inf"):
                            final_usd = round(c_val, 6)
                            cost_source = "openrouter"
                    except (TypeError, ValueError):
                        pass
                latency_ms = max(1, int((time.monotonic() - started_at) * 1000))
                settle_openrouter_spend(self.ctx.conn, reservation_id, prompt_tokens, completion_tokens, final_usd, model=model_used)
                settled = True
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "text": text,
                        "model_used": model_used,
                        "auto_selected": auto_selected,
                        "web_search_used": used_web_plugin,
                        "citations": citations,
                        "estimated_cost_usd": round(final_usd, 6),
                        "cost_source": cost_source,
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "total_tokens": prompt_tokens + completion_tokens,
                        "latency_ms": latency_ms,
                        "via": "openrouter_public",
                    },
                )
            except Exception as exc:
                self._send_json(
                    502,
                    format_error("OPENROUTER_FAILED", f"OpenRouter request failed: {exc}", "Check network connectivity and OpenRouter API key."),
                )
            finally:
                if not settled:
                    settle_openrouter_spend(self.ctx.conn, reservation_id, 0, 0, 0.0, model=chosen_model)
            return

        if path == "/api/items":
            saved = create_item(
                self.ctx.conn,
                uid,
                item_type=str(body.get("item_type") or "alert"),
                title=str(body.get("title") or "Alert Item"),
                summary=str(body.get("summary") or ""),
                tag=str(body.get("tag") or ""),
                source_url=str(body.get("source_url") or ""),
                metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else {},
                item_id=body.get("id"),
            )
            self._send_json(200, {"ok": True, "item": saved, "url": build_item_url(saved["id"], self.ctx.config.tailscale_base_url)})
            return

        if path == "/api/threads":
            try:
                saved = upsert_thread(
                    self.ctx.conn,
                    uid,
                    title=str(body.get("title") or "Research Thread"),
                    messages=body.get("messages") if isinstance(body.get("messages"), list) else [],
                    thread_id=body.get("id"),
                    focus_mode=str(body.get("focus_mode") or body.get("focusMode") or "web"),
                    updated_at_ms=body.get("updatedAt") if body.get("updatedAt") is not None else body.get("updated_at"),
                )
                self._send_json(200, {"ok": True, "thread": saved})
            except PermissionError as exc:
                self._send_json(403, format_error("FORBIDDEN_THREAD", str(exc), "Create your own thread ID."))
            return

        if path == "/api/notes":
            try:
                saved = upsert_note(
                    self.ctx.conn,
                    uid,
                    title=str(body.get("title") or "Note"),
                    content=str(body.get("content") or ""),
                    tags=body.get("tags") if isinstance(body.get("tags"), list) else [],
                    note_id=body.get("id"),
                )
                self._send_json(200, {"ok": True, "note": saved})
            except PermissionError as exc:
                self._send_json(403, format_error("FORBIDDEN_NOTE", str(exc), "Create your own note ID."))
            return

        if path == "/api/gmail/sync":
            res = sync_user_gmail(self.ctx.conn, self.ctx.crypto, self.ctx.config, uid, self.ctx.ollama)
            self._send_json(200 if res.get("ok") else 400, res)
            return
        if path == "/api/holdings":
            try:
                saved = upsert_holding(
                    self.ctx.conn,
                    uid,
                    asset_type=str(body.get("asset_type") or ""),
                    symbol_or_name=str(body.get("symbol_or_name") or ""),
                    quantity=float(body.get("quantity") or 0.0),
                    cost_basis=float(body.get("cost_basis") or 0.0),
                    currency=str(body.get("currency") or "USD"),
                    account_label=str(body.get("account_label") or ""),
                    notes=str(body.get("notes") or ""),
                    price_source=str(body.get("price_source") or "user_entered"),
                    price_timestamp=body.get("price_timestamp"),
                    holding_id=body.get("id"),
                )
                self._send_json(200, {"ok": True, "holding": saved})
            except (ValueError, PermissionError) as exc:
                self._send_json(400, format_error("HOLDING_INVALID", str(exc), "Provide valid asset_type, symbol_or_name, and price_source."))
            return
        if path == "/api/advisor/news":
            res = fetch_public_news_cards(self.ctx.conn, topics=body.get("topics"))
            self._send_json(200, res)
            return
        if path == "/api/advisor/run":
            res = generate_research_ideas(self.ctx.conn, self.ctx.config, uid, self.ctx.ollama)
            self._send_json(200 if res.get("ok") else 400, res)
            return
        if path == "/api/scorecard":
            try:
                entry = record_call(
                    self.ctx.conn,
                    uid,
                    asset=str(body.get("asset") or ""),
                    action=str(body.get("action") or ""),
                    price_at_call=float(body.get("price_at_call") or 0.0),
                    price_source=str(body.get("price_source") or ""),
                    price_timestamp=str(body.get("price_timestamp") or ""),
                    reasoning=str(body.get("reasoning") or ""),
                    source_links=body.get("source_links") if isinstance(body.get("source_links"), list) else [],
                    spy_price_at_call=body.get("spy_price_at_call"),
                    position_size_usd=body.get("position_size_usd"),
                    created_at=body.get("created_at"),
                )
                self._send_json(200, {"ok": True, "entry": entry})
            except ValueError as exc:
                self._send_json(400, format_error("SCORECARD_INVALID", str(exc), "Provide valid action, sourced price, timestamp, reasoning, and source links."))
            return
        if path == "/api/scorecard/evaluate":
            self._send_json(200, evaluate_due_calls(self.ctx.conn, uid))
            return
        if path == "/api/scorecard/monthly-summary":
            self._send_json(200, send_monthly_scorecard_summary(self.ctx.conn, self.ctx.config, uid))
            return
        if path == "/api/markets/run":
            job = str(body.get("job") or "intraday_scan")
            worker = MarketsWorker(self.ctx.conn, self.ctx.config, ollama=self.ctx.ollama)
            res = worker.run_job(job_name=job, user_id=uid, force_non_trading=bool(body.get("force", True)))
            self._send_json(200 if res.get("ok") else 400, res)
            return
        if path == "/api/markets/feedback":
            try:
                saved = record_human_feedback(
                    self.ctx.conn,
                    event_id=str(body.get("event_id") or ""),
                    user_id=uid,
                    human_action=str(body.get("human_action") or ""),
                    useful_flag=bool(body.get("useful_flag")),
                    changed_my_mind=bool(body.get("changed_my_mind", False)),
                    scorecard_id=str(body.get("scorecard_id") or ""),
                )
                self._send_json(200, {"ok": True, "feedback": saved})
            except Exception as exc:
                self._send_json(400, format_error("MARKETS_FEEDBACK_INVALID", str(exc), "Provide valid event_id and human_action."))
            return
        if path == "/api/markets/backtest":
            sym = str(body.get("symbol") or "").strip().upper()
            rule = str(body.get("rule_name") or "value_drawdown_watch")
            horizon = int(body.get("horizon_days") or 30)
            worker = MarketsWorker(self.ctx.conn, self.ctx.config, ollama=self.ctx.ollama)
            bars = body.get("bars") if isinstance(body.get("bars"), list) else worker.prices.fetch_history(sym).bars
            spy_bars = body.get("spy_bars") if isinstance(body.get("spy_bars"), list) else worker.prices.fetch_history("SPY").bars
            res = backtest_rule(sym, bars, spy_bars, rule_name=rule, horizon_days=horizon)
            self._send_json(200 if res.get("ok") else 400, res)
            return
        if path == "/api/markets/watchlist":
            try:
                saved = upsert_watchlist_ticker(
                    self.ctx.config.markets_watchlist_path,
                    symbol=str(body.get("symbol") or ""),
                    peers=body.get("peers"),
                    cik=str(body.get("cik") or ""),
                    earnings_date=str(body.get("earnings_date") or ""),
                    notes=str(body.get("notes") or ""),
                )
                self._send_json(200, {"ok": True, **saved})
            except ValueError as exc:
                self._send_json(400, format_error("MARKETS_WATCHLIST_INVALID", str(exc), "Provide a valid ticker symbol."))
            return

        if path == "/api/alerts/test":
            settings = get_user_settings(self.ctx.conn, uid)
            webhook = str(body.get("webhook_url") or settings.get("discord_webhook_url") or self.ctx.config.discord_webhook_url or "").strip()
            test_item = create_item(
                self.ctx.conn,
                uid,
                item_type="test_alert",
                title="Cortex Discord Alert Test",
                summary="Test notification verifying Tailscale deep links and tag filtering.",
                tag="needs-reply",
                source_url="",
            )
            res = send_discord_alert(
                webhook_url=webhook,
                item_id=test_item["id"],
                title=test_item["title"],
                summary=test_item["summary"],
                tag=test_item["tag"],
                base_url=self.ctx.config.tailscale_base_url,
                sender="system@cortex.local",
            )
            log_action(
                self.ctx.conn,
                uid,
                uid,
                "discord_alert",
                "sent" if res.get("sent") else "failed",
                res.get("error") or f"Sent test alert -> /items/{test_item['id']}",
            )
            self._send_json(200 if res.get("ok") else 400, res)
            return

        if path == "/api/logs/ask":
            q = str(body.get("question") or "")
            self._send_json(200, answer_log_question(self.ctx.conn, uid, q))
            return
        if path == "/api/onboarding/complete":
            with _DB_LOCK:
                self.ctx.conn.execute("UPDATE users SET onboarded = 1 WHERE user_id = ?", (uid,))
                self.ctx.conn.commit()
            log_action(self.ctx.conn, uid, uid, "onboarding_complete", "success", "Completed first-run onboarding walkthrough.")
            self._send_json(200, {"ok": True, "onboarded": True, "user_id": uid})
            return
        if path == "/api/vault/reindex":
            vdir = Path(str(body.get("vault_dir"))).expanduser().resolve() if body.get("vault_dir") else resolve_user_vault_dir(self.ctx.conn, uid, self.ctx.config.vault_dir)
            res = reindex_vault(self.ctx.conn, uid, vdir, ollama=self.ctx.ollama, embed_model=self.ctx.config.ollama_embed_model)
            self._send_json(200, res)
            return
        if path == "/api/vault/query":
            q = str(body.get("question") or "").strip()
            if not q:
                self._send_json(400, format_error("EMPTY_QUESTION", "Question cannot be empty.", "Enter a question about your vault documents."))
                return
            vdir = Path(str(body.get("vault_dir"))).expanduser().resolve() if body.get("vault_dir") else resolve_user_vault_dir(self.ctx.conn, uid, self.ctx.config.vault_dir)
            res = query_vault(
                self.ctx.conn,
                uid,
                q,
                ollama=self.ctx.ollama,
                vault_dir=vdir,
                embed_model=self.ctx.config.ollama_embed_model,
                allow_cloud_fallback=bool(body.get("allow_cloud_fallback", False)),
            )
            self._send_json(200 if res.get("ok") else 503, res)
            return

        self._send_json(404, format_error("UNKNOWN_ROUTE", f"Unknown API endpoint: {path}", "Check the API route."))

    def do_PUT(self) -> None:
        if not self._reject_unless_tailscale_or_loopback():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        user = self._require_user(bucket="api_put")
        if not user:
            return
        uid = user["user_id"]
        body = self._read_json_body()

        if path == "/api/settings":
            updated = update_user_settings(self.ctx.conn, uid, body)
            if body.get("ollama_model"):
                save_install_settings(self.ctx.config.install_settings_path, {"ollama_model": str(body["ollama_model"]).strip()})
                self.ctx.ollama.default_model = str(body["ollama_model"]).strip()
            log_action(self.ctx.conn, uid, uid, "settings_update", "success", "Updated local assistant settings.", details=body)
            self._send_json(200, {"ok": True, "settings": updated})
            return

        if path == "/api/gmail/schedule":
            interval = int(body.get("gmail_interval_min") or 15)
            self._send_json(200, set_gmail_schedule(self.ctx.conn, uid, interval))
            return

        self._send_json(404, format_error("UNKNOWN_ROUTE", f"Unknown API endpoint: {path}", "Check the API route."))

    def do_DELETE(self) -> None:
        if not self._reject_unless_tailscale_or_loopback():
            return
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/auth/firebase-config":
            install_data = load_install_settings(self.ctx.config.install_settings_path)
            if "firebase_web_config" in install_data:
                install_data.pop("firebase_web_config", None)
                self.ctx.config.install_settings_path.parent.mkdir(parents=True, exist_ok=True)
                self.ctx.config.install_settings_path.write_text(json.dumps(install_data, indent=2), encoding="utf-8")
            self._send_json(
                200,
                {"ok": True, "configured": False},
                extra_headers={
                    "Set-Cookie": f"{SESSION_COOKIE_NAME}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0",
                },
            )
            return

        if path.startswith("/api/admin/invites/"):
            admin = self._require_admin()
            if not admin:
                return
            email = unquote(path.split("/api/admin/invites/", 1)[1].strip("/"))
            ok = revoke_invite(self.ctx.conn, email)
            self._send_json(200 if ok else 404, {"ok": ok, "revoked": ok, "email": email})
            return

        if path.startswith("/api/admin/users/"):
            admin = self._require_admin()
            if not admin:
                return
            target_uid = unquote(path.split("/api/admin/users/", 1)[1].strip("/"))
            res = remove_user_and_access(self.ctx.conn, target_uid)
            self._send_json(200, res)
            return

        user = self._require_user(bucket="api_delete")
        if not user:
            return
        uid = user["user_id"]

        if path.startswith("/api/threads/"):
            tid = path.split("/api/threads/", 1)[1]
            ok = delete_thread(self.ctx.conn, uid, tid)
            self._send_json(200 if ok else 404, {"ok": ok, "deleted": ok})
            return
        if path.startswith("/api/notes/"):
            nid = path.split("/api/notes/", 1)[1]
            ok = delete_note(self.ctx.conn, uid, nid)
            self._send_json(200 if ok else 404, {"ok": ok, "deleted": ok})
            return
        if path.startswith("/api/holdings/"):
            hid = path.split("/api/holdings/", 1)[1]
            ok = delete_holding(self.ctx.conn, uid, hid)
            self._send_json(200 if ok else 404, {"ok": ok, "deleted": ok})
            return
        if path.startswith("/api/markets/watchlist/"):
            sym = unquote(path.split("/api/markets/watchlist/", 1)[1])
            removed, wl = remove_watchlist_ticker(self.ctx.config.markets_watchlist_path, sym)
            self._send_json(200 if removed else 404, {"ok": removed, "deleted": removed, "watchlist": wl})
            return
        if path == "/api/data/all":
            self._send_json(200, delete_user_data(self.ctx.conn, uid))
            return

        self._send_json(404, format_error("UNKNOWN_ROUTE", f"Unknown API endpoint: {path}", "Check the API route."))


class CortexHTTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, server_address: tuple[str, int], ctx: ServerContext):
        self.ctx = ctx
        super().__init__(server_address, CortexRequestHandler)


def start_server(host: str | None = None, port: int | None = None, config: AppConfig | None = None) -> tuple[CortexHTTPServer, ServerContext, threading.Thread]:
    cfg = config or AppConfig.from_env()
    bind_host = validate_bind_host(host or cfg.host, allow_unsafe_bind=cfg.allow_unsafe_bind)
    bind_port = cfg.port if port is None else port
    ctx = ServerContext(cfg)
    srv = CortexHTTPServer((bind_host, bind_port), ctx)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, ctx, t


def main() -> None:
    cfg = AppConfig.from_env()
    srv, ctx, _thread = start_server(config=cfg)
    ctx.gmail_scheduler.start(poll_seconds=60.0)
    actual_host, actual_port = srv.server_address
    companion_srv: CortexHTTPServer | None = None
    if is_tailscale_ip(actual_host):
        try:
            companion_srv = CortexHTTPServer(("127.0.0.1", actual_port), ctx)
            threading.Thread(target=companion_srv.serve_forever, daemon=True).start()
        except OSError as exc:
            print(f"[Cortex Private Assistant] Companion loopback listener skipped: {exc}")

    print(f"[Cortex Private Assistant] Listening on http://{actual_host}:{actual_port}")
    if companion_srv is not None:
        print(f"[Cortex Private Assistant] Loopback listener active on http://127.0.0.1:{actual_port} (Gmail OAuth & local access)")
    print(f"[Cortex Private Assistant] Local DB: {cfg.db_path}")
    print(f"[Cortex Private Assistant] Local Ollama: {cfg.ollama_base_url} (default model: {cfg.ollama_default_model})")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        print("\n[Cortex Private Assistant] Shutting down...")
    finally:
        if companion_srv is not None:
            companion_srv.shutdown()
            companion_srv.server_close()
        srv.shutdown()
        srv.server_close()
        ctx.close()


if __name__ == "__main__":
    main()
