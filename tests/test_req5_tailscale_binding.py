"""Req 5 tests: Tailscale/loopback bind & client IP restriction + docs/TAILSCALE.md."""

from __future__ import annotations

import unittest
from pathlib import Path

from cortex_server import start_server
from private_assistant.config import AppConfig
from private_assistant.network import (
    is_client_ip_allowed,
    is_loopback_ip,
    is_tailscale_ip,
    validate_bind_host,
)


class TestReq5TailscaleBinding(unittest.TestCase):
    def test_bind_host_rejects_public_and_wildcard_allows_loopback_and_tailscale(self):
        self.assertEqual(validate_bind_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(validate_bind_host("localhost"), "localhost")
        self.assertEqual(validate_bind_host("100.88.42.15"), "100.88.42.15")
        self.assertTrue(is_tailscale_ip("100.64.0.1"))
        self.assertTrue(is_tailscale_ip("100.127.255.254"))
        self.assertTrue(is_loopback_ip("127.0.0.1"))

        for unsafe in ("0.0.0.0", "::", "8.8.8.8", "203.0.113.10", "192.168.1.86"):
            with self.subTest(host=unsafe):
                with self.assertRaises(ValueError):
                    validate_bind_host(unsafe)

    def test_client_ip_guard_allows_only_loopback_and_tailscale_by_default(self):
        self.assertTrue(is_client_ip_allowed("127.0.0.1"))
        self.assertTrue(is_client_ip_allowed("::1"))
        self.assertTrue(is_client_ip_allowed("100.101.20.30"))
        self.assertFalse(is_client_ip_allowed("8.8.8.8"))
        self.assertFalse(is_client_ip_allowed("198.51.100.5"))
        self.assertFalse(is_client_ip_allowed("192.168.1.55", allow_lan=False))
        self.assertTrue(is_client_ip_allowed("192.168.1.55", allow_lan=True))

    def test_tailscale_documentation_complete(self):
        doc = Path("docs/TAILSCALE.md").read_text(encoding="utf-8")
        self.assertIn("Windows", doc)
        self.assertIn("100.", doc)
        self.assertIn("Phone", doc)
        self.assertIn("Share", doc)

    def test_start_server_rejects_wildcard_and_recognizes_tailscale_ip(self):
        self.assertTrue(is_tailscale_ip("100.113.122.75"))
        bad_cfg = AppConfig(host="0.0.0.0", port=0)
        with self.assertRaises(ValueError):
            start_server(config=bad_cfg)


if __name__ == "__main__":
    unittest.main()
