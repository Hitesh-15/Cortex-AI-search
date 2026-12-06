"""Unit tests for standalone Aegis policy, scope firewall, audit log, and FinOps savings (Phase C, $0.00)."""

from __future__ import annotations

import ast
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from aegis import (
    AegisGateway,
    AgentPolicy,
    PolicyRegistry,
    PolicyValidationError,
    classify_payload,
    generate_savings_report,
    parse_simple_yaml,
    query_audit_events,
)
from private_assistant.config import AppConfig


AEGIS_DIR = Path(__file__).resolve().parent.parent / "aegis"


class AegisGatewayTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "aegis_test.db"
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.registry = PolicyRegistry.load_from_directory(AEGIS_DIR / "policies")

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def _enable_agent(self, agent_id: str) -> None:
        self.registry.set_kill_switch(agent_id, False)

    def test_aegis_has_zero_cortex_imports(self) -> None:
        py_files = sorted(AEGIS_DIR.glob("*.py"))
        self.assertGreaterEqual(len(py_files), 7)
        for path in py_files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        self.assertNotIn(top, ("private_assistant", "cortex_server", "mcp"), f"{path.name} imported {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = (node.module or "").split(".", 1)[0]
                    self.assertNotIn(mod, ("private_assistant", "cortex_server", "mcp"), f"{path.name} imported {node.module}")

    def test_aegis_disabled_by_default_and_blocks_calls(self) -> None:
        self.assertFalse(AppConfig().aegis_enabled)
        env_path = Path(self.tmp.name) / ".env.blank"
        env_path.write_text("# blank\n", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True):
            loaded = AppConfig.from_env(env_path=env_path)
            self.assertFalse(loaded.aegis_enabled)
            gw = AegisGateway(self.conn, self.registry)
            self.assertFalse(gw.enabled)

        self._enable_agent("scout-agent")
        res = gw.authorize_call(
            agent_id="scout-agent",
            tool_name="get_verified_snapshot",
            payload_text="MU public earnings calendar",
            declared_scope="public",
        )
        self.assertFalse(res["allowed"])
        self.assertEqual(res["decision"], "DENY")
        self.assertEqual(res["reason_code"], "AEGIS_DISABLED")
        rows = query_audit_events(self.conn, agent_id="scout-agent")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["decision"], "DENY")

    def test_yaml_policy_loader_and_starter_profiles(self) -> None:
        agents = {p.id: p for p in self.registry.list_agents()}
        self.assertEqual(sorted(agents.keys()), ["analyst-agent", "red-team-agent", "scout-agent", "vault-local-agent"])
        for pol in agents.values():
            self.assertTrue(pol.kill_switch, f"Starter profile {pol.id} must fail-closed with kill_switch=True")
            self.assertTrue(pol.owner)
            self.assertGreaterEqual(len(pol.allowed_tools), 1)

        with self.assertRaises(PolicyValidationError):
            parse_simple_yaml("id:\n\tbad_tab: true\n")
        with self.assertRaises(PolicyValidationError):
            AgentPolicy.from_dict({
                "id": "Bad ID!",
                "owner": "ops",
                "allowed_tools": ["get_health"],
                "allowed_data_scope": "public",
                "model_tier": "local",
                "monthly_budget_usd": 0.0,
                "rate_limit": {"max_requests": 5, "window_seconds": 60},
            })

    def test_unenrolled_agent_and_kill_switch_blocked(self) -> None:
        gw = AegisGateway(self.conn, self.registry, enabled=True)

        unenrolled = gw.authorize_call(
            agent_id="rogue-agent",
            tool_name="get_health",
            declared_scope="public",
        )
        self.assertFalse(unenrolled["allowed"])
        self.assertEqual(unenrolled["reason_code"], "AGENT_NOT_ENROLLED")

        # Starter profile ships with kill_switch: true -> blocked until explicitly enabled
        halted = gw.authorize_call(
            agent_id="scout-agent",
            tool_name="get_health",
            declared_scope="public",
        )
        self.assertFalse(halted["allowed"])
        self.assertEqual(halted["reason_code"], "AGENT_KILL_SWITCH_ACTIVE")

        self._enable_agent("scout-agent")
        ok = gw.authorize_call(
            agent_id="scout-agent",
            tool_name="get_health",
            declared_scope="public",
        )
        self.assertTrue(ok["allowed"])
        self.assertEqual(ok["routed_tier"], "local")

        # Flipping kill switch back on halts calls immediately
        self.registry.set_kill_switch("scout-agent", True)
        rehalted = gw.authorize_call(
            agent_id="scout-agent",
            tool_name="get_health",
            declared_scope="public",
        )
        self.assertFalse(rehalted["allowed"])
        self.assertEqual(rehalted["reason_code"], "AGENT_KILL_SWITCH_ACTIVE")

    def test_tool_allowlist_and_retry_cap(self) -> None:
        self._enable_agent("scout-agent")
        gw = AegisGateway(self.conn, self.registry, enabled=True)

        bad_tool = gw.authorize_call(
            agent_id="scout-agent",
            tool_name="query_local_vault",
            declared_scope="public",
        )
        self.assertFalse(bad_tool["allowed"])
        self.assertEqual(bad_tool["reason_code"], "TOOL_NOT_ALLOWED")

        bad_retry = gw.authorize_call(
            agent_id="scout-agent",
            tool_name="get_verified_snapshot",
            declared_scope="public",
            retry_attempt=3,  # scout max_retries=2
        )
        self.assertFalse(bad_retry["allowed"])
        self.assertEqual(bad_retry["reason_code"], "RETRY_CAP_EXCEEDED")

    def test_private_payload_to_cloud_blocked_and_logged(self) -> None:
        self._enable_agent("analyst-agent")
        gw = AegisGateway(self.conn, self.registry, enabled=True, cloud_enabled=True)

        # 1. Explicit private scope trying to reach cheap_cloud -> BLOCKED & logged
        explicit_block = gw.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Portfolio tax-lot holdings for account",
            declared_scope="holdings",
            requested_tier="cheap_cloud",
            prompt_tokens=2000,
            completion_tokens=600,
        )
        self.assertFalse(explicit_block["allowed"])
        self.assertEqual(explicit_block["decision"], "DENY")
        self.assertEqual(explicit_block["data_scope"], "private")
        self.assertEqual(explicit_block["reason_code"], "PRIVATE_DATA_CLOUD_BLOCKED")
        self.assertEqual(explicit_block["actual_cost_usd"], 0.0)

        # 2. DLP firewall catches SSN + Bearer secret disguised as declared_scope="public"
        dlp_block = gw.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Summarize customer 123-45-6789 with Authorization Bearer supersecret12345",
            declared_scope="public",
            metadata={"vault_path": "C:/Users/private/notes.md", "api_key": "sk-secretkey99999999"},
            requested_tier="cheap_cloud",
            prompt_tokens=1500,
            completion_tokens=500,
        )
        self.assertFalse(dlp_block["allowed"])
        self.assertTrue(dlp_block["dlp_upgraded"])
        self.assertEqual(dlp_block["data_scope"], "private")
        self.assertEqual(dlp_block["reason_code"], "PRIVATE_DATA_CLOUD_BLOCKED")

        # Verify raw secret/SSN never landed in the persisted audit log
        logs = query_audit_events(self.conn, agent_id="analyst-agent", decision="DENY")
        self.assertEqual(len(logs), 2)
        dumped = repr(logs)
        self.assertNotIn("123-45-6789", dumped)
        self.assertNotIn("supersecret12345", dumped)
        self.assertNotIn("sk-secretkey99999999", dumped)

        # 3. Private payload sending to external HTTPS URL via OutboundPolicyGuard -> BLOCKED
        egress_block = gw.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Private tax notes",
            declared_scope="private",
            target_url="https://openrouter.ai/api/v1/chat/completions",
        )
        self.assertFalse(egress_block["allowed"])
        self.assertEqual(egress_block["reason_code"], "PRIVATE_DATA_CLOUD_BLOCKED")

        # 4. Same private payload routed locally on Ollama -> ALLOWED at $0.00
        local_ok = gw.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Summarize personal notes on local model",
            declared_scope="private",
            target_url="http://127.0.0.1:11434/api/chat",
            prompt_tokens=1500,
            completion_tokens=500,
        )
        self.assertTrue(local_ok["allowed"])
        self.assertEqual(local_ok["routed_tier"], "local")
        self.assertEqual(local_ok["actual_cost_usd"], 0.0)
        self.assertGreater(local_ok["naive_cloud_cost_usd"], 0.0)

    def test_public_routing_cheapest_model_and_tier_ceiling(self) -> None:
        self._enable_agent("analyst-agent")
        self._enable_agent("scout-agent")

        # When cloud_enabled=False, auto routing picks cheapest allowed tier (local $0) cleanly
        gw_no_cloud = AegisGateway(self.conn, self.registry, enabled=True, cloud_enabled=False)
        auto_local = gw_no_cloud.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public 10-K summary for NVDA",
            declared_scope="public_filing",
            prompt_tokens=2000,
            completion_tokens=500,
        )
        self.assertTrue(auto_local["allowed"])
        self.assertEqual(auto_local["routed_tier"], "local")

        # Explicit cloud tier rejected while cloud_enabled=False
        cloud_off = gw_no_cloud.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public 10-K summary for NVDA",
            declared_scope="public",
            requested_tier="cheap_cloud",
        )
        self.assertFalse(cloud_off["allowed"])
        self.assertEqual(cloud_off["reason_code"], "CLOUD_ESCALATION_DISABLED")

        # Requesting tier above policy ceiling (`frontier_cloud` on `cheap_cloud` policy) -> BLOCKED
        gw_cloud = AegisGateway(self.conn, self.registry, enabled=True, cloud_enabled=True)
        tier_over = gw_cloud.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public 10-K summary for NVDA",
            declared_scope="public",
            requested_tier="frontier_cloud",
        )
        self.assertFalse(tier_over["allowed"])
        self.assertEqual(tier_over["reason_code"], "MODEL_TIER_EXCEEDED")

        # Public-only agent (`scout-agent`) rejects private payload even cleanly tagged
        priv_on_public = gw_cloud.authorize_call(
            agent_id="scout-agent",
            tool_name="get_verified_snapshot",
            payload_text="My personal watchlist holdings note",
            declared_scope="personal",
        )
        self.assertFalse(priv_on_public["allowed"])
        self.assertEqual(priv_on_public["reason_code"], "PRIVATE_DATA_SCOPE_VIOLATION")

        # Valid public-only cloud escalation on allowed tier -> ALLOWED
        cheap_ok = gw_cloud.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public 10-K summary for NVDA",
            declared_scope="public",
            requested_tier="cheap_cloud",
            target_url="https://openrouter.ai/api/v1/chat/completions",
            prompt_tokens=10_000,
            completion_tokens=2_000,
        )
        self.assertTrue(cheap_ok["allowed"])
        self.assertEqual(cheap_ok["routed_tier"], "cheap_cloud")
        self.assertEqual(cheap_ok["actual_cost_usd"], 0.0054)

    def test_outbound_guard_blocks_unlisted_and_http(self) -> None:
        self._enable_agent("scout-agent")
        gw = AegisGateway(self.conn, self.registry, enabled=True)

        http_bad = gw.authorize_call(
            agent_id="scout-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public fetch",
            declared_scope="public",
            target_url="http://data.sec.gov/api/xbrl/companyfacts/CIK0000723125.json",
        )
        self.assertFalse(http_bad["allowed"])
        self.assertEqual(http_bad["reason_code"], "HTTPS_REQUIRED")

        host_bad = gw.authorize_call(
            agent_id="scout-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public fetch",
            declared_scope="public",
            target_url="https://evil.example.com/exfiltrate",
        )
        self.assertFalse(host_bad["allowed"])
        self.assertEqual(host_bad["reason_code"], "DOMAIN_NOT_ALLOWLISTED")

        sec_ok = gw.authorize_call(
            agent_id="scout-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public SEC EDGAR fetch",
            declared_scope="public",
            target_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000723125.json",
        )
        self.assertTrue(sec_ok["allowed"])

    def test_rate_limit_and_monthly_budget_enforcement(self) -> None:
        self.registry.enroll(AgentPolicy(
            id="tight-agent",
            owner="finops-test",
            allowed_tools=("get_verified_snapshot",),
            allowed_data_scope="public",
            model_tier="cheap_cloud",
            monthly_budget_usd=0.01,
            rate_limit_max_requests=2,
            rate_limit_window_seconds=60.0,
            kill_switch=False,
        ))
        gw = AegisGateway(self.conn, self.registry, enabled=True, cloud_enabled=True)
        fixed_now = datetime(2026, 12, 6, 12, 0, 0, tzinfo=timezone.utc)

        # Call 1: 10k in + 2k out = $0.0054 <= $0.01 (ALLOWED)
        r1 = gw.authorize_call(
            agent_id="tight-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public call 1",
            declared_scope="public",
            requested_tier="cheap_cloud",
            prompt_tokens=10_000,
            completion_tokens=2_000,
            now_monotonic=100.0,
            now_utc=fixed_now,
        )
        self.assertTrue(r1["allowed"])

        # Call 2: another $0.0054 -> projected $0.0108 > $0.01 -> MONTHLY_BUDGET_EXCEEDED
        r2 = gw.authorize_call(
            agent_id="tight-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public call 2",
            declared_scope="public",
            requested_tier="cheap_cloud",
            prompt_tokens=10_000,
            completion_tokens=2_000,
            now_monotonic=105.0,
            now_utc=fixed_now,
        )
        self.assertFalse(r2["allowed"])
        self.assertEqual(r2["reason_code"], "MONTHLY_BUDGET_EXCEEDED")

        # Call 3 within window hits rate limit after 2 prior rate-checked calls
        r3 = gw.authorize_call(
            agent_id="tight-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public call 3",
            declared_scope="public",
            requested_tier="local",
            now_monotonic=110.0,
            now_utc=fixed_now,
        )
        self.assertFalse(r3["allowed"])
        self.assertEqual(r3["reason_code"], "RATE_LIMIT_EXCEEDED")

        # After 60s window expires, local call succeeds cleanly
        r4 = gw.authorize_call(
            agent_id="tight-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public call 4",
            declared_scope="public",
            requested_tier="local",
            now_monotonic=170.0,
            now_utc=fixed_now,
        )
        self.assertTrue(r4["allowed"])

    def test_audit_log_is_append_only_immutable(self) -> None:
        self._enable_agent("scout-agent")
        gw = AegisGateway(self.conn, self.registry, enabled=True)
        res = gw.authorize_call(agent_id="scout-agent", tool_name="get_health", declared_scope="public")
        self.assertTrue(res["allowed"])

        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("UPDATE aegis_audit_log SET decision = 'DENY' WHERE audit_id = ?", (res["audit_id"],))
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("DELETE FROM aegis_audit_log WHERE audit_id = ?", (res["audit_id"],))

    def test_savings_report_real_logged_calls_only(self) -> None:
        # Empty audit log must report 0 calls and savings_pct=None (no div-by-zero)
        empty = generate_savings_report(self.conn, window_days=30)
        self.assertEqual(empty["logged_allowed_calls"], 0)
        self.assertEqual(empty["actual_routed_cost_usd"], 0.0)
        self.assertEqual(empty["naive_all_cloud_cost_usd"], 0.0)
        self.assertIsNone(empty["savings_pct"])

        self._enable_agent("analyst-agent")
        self._enable_agent("scout-agent")
        gw = AegisGateway(self.conn, self.registry, enabled=True, cloud_enabled=True)
        now = datetime(2026, 12, 6, 15, 0, 0, tzinfo=timezone.utc)

        # 2 local calls (100k in + 20k out each): actual=$0.00; frontier baseline = $0.50+$0.30 = $0.80 each ($1.60 total)
        for idx in range(2):
            ok_local = gw.authorize_call(
                agent_id="scout-agent",
                tool_name="get_verified_snapshot",
                payload_text=f"Public batch {idx}",
                declared_scope="public",
                prompt_tokens=100_000,
                completion_tokens=20_000,
                now_utc=now,
            )
            self.assertTrue(ok_local["allowed"])

        # 1 cheap_cloud call (100k in + 20k out): actual = $0.03 + $0.024 = $0.054; naive frontier = $0.80
        ok_cloud = gw.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Public deep compare",
            declared_scope="public",
            requested_tier="cheap_cloud",
            prompt_tokens=100_000,
            completion_tokens=20_000,
            now_utc=now,
        )
        self.assertTrue(ok_cloud["allowed"])

        # 1 denied private->cloud attempt must NOT inflate naive/actual totals
        denied = gw.authorize_call(
            agent_id="analyst-agent",
            tool_name="get_verified_snapshot",
            payload_text="Private holdings note",
            declared_scope="holdings",
            requested_tier="cheap_cloud",
            prompt_tokens=500_000,
            completion_tokens=100_000,
            now_utc=now,
        )
        self.assertFalse(denied["allowed"])

        report = generate_savings_report(self.conn, window_days=30, now_utc=now + timedelta(minutes=5))
        self.assertEqual(report["logged_allowed_calls"], 3)
        self.assertEqual(report["logged_denied_calls"], 1)
        self.assertEqual(report["private_cloud_blocks"], 1)
        self.assertEqual(report["actual_routed_cost_usd"], 0.054)
        self.assertEqual(report["naive_all_cloud_cost_usd"], 2.4)
        self.assertEqual(report["savings_usd"], 2.346)
        self.assertEqual(report["savings_pct"], 97.75)
        self.assertEqual(report["by_agent"]["scout-agent"]["actual_cost_usd"], 0.0)
        self.assertEqual(report["by_agent"]["analyst-agent"]["actual_cost_usd"], 0.054)

    def test_classifier_handles_mixed_cases(self) -> None:
        r_pub = classify_payload("AAPL Q4 filing", declared_scope="public_filing")
        self.assertEqual(r_pub.scope, "public")
        self.assertFalse(r_pub.dlp_upgraded)
        r_email = classify_payload("Contact user@example.net about medical", declared_scope="public")
        self.assertEqual(r_email.scope, "private")
        self.assertTrue(r_email.dlp_upgraded)


if __name__ == "__main__":
    unittest.main()
