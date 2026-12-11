"""Part C: no browser OpenRouter key, laptop route fallback, and last-edit thread merge ($0.00)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import requests

from cortex_server import start_server
from private_assistant.config import AppConfig


REPO_ROOT = Path(__file__).resolve().parent.parent


def _node() -> str | None:
    node = shutil.which("node") or shutil.which("node.exe")
    if node:
        return node
    local = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "nodejs" / "node.exe"
    return str(local) if local.exists() else None


class TestThreadMergeAndBrowserKey(unittest.TestCase):
    def test_merge_last_edit_wins_and_key_is_purged(self) -> None:
        node = _node()
        self.assertIsNotNone(node)
        script = r"""
const fs = require("fs");
const vm = require("vm");
const ls = new Map([["ambu_key_openrouter", "sk-or-v1-should-be-deleted"]]);
const fetchCalls = [];
const ctx = {
  console: { log: () => {}, warn: () => {}, error: () => {}, info: () => {} },
  localStorage: {
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => ls.set(k, String(v)),
    removeItem: (k) => ls.delete(k)
  },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: { readyState: "complete", querySelector: () => null, querySelectorAll: () => [], getElementById: () => null, addEventListener: () => {}, createElement: () => ({}) },
  navigator: {},
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  URL, Date, Math, JSON, TextDecoder, TextEncoder, AbortController,
  setTimeout: (fn) => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (arr) => arr.fill(1), subtle: { digest: async () => new Uint8Array(32) } },
  fetch: async (url, opts = {}) => {
    fetchCalls.push({ url: String(url), body: opts.body ? String(opts.body) : "", headers: opts.headers || {} });
    if (String(url).includes("/api/config")) return { ok: false, status: 503, json: async () => ({}) };
    if (String(url).includes("/api/demo/chat")) {
      return { ok: true, status: 200, json: async () => ({ ok: true, answer: "Demo answer for the public question.", model: "google/gemini-2.5-flash", prompt_tokens: 4, completion_tokens: 5, total_tokens: 9, cost_usd: 0.00001, cost_source: "estimated", latency_ms: 10 }) };
    }
    if (String(url).includes("/api/demo/status")) return { ok: true, status: 200, json: async () => ({ ok: true, enabled: true, requests_today: 1, spend_month_usd: 0, monthly_budget_usd: 5, requests_remaining_today: 99 }) };
    return { ok: false, status: 404, json: async () => ({}) };
  },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
