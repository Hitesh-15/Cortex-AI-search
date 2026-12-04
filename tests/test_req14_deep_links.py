"""Req 14 tests: Stable /items/<id> deep links, separate original source URL, and clear 404 Item Not Found."""

from __future__ import annotations

import socketserver
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import requests

from cortex_server import start_server
from private_assistant.config import AppConfig
from private_assistant.discord_alerts import build_alert_payload, send_discord_alert
from private_assistant.items import build_item_url, create_item


class TestReq14DeepLinks(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            tailscale_base_url="http://100.99.88.77:8080",
            db_path=Path(self.tmpdir.name) / "req14.db",
            install_settings_path=Path(self.tmpdir.name) / "install.json",
        )
        self.srv, self.ctx, _ = start_server(host="127.0.0.1", port=0, config=self.cfg)
        self.base_url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.ctx.close()
        self.tmpdir.cleanup()

    def test_alert_payload_links_to_item_route_and_original_source_separately(self):
        item = create_item(
            self.ctx.conn,
            user_id="local-owner",
            item_type="advisor_alert",
            title="Fed Rate Decision Summary",
            summary="Minutes show steady policy stance.",
            tag="macro",
            source_url="https://www.sec.gov/Archives/example-filing",
        )
        payload = build_alert_payload(
            item_id=item["id"],
            title=item["title"],
            summary=item["summary"],
            tag=item["tag"],
            base_url=self.cfg.tailscale_base_url,
            source_url=item["source_url"],
        )
        expected_item_url = f"http://100.99.88.77:8080/items/{item['id']}"
        self.assertEqual(payload["embeds"][0]["url"], expected_item_url)
        self.assertNotIn("https://ai.ambulkar.com", str(payload))
        self.assertIn(expected_item_url, payload["content"])
        self.assertIn("https://www.sec.gov/Archives/example-filing", payload["content"])
        field_names = {f["name"] for f in payload["embeds"][0]["fields"]}
        self.assertIn("Item Link", field_names)
        self.assertIn("Original Source", field_names)

    def test_valid_item_renders_200_and_unknown_item_renders_404_not_homepage(self):
        created = requests.post(
            f"{self.base_url}/api/items",
            json={
                "item_type": "email",
                "title": "Offer Follow-up",
                "summary": "Recruiter asked for Tuesday slot.",
                "tag": "job/career",
                "source_url": "https://careers.example.com/req-42",
            },
            timeout=5,
        )
        self.assertEqual(created.status_code, 200)
        item_id = created.json()["item"]["id"]

        # Valid item page -> 200 with item details and original source link
        page = requests.get(f"{self.base_url}/items/{item_id}", timeout=5)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Offer Follow-up", page.text)
        self.assertIn("https://careers.example.com/req-42", page.text)

        # Unknown/deleted item -> clear 404 "Item Not Found" page, NEVER homepage
        missing_html = requests.get(f"{self.base_url}/items/nonexistent-id-999", timeout=5)
        self.assertEqual(missing_html.status_code, 404)
        self.assertIn("Item Not Found", missing_html.text)
        self.assertNotIn('id="searchInput"', missing_html.text)

        missing_api = requests.get(f"{self.base_url}/api/items/nonexistent-id-999", timeout=5)
        self.assertEqual(missing_api.status_code, 404)
        self.assertEqual(missing_api.json()["error"], "Item Not Found")

    def test_legacy_files_no_longer_send_discord_alerts_to_homepage(self):
        bot_py = Path("cortex_bot.py").read_text(encoding="utf-8")
        self.assertNotIn('https://ai.ambulkar.com/?q=', bot_py)
        auto_js = Path("src/core/autonomous_bot.js").read_text(encoding="utf-8")
        self.assertNotIn('https://ai.ambulkar.com/?q=', auto_js)
        app_js = Path("app.js").read_text(encoding="utf-8")
        self.assertNotIn('https://ai.ambulkar.com/?q=', app_js)


if __name__ == "__main__":
    unittest.main()
