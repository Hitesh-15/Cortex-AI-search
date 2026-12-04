"""Req 4 tests: Discord webhook alerts, tag filtering, per-user tag config, and zero full-body leakage."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from private_assistant.config import AppConfig
from private_assistant.db import ensure_user, get_connection, init_db, update_user_settings
from private_assistant.discord_alerts import (
    DEFAULT_IMPORTANT_TAGS,
    build_alert_payload,
    dispatch_email_alert_if_important,
    should_send_alert_for_tag,
)
from private_assistant.guardrails import OutboundGuard
from private_assistant.items import create_item


class _FakeDiscordResp:
    def __init__(self, status_code: int = 204):
        self.status_code = status_code


class TestReq4DiscordAlerts(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.conn = get_connection(Path(self.tmpdir.name) / "req4.db")
        init_db(self.conn)
        ensure_user(self.conn, "u_alert", "u_alert@example.com")

    def tearDown(self):
        self.conn.close()
        self.tmpdir.cleanup()

    def test_important_tag_defaults_and_per_user_config(self):
        for tag in DEFAULT_IMPORTANT_TAGS:
            self.assertTrue(should_send_alert_for_tag(tag))
        self.assertFalse(should_send_alert_for_tag("promos"))
        self.assertFalse(should_send_alert_for_tag("deliveries"))

        # User enables deliveries alerts in settings
        update_user_settings(self.conn, "u_alert", {"alert_tags": ["bills", "deliveries"]})
        posted = []

        def capture_post(url, json=None, timeout=10):
            posted.append({"url": url, "payload": json})
            return _FakeDiscordResp(204)

        item_deliv = create_item(self.conn, "u_alert", "email", "Package Arriving", "Carrier arriving by 5 PM.", tag="deliveries")
        res_deliv = dispatch_email_alert_if_important(
            self.conn,
            "u_alert",
            default_webhook_url="https://discord.com/api/webhooks/999/mock_token",
            base_url="http://100.64.10.20:8080",
            email_record={
                "sender": "ship@carrier.example",
                "subject": "Package Arriving Today",
                "summary": "Courier scheduled between 2 PM and 5 PM.",
                "tag": "deliveries",
                "item_id": item_deliv["id"],
            },
            http_post=capture_post,
        )
        self.assertTrue(res_deliv.get("sent"))
        self.assertEqual(len(posted), 1)

        # job/career skipped for this user because they overrode alert_tags
        item_job = create_item(self.conn, "u_alert", "email", "Role Update", "Short note", tag="job/career")
        res_job = dispatch_email_alert_if_important(
            self.conn,
            "u_alert",
            default_webhook_url="https://discord.com/api/webhooks/999/mock_token",
            base_url="http://100.64.10.20:8080",
            email_record={
                "sender": "hr@corp.example",
                "subject": "Role Update",
                "summary": "Status update",
                "tag": "job/career",
                "item_id": item_job["id"],
            },
            http_post=capture_post,
        )
        self.assertFalse(res_job.get("sent"))
        self.assertEqual(len(posted), 1)

    def test_alert_contains_sender_subject_summary_tag_deeplink_and_never_body(self):
        captured = []

        def capture_post(url, json=None, timeout=10):
            captured.append(json)
            return _FakeDiscordResp(204)

        item = create_item(self.conn, "u_alert", "email", "Utility Bill Due", "Electric bill 120 USD due Friday.", tag="bills")
        res = dispatch_email_alert_if_important(
            self.conn,
            "u_alert",
            default_webhook_url="https://discord.com/api/webhooks/111/mock_hook",
            base_url="http://100.77.88.99:8080",
            email_record={
                "sender": "billing@power.example",
                "subject": "Utility Bill Due",
                "summary": "Electric bill 120 USD due Friday.",
                "tag": "bills",
                "item_id": item["id"],
                "body": "SECRET_EMAIL_BODY_ACCOUNT_NUMBER_999888777",
                "raw_body": "RAW_BODY_DO_NOT_SEND",
            },
            http_post=capture_post,
        )
        self.assertTrue(res["sent"])
        payload_str = json.dumps(captured[0])
        self.assertIn("billing@power.example", payload_str)
        self.assertIn("Utility Bill Due", payload_str)
        self.assertIn("Electric bill 120 USD due Friday.", payload_str)
        self.assertIn("bills", payload_str)
        self.assertIn(f"http://100.77.88.99:8080/items/{item['id']}", payload_str)
        self.assertNotIn("SECRET_EMAIL_BODY_ACCOUNT_NUMBER_999888777", payload_str)
        self.assertNotIn("RAW_BODY_DO_NOT_SEND", payload_str)
        # Ensure webhook URL validates through OutboundGuard
        self.assertTrue(OutboundGuard.validate_url("https://discord.com/api/webhooks/111/mock_hook", purpose="discord"))

    def test_missing_webhook_returns_actionable_error(self):
        item = create_item(self.conn, "u_alert", "email", "Bill", "Due", tag="bills")
        res = dispatch_email_alert_if_important(
            self.conn,
            "u_alert",
            default_webhook_url="",
            base_url="http://127.0.0.1:8080",
            email_record={
                "sender": "x@y.com",
                "subject": "Bill",
                "summary": "Due tomorrow",
                "tag": "bills",
                "item_id": item["id"],
            },
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "DISCORD_WEBHOOK_MISSING")
        self.assertIn("DISCORD_WEBHOOK_URL", res["next_step"])

    def test_placeholder_tailscale_url_falls_back_to_local_host(self):
        with patch.dict(os.environ, {"CORTEX_HOST": "127.0.0.1", "CORTEX_PORT": "8080", "CORTEX_TAILSCALE_BASE_URL": "http://100.x.y.z:8080"}, clear=False):
            cfg = AppConfig.from_env(env_path=Path(self.tmpdir.name) / "nonexistent.env")
        self.assertEqual(cfg.tailscale_base_url, "http://127.0.0.1:8080")
        payload = build_alert_payload("itm_1", "Test", "Summary", "bills", base_url="http://100.x.y.z:8080")
        self.assertEqual(payload["embeds"][0]["url"], "http://127.0.0.1:8080/items/itm_1")


if __name__ == "__main__":
    unittest.main()
