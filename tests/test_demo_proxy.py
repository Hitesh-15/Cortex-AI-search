"""Part B public demo proxy tests ($0.00 mocked). The auto router is not permitted for visitors."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent


def _find_node_exe() -> str | None:
    node = shutil.which("node") or shutil.which("node.exe")
    if node:
        return node
    local_node = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "nodejs" / "node.exe"
    return str(local_node) if local_node.exists() else None


class TestDemoProxyWorker(unittest.TestCase):
    def test_worker_origin_model_caps_and_disabled_flag(self) -> None:
        node = _find_node_exe()
        self.assertIsNotNone(node, "Node.js is required")
        res = subprocess.run(
            [node, "tests/demo_proxy_worker_check.mjs"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertTrue(out["ok"])
        self.assertGreaterEqual(out["checks"], 16)

    def test_config_has_no_secret_and_defaults_off(self) -> None:
        toml = (REPO_ROOT / "workers" / "wrangler.toml").read_text(encoding="utf-8")
        client = (REPO_ROOT / "src" / "core" / "demo_proxy_client.js").read_text(encoding="utf-8")
        core = (REPO_ROOT / "workers" / "demo_proxy_core.js").read_text(encoding="utf-8")
        self.assertIn('DEMO_PROXY_ENABLED = "false"', toml)
        self.assertIn("preview_urls = false", toml)
        self.assertIn('id = "6a93fd5d2e8144baa1be218b16c60c85"', toml)
        self.assertNotIn("REPLACE_WITH_KV_NAMESPACE_ID", toml)
        self.assertNotIn("sk-or-", toml)
        self.assertNotIn("OPENROUTER_API_KEY =", toml)
        self.assertIn('const DEMO_PROXY_BASE_URL = "https://cortex-demo-proxy.ambulkar.workers.dev";', client)
        self.assertNotIn("sk-or-", client)
        self.assertNotIn("console.log", core)
        self.assertNotIn("sk-or-", core)
        owner = (REPO_ROOT / "src" / "core" / "owner_backend_client.js").read_text(encoding="utf-8")
        self.assertIn('const OWNER_BACKEND_BASE_URL = "";', owner)
        guide = (REPO_ROOT / "docs" / "deployment" / "PART-B-DEPLOY.md").read_text(encoding="utf-8")
        self.assertIn("https://cortex-demo-proxy.ambulkar.workers.dev", guide)
        self.assertIn("DEPLOYED & ENABLED", guide)
        self.assertIn("DEMO_PROXY_ENABLED = \"false\"", guide)
        self.assertIn("wrangler deploy --keep-vars", guide)
        self.assertIn("wrangler deploy --var DEMO_PROXY_ENABLED:true", guide)
        self.assertIn("wrangler secret put OPENROUTER_API_KEY", guide)
        self.assertIn("Google Cloud DNS", guide)
        self.assertIn("dynamically selects active cheap OpenAI or Google text models", guide)
        self.assertIn("/api/demo/sources?kind=trending&mode=web", guide)
        self.assertNotIn("ambu_key_openrouter", guide)
        self.assertNotIn("gemini-2.5-flash", guide)
        # openrouter/auto is not permitted
        self.assertIn("`openrouter/auto` is not permitted", guide)


class TestDemoProxySiteRoute(unittest.TestCase):
    def setUp(self) -> None:
        self.node_exe = _find_node_exe()
        self.assertIsNotNone(self.node_exe, "Node.js is required")

    def _run(self, script: str) -> dict:
        res = subprocess.run(
            [self.node_exe, "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"STDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}")
        return json.loads(res.stdout.strip().splitlines()[-1])

    def test_visitor_proxy_owner_key_and_kill_switch(self) -> None:
        probe = r"""
const fs = require("fs");
const vm = require("vm");

