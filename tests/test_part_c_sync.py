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
  location: { origin: "https://laptop.machine.example.ts.net", href: "https://laptop.machine.example.ts.net/", search: "", hash: "" },
  URL, Date, Math, JSON, TextDecoder, TextEncoder, AbortController,
  setTimeout: (fn) => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (arr) => arr.fill(1), subtle: { digest: async () => new Uint8Array(32) } },
  fetch: async (url, opts = {}) => {
    fetchCalls.push({ url: String(url), body: opts.body ? String(opts.body) : "", headers: opts.headers || {} });
    if (String(url).includes("/api/owner/ping")) return { ok: false, status: 503, json: async () => ({}) };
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
  "src/verification/html_sanitizer.js",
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
  ctx.CORTEX_OWNER_BACKEND_BASE_URL = "https://" + ["laptop", "machine", "example", "ts", "net"].join(".");
  ctx.CORTEX_OWNER_BACKEND_TOKEN = "dummy-owner-token-abcdef990011223344";
  ctx.CORTEX_DEMO_PROXY_BASE_URL = "https://demo.example.test";
  const sources = [{ title: "CPI", domain: "bls.gov", url: "https://www.bls.gov/cpi/", snippet: "Prices.", num: 1 }];
  const fallen = await ctx.synthesizeAIResponse("What is CPI?", sources, "all", "medium", "medium");
  const paused = await ctx.CortexOwnerBackend.syncThreads([{ id: "t9", title: "offline", updatedAt: 1, steps: [] }]);
  ctx.fetch = async (url, opts = {}) => {
    fetchCalls.push({ url: String(url), body: opts.body ? String(opts.body) : "", headers: opts.headers || {} });
    if (String(url).includes("/api/owner/ping")) return { ok: true, status: 200, json: async () => ({ ok: true }) };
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
            owner_tok = "dummy-owner-token-abcdef990011223344"
            cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp) / "owner_cost.db",
                install_settings_path=Path(tmp) / "install.json",
                openrouter_api_key="sk-or-dummy-testkey-placeholder99",
                cloud_calls_enabled=True,
                owner_tailnet_host="machine.example.ts.net",
                owner_api_token=owner_tok,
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
                        headers={"Origin": "https://ai.ambulkar.com", "X-Cortex-Owner-Token": owner_tok},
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
            owner_tok = "dummy-owner-token-abcdef990011223344"
            cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp) / "owner.db",
                install_settings_path=Path(tmp) / "install.json",
                openrouter_api_key="",
                cloud_calls_enabled=False,
                owner_tailnet_host="machine.example.ts.net",
                owner_api_token=owner_tok,
            )
            srv, ctx, _thread = start_server(host="127.0.0.1", port=0, config=cfg)
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                preflight = requests.options(
                    f"{base}/api/owner/public-chat",
                    headers={
                        "Origin": "https://ai.ambulkar.com",
                        "Access-Control-Request-Method": "POST",
                        "Access-Control-Request-Headers": "content-type, x-cortex-owner-token",
                        "Access-Control-Request-Private-Network": "true",
                    },
                    timeout=5,
                )
                self.assertEqual(preflight.status_code, 204)
                self.assertEqual(preflight.headers.get("Access-Control-Allow-Origin"), "https://ai.ambulkar.com")
                self.assertIn("X-Cortex-Owner-Token", preflight.headers.get("Access-Control-Allow-Headers", ""))
                self.assertEqual(preflight.headers.get("Access-Control-Allow-Private-Network"), "true")

                for blocked_origin in (
                    "https://evil.example",
                    "https://lab.ambulkar.com",
                    "https://" + ".".join(["unknown-node", "tail999", "ts", "net"]),
                ):
                    denied_opt = requests.options(
                        f"{base}/api/owner/public-chat",
                        headers={
                            "Origin": blocked_origin,
                            "Access-Control-Request-Private-Network": "true",
                        },
                        timeout=5,
                    )
                    self.assertEqual(denied_opt.status_code, 403, f"Expected 403 OPTIONS for {blocked_origin}")
                    self.assertIsNone(denied_opt.headers.get("Access-Control-Allow-Private-Network"))

                    denied = requests.post(
                        f"{base}/api/owner/public-chat",
                        json={"prompt": "What is CPI?", "data_scope": "public"},
                        headers={"Origin": blocked_origin, "X-Cortex-Owner-Token": owner_tok},
                        timeout=5,
                    )
                    self.assertEqual(denied.status_code, 403, f"Expected 403 POST for {blocked_origin}")
                    self.assertEqual(denied.json()["code"], "ORIGIN_NOT_ALLOWED")

                missing_tok = requests.get(
                    f"{base}/api/owner/threads",
                    headers={"Origin": "https://machine.example.ts.net"},
                    timeout=5,
                )
                self.assertEqual(missing_tok.status_code, 401)
                self.assertEqual(missing_tok.json()["code"], "OWNER_TOKEN_REQUIRED")

                short_tok = requests.post(
                    f"{base}/api/owner/threads",
                    json={"id": "t", "title": "x", "messages": [], "updatedAt": 1},
                    headers={"Origin": "https://machine.example.ts.net", "X-Cortex-Owner-Token": "short-token"},
                    timeout=5,
                )
                self.assertEqual(short_tok.status_code, 403)
                self.assertEqual(short_tok.json()["code"], "OWNER_TOKEN_INVALID")

                wrong_tok = requests.post(
                    f"{base}/api/owner/threads",
                    json={"id": "t", "title": "x", "messages": [], "updatedAt": 1},
                    headers={"Origin": "https://machine.example.ts.net", "X-Cortex-Owner-Token": "wrong-token-0123456789012345678901"},
                    timeout=5,
                )
                self.assertEqual(wrong_tok.status_code, 403)
                self.assertEqual(wrong_tok.json()["code"], "OWNER_TOKEN_INVALID")

                ping_ok = requests.get(
                    f"{base}/api/owner/ping",
                    headers={"Origin": "https://machine.example.ts.net", "X-Cortex-Owner-Token": owner_tok},
                    timeout=5,
                )
                self.assertEqual(ping_ok.status_code, 200)
                self.assertTrue(ping_ok.json()["authenticated"])

                blocked = requests.post(
                    f"{base}/api/owner/public-chat",
                    json={"prompt": "What is CPI?", "data_scope": "public"},
                    headers={"Origin": "https://ai.ambulkar.com", "X-Cortex-Owner-Token": owner_tok},
                    timeout=5,
                )
                self.assertEqual(blocked.status_code, 403)
                self.assertEqual(blocked.json()["code"], "CLOUD_CALLS_DISABLED")
                self.assertNotIn("sk-or-", blocked.text)

                first = requests.post(
                    f"{base}/api/owner/threads",
                    json={"id": "thread-1", "title": "newer", "messages": [{"query": "new"}], "updatedAt": 5000, "focus_mode": "web"},
                    headers={"Origin": "http://localhost:8080", "X-Cortex-Owner-Token": owner_tok},
                    timeout=5,
                )
                self.assertEqual(first.status_code, 200, first.text)
                older = requests.post(
                    f"{base}/api/owner/threads",
                    json={"id": "thread-1", "title": "older", "messages": [{"query": "old"}], "updatedAt": 1000, "focus_mode": "web"},
                    headers={"Origin": "http://127.0.0.1:8080", "X-Cortex-Owner-Token": owner_tok},
                    timeout=5,
                )
                self.assertEqual(older.status_code, 200, older.text)
                self.assertEqual(older.json()["thread"]["title"], "newer")
                listed = requests.get(
                    f"{base}/api/owner/threads",
                    headers={"Origin": "https://machine.example.ts.net", "X-Cortex-Owner-Token": owner_tok},
                    timeout=5,
                )
                self.assertEqual(listed.status_code, 200)
                self.assertEqual(listed.json()["threads"][0]["title"], "newer")
                self.assertEqual(listed.json()["threads"][0]["messages"][0]["query"], "new")

                ctx.config.owner_api_token = "too-short-env-token"
                short_env = requests.get(
                    f"{base}/api/owner/threads",
                    headers={"Origin": "https://machine.example.ts.net", "X-Cortex-Owner-Token": "too-short-env-token"},
                    timeout=5,
                )
                self.assertEqual(short_env.status_code, 503)
                self.assertEqual(short_env.json()["code"], "OWNER_TOKEN_NOT_CONFIGURED")

                ctx.config.owner_api_token = ""
                unconfigured = requests.get(
                    f"{base}/api/owner/threads",
                    headers={"Origin": "https://machine.example.ts.net", "X-Cortex-Owner-Token": owner_tok},
                    timeout=5,
                )
                self.assertEqual(unconfigured.status_code, 503)
                self.assertEqual(unconfigured.json()["code"], "OWNER_TOKEN_NOT_CONFIGURED")
            finally:
                srv.shutdown()
                srv.server_close()
                ctx.close()


