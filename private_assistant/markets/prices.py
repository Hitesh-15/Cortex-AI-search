"""Pluggable EoD PriceProvider (Stooq CSV primary + Yahoo Finance Chart fallback) with freshness checks."""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any
from urllib.parse import quote_plus

from private_assistant.markets.http_client import MarketsHttpClient


@dataclass
class PriceSeries:
    symbol: str
    bars: list[dict[str, Any]]
    latest_close: float | None
    price_source: str
    source_url: str
    price_timestamp: str
    is_delayed: bool = True
    is_stale: bool = False
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "bar_count": len(self.bars),
            "latest_close": self.latest_close,
            "price_source": self.price_source,
            "source_url": self.source_url,
            "price_timestamp": self.price_timestamp,
            "is_delayed": self.is_delayed,
            "is_stale": self.is_stale,
            "error": self.error,
        }


def _parse_bar_date(raw: str) -> date | None:
    try:
        return date.fromisoformat(str(raw or "").strip()[:10])
    except Exception:
        return None


def _compute_staleness(bars: list[dict[str, Any]], as_of_date: date | None = None, max_age_days: int = 4) -> bool:
    if not bars:
        return True
    last_d = _parse_bar_date(str(bars[-1].get("date") or ""))
    if last_d is None:
        return True
    ref_d = as_of_date or datetime.now(timezone.utc).date()
    return (ref_d - last_d).days > max_age_days


def _stooq_symbol(symbol: str) -> str:
    clean = (symbol or "").strip().lower()
    if "." in clean or clean.startswith("^"):
        return clean
    return f"{clean}.us"


def _parse_stooq_csv(text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    reader = csv.DictReader(io.StringIO((text or "").strip()))
    for r in reader:
        d_str = (r.get("Date") or "").strip()
        if not d_str or d_str.lower() == "null":
            continue
        try:
            o = float(r["Open"])
            h = float(r["High"])
            l_val = float(r["Low"])
            c = float(r["Close"])
            v = float(r.get("Volume") or 0.0)
        except (TypeError, ValueError, KeyError):
            continue
        if c <= 0:
            continue
        rows.append({"date": d_str, "open": o, "high": h, "low": l_val, "close": c, "volume": v})
    rows.sort(key=lambda b: b["date"])
    return rows


def _parse_yahoo_chart_json(raw_text: str) -> list[dict[str, Any]]:
    data = json.loads(raw_text or "{}")
    result = ((data.get("chart") or {}).get("result") or [None])[0]
    if not isinstance(result, dict):
        return []
    stamps = result.get("timestamp") or []
    quote = (((result.get("indicators") or {}).get("quote") or [{}])[0]) or {}
    opens = quote.get("open") or []
    highs = quote.get("high") or []
    lows = quote.get("low") or []
    closes = quote.get("close") or []
    vols = quote.get("volume") or []
    rows: list[dict[str, Any]] = []
    for idx, ts in enumerate(stamps):
        try:
            c = closes[idx]
            if c is None or float(c) <= 0:
                continue
            dt_str = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
            rows.append(
                {
                    "date": dt_str,
                    "open": float(opens[idx] if idx < len(opens) and opens[idx] is not None else c),
                    "high": float(highs[idx] if idx < len(highs) and highs[idx] is not None else c),
                    "low": float(lows[idx] if idx < len(lows) and lows[idx] is not None else c),
                    "close": float(c),
                    "volume": float(vols[idx] if idx < len(vols) and vols[idx] is not None else 0.0),
                }
            )
        except Exception:
            continue
    rows.sort(key=lambda b: b["date"])
    return rows


class PriceProvider:
    """Stooq CSV primary EoD provider with Yahoo Finance Chart fallback (personal research)."""

    def __init__(self, http_client: MarketsHttpClient, max_age_days: int = 4):
        self.client = http_client
        self.max_age_days = max(1, int(max_age_days))

    def fetch_history(
        self,
        symbol: str,
        range_str: str = "1y",
        as_of_date: date | None = None,
    ) -> PriceSeries:
        sym = (symbol or "").strip().upper()
        if not sym:
            return PriceSeries(symbol="", bars=[], latest_close=None, price_source="none", source_url="", price_timestamp="", is_stale=True, error="Empty symbol")

        # Indexes (e.g. ^VIX) go straight to Yahoo Chart API; US equities/ETFs try Stooq CSV first
        if not sym.startswith("^"):
            stooq_sym = _stooq_symbol(sym)
            stooq_url = f"https://stooq.com/q/d/l/?s={quote_plus(stooq_sym)}&i=d"
            try:
                resp = self.client.get(stooq_url, provider="stooq", purpose="markets_eod_prices")
                if int(getattr(resp, "status_code", 0) or 0) == 200:
                    bars = _parse_stooq_csv(getattr(resp, "text", ""))
                    if as_of_date is not None:
                        cutoff = as_of_date.isoformat()
                        bars = [b for b in bars if b["date"] <= cutoff]
                    if bars:
                        latest = bars[-1]
                        return PriceSeries(
                            symbol=sym,
                            bars=bars,
                            latest_close=float(latest["close"]),
                            price_source="Stooq EoD CSV",
                            source_url=stooq_url,
                            price_timestamp=str(latest["date"]),
                            is_delayed=True,
                            is_stale=_compute_staleness(bars, as_of_date=as_of_date, max_age_days=self.max_age_days),
                        )
            except Exception:
                pass

        yahoo_url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote_plus(sym)}?range={quote_plus(range_str)}&interval=1d"
        try:
            resp = self.client.get(yahoo_url, provider="yahoo_chart", purpose="markets_eod_fallback")
            if int(getattr(resp, "status_code", 0) or 0) == 200:
                bars = _parse_yahoo_chart_json(getattr(resp, "text", ""))
                if as_of_date is not None:
                    cutoff = as_of_date.isoformat()
                    bars = [b for b in bars if b["date"] <= cutoff]
                if bars:
                    latest = bars[-1]
                    return PriceSeries(
                        symbol=sym,
                        bars=bars,
                        latest_close=float(latest["close"]),
                        price_source="Yahoo Finance Chart API (fallback)",
                        source_url=yahoo_url,
                        price_timestamp=str(latest["date"]),
                        is_delayed=True,
                        is_stale=_compute_staleness(bars, as_of_date=as_of_date, max_age_days=self.max_age_days),
                    )
        except Exception as exc:
            return PriceSeries(
                symbol=sym,
                bars=[],
                latest_close=None,
                price_source="unavailable",
                source_url=yahoo_url,
                price_timestamp="",
                is_delayed=True,
                is_stale=True,
                error=str(exc),
            )

        return PriceSeries(
            symbol=sym,
            bars=[],
            latest_close=None,
            price_source="unavailable",
            source_url=yahoo_url,
            price_timestamp="",
            is_delayed=True,
            is_stale=True,
            error=f"No OHLCV bars returned for {sym}.",
        )