function makeHarness(seedLS = {}, fetchImpl = null, paOverride = null) {
  const ls = new Map(Object.entries(seedLS));
  const fetchCalls = [];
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
      getElementById: () => null,
      addEventListener: () => {}
    },
    navigator: {},
    location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
    URL, Date, Math, JSON, TextDecoder, TextEncoder,
    AbortSignal: { timeout: () => undefined },
    setTimeout: (fn) => 0, clearTimeout: () => {},
    setInterval: () => 0, clearInterval: () => {},
    addEventListener: () => {}, removeEventListener: () => {},
    crypto: { getRandomValues: (arr) => arr.fill(1) },
    fetch: async (url, opts = {}) => {
      const call = { url: String(url), body: opts && opts.body ? String(opts.body) : "" };
      fetchCalls.push(call);
      if (fetchImpl) return fetchImpl(call);
      return { ok: false, status: 404, json: async () => ({}) };
    },
    window: null
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync("src/core/browser_spend_guard.js", "utf8"), ctx);
  vm.runInContext(fs.readFileSync("src/core/demo_proxy_client.js", "utf8"), ctx);
  vm.runInContext(fs.readFileSync("src/core/local_ai_gateway.js", "utf8"), ctx);
  vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);
  if (paOverride) ctx.window.CortexPrivateAssistant = paOverride;
  ctx.window.CortexBrowserSpendGuard.resetForTests();
  return { ctx, fetchCalls };
}

const sources = [{ title: "CPI release", domain: "bls.gov", url: "https://www.bls.gov/cpi/", snippet: "The CPI rose.", num: 1 }];
const proxyUrl = "https://demo.example.test";

function proxyFetch(payload) {
  return async () => ({
    ok: true,
    status: payload.status || 200,
    json: async () => payload.json
  });
}

