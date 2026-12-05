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
    compute_drawdown_52w,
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


if __name__ == "__main__":
    unittest.main()
