"""Req 3 tests: Read-only Gmail OAuth scope, Fernet token encryption, local Ollama summarization, zero write calls."""

from __future__ import annotations

import ast
import base64
import json
import socketserver
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch

import requests

from cortex_server import CortexHTTPServer, ServerContext
from private_assistant.config import AppConfig
from private_assistant.db import ensure_user, get_connection, init_db, list_emails
from private_assistant.gmail_service import (
    GMAIL_READONLY_SCOPE,
    GmailScopeViolationError,
    TokenCrypto,
    build_auth_url,
    create_oauth_state,
    save_encrypted_gmail_token,
    set_gmail_schedule,
    sync_user_gmail,
    validate_readonly_scopes,
    verify_oauth_state,
)
from private_assistant.ollama_client import OllamaClient


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


class _DummyResponse:
    def __init__(self, status_code: int, body: dict):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


class TestReq3GmailReadonly(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=8080,
            tailscale_base_url="http://100.10.20.30:8080",
            db_path=Path(self.tmpdir.name) / "req3.db",
            gmail_client_id="dummy-client-id.apps.googleusercontent.com",
            gmail_client_secret="dummy-secret-not-real",
        )
        self.conn = get_connection(self.cfg.db_path)
        init_db(self.conn)
        ensure_user(self.conn, "u_mail", "secondary@example.com")
        self.crypto = TokenCrypto(fallback_key_file=Path(self.tmpdir.name) / ".fernet.key")

    def tearDown(self):
        self.conn.close()
        self.tmpdir.cleanup()

    def test_oauth_url_and_scope_validation_strictly_readonly(self):
        auth = build_auth_url(self.cfg, "u_mail")
        self.assertTrue(auth["ok"])
        self.assertEqual(auth["scope"], GMAIL_READONLY_SCOPE)
        self.assertIn("gmail.readonly", auth["auth_url"])
        self.assertNotIn("gmail.send", auth["auth_url"])
        self.assertNotIn("gmail.modify", auth["auth_url"])

        with self.assertRaises(GmailScopeViolationError):
            validate_readonly_scopes("https://www.googleapis.com/auth/gmail.send")
        with self.assertRaises(GmailScopeViolationError):
            validate_readonly_scopes(f"{GMAIL_READONLY_SCOPE} https://www.googleapis.com/auth/gmail.modify")

    def test_token_encrypted_at_rest_and_sync_summarizes_with_local_ollama(self):
        raw_access = "mock_access_secret_token_987654"
        save_encrypted_gmail_token(
            self.conn,
            self.crypto,
            "u_mail",
            {"access_token": raw_access, "refresh_token": "mock_refresh_555", "scope": GMAIL_READONLY_SCOPE},
            email_address="secondary@example.com",
        )
        row = self.conn.execute("SELECT encrypted_token FROM gmail_tokens WHERE user_id = 'u_mail'").fetchone()
        self.assertNotIn(raw_access, row["encrypted_token"])
        self.assertEqual(self.crypto.decrypt_dict(row["encrypted_token"])["access_token"], raw_access)

        # Schedule configurability
        sched = set_gmail_schedule(self.conn, "u_mail", 10)
        self.assertEqual(sched["gmail_interval_min"], 10)

        # Mock local Ollama server
        class OllamaMockHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
                reply = json.dumps({
                    "summary": "Recruiter wants to schedule final backend interview Tuesday.",
                    "tag": "job/career",
                    "draft_reply": "Hi, Tuesday at 2 PM works great for me.",
                })
                body = json.dumps({"message": {"role": "assistant", "content": reply}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = socketserver.TCPServer(("127.0.0.1", 0), OllamaMockHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            ollama = OllamaClient(base_url=f"http://127.0.0.1:{srv.server_address[1]}", default_model="gpt-oss:20b")

            def mock_gmail_get(url, headers=None, params=None, timeout=15):
                if url.endswith("/messages"):
                    return _DummyResponse(200, {"messages": [{"id": "gm_101"}]})
                return _DummyResponse(200, {
                    "id": "gm_101",
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "recruiter@acme.example"},
                            {"name": "Subject", "value": "Final Interview Scheduling"},
                        ],
                        "body": {"data": _b64("Full confidential interview invitation body text.")},
                    },
                })

            res = sync_user_gmail(self.conn, self.crypto, self.cfg, "u_mail", ollama, http_get=mock_gmail_get)
            self.assertTrue(res["ok"])
            self.assertEqual(res["synced_count"], 1)
            self.assertIn("synced 1 new email", res["summary"])
            emails = list_emails(self.conn, "u_mail")
            self.assertEqual(len(emails), 1)
            self.assertEqual(emails[0]["tag"], "job/career")
            self.assertIn("Tuesday", emails[0]["draft_reply"])
        finally:
            srv.shutdown()
            srv.server_close()

    def test_gmail_service_module_contains_zero_write_or_send_calls(self):
        src = Path("private_assistant/gmail_service.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                lowered = node.value.lower()
                self.assertNotIn("messages/send", lowered)
                self.assertNotIn("messages.send", lowered)
                self.assertNotIn("modify", lowered.split("/")[-1])
        self.assertNotIn("requests.delete(", src)

    def test_signed_oauth_state_authenticates_browser_callback_redirect(self):
        state = create_oauth_state(self.crypto, "uid_alice")
        self.assertEqual(verify_oauth_state(self.crypto, state), "uid_alice")
        with self.assertRaises(ValueError):
            verify_oauth_state(self.crypto, "forged-state-token")

        auth_res = build_auth_url(self.cfg, "uid_alice", crypto=self.crypto)
        self.assertEqual(verify_oauth_state(self.crypto, auth_res["state"]), "uid_alice")

        # Server with Firebase project set -> normal /api/* without Bearer returns 401,
        # but /api/gmail/callback succeeds using verified Fernet OAuth state.
        cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=Path(self.tmpdir.name) / "req3_cb.db",
            install_settings_path=Path(self.tmpdir.name) / "install.json",
            firebase_project_id="cortex-private-auth",
            admin_email="owner@example.com",
            gmail_client_id=self.cfg.gmail_client_id,
            gmail_client_secret=self.cfg.gmail_client_secret,
        )
        ctx = ServerContext(cfg)
        ensure_user(ctx.conn, "uid_alice", "alice@example.com")
        srv = CortexHTTPServer(("127.0.0.1", 0), ctx)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            cb_state = create_oauth_state(ctx.crypto, "uid_alice")

            # Tampered state rejected with 400
            bad = requests.get(f"{base}/api/gmail/callback", params={"code": "abc", "state": "tampered"}, timeout=5)
            self.assertEqual(bad.status_code, 400)

            # Valid signed state exchanges code even without Bearer header
            def mock_post(url, data=None, timeout=15):
                return _DummyResponse(
                    200,
                    {"access_token": "mock_cb_access_123", "refresh_token": "mock_cb_ref_456", "scope": GMAIL_READONLY_SCOPE},
                )

            with patch("private_assistant.gmail_service.requests.post", side_effect=mock_post):
                ok = requests.get(f"{base}/api/gmail/callback", params={"code": "real_code", "state": cb_state}, timeout=5)
            self.assertEqual(ok.status_code, 200)
            self.assertIn("Gmail Connected", ok.text)
            row = ctx.conn.execute("SELECT encrypted_token, scopes FROM gmail_tokens WHERE user_id = 'uid_alice'").fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["scopes"], GMAIL_READONLY_SCOPE)
        finally:
            srv.shutdown()
            srv.server_close()
            ctx.close()

    def test_high_signal_filtering_suppresses_automated_fyi_and_stale_backfill(self):
        cfg = AppConfig(
            host="127.0.0.1",
            port=8080,
            tailscale_base_url="http://100.10.20.30:8080",
            db_path=self.cfg.db_path,
            discord_webhook_url="https://discord.com/api/webhooks/111/mock_hook",
        )
        save_encrypted_gmail_token(
            self.conn,
            self.crypto,
            "u_mail",
            {"access_token": "mock_tok", "refresh_token": "mock_ref", "scope": GMAIL_READONLY_SCOPE},
            email_address="secondary@example.com",
        )
        now_utc = datetime.now(timezone.utc)
        fresh_date = format_datetime(now_utc - timedelta(minutes=30))
        stale_date = format_datetime(now_utc - timedelta(hours=72))

        class TriageOllamaHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0") or "0")).decode("utf-8", errors="replace")
                if "Weekly digest" in raw:
                    reply = json.dumps({
                        "summary": "Routine weekly digest.",
                        "tag": "needs-reply",
                        "draft_reply": "Thanks!",
                    })
                else:
                    reply = json.dumps({
                        "summary": "New passkey added to your account.",
                        "tag": "security",
                        "draft_reply": "",
                    })
                body = json.dumps({"message": {"role": "assistant", "content": reply}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = socketserver.TCPServer(("127.0.0.1", 0), TriageOllamaHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        posted = []
        try:
            ollama = OllamaClient(base_url=f"http://127.0.0.1:{srv.server_address[1]}", default_model="gpt-oss:20b")
            messages = {
                "gm_fyi": {
                    "id": "gm_fyi",
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "Service <no-reply@service.example>"},
                            {"name": "Subject", "value": "Weekly digest available"},
                            {"name": "Date", "value": fresh_date},
                        ],
                        "body": {"data": _b64("Here is your automated weekly digest.")},
                    },
                },
                "gm_sec_fresh": {
                    "id": "gm_sec_fresh",
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "Google <no-reply@accounts.google.com>"},
                            {"name": "Subject", "value": "Security alert"},
                            {"name": "Date", "value": fresh_date},
                        ],
                        "body": {"data": _b64("A new passkey was added to your account.")},
                    },
                },
                "gm_sec_stale": {
                    "id": "gm_sec_stale",
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "Google <no-reply@accounts.google.com>"},
                            {"name": "Subject", "value": "Security alert"},
                            {"name": "Date", "value": stale_date},
                        ],
                        "body": {"data": _b64("Your password was changed 3 days ago.")},
                    },
                },
            }

            def mock_get(url, headers=None, params=None, timeout=15):
                if url.endswith("/messages"):
                    return _DummyResponse(200, {"messages": [{"id": "gm_fyi"}, {"id": "gm_sec_fresh"}, {"id": "gm_sec_stale"}]})
                mid = url.rsplit("/", 1)[-1]
                return _DummyResponse(200, messages[mid])

            def mock_post(url, json=None, timeout=10):
                posted.append(json)
                return _DummyResponse(204, {})

            res = sync_user_gmail(self.conn, self.crypto, cfg, "u_mail", ollama, http_get=mock_get, http_post=mock_post)
            self.assertTrue(res["ok"])
            self.assertEqual(res["synced_count"], 3)
            self.assertEqual(res["alerts_sent"], 1)
            self.assertEqual(len(posted), 1)
            emails = {e["gmail_message_id"]: e for e in list_emails(self.conn, "u_mail")}
            self.assertEqual(emails["gm_fyi"]["tag"], "fyi")
            self.assertEqual(emails["gm_fyi"]["draft_reply"], "")
            self.assertEqual(emails["gm_sec_fresh"]["tag"], "security")
            self.assertEqual(emails["gm_sec_stale"]["tag"], "security")
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
