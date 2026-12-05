"""Pure-Python technical indicators, editable watchlist loader, and 7 deterministic trigger rules."""

from __future__ import annotations

import json
import math
import os
import re
import statistics
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


RULE_VERSION = "7.4.0"

DEFAULT_THRESHOLDS: dict[str, float] = {
    "drawdown_pct": 12.0,
    "rsi_oversold": 32.0,
    "min_roe_pct": 12.0,
    "daily_move_pct": 4.0,
    "volume_spike_ratio": 1.8,
    "earnings_window_days": 5,
    "insider_min_usd": 250000.0,
    "vix_stress_level": 25.0,
    "yield_10y_weekly_jump_bps": 25.0,
    "cooldown_days": 7,
    "max_alerts_per_day": 5,
}


def load_watchlist(path: Path | str) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        return {"version": "1.0.0", "benchmark": "SPY", "tickers": [], "tracked_13f_managers": [], "thresholds": dict(DEFAULT_THRESHOLDS)}
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Watchlist JSON must be an object.")
    merged_thresh = dict(DEFAULT_THRESHOLDS)
    if isinstance(raw.get("thresholds"), dict):
        merged_thresh.update(raw["thresholds"])
    raw["thresholds"] = merged_thresh
    raw.setdefault("benchmark", "SPY")
    raw.setdefault("tickers", [])
    raw.setdefault("tracked_13f_managers", [])
    return raw


def _normalize_symbol(symbol: str) -> str:
    clean = (symbol or "").strip().upper()
    if not clean or not re.fullmatch(r"[A-Z0-9.\-^]{1,16}", clean):
        raise ValueError(f"Invalid ticker symbol `{symbol}`.")
    return clean


def save_watchlist(path: Path | str, data: dict[str, Any]) -> dict[str, Any]:
    """Atomically write normalized watchlist JSON to disk."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    merged = {
        "version": str(data.get("version") or "1.0.0"),
        "benchmark": str(data.get("benchmark") or "SPY").strip().upper() or "SPY",
        "tickers": list(data.get("tickers") or []),
        "tracked_13f_managers": list(data.get("tracked_13f_managers") or []),
        "thresholds": {**DEFAULT_THRESHOLDS, **(data.get("thresholds") or {})},
    }
    tmp_path = p.with_name(f"{p.name}.tmp")
    tmp_path.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp_path, p)
    return merged


def upsert_watchlist_ticker(
    path: Path | str,
    symbol: str,
    peers: list[str] | str | None = None,
    cik: str = "",
    earnings_date: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Add or update an ad-hoc ticker entry (plus competitor peers) in markets_watchlist.json."""
    clean_sym = _normalize_symbol(symbol)
    if isinstance(peers, str):
        raw_peers = [p.strip().upper() for p in peers.split(",") if p.strip()]
    elif isinstance(peers, list):
        raw_peers = [str(p).strip().upper() for p in peers if str(p).strip()]
    else:
        raw_peers = []
    dedup_peers: list[str] = []
    seen_peers: set[str] = {clean_sym}
    for p_sym in raw_peers:
        if p_sym not in seen_peers and re.fullmatch(r"[A-Z0-9.\-^]{1,16}", p_sym):
            seen_peers.add(p_sym)
            dedup_peers.append(p_sym)

    wl = load_watchlist(path)
    tickers = list(wl.get("tickers") or [])
    existing_idx = next((i for i, t in enumerate(tickers) if str(t.get("symbol") or "").strip().upper() == clean_sym), None)
    prev = dict(tickers[existing_idx]) if existing_idx is not None else {}

    clean_cik = (cik or "").strip() or str(prev.get("cik") or "").strip()
    clean_earn = (earnings_date or "").strip()[:10]
    clean_notes = (notes or "").strip()
    entry = {
        "symbol": clean_sym,
        "cik": clean_cik,
        "peers": dedup_peers,
        "earnings_date": clean_earn if (earnings_date or "") != "" else str(prev.get("earnings_date") or ""),
        "notes": clean_notes if (notes or "") != "" else str(prev.get("notes") or ""),
    }
    if existing_idx is not None:
        tickers[existing_idx] = entry
    else:
        tickers.append(entry)
    wl["tickers"] = tickers
    saved = save_watchlist(path, wl)
    return {"entry": entry, "watchlist": saved}


