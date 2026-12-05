"""Checkpoint 2 tests: Spend-safe HTTP client (retries, caps, allowlist) and NYSE Eastern calendar."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

import requests

from private_assistant.db import get_connection, init_db
from private_assistant.guardrails import GuardrailBlockedError
from private_assistant.markets.calendar_et import (
    ET_TZ,
    is_market_hours_et,
    is_nyse_trading_day,
    is_sunday_self_review_due,
    next_nyse_trading_day,
    nyse_holidays,
    to_et,
)
from private_assistant.markets.http_client import MarketsCallCapExceeded, MarketsHttpClient


class _FakeResp:
    def __init__(self, status_code: int, text: str = ""):
        self.status_code = status_code
        self.text = text


class TestMarkets02HttpAndCalendar(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.conn = get_connection(Path(self.tmpdir.name) / "m2.db")
        init_db(self.conn)

    def tearDown(self):
        self.conn.close()
        self.tmpdir.cleanup()

    def test_http_client_retries_with_backoff_and_respects_per_run_cap(self):
        attempts = []
        sleeps = []

        def mock_get(url, headers=None, params=None, timeout=10.0):
            attempts.append(url)
            if len(attempts) < 2:
                return _FakeResp(503, "unavailable")
            return _FakeResp(200, "ok")

        client = MarketsHttpClient(
            self.conn,
            max_calls_per_run=3,
            max_calls_per_day=10,
            max_retries=2,
            base_backoff_sec=0.25,
            http_get=mock_get,
            sleep_fn=sleeps.append,
        )
        res = client.get("https://stooq.com/q/d/l/?s=spy.us&i=d", provider="stooq")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(sleeps, [0.25])

        # 3rd call hits run cap (2 already used)
        res2 = client.get("https://stooq.com/q/d/l/?s=mu.us&i=d", provider="stooq")
        self.assertEqual(res2.status_code, 200)
        with self.assertRaises(MarketsCallCapExceeded) as ctx:
            client.get("https://stooq.com/q/d/l/?s=aapl.us&i=d", provider="stooq")
        self.assertEqual(ctx.exception.scope, "run")

    def test_http_client_enforces_daily_cap_and_outbound_allowlist(self):
        def mock_get(url, headers=None, params=None, timeout=10.0):
            return _FakeResp(200, "ok")

        c1 = MarketsHttpClient(self.conn, max_calls_per_run=10, max_calls_per_day=2, http_get=mock_get, sleep_fn=lambda _: None)
        c1.get("https://stooq.com/q/d/l/?s=spy.us&i=d", provider="stooq")
        c1.get("https://stooq.com/q/d/l/?s=qqq.us&i=d", provider="stooq")

        # Fresh client in same day still blocked by SQLite per-day cap
        c2 = MarketsHttpClient(self.conn, max_calls_per_run=10, max_calls_per_day=2, http_get=mock_get, sleep_fn=lambda _: None)
        with self.assertRaises(MarketsCallCapExceeded) as ctx:
            c2.get("https://stooq.com/q/d/l/?s=msft.us&i=d", provider="stooq")
        self.assertEqual(ctx.exception.scope, "day")

        # Network exception backoff is bounded too
        def fail_get(url, headers=None, params=None, timeout=10.0):
            raise requests.Timeout("timed out")

        c3 = MarketsHttpClient(self.conn, max_calls_per_run=10, max_calls_per_day=50, max_retries=1, base_backoff_sec=0.1, http_get=fail_get, sleep_fn=lambda _: None)
        with self.assertRaises(RuntimeError):
            c3.get("https://stooq.com/q/d/l/?s=mu.us&i=d", provider="stooq")

        with self.assertRaises(GuardrailBlockedError):
            c3.get("https://evil.example.com/bad", provider="bad")

    def test_nyse_calendar_skips_weekends_holidays_and_checks_sunday_review(self):
        hol_2026 = nyse_holidays(2026)
        self.assertIn(date(2026, 4, 3), hol_2026)   # Good Friday 2026
        self.assertIn(date(2026, 7, 3), hol_2026)   # July 4th 2026 is Saturday -> Friday July 3 observed
        self.assertIn(date(2026, 11, 26), hol_2026) # Thanksgiving 2026

        self.assertFalse(is_nyse_trading_day(date(2026, 12, 5)))  # Saturday
        self.assertFalse(is_nyse_trading_day(date(2026, 12, 6)))  # Sunday
        self.assertFalse(is_nyse_trading_day(date(2026, 7, 3)))   # Holiday
        self.assertTrue(is_nyse_trading_day(date(2026, 12, 7)))   # Monday open
        self.assertEqual(next_nyse_trading_day(date(2026, 12, 4)), date(2026, 12, 7))

        # Market hours check in ET (15:00 UTC = 10:00 AM EST in winter)
        mon_10am_et = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)
        self.assertEqual(to_et(mon_10am_et).hour, 10)
        self.assertTrue(is_market_hours_et(mon_10am_et))

        sun_6pm_et = datetime(2026, 12, 6, 18, 5, tzinfo=ET_TZ)
        self.assertTrue(is_sunday_self_review_due(sun_6pm_et))
        self.assertFalse(is_sunday_self_review_due(datetime(2026, 12, 6, 15, 0, tzinfo=ET_TZ)))


if __name__ == "__main__":
    unittest.main()
