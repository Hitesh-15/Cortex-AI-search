"""Pure-Python historical rule backtester vs. SPY with strict SEC filed_date anti-look-ahead."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from private_assistant.markets.indicators import compute_snapshot_metrics, evaluate_deterministic_triggers
from private_assistant.markets.sec_edgar import parse_companyfacts_json


def _max_drawdown_pct(returns_pct: list[float]) -> float:
    equity = 1.0
    peak = 1.0
    worst = 0.0
    for r in returns_pct:
        equity *= 1.0 + (r / 100.0)
        if equity > peak:
            peak = equity
        dd = ((peak - equity) / peak) * 100.0
        if dd > worst:
            worst = dd
    return round(worst, 2)


def backtest_rule(
    symbol: str,
    bars: list[dict[str, Any]],
    spy_bars: list[dict[str, Any]],
    rule_name: str = "value_drawdown_watch",
    companyfacts_json: dict[str, Any] | str | None = None,
    cik: str = "",
    horizon_days: int = 30,
    cooldown_days: int = 7,
    thresholds: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Backtest a single deterministic rule over historical OHLCV bars vs SPY.
    Enforces filed_date <= bar_date whenever SEC companyfacts_json is provided.
    """
    sym = (symbol or "").strip().upper()
    spy_by_date = {str(b["date"]): float(b["close"]) for b in spy_bars if b.get("date") and b.get("close")}
    if len(bars) < 60:
        return {
            "ok": False,
            "symbol": sym,
            "rule_name": rule_name,
            "error": "Need at least 60 OHLCV bars to backtest.",
            "total_signals": 0,
        }

    step_ahead = max(5, round(horizon_days * 21 / 30))  # approx trading bars for calendar horizon
    trades: list[dict[str, Any]] = []
    last_signal_date: date | None = None

    for idx in range(50, len(bars) - step_ahead):
        cur_bar = bars[idx]
        exit_bar = bars[idx + step_ahead]
        cur_date_str = str(cur_bar["date"])
        exit_date_str = str(exit_bar["date"])
        if cur_date_str not in spy_by_date or exit_date_str not in spy_by_date:
            continue
        cur_d = date.fromisoformat(cur_date_str)
        if last_signal_date is not None and (cur_d - last_signal_date) < timedelta(days=cooldown_days):
            continue

        fund: dict[str, Any] = {}
        if companyfacts_json and cik:
            fund = parse_companyfacts_json(companyfacts_json, cik, as_of_date=cur_d)

        metrics = compute_snapshot_metrics(bars[: idx + 1])
        ev = evaluate_deterministic_triggers(
            sym,
            metrics,
            price_meta={"is_stale": False, "price_timestamp": cur_date_str, "source_url": "backtest://local"},
            fundamentals=fund,
            thresholds=thresholds,
            as_of_date=cur_d,
        )
        matched = [t for t in ev["triggers"] if t["rule_name"] == rule_name]
        if not matched:
            continue

        entry_px = float(cur_bar["close"])
        exit_px = float(exit_bar["close"])
        spy_in = spy_by_date[cur_date_str]
        spy_out = spy_by_date[exit_date_str]
        if entry_px <= 0 or spy_in <= 0:
            continue
        ret_pct = ((exit_px - entry_px) / entry_px) * 100.0
        spy_ret_pct = ((spy_out - spy_in) / spy_in) * 100.0
        alpha = ret_pct - spy_ret_pct
        trades.append(
            {
                "entry_date": cur_date_str,
                "exit_date": exit_date_str,
                "entry_price": round(entry_px, 4),
                "exit_price": round(exit_px, 4),
                "asset_return_pct": round(ret_pct, 2),
                "spy_return_pct": round(spy_ret_pct, 2),
                "alpha_vs_spy_pct": round(alpha, 2),
                "filed_at_used": fund.get("latest_filed_at", ""),
            }
        )
        last_signal_date = cur_d

    total = len(trades)
    if total == 0:
        return {
            "ok": True,
            "symbol": sym,
            "rule_name": rule_name,
            "horizon_days": horizon_days,
            "total_signals": 0,
            "win_rate_pct": 0.0,
            "avg_return_pct": 0.0,
            "avg_alpha_vs_spy_pct": 0.0,
            "max_drawdown_pct": 0.0,
            "anti_lookahead_enforced": True,
            "trades": [],
        }

    wins = sum(1 for t in trades if t["alpha_vs_spy_pct"] > 0)
    rets = [t["asset_return_pct"] for t in trades]
    alphas = [t["alpha_vs_spy_pct"] for t in trades]
    return {
        "ok": True,
        "symbol": sym,
        "rule_name": rule_name,
        "horizon_days": horizon_days,
        "total_signals": total,
        "win_rate_pct": round((wins / total) * 100.0, 1),
        "avg_return_pct": round(sum(rets) / total, 2),
        "avg_alpha_vs_spy_pct": round(sum(alphas) / total, 2),
        "max_drawdown_pct": _max_drawdown_pct(rets),
        "anti_lookahead_enforced": True,
        "trades": trades,
    }