class TestOwnerBackendSettingsOptionA(unittest.TestCase):
    def test_settings_tailnet_url_persists_validates_and_stays_private(self) -> None:
        html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="ownerBackendUrlInput"', html)
        self.assertIn('id="ownerBackendTokenInput"', html)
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
  document: (() => {
    const appendedMetas = [];
    return {
      readyState: "complete",
      head: { appendChild: (el) => appendedMetas.push(el) },
      createElement: (tag) => ({ tagName: tag.toUpperCase(), attrs: {}, setAttribute(k, v) { this.attrs[k] = String(v); }, getAttribute(k) { return this.attrs[k] || null; } }),
      querySelector: (sel) => (sel.includes("data-cortex-owner-csp") ? (appendedMetas.find((m) => m.attrs["data-cortex-owner-csp"] === "1") || null) : null),
      querySelectorAll: () => [],
      getElementById: () => null,
      addEventListener: () => {},
      _appendedMetas: appendedMetas
    };
  })(),
  navigator: {},
  location: { hostname: "laptop.machine.example.ts.net", origin: "https://laptop.machine.example.ts.net", href: "https://laptop.machine.example.ts.net/", search: "", hash: "" },
  URL, Date, Math, JSON, AbortController,
  setTimeout: () => 0, clearTimeout: () => {},
  fetch: async (url, opts = {}) => {
    fetchCalls.push({ url: String(url), opts });
    if (String(url).includes("/api/owner/ping")) return { ok: true, status: 200, json: async () => ({ ok: true }) };
    if (String(url).includes("/api/owner/threads")) return { ok: true, status: 200, json: async () => ({ ok: true, threads: [{ id: "from-laptop", title: "Laptop Search", messages: [{ query: "CPI" }], updatedAt: 999 }] }) };
    return { ok: false, status: 404, json: async () => ({}) };
  },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("src/verification/html_sanitizer.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/thread_merge.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/owner_backend_client.js", "utf8"), ctx);