(async () => {
  const quiet = makeHarness();
  const quietSyn = await quiet.ctx.synthesizeAIResponse("What is CPI?", sources, "all", "medium", "medium");

  const demo = makeHarness({}, proxyFetch({
    json: {
      ok: true,
      answer: "The CPI rose 2.5 percent year over year.",
      model: "google/gemini-2.5-flash",
      prompt_tokens: 11,
      completion_tokens: 8,
      total_tokens: 19,
      cost_usd: 0.00002,
      cost_source: "estimated",
      latency_ms: 33
    }
  }));
  demo.ctx.CORTEX_DEMO_PROXY_BASE_URL = proxyUrl;
  const demoRoute = demo.ctx.window.CortexLocalAI.decidePublicCloudRoute({
    hasBackend: false,
    hasBrowserCloudKey: false,
    serverConfigLoaded: false,
    cloudCallsEnabled: null
  });
  const demoSyn = await demo.ctx.synthesizeAIResponse("What is CPI?", sources, "all", "medium", "medium");

  const mini = makeHarness({}, proxyFetch({
    json: {
      ok: true,
      answer: "A short public answer from the mini model.",
      model: "openai/gpt-4o-mini",
      prompt_tokens: 5,
      completion_tokens: 6,
      total_tokens: 11,
      cost_usd: 0.00001,
      cost_source: "openrouter",
      latency_ms: 20
    }
  }));
  mini.ctx.CORTEX_DEMO_PROXY_BASE_URL = proxyUrl;
  const miniDirect = await mini.ctx.window.CortexDemoProxy.chat("What is CPI?", "openai/gpt-4o-mini");

  const stalePick = makeHarness({}, proxyFetch({
    json: {
      ok: true,
      answer: "Dynamic proxy ignored stale @ mention and picked the newest cheap model.",
      model: "openai/gpt-6-luna-pro",
      prompt_tokens: 8,
      completion_tokens: 10,
      total_tokens: 18,
      cost_usd: 0.00001,
      cost_source: "openrouter",
      latency_ms: 22
    }
  }));
  stalePick.ctx.CORTEX_DEMO_PROXY_BASE_URL = proxyUrl;
  stalePick.ctx.appState.settings.model = "openai/gpt-6-luna-pro-stale";
  const staleSyn = await stalePick.ctx.synthesizeAIResponse("What is CPI?", sources, "all", "medium", "medium");

  const off = makeHarness({}, proxyFetch({
    status: 503,
    json: { ok: false, code: "DEMO_DISABLED", error: "Live Intelligence is paused" }
  }));
  off.ctx.CORTEX_DEMO_PROXY_BASE_URL = proxyUrl;
  const offSyn = await off.ctx.synthesizeAIResponse("What is CPI?", sources, "all", "medium", "medium");

  const capped = makeHarness({}, proxyFetch({
    status: 429,
    json: { ok: false, code: "VISITOR_DAILY_CAP", error: "Daily limit reached, try tomorrow" }
  }));
  capped.ctx.CORTEX_DEMO_PROXY_BASE_URL = proxyUrl;
  const capSyn = await capped.ctx.synthesizeAIResponse("What is CPI?", sources, "all", "medium", "medium");

  const owner = makeHarness({ ambu_key_openrouter: "owner-browser-key-placeholder" }, async (call) => ({
    ok: true,
    status: 200,
    json: async () => ({
      model: "google/gemini-2.5-flash",
      choices: [{ message: { content: "Owner answer using the saved browser key only." } }],
      usage: { prompt_tokens: 30, completion_tokens: 12, total_tokens: 42, cost: 0.00004 }
    })
  }));
  owner.ctx.CORTEX_DEMO_PROXY_BASE_URL = proxyUrl;
  const ownerRoute = owner.ctx.window.CortexLocalAI.decidePublicCloudRoute({
    hasBackend: false,
    hasBrowserCloudKey: true,
    serverConfigLoaded: false,
    cloudCallsEnabled: null
  });
  const ownerSyn = await owner.ctx.synthesizeAIResponse("What is CPI?", sources, "all", "medium", "medium");

  const killed = makeHarness({}, proxyFetch({
    json: { ok: true, answer: "should not be used", model: "google/gemini-2.5-flash" }
  }), {
    backendAvailable: true,
    openRouterConfiguredInEnv: true,
    cloudCallsEnabled: false,
    askLocalOllama: async () => ({ success: false, error: "offline" })
  });
  killed.ctx.CORTEX_DEMO_PROXY_BASE_URL = proxyUrl;
  killed.ctx.window.CortexBrowserSpendGuard.setServerConfig({ cloud_calls_enabled: false });
  const killedSyn = await killed.ctx.synthesizeAIResponse("What is CPI?", sources, "all", "medium", "medium");

  const personal = makeHarness();
  personal.ctx.CORTEX_DEMO_PROXY_BASE_URL = proxyUrl;
  const personalRoute = await personal.ctx.window.CortexLocalAI.tryDeskAnswer("Summarize my notes", sources, null, { dataScope: "notes" });

  console.log(JSON.stringify({
    quiet: { html: quietSyn.answerHTML, model: quietSyn.modelName, fetches: quiet.fetchCalls, route: quietSyn.telemetry.routeMode },
    demo: { html: demoSyn.answerHTML, model: demoSyn.modelName, telemetry: demoSyn.telemetry, fetches: demo.fetchCalls, route: demoRoute.route },
    mini: { model: miniDirect.model, fetches: mini.fetchCalls, ok: miniDirect.ok },
    stale: { model: staleSyn.modelName, fetches: stalePick.fetchCalls, status: staleSyn.telemetry.statusLine },
    off: { html: offSyn.answerHTML, model: offSyn.modelName, status: offSyn.telemetry.statusLine },
    cap: { html: capSyn.answerHTML, model: capSyn.modelName, status: capSyn.telemetry.statusLine },
    owner: { html: ownerSyn.answerHTML, model: ownerSyn.modelName, telemetry: ownerSyn.telemetry, fetches: owner.fetchCalls, route: ownerRoute.route },
    killed: { html: killedSyn.answerHTML, fetches: killed.fetchCalls, status: killedSyn.telemetry.statusLine },
    personal: { route: personalRoute.routeMode, fetches: personal.fetchCalls }
  }));
})().catch((err) => {
  console.error(err && err.stack ? err.stack : err);
  process.exit(1);
});
"""
        out = self._run(probe)

        self.assertIn("Live Intelligence is paused", out["quiet"]["html"])
        self.assertIn("Source Summary", out["quiet"]["html"])
        self.assertEqual(out["quiet"]["model"], "Source Summary (Extractive)")
        self.assertEqual(out["quiet"]["route"], "demo_proxy_off")
        quiet_chats = [call for call in out["quiet"]["fetches"] if str(call["url"]).endswith("/api/demo/chat")]
        self.assertEqual(len(quiet_chats), 1)
        self.assertTrue(quiet_chats[0]["url"].startswith("https://cortex-demo-proxy.ambulkar.workers.dev"))
        self.assertNotIn("sk-or-", quiet_chats[0].get("body") or "")

        self.assertEqual(out["demo"]["route"], "demo_proxy")
        self.assertEqual(out["demo"]["telemetry"]["statusLine"], "Live Intelligence")
        self.assertIn("Live Intelligence", out["demo"]["html"])
        self.assertEqual(out["demo"]["model"], "google/gemini-2.5-flash")
        demo_chats = [call for call in out["demo"]["fetches"] if call["url"].endswith("/api/demo/chat")]
        self.assertEqual(len(demo_chats), 1)
        self.assertTrue(demo_chats[0]["url"].startswith("https://demo.example.test"))
        demo_body = json.loads(demo_chats[0]["body"])
        self.assertEqual(set(demo_body.keys()), {"question", "context"})
        self.assertEqual(demo_body["question"], "What is CPI?")
        self.assertIn("CPI release", demo_body["context"])
        self.assertIn("Current ", demo_body["context"])
        self.assertNotIn("openrouter.ai", demo_chats[0]["url"])

        mini_chats = [call for call in out["mini"]["fetches"] if str(call["url"]).endswith("/api/demo/chat")]
        self.assertEqual(len(mini_chats), 1)
        mini_body = json.loads(mini_chats[0]["body"])
        self.assertEqual(mini_body["model"], "openai/gpt-4o-mini")
        self.assertTrue(out["mini"]["ok"])

        stale_chats = [call for call in out["stale"]["fetches"] if str(call["url"]).endswith("/api/demo/chat")]
        self.assertEqual(len(stale_chats), 1)
        self.assertEqual(set(json.loads(stale_chats[0]["body"]).keys()), {"question", "context"})
        self.assertEqual(out["stale"]["model"], "openai/gpt-6-luna-pro")
        self.assertEqual(out["stale"]["status"], "Live Intelligence")

        self.assertEqual(out["off"]["status"], "Live Intelligence is paused")
        self.assertIn("Live Intelligence is paused", out["off"]["html"])
        self.assertNotIn("Answered by the public demo", out["off"]["html"])
        self.assertEqual(out["off"]["model"], "Source Summary (Extractive)")

        self.assertEqual(out["cap"]["status"], "Daily limit reached, try tomorrow")
        self.assertIn("Daily limit reached, try tomorrow", out["cap"]["html"])
        self.assertNotIn("Live Intelligence", out["cap"]["html"])
        self.assertEqual(out["cap"]["model"], "Source Summary (Extractive)")

        self.assertNotEqual(out["owner"]["route"], "browser_direct")
        self.assertNotEqual(out["owner"]["telemetry"]["routeMode"], "browser_direct")
        self.assertNotIn("Using your OpenRouter key", out["owner"]["html"])
        self.assertTrue(all("openrouter.ai" not in call["url"] for call in out["owner"]["fetches"]))
        self.assertTrue(any(call["url"].endswith("/api/demo/chat") for call in out["owner"]["fetches"]))

        self.assertIn("Key found, cloud calls switched off", out["killed"]["html"])
        self.assertFalse(any(str(call["url"]).endswith("/api/demo/chat") for call in out["killed"]["fetches"]))

        self.assertNotEqual(out["personal"].get("route"), "demo_proxy")
        self.assertTrue(all("/api/demo/chat" not in call["url"] for call in out["personal"]["fetches"]))

    def test_lab_site_has_no_live_demo_panel(self) -> None:
        html = (REPO_ROOT / "showcase" / "site" / "index.html").read_text(encoding="utf-8")
        self.assertIn("sample data", html.lower())
        self.assertIn("https://ai.ambulkar.com", html)
        self.assertNotIn("/api/demo/chat", html)
        self.assertNotIn("DEMO_PROXY_BASE_URL", html)

    def test_clean_hero_and_public_eight_tickers_route(self) -> None:
        main_html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('id="demoStatusPanel"', main_html)
        self.assertNotIn('id="demoStatusText"', main_html)
        self.assertIn('id="threadSyncStatus"', main_html)

        probe = r"""
