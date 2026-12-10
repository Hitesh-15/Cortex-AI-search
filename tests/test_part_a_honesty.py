"""Part A unit tests: public site honesty, HN attribution, topic follow-ups, and owner key route ($0.00 mocked)."""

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


class TestPartAPublicHonestyAndOwnerKey(unittest.TestCase):
    def setUp(self) -> None:
        self.node_exe = _find_node_exe()
        self.assertIsNotNone(self.node_exe, "Node.js is required to execute Part A browser logic checks")

    def _run_node(self, script: str) -> dict:
        res = subprocess.run(
            [self.node_exe, "-e", script],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, f"Node script failed:\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}")
        return json.loads(res.stdout.strip().splitlines()[-1])

    def test_story1_visitor_honest_status_and_backend_states(self) -> None:
        probe = r"""
const fs = require("fs");
const vm = require("vm");

function makeHarness(seedLS = {}, paOverride = null) {
  const ls = new Map(Object.entries(seedLS));
  const ss = new Map();
  const els = {
    apiKeyInput: { value: seedLS.ambu_key_openrouter || "", type: "password" },
    apiKeyStatusMessage: { innerHTML: "" },
    gatewayStatusBadge: { style: {}, innerHTML: "", title: "" },
    btnTestApiKey: { innerHTML: "" }
  };
  const fetchCalls = [];
  const consoleLogs = [];
  const ctx = {
    console: {
      log: (...a) => consoleLogs.push(a.join(" ")),
      warn: (...a) => consoleLogs.push(a.join(" ")),
      error: (...a) => consoleLogs.push(a.join(" ")),
      info: (...a) => consoleLogs.push(a.join(" "))
    },
    localStorage: {
      getItem: (k) => (ls.has(k) ? ls.get(k) : null),
      setItem: (k, v) => ls.set(k, String(v)),
      removeItem: (k) => ls.delete(k)
    },
    sessionStorage: {
      getItem: (k) => (ss.has(k) ? ss.get(k) : null),
      setItem: (k, v) => ss.set(k, String(v)),
      removeItem: (k) => ss.delete(k)
    },
    document: {
      querySelector: () => null,
      querySelectorAll: () => [],
      getElementById: (id) => els[id] || null,
      addEventListener: () => {}
    },
    navigator: {},
    location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
    URL,
    Date,
    Math,
    JSON,
    TextDecoder,
    AbortSignal: { timeout: () => undefined },
    setTimeout: (fn) => 0,
    clearTimeout: () => {},
    setInterval: () => 0,
    clearInterval: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    crypto: { getRandomValues: (arr) => arr.fill(0xcd) },
    fetch: async (url, opts = {}) => {
      fetchCalls.push({ url: String(url), opts });
      return { ok: false, status: 404, json: async () => ({}) };
    },
    window: null,
    _els: els,
    _ls: ls
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync("src/core/browser_spend_guard.js", "utf8"), ctx);
  vm.runInContext(fs.readFileSync("src/core/local_ai_gateway.js", "utf8"), ctx);
  vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);
  if (paOverride) {
    ctx.window.CortexPrivateAssistant = paOverride;
  }
  ctx.window.CortexBrowserSpendGuard.resetForTests();
  return { ctx, fetchCalls, consoleLogs, els, ls };
}

(async () => {
  // Case A: Static public visitor (no backend, no saved key)
  const v = makeHarness({});
  const visitorSources = [{
    title: "Nano Banana 3: Image Generation Release",
    domain: "blog.google",
    url: "https://blog.google/technology/ai/nano-banana-3/",
    snippet: "Google DeepMind introduced Nano Banana 3 for photorealistic image generation and editing.",
    metaPoints: 1259,
    metaComments: 575,
    hnDiscussionUrl: "https://news.ycombinator.com/item?id=42000123",
    num: 1
  }];
  const visitorSyn = await v.ctx.synthesizeAIResponse("Nano Banana 3", visitorSources, "all", "medium", "medium");
  v.ctx.updateGatewayStatusBadge();

  // Case B: Backend present with env key=true, CLOUD_CALLS_ENABLED=false
  const off = makeHarness({}, {
    backendAvailable: true,
    openRouterConfiguredInEnv: true,
    cloudCallsEnabled: false,
    askLocalOllama: async () => ({ success: false, error: "Ollama offline" })
  });
  off.ctx.window.CortexBrowserSpendGuard.setServerConfig({ cloud_calls_enabled: false });
  const offRoute = await off.ctx.window.CortexLocalAI.tryDeskAnswer("What is CPI?", visitorSources, null, { dataScope: "public" });
  const offSyn = await off.ctx.synthesizeAIResponse("What is CPI?", visitorSources, "all", "medium", "medium");
  off.ctx.updateGatewayStatusBadge();

  // Case C: Backend present with env key=true, CLOUD_CALLS_ENABLED=true AND browser key saved -> server route unchanged
  let serverCalls = 0;
  const srv = makeHarness({ ambu_key_openrouter: "sk-or-v1-dummy-testkey-owner1234567890" }, {
    backendAvailable: true,
    openRouterConfiguredInEnv: true,
    cloudCallsEnabled: true,
    askLocalOllama: async () => ({ success: false }),
    askPublicOpenRouter: async () => {
      serverCalls += 1;
      return {
        success: true,
        text: "CPI rose 2.5% YoY [1].",
        modelUsed: "google/gemini-2.5-flash",
        estimatedCostUsd: 0.00021,
        promptTokens: 80,
        completionTokens: 20,
        totalTokens: 100
      };
    }
  });
  srv.ctx.window.CortexBrowserSpendGuard.setServerConfig({ cloud_calls_enabled: true });
  const srvRoute = await srv.ctx.window.CortexLocalAI.tryDeskAnswer("What is CPI?", visitorSources, null, {
    dataScope: "public",
    hasBrowserCloudKey: true
  });
  srv.ctx.updateGatewayStatusBadge();

  console.log(JSON.stringify({
    visitorHtml: visitorSyn.answerHTML,
    visitorModel: visitorSyn.modelName,
    visitorBadge: v.els.gatewayStatusBadge.innerHTML,
    visitorFetchCount: v.fetchCalls.length,
    offRoute,
    offHtml: offSyn.answerHTML,
    offBadge: off.els.gatewayStatusBadge.innerHTML,
    srvCalls: serverCalls,
    srvRoute,
    srvBadge: srv.els.gatewayStatusBadge.innerHTML
  }));
})();
"""
        out = self._run_node(probe)
        # Case A assertions: honest status line, single model label, no false server card or cloud kill switch error
        self.assertIn("Live AI answers aren&#039;t on for this public demo yet. Showing a summary of the sources.", out["visitorHtml"])
        self.assertNotIn("OpenRouter Server Key Ready", out["visitorHtml"])
        self.assertNotIn("CLOUD_CALLS_ENABLED=false", out["visitorHtml"])
        self.assertNotIn("Extractive Fallback (No AI Key)", out["visitorHtml"])
        self.assertEqual(out["visitorModel"], "Source Summary (Extractive)")
        self.assertIn("Source Summary (Extractive)", out["visitorHtml"])
        self.assertEqual(out["visitorFetchCount"], 0)

        # Case B assertions: Key found, cloud calls switched off (not "Server Key Ready")
        self.assertEqual(out["offRoute"]["statusLine"], "Key found, cloud calls switched off")
        self.assertIn("Key found, cloud calls switched off", out["offHtml"])
        self.assertNotIn("OpenRouter Server Key Ready", out["offHtml"])
        self.assertIn("Key found, cloud calls switched off", out["offBadge"])

        # Case C assertions: Backend connected keeps server route unchanged even with browser key stored
        self.assertEqual(out["srvCalls"], 1)
        self.assertTrue(out["srvRoute"]["active"])
        self.assertEqual(out["srvRoute"]["routeMode"], "server")
        self.assertIn("OpenRouter Server Key Ready", out["srvBadge"])

    def test_story3_followup_topics_grounded_and_no_llm_leakage(self) -> None:
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const ctx = {
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: { querySelector: () => null, querySelectorAll: () => [], getElementById: () => null, addEventListener: () => {} },
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  Date, Math, JSON, URL,
  setTimeout: () => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (a) => a.fill(1) },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);

