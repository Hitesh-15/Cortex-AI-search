"""Checkpoint 2 spend and key-safety unit tests ($0.00 offline, mocked only)."""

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


class TestCheckpoint2SpendGuards(unittest.TestCase):
    def test_step1_push_sync_contains_no_key_fields_and_relay_disabled(self) -> None:
        app_src = (REPO_ROOT / "app.js").read_text(encoding="utf-8")

        # 1. Public ntfy.sh relay must never be fetched anywhere in app.js
        self.assertNotIn("https://ntfy.sh/", app_src)

        # 2. Plaintext vault/session storage keys must never be written
        self.assertIsNone(re.search(r"localStorage\.setItem\([^)]*cortex_remember_vault_key", app_src))
        self.assertIsNone(re.search(r"sessionStorage\.setItem\([^)]*cortex_session_unlocked_key", app_src))
        self.assertIsNone(re.search(r"localStorage\.setItem\([^)]*cortex_auth_remembered_key", app_src))
        self.assertIsNone(re.search(r"setItem\s*\(\s*this\.(REMEMBER_KEY|SESSION_KEY)", app_src))
        self.assertIsNone(re.search(r"setItem\s*\(\s*CortexAuthVault\.(REMEMBER_KEY|SESSION_KEY)", app_src))

        # 3. Extract pushSync & clearAllHistory blocks inside CortexLiveSyncEngine and prove no key fields appear
        sync_engine_match = re.search(
            r"var CortexLiveSyncEngine = \{.*?window\.CortexLiveSyncEngine = CortexLiveSyncEngine;",
            app_src,
            re.DOTALL,
        )
        self.assertIsNotNone(sync_engine_match)
        sync_engine_src = sync_engine_match.group(0)

        push_match = re.search(r"async pushSync\(.*?\n    \},\n\n    async pullSync", sync_engine_src, re.DOTALL)
        self.assertIsNotNone(push_match)
        push_block = push_match.group(0)
        for forbidden in ("activeKey", "apiKeys", "REMEMBER_KEY", "SESSION_KEY", "ambu_key_openrouter"):
            self.assertNotIn(forbidden, push_block)

        clear_match = re.search(r"clearAllHistory\(\) \{.*?\n    \},\n\n    schedulePush", sync_engine_src, re.DOTALL)
        self.assertIsNotNone(clear_match)
        clear_block = clear_match.group(0)
        for forbidden in ("activeKey", "apiKeys", "REMEMBER_KEY", "SESSION_KEY", "ambu_key_openrouter"):
            self.assertNotIn(forbidden, clear_block)

        # 4. Execute buildSyncPayload & purgePlaintextStorage in Node.js if available
        node_exe = _find_node_exe()
        if node_exe:
            js_probe = r"""
const fs = require("fs");
const vm = require("vm");
const src = fs.readFileSync("app.js", "utf8");
const vaultStart = src.indexOf("var CortexAuthVault = {");
const vaultEnd = src.indexOf("var CortexLiveSyncEngine = {");
const syncStart = vaultEnd;
const syncEnd = src.indexOf("window.CortexLiveSyncEngine = CortexLiveSyncEngine;");
const mkStore = (seed) => {
  const map = new Map(Object.entries(seed || {}));
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    _dump: () => Object.fromEntries(map.entries())
  };
};
const ls = mkStore({
  cortex_remember_vault_key: "sk-or-dummy-placeholder-remember",
  cortex_auth_remembered_key: "sk-or-dummy-placeholder-auth",
  cortex_legacy_relay_enabled: "true"
});
const ss = mkStore({
  cortex_session_unlocked_key: "sk-or-dummy-placeholder-session"
});
const ctx = {
  localStorage: ls,
  sessionStorage: ss,
  appState: { threads: [], auth: {}, settings: { provider: "openrouter", model: "openrouter/auto", costRouting: "min_cost", apiKeys: { openrouter: "sk-or-dummy-placeholder-runtime" } } },
  window: { location: { hash: "" } },
  document: { getElementById: () => null, addEventListener: () => {} },
  crypto: { getRandomValues: (arr) => arr.fill(0xab) },
  setTimeout: () => 0,
  clearTimeout: () => {},
  updateGatewayStatusBadge: () => {},
  updateHeaderModelLabel: () => {},
  renderThreadHistory: () => {},
  renderViewport: () => {}
};
vm.runInNewContext(src.slice(vaultStart, vaultEnd) + "\n" + src.slice(syncStart, syncEnd), ctx);
ctx.CortexAuthVault.init();
ctx.CortexLiveSyncEngine.init();
const payload = ctx.CortexLiveSyncEngine.buildSyncPayload(
  ctx.CortexLiveSyncEngine.getRoomId(),
  [{ id: "t1", steps: [{ q: "hi" }] }],
  0,
  [],
  false
);
console.log(JSON.stringify({
  ls: ls._dump(),
  ss: ss._dump(),
  payloadKeys: Object.keys(payload),
  settingsKeys: Object.keys(payload.settings || {}),
  relayDisabled: ctx.CortexLiveSyncEngine.RELAY_DISABLED,
  roomId: payload.roomId
}));
"""
            res = subprocess.run(
                [node_exe, "-e", js_probe],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, f"Node probe failed: {res.stderr}")
            out = json.loads(res.stdout.strip())
            self.assertNotIn("cortex_remember_vault_key", out["ls"])
            self.assertNotIn("cortex_auth_remembered_key", out["ls"])
            self.assertNotIn("cortex_legacy_relay_enabled", out["ls"])
            self.assertNotIn("cortex_session_unlocked_key", out["ss"])
            self.assertNotIn("activeKey", out["payloadKeys"])
            self.assertNotIn("vault", out["payloadKeys"])
            self.assertNotIn("isAuthenticated", out["payloadKeys"])
            self.assertNotIn("apiKeys", out["settingsKeys"])
            self.assertTrue(out["relayDisabled"])
            self.assertFalse(out["roomId"].startswith("CTX-"))

    def test_step2_route_prefers_capped_server_over_browser_key_by_default(self) -> None:
        node_exe = _find_node_exe()
        self.assertIsNotNone(node_exe, "Node.js is required for browser routing tests")
        js_probe = r"""
const fs = require("fs");
const vm = require("vm");
const ls = new Map();
let serverCalls = 0;
const ctx = {
  localStorage: {
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => ls.set(k, String(v)),
    removeItem: (k) => ls.delete(k)
  },
  window: {},
  document: { querySelector: () => null },
  fetch: async () => { throw new Error("unexpected network call"); }
};
ctx.window = ctx;
vm.runInNewContext(fs.readFileSync("src/core/local_ai_gateway.js", "utf8"), ctx);
ctx.window.CortexPrivateAssistant = {
  backendAvailable: true,
  openRouterConfiguredInEnv: true,
  askLocalOllama: async () => ({ success: false }),
  askPublicOpenRouter: async () => {
    serverCalls += 1;
    return { success: true, text: "Grounded server answer with citations [1].", modelUsed: "openrouter/auto", citations: [] };
  }
};
(async () => {
  const engine = ctx.window.CortexLocalAI;
  // Even when browser key exists, default route uses capped server /api/public/chat
  const defaultRes = await engine.tryDeskAnswer("What is CPI?", [{ title: "BLS", url: "https://bls.gov", snippet: "CPI 2.5%" }], null, {
    dataScope: "public",
    hasBrowserCloudKey: true
  });
  // Explicit opt-in allows browser direct handoff
  const optInRes = await engine.tryDeskAnswer("What is CPI?", [{ title: "BLS", url: "https://bls.gov", snippet: "CPI 2.5%" }], null, {
    dataScope: "public",
    hasBrowserCloudKey: true,
    allowDirectBrowserCloud: true
  });
  console.log(JSON.stringify({ serverCalls, defaultRes, optInRes }));
})();
"""
        res = subprocess.run([node_exe, "-e", js_probe], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout.strip())
        self.assertEqual(out["serverCalls"], 1)
        self.assertTrue(out["defaultRes"]["active"])
        self.assertFalse(out["defaultRes"]["allowCloud"])
        self.assertFalse(out["optInRes"]["active"])
        self.assertTrue(out["optInRes"]["allowCloud"])

    def test_step2_browser_spend_guard_enforces_daily_and_monthly_caps(self) -> None:
        node_exe = _find_node_exe()
        self.assertIsNotNone(node_exe, "Node.js is required for browser spend guard tests")
        js_probe = r"""
const fs = require("fs");
const vm = require("vm");
const ls = new Map();
const ctx = {
  localStorage: {
    getItem: (k) => (ls.has(k) ? ls.get(k) : null),
    setItem: (k, v) => ls.set(k, String(v)),
    removeItem: (k) => ls.delete(k)
  },
  window: {}
};
ctx.window = ctx;
vm.runInNewContext(fs.readFileSync("src/core/browser_spend_guard.js", "utf8"), ctx);
const guard = ctx.window.CortexBrowserSpendGuard;
guard.resetForTests();

const dayOk = [];
for (let i = 0; i < 151; i++) {
  dayOk.push(guard.checkAndReserve({ provider: "openrouter", model: "openai/gpt-4o-mini", estimatedUsd: 0.001, nowMs: 1733616000000 }));
}
guard.resetForTests();
const m1 = guard.checkAndReserve({ provider: "openai", model: "openai/gpt-4o", estimatedUsd: 6.0, nowMs: 1733616000000 });
const m2 = guard.checkAndReserve({ provider: "claude", model: "anthropic/claude-sonnet", estimatedUsd: 5.0, nowMs: 1733616000000 });
console.log(JSON.stringify({
  call150: dayOk[149],
  call151: dayOk[150],
  m1,
  m2
}));
"""
        res = subprocess.run([node_exe, "-e", js_probe], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout.strip())
        self.assertTrue(out["call150"]["allowed"])
        self.assertFalse(out["call151"]["allowed"])
        self.assertEqual(out["call151"]["code"], "BROWSER_DAILY_CAP_REACHED")
        self.assertTrue(out["m1"]["allowed"])
        self.assertFalse(out["m2"]["allowed"])
        self.assertEqual(out["m2"]["code"], "BROWSER_MONTHLY_BUDGET_EXCEEDED")

        # Also prove all 3 providers in app.js + openRouterComplete check CortexBrowserSpendGuard before fetch
        app_src = (REPO_ROOT / "app.js").read_text(encoding="utf-8")
        for fn_name in ("callOpenRouterProvider", "callOpenAIProvider", "callClaudeProvider"):
            m = re.search(rf"async function {fn_name}\(.*?\n\s*try\b|\basync function {fn_name}\(.*?fetch\(", app_src, re.DOTALL)
            self.assertIsNotNone(m, fn_name)
            self.assertIn("enforceBrowserCloudSpendCap", m.group(0), f"{fn_name} must enforce browser spend cap before fetch")
        gw_src = (REPO_ROOT / "src/core/local_ai_gateway.js").read_text(encoding="utf-8")
        or_match = re.search(r"async openRouterComplete\(.*?https://openrouter\.ai", gw_src, re.DOTALL)
        self.assertIsNotNone(or_match)
        self.assertIn("CortexBrowserSpendGuard", or_match.group(0))


if __name__ == "__main__":
    unittest.main()
