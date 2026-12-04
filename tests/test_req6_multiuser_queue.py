"""Req 6 tests: Firebase ID token verification, invite-only allowlist, user data isolation, and Ollama FIFO queue."""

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

from cortex_server import CortexHTTPServer, ServerContext
from private_assistant.auth import AuthError
from private_assistant.config import AppConfig


def _make_fake_verifier():
    tokens = {
        "tok-admin": {"sub": "uid_admin", "email": "owner@example.com", "name": "Owner"},
        "tok-alice": {"sub": "uid_alice", "email": "alice@example.com", "name": "Alice"},
        "tok-bob": {"sub": "uid_bob", "email": "bob@example.com", "name": "Bob"},
        "tok-stranger": {"sub": "uid_stranger", "email": "stranger@example.com", "name": "Stranger"},
    }

    def verifier(token: str, _project_id: str) -> dict:
        if token not in tokens:
            raise AuthError(401, "BAD_TOKEN", "Invalid test token", "Use valid token")
        return tokens[token]

    return verifier


class TestReq6MultiUserQueue(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()

        # Start slow mock Ollama to exercise queuing across concurrent users
        class SlowOllamaHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
                payload = json.loads(raw.decode("utf-8"))
                user_text = payload["messages"][-1]["content"]
                time.sleep(0.25)
                body = json.dumps({"message": {"role": "assistant", "content": f"ECHO:{user_text}"}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.ollama_srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), SlowOllamaHandler)
        threading.Thread(target=self.ollama_srv.serve_forever, daemon=True).start()
        ollama_url = f"http://127.0.0.1:{self.ollama_srv.server_address[1]}"

        cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=Path(self.tmpdir.name) / "req6.db",
            install_settings_path=Path(self.tmpdir.name) / "install.json",
            ollama_base_url=ollama_url,
            firebase_project_id="test-firebase-proj",
            admin_email="owner@example.com",
        )
        self.ctx = ServerContext(cfg, token_verifier=_make_fake_verifier())
        self.srv = CortexHTTPServer(("127.0.0.1", 0), self.ctx)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.ctx.close()
        self.ollama_srv.shutdown()
        self.ollama_srv.server_close()
        self.tmpdir.cleanup()

    def test_invite_only_and_strict_per_user_isolation(self):
        admin_h = {"Authorization": "Bearer tok-admin"}
        alice_h = {"Authorization": "Bearer tok-alice"}
        bob_h = {"Authorization": "Bearer tok-bob"}
        stranger_h = {"Authorization": "Bearer tok-stranger"}

        # Uninvited user gets 403 immediately
        r_uninvited = requests.get(f"{self.base_url}/api/threads", headers=alice_h, timeout=5)
        self.assertEqual(r_uninvited.status_code, 403)
        self.assertIn("invite-only", r_uninvited.json()["error"].lower())

        # Non-admin cannot invite users
        r_nonadmin_inv = requests.post(f"{self.base_url}/api/admin/invites", headers=alice_h, json={"email": "bob@example.com"}, timeout=5)
        self.assertEqual(r_nonadmin_inv.status_code, 403)

        # Admin invites Alice and Bob; Stranger remains uninvited
        self.assertEqual(requests.post(f"{self.base_url}/api/admin/invites", headers=admin_h, json={"email": "alice@example.com"}, timeout=5).status_code, 200)
        self.assertEqual(requests.post(f"{self.base_url}/api/admin/invites", headers=admin_h, json={"email": "bob@example.com"}, timeout=5).status_code, 200)
        self.assertEqual(requests.get(f"{self.base_url}/api/threads", headers=stranger_h, timeout=5).status_code, 403)

        # Alice creates thread & note & item; Bob must NEVER see them
        requests.post(f"{self.base_url}/api/threads", headers=alice_h, json={"id": "alice-t1", "title": "Alice Secret", "messages": []}, timeout=5)
        requests.post(f"{self.base_url}/api/notes", headers=alice_h, json={"id": "alice-n1", "title": "Alice Note", "content": "Private"}, timeout=5)
        alice_item = requests.post(f"{self.base_url}/api/items", headers=alice_h, json={"title": "Alice Item", "summary": "Only Alice"}, timeout=5).json()["item"]

        self.assertEqual(len(requests.get(f"{self.base_url}/api/threads", headers=alice_h, timeout=5).json()["threads"]), 1)
        self.assertEqual(requests.get(f"{self.base_url}/api/threads", headers=bob_h, timeout=5).json()["threads"], [])
        self.assertEqual(requests.get(f"{self.base_url}/api/notes", headers=bob_h, timeout=5).json()["notes"], [])
        self.assertEqual(requests.get(f"{self.base_url}/api/items/{alice_item['id']}", headers=bob_h, timeout=5).status_code, 404)
        self.assertEqual(requests.delete(f"{self.base_url}/api/threads/alice-t1", headers=bob_h, timeout=5).status_code, 404)

        # Admin removes Alice -> Alice immediately blocked (403)
        self.assertEqual(requests.delete(f"{self.base_url}/api/admin/invites/alice@example.com", headers=admin_h, timeout=5).status_code, 200)
        self.assertEqual(requests.get(f"{self.base_url}/api/threads", headers=alice_h, timeout=5).status_code, 403)

    def test_concurrent_users_shared_ollama_queue_returns_in_line_then_completes(self):
        admin_h = {"Authorization": "Bearer tok-admin"}
        requests.post(f"{self.base_url}/api/admin/invites", headers=admin_h, json={"email": "alice@example.com"}, timeout=5)
        requests.post(f"{self.base_url}/api/admin/invites", headers=admin_h, json={"email": "bob@example.com"}, timeout=5)

        headers_list = [
            admin_h,
            {"Authorization": "Bearer tok-alice"},
            {"Authorization": "Bearer tok-bob"},
        ]
        results = []
        for idx, hdr in enumerate(headers_list):
            resp = requests.post(
                f"{self.base_url}/api/assistant/chat",
                headers=hdr,
                json={"prompt": f"Prompt-{idx}", "wait_seconds": 0.01},
                timeout=5,
            )
            self.assertIn(resp.status_code, (200, 202))
            results.append((hdr, resp.json()))

        # Later concurrent callers must receive "busy, you're in line" instead of crashing
        queued_msgs = [r["message"].lower() for _h, r in results if r.get("status") == "queued"]
        self.assertTrue(any("in line" in m for m in queued_msgs), f"Expected queue message in {results}")

        # Poll all jobs until completed; ensure strict user scoping (Bob cannot poll Admin's job)
        first_job_id = results[0][1]["job_id"]
        self.assertEqual(requests.get(f"{self.base_url}/api/assistant/queue-status/{first_job_id}", headers=headers_list[2], timeout=5).status_code, 404)

        deadline = time.time() + 5.0
        for idx, (hdr, init_data) in enumerate(results):
            jid = init_data["job_id"]
            while time.time() < deadline:
                poll = requests.get(f"{self.base_url}/api/assistant/queue-status/{jid}", headers=hdr, timeout=5).json()
                if poll["status"] == "completed":
                    self.assertEqual(poll["text"], f"ECHO:Prompt-{idx}")
                    break
                time.sleep(0.05)
            else:
                self.fail(f"Job {jid} did not complete within deadline")


if __name__ == "__main__":
    unittest.main()
