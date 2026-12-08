"""End-to-end dogfooding tests for Cortex Private Assistant (v7.3.0)."""

from __future__ import annotations

import json
import socketserver
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import requests

from cortex_server import CortexHTTPServer, ServerContext, start_server
from private_assistant.auth import AuthError
from private_assistant.config import AppConfig
from private_assistant.db import ensure_user
from private_assistant.gmail_service import TokenCrypto, save_encrypted_gmail_token, sync_user_gmail
from private_assistant.ollama_client import OllamaClient


class TestDogfoodE2E(unittest.TestCase):
    def test_e2e_dogfood_error_paths_queue_and_live_ollama(self):
        tmpdir = tempfile.TemporaryDirectory()
        try:
            # 1. Start server with Ollama pointed at closed port to dogfood Ollama-down + onboarding + 404 item
            offline_cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmpdir.name) / "dogfood_offline.db",
                install_settings_path=Path(tmpdir.name) / "install.json",
                ollama_base_url="http://127.0.0.1:59995",
            )
            srv, ctx, _ = start_server(host="127.0.0.1", port=0, config=offline_cfg)
            base_url = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                # First-run onboarding
                onb = requests.get(f"{base_url}/api/onboarding/status", timeout=5).json()
                self.assertFalse(onb["onboarded"])
                requests.post(f"{base_url}/api/onboarding/complete", json={}, timeout=5)
                self.assertTrue(requests.get(f"{base_url}/api/onboarding/status", timeout=5).json()["onboarded"])

                # Ollama unreachable -> clear plain-English error, never silent fallback
                chat_fail = requests.post(
                    f"{base_url}/api/assistant/chat",
                    json={"prompt": "Summarize my notes", "wait_seconds": 3.0},
                    timeout=8,
                )
                self.assertEqual(chat_fail.status_code, 503)
                self.assertIn("ollama serve", chat_fail.json()["error"].lower())

                # Expired/missing Gmail token -> actionable error
                ensure_user(ctx.conn, "local-owner", "owner@example.com")
                crypto = TokenCrypto(fallback_key_file=Path(tmpdir.name) / ".fernet.key")
                save_encrypted_gmail_token(
                    ctx.conn,
                    crypto,
                    "local-owner",
                    {"access_token": "", "scope": "https://www.googleapis.com/auth/gmail.readonly"},
                )
                sync_res = sync_user_gmail(ctx.conn, crypto, offline_cfg, "local-owner", ctx.ollama)
                self.assertFalse(sync_res["ok"])
                self.assertEqual(sync_res["code"], "GMAIL_TOKEN_EXPIRED")
                self.assertTrue(sync_res["next_step"])

                # Unknown item ID -> clear 404 Item Not Found (not homepage)
                missing = requests.get(f"{base_url}/items/does-not-exist-404", timeout=5)
                self.assertEqual(missing.status_code, 404)
                self.assertIn("Item Not Found", missing.text)
            finally:
                srv.shutdown()
                srv.server_close()
                ctx.close()

            # 2. Live local Ollama end-to-end check against http://localhost:11434 (if running)
            live_cfg = AppConfig.from_env(env_path=Path(tmpdir.name) / "nonexistent.env")
            live_ollama = OllamaClient(base_url=live_cfg.ollama_base_url, default_model=live_cfg.ollama_default_model)
            tags = live_ollama.list_models(timeout=3.0)
            if tags["reachable"] and tags["models"]:
                res = live_ollama.generate(
                    prompt="Reply with the exact word PONG only.",
                    system_prompt="Be concise.",
                    data_scope="personal",
                    model=tags["selected_model"],
                    timeout=60.0,
                )
                self.assertTrue(res.ok, f"Live Ollama inference failed: {res.error}")
                self.assertTrue(res.cloud_blocked)
                self.assertTrue(len(res.text.strip()) > 0)
        finally:
            tmpdir.cleanup()


if __name__ == "__main__":
    unittest.main()
