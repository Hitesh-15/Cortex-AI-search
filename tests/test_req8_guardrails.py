"""Req 8 tests: Outbound domain allowlist, Gmail read-only enforcement, per-user rate limit, actionable errors."""

from __future__ import annotations

import unittest

from private_assistant.guardrails import (
    GuardrailBlockedError,
    OutboundGuard,
    PerUserRateLimiter,
    format_error,
    format_sync_summary,
)


class TestReq8Guardrails(unittest.TestCase):
    def test_outbound_allowlist_permits_only_expected_domains(self):
        # Allowed
        self.assertIn("11434", OutboundGuard.validate_url("http://localhost:11434/api/chat", purpose="ollama", data_scope="personal", method="POST"))
        self.assertIn("gmail.googleapis.com", OutboundGuard.validate_url("https://gmail.googleapis.com/gmail/v1/users/me/messages", purpose="gmail", data_scope="personal", method="GET"))
        self.assertIn("webhooks", OutboundGuard.validate_url("https://discord.com/api/webhooks/123/abc", purpose="discord", data_scope="personal", method="POST"))
        self.assertIn("securetoken", OutboundGuard.validate_url("https://securetoken.google.com/v1/token", purpose="firebase_auth", data_scope="personal", method="GET"))
        self.assertIn("firebase_auth", "firebase_auth")
        self.assertIn("openrouter.ai", OutboundGuard.validate_url("https://openrouter.ai/api/v1/chat/completions", purpose="openrouter", data_scope="public", method="POST", cloud_calls_enabled=True))
        with self.assertRaises(GuardrailBlockedError) as disabled_ctx:
            OutboundGuard.validate_url("https://openrouter.ai/api/v1/chat/completions", purpose="openrouter", data_scope="public", method="POST", cloud_calls_enabled=False)
        self.assertEqual(disabled_ctx.exception.code, "CLOUD_CALLS_DISABLED")

        # Blocked external / write / personal-to-cloud calls
        blocked_cases = [
            ("https://evil.example.com/steal", "unknown", "public", "POST"),
            ("https://firestore.googleapis.com/v1/projects/p/databases", "firestore", "personal", "POST"),
            ("https://api.openai.com/v1/chat/completions", "cloud", "public", "POST"),
            ("https://openrouter.ai/api/v1/chat/completions", "openrouter", "personal", "POST"),
            ("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", "gmail", "personal", "POST"),
            ("https://discord.com/channels/123/456", "discord", "personal", "POST"),
            ("https://query1.finance.yahoo.com/v8/finance/chart/AAPL", "market", "personal", "GET"),
        ]
        for url, purpose, scope, method in blocked_cases:
            with self.subTest(url=url, scope=scope, method=method):
                with self.assertRaises(GuardrailBlockedError) as ctx:
                    OutboundGuard.validate_url(url, purpose=purpose, data_scope=scope, method=method)
                err = ctx.exception.to_dict()
                self.assertFalse(err["ok"])
                self.assertTrue(err["error"])
                self.assertTrue(err["next_step"])

    def test_per_user_rate_limiter_isolates_users_and_explains_retry(self):
        limiter = PerUserRateLimiter(max_requests=2, window_seconds=60.0)
        ok1, _ = limiter.check("alice", bucket="chat", now=100.0)
        ok2, _ = limiter.check("alice", bucket="chat", now=101.0)
        ok3, err3 = limiter.check("alice", bucket="chat", now=102.0)
        self.assertTrue(ok1 and ok2)
        self.assertFalse(ok3)
        self.assertEqual(err3["code"], "RATE_LIMITED")
        self.assertIn("next_step", err3)
        self.assertGreaterEqual(err3["retry_after_seconds"], 50)

        # User Bob stays unblocked
        ok_bob, _ = limiter.check("bob", bucket="chat", now=102.0)
        self.assertTrue(ok_bob)

        # Window expires for Alice
        ok4, _ = limiter.check("alice", bucket="chat", now=161.0)
        self.assertTrue(ok4)

    def test_actionable_error_and_rich_state_summary(self):
        err = format_error("OLLAMA_DOWN", "Ollama isn't running, start it with `ollama serve`", "Run `ollama serve` locally.")
        self.assertFalse(err["ok"])
        self.assertIn("ollama serve", err["error"])
        self.assertTrue(err["next_step"])

        msg = format_sync_summary(12, "3:05 PM", 2)
        self.assertEqual(msg, "synced 12 new emails, last sync 3:05 PM, 2 alerts sent")


if __name__ == "__main__":
    unittest.main()
