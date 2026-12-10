"""Checkpoint 2 spend and key-safety unit tests ($0.00 offline, mocked only)."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

from cortex_server import start_server
from private_assistant.config import AppConfig
from private_assistant.cost_controls import (
    DEFAULT_OPENROUTER_MODEL_ALLOWLIST,
    WORST_CASE_COMPLETION_PER_M,
    WORST_CASE_PROMPT_PER_M,
    check_openrouter_hard_limits,
    estimate_openrouter_call_cost_usd,
    get_local_openrouter_spend_summary,
    invalidate_openrouter_usage_cache,
    reserve_openrouter_spend,
    validate_openrouter_model_allowlist,
)
from private_assistant.db import ensure_user, get_connection, init_db
from private_assistant.gmail_service import GMAIL_READONLY_SCOPE, GmailScheduler, TokenCrypto, save_encrypted_gmail_token
from private_assistant.guardrails import GuardrailBlockedError, OutboundGuard
from private_assistant.ollama_client import OllamaClient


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
  cloudCallsEnabled: true,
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
        self.assertEqual(out["serverCalls"], 2)
        self.assertTrue(out["defaultRes"]["active"])
        self.assertFalse(out["defaultRes"]["allowCloud"])
        self.assertTrue(out["optInRes"]["active"])
        self.assertFalse(out["optInRes"]["allowCloud"])
        self.assertNotEqual(out["optInRes"].get("routeMode"), "browser_direct")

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
guard.setServerConfig({ cloud_calls_enabled: true });

const dayOk = [];
for (let i = 0; i < 151; i++) {
  dayOk.push(guard.checkAndReserve({ provider: "openrouter", model: "openai/gpt-4o-mini", estimatedUsd: 0.001, nowMs: 1733616000000 }));
}
guard.resetForTests();
guard.setServerConfig({ cloud_calls_enabled: true });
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

    def test_step3_unlisted_model_rejected_and_allowlisted_priced_accurately(self) -> None:
        cfg = AppConfig.from_env(Path(tempfile.gettempdir()) / "nonexistent_spend_guards.env")
        self.assertEqual(cfg.openrouter_allowed_models, DEFAULT_OPENROUTER_MODEL_ALLOWLIST)
        self.assertLessEqual(len(cfg.openrouter_allowed_models), 3)

        bad = validate_openrouter_model_allowlist("anthropic/claude-opus-4", cfg.openrouter_allowed_models)
        self.assertFalse(bad["allowed"])
        self.assertEqual(bad["code"], "OPENROUTER_MODEL_NOT_ALLOWED")

        good = validate_openrouter_model_allowlist("google/gemini-2.5-flash", cfg.openrouter_allowed_models)
        self.assertTrue(good["allowed"])

        # Cheap model uses its real pricing instead of fixed $1.50/$6.00
        flash_cost = estimate_openrouter_call_cost_usd(1_000_000, 1_000_000, model="google/gemini-2.5-flash")
        self.assertAlmostEqual(flash_cost, 2.80, places=4)

        # Unpriced / auto model uses worst-case pricing ($15/$75 per M) instead of fixed $1.50/$6.00
        worst_cost = estimate_openrouter_call_cost_usd(1_000_000, 1_000_000, model="openrouter/auto")
        self.assertAlmostEqual(worst_cost, WORST_CASE_PROMPT_PER_M + WORST_CASE_COMPLETION_PER_M, places=4)

        # /api/public/chat HTTP endpoint rejects unlisted models before making any upstream call
        with tempfile.TemporaryDirectory() as tmp:
            srv_cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp) / "allowlist.db",
                install_settings_path=Path(tmp) / "install.json",
                openrouter_api_key="sk-or-dummy-testkey-placeholder99",
                cloud_calls_enabled=True,
            )
            srv, ctx, _ = start_server(host="127.0.0.1", port=0, config=srv_cfg)
            base_url = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                resp = requests.post(
                    f"{base_url}/api/public/chat",
                    json={"prompt": "Summarize CPI release", "data_scope": "public", "model": "anthropic/claude-opus-4"},
                    timeout=5,
                )
                self.assertEqual(resp.status_code, 400)
                self.assertEqual(resp.json()["code"], "OPENROUTER_MODEL_NOT_ALLOWED")
            finally:
                srv.shutdown()
                srv.server_close()
                ctx.close()

    def test_step3_failed_openrouter_usage_check_blocks_fail_closed(self) -> None:
        invalidate_openrouter_usage_cache()
        with tempfile.TemporaryDirectory() as tmp:
            conn = get_connection(Path(tmp) / "usage_fail.db")
            try:
                init_db(conn)

                class _FailResp:
                    status_code = 502

                    def json(self):
                        return {}

                res_http_err = check_openrouter_hard_limits(
                    conn,
                    "dummy_key",
                    budget_usd=10.0,
                    http_get=lambda *a, **k: _FailResp(),
                    cloud_calls_enabled=True,
                )
                self.assertFalse(res_http_err["allowed"])
                self.assertEqual(res_http_err["status"], 503)

                def _raise(*_args, **_kwargs):
                    raise requests.Timeout("timed out")

                res_exc = check_openrouter_hard_limits(
                    conn,
                    "dummy_key",
                    budget_usd=10.0,
                    http_get=_raise,
                    cloud_calls_enabled=True,
                )
                self.assertFalse(res_exc["allowed"])
                self.assertEqual(res_exc["status"], 503)
                self.assertEqual(res_exc["code"], "OPENROUTER_UNREACHABLE")
            finally:
                conn.close()

    def test_step3_concurrent_spend_reservations_cannot_overshoot_cap(self) -> None:
        invalidate_openrouter_usage_cache()
        with tempfile.TemporaryDirectory() as tmp:
            conn = get_connection(Path(tmp) / "concurrent.db")
            try:
                init_db(conn)

                class _OkUsage:
                    status_code = 200

                    def json(self):
                        return {"data": {"usage_monthly": 0.0, "limit": 10.0}}

                # Budget $1.00, each reservation $0.40 -> at most 2 of 8 concurrent threads may succeed
                results: list[dict] = []
                res_lock = threading.Lock()
                barrier = threading.Barrier(8)

                def _worker(idx: int) -> None:
                    barrier.wait(timeout=5)
                    r = reserve_openrouter_spend(
                        conn,
                        f"u{idx}",
                        "dummy_key",
                        "openrouter/auto",
                        0.40,
                        budget_usd=1.00,
                        max_per_min=50,
                        max_per_day=50,
                        http_get=lambda *a, **k: _OkUsage(),
                        cloud_calls_enabled=True,
                    )
                    with res_lock:
                        results.append(r)

                threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(timeout=10)

                allowed_count = sum(1 for r in results if r.get("allowed"))
                blocked_count = sum(1 for r in results if not r.get("allowed"))
                self.assertEqual(allowed_count, 2)
                self.assertEqual(blocked_count, 6)
                summary = get_local_openrouter_spend_summary(conn)
                self.assertLessEqual(summary["local_mtd_usd"], 1.00)
                self.assertAlmostEqual(summary["local_mtd_usd"], 0.80, places=4)
            finally:
                conn.close()

    def test_step4_global_kill_switch_blocks_all_server_cloud_paths_preserves_free_feeds(self) -> None:
        cfg = AppConfig.from_env(Path(tempfile.gettempdir()) / "nonexistent_step4.env")
        with patch.dict(os.environ, {"CLOUD_CALLS_ENABLED": "false"}):
            cfg_env = AppConfig.from_env(Path(tempfile.gettempdir()) / "nonexistent_step4_2.env")
            self.assertFalse(cfg_env.cloud_calls_enabled)

            # 1. All cloud LLM provider hosts blocked by OutboundGuard
            for llm_url in (
                "https://openrouter.ai/api/v1/chat/completions",
                "https://api.openai.com/v1/chat/completions",
                "https://api.anthropic.com/v1/messages",
                "https://generativelanguage.googleapis.com/v1beta/models",
            ):
                with self.assertRaises(GuardrailBlockedError) as ctx:
                    OutboundGuard.validate_url(llm_url, purpose="cloud_test", data_scope="public", method="POST")
                self.assertEqual(ctx.exception.code, "CLOUD_CALLS_DISABLED")

            # 2. Free data feeds & Gmail are NOT affected
            for free_url, scope in (
                ("https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json", "public"),
                ("https://api.stlouisfed.org/fred/series/observations?series_id=DGS10", "public"),
                ("https://stooq.com/q/d/l/?s=aapl.us&i=d", "public"),
                ("https://gmail.googleapis.com/gmail/v1/users/me/messages", "personal"),
            ):
                self.assertEqual(OutboundGuard.validate_url(free_url, purpose="free_feed", data_scope=scope, method="GET"), free_url)

        # 3. check_openrouter_hard_limits + /api/config + /api/public/chat enforce CLOUD_CALLS_ENABLED=false
        invalidate_openrouter_usage_cache()
        with tempfile.TemporaryDirectory() as tmp:
            srv_cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp) / "killswitch.db",
                install_settings_path=Path(tmp) / "install.json",
                openrouter_api_key="sk-or-dummy-testkey-placeholder99",
                cloud_calls_enabled=False,
            )
            srv, ctx, _ = start_server(host="127.0.0.1", port=0, config=srv_cfg)
            base_url = f"http://127.0.0.1:{srv.server_address[1]}"
            try:
                cfg_resp = requests.get(f"{base_url}/api/config", timeout=5)
                self.assertEqual(cfg_resp.status_code, 200)
                self.assertFalse(cfg_resp.json()["cloud_calls_enabled"])

                limit_res = check_openrouter_hard_limits(ctx.conn, "dummy_key", cloud_calls_enabled=False)
                self.assertFalse(limit_res["allowed"])
                self.assertEqual(limit_res["code"], "CLOUD_CALLS_DISABLED")

                chat_resp = requests.post(
                    f"{base_url}/api/public/chat",
                    json={"prompt": "Test public prompt", "data_scope": "public"},
                    timeout=5,
                )
                self.assertEqual(chat_resp.status_code, 403)
                self.assertEqual(chat_resp.json()["code"], "CLOUD_CALLS_DISABLED")
            finally:
                srv.shutdown()
                srv.server_close()
                ctx.close()

    def test_step4_global_kill_switch_blocks_browser_gateway_and_providers(self) -> None:
        node_exe = _find_node_exe()
        self.assertIsNotNone(node_exe, "Node.js is required for browser kill-switch test")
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
  window: {},
  document: { querySelector: () => null },
  fetch: async () => { throw new Error("network call should never run when CLOUD_CALLS_ENABLED=false"); }
};
ctx.window = ctx;
vm.runInNewContext(fs.readFileSync("src/core/browser_spend_guard.js", "utf8"), ctx);
vm.runInNewContext(fs.readFileSync("src/core/local_ai_gateway.js", "utf8"), ctx);

(async () => {
  const guard = ctx.window.CortexBrowserSpendGuard;
  guard.resetForTests();
  guard.setServerConfig({ cloud_calls_enabled: false });

  const orGuard = guard.checkAndReserve({ provider: "openrouter", model: "openrouter/auto" });
  const oaiGuard = guard.checkAndReserve({ provider: "openai", model: "openai/gpt-4o-mini" });
  const claudeGuard = guard.checkAndReserve({ provider: "claude", model: "anthropic/claude-sonnet" });

  const gw = ctx.window.CortexLocalAI;
  const gwComplete = await gw.openRouterComplete("sys", "user", "public");
  const deskRes = await gw.tryDeskAnswer("What is GDP?", [{ title: "BEA", url: "https://bea.gov", snippet: "GDP grew 2%" }], null, {
    dataScope: "public",
    hasBrowserCloudKey: true,
    allowDirectBrowserCloud: true
  });
  console.log(JSON.stringify({ orGuard, oaiGuard, claudeGuard, gwComplete, deskRes, cloudAllowed: gw.isCloudAllowed("public") }));
})();
"""
        res = subprocess.run([node_exe, "-e", js_probe], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout.strip())
        self.assertFalse(out["orGuard"]["allowed"])
        self.assertEqual(out["orGuard"]["code"], "CLOUD_CALLS_DISABLED")
        self.assertFalse(out["oaiGuard"]["allowed"])
        self.assertFalse(out["claudeGuard"]["allowed"])
        self.assertFalse(out["gwComplete"]["success"])
        self.assertTrue(out["gwComplete"]["cloudBlocked"])
        self.assertFalse(out["deskRes"]["allowCloud"])
        self.assertFalse(out["cloudAllowed"])

    def test_step5_gmail_scheduler_exponential_backoff_and_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = AppConfig(
                host="127.0.0.1",
                port=0,
                db_path=Path(tmp) / "gmail_backoff.db",
                install_settings_path=Path(tmp) / "install.json",
            )
            conn = get_connection(cfg.db_path)
            try:
                init_db(conn)
                ensure_user(conn, "u_gmail", "user@example.com")
                crypto = TokenCrypto(fallback_key_file=Path(tmp) / ".fernet.key")
                save_encrypted_gmail_token(
                    conn,
                    crypto,
                    "u_gmail",
                    {"access_token": "tok", "scope": GMAIL_READONLY_SCOPE},
                    email_address="user@example.com",
                )
                scheduler = GmailScheduler(
                    conn,
                    crypto,
                    cfg,
                    OllamaClient(base_url="http://127.0.0.1:59999"),
                    base_backoff_seconds=60.0,
                    max_backoff_seconds=1800.0,
                )

                calls = 0
                should_succeed = False

                def _mock_sync(*_args, **_kwargs):
                    nonlocal calls
                    calls += 1
                    if should_succeed:
                        return {"ok": True, "synced": 1}
                    return {"ok": False, "code": "GMAIL_TEMP_FAIL"}

                with patch("private_assistant.gmail_service.sync_user_gmail", side_effect=_mock_sync):
                    # Consecutive failures scale: 60s -> 120s -> 240s -> ... -> capped at 1800s (30 min)
                    r1 = scheduler.run_once_for_due_users(now_ts=1000.0)
                    self.assertEqual(r1[0]["backoff_seconds"], 60.0)
                    self.assertEqual(scheduler.run_once_for_due_users(now_ts=1030.0), [])  # skipped during backoff
                    r2 = scheduler.run_once_for_due_users(now_ts=1060.0)
                    self.assertEqual(r2[0]["backoff_seconds"], 120.0)
                    self.assertEqual(scheduler.run_once_for_due_users(now_ts=1179.0), [])
                    r3 = scheduler.run_once_for_due_users(now_ts=1180.0)
                    self.assertEqual(r3[0]["backoff_seconds"], 240.0)
                    r4 = scheduler.run_once_for_due_users(now_ts=1420.0)
                    self.assertEqual(r4[0]["backoff_seconds"], 480.0)
                    r5 = scheduler.run_once_for_due_users(now_ts=1900.0)
                    self.assertEqual(r5[0]["backoff_seconds"], 960.0)
                    r6 = scheduler.run_once_for_due_users(now_ts=2860.0)
                    self.assertEqual(r6[0]["backoff_seconds"], 1800.0)
                    r7 = scheduler.run_once_for_due_users(now_ts=4660.0)
                    self.assertEqual(r7[0]["backoff_seconds"], 1800.0)
                    self.assertEqual(calls, 7)

                    # Recovery clears failure count & backoff state
                    should_succeed = True
                    ok_res = scheduler.run_once_for_due_users(now_ts=6460.0)
                    self.assertTrue(ok_res[0]["ok"])
                    self.assertEqual(scheduler._failure_counts, {})
                    self.assertEqual(scheduler._next_retry_ts, {})
            finally:
                conn.close()

    def test_step5_tests_never_load_real_dotenv(self) -> None:
        for rel in ("tests/test_dogfood_e2e.py", "tests/test_req1_local_only.py"):
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("AppConfig.from_env()", src, f"{rel} must pass explicit nonexistent env_path")


if __name__ == "__main__":
    unittest.main()
