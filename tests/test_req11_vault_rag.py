"""Req 11 tests: Local Private Vault RAG (.txt/.md/.csv/.docx/.pdf), auto re-index, citations, and cloud block."""

from __future__ import annotations

import json
import socketserver
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from private_assistant.db import ensure_user, get_connection, init_db
from private_assistant.ollama_client import OllamaClient
from private_assistant.vault_rag import query_vault, reindex_vault


def _write_test_docx(dest: Path, paragraphs: list[str]) -> None:
    body_xml = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body_xml}</w:body></w:document>"
    )
    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)


def _write_minimal_pdf(dest: Path, text: str) -> None:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /Contents 4 0 R >> endobj\n"
        + f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1")
        + stream
        + b"\nendstream endobj\n%%EOF\n"
    )
    dest.write_bytes(pdf)


class TestReq11VaultRag(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.vault_dir = Path(self.tmpdir.name) / "vault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.conn = get_connection(Path(self.tmpdir.name) / "req11.db")
        init_db(self.conn)
        ensure_user(self.conn, "alice", "alice@example.com")

        (self.vault_dir / "lease.md").write_text("# Apartment Lease\nMonthly rent is 2450 USD due on the 1st.\n", encoding="utf-8")
        (self.vault_dir / "expenses.csv").write_text("item,amount\ninternet,79\ninsurance,140\n", encoding="utf-8")
        _write_test_docx(self.vault_dir / "trust_plan.docx", ["Estate Trust Note: Executor is Maya Ambulkar.", "Beneficiary split is 50 percent each."])
        _write_minimal_pdf(self.vault_dir / "tax_2025.pdf", "Federal tax refund scheduled for April 18.")

        class MockOllama(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0") or "0"))
                if self.path == "/api/embed":
                    self.send_response(404)
                    self.end_headers()
                    return
                if self.path == "/api/embeddings":
                    self.send_response(404)
                    self.end_headers()
                    return
                req = json.loads(raw.decode("utf-8"))
                user_msg = req["messages"][-1]["content"]
                # Match on question topic / top excerpt
                q_line = user_msg.splitlines()[0].lower()
                if "executor" in q_line and "trust_plan.docx" in user_msg:
                    reply = "The Executor is Maya Ambulkar [trust_plan.docx — section 1]."
                elif "rent" in q_line and "lease.md" in user_msg:
                    reply = "Monthly rent is 2450 USD [lease.md — lines 1-2]."
                elif "refund" in q_line and "tax_2025.pdf" in user_msg:
                    reply = "Federal tax refund is April 18 [tax_2025.pdf — page 1]."
                else:
                    reply = "Based on your local documents."
                body = json.dumps({"message": {"role": "assistant", "content": reply}}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.srv = socketserver.TCPServer(("127.0.0.1", 0), MockOllama)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.ollama = OllamaClient(base_url=f"http://127.0.0.1:{self.srv.server_address[1]}", default_model="gpt-oss:20b")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.conn.close()
        self.tmpdir.cleanup()

    def test_indexes_multiformat_cites_sources_and_says_not_found(self):
        idx = reindex_vault(self.conn, "alice", self.vault_dir, ollama=self.ollama)
        self.assertTrue(idx["ok"])
        self.assertEqual(idx["indexed_files"], 4)

        # Query DOCX with exact section citation
        q1 = query_vault(self.conn, "alice", "Who is the Executor in the Estate Trust?", self.ollama, vault_dir=self.vault_dir)
        self.assertTrue(q1["found"])
        self.assertIn("trust_plan.docx", q1["answer"])
        self.assertEqual(q1["citations"][0]["location"], "section 1")

        # Query PDF with exact page citation
        q_pdf = query_vault(self.conn, "alice", "When is the federal tax refund scheduled?", self.ollama, vault_dir=self.vault_dir)
        self.assertTrue(q_pdf["found"])
        self.assertIn("tax_2025.pdf", q_pdf["answer"])
        self.assertEqual(q_pdf["citations"][0]["location"], "page 1")

        # Auto re-index detects modified file cleanly
        time.sleep(0.05)
        (self.vault_dir / "lease.md").write_text("# Apartment Lease\nMonthly rent updated to 2600 USD.\n", encoding="utf-8")
        q_mod = query_vault(self.conn, "alice", "What is the monthly rent updated to?", self.ollama, vault_dir=self.vault_dir)
        self.assertIn("2600", q_mod["citations"][0]["excerpt"])

        # Absent fact explicitly reports "Not found"
        q_miss = query_vault(self.conn, "alice", "What is my submarine nuclear reactor code?", self.ollama, vault_dir=self.vault_dir)
        self.assertFalse(q_miss["found"])
        self.assertIn("not found", q_miss["answer"].lower())

    def test_cloud_fallback_is_hard_blocked_for_vault_rag(self):
        cloud_calls = []

        def forbidden_cloud(_s, _u):
            cloud_calls.append(True)
            return "CLOUD_FAIL"

        offline_ollama = OllamaClient(base_url="http://127.0.0.1:59994", default_model="gpt-oss:20b")
        reindex_vault(self.conn, "alice", self.vault_dir, ollama=None)
        res = query_vault(
            self.conn,
            "alice",
            "Who is the Executor?",
            offline_ollama,
            allow_cloud_fallback=True,
            cloud_fn=forbidden_cloud,
        )
        self.assertFalse(res["ok"])
        self.assertEqual(len(cloud_calls), 0)
        self.assertIn("ollama serve", res["error"].lower())

    def test_no_onedrive_or_cloud_drive_integration_and_backup_doc_exists(self):
        rag_src = Path("private_assistant/vault_rag.py").read_text(encoding="utf-8").lower()
        for forbidden in ("graph.microsoft.com", "copilot", "googleapis.com/drive"):
            self.assertNotIn(forbidden, rag_src)
        backup_doc = Path("docs/BACKUP.md").read_text(encoding="utf-8")
        self.assertIn("Cryptomator", backup_doc)
        self.assertIn("OneDrive", backup_doc)
        self.assertIn("OFF by default", backup_doc)


if __name__ == "__main__":
    unittest.main()
