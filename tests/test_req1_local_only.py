"""Req 1 tests: Local Ollama routing, dynamic model list, offline error, and personal-data cloud block."""

from __future__ import annotations

import json
import socketserver
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from private_assistant.config import AppConfig, load_install_settings, save_install_settings
from private_assistant.ollama_client import (
    OllamaClient,
    choose_model,
    classify_data_scope,
)


def _start_mock_ollama(models: list[str], reply: str = "Local mock OK", fail_chat: bool = False):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path == "/api/tags":
                body = json.dumps({"models": [{"name": m} for m in models]}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0") or "0")
            _ = self.rfile.read(length) if length else b""
            if self.path == "/api/chat":
                if fail_chat:
                    self.send_response(503)
                    self.end_headers()
                    return
                body = json.dumps({"message": {"role": "assistant", "content": reply}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

    class ReusableTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
        allow_reuse_address = True

    server = ReusableTCPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}"


class TestReq1LocalOnly(unittest.TestCase):
    def test_cloud_fallback_hard_blocked_for_personal_data_even_when_enabled(self):
        # Closed port ensures local Ollama fails so fallback path would trigger if not blocked.
        client = OllamaClient(base_url="http://127.0.0.1:59991", default_model="gpt-oss:20b")
        cloud_calls = []

        def forbidden_cloud_fn(sys_prompt: str, user_prompt: str) -> str:
            cloud_calls.append((sys_prompt, user_prompt))
            return "CLOUD_LEAK"

        for scope in ("email", "notes", "threads", "vault", "holdings", "user_data", "personal", "unknown"):
            with self.subTest(scope=scope):
                res = client.generate(
                    prompt="Summarize my private inbox and brokerage holdings",
                    system_prompt="You are private",
                    data_scope=scope,
                    allow_cloud_fallback=True,
                    cloud_fn=forbidden_cloud_fn,
                    timeout=0.5,
                )
                self.assertFalse(res.ok)
                self.assertTrue(res.cloud_blocked)
                self.assertIn("ollama serve", res.error.lower())
                self.assertEqual(len(cloud_calls), 0, f"Cloud callback was illegally invoked for scope={scope}")

    def test_public_scope_allows_explicit_fallback_only_when_opted_in(self):
        client = OllamaClient(base_url="http://127.0.0.1:59992", default_model="gpt-oss:20b")
        cloud_calls = []

        def public_cloud_fn(_sys: str, user_prompt: str) -> str:
            cloud_calls.append(user_prompt)
            return "Public market brief"

        # Default fallback OFF -> stays blocked
        res_off = client.generate(
            prompt="What is the S&P 500 ticker?",
            data_scope="public",
            allow_cloud_fallback=False,
            cloud_fn=public_cloud_fn,
            timeout=0.5,
        )
        self.assertFalse(res_off.ok)
        self.assertEqual(len(cloud_calls), 0)

        # Public data WITH opt-in fallback ON -> allowed
        res_on = client.generate(
            prompt="What is the S&P 500 ticker?",
            data_scope="public",
            allow_cloud_fallback=True,
            cloud_fn=public_cloud_fn,
            timeout=0.5,
        )
        self.assertTrue(res_on.ok)
        self.assertEqual(res_on.via, "openrouter_public")
        self.assertEqual(len(cloud_calls), 1)

    def test_dynamic_model_discovery_and_per_install_setting(self):
        models = ["qwen3.5:4b", "gemma4:12b", "gpt-oss:20b", "qwen3.8:27b"]
        server, base_url = _start_mock_ollama(models, reply="Hello from mock local")
        try:
            client = OllamaClient(base_url=base_url, default_model="gpt-oss:20b")
            tags = client.list_models()
            self.assertTrue(tags["ok"])
            self.assertEqual(tags["models"], models)
            self.assertEqual(tags["selected_model"], "gpt-oss:20b")
            self.assertEqual(choose_model(models, "gemma4:12b"), "gemma4:12b")

            # Verify per-install setting persistence without hardcoding one model
            tmp_settings = Path("data") / "test_install_settings_req1.json"
            try:
                save_install_settings(tmp_settings, {"ollama_model": "qwen3.5:4b"})
                loaded = load_install_settings(tmp_settings)
                self.assertEqual(loaded["ollama_model"], "qwen3.5:4b")
            finally:
                if tmp_settings.exists():
                    tmp_settings.unlink()
        finally:
            server.shutdown()
            server.server_close()

    def test_live_ollama_if_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig.from_env(env_path=Path(tmp) / "nonexistent.env")
        client = OllamaClient(base_url=cfg.ollama_base_url, default_model=cfg.ollama_default_model)
        tags = client.list_models(timeout=3.0)
        if not tags["reachable"]:
            self.skipTest("Local Ollama daemon not reachable during this test run")
        self.assertIn("gpt-oss:20b", tags["models"])

    def test_js_gateway_enforces_personal_scope_block(self):
        js_text = Path("src/core/local_ai_gateway.js").read_text(encoding="utf-8")
        self.assertIn("PERSONAL_DATA_SCOPES", js_text)
        self.assertIn("isCloudAllowed", js_text)
        self.assertEqual(classify_data_scope("email"), "personal")
        self.assertEqual(classify_data_scope("public"), "public")


if __name__ == "__main__":
    unittest.main()
