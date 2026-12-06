"""Cortex Core MCP server: read-only deterministic evidence & local-only vault tools."""

from __future__ import annotations

import re
import sqlite3
import time
from datetime import date
from types import SimpleNamespace
from typing import Any, Callable

from private_assistant.config import AppConfig
from private_assistant.db import get_connection, init_db, utc_now_iso
from private_assistant.health import collect_health
from private_assistant.markets.backtest import backtest_rule
from private_assistant.markets.fred_macro import fetch_fred_macro_snapshot
from private_assistant.markets.http_client import MarketsHttpClient
from private_assistant.markets.indicators import compute_snapshot_metrics, load_watchlist
from private_assistant.markets.prices import PriceProvider
from private_assistant.markets.sec_edgar import SecThrottle, build_sec_headers, fetch_sec_fundamentals, normalize_cik
from private_assistant.markets.worker import get_latest_digest
from private_assistant.network import is_loopback_ip
from private_assistant.ollama_client import OllamaClient
from private_assistant.vault_rag import query_vault, resolve_user_vault_dir


MCP_TOOL_NAMES: tuple[str, ...] = (
    "get_health",
    "get_verified_snapshot",
    "get_markets_digest",
    "run_backtest",
    "query_local_vault",
)
SUPPORTED_BACKTEST_RULES: frozenset[str] = frozenset({
    "trend_or_volume_anomaly",
    "value_drawdown_watch",
})
LOCAL_MCP_TRANSPORTS: frozenset[str] = frozenset({"stdio", "local", "inprocess"})
VALID_CONFIDENCE_LEVELS: frozenset[str] = frozenset({"high", "medium", "low", "none"})
_TICKER_RE = re.compile(r"^[A-Z0-9.\-^]{1,12}$")


def build_tool_envelope(
    *,
    ok: bool,
    tool: str,
    data: Any,
    source: str,
    as_of: str | None,
    confidence: str,
    missing_reason: str | None = None,
    code: str = "OK",
) -> dict[str, Any]:
    """Return a strictly typed MCP tool response envelope without fabricating missing data."""
    conf = (confidence or "none").strip().lower()
    if conf not in VALID_CONFIDENCE_LEVELS:
        conf = "none"
    return {
        "ok": bool(ok),
        "tool": str(tool),
        "data": data,
        "source": str(source),
        "as_of": as_of if as_of else None,
        "confidence": conf,
        "missing_reason": missing_reason if missing_reason else None,
        "code": str(code),
    }


def is_local_mcp_caller(caller_host: str | None, transport: str | None) -> bool:
    """Return True only when both caller host is loopback and transport is local-only."""
    clean_host = (caller_host or "").strip()
    clean_transport = (transport or "").strip().lower()
    if not clean_host or clean_transport not in LOCAL_MCP_TRANSPORTS:
        return False
    return is_loopback_ip(clean_host)


def _normalize_ticker(ticker: str | None) -> str:
    clean = (ticker or "").strip().upper()
    if not clean or not _TICKER_RE.fullmatch(clean):
        return ""
    return clean


def _parse_iso_date(raw: str | None) -> date | None:
    clean = (raw or "").strip()
    if not clean or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", clean):
        return None
    try:
        return date.fromisoformat(clean)
    except ValueError:
        return None


def _snapshot_confidence(is_stale: bool, has_missing: bool) -> str:
    if not is_stale and not has_missing:
        return "high"
    if is_stale and has_missing:
        return "low"
    return "medium"


