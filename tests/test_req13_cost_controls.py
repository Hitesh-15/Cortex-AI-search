"""Req 13 tests: Model routing (personal local-only, public cheap default) and OpenRouter budget warning."""

from __future__ import annotations

import unittest

from private_assistant.cost_controls import (
    DEFAULT_CHEAP_OPENROUTER_MODEL,
    fetch_openrouter_usage,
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


if __name__ == "__main__":
    unittest.main()
