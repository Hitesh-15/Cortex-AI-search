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


if __name__ == "__main__":
    unittest.main()