class CortexCoreMCP:
    """Read-only Cortex evidence and local-only vault service behind the MCP_ENABLED kill switch."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        config: AppConfig,
        *,
        ollama: OllamaClient | None = None,
        http_client: MarketsHttpClient | None = None,
        price_provider: PriceProvider | None = None,
        sec_fetcher: Callable[..., dict[str, Any]] | None = None,
        companyfacts_fetcher: Callable[..., dict[str, Any] | None] | None = None,
        fred_fetcher: Callable[..., dict[str, Any]] | None = None,
        health_collector: Callable[[Any], dict[str, Any]] | None = None,
        vault_querier: Callable[..., dict[str, Any]] | None = None,
        default_user_id: str = "",
        caller_host: str = "127.0.0.1",
        transport: str = "stdio",
        started_at_epoch: float | None = None,
    ):
        self.conn = conn
        self.config = config
        self._ollama = ollama
        self._http_client = http_client
        self._price_provider = price_provider
        self._sec_fetcher = sec_fetcher or fetch_sec_fundamentals
        self._companyfacts_fetcher = companyfacts_fetcher
        self._fred_fetcher = fred_fetcher or fetch_fred_macro_snapshot
        self._health_collector = health_collector or collect_health
        self._vault_querier = vault_querier or query_vault
        self.default_user_id = (default_user_id or "").strip()
        self.caller_host = (caller_host or "").strip()
        self.transport = (transport or "").strip().lower()
        self._started_at_epoch = float(started_at_epoch) if started_at_epoch is not None else time.time()

    def _get_ollama(self) -> OllamaClient:
        if self._ollama is None:
            self._ollama = OllamaClient(
                base_url=self.config.ollama_base_url,
                default_model=self.config.ollama_default_model,
            )
        return self._ollama

    def _get_http_client(self) -> MarketsHttpClient:
        if self._http_client is None:
            self._http_client = MarketsHttpClient(
                self.conn,
                max_calls_per_run=self.config.markets_max_calls_per_run,
                max_calls_per_day=self.config.markets_max_calls_per_day,
            )
        return self._http_client

    def _get_price_provider(self) -> PriceProvider:
        if self._price_provider is None:
            self._price_provider = PriceProvider(self._get_http_client())
        return self._price_provider

    def _kill_switch_envelope(self, tool_name: str) -> dict[str, Any] | None:
        if bool(getattr(self.config, "mcp_enabled", False)):
            return None
        return build_tool_envelope(
            ok=False,
            tool=tool_name,
            data=None,
            source="cortex.mcp.kill_switch",
            as_of=utc_now_iso(),
            confidence="none",
            missing_reason="Cortex Core MCP is disabled (MCP_ENABLED=false). Set MCP_ENABLED=true in local .env to enable.",
            code="MCP_DISABLED",
        )

    def _resolve_watchlist_cik(self, sym: str) -> str:
        wl_path = getattr(self.config, "markets_watchlist_path", None)
        if not wl_path:
            return ""
        try:
            wl = load_watchlist(wl_path)
        except Exception:
            return ""
        for entry in wl.get("tickers") or []:
            if str(entry.get("symbol") or "").strip().upper() == sym:
                return str(entry.get("cik") or "").strip()
        return ""

    def _resolve_user_id(self) -> str:
        if self.default_user_id:
            return self.default_user_id
        try:
            row = self.conn.execute("SELECT user_id FROM users ORDER BY created_at ASC LIMIT 1").fetchone()
            if row and row["user_id"]:
                return str(row["user_id"])
        except Exception:
            pass
        return "local-user"

    def get_health(self) -> dict[str, Any]:
        """Return non-sensitive Cortex runtime, Ollama, SQLite, Markets, and MCP status."""
        disabled = self._kill_switch_envelope("get_health")
        if disabled is not None:
            return disabled

        ctx = SimpleNamespace(
            config=self.config,
            conn=self.conn,
            ollama=self._get_ollama(),
            started_at_epoch=self._started_at_epoch,
        )
        try:
            payload = dict(self._health_collector(ctx))
        except Exception as exc:
            return build_tool_envelope(
                ok=False,
                tool="get_health",
                data=None,
                source="cortex.health.collect_health",
                as_of=utc_now_iso(),
                confidence="none",
                missing_reason=f"Health collection failed: {exc}",
                code="UPSTREAM_ERROR",
            )

        payload["mcp"] = {
            "enabled": bool(getattr(self.config, "mcp_enabled", False)),
            "tools": list(MCP_TOOL_NAMES),
            "vault_local_only": True,
        }
        return build_tool_envelope(
            ok=True,
            tool="get_health",
            data=payload,
            source="cortex.health.collect_health",
            as_of=str(payload.get("timestamp_utc") or utc_now_iso()),
            confidence="high",
            missing_reason=None,
            code="OK",
        )

    def _fetch_optional_fundamentals(self, cik: str, missing_parts: list[str], sources: list[str]) -> dict[str, Any] | None:
        sec_email = (getattr(self.config, "sec_user_agent_email", "") or "").strip()
        if not cik:
            missing_parts.append("fundamentals unavailable (ticker has no CIK mapped in watchlist)")
            return None
        if not sec_email:
            missing_parts.append("fundamentals unavailable (SEC_USER_AGENT_EMAIL not configured)")
            return None
        try:
            res = self._sec_fetcher(self._get_http_client(), cik, sec_email)
        except Exception as exc:
            missing_parts.append(f"fundamentals unavailable ({exc})")
            return None
        if not isinstance(res, dict) or not res.get("ok"):
            reason = (res or {}).get("error") if isinstance(res, dict) else "SEC fetch failed"
            missing_parts.append(f"fundamentals unavailable ({reason})")
            return None
        sources.append("SEC EDGAR XBRL")
        return {
            "cik": res.get("cik"),
            "latest_filed_at": res.get("latest_filed_at") or None,
            "ocf_ttm": res.get("ocf_ttm"),
            "capex_ttm": res.get("capex_ttm"),
            "fcf_ttm": res.get("fcf_ttm"),
            "net_income": res.get("net_income"),
            "stockholders_equity": res.get("stockholders_equity"),
            "roe_pct": res.get("roe_pct"),
            "operating_margin_pct": res.get("operating_margin_pct"),
            "debt_to_equity": res.get("debt_to_equity"),
            "source_url": res.get("source_url"),
        }

    def _fetch_optional_macro(self, missing_parts: list[str], sources: list[str]) -> dict[str, Any] | None:
        fred_key = (getattr(self.config, "fred_api_key", "") or "").strip()
        if not fred_key:
            missing_parts.append("macro unavailable (FRED_API_KEY not configured)")
            return None
        try:
            res = self._fred_fetcher(self._get_http_client(), fred_key)
        except Exception as exc:
            missing_parts.append(f"macro unavailable ({exc})")
            return None
        if not isinstance(res, dict) or not res.get("ok"):
            reason = (res or {}).get("error") if isinstance(res, dict) else "FRED fetch failed"
            missing_parts.append(f"macro unavailable ({reason})")
            return None
        sources.append("FRED API")
        return {
            "as_of_date": res.get("as_of_date") or None,
            "t10y2y_flipped": res.get("t10y2y_flipped"),
            "yield_10y_weekly_jump_bps": res.get("yield_10y_weekly_jump_bps"),
            "series": res.get("series") or {},
            "source_url": res.get("source_url"),
        }

    def get_verified_snapshot(self, ticker: str) -> dict[str, Any]:
        """Return verified EoD price, indicators, optional SEC fundamentals and FRED macro with honest nulls."""
        disabled = self._kill_switch_envelope("get_verified_snapshot")
        if disabled is not None:
            return disabled

        sym = _normalize_ticker(ticker)
        if not sym:
            return build_tool_envelope(
                ok=False,
                tool="get_verified_snapshot",
                data=None,
                source="cortex.mcp.validation",
                as_of=None,
                confidence="none",
                missing_reason=f"Invalid ticker symbol `{ticker}`.",
                code="INVALID_INPUT",
            )

        series = self._get_price_provider().fetch_history(sym, range_str="1y")
        if not series.bars:
            return build_tool_envelope(
                ok=False,
                tool="get_verified_snapshot",
                data={"ticker": sym, "price": None, "indicators": None, "fundamentals": None, "macro": None},
                source=series.price_source or "cortex.markets.prices",
                as_of=series.price_timestamp or None,
                confidence="none",
                missing_reason=series.error or f"No EoD price bars available for {sym}.",
                code="UPSTREAM_ERROR",
            )

        indicators = compute_snapshot_metrics(series.bars)
        missing_parts: list[str] = []
        sources: list[str] = [series.price_source]
        if series.is_stale:
            missing_parts.append(f"price series is stale (latest bar {series.price_timestamp or 'unknown'})")

        cik = self._resolve_watchlist_cik(sym)
        fundamentals = self._fetch_optional_fundamentals(cik, missing_parts, sources)
        macro = self._fetch_optional_macro(missing_parts, sources)

        data = {
            "ticker": sym,
            "price": {
                "latest_close": series.latest_close,
                "bar_count": len(series.bars),
                "price_source": series.price_source,
                "source_url": series.source_url,
                "price_timestamp": series.price_timestamp or None,
                "is_delayed": bool(series.is_delayed),
                "is_stale": bool(series.is_stale),
            },
            "indicators": indicators,
            "fundamentals": fundamentals,
            "macro": macro,
        }
        has_missing = bool(missing_parts)
        return build_tool_envelope(
            ok=True,
            tool="get_verified_snapshot",
            data=data,
            source="; ".join(sources),
            as_of=series.price_timestamp or None,
            confidence=_snapshot_confidence(bool(series.is_stale), has_missing),
            missing_reason="; ".join(missing_parts) if missing_parts else None,
            code="PARTIAL_DATA" if has_missing else "OK",
        )

    def get_markets_digest(self, date: str | None = None) -> dict[str, Any]:
        """Return the daily Markets digest for an explicit YYYY-MM-DD (ET) date or latest digest."""
        disabled = self._kill_switch_envelope("get_markets_digest")
        if disabled is not None:
            return disabled

        clean_date = (date or "").strip()
        if clean_date and _parse_iso_date(clean_date) is None:
            return build_tool_envelope(
                ok=False,
                tool="get_markets_digest",
                data=None,
                source="cortex.mcp.validation",
                as_of=None,
                confidence="none",
                missing_reason=f"Invalid date `{date}`; expected YYYY-MM-DD.",
                code="INVALID_INPUT",
            )

        digest = get_latest_digest(self.conn, day_et=clean_date or None)
        if not digest:
            target_label = clean_date or "latest date"
            return build_tool_envelope(
                ok=False,
                tool="get_markets_digest",
                data=None,
                source="sqlite:markets_digests",
                as_of=clean_date or None,
                confidence="none",
                missing_reason=f"No markets digest found for {target_label}.",
                code="NOT_FOUND",
            )

        return build_tool_envelope(
            ok=True,
            tool="get_markets_digest",
            data=digest,
            source="sqlite:markets_digests",
            as_of=str(digest.get("created_at") or digest.get("day_et") or "") or None,
            confidence="high",
            missing_reason=None,
            code="OK",
        )

    def _fetch_companyfacts_for_backtest(self, cik: str) -> tuple[dict[str, Any] | None, str | None]:
        sec_email = (getattr(self.config, "sec_user_agent_email", "") or "").strip()
        if not cik:
            return None, "value_drawdown_watch backtest requires a SEC CIK mapped in watchlist."
        if not sec_email:
            return None, "value_drawdown_watch backtest requires SEC_USER_AGENT_EMAIL in .env."
        if self._companyfacts_fetcher is not None:
            try:
                raw = self._companyfacts_fetcher(self._get_http_client(), cik, sec_email)
            except Exception as exc:
                return None, f"SEC companyfacts fetch failed: {exc}"
            if not isinstance(raw, dict) or not raw:
                return None, "SEC companyfacts unavailable for requested ticker."
            return raw, None
        try:
            headers = build_sec_headers(sec_email)
            norm_cik = normalize_cik(cik)
            SecThrottle().wait()
            resp = self._get_http_client().get(
                f"https://data.sec.gov/api/xbrl/companyfacts/CIK{norm_cik}.json",
                headers=headers,
                provider="sec_edgar",
                purpose="sec_companyfacts_backtest",
            )
            if int(getattr(resp, "status_code", 0) or 0) != 200:
                return None, f"SEC companyfacts returned HTTP {getattr(resp, 'status_code', 0)}."
            parsed = resp.json() if callable(getattr(resp, "json", None)) else {}
            if not isinstance(parsed, dict) or not parsed:
                return None, "SEC companyfacts payload empty."
            return parsed, None
        except Exception as exc:
            return None, f"SEC companyfacts fetch failed: {exc}"

    def run_backtest(self, rule: str, ticker: str, start: str, end: str) -> dict[str, Any]:
        """Run an anti-look-ahead historical rule backtest vs SPY across [start, end]."""
        disabled = self._kill_switch_envelope("run_backtest")
        if disabled is not None:
            return disabled

        rule_clean = (rule or "").strip()
        if rule_clean not in SUPPORTED_BACKTEST_RULES:
            return build_tool_envelope(
                ok=False,
                tool="run_backtest",
                data=None,
                source="cortex.mcp.validation",
                as_of=None,
                confidence="none",
                missing_reason=f"Unsupported rule `{rule}`. Allowed: {', '.join(sorted(SUPPORTED_BACKTEST_RULES))}.",
                code="INVALID_INPUT",
            )

        sym = _normalize_ticker(ticker)
        start_d = _parse_iso_date(start)
        end_d = _parse_iso_date(end)
        if not sym or start_d is None or end_d is None or start_d > end_d:
            return build_tool_envelope(
                ok=False,
                tool="run_backtest",
                data=None,
                source="cortex.mcp.validation",
                as_of=None,
                confidence="none",
                missing_reason="Invalid ticker or date range; provide valid ticker and YYYY-MM-DD start <= end.",
                code="INVALID_INPUT",
            )

        start_s, end_s = start_d.isoformat(), end_d.isoformat()
        cik = ""
        companyfacts: dict[str, Any] | None = None
        if rule_clean == "value_drawdown_watch":
            cik = self._resolve_watchlist_cik(sym)
            companyfacts, cf_err = self._fetch_companyfacts_for_backtest(cik)
            if companyfacts is None:
                return build_tool_envelope(
                    ok=False,
                    tool="run_backtest",
                    data=None,
                    source="SEC EDGAR XBRL",
                    as_of=end_s,
                    confidence="none",
                    missing_reason=cf_err or "SEC fundamentals unavailable for value_drawdown_watch backtest.",
                    code="PARTIAL_DATA",
                )

        provider = self._get_price_provider()
        asset_series = provider.fetch_history(sym, range_str="5y", as_of_date=end_d)
        spy_series = asset_series if sym == "SPY" else provider.fetch_history("SPY", range_str="5y", as_of_date=end_d)
        bars = [b for b in asset_series.bars if start_s <= str(b.get("date") or "") <= end_s]
        spy_bars = [b for b in spy_series.bars if start_s <= str(b.get("date") or "") <= end_s]

        src = f"cortex.markets.backtest ({asset_series.price_source} vs {spy_series.price_source})"
        if not bars:
            return build_tool_envelope(
                ok=False,
                tool="run_backtest",
                data=None,
                source=src,
                as_of=end_s,
                confidence="none",
                missing_reason=asset_series.error or f"No {sym} OHLCV bars available in [{start_s}, {end_s}].",
                code="UPSTREAM_ERROR" if not asset_series.bars else "PARTIAL_DATA",
            )
        if not spy_bars:
            return build_tool_envelope(
                ok=False,
                tool="run_backtest",
                data=None,
                source=src,
                as_of=end_s,
                confidence="none",
                missing_reason=spy_series.error or f"No SPY benchmark bars available in [{start_s}, {end_s}]; cannot compute alpha vs SPY.",
                code="UPSTREAM_ERROR" if not spy_series.bars else "PARTIAL_DATA",
            )

        res = backtest_rule(
            symbol=sym,
            bars=bars,
            spy_bars=spy_bars,
            rule_name=rule_clean,
            companyfacts_json=companyfacts,
            cik=cik,
            cooldown_days=int(getattr(self.config, "markets_cooldown_days", 7)),
        )
        if not res.get("ok"):
            return build_tool_envelope(
                ok=False,
                tool="run_backtest",
                data=None,
                source=src,
                as_of=end_s,
                confidence="none",
                missing_reason=str(res.get("error") or "Insufficient historical bars to execute backtest."),
                code="PARTIAL_DATA",
            )

        res["start_date"] = start_s
        res["end_date"] = end_s
        return build_tool_envelope(
            ok=True,
            tool="run_backtest",
            data=res,
            source=src,
            as_of=end_s,
            confidence="high",
            missing_reason=None,
            code="OK",
        )

    def query_local_vault(
        self,
        query: str,
        *,
        caller_host: str | None = None,
        transport: str | None = None,
    ) -> dict[str, Any]:
        """Query the user's private local Vault RAG offline; refuses any non-local caller or transport."""
        disabled = self._kill_switch_envelope("query_local_vault")
        if disabled is not None:
            return disabled

        eff_host = self.caller_host if caller_host is None else caller_host
        eff_transport = self.transport if transport is None else transport
        if not is_local_mcp_caller(eff_host, eff_transport):
            return build_tool_envelope(
                ok=False,
                tool="query_local_vault",
                data=None,
                source="cortex.vault.local_guard",
                as_of=utc_now_iso(),
                confidence="none",
                missing_reason=(
                    "Refused: query_local_vault is strictly local-only (requires loopback host and local/stdio transport)."
                ),
                code="VAULT_NON_LOCAL_REFUSED",
            )

        q = (query or "").strip()
        if not q:
            return build_tool_envelope(
                ok=False,
                tool="query_local_vault",
                data=None,
                source="cortex.mcp.validation",
                as_of=utc_now_iso(),
                confidence="none",
                missing_reason="Vault query must be a non-empty string.",
                code="INVALID_INPUT",
            )

        try:
            uid = self._resolve_user_id()
            vault_dir = resolve_user_vault_dir(self.conn, uid, self.config.vault_dir)
            res = self._vault_querier(
                conn=self.conn,
                user_id=uid,
                question=q,
                ollama=self._get_ollama(),
                vault_dir=vault_dir,
                embed_model=self.config.ollama_embed_model,
                allow_cloud_fallback=False,
                cloud_fn=None,
            )
        except Exception as exc:
            return build_tool_envelope(
                ok=False,
                tool="query_local_vault",
                data=None,
                source="local_vault_rag (offline Ollama)",
                as_of=utc_now_iso(),
                confidence="none",
                missing_reason=f"Local vault query failed: {exc}",
                code="UPSTREAM_ERROR",
            )
        if not isinstance(res, dict) or not res.get("ok"):
            reason = (res or {}).get("error") if isinstance(res, dict) else "Vault query failed."
            code = str((res or {}).get("code") or "UPSTREAM_ERROR") if isinstance(res, dict) else "UPSTREAM_ERROR"
            return build_tool_envelope(
                ok=False,
                tool="query_local_vault",
                data=None,
                source="local_vault_rag (offline Ollama)",
                as_of=utc_now_iso(),
                confidence="none",
                missing_reason=str(reason),
                code=code,
            )

        if not res.get("found"):
            return build_tool_envelope(
                ok=True,
                tool="query_local_vault",
                data={"found": False, "answer": None, "citations": [], "cloud_blocked": True},
                source="local_vault_rag (offline Ollama)",
                as_of=utc_now_iso(),
                confidence="none",
                missing_reason=str(res.get("answer") or "Not found in your local vault documents."),
                code="NOT_FOUND",
            )

        return build_tool_envelope(
            ok=True,
            tool="query_local_vault",
            data={
                "found": True,
                "answer": res.get("answer"),
                "citations": res.get("citations") or [],
                "model_used": res.get("model_used"),
                "cloud_blocked": True,
            },
            source="local_vault_rag (offline Ollama)",
            as_of=utc_now_iso(),
            confidence="high",
            missing_reason=None,
            code="OK",
        )


