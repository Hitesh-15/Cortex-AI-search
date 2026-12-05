"""Phase 3 tests: Signals Attribution API, Human Feedback Immutability/Isolation, & On-Demand Chart Overlays."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

import requests

from cortex_server import CortexHTTPServer, ServerContext
from private_assistant.config import AppConfig
from private_assistant.db import ensure_user, get_connection, init_db
from private_assistant.markets.attribution import list_signal_events, record_human_feedback, record_signal_event
from private_assistant.markets.indicators import compute_chart_overlays
from private_assistant.markets.prices import PriceProvider, PriceSeries


class TestMarkets07Phase3ChartsAndSignals(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.wl_path = Path(self.tmpdir.name) / "watchlist.json"
        self.wl_path.write_text(json.dumps({"version": "1.0.0", "benchmark": "SPY", "tickers": []}), encoding="utf-8")
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=Path(self.tmpdir.name) / "phase3.db",
            install_settings_path=Path(self.tmpdir.name) / "install.json",
            markets_enabled=False,
            markets_watchlist_path=self.wl_path,
        )

    def tearDown(self):
        self.tmpdir.cleanup()

    def test_list_signal_events_and_feedback_user_isolation(self):
        conn = get_connection(self.cfg.db_path)
        init_db(conn)
        ensure_user(conn, "user_a", "a@example.com")
        ensure_user(conn, "user_b", "b@example.com")

        e1 = record_signal_event(
            conn, "user_a", "MU", "value_drawdown_watch", "7.4.0", "buy_watch",
            100.0, "Yahoo", "2026-12-04", 500.0, "complete", {}, "confirm", "gpt-oss:20b",
            {"verdict": "confirm", "observation": "Drawdown 14%", "plain_language_context": "Plain English.", "buffett_way_8_tests": {"score": "6/8"}},
        )
        record_signal_event(
            conn, "user_b", "AAPL", "insider_cluster_buy", "7.4.0", "buy_watch",
            220.0, "Stooq", "2026-12-04", 500.0, "complete", {}, "wait", "gpt-oss:20b", {},
        )

        # Immutable ledger blocks updates/deletes
        with self.assertRaises(sqlite3.DatabaseError):
            conn.execute("UPDATE signal_attribution_ledger SET ticker = 'MSFT' WHERE id = ?", (e1["id"],))

        # Cross-user feedback is rejected
        with self.assertRaises(ValueError):
            record_human_feedback(conn, e1["id"], "user_b", "acted", useful_flag=True)

        # Owner can record & upsert feedback cleanly
        record_human_feedback(conn, e1["id"], "user_a", "monitoring", useful_flag=True)
        record_human_feedback(conn, e1["id"], "user_a", "acted", useful_flag=True)

        a_events = list_signal_events(conn, "user_a")
        b_events = list_signal_events(conn, "user_b")
        self.assertEqual(len(a_events), 1)
        self.assertEqual(a_events[0]["ticker"], "MU")
        self.assertEqual(a_events[0]["human_action"], "acted")
        self.assertTrue(a_events[0]["useful_flag"])
        self.assertEqual(len(b_events), 1)
        self.assertEqual(b_events[0]["ticker"], "AAPL")
        conn.close()

    def test_markets_signals_and_feedback_http_endpoints(self):
        ctx = ServerContext(self.cfg)
        ensure_user(ctx.conn, "admin_u", "admin@example.com", is_admin=True)
        ev = record_signal_event(
            ctx.conn, "admin_u", "GOOGL", "value_drawdown_watch", "7.4.0", "buy_watch",
            175.0, "Stooq EoD CSV", "2026-12-04", 500.0, "complete", {}, "confirm", "gpt-oss:20b",
            {"verdict": "confirm", "observation": "GOOGL 13% drawdown", "buffett_way_8_tests": {"score": "7/8"}},
        )
        srv = CortexHTTPServer(("127.0.0.1", 0), ctx)
        srv.server_activate()
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            r_sig = requests.get(f"{base}/api/markets/signals?limit=10", headers={"X-Cortex-User": "admin_u"}, timeout=5)
            self.assertEqual(r_sig.status_code, 200)
            payload = r_sig.json()
            self.assertTrue(payload["ok"])
            self.assertEqual(len(payload["signals"]), 1)
            self.assertEqual(payload["signals"][0]["ticker"], "GOOGL")

            r_fb = requests.post(
                f"{base}/api/markets/feedback",
                headers={"X-Cortex-User": "admin_u"},
                json={"event_id": ev["id"], "human_action": "rejected_noise", "useful_flag": False},
                timeout=5,
            )
            self.assertEqual(r_fb.status_code, 200)
            r_sig2 = requests.get(f"{base}/api/markets/signals", headers={"X-Cortex-User": "admin_u"}, timeout=5).json()
            self.assertEqual(r_sig2["signals"][0]["human_action"], "rejected_noise")
            self.assertFalse(r_sig2["signals"][0]["useful_flag"])
            self.assertEqual(r_sig2["attribution"]["useful_rate_pct"], 0.0)
        finally:
            srv.shutdown()
            srv.server_close()
            ctx.close()

    def test_compute_chart_overlays_strict_anti_lookahead_and_short_arrays(self):
        from datetime import date, timedelta

        self.assertEqual(compute_chart_overlays([]), {"sma50": [], "sma200": [], "bb_upper": [], "bb_middle": [], "bb_lower": []})
        start = date(2026, 1, 2)
        bars = [
            {"date": (start + timedelta(days=i)).isoformat(), "open": 100.0 + i, "high": 101.0 + i, "low": 99.0 + i, "close": 100.0 + i, "volume": 1000.0}
            for i in range(60)
        ]
        ov1 = compute_chart_overlays(bars)
        self.assertEqual(len(ov1["bb_upper"]), 41)  # 60 - 20 + 1
        self.assertEqual(len(ov1["sma50"]), 11)     # 60 - 50 + 1
        self.assertEqual(len(ov1["sma200"]), 0)

        # Anti-look-ahead: mutating future bar 55 must never alter overlays at earlier bars
        mutated = [dict(b) for b in bars]
        mutated[55]["close"] = 9999.0
        ov2 = compute_chart_overlays(mutated)
        self.assertEqual(ov1["sma50"][:5], ov2["sma50"][:5])
        self.assertEqual(ov1["bb_upper"][:30], ov2["bb_upper"][:30])

    def test_markets_chart_http_endpoint_validates_symbol_and_returns_overlays_and_markers(self):
        ctx = ServerContext(self.cfg)
        ensure_user(ctx.conn, "admin_u", "admin@example.com", is_admin=True)
        record_signal_event(
            ctx.conn, "admin_u", "MU", "value_drawdown_watch", "7.4.0", "buy_watch",
            105.0, "Stooq", "2026-02-15", 500.0, "complete", {}, "confirm", "gpt-oss:20b", {},
        )

        mock_bars = [
            {"date": f"2026-02-{d:02d}", "open": 100.0 + d, "high": 102.0 + d, "low": 99.0 + d, "close": 101.0 + d, "volume": 1000.0}
            for d in range(1, 26)
        ]
        orig_fetch = PriceProvider.fetch_history
        PriceProvider.fetch_history = lambda _self, sym, range_str="1y", as_of_date=None: PriceSeries(
            symbol=sym, bars=mock_bars, latest_close=mock_bars[-1]["close"], price_source="mock", source_url="https://stooq.com", price_timestamp="2026-02-25"
        )
        srv = CortexHTTPServer(("127.0.0.1", 0), ctx)
        srv.server_activate()
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            r_bad = requests.get(f"{base}/api/markets/chart?symbol=BAD%20TICKER!!", headers={"X-Cortex-User": "admin_u"}, timeout=5)
            self.assertEqual(r_bad.status_code, 400)

            r_ok = requests.get(f"{base}/api/markets/chart?symbol=mu&range=3mo", headers={"X-Cortex-User": "admin_u"}, timeout=5)
            self.assertEqual(r_ok.status_code, 200)
            body = r_ok.json()
            self.assertTrue(body["ok"])
            self.assertEqual(body["symbol"], "MU")
            self.assertEqual(len(body["bars"]), 25)
            self.assertEqual(len(body["overlays"]["bb_upper"]), 6)
            self.assertEqual(len(body["markers"]), 1)
            self.assertEqual(body["markers"][0]["time"], "2026-02-15")
        finally:
            PriceProvider.fetch_history = orig_fetch
            srv.shutdown()
            srv.server_close()
            ctx.close()


if __name__ == "__main__":
    unittest.main()
