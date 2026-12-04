"""Req 15 tests: Stage 2 private advisor loop, public anonymizer, Buffett Way 8-test checklist, and Discord deep links."""

from __future__ import annotations

import json
import socketserver
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from private_assistant.advisor import (
    BUFFETT_WAY_8_TESTS,
    anonymize_for_public_escalation,
    fetch_public_news_cards,
    generate_research_ideas,
    store_news_cards,
    upsert_holding,
)
from private_assistant.config import AppConfig
from private_assistant.db import ensure_user, get_connection, init_db
from private_assistant.ollama_client import OllamaClient


class _DummyXmlResp:
    def __init__(self, xml_text: str):
        self.status_code = 200
        self.text = xml_text


class _DummyHookResp:
    status_code = 204


class TestReq15AdvisorLoop(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=8080,
            tailscale_base_url="http://100.55.66.77:8080",
            db_path=Path(self.tmpdir.name) / "req15.db",
            discord_webhook_url="https://discord.com/api/webhooks/111/mock_hook",
        )
        self.conn = get_connection(self.cfg.db_path)
        init_db(self.conn)
        ensure_user(self.conn, "alice", "alice@example.com")

    def tearDown(self):
        self.conn.close()
        self.tmpdir.cleanup()

    def test_anonymizer_strips_amounts_accounts_and_identifiers(self):
        raw = {
            "ticker": "MSFT",
            "topic": "markets",
            "account_label": "Fidelity Brokerage 9981",
            "question": "I hold 400 shares worth $168,000 in my Fidelity Brokerage 9981 Roth IRA under alice@example.com. What is MSFT FCF trend?",
        }
        anon = anonymize_for_public_escalation(raw)
        serialized = json.dumps(anon)
        self.assertEqual(anon["ticker"], "MSFT")
        self.assertNotIn("168,000", serialized)
        self.assertNotIn("400 shares", serialized)
        self.assertNotIn("Fidelity", serialized)
        self.assertNotIn("9981", serialized)
        self.assertNotIn("Roth IRA", serialized)
        self.assertNotIn("alice@example.com", serialized)
        self.assertIn("MSFT FCF trend?", serialized)

    def test_public_news_fetch_never_receives_user_holdings(self):
        upsert_holding(
            self.conn,
            "alice",
            "stocks",
            "SECRET_HOLDING_TICKER_XYZ",
            quantity=999,
            cost_basis=50.0,
            account_label="SecretAccountABC",
            price_source="fixture",
        )
        requested_urls = []

        def fake_rss_get(url, headers=None, timeout=10):
            requested_urls.append(url)
            return _DummyXmlResp(
                "<rss><channel><item><title>Macro Rates Hold Steady</title>"
                "<link>https://feeds.finance.yahoo.com/story-1</link>"
                "<description>Central bank policy note</description>"
                "<pubDate>2026-12-01T12:00:00Z</pubDate></item></channel></rss>"
            )

        res = fetch_public_news_cards(self.conn, topics=["macro"], http_get=fake_rss_get)
        self.assertTrue(res["ok"])
        self.assertEqual(res["fetched_count"], 1)
        all_urls = " ".join(requested_urls)
        self.assertNotIn("SECRET_HOLDING_TICKER_XYZ", all_urls)
        self.assertNotIn("SecretAccountABC", all_urls)
        self.assertNotIn("999", all_urls)

    def test_local_advisor_matches_holdings_outputs_full_checklist_and_alerts(self):
        upsert_holding(
            self.conn,
            "alice",
            "stocks",
            "AAPL",
            quantity=10,
            cost_basis=210.0,
            account_label="Taxable",
            price_source="test_fixture",
            price_timestamp="2026-12-01T12:00:00Z",
        )
        store_news_cards(
            self.conn,
            [
                {
                    "id": "fix_aapl_1",
                    "topic": "markets",
                    "title": "AAPL services revenue grows while insider Form 4 stays steady",
                    "summary": "Public filing shows steady services gross margin expansion.",
                    "source_name": "TEST_FIXTURE_SEC",
                    "source_url": "https://www.sec.gov/Archives/test-aapl-fixture",
                    "published_at": "2026-12-01T10:00:00Z",
                }
            ],
        )

        # Mock local Ollama returning structured advisor checklist JSON
        class AdvisorOllamaHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
                payload = {
                    "summary": "AAPL shows durable services margin; review valuation vs 5Y median.",
                    "forward_guidance_and_estimates": "Double-digit services consensus.",
                    "valuation_vs_history": "Trades slightly above 5Y P/E average.",
                    "holder_insider_changes_qoq_yoy": "Institutional weight stable QoQ.",
                    "customer_concentration": "Broad consumer hardware base.",
                    "analyst_sentiment": "Consensus overweight with rising FY estimates.",
                    "vix_and_options_positioning": "VIX benign; balanced call/put skew.",
                    "macro_backdrop": "Stable short-term yields support tech cash flows.",
                    "buffett_way_score_and_8_tests": {
                        "score": "7/8",
                        "tests": [{"name": t, "assessment": "Pass (fixture)"} for t in BUFFETT_WAY_8_TESTS],
                    },
                    "bear_case": "China hardware cyclicality and regulatory app-store scrutiny.",
                    "plain_language_glossary": "P/E ratio compares share price to yearly profit per share.",
                }
                body = json.dumps({"message": {"role": "assistant", "content": json.dumps(payload)}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = socketserver.TCPServer(("127.0.0.1", 0), AdvisorOllamaHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        sent_hooks = []
        try:
            ollama = OllamaClient(base_url=f"http://127.0.0.1:{srv.server_address[1]}", default_model="gpt-oss:20b")

            def fake_post(url, json=None, timeout=10):
                sent_hooks.append(json)
                return _DummyHookResp()

            res = generate_research_ideas(self.conn, self.cfg, "alice", ollama, http_post=fake_post)
            self.assertTrue(res["ok"])
            self.assertEqual(res["generated_count"], 1)
            self.assertEqual(res["alerts_sent"], 1)
            sug = res["suggestions"][0]
            chk = sug["checklist"]
            for required_key in (
                "forward_guidance_and_estimates",
                "valuation_vs_history",
                "holder_insider_changes_qoq_yoy",
                "customer_concentration",
                "analyst_sentiment",
                "vix_and_options_positioning",
                "macro_backdrop",
                "buffett_way_score_and_8_tests",
                "bear_case",
                "plain_language_glossary",
            ):
                self.assertIn(required_key, chk)
            self.assertEqual(len(chk["buffett_way_score_and_8_tests"]["tests"]), 8)

            # Verify Discord alert uses deep link + separate original source URL
            hook_str = json.dumps(sent_hooks[0])
            self.assertIn(f"http://100.55.66.77:8080/items/{sug['item_id']}", hook_str)
            self.assertIn("https://www.sec.gov/Archives/test-aapl-fixture", hook_str)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
