"""Tests for allowlisted GitHub Pages bundle builder and workflow ($0.00)."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_builder():
    spec = importlib.util.spec_from_file_location("build_pages_bundle", REPO_ROOT / "scripts" / "build_pages_bundle.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestPagesBundle(unittest.TestCase):
    def test_bundle_includes_public_routes_and_excludes_private_or_backend_files(self) -> None:
        mod = _load_builder()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "_site"
            count = mod.build_bundle(REPO_ROOT, out)
            self.assertGreater(count, 30)
            self.assertEqual(mod.audit_bundle(out), [])

            for required in (
                "index.html",
                "help.html",
                "privacy.html",
                "terms.html",
                "thank-you.html",
                "404.html",
                "CNAME",
                "manifest.json",
                "robots.txt",
                "sitemap.xml",
                "sw.js",
                "styles.css",
                "app.js",
                "src/core/demo_proxy_client.js",
                "showcase/site/index.html",
                "showcase/site/demo-data.json",
            ):
                self.assertTrue((out / required).is_file(), f"Missing {required} in Pages bundle")

            for forbidden in (
                "cortex_server.py",
                "cortex_bot.py",
                ".env",
                ".env.example",
                "private_assistant",
                "workers",
                "tests",
                "scratch",
                "docs",
                "scripts",
                ".github",
                "markets_watchlist.json",
                "BUILD.md",
                "PROGRESS.md",
                "AGENTS.md",
                "GEMINI.md",
                "firebase.json",
            ):
                self.assertFalse((out / forbidden).exists(), f"Forbidden {forbidden} leaked into bundle")

            self.assertEqual((out / "CNAME").read_text(encoding="utf-8").strip(), "ai.ambulkar.com")

    def test_pages_workflow_uses_read_only_default_permissions_and_node24_actions(self) -> None:
        wf = (REPO_ROOT / ".github" / "workflows" / "pages-build.yml").read_text(encoding="utf-8")
        self.assertIn("permissions:\n  contents: read", wf)
        self.assertIn("actions/checkout@v7", wf)
        self.assertIn("actions/setup-python@v7", wf)
        self.assertIn("actions/upload-pages-artifact@v5", wf)
        self.assertIn("actions/deploy-pages@v5", wf)
        self.assertIn("python scripts/build_pages_bundle.py --out _site", wf)


if __name__ == "__main__":
    unittest.main()
