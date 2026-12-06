"""Req 16 tests: Append-only immutable scorecard ledger triggers, 30/90/180d SPY evaluation, and dashboard."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import requests

from cortex_server import start_server
from private_assistant.config import AppConfig
from private_assistant.db import ensure_user
from private_assistant.markets.attribution import record_signal_event
from private_assistant.scorecard import (
    evaluate_due_calls,
    get_scorecard_dashboard,
    record_call,
    send_monthly_scorecard_summary,
)


class _DummyHookResp:
    status_code = 204


class TestReq16Scorecard(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            tailscale_base_url="http://100.44.55.66:8080",
            db_path=Path(self.tmpdir.name) / "req16.db",
            install_settings_path=Path(self.tmpdir.name) / "install.json",
            discord_webhook_url="https://discord.com/api/webhooks/111/mock_score",
        )
        self.srv, self.ctx, _ = start_server(host="127.0.0.1", port=0, config=self.cfg)
        self.base_url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        ensure_user(self.ctx.conn, "local-owner", "owner@example.com")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.ctx.close()
        self.tmpdir.cleanup()

    def test_append_only_ledger_blocks_sql_update_and_delete(self):
        entry = record_call(
            self.ctx.conn,
            "local-owner",
            asset="MSFT",
            action="buy",
            price_at_call=400.0,
            price_source="test_fixture",
            price_timestamp="2026-01-01T10:00:00Z",
            reasoning="Strong cloud backlog expansion.",
            source_links=["https://www.sec.gov/Archives/msft-q2"],
            spy_price_at_call=500.0,
            position_size_usd=10000.0,
            created_at="2026-01-01T10:00:00Z",
        )
        with self.assertRaises((sqlite3.IntegrityError, sqlite3.OperationalError)):
            self.ctx.conn.execute("UPDATE scorecard_ledger SET action = 'wait' WHERE id = ?", (entry["id"],))
        with self.assertRaises((sqlite3.IntegrityError, sqlite3.OperationalError)):
            self.ctx.conn.execute("DELETE FROM scorecard_ledger WHERE id = ?", (entry["id"],))

        row = self.ctx.conn.execute("SELECT action FROM scorecard_ledger WHERE id = ?", (entry["id"],)).fetchone()
        self.assertEqual(row["action"], "buy")

    def test_30_90_180_day_evaluation_vs_spy_and_no_action_plus_discord_summary(self):
        record_call(
            self.ctx.conn,
            "local-owner",
            asset="NVDA",
            action="buy",
            price_at_call=100.0,
            price_source="test_fixture",
            price_timestamp="2026-01-01T00:00:00Z",
            reasoning="Data center capex acceleration.",
            source_links=["https://www.sec.gov/Archives/nvda-10k"],
            spy_price_at_call=500.0,
            position_size_usd=10000.0,
            created_at="2026-01-01T00:00:00Z",
        )

        # Evaluate 200 days later (all 3 horizons due: 30d, 90d, 180d)
        def fixture_quotes(sym: str) -> dict:
            if sym == "NVDA":
                return {"price": 125.0, "source": "test_fixture", "timestamp": "2026-07-20T00:00:00Z"}
            return {"price": 550.0, "source": "test_fixture", "timestamp": "2026-07-20T00:00:00Z"}

        ev = evaluate_due_calls(self.ctx.conn, "local-owner", price_fetcher=fixture_quotes, as_of="2026-07-20T00:00:00Z")
        self.assertEqual(ev["newly_evaluated_count"], 3)

        dash = get_scorecard_dashboard(self.ctx.conn, "local-owner")
        self.assertEqual(dash["total_calls"], 1)
        self.assertEqual(dash["total_evaluations"], 3)
        self.assertEqual(dash["hit_rate_pct"], 100.0)
        # NVDA +25%, SPY +10% => Alpha +15%, dollar impact $2500 x 3 horizons (since each horizon recorded independent benchmark snapshot)
        self.assertAlmostEqual(dash["avg_alpha_vs_spy_pct"], 15.0, places=2)

        # Seed one signal for local-owner and one for other-user to assert isolation on /scorecard
        ensure_user(self.ctx.conn, "other-user", "other@example.com")
        record_signal_event(
            self.ctx.conn, "local-owner", "AAPL", "value_drawdown_watch", "7.4.0", "buy_watch",
            190.0, "Stooq EoD CSV", "2026-07-19", 550.0, "complete", {}, "confirm", "gpt-oss:20b",
            {"verdict": "confirm", "observation": "AAPL drawdown setup", "plain_language_context": "Plain context.", "buffett_way_8_tests": {"score": "7/8"}},
        )
        record_signal_event(
            self.ctx.conn, "other-user", "SECRETCO", "value_drawdown_watch", "7.4.0", "buy_watch",
            50.0, "Stooq", "2026-07-19", 550.0, "complete", {}, "wait", "gpt-oss:20b", {},
        )

        # Dashboard HTML renders 200 with Glassmorphism layout, guide, calls & user-scoped Markets signals
        page = requests.get(f"{self.base_url}/scorecard", timeout=5)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Prove-It Scorecard", page.text)
        self.assertIn("What Is the Prove-It Scorecard", page.text)
        self.assertIn("Record Call", page.text)
        self.assertIn("Evaluate Due Calls", page.text)
        self.assertIn('name="viewport"', page.text)
        self.assertIn("NVDA", page.text)
        self.assertIn("AAPL", page.text)
        self.assertNotIn("SECRETCO", page.text)

        # Monthly Discord summary uses /items/<id> deep link
        hooks = []

        def fake_post(url, json=None, timeout=10):
            hooks.append(json)
            return _DummyHookResp()

        monthly = send_monthly_scorecard_summary(self.ctx.conn, self.cfg, "local-owner", http_post=fake_post)
        self.assertTrue(monthly["alert"]["sent"])
        self.assertIn(f"http://100.44.55.66:8080/items/{monthly['item_id']}", json.dumps(hooks[0]))


if __name__ == "__main__":
    unittest.main()