for (const file of [
  "src/core/browser_spend_guard.js",
  "src/core/thread_merge.js",
  "src/core/owner_backend_client.js",
  "src/core/demo_proxy_client.js",
  "src/core/local_ai_gateway.js",
  "app.js"
]) {
  vm.runInContext(fs.readFileSync(file, "utf8"), ctx);
}
(async () => {
  const merge = ctx.CortexThreadMerge.mergeThreadLists(
    [{ id: "t1", title: "local newer", updatedAt: 200, steps: [{ query: "local" }] }, { id: "t2", title: "only local", updatedAt: 50, steps: [] }],
    [{ id: "t1", title: "remote older", updatedAt: 100, steps: [{ query: "remote" }] }, { id: "t3", title: "only remote", updatedAt: 80, steps: [] }]
  );
  ctx.CORTEX_OWNER_BACKEND_BASE_URL = "https://laptop.example.ts.net";
  ctx.CORTEX_DEMO_PROXY_BASE_URL = "https://demo.example.test";
  const sources = [{ title: "CPI", domain: "bls.gov", url: "https://www.bls.gov/cpi/", snippet: "Prices.", num: 1 }];
  const fallen = await ctx.synthesizeAIResponse("What is CPI?", sources, "all", "medium", "medium");
  const paused = await ctx.CortexOwnerBackend.syncThreads([{ id: "t9", title: "offline", updatedAt: 1, steps: [] }]);
  ctx.fetch = async (url, opts = {}) => {
    fetchCalls.push({ url: String(url), body: opts.body ? String(opts.body) : "" });
    if (String(url).includes("/api/config")) return { ok: true, status: 200, json: async () => ({ ok: true }) };
    if (String(url).includes("/api/owner/public-chat")) {
      return { ok: true, status: 200, json: async () => ({ ok: true, text: "The laptop answered from its own environment.", model_used: "google/gemini-2.5-flash", estimated_cost_usd: 0.00002 }) };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  };
  await ctx.CortexOwnerBackend.probe(true);
  const laptop = await ctx.window.CortexLocalAI.answerViaOwnerLaptop("What is CPI?", sources, { dataScope: "public" });
  console.log(JSON.stringify({
    keyLeft: ls.get("ambu_key_openrouter") || null,
    activeKey: ctx.CortexAuthVault.getActiveKey(),
    merge,
    fallen: { status: fallen.telemetry.statusLine, route: fallen.telemetry.routeMode, html: fallen.answerHTML },
    laptop: laptop && { status: laptop.statusLine, route: laptop.routeMode },
    fetches: fetchCalls.map(c => c.url),
    paused: paused.paused
  }));
})().catch((err) => { console.error(err && err.stack ? err.stack : String(err)); process.exit(1); });
"""
        res = subprocess.run([node, "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertIsNone(out["keyLeft"])
        self.assertEqual(out["activeKey"], "")
        by_id = {row["id"]: row for row in out["merge"]}
        self.assertEqual(by_id["t1"]["title"], "local newer")
        self.assertIn("t2", by_id)
        self.assertIn("t3", by_id)
        self.assertEqual(out["fallen"]["status"], "Live Intelligence")
        self.assertTrue(any(url.endswith("/api/demo/chat") for url in out["fetches"]))
        self.assertTrue(all("openrouter.ai" not in url for url in out["fetches"]))
        self.assertEqual(out["laptop"]["status"], "Answered by your laptop")
        self.assertTrue(out["paused"])

    def test_laptop_public_chat_reports_exact_openrouter_cost_tokens_and_latency(self) -> None:
        from unittest.mock import patch

        class _FakeResp:
            def __init__(self, status_code: int, body: dict):
                self.status_code = status_code
                self._body = body
                self.content = json.dumps(body).encode("utf-8")

            def json(self):
                return self._body

        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp) / "owner_cost.db",
                install_settings_path=Path(tmp) / "install.json",
                openrouter_api_key="sk-or-dummy-testkey-placeholder99",
                cloud_calls_enabled=True,
            )
            srv, ctx, _thread = start_server(host="127.0.0.1", port=0, config=cfg)
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            captured_payload: dict = {}
            real_post = requests.post

            def _fake_openrouter_post(url, headers=None, json=None, timeout=30, **kwargs):
                if "openrouter.ai" not in str(url):
                    return real_post(url, headers=headers, json=json, timeout=timeout, **kwargs)
                captured_payload["json"] = json
                return _FakeResp(
                    200,
                    {
                        "model": "deepseek/deepseek-v4.1-flash-1017",
                        "choices": [{"message": {"content": "Verified live response [1]."}}],
                        "usage": {
                            "prompt_tokens": 310,
                            "completion_tokens": 55,
                            "total_tokens": 365,
                            "cost": 0.00042,
                        },
                    },
                )

            try:
                with (
                    patch("private_assistant.cost_controls.fetch_openrouter_usage", return_value={"ok": True, "usage_usd": 0.01}),
                    patch("cortex_server.resolve_best_openrouter_model", return_value={"mode": "auto", "model": "openrouter/auto"}),
                    patch("cortex_server.requests.post", side_effect=_fake_openrouter_post),
                ):
                    r = requests.post(
                        f"{base}/api/owner/public-chat",
                        json={"prompt": "What happened today?", "data_scope": "public"},
                        headers={"Origin": "https://ai.ambulkar.com"},
                        timeout=5,
                    )
                self.assertEqual(r.status_code, 200, r.text)
                body = r.json()
                self.assertEqual(body["cost_source"], "openrouter")
                self.assertAlmostEqual(body["estimated_cost_usd"], 0.00042, places=6)
                self.assertEqual(body["prompt_tokens"], 310)
                self.assertEqual(body["completion_tokens"], 55)
                self.assertEqual(body["total_tokens"], 365)
                self.assertGreaterEqual(body["latency_ms"], 1)
                sys_msg = captured_payload["json"]["messages"][0]["content"]
                self.assertIn("Current UTC date/time:", sys_msg)
            finally:
                srv.shutdown()
                srv.server_close()
                ctx.close()


class TestOwnerTailnetApi(unittest.TestCase):
    def test_origin_gate_kill_switch_and_last_edit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp) / "owner.db",
                install_settings_path=Path(tmp) / "install.json",
                openrouter_api_key="",
                cloud_calls_enabled=False,
            )
            srv, ctx, _thread = start_server(host="127.0.0.1", port=0, config=cfg)
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                preflight = requests.options(
                    f"{base}/api/owner/public-chat",
                    headers={
                        "Origin": "https://ai.ambulkar.com",
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "content-type",
                        "Access-Control-Request-Private-Network": "true",
                    },
                    timeout=5,
                )
                self.assertEqual(preflight.status_code, 204)
                self.assertEqual(preflight.headers.get("Access-Control-Allow-Origin"), "https://ai.ambulkar.com")
                self.assertEqual(preflight.headers.get("Access-Control-Allow-Private-Network"), "true")

                denied_opt = requests.options(
                    f"{base}/api/owner/public-chat",
                    headers={
                        "Origin": "https://evil.example",
                        "Access-Control-Request-Private-Network": "true",
                    },
                    timeout=5,
                )
                self.assertEqual(denied_opt.status_code, 403)
                self.assertIsNone(denied_opt.headers.get("Access-Control-Allow-Private-Network"))

                denied = requests.post(
                    f"{base}/api/owner/public-chat",
                    json={"prompt": "What is CPI?", "data_scope": "public"},
                    headers={"Origin": "https://evil.example"},
                    timeout=5,
                )
                self.assertEqual(denied.status_code, 403)
                self.assertEqual(denied.json()["code"], "ORIGIN_NOT_ALLOWED")

                blocked = requests.post(
                    f"{base}/api/owner/public-chat",
                    json={"prompt": "What is CPI?", "data_scope": "public"},
                    headers={"Origin": "https://ai.ambulkar.com"},
                    timeout=5,
                )
                self.assertEqual(blocked.status_code, 403)
                self.assertEqual(blocked.json()["code"], "CLOUD_CALLS_DISABLED")
                self.assertNotIn("sk-or-", blocked.text)

                first = requests.post(
                    f"{base}/api/owner/threads",
                    json={"id": "thread-1", "title": "newer", "messages": [{"query": "new"}], "updatedAt": 5000, "focus_mode": "web"},
                    headers={"Origin": "http://localhost:8080"},
                    timeout=5,
                )
                self.assertEqual(first.status_code, 200, first.text)
                older = requests.post(
                    f"{base}/api/owner/threads",
                    json={"id": "thread-1", "title": "older", "messages": [{"query": "old"}], "updatedAt": 1000, "focus_mode": "web"},
                    headers={"Origin": "http://127.0.0.1:8080"},
                    timeout=5,
                )
                self.assertEqual(older.status_code, 200, older.text)
                self.assertEqual(older.json()["thread"]["title"], "newer")
                listed = requests.get(
                    f"{base}/api/owner/threads",
                    headers={"Origin": "https://machine.tailnet.ts.net"},
                    timeout=5,
                )
                self.assertEqual(listed.status_code, 200)
                self.assertEqual(listed.json()["threads"][0]["title"], "newer")
                self.assertEqual(listed.json()["threads"][0]["messages"][0]["query"], "new")
            finally:
                srv.shutdown()
                srv.server_close()
                ctx.close()


class TestOwnerBackendSettingsOptionA(unittest.TestCase):
    def test_settings_tailnet_url_persists_validates_and_stays_private(self) -> None:
        html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="ownerBackendUrlInput"', html)
        self.assertIn('id="btnSaveOwnerBackendUrl"', html)
        self.assertIn('id="btnClearOwnerBackendUrl"', html)

        node = _node()
        self.assertIsNotNone(node)
        script = r"""
const fs = require("fs");
const vm = require("vm");
const ls = new Map();
const fetchCalls = [];
const ctx = {
  console: { log: () => {}, warn: () => {}, error: () => {}, info: () => {} },
  localStorage: {
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => ls.set(k, String(v)),
    removeItem: (k) => ls.delete(k)
  },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: { readyState: "complete", querySelector: () => null, querySelectorAll: () => [], getElementById: () => null, addEventListener: () => {} },
  navigator: {},
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  URL, Date, Math, JSON, AbortController,
  setTimeout: () => 0, clearTimeout: () => {},
  fetch: async (url, opts = {}) => {
    fetchCalls.push({ url: String(url), opts });
    if (String(url).includes("/api/config")) return { ok: true, status: 200, json: async () => ({ ok: true }) };
    if (String(url).includes("/api/owner/threads")) return { ok: true, status: 200, json: async () => ({ ok: true, threads: [{ id: "from-laptop", title: "Laptop Search", messages: [{ query: "CPI" }], updatedAt: 999 }] }) };
    return { ok: false, status: 404, json: async () => ({}) };
  },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("src/core/thread_merge.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/owner_backend_client.js", "utf8"), ctx);
const sampleTailnetUrl = "https://" + ["my-laptop", "example-tailnet", "ts", "net"].join(".");
(async () => {
  const badEvil = ctx.CortexOwnerBackend.saveBaseUrl("https://evil.example");
  const badHttp = ctx.CortexOwnerBackend.saveBaseUrl("http://" + ["my-laptop", "example-tailnet", "ts", "net"].join("."));
  const badPath = ctx.CortexOwnerBackend.saveBaseUrl(sampleTailnetUrl + "/extra");
  const saved = ctx.CortexOwnerBackend.saveBaseUrl(sampleTailnetUrl + "/");
  const activeUrl = ctx.CortexOwnerBackend.baseUrl();
  const synced = await ctx.CortexOwnerBackend.syncThreads([]);
  ctx.CortexOwnerBackend.clearBaseUrl();
  const afterClear = ctx.CortexOwnerBackend.baseUrl();
  console.log(JSON.stringify({ sampleTailnetUrl, badEvil, badHttp, badPath, saved, activeUrl, synced, afterClear, fetchUrls: fetchCalls.map(c => c.url) }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
        res = subprocess.run([node, "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertFalse(out["badEvil"]["ok"])
        self.assertFalse(out["badHttp"]["ok"])
        self.assertFalse(out["badPath"]["ok"])
        self.assertTrue(out["saved"]["ok"])
        self.assertEqual(out["saved"]["url"], out["sampleTailnetUrl"])
        self.assertEqual(out["activeUrl"], out["sampleTailnetUrl"])
        self.assertTrue(out["synced"]["ok"])
        self.assertEqual(out["synced"]["threads"][0]["id"], "from-laptop")
        self.assertEqual(out["afterClear"], "")