def remove_watchlist_ticker(path: Path | str, symbol: str) -> tuple[bool, dict[str, Any]]:
    """Remove a ticker symbol case-insensitively from markets_watchlist.json."""
    clean_sym = (symbol or "").strip().upper()
    wl = load_watchlist(path)
    tickers = list(wl.get("tickers") or [])
    filtered = [t for t in tickers if str(t.get("symbol") or "").strip().upper() != clean_sym]
    removed = len(filtered) < len(tickers)
    if removed:
        wl["tickers"] = filtered
        wl = save_watchlist(path, wl)
    return removed, wl


def compute_sma(closes: list[float], period: int) -> float | None:
    if period <= 0 or len(closes) < period:
        return None
    window = closes[-period:]
    return round(sum(window) / float(period), 4)


def compute_rsi14(closes: list[float], period: int = 14) -> float | None:
    if len(closes) <= period:
        return None
    deltas = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    gains = [max(0.0, d) for d in deltas[:period]]
    losses = [max(0.0, -d) for d in deltas[:period]]
    avg_gain = sum(gains) / float(period)
    avg_loss = sum(losses) / float(period)
    for d in deltas[period:]:
        avg_gain = ((avg_gain * (period - 1)) + max(0.0, d)) / float(period)
        avg_loss = ((avg_loss * (period - 1)) + max(0.0, -d)) / float(period)
    if avg_loss == 0.0:
        return 100.0
    rs = avg_gain / avg_loss
    return round(100.0 - (100.0 / (1.0 + rs)), 2)


def compute_drawdown_52w(closes: list[float], lookback: int = 252) -> float | None:
    if not closes:
        return None
    window = closes[-lookback:] if len(closes) > lookback else closes
    peak = max(window)
    cur = window[-1]
    if peak <= 0:
        return None
    return round(((peak - cur) / peak) * 100.0, 2)


def compute_volume_ratio(volumes: list[float], period: int = 20) -> float | None:
    if len(volumes) < period + 1:
        return None
    prior = [v for v in volumes[-(period + 1) : -1] if v > 0]
    if not prior:
        return None
    avg_v = sum(prior) / float(len(prior))
    if avg_v <= 0:
        return None
    return round(float(volumes[-1]) / avg_v, 2)


def compute_annualized_vol(closes: list[float], period: int = 20) -> float | None:
    if len(closes) < period + 1:
        return None
    sub = closes[-(period + 1) :]
    rets = []
    for i in range(1, len(sub)):
        if sub[i - 1] > 0:
            rets.append((sub[i] - sub[i - 1]) / sub[i - 1])
    if len(rets) < 2:
        return None
    return round(statistics.pstdev(rets) * math.sqrt(252.0) * 100.0, 2)


def _to_finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def compute_atr14(bars: list[dict[str, Any]], period: int = 14) -> float | None:
    """Compute Wilder-smoothed Average True Range over `period` bars."""
    if not bars or period <= 0:
        return None
    clean: list[tuple[float, float, float]] = []
    for b in bars:
        if not isinstance(b, dict):
            continue
        c = _to_finite_float(b.get("close"))
        if c is None:
            continue
        h = _to_finite_float(b.get("high"))
        lo_raw = _to_finite_float(b.get("low"))
        high = h if h is not None else c
        low = lo_raw if lo_raw is not None else c
        clean.append((max(high, low), min(high, low), c))

    if len(clean) < period + 1:
        return None

    trs: list[float] = []
    for i in range(1, len(clean)):
        hi_i, lo_i, _ = clean[i]
        prev_close = clean[i - 1][2]
        tr_i = max(hi_i - lo_i, abs(hi_i - prev_close), abs(lo_i - prev_close))
        trs.append(tr_i)

    atr = sum(trs[:period]) / float(period)
    for tr in trs[period:]:
        atr = ((atr * (period - 1)) + tr) / float(period)
    return round(atr, 4)


def compute_bollinger_bands(
    closes: list[float],
    period: int = 20,
    num_std: float = 2.0,
) -> dict[str, float] | None:
    """Compute Bollinger Bands (middle SMA, population std bands, bandwidth %, and %B)."""
    std_mult = _to_finite_float(num_std)
    if not closes or period <= 0 or std_mult is None or std_mult < 0.0:
        return None
    if len(closes) < period:
        return None

    window: list[float] = []
    for x in closes[-period:]:
        fx = _to_finite_float(x)
        if fx is None:
            return None
        window.append(fx)

    middle = sum(window) / float(period)
    std = statistics.pstdev(window)
    upper = middle + (std_mult * std)
    lower = middle - (std_mult * std)
    band_width = upper - lower

    bandwidth_pct = ((band_width / middle) * 100.0) if middle > 0.0 else 0.0
    percent_b = ((window[-1] - lower) / band_width) if band_width > 0.0 else 0.5
    return {
        "upper": round(upper, 4),
        "middle": round(middle, 4),
        "lower": round(lower, 4),
        "bandwidth_pct": round(bandwidth_pct, 2),
        "percent_b": round(percent_b, 4),
    }