const fs = require("fs");
const vm = require("vm");
const updates = {};
const calls = [];
const ctx = {
  console: { log: () => {}, warn: () => {}, error: () => {}, info: () => {} },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: {
    readyState: "complete",
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: () => null,
    addEventListener: () => {}
  },
  navigator: {},
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  URL, Date, Math, JSON, TextDecoder, TextEncoder,
  AbortController,
  AbortSignal: { timeout: () => undefined },
  setTimeout: () => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (arr) => arr.fill(1) },
  fetch: async (url) => {
    calls.push(String(url));
    if (String(url).endsWith("/api/demo/tickers")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          tickers: {
            gold: { val: "$3,650.25/oz", change: "+1.40%", isUp: true, raw: 3650.25 },
            silver: { val: "$44.10/oz", change: "+2.56%", isUp: true, raw: 44.1 },
            copper: { val: "$4.95/lb", change: "+1.02%", isUp: true, raw: 4.95 },
            oil: { val: "$71.40/bbl", change: "+2.00%", isUp: true, raw: 71.4 },
            sp500: { val: "6,120.50", change: "+0.34%", isUp: true, raw: 6120.5 },
            nasdaq: { val: "19,850.20", change: "+0.25%", isUp: true, raw: 19850.2 },
            us10y: { val: "4.18%", change: "+6 bps", isUp: true, raw: 4.18 },
            vix: { val: "14.25", change: "-5.00%", isUp: false, raw: 14.25 }
          }
        })
      };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("src/core/browser_spend_guard.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/demo_proxy_client.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/local_ai_gateway.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);
ctx.cortexTemporal.updateAsset = (k, val, change, isUp, raw) => { updates[k] = { val, change, isUp, raw }; };
ctx.cortexTemporal.markFeedSynced = () => {};
(async () => {
  await ctx.fetchLiveMarketTickers();
  console.log(JSON.stringify({ calls, keys: Object.keys(updates).sort(), copper: updates.copper, us10y: updates.us10y }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
        out = self._run(probe)
        self.assertEqual(out["keys"], ["copper", "gold", "nasdaq", "oil", "silver", "sp500", "us10y", "vix"])
        self.assertEqual(out["copper"]["val"], "$4.95/lb")
        self.assertEqual(out["us10y"]["change"], "+6 bps")
        self.assertTrue(any(u.endswith("/api/demo/tickers") for u in out["calls"]))
        self.assertFalse(any("/api/demo/status" in u for u in out["calls"]))

    def test_frontier_models_showcase_and_live_refresh(self) -> None:
        main_html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="frontierModelsSection"', main_html)
        self.assertIn('id="frontierModelsDock"', main_html)
        self.assertIn('id="frontierModelsStrip"', main_html)
        self.assertIn('id="btnRefreshModels"', main_html)
        self.assertNotIn('id="demoStatusPanel"', main_html)

        probe = r"""
const fs = require("fs");
const vm = require("vm");
const calls = [];
let phase = "initial";
const INITIAL_MODELS = {
  ok: true,
  synced_at: "2026-12-11T12:00:00.000Z",
  latest_by_family: [
    { id: "google/gemini-4-neon", name: "Google: Gemini 4 Neon", family: "google", familyLabel: "Google Gemini", created: 1795006977, contextLength: 1048576, promptPerM: 3, completionPerM: 15 },
    { id: "openai/gpt-6.2-astra-pro", name: "OpenAI: GPT-6.2 Astra Pro", family: "openai", familyLabel: "OpenAI GPT", created: 1794938432, contextLength: 1050000, promptPerM: 8, completionPerM: 40 },
    { id: "anthropic/claude-fable-5.2", name: "Anthropic: Claude Fable 5.2", family: "anthropic", familyLabel: "Anthropic Claude", created: 1794253781, contextLength: 1000000, promptPerM: 8, completionPerM: 40 }
  ],
  models: [
    { id: "google/gemini-4-neon", name: "Google: Gemini 4 Neon", family: "google", familyLabel: "Google Gemini", created: 1795006977, contextLength: 1048576, promptPerM: 3, completionPerM: 15 },
    { id: "openai/gpt-6.2-astra-pro", name: "OpenAI: GPT-6.2 Astra Pro", family: "openai", familyLabel: "OpenAI GPT", created: 1794938432, contextLength: 1050000, promptPerM: 8, completionPerM: 40 },
    { id: "google/gemini-4-hydrogen", name: "Google: Gemini 4 Hydrogen", family: "google", familyLabel: "Google Gemini", created: 1794506460, contextLength: 1048576, promptPerM: 1.5, completionPerM: 7.5 },
    { id: "google/gemini-4-carbon", name: "Google: Gemini 4 Carbon", family: "google", familyLabel: "Google Gemini", created: 1794326871, contextLength: 1048576, promptPerM: 4, completionPerM: 20 },
    { id: "anthropic/claude-fable-5.2", name: "Anthropic: Claude Fable 5.2", family: "anthropic", familyLabel: "Anthropic Claude", created: 1794253781, contextLength: 1000000, promptPerM: 8, completionPerM: 40 },
    { id: "anthropic/claude-mythos-5.2", name: "Anthropic: Claude Mythos 5.2", family: "anthropic", familyLabel: "Anthropic Claude", created: 1794189415, contextLength: 1000000, promptPerM: 8, completionPerM: 40 }
  ]
};
const REFRESHED_MODELS = {
  ok: true,
  synced_at: "2026-12-11T12:35:00.000Z",
  latest_by_family: [
    { id: "google/gemini-5-nova", name: "Google: Gemini 5 Nova", family: "google", familyLabel: "Google Gemini", created: 1797000000, contextLength: 2097152, promptPerM: 3, completionPerM: 15 },
    ...INITIAL_MODELS.latest_by_family.slice(1)
  ],
  models: [
    { id: "google/gemini-5-nova", name: "Google: Gemini 5 Nova", family: "google", familyLabel: "Google Gemini", created: 1797000000, contextLength: 2097152, promptPerM: 3, completionPerM: 15 },
    ...INITIAL_MODELS.models
  ]
};
const els = {
  frontierModelsStrip: { innerHTML: "" },
  frontierSyncLabel: { textContent: "Auto-Sync" },
  refreshModelsIcon: { classList: { add: () => {}, remove: () => {} } },
  btnRefreshModels: { querySelector: () => els.refreshModelsIcon },
  searchInput: { value: "", selectionStart: 0, focus: () => {}, setSelectionRange: () => {} },
  atMentionMenu: { innerHTML: "", style: { display: "none" }, contains: () => false }
};
const ls = new Map();
const ctx = {
  console: { log: () => {}, warn: () => {}, error: () => {}, info: () => {} },
  localStorage: { getItem: (k) => (ls.has(k) ? ls.get(k) : null), setItem: (k, v) => ls.set(k, String(v)), removeItem: (k) => ls.delete(k) },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: {
    readyState: "complete",
    hidden: false,
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: (id) => els[id] || null,
    addEventListener: () => {}
  },
  navigator: {},
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  URL, Date, Math, JSON, TextDecoder, TextEncoder,
  AbortController,
  AbortSignal: { timeout: () => undefined },
  setTimeout: () => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (arr) => arr.fill(1) },
  fetch: async (url) => {
    const u = String(url);
    calls.push(u);
    if (u.includes("/api/demo/models")) {
      return { ok: true, status: 200, json: async () => (phase === "refresh" ? REFRESHED_MODELS : INITIAL_MODELS) };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("src/core/browser_spend_guard.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/demo_proxy_client.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/local_ai_gateway.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);
(async () => {
  const okInit = await ctx.fetchLatestModelsAuto(false);
  const stripInitial = els.frontierModelsStrip.innerHTML;
  const syncLabelInitial = els.frontierSyncLabel.textContent;
  const atIds = vm.runInContext("AT_MENTION_MODELS.map(m => m.id)", ctx);
  const liveIds = vm.runInContext("LIVE_TRUSTED_FRONTIER_MODELS.map(m => m.id)", ctx);
  els.searchInput.value = "@carbon";
  els.searchInput.selectionStart = 7;
  ctx.handleAtMentionQuery();
  const carbonMenu = els.atMentionMenu.innerHTML;
  els.searchInput.value = "@mythos";
  els.searchInput.selectionStart = 7;
  ctx.handleAtMentionQuery();
  const mythosMenu = els.atMentionMenu.innerHTML;
  ctx.selectFrontierModelPill("google/gemini-4-neon");
  const selectedVal = els.searchInput.value;

  ctx.renderFrontierModelsShowcase([
    { id: "openai/gpt-x\\'test", name: "GPT <Edge>", family: "openai", familyLabel: "OpenAI", created: "bad", contextLength: "bad", promptPerM: "", completionPerM: "NaN" }
  ], "2026-12-11T12:00:00.000Z");
  const edgeStrip = els.frontierModelsStrip.innerHTML;

  phase = "refresh";
  const okRefresh = await ctx.fetchLatestModelsAuto(true);
  const stripRefreshed = els.frontierModelsStrip.innerHTML;
  const atIdsRefreshed = vm.runInContext("AT_MENTION_MODELS.map(m => m.id)", ctx);
  const shortDeepSeek = ctx.formatFrontierShortName("DeepSeek: DeepSeek V4.1 Flash 1017", "deepseek/deepseek-v4.1-flash-1017");
  const shortGrokSpace = ctx.formatFrontierShortName("SpaceXSI: Grok 4.7", "x-ai/grok-4.7");
  const shortGrokXai = ctx.formatFrontierShortName("xAI: Grok 4.7", "x-ai/grok-4.7");
  const shortGpt = ctx.formatFrontierShortName("OpenAI: GPT-6.3 Astra", "openai/gpt-6.3-astra");
  const shortHelium = ctx.formatFrontierShortName("Google: Gemini Helium", "google/gemini-helium");
  console.log(JSON.stringify({
    okInit, okRefresh, calls, stripInitial, syncLabelInitial, atIds, liveIds, carbonMenu, mythosMenu, selectedVal, edgeStrip, stripRefreshed, atIdsRefreshed, shortDeepSeek, shortGrokSpace, shortGrokXai, shortGpt, shortHelium
  }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
        out = self._run(probe)
        self.assertTrue(out["okInit"])
        self.assertTrue(out["okRefresh"])
        self.assertTrue(all("openrouter.ai" not in u for u in out["calls"]))
        self.assertTrue(any(u.endswith("/api/demo/models") for u in out["calls"]))
        self.assertTrue(any(u.endswith("/api/demo/models?refresh=1") for u in out["calls"]))
        self.assertEqual(out["atIds"][0], "google/gemini-4-neon")
        self.assertEqual(out["atIds"][1], "openai/gpt-6.2-astra-pro")
        self.assertEqual(out["atIds"][2], "anthropic/claude-fable-5.2")
        self.assertIn("google/gemini-4-carbon", out["carbonMenu"])
        self.assertIn("anthropic/claude-mythos-5.2", out["mythosMenu"])
        self.assertNotIn("applyChosenMentionTag('", out["mythosMenu"])
        self.assertIn("Gemini 4 Neon", out["stripInitial"])
        self.assertIn("frontier-dot-google", out["stripInitial"])
        self.assertNotIn("frontier-model-family", out["stripInitial"])
        self.assertNotIn("frontier-model-new", out["stripInitial"])
        self.assertEqual(out["shortDeepSeek"], "DeepSeek V4.1 Flash")
        self.assertEqual(out["shortGrokSpace"], "Grok 4.7")
        self.assertEqual(out["shortGrokXai"], "Grok 4.7")
        self.assertEqual(out["shortGpt"], "GPT-6.3 Astra")
        self.assertEqual(out["shortHelium"], "Gemini Helium")
        self.assertIn("Synced ", out["syncLabelInitial"])
        self.assertEqual(out["selectedVal"], "@google/gemini-4-neon ")
        self.assertNotIn("NaN", out["edgeStrip"])
        self.assertNotIn("$0.00", out["edgeStrip"])
        self.assertNotIn("selectFrontierModelPill('", out["edgeStrip"])
        self.assertIn("&lt;Edge&gt;", out["edgeStrip"])
        self.assertEqual(out["atIdsRefreshed"][0], "google/gemini-5-nova")
        self.assertIn("Gemini 5 Nova", out["stripRefreshed"])

