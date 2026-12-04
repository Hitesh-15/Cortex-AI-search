"""Req 10 tests: First-run onboarding status/completion and Troubleshooting Help page."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import requests

from cortex_server import start_server
from private_assistant.config import AppConfig


class TestReq10OnboardingAndHelp(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=Path(self.tmpdir.name) / "req10.db",
            install_settings_path=Path(self.tmpdir.name) / "install.json",
        )
        self.srv, self.ctx, _ = start_server(host="127.0.0.1", port=0, config=self.cfg)
        self.base_url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.ctx.close()
        self.tmpdir.cleanup()

    def test_first_run_onboarding_flow(self):
        headers = {"X-Cortex-User": "new_friend"}
        status_res = requests.get(f"{self.base_url}/api/onboarding/status", headers=headers, timeout=5)
        self.assertEqual(status_res.status_code, 200)
        data = status_res.json()
        self.assertFalse(data["onboarded"])
        self.assertIn("Welcome", data["greeting"])
        self.assertGreaterEqual(len(data["capabilities"]), 3)
        step_ids = {s["id"] for s in data["steps"]}
        self.assertIn("connect_gmail", step_ids)
        self.assertIn("configure_alerts", step_ids)

        done_res = requests.post(f"{self.base_url}/api/onboarding/complete", headers=headers, json={}, timeout=5)
        self.assertEqual(done_res.status_code, 200)
        self.assertTrue(done_res.json()["onboarded"])

        status_after = requests.get(f"{self.base_url}/api/onboarding/status", headers=headers, timeout=5).json()
        self.assertTrue(status_after["onboarded"])

    def test_help_page_covers_all_required_common_issues(self):
        for route in ("/help", "/help.html"):
            resp = requests.get(f"{self.base_url}{route}", timeout=5)
            self.assertEqual(resp.status_code, 200)
            body = resp.text.lower()
            self.assertIn("ollama", body)
            self.assertIn("sleep", body)
            self.assertIn("tailscale", body)
            self.assertIn("gmail", body)
            self.assertIn("discord", body)


if __name__ == "__main__":
    unittest.main()
