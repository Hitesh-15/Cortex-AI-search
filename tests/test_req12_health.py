"""Req 12 tests: /health JSON & HTML dashboard and always-on Windows laptop documentation."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import requests

from cortex_server import start_server
from private_assistant.config import AppConfig


class TestReq12Health(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=Path(self.tmpdir.name) / "req12.db",
            install_settings_path=Path(self.tmpdir.name) / "install.json",
            ollama_base_url="http://127.0.0.1:59993",
            fred_api_key="dummy_fred_secret_should_never_leak",
            sec_user_agent_email="secondary_test@example.com",
            discord_webhook_url="https://discord.com/api/webhooks/111/secret_token_never_leak",
        )
        self.srv, self.ctx, _ = start_server(host="127.0.0.1", port=0, config=self.cfg)
        self.base_url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.ctx.close()
        self.tmpdir.cleanup()

    def test_health_json_and_html_endpoints(self):
        j_resp = requests.get(f"{self.base_url}/health?format=json", timeout=5)
        self.assertEqual(j_resp.status_code, 200)
        data = j_resp.json()
        self.assertTrue(data["ok"])
        self.assertTrue(data.get("timestamp_utc"))
        self.assertEqual(data["components"]["database"]["status"], "ok")
        self.assertTrue(data["components"]["network"]["tailscale_only"])
        self.assertEqual(data["components"]["ollama"]["status"], "offline")
        self.assertTrue(data["components"]["discord"]["configured_in_env"])
        self.assertFalse(data["components"]["openrouter"]["configured_in_env"])
        self.assertIn("markets", data["components"])
        self.assertFalse(data["components"]["markets"]["enabled"])
        self.assertEqual(data["components"]["markets"]["calls_today"], 0)
        self.assertEqual(data["components"]["markets"]["signals_logged"], 0)
        self.assertIn("security", data["components"])
        self.assertTrue(data["components"]["security"]["cloud_personal_data_blocked"])
        self.assertTrue(data["components"]["security"]["sec_ua_configured"])
        self.assertTrue(data["components"]["security"]["fred_key_configured"])
        self.assertIn("ollama serve", " ".join(data["degraded_reasons"]).lower())

        # Secrets must NEVER leak in /health JSON or HTML
        self.assertNotIn("dummy_fred_secret_should_never_leak", j_resp.text)
        self.assertNotIn("secondary_test@example.com", j_resp.text)
        self.assertNotIn("secret_token_never_leak", j_resp.text)

        h_resp = requests.get(f"{self.base_url}/health", timeout=5)
        self.assertEqual(h_resp.status_code, 200)
        self.assertIn("Cortex System Health", h_resp.text)
        self.assertIn("Auto 10s", h_resp.text)
        self.assertIn("Markets 24&times;7 Worker", h_resp.text)
        self.assertIn("/health?format=json", h_resp.text)
        self.assertIn('name="viewport"', h_resp.text)
        self.assertNotIn("dummy_fred_secret_should_never_leak", h_resp.text)
        self.assertNotIn("secondary_test@example.com", h_resp.text)
        self.assertNotIn("secret_token_never_leak", h_resp.text)

    def test_tailscale_doc_has_always_on_windows_setup(self):
        doc = Path("docs/TAILSCALE.md").read_text(encoding="utf-8")
        self.assertIn("powercfg", doc)
        self.assertIn("LIDACTION", doc)
        self.assertIn("schtasks", doc)
        self.assertIn("ollama serve", doc)


if __name__ == "__main__":
    unittest.main()
