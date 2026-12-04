"""Req 2 tests: Local SQLite storage, per-user export & delete-all, and Firebase Auth-only verification."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import requests

from cortex_server import start_server
from private_assistant.config import AppConfig
from private_assistant.db import (
    delete_user_data,
    ensure_user,
    export_user_data,
    get_connection,
    init_db,
    list_emails,
    list_notes,
    list_threads,
    upsert_note,
    upsert_thread,
)


class TestReq2SqliteStorage(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_req2.db"
        self.cfg = AppConfig(
            host="127.0.0.1",
            port=0,
            db_path=self.db_path,
            install_settings_path=Path(self.tmpdir.name) / "install.json",
        )
        self.srv, self.ctx, _ = start_server(host="127.0.0.1", port=0, config=self.cfg)
        self.base_url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.ctx.close()
        self.tmpdir.cleanup()

    def test_firebase_sync_js_contains_zero_firestore_calls(self):
        fb_js = Path("src/core/firebase_sync.js").read_text(encoding="utf-8")
        forbidden = ["firebase-firestore", "getFirestore", "setDoc", "onSnapshot", "deleteDoc", "addDoc"]
        for sym in forbidden:
            self.assertNotIn(sym, fb_js, f"Firestore symbol `{sym}` must not exist in Auth-only firebase_sync.js")
        self.assertIn("firebase-auth.js", fb_js)
        self.assertIn("getIdToken", fb_js)

    def test_sqlite_crud_export_and_delete_all_over_http(self):
        headers = {"Authorization": "Bearer test-token-alice", "X-Cortex-User": "alice"}
        # Save thread
        t_res = requests.post(
            f"{self.base_url}/api/threads",
            headers=headers,
            json={"id": "t-1", "title": "Tax Planning", "messages": [{"role": "user", "text": "Hello"}]},
            timeout=5,
        )
        self.assertEqual(t_res.status_code, 200)
        self.assertEqual(t_res.json()["thread"]["title"], "Tax Planning")

        # Save note
        n_res = requests.post(
            f"{self.base_url}/api/notes",
            headers=headers,
            json={"id": "n-1", "title": "Reminder", "content": "Renew passport", "tags": ["personal"]},
            timeout=5,
        )
        self.assertEqual(n_res.status_code, 200)

        # Insert an email summary row directly for export verification
        self.ctx.conn.execute(
            """
            INSERT INTO emails(id, user_id, gmail_message_id, sender, subject, received_at, summary, tag, draft_reply, item_id, created_at)
            VALUES ('e-1', 'alice', 'gm-1', 'billing@utility.example', 'Invoice Due', '2026-12-01T10:00:00Z', 'Monthly bill 85 USD due Dec 15', 'bills', '', 'item-1', '2026-12-01T10:00:00Z')
            """
        )
        self.ctx.conn.commit()

        # Export all user data
        exp_res = requests.get(f"{self.base_url}/api/data/export", headers=headers, timeout=5)
        self.assertEqual(exp_res.status_code, 200)
        bundle = exp_res.json()
        self.assertEqual(len(bundle["threads"]), 1)
        self.assertEqual(len(bundle["notes"]), 1)
        self.assertEqual(len(bundle["emails"]), 1)

        # Delete all user data
        del_res = requests.delete(f"{self.base_url}/api/data/all", headers=headers, timeout=5)
        self.assertEqual(del_res.status_code, 200)
        counts = del_res.json()["deleted_counts"]
        self.assertEqual(counts["threads"], 1)
        self.assertEqual(counts["notes"], 1)
        self.assertEqual(counts["emails"], 1)

        # Verify empty after purge
        self.assertEqual(requests.get(f"{self.base_url}/api/threads", headers=headers, timeout=5).json()["threads"], [])
        self.assertEqual(requests.get(f"{self.base_url}/api/notes", headers=headers, timeout=5).json()["notes"], [])
        self.assertEqual(requests.get(f"{self.base_url}/api/emails", headers=headers, timeout=5).json()["emails"], [])

    def test_delete_user_a_preserves_user_b(self):
        conn = get_connection(self.db_path)
        init_db(conn)
        try:
            ensure_user(conn, "u_a", "a@example.com")
            ensure_user(conn, "u_b", "b@example.com")
            upsert_thread(conn, "u_a", "Alice Thread", [{"q": "1"}], thread_id="ta")
            upsert_thread(conn, "u_b", "Bob Thread", [{"q": "2"}], thread_id="tb")
            upsert_note(conn, "u_b", "Bob Note", "Keep me", note_id="nb")

            delete_user_data(conn, "u_a")
            self.assertEqual(list_threads(conn, "u_a"), [])
            self.assertEqual(len(list_threads(conn, "u_b")), 1)
            self.assertEqual(len(list_notes(conn, "u_b")), 1)
            self.assertEqual(list_emails(conn, "u_a"), [])
            exported_b = export_user_data(conn, "u_b")
            self.assertEqual(exported_b["notes"][0]["content"], "Keep me")
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
