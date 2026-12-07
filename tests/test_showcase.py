"""Tests for isolated synthetic public showcase, Portfolio Hub, ADRs & deploy plan (Phase F, $0.00)."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from showcase import (
    FORBIDDEN_SECRET_ENV_VARS,
    ShowcaseIsolationError,
    assert_strict_demo_isolation,
    generate_showcase_bundle,
    load_demo_config,
)


REPO_ROOT = Path(__file__).resolve().parent.parent
SHOWCASE_SITE = REPO_ROOT / "showcase" / "site"
ADR_DIR = REPO_ROOT / "docs" / "adr"
DEPLOY_PLAN = REPO_ROOT / "docs" / "deployment" / "LAB-DEPLOYMENT-PLAN.md"


class ShowcaseIsolationAndHubTest(unittest.TestCase):
    def test_demo_config_is_strictly_synthetic(self) -> None:
        cfg = load_demo_config()
        self.assertTrue(cfg["demo_mode"])
        self.assertTrue(cfg["synthetic_only"])
        self.assertEqual(cfg["sqlite_target"], ":memory:")
        self.assertEqual(cfg["public_hostname"], "lab.ambulkar.com")

    def test_fails_closed_on_real_db_env_secrets_or_private_host(self) -> None:
        base_cfg = load_demo_config()

        with self.assertRaises(ShowcaseIsolationError):
            assert_strict_demo_isolation(config=base_cfg, env={}, db_path="data/cortex_private.db")

        with self.assertRaises(ShowcaseIsolationError):
            assert_strict_demo_isolation(config=base_cfg, env={}, env_path=".env")

        for secret_key in ("OPENROUTER_API_KEY", "FRED_API_KEY", "DISCORD_WEBHOOK_URL", "ADMIN_EMAIL"):
            self.assertIn(secret_key, FORBIDDEN_SECRET_ENV_VARS)
            with self.assertRaises(ShowcaseIsolationError):
                assert_strict_demo_isolation(config=base_cfg, env={secret_key: "non-empty-secret"})

        with self.assertRaises(ShowcaseIsolationError):
            assert_strict_demo_isolation(config=base_cfg, env={"CORTEX_DB_PATH": "data/cortex_private.db"})

        with self.assertRaises(ShowcaseIsolationError):
            assert_strict_demo_isolation(config=base_cfg, env={}, hostname="ai.ambulkar.com")

        with self.assertRaises(ShowcaseIsolationError):
            assert_strict_demo_isolation(config=base_cfg, env={}, hostname="100.64.0.1")

        with self.assertRaises(ShowcaseIsolationError):
            assert_strict_demo_isolation(config=base_cfg, env={}, hostname="localhost")

        with self.assertRaises(ShowcaseIsolationError):
            assert_strict_demo_isolation(config=base_cfg, env={}, hostname="example-tailnet.ts.net")

        bad_cfg = {**base_cfg, "demo_mode": False}
        with self.assertRaises(ShowcaseIsolationError):
            assert_strict_demo_isolation(config=bad_cfg, env={})

    def test_generate_showcase_bundle_and_static_export_match(self) -> None:
        bundle = generate_showcase_bundle(env={}, db_path=":memory:")
        self.assertTrue(bundle["meta"]["synthetic_only"])
        self.assertFalse(bundle["meta"]["private_data_touched"])
        self.assertEqual(bundle["meta"]["public_hostname"], "lab.ambulkar.com")

        # Panel 1: Health & benchmarks
        self.assertEqual(bundle["health"]["measured_local_llm_benchmark"]["phase_b5_schema_keys"], "11/11")
        for flag_val in bundle["health"]["kill_switches"].values():
            self.assertFalse(flag_val)

        # Panel 2: B2B Desk trace & look-ahead rejection
        self.assertTrue(bundle["intel_desk_trace"]["passing_b2b_run"]["red_team"]["frozen"])
        self.assertFalse(bundle["intel_desk_trace"]["blocked_lookahead_run"]["red_team"]["frozen"])

        # Panel 3: ProofLedger ROI + proposal
        self.assertIn("competitive_intel", bundle["proofledger"]["domains"])
        self.assertIn("markets", bundle["proofledger"]["domains"])
        self.assertFalse(bundle["proofledger"]["weekly_proposal"]["auto_applied"])
        self.assertIn("PENDING_HUMAN_APPROVAL", bundle["proofledger"]["weekly_proposal"]["proposal_markdown"])

        # Panel 4: Aegis DLP blocks & savings
        self.assertEqual(bundle["aegis"]["dlp_block_demo"]["reason_code"], "PRIVATE_DATA_CLOUD_BLOCKED")
        self.assertEqual(bundle["aegis"]["tier_ceiling_block_demo"]["reason_code"], "MODEL_TIER_EXCEEDED")
        self.assertGreater(bundle["aegis"]["savings_report"]["savings_usd"], 0.0)

        # Panel 5: Synthetic charts & macro
        self.assertTrue(bundle["charts_and_macro"]["synthetic_sample"])
        self.assertEqual(len(bundle["charts_and_macro"]["macro_cards"]), 4)

        # Verify committed demo-data.json matches fresh generation
        exported_path = SHOWCASE_SITE / "demo-data.json"
        self.assertTrue(exported_path.exists())
        exported = json.loads(exported_path.read_text(encoding="utf-8"))
        self.assertEqual(exported["meta"], bundle["meta"])
        self.assertEqual(exported["aegis"]["savings_report"]["savings_usd"], bundle["aegis"]["savings_report"]["savings_usd"])

    def test_portfolio_hub_html_js_and_final_adrs_hygiene(self) -> None:
        html_txt = (SHOWCASE_SITE / "index.html").read_text(encoding="utf-8")
        js_txt = (SHOWCASE_SITE / "app.js").read_text(encoding="utf-8")
        css_txt = (SHOWCASE_SITE / "styles.css").read_text(encoding="utf-8")
        self.assertGreater(len(css_txt), 500)

        self.assertIn("After years leading enterprise platforms, I build and govern AI agent fleets.", html_txt)
        self.assertIn("SYNTHETIC DEMO SANDBOX", html_txt)
        for adr_num in ("0001", "0002", "0003", "0004"):
            self.assertIn(adr_num, html_txt)
        for panel_id in ("panel-health", "panel-scorecard", "panel-attribution", "panel-savings", "panel-charts"):
            self.assertIn(panel_id, html_txt)
        for tour_id in ('data-tour="dlp"', 'data-tour="lookahead"', 'data-tour="roi"'):
            self.assertIn(tour_id, html_txt)
        for fn_name in ("renderHealthPanel", "renderScorecardPanel", "renderAttributionPanel", "renderSavingsPanel", "renderChartsPanel", "runGuidedTour", "applyLocalPreviewLinks", "initThemeToggle"):
            self.assertIn(fn_name, js_txt)
        self.assertIn("lab-theme-toggle", html_txt)
        self.assertIn("What you're looking at:", js_txt)
        for eco_url in ("https://ambulkar.com", "https://ai.ambulkar.com", "https://wealth.ambulkar.com"):
            self.assertIn(eco_url, html_txt)

        # Static site must NEVER contain secrets, real DB paths, Tailscale hosts, or stale URLs
        for static_file in (SHOWCASE_SITE / "index.html", SHOWCASE_SITE / "app.js", SHOWCASE_SITE / "demo-data.json"):
            content = static_file.read_text(encoding="utf-8")
            self.assertNotIn("cortex_private.db", content)
            self.assertNotIn(".ts.net", content)
            self.assertNotIn("cortex.ambulkar.com", content)
            self.assertNotIn("OPENROUTER_API_KEY", content)
            self.assertNotRegex(content, re.compile(r"sk-or-[A-Za-z0-9_-]{8,}"))
            self.assertNotRegex(content, re.compile(r"AIza[0-9A-Za-z_-]{20,}"))

        # Deployment plan must clearly stay NOT DEPLOYED and document Spark + caps
        plan_txt = DEPLOY_PLAN.read_text(encoding="utf-8")
        self.assertIn("NOT DEPLOYED", plan_txt)
        self.assertIn("Spark", plan_txt)
        self.assertIn("$1.00/month", plan_txt)
        self.assertIn("lab.ambulkar.com", plan_txt)

        # Finalized ADRs must not contain Phase A Outline placeholders or UNVERIFIED tags
        adr_files = sorted(ADR_DIR.glob("000*.md"))
        self.assertEqual(len(adr_files), 4)
        for adr in adr_files:
            txt = adr.read_text(encoding="utf-8")
            self.assertIn("Final Draft (Verified 2026-12-06", txt, f"{adr.name} not finalized")
            self.assertNotIn("Outline (Phase A Draft)", txt)
            self.assertNotIn("UNVERIFIED", txt.upper())


if __name__ == "__main__":
    unittest.main()
