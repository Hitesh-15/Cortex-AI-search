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

    def test_httponly_session_cookie_enables_direct_item_and_scorecard_routes_and_respects_revocation(self):
        admin_h = {"Authorization": "Bearer tok-admin"}
        alice_h = {"Authorization": "Bearer tok-alice"}
        bob_h = {"Authorization": "Bearer tok-bob"}

        # Invite Alice and Bob
        self.assertEqual(requests.post(f"{self.base_url}/api/admin/invites", headers=admin_h, json={"email": "alice@example.com"}, timeout=5).status_code, 200)
        self.assertEqual(requests.post(f"{self.base_url}/api/admin/invites", headers=admin_h, json={"email": "bob@example.com"}, timeout=5).status_code, 200)

        # Unauthenticated direct browser navigation to /items/<id> or /scorecard is blocked (401)
        self.assertEqual(requests.get(f"{self.base_url}/scorecard", timeout=5).status_code, 401)

        # Create a private item as Alice
        created = requests.post(
            f"{self.base_url}/api/items",
            headers=alice_h,
            json={"title": "NVDA Alert", "summary": "Breaking resistance"},
            timeout=5,
        )
        self.assertEqual(created.status_code, 200)
        item_id = created.json()["item"]["id"]

        # Alice exchanges Firebase Bearer token for HttpOnly session cookie
        alice_sess = requests.Session()
        sess_resp = alice_sess.post(f"{self.base_url}/api/auth/session", headers=alice_h, json={}, timeout=5)
        self.assertEqual(sess_resp.status_code, 200)
        set_cookie = sess_resp.headers.get("Set-Cookie", "")
        self.assertIn("cortex_session=", set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Lax", set_cookie)

        # Direct browser navigation with ONLY the cookie (no Authorization header) works for /items/<id> and /scorecard
        item_page = alice_sess.get(f"{self.base_url}/items/{item_id}", timeout=5)
        self.assertEqual(item_page.status_code, 200)
        self.assertIn("NVDA Alert", item_page.text)

        scorecard_page = alice_sess.get(f"{self.base_url}/scorecard", timeout=5)
        self.assertEqual(scorecard_page.status_code, 200)

        # Bob's session cookie cannot access Alice's item (404), and a stale Bearer token still falls back to valid cookie
        bob_sess = requests.Session()
        self.assertEqual(bob_sess.post(f"{self.base_url}/api/auth/session", headers=bob_h, json={}, timeout=5).status_code, 200)
        self.assertEqual(bob_sess.get(f"{self.base_url}/items/{item_id}", timeout=5).status_code, 404)
        self.assertEqual(
            bob_sess.get(f"{self.base_url}/api/scorecard", headers={"Authorization": "Bearer expired-bad-token"}, timeout=5).status_code,
            200,
        )

        # Revoking Alice's invite immediately rejects Alice's existing session cookie with 403
        self.assertEqual(requests.delete(f"{self.base_url}/api/admin/invites/alice@example.com", headers=admin_h, timeout=5).status_code, 200)
        self.assertEqual(alice_sess.get(f"{self.base_url}/items/{item_id}", timeout=5).status_code, 403)
        self.assertEqual(alice_sess.get(f"{self.base_url}/scorecard", timeout=5).status_code, 403)

        # Logout clears cookie (Max-Age=0) and rejects further cookie requests (401)
        logout_resp = bob_sess.post(f"{self.base_url}/api/auth/logout", json={}, timeout=5)
        self.assertEqual(logout_resp.status_code, 200)
        self.assertIn("Max-Age=0", logout_resp.headers.get("Set-Cookie", ""))
        self.assertEqual(bob_sess.get(f"{self.base_url}/scorecard", timeout=5).status_code, 401)

    def test_firebase_web_config_sync_and_trending_endpoint(self):
        # Initially unconfigured
        init_cfg = requests.get(f"{self.base_url}/api/auth/firebase-config", timeout=5)
        self.assertEqual(init_cfg.status_code, 200)
        self.assertFalse(init_cfg.json()["configured"])

        # Mismatched Firebase project ID is rejected (403)
        bad_save = requests.post(
            f"{self.base_url}/api/auth/firebase-config",
            json={"config": {"apiKey": "AIzaTestKey", "authDomain": "wrong.firebaseapp.com", "projectId": "wrong-proj"}},
            timeout=5,
        )
        self.assertEqual(bad_save.status_code, 403)

        # Matching public Firebase web config is saved & readable from any browser origin on this server
        good_save = requests.post(
            f"{self.base_url}/api/auth/firebase-config",
            json={
                "config": {
                    "apiKey": "AIzaPublicWebKey",
                    "authDomain": "test-firebase-proj.firebaseapp.com",
                    "projectId": "test-firebase-proj",
                    "appId": "1:123456:web:abcdef",
                }
            },
            timeout=5,
        )
        self.assertEqual(good_save.status_code, 200)

        fetched = requests.get(f"{self.base_url}/api/auth/firebase-config", timeout=5)
        self.assertEqual(fetched.status_code, 200)
        self.assertTrue(fetched.json()["configured"])
        self.assertEqual(fetched.json()["config"]["projectId"], "test-firebase-proj")

        # Live finance trending endpoint returns valid JSON structure (graceful if offline)
        tr = requests.get(f"{self.base_url}/api/trending?mode=finance", timeout=10)
        self.assertEqual(tr.status_code, 200)
        tr_json = tr.json()
        self.assertTrue(tr_json["ok"])
        self.assertEqual(tr_json["mode"], "finance")
        self.assertIsInstance(tr_json["cards"], list)

        # Live market tickers endpoint returns valid JSON structure
        tk = requests.get(f"{self.base_url}/api/market/tickers", timeout=10)
        self.assertEqual(tk.status_code, 200)
        tk_json = tk.json()
        self.assertTrue(tk_json["ok"])
        self.assertIsInstance(tk_json["tickers"], dict)

        # DELETE /api/auth/firebase-config removes saved config & clears cookie
        del_resp = requests.delete(f"{self.base_url}/api/auth/firebase-config", timeout=5)
        self.assertEqual(del_resp.status_code, 200)
        self.assertFalse(del_resp.json()["configured"])
        self.assertIn("Max-Age=0", del_resp.headers.get("Set-Cookie", ""))
        after_del = requests.get(f"{self.base_url}/api/auth/firebase-config", timeout=5)
        self.assertEqual(after_del.status_code, 200)
        self.assertFalse(after_del.json()["configured"])
        self.assertIsNone(after_del.json()["config"])

    def test_public_chat_blocks_personal_scope_and_reports_unconfigured_openrouter(self):
        admin_h = {"Authorization": "Bearer tok-admin"}
        blocked = requests.post(
            f"{self.base_url}/api/public/chat",
            headers=admin_h,
            json={"prompt": "Read my personal emails", "data_scope": "personal"},
            timeout=5,
        )
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json()["code"], "PERSONAL_DATA_CLOUD_BLOCKED")

        # Global kill switch defaults to false (blocks before missing-key check)
        kill_off = requests.post(
            f"{self.base_url}/api/public/chat",
            headers=admin_h,
            json={"prompt": "Summarize Fed rate path", "data_scope": "public"},
            timeout=5,
        )
        self.assertEqual(kill_off.status_code, 403)
        self.assertEqual(kill_off.json()["code"], "CLOUD_CALLS_DISABLED")

        # When kill switch is enabled, missing OPENROUTER_API_KEY reports 503
        prev_flag = self.ctx.config.cloud_calls_enabled
        self.ctx.config.cloud_calls_enabled = True
        try:
            missing_key = requests.post(
                f"{self.base_url}/api/public/chat",
                headers=admin_h,
                json={"prompt": "Summarize Fed rate path", "data_scope": "public"},
                timeout=5,
            )
            self.assertEqual(missing_key.status_code, 503)
            self.assertEqual(missing_key.json()["code"], "OPENROUTER_NOT_CONFIGURED")
        finally:
            self.ctx.config.cloud_calls_enabled = prev_flag

    def test_30_day_session_cookie_https_secure_flag_and_next_redirect(self):
        from private_assistant.auth import DEFAULT_SESSION_MAX_AGE_SECONDS

        self.assertEqual(DEFAULT_SESSION_MAX_AGE_SECONDS, 30 * 86400)
        unauth_item = requests.get(f"{self.base_url}/items/item_xyz_99", timeout=5)
        self.assertEqual(unauth_item.status_code, 401)
        self.assertIn("/?next=/items/item_xyz_99", unauth_item.text)

        unauth_sc = requests.get(f"{self.base_url}/scorecard", timeout=5)
        self.assertEqual(unauth_sc.status_code, 401)
        self.assertIn("/?next=/scorecard", unauth_sc.text)

        sess_resp = requests.post(
            f"{self.base_url}/api/auth/session",
            headers={"Authorization": "Bearer tok-admin", "X-Forwarded-Proto": "https"},
            timeout=5,
        )
        self.assertEqual(sess_resp.status_code, 200)
        cookie_hdr = sess_resp.headers.get("Set-Cookie", "")
        self.assertIn("HttpOnly", cookie_hdr)
        self.assertIn("SameSite=Lax", cookie_hdr)
        self.assertIn(f"Max-Age={30 * 86400}", cookie_hdr)
        self.assertIn("Secure", cookie_hdr)


if __name__ == "__main__":
    unittest.main()