def create_mcp_server(service: CortexCoreMCP) -> Any:
    """Create the official MCP SDK server exposing Cortex Core's 5 read-only tools."""
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    read_only = ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=False,
    )
    server = MCPServer(
        name="cortex-core",
        instructions="Read-only deterministic evidence engine and local-only private vault for Cortex.",
    )

    @server.tool(
        name="get_health",
        description="Get non-sensitive Cortex system health, SQLite WAL status, Ollama readiness, Markets quota, and MCP status.",
        annotations=read_only,
        structured_output=True,
    )
    def get_health() -> dict[str, Any]:
        return service.get_health()

    @server.tool(
        name="get_verified_snapshot",
        description="Get verified EoD price bars, deterministic technical indicators, optional SEC EDGAR fundamentals, and FRED macro for a ticker.",
        annotations=read_only,
        structured_output=True,
    )
    def get_verified_snapshot(ticker: str) -> dict[str, Any]:
        return service.get_verified_snapshot(ticker)

    @server.tool(
        name="get_markets_digest",
        description="Get the persisted Markets daily digest for an explicit YYYY-MM-DD (US/Eastern) date or the latest available digest.",
        annotations=read_only,
        structured_output=True,
    )
    def get_markets_digest(date: str = "") -> dict[str, Any]:
        return service.get_markets_digest(date=date or None)

    @server.tool(
        name="run_backtest",
        description="Run a deterministic anti-look-ahead rule backtest vs SPY between start and end (YYYY-MM-DD).",
        annotations=read_only,
        structured_output=True,
    )
    def run_backtest(rule: str, ticker: str, start: str, end: str) -> dict[str, Any]:
        return service.run_backtest(rule=rule, ticker=ticker, start=start, end=end)

    @server.tool(
        name="query_local_vault",
        description="Query the user's private local Vault RAG offline. Strictly refuses non-local callers or non-local transports.",
        annotations=read_only,
        structured_output=True,
    )
    def query_local_vault(query: str) -> dict[str, Any]:
        # Caller locality & transport come exclusively from the server binding, never client args.
        return service.query_local_vault(query=query)

    return server


def main() -> int:
    """CLI entrypoint for local stdio Cortex Core MCP server (fails closed unless MCP_ENABLED=true)."""
    config = AppConfig.from_env()
    if not config.mcp_enabled:
        print("Cortex Core MCP is disabled (MCP_ENABLED=false). Exiting cleanly without starting transport.")
        return 0
    conn = get_connection(config.db_path)
    init_db(conn)
    try:
        service = CortexCoreMCP(conn=conn, config=config, caller_host="127.0.0.1", transport="stdio")
        server = create_mcp_server(service)
        server.run(transport="stdio")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
