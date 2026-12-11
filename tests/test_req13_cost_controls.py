"""Req 13 tests: Model routing (personal local-only, public cheap default) and OpenRouter budget warning."""

from __future__ import annotations

from pathlib import Path
import os
import tempfile
import unittest
from unittest.mock import patch

from private_assistant.cost_controls import (
    DEFAULT_CHEAP_OPENROUTER_MODEL,
    check_openrouter_hard_limits,
    estimate_openrouter_call_cost_usd,
    extract_openrouter_citations,
    fetch_openrouter_usage,
    invalidate_openrouter_model_cache,
    invalidate_openrouter_usage_cache,
    is_auto_openrouter_model,
    record_openrouter_spend,
    resolve_best_openrouter_model,
    route_model,
)
from private_assistant.db import get_connection, init_db


class _DummyOpenRouterResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class TestReq13CostControls(unittest.TestCase):
    def test_personal_always_routes_local_and_public_uses_cheap_default_unless_explicit_premium(self):
        for scope in ("email", "notes", "threads", "vault", "holdings", "personal"):
            r = route_model(scope, requested_tier="premium", explicit_premium_model="anthropic/claude-opus-4")
            self.assertEqual(r["provider"], "ollama_local")
            self.assertTrue(r["cloud_blocked"])

        pub_default = route_model("public")
        self.assertEqual(pub_default["provider"], "openrouter_public")
        self.assertEqual(pub_default["model"], DEFAULT_CHEAP_OPENROUTER_MODEL)
        self.assertEqual(pub_default["tier"], "cheap_default")

        # Premium tier without explicit model still stays on cheap default
        pub_no_explicit = route_model("public", requested_tier="premium", explicit_premium_model=None)
        self.assertEqual(pub_no_explicit["model"], DEFAULT_CHEAP_OPENROUTER_MODEL)

        # Premium tier WITH explicit selection routes to chosen premium model
        pub_prem = route_model("public", requested_tier="premium", explicit_premium_model="openai/gpt-4.1")
        self.assertEqual(pub_prem["model"], "openai/gpt-4.1")
        self.assertEqual(pub_prem["tier"], "premium")

    def test_openrouter_usage_tracking_and_monthly_budget_warning(self):
        with patch.dict(os.environ, {"CLOUD_CALLS_ENABLED": "true"}):
            # Empty key -> clean $0.00 local status
            empty_res = fetch_openrouter_usage("", budget_usd=10.0)
            self.assertTrue(empty_res["ok"])
            self.assertFalse(empty_res["configured"])
            self.assertEqual(empty_res["month_to_date_usd"], 0.0)

            # Approaching budget (8.50 / 10.00 -> 85% warning)
            def mock_get_warn(url, headers=None, timeout=10):
                return _DummyOpenRouterResp(200, {"data": {"usage_monthly": 8.5, "limit": 25.0}})

            warn_res = fetch_openrouter_usage("dummy_test_key", budget_usd=10.0, http_get=mock_get_warn)
            self.assertTrue(warn_res["ok"])
            self.assertEqual(warn_res["month_to_date_usd"], 8.5)
            self.assertFalse(warn_res["over_budget"])
            self.assertIn("Approaching monthly", warn_res["warning"])

            # Over budget (12.00 / 10.00)
            def mock_get_over(url, headers=None, timeout=10):
                return _DummyOpenRouterResp(200, {"data": {"usage_monthly": 12.0, "limit": 25.0}})

            over_res = fetch_openrouter_usage("dummy_test_key", budget_usd=10.0, http_get=mock_get_over)
            self.assertTrue(over_res["over_budget"])
            self.assertIn("exceeded", over_res["warning"])

    def test_resolve_best_openrouter_model_auto_and_pinned(self):
        invalidate_openrouter_model_cache()
        self.assertTrue(is_auto_openrouter_model("auto"))
        self.assertTrue(is_auto_openrouter_model(""))
        self.assertTrue(is_auto_openrouter_model("google/gemini-2.0-flash-lite-001"))
        self.assertFalse(is_auto_openrouter_model("anthropic/claude-sonnet-5.5"))

        # Explicitly pinned model makes zero network calls
        def fail_if_called(*args, **kwargs):
            raise AssertionError("Pinned model should not query OpenRouter catalog")

        pinned = resolve_best_openrouter_model("anthropic/claude-sonnet-5.5", http_get=fail_if_called)
        self.assertEqual(pinned["model"], "anthropic/claude-sonnet-5.5")
        self.assertEqual(pinned["mode"], "pinned")

        now_ts = 1_800_000_000
        mock_catalog = {
            "data": [
                {
                    "id": "openai/gpt-6-pro:batch",
                    "created": now_ts,
                    "context_length": 1_050_000,
                    "pricing": {"prompt": "0.0000005", "completion": "0.000002"},
                },
                {
                    "id": "google/gemini-3.9-flash:free",
                    "created": now_ts,
                    "context_length": 1_048_576,
                    "pricing": {"prompt": "0", "completion": "0"},
                },
                {
                    "id": "google/gemini-4-preview",
                    "created": now_ts,
                    "context_length": 1_048_576,
                    "pricing": {"prompt": "0.0000005", "completion": "0.000002"},
                },
                {
                    "id": "openai/gpt-6.2-sol",
                    "created": now_ts,
                    "context_length": 1_050_000,
                    "pricing": {"prompt": "0.000002", "completion": "0.000010"},
                },
                {
                    "id": "anthropic/claude-haiku-5.5",
                    "created": now_ts - 86400 * 5,
                    "context_length": 1_000_000,
                    "pricing": {"prompt": "0.0000001", "completion": "0.0000005"},
                },
                {
                    "id": "qwen/qwen3.7-plus",
                    "created": now_ts - 86400 * 10,
                    "context_length": 1_000_000,
                    "pricing": {"prompt": "0.00000032", "completion": "0.00000128"},
                },
                {
                    "id": "google/gemini-2.5-flash-lite",
                    "created": now_ts - 86400 * 240,
                    "context_length": 1_000_000,
                    "pricing": {"prompt": "0.00000010", "completion": "0.0000004"},
                },
            ]
        }

        def mock_get_catalog(url, headers=None, timeout=8):
            return _DummyOpenRouterResp(200, mock_catalog)

        with patch.dict(os.environ, {"CLOUD_CALLS_ENABLED": "true"}):
            for sentinel in ("auto", "", "google/gemini-2.0-flash-lite-001", "google/gemini-2.5-flash"):
                res = resolve_best_openrouter_model(sentinel, http_get=mock_get_catalog)
                self.assertEqual(res["mode"], "auto")
                self.assertEqual(res["model"], "qwen/qwen3.7-plus")

        # Network error falls back cleanly to openrouter/auto
        def mock_get_fail(url, headers=None, timeout=8):
            raise RuntimeError("network down")

        fallback = resolve_best_openrouter_model("auto", http_get=mock_get_fail)
        self.assertEqual(fallback["mode"], "auto_fallback")
        self.assertEqual(fallback["model"], "openrouter/auto")

    def test_hard_spend_cap_circuit_breaker_blocks_runaway_and_over_budget(self):
        invalidate_openrouter_usage_cache()
        with tempfile.TemporaryDirectory() as tmpdir:
            conn = get_connection(Path(tmpdir) / "spend.db")
            try:
                init_db(conn)

                def mock_usage_zero(url, headers=None, timeout=10):
                    return _DummyOpenRouterResp(200, {"data": {"usage_monthly": 0.0, "limit": 25.0}})

                ok_res = check_openrouter_hard_limits(
                    conn,
                    "dummy_key",
                    budget_usd=1.0,
                    max_per_min=3,
                    max_per_day=5,
                    http_get=mock_usage_zero,
                    cloud_calls_enabled=True,
                )
                self.assertTrue(ok_res["allowed"])

                # 1. Per-minute velocity limit hard block
                for _ in range(3):
                    record_openrouter_spend(conn, "u1", "openai/gpt-6-luna-pro", 100, 100, 0.01)
                rpm_block = check_openrouter_hard_limits(
                    conn,
                    "dummy_key",
                    budget_usd=10.0,
                    max_per_min=3,
                    max_per_day=50,
                    http_get=mock_usage_zero,
                    cloud_calls_enabled=True,
                )
                self.assertFalse(rpm_block["allowed"])
                self.assertEqual(rpm_block["code"], "OPENROUTER_RATE_LIMIT_MINUTE")
                self.assertEqual(rpm_block["status"], 429)

                # 2. Daily request cap hard block (use earlier timestamps today)
                for _ in range(3):
                    record_openrouter_spend(
                        conn,
                        "u1",
                        "openai/gpt-6-luna-pro",
                        100,
                        100,
                        0.01,
                        created_at="2020-01-01T00:00:00Z",
                    )
                daily_block = check_openrouter_hard_limits(
                    conn,
                    "dummy_key",
                    budget_usd=10.0,
                    max_per_min=100,
                    max_per_day=3,
                    http_get=mock_usage_zero,
                    cloud_calls_enabled=True,
                )
                self.assertFalse(daily_block["allowed"])
                self.assertEqual(daily_block["code"], "OPENROUTER_DAILY_CAP_REACHED")

                # 3. Zero-lag local MTD spend cap (blocks even while remote OpenRouter telemetry still says $0.00!)
                record_openrouter_spend(conn, "u1", "openai/gpt-6-luna-pro", 1000, 1000, 2.00)
                local_budget_block = check_openrouter_hard_limits(
                    conn,
                    "dummy_key",
                    budget_usd=2.00,
                    max_per_min=100,
                    max_per_day=100,
                    http_get=mock_usage_zero,
                    cloud_calls_enabled=True,
                )
                self.assertFalse(local_budget_block["allowed"])
                self.assertEqual(local_budget_block["code"], "OPENROUTER_BUDGET_EXCEEDED")

                # 4. Remote OpenRouter spend cap hard block
                def mock_usage_over(url, headers=None, timeout=10):
                    return _DummyOpenRouterResp(200, {"data": {"usage_monthly": 15.0, "limit": 25.0}})

                remote_budget_block = check_openrouter_hard_limits(
                    conn,
                    "dummy_key",
                    budget_usd=10.0,
                    max_per_min=100,
                    max_per_day=100,
                    http_get=mock_usage_over,
                    cloud_calls_enabled=True,
                )
                self.assertFalse(remote_budget_block["allowed"])
                self.assertEqual(remote_budget_block["code"], "OPENROUTER_BUDGET_EXCEEDED")
            finally:
                conn.close()

    def test_background_schedulers_never_import_or_call_openrouter(self):
        for rel_path in ("private_assistant/gmail_service.py", "private_assistant/advisor.py"):
            src = Path(rel_path).read_text(encoding="utf-8").lower()
            self.assertNotIn("openrouter.ai", src, f"{rel_path} must never call openrouter.ai in background")
            self.assertNotIn("/api/public/chat", src, f"{rel_path} must never call /api/public/chat")

    def test_web_search_cost_accounting_and_citation_extraction(self):
        base_cost = estimate_openrouter_call_cost_usd(1000, 500, prompt_per_m=0.10, completion_per_m=0.50, web_search_results=0)
        web_cost = estimate_openrouter_call_cost_usd(1000, 500, prompt_per_m=0.10, completion_per_m=0.50, web_search_results=3)
        self.assertGreaterEqual(web_cost - base_cost, 0.0115)

        sample_payload = {
            "choices": [
                {
                    "message": {
                        "content": "Grounded live answer.",
                        "annotations": [
                            {
                                "type": "url_citation",
                                "url_citation": {
                                    "url": "https://www.reuters.com/markets/live-news",
                                    "title": "Reuters Live Markets",
                                    "content": "Market update excerpt.",
                                },
                            },
                            {
                                "type": "url_citation",
                                "url_citation": {
                                    "url": "https://www.reuters.com/markets/live-news/",
                                    "title": "Duplicate",
                                    "content": "Dup",
                                },
                            },
                            {
                                "type": "url_citation",
                                "url_citation": {
                                    "url": "javascript:alert(1)",
                                    "title": "Bad",
                                    "content": "Should be ignored",
                                },
                            },
                        ],
                    }
                }
            ]
        }
        cites = extract_openrouter_citations(sample_payload)
        self.assertEqual(len(cites), 1)
        self.assertEqual(cites[0]["domain"], "reuters.com")
        self.assertEqual(cites[0]["title"], "Reuters Live Markets")


if __name__ == "__main__":
    unittest.main()
