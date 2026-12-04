"""Req 9 tests: Per-user redacted action log and assistant Q&A on action logs."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import requests

from cortex_server import start_server
from private_assistant.action_log import answer_log_question, get_user_logs, log_action
from private_assistant.config import AppConfig
from private_assistant.db import ensure_user


class TestReq9ActionLog(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=Path(self.tmpdir.name) / "req9.db",
            install_settings_path=Path(self.tmpdir.name) / "install.json",
        )
        self.srv, self.ctx, _ = start_server(host="127.0.0.1", port=0, config=self.cfg)
        self.base_url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.ctx.close()
        self.tmpdir.cleanup()

    def test_redaction_user_isolation_and_log_qa(self):
        ensure_user(self.ctx.conn, "alice", "alice@example.com")
        ensure_user(self.ctx.conn, "bob", "bob@example.com")

        synth_token = "".join(["ya29", ".", "mock_secret_token_do_not_log"])
        log_action(
            self.ctx.conn,
            "alice",
            "gmail_scheduler",
            "gmail_sync",
            "success",
            f"synced 3 new emails, last sync 3:05 PM, 1 alert sent using {synth_token}",
            details={"body": "FULL EMAIL BODY SECRET", "discord_webhook_url": "https://discord.com/api/webhooks/1/secret"},
        )
        log_action(
            self.ctx.conn,
            "alice",
            "discord_alerts",
            "discord_alert_skipped",
            "skipped",
            "Tag `promos` not in alert tags ['job/career', 'bills', 'needs-reply']",
        )

        # Verify redaction + user isolation
        alice_logs = get_user_logs(self.ctx.conn, "alice")
        self.assertEqual(len(alice_logs), 2)
        blob = str(alice_logs)
        self.assertNotIn(synth_token, blob)
        self.assertNotIn("FULL EMAIL BODY SECRET", blob)
        self.assertEqual(get_user_logs(self.ctx.conn, "bob"), [])

        # Assistant Q&A over HTTP
        alice_h = {"X-Cortex-User": "alice"}
        bob_h = {"X-Cortex-User": "bob"}

        q_sync = requests.post(f"{self.base_url}/api/logs/ask", headers=alice_h, json={"question": "Did my Gmail sync run?"}, timeout=5).json()
        self.assertIn("synced 3 new emails", q_sync["answer"])

        q_alert = requests.post(f"{self.base_url}/api/logs/ask", headers=alice_h, json={"question": "Why didn't I get an alert?"}, timeout=5).json()
        self.assertIn("promos", q_alert["answer"])

        # Bob sees empty log via HTTP
        bob_res = requests.get(f"{self.base_url}/api/logs", headers=bob_h, timeout=5).json()
        self.assertEqual(bob_res["logs"], [])


if __name__ == "__main__":
    unittest.main()
