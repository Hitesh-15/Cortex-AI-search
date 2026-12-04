"""Req 13 tests: Model routing (personal local-only, public cheap default) and OpenRouter budget warning."""

from __future__ import annotations

import unittest

from private_assistant.cost_controls import (
    DEFAULT_CHEAP_OPENROUTER_MODEL,
    fetch_openrouter_usage,
    invalidate_openrouter_model_cache,
    is_auto_openrouter_model,
    resolve_best_openrouter_model,
    route_model,
)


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
                    "id": "google/gemini-2.5-flash",
                    "created": now_ts - 86400 * 240,
                    "context_length": 1_000_000,
                    "pricing": {"prompt": "0.00000015", "completion": "0.0000006"},
                },
            ]
        }

        def mock_get_catalog(url, headers=None, timeout=8):
            return _DummyOpenRouterResp(200, mock_catalog)

        for sentinel in ("auto", "", "google/gemini-2.0-flash-lite-001"):
            res = resolve_best_openrouter_model(sentinel, http_get=mock_get_catalog)
            self.assertEqual(res["mode"], "auto")
            self.assertEqual(res["model"], "qwen/qwen3.7-plus")

        # Network error falls back cleanly to openrouter/auto
        def mock_get_fail(url, headers=None, timeout=8):
            raise RuntimeError("network down")

        fallback = resolve_best_openrouter_model("auto", http_get=mock_get_fail)
        self.assertEqual(fallback["mode"], "auto_fallback")
        self.assertEqual(fallback["model"], "openrouter/auto")


if __name__ == "__main__":
    unittest.main()