def _bars_to_positive_closes_by_date(bars: list[dict[str, Any]]) -> dict[str, float]:
    out: dict[str, float] = {}
    for b in bars:
        if not isinstance(b, dict):
            continue
        d = str(b.get("date") or "").strip()[:10]
        if not d:
            continue
        c = _to_finite_float(b.get("close"))
        if c is None or c <= 0.0:
            continue
        out[d] = c
    return out


def compute_relative_strength(
    asset_bars: list[dict[str, Any]],
    benchmark_bars: list[dict[str, Any]],
    period: int = 20,
) -> dict[str, float | int | str] | None:
    """Compute date-aligned return comparison and relative strength ratio vs benchmark."""
    if period <= 0 or not asset_bars or not benchmark_bars:
        return None

    asset_by_date = _bars_to_positive_closes_by_date(asset_bars)
    bench_by_date = _bars_to_positive_closes_by_date(benchmark_bars)
    common_dates = sorted(set(asset_by_date) & set(bench_by_date))
    if len(common_dates) < period + 1:
        return None

    start_date = common_dates[-(period + 1)]
    end_date = common_dates[-1]
    a_start = asset_by_date[start_date]
    a_end = asset_by_date[end_date]
    b_start = bench_by_date[start_date]
    b_end = bench_by_date[end_date]
    if a_start <= 0.0 or b_start <= 0.0 or b_end <= 0.0:
        return None

    asset_return_pct = ((a_end - a_start) / a_start) * 100.0
    benchmark_return_pct = ((b_end - b_start) / b_start) * 100.0
    excess_return_pct = asset_return_pct - benchmark_return_pct
    rs_ratio = (a_end / a_start) / (b_end / b_start)
    return {
        "asset_return_pct": round(asset_return_pct, 2),
        "benchmark_return_pct": round(benchmark_return_pct, 2),
        "excess_return_pct": round(excess_return_pct, 2),
        "rs_ratio": round(rs_ratio, 4),
        "start_date": start_date,
        "end_date": end_date,
        "aligned_bars": len(common_dates),
    }


