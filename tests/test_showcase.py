"""Tests for isolated synthetic public showcase, Portfolio Hub, ADRs & deploy plan (Phase F, $0.00)."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from showcase import (
    FORBIDDEN_SECRET_ENV_VARS,
    ShowcaseIsolationError,
    assert_demo_runtime_isolated,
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
            assert_strict_demo_isolation(config=base_cfg, env={}, hostname="machine.example.ts.net")

        bad_cfg = {**base_cfg, "demo_mode": False}
        with self.assertRaises(ShowcaseIsolationError):
            assert_strict_demo_isolation(config=bad_cfg, env={})

    def test_public_demo_refuses_to_start_if_real_db_or_env_visible(self) -> None:
        base_cfg = load_demo_config()
        clean_env = {
            k: v
            for k, v in os.environ.items()
            if k not in FORBIDDEN_SECRET_ENV_VARS and k != "CORTEX_DB_PATH"
        }
        existing_pp = clean_env.get("PYTHONPATH", "")
        clean_env["PYTHONPATH"] = (
            f"{REPO_ROOT}{os.pathsep}{existing_pp}" if existing_pp else str(REPO_ROOT)
        )

        def _run_startup_check(runtime_dir: Path, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
            run_env = dict(clean_env)
            if extra_env:
                run_env.update(extra_env)
            return subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "showcase.demo_mode",
                    "--check-startup",
                    "--runtime-dir",
                    str(runtime_dir),
                ],
                cwd=str(REPO_ROOT),
                env=run_env,
                capture_output=True,
                text=True,
            )

        with tempfile.TemporaryDirectory() as tmp:
            clean_dir = Path(tmp)
            # Clean synthetic workspace with zero .env / real DB starts cleanly
            cfg = assert_demo_runtime_isolated(clean_dir, env={})
            self.assertEqual(cfg["public_hostname"], "lab.ambulkar.com")
            ok_proc = _run_startup_check(clean_dir)
            self.assertEqual(ok_proc.returncode, 0, ok_proc.stderr)
            self.assertIn("synthetic_isolated", ok_proc.stdout)

            # Subcase A: visible .env file -> refuses to start
            dotenv_file = clean_dir / ".env"
            dotenv_file.write_text("MARKETS_ENABLED=false\n", encoding="utf-8")
            with self.assertRaises(ShowcaseIsolationError):
                assert_demo_runtime_isolated(clean_dir, env={})
            refused_env = _run_startup_check(clean_dir)
            self.assertEqual(refused_env.returncode, 2)
            self.assertIn("STARTUP_REFUSED", refused_env.stderr)
            dotenv_file.unlink()

            # Subcase B: visible data/cortex_private.db -> refuses to start
            data_dir = clean_dir / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            real_db = data_dir / "cortex_private.db"
            real_db.write_bytes(b"")
            with self.assertRaises(ShowcaseIsolationError):
                assert_demo_runtime_isolated(clean_dir, env={})
            refused_data_db = _run_startup_check(clean_dir)
            self.assertEqual(refused_data_db.returncode, 2)
            self.assertIn("STARTUP_REFUSED", refused_data_db.stderr)
            real_db.unlink()

            # Subcase C: visible root cortex_private.db -> refuses to start
            root_db = clean_dir / "cortex_private.db"
            root_db.write_bytes(b"")
            with self.assertRaises(ShowcaseIsolationError):
                assert_demo_runtime_isolated(clean_dir, env={})
            refused_root_db = _run_startup_check(clean_dir)
            self.assertEqual(refused_root_db.returncode, 2)
            root_db.unlink()

            # Subcase D: CORTEX_DB_PATH or secret env var injected -> refuses to start
            refused_db_env = _run_startup_check(clean_dir, {"CORTEX_DB_PATH": "data/cortex_private.db"})
            self.assertEqual(refused_db_env.returncode, 2)
            refused_secret_env = _run_startup_check(clean_dir, {"OPENROUTER_API_KEY": "sk-or-dummy-test"})
            self.assertEqual(refused_secret_env.returncode, 2)

            # Subcase E: non-:memory: sqlite target or db_path rejected unconditionally
            with self.assertRaises(ShowcaseIsolationError):
                assert_strict_demo_isolation(config=base_cfg, env={}, db_path="temp.db")
            bad_target_cfg = {**base_cfg, "sqlite_target": "temp.db"}
            with self.assertRaises(ShowcaseIsolationError):
                assert_strict_demo_isolation(config=bad_target_cfg, env={})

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
        # Security meta, favicon, canonical & OG/Twitter sharing metadata
        self.assertIn('http-equiv="Content-Security-Policy"', html_txt)
        self.assertIn('name="referrer" content="strict-origin-when-cross-origin"', html_txt)
        self.assertIn('href="./favicon.svg"', html_txt)
        self.assertTrue((SHOWCASE_SITE / "favicon.svg").exists())
        self.assertIn('name="description"', html_txt)
        self.assertIn('rel="canonical" href="https://lab.ambulkar.com/"', html_txt)
        self.assertIn('property="og:image" content="https://lab.ambulkar.com/og-lab.jpg"', html_txt)
        self.assertIn('name="twitter:image" content="https://lab.ambulkar.com/og-lab.jpg"', html_txt)
        og_lab = SHOWCASE_SITE / "og-lab.jpg"
        self.assertTrue(og_lab.exists())
        self.assertLess(og_lab.stat().st_size, 200_000)
        csp_meta_m = re.search(r'<meta\s+http-equiv="Content-Security-Policy"\s+content="([^"]+)"', html_txt, re.I)
        self.assertIsNotNone(csp_meta_m)
        meta_csp = csp_meta_m.group(1)
        self.assertIn("default-src 'self'", meta_csp)
        self.assertIn("script-src 'self'", meta_csp)
        self.assertNotIn("unsafe-eval", meta_csp.lower())
        self.assertNotIn("frame-ancestors", meta_csp.lower())
        for eco_url in ("https://ambulkar.com", "https://ai.ambulkar.com"):
            self.assertIn(eco_url, html_txt)
        self.assertNotIn("wealth.ambulkar.com", html_txt)

        # Static site must NEVER contain secrets, real DB paths, Tailscale hosts, or stale URLs
        for static_file in (SHOWCASE_SITE / "index.html", SHOWCASE_SITE / "app.js", SHOWCASE_SITE / "demo-data.json"):
            content = static_file.read_text(encoding="utf-8")
            self.assertNotIn("cortex_private.db", content)
            self.assertNotIn(".ts.net", content)
            self.assertNotIn("cortex.ambulkar.com", content)
            self.assertNotIn("OPENROUTER_API_KEY", content)
            self.assertNotRegex(content, re.compile(r"sk-or-[A-Za-z0-9_-]{8,}"))
            self.assertNotRegex(content, re.compile(r"AIza[0-9A-Za-z_-]{20,}"))

        # Deployment plan must reflect live Spark deployment + hard caps
        plan_txt = DEPLOY_PLAN.read_text(encoding="utf-8")
        self.assertIn("DEPLOYED & LIVE", plan_txt)
        self.assertIn("https://lab.ambulkar.com", plan_txt)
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

    def test_firebase_hosting_config_isolated_to_showcase_site(self) -> None:
        firebase_json = REPO_ROOT / "firebase.json"
        self.assertTrue(firebase_json.exists(), "firebase.json is required for lab.ambulkar.com deploy")
        raw_cfg = firebase_json.read_text(encoding="utf-8")
        self.assertNotIn("projects", raw_cfg)
        self.assertNotRegex(raw_cfg, re.compile(r"sk-or-[A-Za-z0-9_-]{8,}"))
        self.assertNotRegex(raw_cfg, re.compile(r"AIza[0-9A-Za-z_-]{20,}"))

        cfg = json.loads(raw_cfg)
        hosting = cfg.get("hosting", {})
        self.assertEqual(hosting.get("public"), "showcase/site")
        headers = hosting.get("headers", [])
        all_header_keys = {
            h.get("key")
            for block in headers
            for h in block.get("headers", [])
        }
        self.assertTrue({"X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy", "Content-Security-Policy"}.issubset(all_header_keys))
        csp_val = next(
            h.get("value", "")
            for block in headers
            for h in block.get("headers", [])
            if h.get("key") == "Content-Security-Policy"
        )
        self.assertIn("script-src 'self'", csp_val)
        self.assertNotIn("unsafe-eval", csp_val.lower())

        gitignore_txt = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
        self.assertIn(".firebaserc", gitignore_txt)
        self.assertIn(".firebase/", gitignore_txt)

        html_txt = (SHOWCASE_SITE / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("NOT DEPLOYED", html_txt)
        self.assertIn("SYNTHETIC DEMO SANDBOX", html_txt)
        self.assertIn("sample data", html_txt)
        self.assertIn("lab.ambulkar.com", html_txt)


if __name__ == "__main__":
    unittest.main()
