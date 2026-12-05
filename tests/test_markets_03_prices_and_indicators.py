"""Checkpoint 3 tests: Stooq/Yahoo PriceProvider, pure-Python indicators, stale data guard, and 7 trigger rules."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from private_assistant.db import get_connection, init_db
from private_assistant.markets.http_client import MarketsHttpClient
from private_assistant.markets.indicators import (
    compute_annualized_vol,
    compute_atr14,
    compute_bollinger_bands,
    compute_drawdown_52w,
    compute_relative_strength,
    compute_rsi14,
    compute_sma,
    compute_snapshot_metrics,
    compute_volume_ratio,
    evaluate_deterministic_triggers,
    load_watchlist,
)
from private_assistant.markets.prices import PriceProvider


class _FakeResp:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text


class TestMarkets03PricesAndIndicators(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.conn = get_connection(Path(self.tmpdir.name) / "m3.db")
        init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmpdir.cleanup()

    def test_price_provider_uses_stooq_then_yahoo_fallback_and_flags_staleness(self):
        stooq_csv = "Date,Open,High,Low,Close,Volume\n2026-12-03,100,103,99,102,1500000\n2026-12-04,102,106,101,105,2100000\n"
        yahoo_json = json.dumps({
            "chart": {
                "result": [{
                    "timestamp": [1796256000, 1796342400],
                    "indicators": {"quote": [{"open": [200, 202], "high": [204, 205], "low": [199, 201], "close": [203, 204], "volume": [900, 1100]}]},
                }]
            }
        })

        def mock_get(url, headers=None, params=None, timeout=10.0):
            if "stooq.com" in url and "mu.us" in url:
                return _FakeResp(200, stooq_csv)
            if "stooq.com" in url:
                return _FakeResp(404, "not found")
            return _FakeResp(200, yahoo_json)

        client = MarketsHttpClient(self.conn, http_get=mock_get, sleep_fn=lambda _: None)
        provider = PriceProvider(client, max_age_days=4)

        mu = provider.fetch_history("MU", as_of_date=date(2026, 12, 5))
        self.assertEqual(mu.latest_close, 105.0)
        self.assertEqual(mu.price_source, "Stooq EoD CSV")
        self.assertFalse(mu.is_stale)

        # Missing on Stooq -> Yahoo fallback
        fb = provider.fetch_history("ZZZZ", as_of_date=date(2026, 12, 10))
        self.assertEqual(fb.price_source, "Yahoo Finance Chart API (fallback)")
        self.assertIsNotNone(fb.latest_close)

        # Old quote flagged stale (>4 days)
        stale_mu = provider.fetch_history("MU", as_of_date=date(2026, 12, 20))
        self.assertTrue(stale_mu.is_stale)

    def test_pure_python_indicators_and_watchlist_loader(self):
        wl = load_watchlist("markets_watchlist.json")
        self.assertEqual(wl["benchmark"], "SPY")
        closes = [100.0 + i for i in range(60)]
        self.assertEqual(compute_sma([10.0, 20.0, 30.0], 3), 20.0)
        rsi = compute_rsi14(closes)
        self.assertIsNotNone(rsi)
        self.assertGreater(rsi, 90.0)
        self.assertEqual(compute_drawdown_52w([100.0, 120.0, 90.0]), 25.0)
        self.assertEqual(compute_volume_ratio([100.0] * 20 + [250.0], period=20), 2.5)
        self.assertIsNotNone(compute_annualized_vol(closes, period=20))

        bars = [{"date": f"2026-10-{i:02d}" if i <= 30 else f"2026-11-{i-30:02d}", "close": 100.0 + i, "volume": 1000.0} for i in range(1, 55)]
        snap = compute_snapshot_metrics(bars)
        self.assertEqual(snap["bar_count"], 54)
        self.assertIsNotNone(snap["sma50"])

    def test_all_seven_trigger_rules_and_insufficient_data_guard(self):
        # Stale price must return data_quality=insufficient_data and block value/trend triggers
        stale_eval = evaluate_deterministic_triggers(
            "MU",
            {"bar_count": 10, "latest_close": 90.0, "drawdown_52w_pct": 25.0, "rsi14": 25.0},
            price_meta={"is_stale": True},
            fundamentals={"fcf_ttm": 2_000_000_000, "roe_pct": 18.0},
        )
        self.assertEqual(stale_eval["data_quality"], "insufficient_data")
        self.assertFalse(any(t["rule_name"] == "value_drawdown_watch" for t in stale_eval["triggers"]))

        as_of = date(2026, 12, 5)
        full_eval = evaluate_deterministic_triggers(
            "MU",
            {
                "bar_count": 252,
                "latest_close": 85.0,
                "latest_date": "2026-12-04",
                "drawdown_52w_pct": 18.5,
                "rsi14": 29.0,
                "return_1d_pct": -5.2,
                "volume_ratio": 2.4,
                "sma_cross": "none",
            },
            price_meta={"is_stale": False, "source_url": "https://stooq.com/q/d/l/?s=mu.us&i=d", "price_timestamp": "2026-12-04"},
            fundamentals={"fcf_ttm": 3_100_000_000, "roe_pct": 19.5, "source_url": "https://data.sec.gov/api/xbrl/companyfacts/CIK0000723125.json"},
            insider_summary={"open_market_buy_usd": 450000.0, "distinct_buyers_14d": 1, "latest_filed_at": "2026-12-04", "source_url": "https://www.sec.gov/Archives/edgar/data/723125/form4.xml"},
            recent_filings=[{"form": "10-Q", "filed_at": "2026-12-03", "source_url": "https://www.sec.gov/Archives/edgar/data/723125/10q.htm"}],
            thirteen_f_shifts=[{"manager": "Berkshire Hathaway", "change_type": "ADDED", "pct_change": 18.0, "significant": True, "filed_at": "2026-11-14", "source_url": "https://www.sec.gov/Archives/13f"}],
            earnings_date=(as_of + timedelta(days=3)).isoformat(),
            macro={"vix": 27.4, "t10y2y_flipped": True, "yield_10y_weekly_jump_bps": 28.0, "as_of_date": "2026-12-04", "source_url": "https://api.stlouisfed.org/fred"},
            as_of_date=as_of,
        )
        self.assertEqual(full_eval["data_quality"], "complete")
        fired = {t["rule_name"] for t in full_eval["triggers"]}
        self.assertEqual(
            fired,
            {
                "value_drawdown_watch",
                "trend_or_volume_anomaly",
                "earnings_upcoming",
                "insider_open_market_buy",
                "quarterly_13f_shift",
                "new_primary_filing",
                "macro_stress_shift",
            },
        )

    def test_compute_atr14_wilder_gaps_fallbacks_and_guards(self):
        # Closed-form Wilder ATR(period=3) with gaps up and down
        bars = [
            {"high": 102.0, "low": 98.0, "close": 100.0},
            {"high": 106.0, "low": 103.0, "close": 105.0},  # gap up: max(3, |106-100|=6, |103-100|=3) = 6
            {"high": 105.0, "low": 97.0, "close": 98.0},   # gap down/range: max(8, |105-105|=0, |97-105|=8) = 8
            {"high": 100.0, "low": 96.0, "close": 99.0},   # range: max(4, |100-98|=2, |96-98|=2) = 4
            {"high": 104.0, "low": 102.0, "close": 103.0}, # gap up: max(2, |104-99|=5, |102-99|=3) = 5
        ]
        # Initial ATR(3) = (6 + 8 + 4) / 3 = 6.0; Wilder next = (6.0 * 2 + 5) / 3 = 17/3 = 5.6667
        original_copy = [dict(b) for b in bars]
        self.assertEqual(compute_atr14(bars, period=3), 5.6667)
        self.assertEqual(bars, original_copy)

        # Missing high/low falls back to close; inverted high/low normalizes; bad/non-finite closes skipped
        mixed_bars = [
            {"close": float("nan")},
            {"high": None, "low": "bad", "close": 100.0},
            {"high": 98.0, "low": 104.0, "close": 102.0},  # inverted -> hi=104, lo=98, TR=max(6, 4, 2)=6
            {"close": "not_num"},
            {"high": 105.0, "low": 101.0, "close": 104.0}, # TR=max(4, 3, 1)=4
        ]
        self.assertEqual(compute_atr14(mixed_bars, period=2), 5.0)

        # Guards: empty, period <= 0, insufficient bars, non-finite only
        self.assertIsNone(compute_atr14([]))
        self.assertIsNone(compute_atr14(bars, period=0))
        self.assertIsNone(compute_atr14(bars, period=-3))
        self.assertIsNone(compute_atr14(bars[:3], period=3))  # needs period + 1
        self.assertIsNone(compute_atr14([{"close": float("inf")}] * 20, period=14))

    def test_compute_bollinger_bands_closed_form_zero_guards_and_invalid(self):
        # Closed-form check with period=4, num_std=2.0: window = [10, 12, 14, 16]
        # middle = 13.0, pstdev = sqrt((9+1+1+9)/4) = sqrt(5)
        closes = [99.0, 10.0, 12.0, 14.0, 16.0]
        bb = compute_bollinger_bands(closes, period=4, num_std=2.0)
        self.assertIsNotNone(bb)
        std = 5.0 ** 0.5
        expected_upper = 13.0 + 2.0 * std
        expected_lower = 13.0 - 2.0 * std
        expected_bw_pct = ((expected_upper - expected_lower) / 13.0) * 100.0
        expected_pb = (16.0 - expected_lower) / (expected_upper - expected_lower)
        self.assertEqual(bb["middle"], 13.0)
        self.assertEqual(bb["upper"], round(expected_upper, 4))
        self.assertEqual(bb["lower"], round(expected_lower, 4))
        self.assertEqual(bb["bandwidth_pct"], round(expected_bw_pct, 2))
        self.assertEqual(bb["percent_b"], round(expected_pb, 4))

        # Flat non-zero series -> zero stdev -> percent_b=0.5, bandwidth_pct=0.0
        flat = compute_bollinger_bands([50.0] * 20, period=20, num_std=2.0)
        self.assertEqual(
            flat,
            {"upper": 50.0, "middle": 50.0, "lower": 50.0, "bandwidth_pct": 0.0, "percent_b": 0.5},
        )

        # All-zero series -> zero middle & zero bandwidth -> no ZeroDivisionError
        zeros = compute_bollinger_bands([0.0] * 20, period=20, num_std=2.0)
        self.assertEqual(
            zeros,
            {"upper": 0.0, "middle": 0.0, "lower": 0.0, "bandwidth_pct": 0.0, "percent_b": 0.5},
        )

        # Short / invalid inputs -> None
        self.assertIsNone(compute_bollinger_bands([], period=20))
        self.assertIsNone(compute_bollinger_bands([10.0] * 19, period=20))
        self.assertIsNone(compute_bollinger_bands([10.0] * 20, period=0))
        self.assertIsNone(compute_bollinger_bands([10.0] * 20, period=20, num_std=-1.0))
        self.assertIsNone(compute_bollinger_bands([10.0] * 19 + [float("nan")], period=20))

    def test_compute_relative_strength_alignment_no_lookahead_and_guards(self):
        # 5 common dates (period=4 requires period+1=5 aligned bars); future benchmark bar must be ignored
        asset_bars = [
            {"date": "2026-11-01", "close": 100.0},
            {"date": "2026-11-02", "close": 102.0},
            {"date": "2026-11-03", "close": 104.0},
            {"date": "2026-11-04", "close": 106.0},
            {"date": "2026-11-05", "close": 120.0},  # +20.0% vs 100.0
        ]
        bench_bars = [
            {"date": "2026-11-01", "close": 200.0},
            {"date": "2026-11-02", "close": 202.0},
            {"date": "2026-11-03", "close": 204.0},
            {"date": "2026-11-04", "close": 206.0},
            {"date": "2026-11-05", "close": 220.0},  # +10.0% vs 200.0
            {"date": "2026-11-06", "close": 999.0},  # future benchmark bar -> must NOT be used
        ]
        rs = compute_relative_strength(asset_bars, bench_bars, period=4)
        self.assertEqual(
            rs,
            {
                "asset_return_pct": 20.0,
                "benchmark_return_pct": 10.0,
                "excess_return_pct": 10.0,
                "rs_ratio": round(1.2 / 1.1, 4),
                "start_date": "2026-11-01",
                "end_date": "2026-11-05",
                "aligned_bars": 5,
            },
        )

        # Insufficient overlap / invalid inputs -> None
        self.assertIsNone(compute_relative_strength(asset_bars[:4], bench_bars, period=4))
        self.assertIsNone(compute_relative_strength(asset_bars, bench_bars, period=0))
        self.assertIsNone(compute_relative_strength([], bench_bars, period=4))
        self.assertIsNone(compute_relative_strength(asset_bars, [], period=4))

        bad_price_asset = [
            {"date": "2026-11-01", "close": 0.0},
            {"date": "2026-11-02", "close": 102.0},
            {"date": "2026-11-03", "close": 104.0},
            {"date": "2026-11-04", "close": 106.0},
            {"date": "2026-11-05", "close": 120.0},
        ]
        self.assertIsNone(compute_relative_strength(bad_price_asset, bench_bars, period=4))

    def test_compute_snapshot_metrics_preserves_existing_keys_and_adds_atr_bb(self):
        self.assertEqual(compute_snapshot_metrics([]), {"bar_count": 0, "latest_close": None})

        # Short series: < 15 bars -> atr14, atr14_pct, bollinger_20 are None, existing keys intact
        short_bars = [
            {"date": f"2026-11-{i:02d}", "high": 102.0 + i, "low": 98.0 + i, "close": 100.0 + i, "volume": 1000.0}
            for i in range(1, 10)
        ]
        short_snap = compute_snapshot_metrics(short_bars)
        self.assertEqual(short_snap["bar_count"], 9)
        self.assertIsNone(short_snap["atr14"])
        self.assertIsNone(short_snap["atr14_pct"])
        self.assertIsNone(short_snap["bollinger_20"])

        # >= 21 bars with OHLC -> all 13 existing keys + 3 new keys populated
        bars = [
            {"date": f"2026-11-{i:02d}", "high": 103.0 + i, "low": 99.0 + i, "close": 100.0 + i, "volume": 1000.0}
            for i in range(1, 26)
        ]
        snap = compute_snapshot_metrics(bars)
        expected_existing_keys = {
            "bar_count",
            "latest_close",
            "latest_date",
            "return_1d_pct",
            "return_5d_pct",
            "return_20d_pct",
            "sma50",
            "sma200",
            "sma_cross",
            "rsi14",
            "drawdown_52w_pct",
            "volume_ratio",
            "annualized_vol_pct",
        }
        self.assertTrue(expected_existing_keys.issubset(snap.keys()))
        self.assertEqual(snap["atr14"], compute_atr14(bars, period=14))
        self.assertIsNotNone(snap["atr14"])
        self.assertEqual(snap["atr14_pct"], round((snap["atr14"] / snap["latest_close"]) * 100.0, 2))
        self.assertEqual(
            snap["bollinger_20"],
            compute_bollinger_bands([b["close"] for b in bars], period=20, num_std=2.0),
        )


if __name__ == "__main__":
    unittest.main()