const nbQuestions = ctx.generateRelatedQuestions(
  "Nano Banana 3",
  "all",
  "<p>Nano Banana 3 releases on Google Blog for high-resolution image generation and editing with SynthID.</p>",
  [{ title: "Introducing Nano Banana 3", domain: "blog.google", url: "https://blog.google/nano-banana-3", snippet: "Photorealistic image generation model." }],
  []
);
const aaplQuestions = ctx.generateRelatedQuestions(
  "AAPL",
  "all",
  "<p>Apple Inc. reported Q4 quarterly revenue growth and gross margin expansion.</p>",
  [{ title: "Apple Q4 10-K Highlights", domain: "sec.gov", url: "https://sec.gov/aapl", snippet: "AAPL quarterly financials." }],
  []
);
const gilQuestions = ctx.generateRelatedQuestions(
  "GIL",
  "all",
  "<p>CPython's Global Interpreter Lock (GIL) serializes bytecode execution across threads in Python.</p>",
  [{ title: "PEP 703 – Making the Global Interpreter Lock Optional in CPython", domain: "peps.python.org", url: "https://peps.python.org/pep-0703/", snippet: "Python threading and interpreter lock architecture." }],
  []
);
const llmQuestions = ctx.generateRelatedQuestions(
  "LLM",
  "all",
  "<p>Large language models use transformer self-attention and RLHF post-training.</p>",
  [{ title: "LLM Reasoning and Benchmarks", domain: "arxiv.org", url: "https://arxiv.org/abs/2401.00001", snippet: "Transformer reasoning benchmarks." }],
  []
);
console.log(JSON.stringify({ nbQuestions, aaplQuestions, gilQuestions, llmQuestions }));
"""
        out = self._run_node(probe)
        self.assertEqual(len(out["nbQuestions"]), 3)
        for q in out["nbQuestions"]:
            ql = q.lower()
            self.assertNotIn("swe-bench", ql)
            self.assertNotIn("chain-of-thought", ql)
            self.assertNotIn("chain of thought", ql)
            self.assertIn("nano banana 3", ql)
        self.assertEqual(len(out["aaplQuestions"]), 3)
        for q in out["aaplQuestions"]:
            ql = q.lower()
            self.assertNotIn("swe-bench", ql)
            self.assertNotIn("chain-of-thought", ql)
            self.assertIn("aapl", ql)
        for q in out["gilQuestions"]:
            ql = q.lower()
            self.assertNotIn("earnings", ql)
            self.assertNotIn("p/e multiple", ql)
            self.assertNotIn("sec filings", ql)
        for q in out["llmQuestions"]:
            ql = q.lower()
            self.assertNotIn("earnings", ql)
            self.assertNotIn("p/e multiple", ql)

    def test_story5_owner_key_isolation_telemetry_and_remove_key(self) -> None:
        html_txt = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="btnRemoveApiKey"', html_txt)
        self.assertIn("removeOpenRouterApiKey()", html_txt)

        probe = r"""
