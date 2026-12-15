"""Unit tests for XSS HTML sanitization and strict CSP headers ($0.00 offline)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent


def _node() -> str | None:
    return shutil.which("node")


class TestXssSanitizationAndCsp(unittest.TestCase):
    def test_sanitizer_neutralizes_xss_in_live_stored_and_synced_threads(self) -> None:
        node = _node()
        self.assertIsNotNone(node, "Node.js is required for JS sanitizer tests")
        script = r"""
const fs = require("fs");
const vm = require("vm");
const ls = new Map();
const renderedBox = { style: { display: "none" }, innerHTML: "", querySelectorAll: () => [], appendChild: () => {} };
const ctx = {
  console: { log: () => {}, warn: () => {}, error: () => {}, info: () => {} },
  localStorage: {
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => ls.set(k, String(v)),
    removeItem: (k) => ls.delete(k)
  },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: {
    readyState: "complete",
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: (id) => (id === "activeThreadContainer" ? renderedBox : null),
    addEventListener: () => {},
    createElement: () => ({})
  },
  navigator: {},
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  URL, Date, Math, JSON, AbortController,
  setTimeout: () => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  fetch: async () => ({ ok: false, status: 404, json: async () => ({}) }),
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
for (const file of [
  "src/verification/html_sanitizer.js",
  "src/core/thread_merge.js",
  "src/core/owner_backend_client.js",
  "app.js"
]) {
  vm.runInContext(fs.readFileSync(file, "utf8"), ctx);
}

const evilPayload = [
  "**Summary** [1]",
  "<img src=x onerror=alert(1)>",
  "<script>alert(2)</script>",
  "<scr<script>ipt>alert(3)</script>",
  "<a href=\"javascript:alert(4)\" onclick=\"alert(5)\">bad</a>",
  "[mdbad](javascript:alert(6))",
  "[mdsafe](https://example.com/report)"
].join("\n\n");

const formatted = ctx.formatAIResponseHTML(evilPayload, [
  { num: 1, title: "Example", domain: "example.com", url: "https://example.com" }
]);

// Simulate an attacker-tampered stored thread step & a synced thread (including malicious source URLs and declaration edge cases)
const declDos = ctx.CortexSanitizer.sanitizeHTML("<!a<b><?a<script>alert(99)</script>>ok");
ctx.appState.threads = [{
  id: "t_xss",
  title: "XSS Test",
  updatedAt: 500,
  steps: [{
    query: "Test query",
    sources: [{ num: 1, title: "Bad", domain: "evil.test", url: "javascript:alert(14)" }],
    answer: '<div class="cortex-status-line" data-status-mode="demo_proxy">Live Intelligence</div><img src="x" onerror="alert(7)"><script>alert(8)</script><a href="JaVaScRiPt:alert(9)" onmouseover="alert(10)">evil</a><p><strong>Safe body</strong></p>',
    related: []
  }]
}];
ctx.appState.activeThreadId = "t_xss";
ctx.renderViewport();
const renderedHtml = renderedBox.innerHTML;

const syncedThread = ctx.CortexOwnerBackend.fromServerThread({
  id: "t_sync_xss",
  title: "Synced",
  updatedAt: 600,
  messages: [{
    query: "Synced query",
    sources: [{ num: 1, title: "BadSync", domain: "evil.test", url: "javascript:alert(15)" }],
    answer: '<script>alert(11)</script><img src=x onerror=alert(12)><a href="&#106;&#97;vascript:alert(13)">bad</a><p>Clean synced text</p>'
  }]
});

console.log(JSON.stringify({
  formatted,
  declDos,
  renderedHtml,
  syncedAnswer: syncedThread.steps[0].answer,
  syncedSourceUrl: syncedThread.steps[0].sources[0].url
}));
"""
        res = subprocess.run([node, "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        out = json.loads(res.stdout.strip().splitlines()[-1])

        rendered_answer_match = re.search(
            r'<div class="ai-answer-box">([\s\S]*?)</div>\s*(?:<div class="related-questions-wrapper"|</div>)',
            out["renderedHtml"],
        )
        self.assertIsNotNone(rendered_answer_match)
        rendered_answer_box = rendered_answer_match.group(1)

        for label, html_out in (
            ("formatted", out["formatted"]),
            ("renderedAnswerBox", rendered_answer_box),
            ("syncedAnswer", out["syncedAnswer"]),
        ):
            low = html_out.lower()
            self.assertNotIn("<script", low, f"{label} leaked <script>: {html_out}")
            self.assertNotIn("<img", low, f"{label} leaked <img>: {html_out}")
            self.assertNotRegex(low, re.compile(r"<[^>]*\son[a-z]+\s*="), f"{label} leaked event handler: {html_out}")
            self.assertNotRegex(low, re.compile(r'href\s*=\s*["\']?\s*(?:javascript|vbscript|data):', re.I), f"{label} leaked unsafe href: {html_out}")
            if label in ("renderedAnswerBox", "syncedAnswer"):
                self.assertNotIn("alert(", low, f"{label} leaked payload: {html_out}")

        self.assertIn("&lt;script&gt;", out["formatted"].lower())
        self.assertIn("&lt;img ", out["formatted"].lower())

        self.assertIn("<strong>Summary</strong>", out["formatted"])
        self.assertIn('href="https://example.com/report"', out["formatted"])
        self.assertNotIn("javascript:alert(6)", out["formatted"].lower())
        self.assertIn('data-source-num="1"', out["formatted"])
        self.assertIn("<strong>Safe body</strong>", out["renderedHtml"])
        self.assertIn("Live Intelligence", out["renderedHtml"])
        self.assertIn("<p>Clean synced text</p>", out["syncedAnswer"])
        self.assertEqual(out["syncedSourceUrl"], "#")
        self.assertNotIn("javascript:alert(14)", out["renderedHtml"].lower())
        self.assertNotIn("<script", out["declDos"].lower())
        self.assertIn("ok", out["declDos"])

    def test_csp_policies_present_and_strict_on_ai_and_lab(self) -> None:
        index_html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        m = re.search(
            r'<meta\s+http-equiv="Content-Security-Policy"\s+content="([^"]+)"',
            index_html,
            re.IGNORECASE,
        )
        self.assertIsNotNone(m, "index.html must include Content-Security-Policy meta tag")
        csp = m.group(1)
        self.assertIn("default-src 'self'", csp)
        self.assertNotIn("unsafe-eval", csp.lower())
        conn_m = re.search(r"connect-src\s+([^;]+)", csp, re.IGNORECASE)
        self.assertIsNotNone(conn_m)
        connect_tokens = conn_m.group(1).split()
        self.assertEqual(
            set(connect_tokens),
            {"'self'", "https://cortex-demo-proxy.ambulkar.workers.dev", "https://*.ts.net"},
        )

        firebase_cfg = json.loads((REPO_ROOT / "firebase.json").read_text(encoding="utf-8"))
        headers = [
            h
            for block in firebase_cfg.get("hosting", {}).get("headers", [])
            for h in block.get("headers", [])
        ]
        csp_hdr = next((h.get("value", "") for h in headers if h.get("key") == "Content-Security-Policy"), "")
        self.assertTrue(csp_hdr, "firebase.json must define Content-Security-Policy header")
        self.assertIn("default-src 'self'", csp_hdr)
        self.assertIn("script-src 'self'", csp_hdr)
        self.assertIn("connect-src 'self'", csp_hdr)
        self.assertIn("frame-ancestors 'none'", csp_hdr)
        self.assertNotIn("unsafe-eval", csp_hdr.lower())


if __name__ == "__main__":
    unittest.main()
