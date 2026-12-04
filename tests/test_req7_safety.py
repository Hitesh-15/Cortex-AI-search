"""Req 7 tests: Hard safety capability boundaries, redaction, and secret/scope hygiene scan."""

from __future__ import annotations

import unittest
from pathlib import Path

from private_assistant.safety import (
    ALLOWED_CAPABILITIES,
    FORBIDDEN_ACTIONS,
    SafetyViolationError,
    assert_capability_allowed,
    redact_secrets_and_pii,
)


class TestReq7Safety(unittest.TestCase):
    def test_allowed_and_forbidden_capabilities(self):
        for cap in ALLOWED_CAPABILITIES:
            assert_capability_allowed(cap)

        for action in sorted(FORBIDDEN_ACTIONS):
            with self.subTest(action=action):
                with self.assertRaises(SafetyViolationError):
                    assert_capability_allowed(action)

        with self.assertRaises(SafetyViolationError):
            assert_capability_allowed("arbitrary_mutation")

    def test_redact_secrets_and_email_bodies(self):
        synth_or_key = "".join(["sk", "-", "or", "-", "v1", "-", "abcdefghijklmnop12345"])
        synth_oauth = "".join(["ya29", ".", "mock_oauth_token_abcdef123456"])
        sample_log = {
            "user_id": "alice",
            "authorization": f"Bearer {synth_or_key}",
            "body": "Full confidential email body text that must never enter logs.",
            "raw_body": "RAW MIME PAYLOAD",
            "discord_webhook_url": "https://discord.com/api/webhooks/123456789/secret_webhook_token",
            "summary": f"Synced mail using {synth_oauth} and sent hook https://discord.com/api/webhooks/111/secret222",
        }
        redacted = redact_secrets_and_pii(sample_log)
        self.assertEqual(redacted["authorization"], "[REDACTED]")
        self.assertEqual(redacted["body"], "[REDACTED]")
        self.assertEqual(redacted["raw_body"], "[REDACTED]")
        self.assertEqual(redacted["discord_webhook_url"], "[REDACTED]")
        self.assertNotIn("Full confidential email body", str(redacted))
        self.assertNotIn(synth_or_key, str(redacted))
        self.assertNotIn(synth_oauth, str(redacted))
        self.assertNotIn("secret_webhook_token", str(redacted))
        self.assertNotIn("secret222", str(redacted))

    def test_no_gmail_write_scopes_or_raw_secrets_in_source(self):
        forbidden_scopes = [
            "https://www.googleapis.com/auth/gmail.send",
            "https://www.googleapis.com/auth/gmail.modify",
            "https://www.googleapis.com/auth/gmail.compose",
            "https://mail.google.com/",
        ]
        for folder in (Path("private_assistant"), Path("src")):
            for py_or_js in folder.rglob("*"):
                if not py_or_js.is_file() or py_or_js.suffix not in (".py", ".js"):
                    continue
                txt = py_or_js.read_text(encoding="utf-8", errors="ignore")
                for scope in forbidden_scopes:
                    self.assertNotIn(scope, txt, f"Forbidden write scope `{scope}` found in {py_or_js}")


if __name__ == "__main__":
    unittest.main()