def compute_chart_overlays(bars: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Compute strictly anti-look-ahead SMA-50, SMA-200, and Bollinger-20 chart series."""
    sma50: list[dict[str, Any]] = []
    sma200: list[dict[str, Any]] = []
    bb_upper: list[dict[str, Any]] = []
    bb_middle: list[dict[str, Any]] = []
    bb_lower: list[dict[str, Any]] = []

    closes_so_far: list[float] = []
    for b in bars or []:
        if not isinstance(b, dict):
            continue
        t_str = str(b.get("date") or "").strip()[:10]
        c = _to_finite_float(b.get("close"))
        if not t_str or c is None or c <= 0.0:
            continue
        closes_so_far.append(c)

        bb = compute_bollinger_bands(closes_so_far, period=20, num_std=2.0)
        if bb is not None:
            bb_upper.append({"time": t_str, "value": bb["upper"]})
            bb_middle.append({"time": t_str, "value": bb["middle"]})
            bb_lower.append({"time": t_str, "value": bb["lower"]})

        s50 = compute_sma(closes_so_far, 50)
        if s50 is not None:
            sma50.append({"time": t_str, "value": s50})

        s200 = compute_sma(closes_so_far, 200)
        if s200 is not None:
            sma200.append({"time": t_str, "value": s200})

    return {
        "sma50": sma50,
        "sma200": sma200,
        "bb_upper": bb_upper,
        "bb_middle": bb_middle,
        "bb_lower": bb_lower,
    }


def compute_snapshot_metrics(bars: list[dict[str, Any]]) -> dict[str, Any]:
    closes = [float(b["close"]) for b in bars if b.get("close") is not None]
    volumes = [float(b.get("volume") or 0.0) for b in bars]
    if not closes:
        return {"bar_count": 0, "latest_close": None}

    cur = closes[-1]
    ret_1d = round(((cur - closes[-2]) / closes[-2]) * 100.0, 2) if len(closes) >= 2 and closes[-2] > 0 else None
    ret_5d = round(((cur - closes[-6]) / closes[-6]) * 100.0, 2) if len(closes) >= 6 and closes[-6] > 0 else None
    ret_20d = round(((cur - closes[-21]) / closes[-21]) * 100.0, 2) if len(closes) >= 21 and closes[-21] > 0 else None

    sma50 = compute_sma(closes, 50)
    sma200 = compute_sma(closes, 200)
    sma_cross = "none"
    if len(closes) >= 201:
        prev50 = compute_sma(closes[:-1], 50)
        prev200 = compute_sma(closes[:-1], 200)
        if prev50 is not None and prev200 is not None and sma50 is not None and sma200 is not None:
            if prev50 <= prev200 and sma50 > sma200:
                sma_cross = "golden_cross"
            elif prev50 >= prev200 and sma50 < sma200:
                sma_cross = "death_cross"

    atr14 = compute_atr14(bars, period=14)
    atr14_pct = round((atr14 / cur) * 100.0, 2) if (atr14 is not None and cur > 0.0) else None
    bollinger_20 = compute_bollinger_bands(closes, period=20, num_std=2.0)

    return {
        "bar_count": len(closes),
        "latest_close": round(cur, 4),
        "latest_date": str(bars[-1].get("date") or ""),
        "return_1d_pct": ret_1d,
        "return_5d_pct": ret_5d,
        "return_20d_pct": ret_20d,
        "sma50": sma50,
        "sma200": sma200,
        "sma_cross": sma_cross,
        "rsi14": compute_rsi14(closes),
        "drawdown_52w_pct": compute_drawdown_52w(closes),
        "volume_ratio": compute_volume_ratio(volumes),
        "annualized_vol_pct": compute_annualized_vol(closes),
        "atr14": atr14,
        "atr14_pct": atr14_pct,
        "bollinger_20": bollinger_20,
    }


def _days_until(date_str: str, ref_date: date) -> int | None:
    clean = (date_str or "").strip()[:10]
    if not clean:
        return None
    try:
        target = date.fromisoformat(clean)
        return (target - ref_date).days
    except Exception:
        return None


def evaluate_deterministic_triggers(
    symbol: str,
    price_metrics: dict[str, Any],
    price_meta: dict[str, Any] | None = None,
    fundamentals: dict[str, Any] | None = None,
    insider_summary: dict[str, Any] | None = None,
    recent_filings: list[dict[str, Any]] | None = None,
    thirteen_f_shifts: list[dict[str, Any]] | None = None,
    earnings_date: str = "",
    macro: dict[str, Any] | None = None,
    thresholds: dict[str, Any] | None = None,
    as_of_date: date | None = None,
) -> dict[str, Any]:
    """Evaluate all 7 deterministic rules strictly from numerical/filing inputs."""
    th = dict(DEFAULT_THRESHOLDS)
    if thresholds:
        th.update(thresholds)
    ref_d = as_of_date or datetime.now(timezone.utc).date()
    pmeta = price_meta or {}
    fund = fundamentals or {}
    ins = insider_summary or {}
    filings = recent_filings or []
    shifts_13f = thirteen_f_shifts or []
    mac = macro or {}

    price_stale = bool(pmeta.get("is_stale", price_metrics.get("bar_count", 0) == 0))
    missing_flags: list[str] = []
    if price_stale or price_metrics.get("latest_close") is None:
        missing_flags.append("price_missing_or_stale")
    if fund.get("fcf_ttm") is None or fund.get("roe_pct") is None:
        missing_flags.append("sec_fundamentals_missing")

    if "price_missing_or_stale" in missing_flags:
        data_quality = "insufficient_data"
    elif missing_flags:
        data_quality = "partial"
    else:
        data_quality = "complete"

    triggers: list[dict[str, Any]] = []
    price_src_url = str(pmeta.get("source_url") or "")
    price_ts = str(pmeta.get("price_timestamp") or price_metrics.get("latest_date") or ref_d.isoformat())

    # 1. value_drawdown_watch (requires fresh price + positive FCF + ROE threshold)
    dd = price_metrics.get("drawdown_52w_pct")
    rsi = price_metrics.get("rsi14")
    fcf = fund.get("fcf_ttm")
    roe = fund.get("roe_pct")
    if (
        not price_stale
        and fcf is not None
        and roe is not None
        and float(fcf) > 0
        and float(roe) >= float(th["min_roe_pct"])
        and (
            (dd is not None and float(dd) >= float(th["drawdown_pct"]))
            or (rsi is not None and float(rsi) <= float(th["rsi_oversold"]))
        )
    ):
        triggers.append(
            {
                "rule_name": "value_drawdown_watch",
                "rule_verdict": "buy_watch",
                "reason": f"{symbol} drawdown={dd}% RSI={rsi} while TTM FCF={fcf} and ROE={roe}%.",
                "source_url": str(fund.get("source_url") or price_src_url),
                "data_timestamp": price_ts,
            }
        )

    # 2. trend_or_volume_anomaly
    r1d = price_metrics.get("return_1d_pct")
    vratio = price_metrics.get("volume_ratio")
    cross = price_metrics.get("sma_cross")
    if not price_stale and (
        (r1d is not None and vratio is not None and abs(float(r1d)) >= float(th["daily_move_pct"]) and float(vratio) >= float(th["volume_spike_ratio"]))
        or cross in ("golden_cross", "death_cross")
    ):
        triggers.append(
            {
                "rule_name": "trend_or_volume_anomaly",
                "rule_verdict": "risk_watch" if (r1d is not None and float(r1d) < 0) or cross == "death_cross" else "buy_watch",
                "reason": f"{symbol} 1d={r1d}% vol_ratio={vratio}x sma_cross={cross}.",
                "source_url": price_src_url,
                "data_timestamp": price_ts,
            }
        )

    # 3. earnings_upcoming
    d_earn = _days_until(earnings_date, ref_d)
    if d_earn is not None and 0 <= d_earn <= int(th["earnings_window_days"]):
        triggers.append(
            {
                "rule_name": "earnings_upcoming",
                "rule_verdict": "filing_event",
                "reason": f"{symbol} upcoming earnings in {d_earn} day(s) ({earnings_date}).",
                "source_url": price_src_url or "https://www.sec.gov/edgar/searchedgar/companysearch",
                "data_timestamp": earnings_date,
            }
        )

    # 4. insider_open_market_buy
    buy_usd = float(ins.get("open_market_buy_usd") or 0.0)
    buyers_14d = int(ins.get("distinct_buyers_14d") or 0)
    if buy_usd >= float(th["insider_min_usd"]) or buyers_14d >= 2:
        triggers.append(
            {
                "rule_name": "insider_open_market_buy",
                "rule_verdict": "buy_watch",
                "reason": f"{symbol} Form 4 open-market buy ${buy_usd:,.0f} ({buyers_14d} insider(s) in 14d).",
                "source_url": str(ins.get("source_url") or "https://www.sec.gov/edgar/searchedgar/companysearch"),
                "data_timestamp": str(ins.get("latest_filed_at") or ref_d.isoformat()),
            }
        )

    # 5. quarterly_13f_shift
    sig_shifts = [s for s in shifts_13f if s.get("significant")]
    if sig_shifts:
        summary_txt = "; ".join(f"{s.get('manager')}: {s.get('change_type')} ({s.get('pct_change')}%)" for s in sig_shifts[:3])
        triggers.append(
            {
                "rule_name": "quarterly_13f_shift",
                "rule_verdict": "filing_event",
                "reason": f"{symbol} 13F institutional shift(s): {summary_txt}.",
                "source_url": str(sig_shifts[0].get("source_url") or "https://www.sec.gov/edgar/searchedgar/companysearch"),
                "data_timestamp": str(sig_shifts[0].get("filed_at") or ref_d.isoformat()),
            }
        )

    # 6. new_primary_filing
    if filings:
        newest = filings[0]
        triggers.append(
            {
                "rule_name": "new_primary_filing",
                "rule_verdict": "filing_event",
                "reason": f"{symbol} new SEC {newest.get('form', 'filing')} filed {newest.get('filed_at', '')}.",
                "source_url": str(newest.get("source_url") or "https://www.sec.gov/edgar/searchedgar/companysearch"),
                "data_timestamp": str(newest.get("filed_at") or ref_d.isoformat()),
            }
        )

    # 7. macro_stress_shift
    vix = mac.get("vix")
    curve_flipped = bool(mac.get("t10y2y_flipped"))
    y10_jump = mac.get("yield_10y_weekly_jump_bps")
    if (
        (vix is not None and float(vix) > float(th["vix_stress_level"]))
        or curve_flipped
        or (y10_jump is not None and float(y10_jump) >= float(th["yield_10y_weekly_jump_bps"]))
    ):
        triggers.append(
            {
                "rule_name": "macro_stress_shift",
                "rule_verdict": "risk_watch",
                "reason": f"Macro stress: VIX={vix}, 10Y-2Y flipped={curve_flipped}, 10Y weekly jump={y10_jump}bps.",
                "source_url": str(mac.get("source_url") or "https://fred.stlouisfed.org"),
                "data_timestamp": str(mac.get("as_of_date") or ref_d.isoformat()),
            }
        )

    return {
        "symbol": symbol,
        "rule_version": RULE_VERSION,
        "data_quality": data_quality,
        "missing_flags": missing_flags,
        "triggers": triggers,
    }
