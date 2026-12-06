"""Checkpoint 5 tests: Decision Attribution Ledger, Buffett memo, 5/day + 7d cooldown hygiene, counterfactual ROI & Sunday review."""

from __future__ import annotations

import json
import socketserver
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from private_assistant.config import AppConfig
from private_assistant.db import ensure_user, get_connection, init_db
from private_assistant.markets.attribution import (
    dispatch_market_alert_with_hygiene,
    evaluate_attribution_outcomes,
    record_human_feedback,
    record_signal_event,
    run_weekly_self_review,
    synthesize_local_decision_memo,
)
from private_assistant.ollama_client import OllamaClient


class _DummyPostResp:
    status_code = 204
    text = ""


class TestMarkets05AttributionAndHygiene(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=8080,
            tailscale_base_url="https://ambulkar.tail2c7788.ts.net",
            db_path=Path(self.tmpdir.name) / "m5.db",
            discord_webhook_url="https://discord.com/api/webhooks/111/mock_hook",
        )
        self.conn = get_connection(self.cfg.db_path)
        init_db(self.conn)
        ensure_user(self.conn, "u1", "u1@example.com")

    def tearDown(self):
        self.conn.close()
        self.tmpdir.cleanup()

    def test_local_ollama_decision_memo_has_buffett_score_and_plain_language(self):
        class MemoHandler(BaseHTTPRequestHandler):
            def log_message(self, *args): return
            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
                payload = {
                    "verdict": "veto",
                    "observation": "MU dropped 14% while RSI=29",
                    "evidence": ["Positive FCF"],
                    "counterevidence": ["Peer inventory spike"],
                    "market_context": "sector_wide",
                    "buffett_way_8_tests": {"score": "6/8", "tests": [{"name": "Moat", "assessment": "Cyclical"}]},
                    "scenarios": {"bull": "HBM rebound", "base": "Flat", "bear": "Margin compression"},
                    "invalidation": "FCF turns negative",
                    "plain_language_context": "HBM inventory buildup can temporarily squeeze memory margins.",
                    "next_action": "monitor",
                    "confidence_basis": "Complete price + 10-Q XBRL data",
                }
                body = json.dumps({"message": {"role": "assistant", "content": json.dumps(payload)}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = socketserver.TCPServer(("127.0.0.1", 0), MemoHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            ollama = OllamaClient(base_url=f"http://127.0.0.1:{srv.server_address[1]}", default_model="gpt-oss:20b")
            res = synthesize_local_decision_memo(ollama, "MU", "value_drawdown_watch", "MU drawdown 14%", {"data_quality": "complete"})
            memo = res["memo"]
            self.assertEqual(memo["verdict"], "veto")
            self.assertEqual(memo["buffett_way_8_tests"]["score"], "6/8")
            self.assertTrue(len(memo["plain_language_context"]) > 10)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_alert_hygiene_enforces_5_per_day_cap_7_day_cooldown_and_source_timestamp(self):
        posted = []

        def capture_post(url, json=None, timeout=10):
            posted.append(json)
            return _DummyPostResp()

        memo = {"verdict": "confirm", "observation": "Test signal", "plain_language_context": "Simple explanation.", "buffett_way_8_tests": {"score": "7/8"}}
        t0 = datetime(2026, 12, 7, 15, 0, tzinfo=timezone.utc)

        # Missing source_url or data_timestamp rejected
        bad = dispatch_market_alert_with_hygiene(self.conn, self.cfg, "u1", "MU", "value_drawdown_watch", "MU alert", memo, "", "2026-12-07", now_dt=t0, http_post=capture_post)
        self.assertFalse(bad["ok"])

        # First alert sends to Discord with source URL + data timestamp
        r1 = dispatch_market_alert_with_hygiene(self.conn, self.cfg, "u1", "MU", "value_drawdown_watch", "MU signal", memo, "https://stooq.com/mu", "2026-12-06", now_dt=t0, http_post=capture_post)
        self.assertTrue(r1["sent"])
        self.assertEqual(r1["routed_to"], "discord")
        self.assertIn("https://stooq.com/mu", json.dumps(posted[0]))
        self.assertIn("2026-12-06", json.dumps(posted[0]))

        # Same ticker+rule within 7 days suppressed by cooldown
        r_cd = dispatch_market_alert_with_hygiene(self.conn, self.cfg, "u1", "MU", "value_drawdown_watch", "MU repeat", memo, "https://stooq.com/mu", "2026-12-06", now_dt=t0 + timedelta(days=2), http_post=capture_post)
        self.assertEqual(r_cd["routed_to"], "suppressed")

        # Fill remaining daily cap (4 more distinct tickers -> total 5 Discord alerts today)
        for sym in ("GOOGL", "BRK-B", "MSFT", "AAPL"):
            r = dispatch_market_alert_with_hygiene(self.conn, self.cfg, "u1", sym, "value_drawdown_watch", f"{sym} signal", memo, f"https://stooq.com/{sym}", "2026-12-06", now_dt=t0, http_post=capture_post)
            self.assertEqual(r["routed_to"], "discord")
        self.assertEqual(len(posted), 5)

        # 6th alert same day routes to digest instead of Discord
        r6 = dispatch_market_alert_with_hygiene(self.conn, self.cfg, "u1", "NVDA", "value_drawdown_watch", "NVDA signal", memo, "https://stooq.com/NVDA", "2026-12-06", now_dt=t0, http_post=capture_post)
        self.assertEqual(r6["routed_to"], "digest")
        self.assertFalse(r6["sent"])
        self.assertEqual(len(posted), 5)

    def test_counterfactual_attribution_and_weekly_sunday_self_review(self):
        created_old = "2026-08-01T14:00:00Z"
        # Winner confirmed by Ollama
        e1 = record_signal_event(
            self.conn, "u1", "GOOGL", "value_drawdown_watch", "7.4.0", "buy_watch",
            150.0, "Stooq", "2026-07-31", 500.0, "complete", {}, "confirm", "gpt-oss:20b", {}, created_at=created_old,
        )
        # Loser correctly vetoed by Ollama (proving incremental AI veto value over rule-only)
        e2 = record_signal_event(
            self.conn, "u1", "BADCO", "trend_or_volume_anomaly", "7.4.0", "buy_watch",
            100.0, "Stooq", "2026-07-31", 500.0, "complete", {}, "veto", "gpt-oss:20b", {}, created_at=created_old,
        )
        record_human_feedback(self.conn, e1["id"], "u1", "acted", useful_flag=True, changed_my_mind=True)
        record_human_feedback(self.conn, e2["id"], "u1", "rejected_noise", useful_flag=False, changed_my_mind=True)

        prices = {"GOOGL": 195.0, "BADCO": 70.0, "SPY": 525.0}  # GOOGL +30% vs SPY +5% -> +25% alpha; BADCO -30% -> -35% alpha
        posted = []
        review = run_weekly_self_review(
            self.conn,
            self.cfg,
            "u1",
            price_fetcher=lambda s: {"price": prices[s], "source": "fixture", "timestamp": "2026-12-05T18:00:00Z"},
            http_post=lambda u, json=None, timeout=10: posted.append(json) or _DummyPostResp(),
            as_of="2026-12-05T23:00:00Z",
        )
        self.assertTrue(review["ok"])
        s = review["summary"]
        self.assertEqual(s["ollama_veto_accuracy_pct"], 100.0)
        self.assertGreater(s["ollama_confirm_avg_alpha_pct"], s["rule_only_avg_alpha_pct"])
        noisy_names = [r["rule_name"] for r in review["noisiest_rules"]]
        self.assertIn("trend_or_volume_anomaly", noisy_names)
        self.assertEqual(len(posted), 1)
        out = evaluate_attribution_outcomes(self.conn, "u1")
        self.assertEqual(out["useful_rate_pct"], 50.0)

    def test_compact_memo_evidence_distills_large_snapshot_and_records_fallback_reason(self):
        from private_assistant.markets.attribution import _build_compact_memo_evidence

        huge_snapshot = {
            "symbol": "MU",
            "is_peer_only": False,
            "data_quality": "complete",
            "missing_flags": [],
            "price_metrics": {
                "latest_close": 100.5,
                "latest_date": "2026-12-04",
                "drawdown_52w_pct": 14.2,
                "rsi14": 29.4,
                "extra_verbose_series": [i for i in range(1000)],
            },
            "price_meta": {"price_source": "Yahoo Finance Chart API (fallback)", "is_stale": False},
            "fundamentals": {"latest_filed_at": "2026-11-15", "roe_pct": 18.5, "fcf_ttm": 2500000000.0, "huge_blob": "x" * 5000},
            "insider_summary": {"open_market_buy_usd": 350000.0, "distinct_buyers_14d": 2, "buys": [{"raw": "y" * 2000}]},
            "macro": {"as_of_date": "2026-12-04", "t10y2y_flipped": False, "series": {"DGS10": {"latest_value": 5.08}, "UNRATE": {"latest_value": 4.0}}},
        }
        compact, encoded = _build_compact_memo_evidence(huge_snapshot, max_chars=1800)
        self.assertLessEqual(len(encoded), 1800)
        self.assertEqual(compact["symbol"], "MU")
        self.assertEqual(compact["fundamentals"]["roe_pct"], 18.5)
        self.assertEqual(compact["macro"]["DGS10"], 5.08)

        res_offline = synthesize_local_decision_memo(None, "MU", "value_drawdown_watch", "MU drawdown", huge_snapshot)
        self.assertEqual(res_offline["model_used"], "deterministic_fallback")
        self.assertEqual(res_offline["fallback_reason"], "no_ollama_client")
        self.assertEqual(res_offline["compact_evidence_chars"], 0)

    def test_ollama_client_fast_json_and_non_thinking_fallback(self):
        seen_bodies = []

        class ThinkCompatHandler(BaseHTTPRequestHandler):
            def log_message(self, *args): return
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length)
                req = json.loads(raw.decode("utf-8"))
                seen_bodies.append(req)
                if "think" in req and len(seen_bodies) == 1:
                    body = json.dumps({"error": "model does not support thinking"}).encode("utf-8")
                    self.send_response(400)
                else:
                    body = json.dumps({"message": {"role": "assistant", "content": '{"verdict":"wait"}'}}).encode("utf-8")
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = socketserver.TCPServer(("127.0.0.1", 0), ThinkCompatHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            ollama = OllamaClient(base_url=f"http://127.0.0.1:{srv.server_address[1]}", default_model="gemma4:12b")
            # 1st call sends format=json + think=False, gets 400 "does not support thinking", retries cleanly without think
            res = ollama.generate(prompt="Hi", system_prompt="Return JSON", data_scope="holdings", format_json=True, think=False)
            self.assertTrue(res.ok)
            self.assertEqual(len(seen_bodies), 2)
            self.assertEqual(seen_bodies[0].get("format"), "json")
            self.assertIs(seen_bodies[0].get("think"), False)
            self.assertNotIn("think", seen_bodies[1])
            self.assertEqual(seen_bodies[1].get("format"), "json")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