const fs = require("fs");
const vm = require("vm");
const ownerKey = "sk-or-v1-dummy-testkey-owner9988776655";
const ls = new Map([["ambu_key_openrouter", ownerKey]]);
const ss = new Map();
const els = {
  apiKeyInput: { value: ownerKey, type: "password" },
  apiKeyStatusMessage: { innerHTML: "" },
  gatewayStatusBadge: { style: {}, innerHTML: "", title: "" },
  btnTestApiKey: { innerHTML: "" },
  btnRemoveApiKey: { innerHTML: "" }
};
const fetchLog = [];
const consoleLogs = [];
const ctx = {
  console: {
    log: (...a) => consoleLogs.push(a.join(" ")),
    warn: (...a) => consoleLogs.push(a.join(" ")),
    error: (...a) => consoleLogs.push(a.join(" ")),
    info: (...a) => consoleLogs.push(a.join(" "))
  },
  localStorage: {
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => ls.set(k, String(v)),
    removeItem: (k) => ls.delete(k)
  },
  sessionStorage: {
    getItem: (k) => (ss.has(k) ? ss.get(k) : null),
    setItem: (k, v) => ss.set(k, String(v)),
    removeItem: (k) => ss.delete(k)
  },
  document: {
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: (id) => els[id] || null,
    addEventListener: () => {}
  },
  navigator: {},
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  URL, Date, Math, JSON, TextDecoder,
  AbortSignal: { timeout: () => undefined },
  setTimeout: () => 0,
  clearTimeout: () => {},
  setInterval: () => 0,
  clearInterval: () => {},
  addEventListener: () => {},
  removeEventListener: () => {},
  crypto: { getRandomValues: (arr) => arr.fill(0xab) },
  fetch: async (url, opts = {}) => {
    const u = String(url);
    fetchLog.push({
      url: u,
      headers: opts.headers || {},
      body: typeof opts.body === "string" ? opts.body : ""
    });
    if (u.startsWith("https://openrouter.ai/api/v1/auth/key")) {
      return { ok: true, status: 200, json: async () => ({ data: { label: "Owner Key", limit: 10, usage: 0.25 } }) };
    }
    if (u.startsWith("https://openrouter.ai/api/v1/models")) {
      return { ok: true, status: 200, json: async () => ({ data: [{ id: "openai/gpt-4o-mini", name: "GPT-4o Mini", pricing: { prompt: "0.00000015", completion: "0.0000006" } }] }) };
    }
    if (u.startsWith("https://openrouter.ai/api/v1/chat/completions")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          model: "openai/gpt-4o-mini",
          usage: { prompt_tokens: 120, completion_tokens: 45, total_tokens: 165 },
          choices: [{ message: { content: "Nano Banana 3 is an image generation model released by Google DeepMind [1]." } }]
        })
      };
    }
    // Non-OpenRouter external search endpoint simulation
    return { ok: true, status: 200, json: async () => ({ hits: [] }) };
  },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("src/core/browser_spend_guard.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/local_ai_gateway.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);

(async () => {
  ctx.window.CortexBrowserSpendGuard.resetForTests();
  ctx.appState.settings.model = "openai/gpt-4o-mini";

  // Simulate an external host request (must NEVER carry the owner key)
  await ctx.fetch("https://hn.algolia.com/api/v1/search?query=Nano%20Banana%203");
  await ctx.testOpenRouterApiKeyNow();

  const sources = [{ title: "Nano Banana 3", domain: "blog.google", url: "https://blog.google/nano-banana-3", snippet: "Image generation release.", num: 1 }];
  const ownerSyn = await ctx.synthesizeAIResponse("Nano Banana 3", sources, "all", "medium", "medium");
  const spendSummary = ctx.window.CortexBrowserSpendGuard.getSummary();
  const syncPayload = ctx.CortexLiveSyncEngine.buildSyncPayload("room_test", [], 0, [], false);

  // Now remove key and verify next search does NOT hit openrouter.ai
  const beforeRemoveFetches = fetchLog.length;
  ctx.removeOpenRouterApiKey();
  const afterRemoveKeyVal = ls.get("ambu_key_openrouter") || null;
  const afterRemoveInputVal = els.apiKeyInput.value;
  const postRemoveSyn = await ctx.synthesizeAIResponse("Nano Banana 3", sources, "all", "medium", "medium");
  const postRemoveNewOpenRouterFetches = fetchLog.slice(beforeRemoveFetches).filter(f => f.url.includes("openrouter.ai")).length;

  console.log(JSON.stringify({
    ownerKey,
    fetchLog,
    consoleLogs,
    syncPayloadJson: JSON.stringify(syncPayload),
    ownerSyn,
    spendSummary,
    afterRemoveKeyVal,
    afterRemoveInputVal,
    postRemoveHtml: postRemoveSyn.answerHTML,
    postRemoveNewOpenRouterFetches
  }));
})();
"""
        out = self._run_node(probe)
        owner_key = out["ownerKey"]

        # 1. Key sent ONLY to openrouter.ai, NEVER to another host, NEVER logged, NEVER in sync payload
        openrouter_calls = 0
        non_or_calls = 0
        for req in out["fetchLog"]:
            host = req["url"].split("://", 1)[1].split("/", 1)[0].lower()
            serialized = json.dumps(req)
            if host == "openrouter.ai":
                openrouter_calls += 1
            else:
                non_or_calls += 1
                self.assertNotIn(owner_key, serialized, f"Owner key leaked to non-OpenRouter host: {req['url']}")
                self.assertNotIn("bearer", json.dumps(req["headers"]).lower())
        self.assertGreaterEqual(openrouter_calls, 3)  # auth/key, models, chat/completions
        self.assertGreaterEqual(non_or_calls, 1)  # hn.algolia.com
        for line in out["consoleLogs"]:
            self.assertNotIn(owner_key, line)
        self.assertNotIn(owner_key, out["syncPayloadJson"])

        # 2. Answer telemetry assertions: status, model, tokens, computed cost labeled estimated, latency, spend guard
        syn = out["ownerSyn"]
        self.assertIn("Using your OpenRouter key", syn["answerHTML"])
        self.assertEqual(syn["telemetry"]["promptTokens"], 120)
        self.assertEqual(syn["telemetry"]["completionTokens"], 45)
        self.assertEqual(syn["telemetry"]["totalTokens"], 165)
        self.assertIn("120 in / 45 out (165 tokens)", syn["answerHTML"])
        self.assertEqual(syn["telemetry"]["costSource"], "estimated")
        self.assertIn("(estimated)", syn["answerHTML"])
        self.assertIn("ms", syn["answerHTML"])
        self.assertGreater(syn["costUSD"], 0.0)
        self.assertLess(out["spendSummary"]["monthlyUsd"], 0.001)  # settled down from worst-case reserve

        # 3. Remove key assertions: cleared everywhere, subsequent query stays offline extractive
        self.assertIsNone(out["afterRemoveKeyVal"])
        self.assertEqual(out["afterRemoveInputVal"], "")
        self.assertEqual(out["postRemoveNewOpenRouterFetches"], 0)
        self.assertIn("Live AI answers aren&#039;t on for this public demo yet. Showing a summary of the sources.", out["postRemoveHtml"])
        self.assertNotIn("Using your OpenRouter key", out["postRemoveHtml"])

    def test_story2_hn_engagement_attributed_only_to_hn(self) -> None:
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const ctx = {
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: { querySelector: () => null, querySelectorAll: () => [], getElementById: () => null, addEventListener: () => {} },
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  Date, Math, JSON, URL,
  setTimeout: () => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (a) => a.fill(1) },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);

const linkedSourceHtml = ctx.generateLocalSynthesizedAnswer("Nano Banana 3", [{
  title: "Nano Banana 3",
  domain: "blog.google",
  url: "https://blog.google/technology/ai/nano-banana-3/",
  snippet: "Reported by blog.google (2026-12-07): \"Nano Banana 3\" (HN: 1,259 points, 575 comments).",
  metaCreatedAtMs: Date.parse("2026-12-07T12:00:00Z"),
  metaPoints: 1259,
  metaComments: 575,
  hnDiscussionUrl: "https://news.ycombinator.com/item?id=42000123",
  num: 1
}], "all", "medium");

const noLinkSourceHtml = ctx.generateLocalSynthesizedAnswer("Nano Banana 3", [{
  title: "Nano Banana 3",
  domain: "blog.google",
  url: "https://blog.google/technology/ai/nano-banana-3/",
  snippet: "",
  metaCreatedAtMs: Date.parse("2026-12-07T12:00:00Z"),
  metaPoints: 1259,
  metaComments: 575,
  hnDiscussionUrl: "",
  num: 1
}], "all", "medium");

console.log(JSON.stringify({ linkedSourceHtml, noLinkSourceHtml }));
"""
        out = self._run_node(probe)
        linked = out["linkedSourceHtml"]
        self.assertIn("Primary source on <strong>blog.google</strong>", linked)
        self.assertIn('href="https://news.ycombinator.com/item?id=42000123"', linked)
        self.assertIn(">HN: 1,259 points, 575 comments</a>).", linked)
        self.assertNotIn("1,259 upvotes", linked)
        self.assertNotIn("1259 upvotes", linked)

        no_link = out["noLinkSourceHtml"]
        self.assertIn("Primary source on <strong>blog.google</strong>", no_link)
        self.assertNotIn("1,259", no_link)
        self.assertNotIn("575", no_link)

    def test_story5_owner_key_caps_killswitch_and_sse_streaming(self) -> None:
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const ownerKey = "sk-or-v1-dummy-testkey-sse1234567890";
const ls = new Map([["ambu_key_openrouter", ownerKey]]);
const ss = new Map();
const streamChunks = [];
let sawIncludeUsage = false;
const ctx = {
  console: { log: () => {}, warn: () => {}, error: () => {}, info: () => {} },
  localStorage: {
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => ls.set(k, String(v)),
    removeItem: (k) => ls.delete(k)
  },
  sessionStorage: {
    getItem: (k) => (ss.has(k) ? ss.get(k) : null),
    setItem: (k, v) => ss.set(k, String(v)),
    removeItem: (k) => ss.delete(k)
  },
  document: { querySelector: () => null, querySelectorAll: () => [], getElementById: () => null, addEventListener: () => {} },
  navigator: {},
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  URL, Date, Math, JSON, TextDecoder, TextEncoder,
  AbortSignal: { timeout: () => undefined },
  setTimeout: () => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (arr) => arr.fill(0x22) },
  fetch: async (url, opts = {}) => {
    const bodyObj = JSON.parse(opts.body);
    sawIncludeUsage = Boolean(bodyObj.stream_options && bodyObj.stream_options.include_usage);
    const enc = new TextEncoder();
    const lines = [
      'data: {"model":"google/gemini-2.5-flash","choices":[{"delta":{"content":"Nano Banana 3 is Google "}}]}\n\n',
      'data: {"model":"google/gemini-2.5-flash","choices":[{"delta":{"content":"DeepMind image generation [1]."}}]}\n\n',
      'data: {"model":"google/gemini-2.5-flash","choices":[],"usage":{"prompt_tokens":90,"completion_tokens":35,"total_tokens":125,"cost":0.00018}}\n\n',
      'data: [DONE]\n\n'
    ].map(s => enc.encode(s));
    let idx = 0;
    return {
      ok: true,
      status: 200,
      body: {
        getReader: () => ({
          read: async () => {
            if (idx < lines.length) return { done: false, value: lines[idx++] };
            return { done: true, value: undefined };
          }
        })
      },
      _sawIncludeUsage: Boolean(bodyObj.stream_options && bodyObj.stream_options.include_usage)
    };
  },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("src/core/browser_spend_guard.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/local_ai_gateway.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);

(async () => {
  const guard = ctx.window.CortexBrowserSpendGuard;
  guard.resetForTests();

  // 1. Owner daily cap (150/day) in static mode
  const dayRes = [];
  for (let i = 0; i < 151; i++) {
    dayRes.push(guard.checkAndReserve({ ownerBrowserKey: true, model: "openai/gpt-4o-mini", estimatedUsd: 0.001, nowMs: 1733834000000 }));
  }

  // 2. Owner monthly cap ($10/mo) in static mode
  guard.resetForTests();
  const m1 = guard.checkAndReserve({ ownerBrowserKey: true, model: "openai/gpt-4o-mini", estimatedUsd: 6.0, nowMs: 1733834000000 });
  const m2 = guard.checkAndReserve({ ownerBrowserKey: true, model: "openai/gpt-4o-mini", estimatedUsd: 5.0, nowMs: 1733834000000 });

  // 3. Server config kill switch (CLOUD_CALLS_ENABLED=false) blocks ownerBrowserKey fail-closed
  guard.resetForTests();
  guard.setServerConfig({ cloud_calls_enabled: false });
  const killRes = guard.checkAndReserve({ ownerBrowserKey: true, model: "openai/gpt-4o-mini", estimatedUsd: 0.001, nowMs: 1733834000000 });

  // 4. SSE streaming path with usage.cost reported directly by OpenRouter
  guard.resetForTests();
  ctx.appState.settings.model = "google/gemini-2.5-flash";
  const syn = await ctx.synthesizeAIResponse(
    "Nano Banana 3",
    [{ title: "Nano Banana 3", domain: "blog.google", url: "https://blog.google/nano-banana-3", snippet: "Image model.", num: 1 }],
    "all",
    "medium",
    "medium",
    null,
    (chunk) => streamChunks.push(chunk)
  );
  const finalSpend = guard.getSummary();
  console.log(JSON.stringify({
    day150: dayRes[149],
    day151: dayRes[150],
    m1,
    m2,
    killRes,
    syn,
    streamChunks,
    sawIncludeUsage,
    finalSpend
  }));
})();
"""
        out = self._run_node(probe)
        self.assertTrue(out["sawIncludeUsage"])
        self.assertTrue(out["day150"]["allowed"])
        self.assertFalse(out["day151"]["allowed"])
        self.assertEqual(out["day151"]["code"], "BROWSER_DAILY_CAP_REACHED")
        self.assertTrue(out["m1"]["allowed"])
        self.assertFalse(out["m2"]["allowed"])
        self.assertEqual(out["m2"]["code"], "BROWSER_MONTHLY_BUDGET_EXCEEDED")
        self.assertFalse(out["killRes"]["allowed"])
        self.assertEqual(out["killRes"]["code"], "CLOUD_CALLS_DISABLED")

        # SSE streaming assertions
        self.assertGreaterEqual(len(out["streamChunks"]), 2)
        syn = out["syn"]
        self.assertEqual(syn["telemetry"]["promptTokens"], 90)
        self.assertEqual(syn["telemetry"]["completionTokens"], 35)
        self.assertEqual(syn["telemetry"]["totalTokens"], 125)
        self.assertEqual(syn["telemetry"]["costSource"], "openrouter")
        self.assertAlmostEqual(syn["costUSD"], 0.00018, places=6)
        self.assertIn("90 in / 35 out (125 tokens)", syn["answerHTML"])
        self.assertNotIn("(estimated)", syn["answerHTML"])
        self.assertAlmostEqual(out["finalSpend"]["monthlyUsd"], 0.00018, places=6)

    def test_story6_x_source_labels_and_twitter_rewriting(self) -> None:
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const els = {
  chips: { innerHTML: "" },
  drawer: { innerHTML: "" },
  drawerCount: { textContent: "" },
  threadContainer: { style: {}, innerHTML: "" },
  heroView: { style: {} }
};
const createdPopovers = [];
const ctx = {
  console: { log: () => {}, warn: () => {}, error: () => {}, info: () => {} },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: {
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: (id) => {
      if (id === "step1_chips") return els.chips;
      if (id === "step1_sources_grid") return els.drawer;
      if (id === "step1_drawer_count") return els.drawerCount;
      if (id === "activeThreadContainer") return els.threadContainer;
      if (id === "emptyHeroView") return els.heroView;
      if (id === "cortex_citation_popover") return createdPopovers[0] || null;
      return null;
    },
    createElement: () => {
      const node = {
        id: "",
        className: "",
        innerHTML: "",
        style: {},
        classList: { add: () => {}, remove: () => {}, toggle: () => {} },
        getBoundingClientRect: () => ({ top: 100, bottom: 240, left: 100, right: 420, width: 320, height: 140 }),
        addEventListener: () => {}
      };
      createdPopovers.push(node);
      return node;
    },
    body: { appendChild: () => {} },
    addEventListener: () => {}
  },
  innerWidth: 1200,
  innerHeight: 800,
  scrollX: 0,
  scrollY: 0,
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  URL, Date, Math, JSON,
  setTimeout: () => 0, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (a) => a.fill(1) },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);

const normTwitter = ctx.normalizeSourceUrl("https://twitter.com/OpenAI/status/12345?s=20");
const normMobile = ctx.normalizeSourceUrl("https://mobile.twitter.com/GoogleAI/status/67890");
const normTco = ctx.normalizeSourceUrl("https://t.co/abc123XYZ");
const lbls = {
  twitter: ctx.formatSourceDomainLabel("twitter.com", normTwitter),
  mobile: ctx.formatSourceDomainLabel("mobile.twitter.com", normMobile),
  x: ctx.formatSourceDomainLabel("x.com", "https://x.com/test/status/1"),
  tco: ctx.formatSourceDomainLabel("t.co", normTco)
};

const sampleSources = [
  { id: 1, num: 1, title: "Nano Banana 3 announcement on X", domain: "twitter.com", url: "https://twitter.com/OpenAI/status/12345", snippet: "Short post" },
  { id: 2, num: 2, title: "Mobile post", domain: "mobile.twitter.com", url: "https://mobile.twitter.com/GoogleAI/status/67890", snippet: "" },
  { id: 3, num: 3, title: "Direct X post", domain: "x.com", url: "https://x.com/someone/status/111", snippet: "" },
  { id: 4, num: 4, title: "Shortlink post", domain: "t.co", url: "https://t.co/abc123XYZ", snippet: "" }
];

ctx.renderSourcesGrid("step1", sampleSources);
const leadHtml = ctx.generateLocalSynthesizedAnswer("Nano Banana 3", [sampleSources[0]], "all", "medium");
const followups = ctx.generateRelatedQuestions("Nano Banana 3", "all", "", [{ title: "Update from twitter.com", domain: "twitter.com", url: "https://twitter.com/a/1", snippet: "" }], []);
ctx.appState.threads = [{ id: "th_x", title: "X Test", steps: [{ query: "q", sources: sampleSources, answer: "<p>ok</p>", related: [] }] }];
ctx.appState.activeThreadId = "th_x";
ctx.renderViewport();

const fakeAnchor = {
  closest: () => null,
  parentElement: null,
  getBoundingClientRect: () => ({ left: 100, bottom: 200, top: 180, width: 24, height: 16 })
};
ctx.showCitationPreview(1, fakeAnchor);

console.log(JSON.stringify({
  normTwitter,
  normMobile,
  normTco,
  lbls,
  chipsHtml: els.chips.innerHTML,
  drawerHtml: els.drawer.innerHTML,
  leadHtml,
  followups,
  threadHtml: els.threadContainer.innerHTML,
  popoverHtml: createdPopovers[0] ? createdPopovers[0].innerHTML : ""
}));
"""
        out = self._run_node(probe)
        self.assertEqual(out["normTwitter"], "https://x.com/OpenAI/status/12345?s=20")
        self.assertEqual(out["normMobile"], "https://x.com/GoogleAI/status/67890")
        self.assertEqual(out["normTco"], "https://t.co/abc123XYZ")
        self.assertEqual(out["lbls"], {"twitter": "X", "mobile": "X", "x": "X", "tco": "X"})

        for surface in (out["chipsHtml"], out["drawerHtml"], out["leadHtml"], out["threadHtml"], out["popoverHtml"], json.dumps(out["followups"])):
            self.assertNotIn("twitter.com", surface.lower())
        self.assertIn("https://x.com/OpenAI/status/12345", out["chipsHtml"])
        self.assertIn(">X<", out["chipsHtml"])
        self.assertIn("Primary source on <strong>X</strong>", out["leadHtml"])

    def test_story7_ollama_status_only_after_response_and_sidebar_host_layouts(self) -> None:
        probe = r"""
const fs = require("fs");
const vm = require("vm");
const ls = new Map([["cortex_local_ai_config", JSON.stringify({ enabled: true, endpoint: "http://localhost:11434", model: "gpt-oss:20b" })]]);
const els = {
  gatewayStatusBadge: { style: {}, innerHTML: "", title: "" },
  btnOpenPrivateStage2: { hidden: false, style: { display: "" } },
  btnOpenAutonomousBot: { hidden: false, style: { display: "" } },
  btnGenerateMorningDigest: { hidden: false, style: { display: "" } }
};
let hasMeta = false;
const ctx = {
  console: { log: () => {}, warn: () => {}, error: () => {}, info: () => {} },
  localStorage: {
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => ls.set(k, String(v)),
    removeItem: (k) => ls.delete(k)
  },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  document: {
    querySelector: (sel) => (sel === 'meta[name="cortex-backend"]' && hasMeta ? {} : null),
    querySelectorAll: () => [],
    getElementById: (id) => els[id] || null,
    addEventListener: () => {}
  },
  navigator: {},
  location: { origin: "https://ai.ambulkar.com", href: "https://ai.ambulkar.com/", search: "", hash: "" },
  URL, Date, Math, JSON, TextDecoder,
  AbortSignal: { timeout: () => undefined },
  setTimeout: () => 999, clearTimeout: () => {},
  setInterval: () => 0, clearInterval: () => {},
  addEventListener: () => {}, removeEventListener: () => {},
  crypto: { getRandomValues: (a) => a.fill(1) },
  fetch: async () => { throw new Error("ECONNREFUSED localhost:11434"); },
  window: null
};
ctx.window = ctx;
vm.createContext(ctx);
vm.runInContext(fs.readFileSync("src/core/browser_spend_guard.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/local_ai_gateway.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("src/core/autonomous_bot.js", "utf8"), ctx);
vm.runInContext(fs.readFileSync("app.js", "utf8"), ctx);

(async () => {
  // 1. Public static site (no backend, unreachable Ollama even with enabled=true in storage)
  ctx.syncSidebarFooterForHost();
  const publicFooter = {
    vaultHidden: els.btnOpenPrivateStage2.hidden,
    botHidden: els.btnOpenAutonomousBot.hidden,
    digestHidden: els.btnGenerateMorningDigest.hidden
  };
  const publicTimerStarted = ctx.window.CortexAutonomousBot.start();
  const publicTimerId = ctx.window.CortexAutonomousBot.timerId;

  const sources = [{ title: "Nano Banana 3", domain: "blog.google", url: "https://blog.google/nb3", snippet: "Image model.", num: 1 }];
  const offlineSyn = await ctx.synthesizeAIResponse("Nano Banana 3", sources, "all", "medium", "medium");
  ctx.updateGatewayStatusBadge();
  const badgeBeforeOllama = els.gatewayStatusBadge.innerHTML;

  // 2. Now simulate backend host + Ollama actually responding
  hasMeta = true;
  ctx.window.CortexPrivateAssistant = {
    backendAvailable: true,
    ollamaReachable: true,
    ollamaSelectedModel: "gpt-oss:20b",
    askLocalOllama: async () => ({ success: true, text: "Verified local response.", modelUsed: "gpt-oss:20b" })
  };
  ctx.syncSidebarFooterForHost();
  const backendFooter = {
    vaultHidden: els.btnOpenPrivateStage2.hidden,
    botHidden: els.btnOpenAutonomousBot.hidden,
    digestHidden: els.btnGenerateMorningDigest.hidden
  };
  const localRes = await ctx.window.CortexLocalAI.tryDeskAnswer("Summarize my notes", sources, null, { dataScope: "notes" });
  ctx.updateGatewayStatusBadge();
  const badgeAfterOllama = els.gatewayStatusBadge.innerHTML;
  ctx.window.CortexAutonomousBot.stop();

  console.log(JSON.stringify({
    publicFooter,
    publicTimerStarted,
    publicTimerId,
    offlineHtml: offlineSyn.answerHTML,
    offlineModel: offlineSyn.modelName,
    badgeBeforeOllama,
    backendFooter,
    localRes,
    badgeAfterOllama
  }));
})();
"""
        out = self._run_node(probe)
        # Story 7 assertions: never claims "Running on local Ollama" until Ollama actually responds
        self.assertNotIn("Running on local Ollama", out["badgeBeforeOllama"])
        self.assertNotIn("Running on local Ollama", out["offlineHtml"])
        self.assertIn("Live AI answers aren&#039;t on for this public demo yet. Showing a summary of the sources.", out["offlineHtml"])
        self.assertEqual(out["offlineModel"], "Source Summary (Extractive)")

        self.assertEqual(out["localRes"]["statusLine"], "Running on local Ollama")
        self.assertIn("Running on local Ollama", out["localRes"]["modelUsed"])
        self.assertIn("Running on local Ollama", out["badgeAfterOllama"])

        # Sidebar host layout assertions
        self.assertTrue(out["publicFooter"]["vaultHidden"])
        self.assertTrue(out["publicFooter"]["botHidden"])
        self.assertFalse(out["publicFooter"]["digestHidden"])
        self.assertFalse(out["publicTimerStarted"])
        self.assertIsNone(out["publicTimerId"])

        self.assertFalse(out["backendFooter"]["vaultHidden"])
        self.assertFalse(out["backendFooter"]["botHidden"])
        self.assertTrue(out["backendFooter"]["digestHidden"])

    def test_static_repo_contains_no_real_openrouter_keys(self) -> None:
        key_pat = re.compile(r"sk-or-v1-[A-Za-z0-9]{16,}")
        for rel in ("index.html", "app.js", "src/core/local_ai_gateway.js", "src/core/browser_spend_guard.js", "src/core/private_assistant_client.js", "RELEASE_NOTES.md"):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIsNone(key_pat.search(txt), f"Unexpected OpenRouter key literal in {rel}")


class TestPartBVisitorModelAllowlist(unittest.TestCase):
    """Plan-only guard: visitors on the public demo proxy may not use the auto router."""

    _PERMITTED = ("google/gemini-2.5-flash", "openai/gpt-4o-mini")
    _BANNED = "openrouter/auto"
    _REQUIRED_SENTENCE = "Visitors may use only fixed, named cheap models"
    _TEXT_SUFFIXES = {".md", ".py", ".js", ".html", ".toml", ".json", ".txt", ".yml", ".yaml"}
    _SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "data"}

    def test_part_b_plan_permits_only_fixed_named_cheap_models(self) -> None:
        build = (REPO_ROOT / "BUILD.md").read_text(encoding="utf-8")
        part_b = build.split("## 3. Part B", 1)[1].split("## 4. Part C", 1)[0]
        self.assertIn(self._REQUIRED_SENTENCE, part_b)
        allow = re.search(r"\*\*Model allowlist:\*\* (.+)", part_b)
        self.assertIsNotNone(allow, "Part B model allowlist bullet missing")
        bullet = allow.group(1)
        permitted = re.search(
            rf"{re.escape(self._REQUIRED_SENTENCE)} \(([^)]+)\)",
            bullet,
        )
        self.assertIsNotNone(permitted, bullet)
        model_ids = re.findall(r"`([^`]+)`", permitted.group(1))
        self.assertEqual(tuple(model_ids), self._PERMITTED)
        self.assertNotIn(self._BANNED, model_ids)
        self.assertIn(f"`{self._BANNED}` is not permitted", bullet)
        self.assertIsNone(
            re.search(r"[\[{(][^\]})]*openrouter/auto[^\]})]*[\]})]", part_b),
            "Part B still lists openrouter/auto inside an allowlist",
        )
        decision = build.split("### Approved Decisions", 1)[1]
        self.assertIn(self._REQUIRED_SENTENCE, decision)
        self.assertIn(f"`{self._BANNED}` is not permitted on the visitor allowlist", decision)
        for rel in ("RELEASE_NOTES.md", "index.html", "PROGRESS.md"):
            notes = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn(self._REQUIRED_SENTENCE, notes, rel)
            self.assertIn(self._BANNED, notes, rel)

    def test_no_visitor_demo_allowlist_permits_auto_router(self) -> None:
        rejection = re.compile(
            r"not permitted|not a permitted|is not on the visitor|removed `?openrouter/auto",
            re.IGNORECASE,
        )
        visitor_ctx = re.compile(
            r"DEMO_PROXY|/api/demo|Model allowlist|visitor allowlist|visitor model|demo proxy",
            re.IGNORECASE,
        )
        listed = re.compile(r"[`'\"]openrouter/auto[`'\"]|openrouter/auto\s*[,\]}]")
        offenders: list[str] = []
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in self._SKIP_DIRS for part in path.parts):
                continue
            if path.suffix.lower() not in self._TEXT_SUFFIXES and not path.name.endswith(".example"):
                continue
            rel = path.relative_to(REPO_ROOT).as_posix()
            if rel == "tests/test_part_a_honesty.py":
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except (UnicodeDecodeError, OSError):
                continue
            for idx, line in enumerate(lines, start=1):
                if self._BANNED not in line or not listed.search(line):
                    continue
                window = "\n".join(lines[max(0, idx - 6): idx + 5])
                if not visitor_ctx.search(window):
                    continue
                if rejection.search(line):
                    continue
                offenders.append(f"{rel}:{idx}: {line.strip()}")
        self.assertEqual(
            offenders,
            [],
            "openrouter/auto is still permitted for visitors:\n" + "\n".join(offenders),
        )


if __name__ == "__main__":
    unittest.main()