const sampleTailnetUrl = "https://" + ["my-laptop", "machine", "example", "ts", "net"].join(".");
const sampleToken = "dummy-owner-token-abcdef990011223344";
(async () => {
  const badEvil = ctx.CortexOwnerBackend.saveBaseUrl("https://evil.example");
  const badHttp = ctx.CortexOwnerBackend.saveBaseUrl("http://" + ["my-laptop", "machine", "example", "ts", "net"].join("."));
  const badPath = ctx.CortexOwnerBackend.saveBaseUrl(sampleTailnetUrl + "/extra");
  const saved = ctx.CortexOwnerBackend.saveBaseUrl(sampleTailnetUrl + "/");
  const missingTokProbe = await ctx.CortexOwnerBackend.probe(true);
  const shortTokRejected = ctx.CortexOwnerBackend.saveOwnerToken("too-short-token");
  const savedTok = ctx.CortexOwnerBackend.saveOwnerToken(sampleToken);
  const activeUrl = ctx.CortexOwnerBackend.baseUrl();
  const synced = await ctx.CortexOwnerBackend.syncThreads([]);
  const callsBeforePublic = fetchCalls.length;
  vm.runInContext("location.hostname = 'ai.ambulkar.com'; location.origin = 'https://ai.ambulkar.com'; location.href = 'https://ai.ambulkar.com/';", ctx);
  const publicProbe = await ctx.CortexOwnerBackend.probe(true);
  const publicSync = await ctx.CortexOwnerBackend.syncThreads([]);
  const callsAfterPublic = fetchCalls.length;
  ctx.CortexOwnerBackend.clearBaseUrl();
  const afterClear = ctx.CortexOwnerBackend.baseUrl();
  const afterClearTok = ctx.CortexOwnerBackend.ownerToken();
  console.log(JSON.stringify({ sampleTailnetUrl, badEvil, badHttp, badPath, saved, missingTokProbe, shortTokRejected, savedTok, publicProbe, publicSync, publicFetchDelta: callsAfterPublic - callsBeforePublic, activeUrl, synced, afterClear, afterClearTok, fetchCalls }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
        res = subprocess.run([node, "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertFalse(out["badEvil"]["ok"])
        self.assertFalse(out["badHttp"]["ok"])
        self.assertFalse(out["badPath"]["ok"])
        self.assertTrue(out["saved"]["ok"])
        self.assertFalse(out["missingTokProbe"]["ok"])
        self.assertEqual(out["missingTokProbe"]["reason"], "token_missing")
        self.assertFalse(out["shortTokRejected"]["ok"])
        self.assertIn("32", out["shortTokRejected"]["error"])
        self.assertTrue(out["savedTok"]["ok"])
        self.assertEqual(out["publicFetchDelta"], 0)
        self.assertFalse(out["publicProbe"]["ok"])
        self.assertEqual(out["publicProbe"]["reason"], "public_site_csp")
        self.assertIn("opened from the laptop server", out["publicProbe"]["message"])
        self.assertEqual(out["publicSync"]["reason"], "public_site_csp")
        self.assertEqual(out["saved"]["url"], out["sampleTailnetUrl"])
        self.assertEqual(out["activeUrl"], out["sampleTailnetUrl"])
        self.assertTrue(out["synced"]["ok"])
        self.assertEqual(out["synced"]["threads"][0]["id"], "from-laptop")
        self.assertTrue(all(c["opts"].get("headers", {}).get("X-Cortex-Owner-Token") == "dummy-owner-token-abcdef990011223344" for c in out["fetchCalls"]))
        self.assertEqual(out["afterClear"], "")
        self.assertEqual(out["afterClearTok"], "")

    def test_multiturn_followup_continuity_context_and_cross_device_sync(self) -> None:
        html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="activeThreadContextBar"', html)
        self.assertIn('id="activeThreadContextTitle"', html)
        self.assertIn('id="activeThreadContextTurns"', html)
        self.assertIn('id="btnNewThreadFromBar"', html)

        node = _node()
        self.assertIsNotNone(node)
        script = r"""
const fs = require("fs");
const vm = require("vm");
const ls = new Map();
const fetchCalls = [];
const els = {
  searchForm: { onsubmit: null, classList: { add: () => {}, remove: () => {} } },
  searchInput: { value: "", placeholder: "Ask anything", focus: () => {}, blur: () => {}, classList: { add: () => {}, remove: () => {} }, removeAttribute: () => {} },
  btnSubmitSearch: { onclick: null },
  emptyHeroView: { style: { display: "flex" } },
  activeThreadContainer: {
    style: { display: "none" },
    innerHTML: "",
    querySelectorAll: () => [],
    insertAdjacentHTML: () => {},
    appendChild: () => {}
  },
  activeThreadContextBar: { style: { display: "none" } },
  activeThreadContextTitle: { textContent: "" },
  activeThreadContextTurns: { textContent: "" },
  threadHistoryList: { innerHTML: "" },
  threadCountBadge: { textContent: "0" }
};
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
    hidden: false,
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: (id) => els[id] || null,
    addEventListener: () => {},
    createElement: () => ({ id: "", className: "", innerHTML: "", style: {}, appendChild: () => {}, isConnected: false, querySelectorAll: () => [] })
  },
  navigator: {},
  location: { origin: "https://laptop.machine.example.ts.net", href: "https://laptop.machine.example.ts.net/", search: "", hash: "" },
  URL, Date, Math, JSON, TextDecoder, TextEncoder, AbortController,
  setTimeout: () => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (arr) => arr.fill(1), subtle: { digest: async () => new Uint8Array(32) } },
  fetch: async (url, opts = {}) => {
    const u = String(url);
    const bodyStr = opts.body ? String(opts.body) : "";
    fetchCalls.push({ url: u, body: bodyStr });
    if (u.includes("/api/demo/chat")) {
      return { ok: true, status: 200, json: async () => ({ ok: true, answer: "Follow-up answered via proxy [1].", model: "openai/gpt-4o-mini", prompt_tokens: 12, completion_tokens: 8, total_tokens: 20, cost_usd: 0.00001, cost_source: "openrouter", latency_ms: 15 }) };
    }
    if (u.includes("/api/owner/ping")) return { ok: true, status: 200, json: async () => ({ ok: true }) };
    if (u.includes("/api/owner/public-chat")) {
      return { ok: true, status: 200, json: async () => ({ ok: true, text: "Laptop follow-up response [1].", model_used: "google/gemini-2.5-flash-lite", estimated_cost_usd: 0.00002 }) };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
for (const file of [
  "src/verification/html_sanitizer.js",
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
  ctx.CORTEX_DEMO_PROXY_BASE_URL = "https://demo.example.test";
  ctx.CORTEX_OWNER_BACKEND_BASE_URL = "";
  const priorSteps = [
    {
      query: "What is Cloudflare Workers KV?",
      sources: [{ num: 1, title: "Workers KV Docs", domain: "developers.cloudflare.com", url: "https://developers.cloudflare.com/kv/" }],
      answer: `<div class="cortex-status-line" data-status-mode="demo_proxy"><i class="fa-solid"></i> Live Intelligence</div><p>Workers KV is an eventually consistent global key-value store.</p><div class="unified-telemetry-bar"><button>Copy</button><button>Save</button><button>Export</button></div>`,
      related: ["How does KV handle consistency?", "What's the pricing tier's <limit>?"]
    }
  ];
  const emptyCtx = ctx.window.CortexLocalAI.buildPublicGroundingContext(priorSteps[0].sources, []);
  const withPriorCtx = ctx.window.CortexLocalAI.buildPublicGroundingContext(priorSteps[0].sources, priorSteps);
  const anchoredCost = ctx.buildContextualSearchQuery("How much does it cost?", priorSteps);
  const anchoredNoDup = ctx.buildContextualSearchQuery("Cloudflare Workers KV pricing limits", priorSteps);

  // Simulate open thread on viewport
  const t0 = { id: "thread_multi_1", title: "What is Cloudflare Workers KV?", focusMode: "web", updatedAt: 1000, steps: [priorSteps[0]] };
  ctx.appState.threads = [t0];
  ctx.appState.activeThreadId = "thread_multi_1";
  els.emptyHeroView.style.display = "none";
  const openBefore = ctx.hasOpenActiveThread();
  ctx.renderViewport();
  const barDisplayOpen = els.activeThreadContextBar.style.display;
  const barTitleOpen = els.activeThreadContextTitle.textContent;
  const barTurnsOpen = els.activeThreadContextTurns.textContent;

  // Test bottom searchForm submission automatically treats query as follow-up (isFollowUp=true)
  let capturedExecArgs = null;
  const origExec = ctx.executeSearch;
  ctx.executeSearch = (q, isF) => { capturedExecArgs = { q, isF }; };
  ctx.setupSearchForm();
  els.searchInput.value = "How many writes per second does it support?";
  els.searchForm.onsubmit({ preventDefault: () => {}, stopPropagation: () => {} });
  ctx.executeSearch = origExec;

  // Test real follow-up synthesis passes prior context to Live Intelligence AND Owner Laptop
  const demoFollowUp = await ctx.window.CortexLocalAI.answerViaDemoProxy(
    "How much does it cost?",
    priorSteps[0].sources,
    { dataScope: "public", threadHistory: priorSteps }
  );
  ctx.CORTEX_OWNER_BACKEND_BASE_URL = "https://" + ["laptop", "machine", "example", "ts", "net"].join(".");
  ctx.CORTEX_OWNER_BACKEND_TOKEN = "dummy-owner-token-abcdef990011223344";
  await ctx.CortexOwnerBackend.probe(true);
  const laptopFollowUp = await ctx.window.CortexLocalAI.answerViaOwnerLaptop(
    "How much does it cost?",
    priorSteps[0].sources,
    { dataScope: "public", threadHistory: priorSteps }
  );

  // Add second turn & renderViewport to inspect Follow-up #2 + single follow-up chip block + XSS escaping
  t0.steps.push({
    query: "Compare that with Durable Objects <v2>?",
    sources: priorSteps[0].sources,
    answer: "<p>Durable Objects provide strong single-point consistency.</p>",
    related: ["When should I choose 'KV' vs DO?"]
  });
  ctx.renderViewport();
  const multiHtml = els.activeThreadContainer.innerHTML;

  // Test resetToNewSearch exits open thread and hides bar
  ctx.resetToNewSearch();
  const openAfterReset = ctx.hasOpenActiveThread();
  const barDisplayAfterReset = els.activeThreadContextBar.style.display;

  console.log(JSON.stringify({
    emptyHasPrior: emptyCtx.includes("Prior Thread Conversation"),
    withPriorLen: withPriorCtx.length,
    withPriorText: withPriorCtx,
    anchoredCost,
    anchoredNoDup,
    openBefore,
    barDisplayOpen,
    barTitleOpen,
    barTurnsOpen,
    capturedExecArgs,
    demoOk: Boolean(demoFollowUp && demoFollowUp.active),
    laptopOk: Boolean(laptopFollowUp && laptopFollowUp.active),
    fetchCalls,
    multiHtml,
    openAfterReset,
    barDisplayAfterReset
  }));
})().catch((err) => { console.error(err && err.stack ? err.stack : String(err)); process.exit(1); });
"""
        res = subprocess.run([node, "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertFalse(out["emptyHasPrior"])
        self.assertLessEqual(out["withPriorLen"], 2800)
        self.assertIn("Prior Thread Conversation", out["withPriorText"])
        self.assertIn("eventually consistent global key-value store", out["withPriorText"])
        self.assertNotIn("Live Intelligence", out["withPriorText"])
        self.assertNotIn("Export", out["withPriorText"])
        self.assertIn("Cloudflare Workers KV", out["anchoredCost"])
        self.assertEqual(out["anchoredNoDup"], "Cloudflare Workers KV pricing limits")
        self.assertTrue(out["openBefore"])
        self.assertEqual(out["barDisplayOpen"], "flex")
        self.assertEqual(out["barTitleOpen"], "What is Cloudflare Workers KV?")
        self.assertEqual(out["barTurnsOpen"], "(1 turn)")
        self.assertEqual(out["capturedExecArgs"]["q"], "How many writes per second does it support?")
        self.assertTrue(out["capturedExecArgs"]["isF"])
        self.assertTrue(out["demoOk"])
        self.assertTrue(out["laptopOk"])
        self.assertTrue(all("openrouter.ai" not in c["url"] for c in out["fetchCalls"]))
        demo_call = next(c for c in out["fetchCalls"] if c["url"].endswith("/api/demo/chat"))
        laptop_call = next(c for c in out["fetchCalls"] if c["url"].endswith("/api/owner/public-chat"))
        self.assertIn("Prior Thread Conversation", demo_call["body"])
        self.assertIn("Prior Thread Conversation", laptop_call["body"])
        self.assertIn("Follow-up #2", out["multiHtml"])
        self.assertIn('id="btnThreadReturnDashboard"', out["multiHtml"])
        self.assertIn("&lt;v2&gt;", out["multiHtml"])
        self.assertNotIn("executeSearch('", out["multiHtml"])
        self.assertEqual(out["multiHtml"].count("Cortex Suggested Follow-up Searches:"), 1)
        self.assertFalse(out["openAfterReset"])
        self.assertEqual(out["barDisplayAfterReset"], "none")

        # Verify 2-step multi-turn thread syncs intact via /api/owner/threads (with owner token)
        with tempfile.TemporaryDirectory() as tmp:
            owner_tok = "dummy-owner-token-abcdef990011223344"
            cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp) / "multiturn.db",
                install_settings_path=Path(tmp) / "install.json",
                openrouter_api_key="",
                cloud_calls_enabled=False,
                owner_tailnet_host="machine.example.ts.net",
                owner_api_token=owner_tok,
            )
            srv, ctx, _thread = start_server(host="127.0.0.1", port=0, config=cfg)
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                saved = requests.post(
                    f"{base}/api/owner/threads",
                    json={
                        "id": "thread_multi_1",
                        "title": "What is Cloudflare Workers KV?",
                        "messages": [
                            {"query": "What is Cloudflare Workers KV?", "answer": "<p>Turn 1</p>"},
                            {"query": "How much does it cost?", "answer": "<p>Turn 2</p>"},
                        ],
                        "updatedAt": 9000,
                        "focus_mode": "web",
                    },
                    headers={"Origin": "https://ai.ambulkar.com", "X-Cortex-Owner-Token": owner_tok},
                    timeout=5,
                )
                self.assertEqual(saved.status_code, 200, saved.text)
                listed = requests.get(
                    f"{base}/api/owner/threads",
                    headers={"Origin": "https://ai.ambulkar.com", "X-Cortex-Owner-Token": owner_tok},
                    timeout=5,
                )
                self.assertEqual(listed.status_code, 200)
                thread_row = listed.json()["threads"][0]
                self.assertEqual(len(thread_row["messages"]), 2)
                self.assertEqual(thread_row["messages"][1]["query"], "How much does it cost?")
            finally:
                srv.shutdown()
                srv.server_close()
                ctx.close()

