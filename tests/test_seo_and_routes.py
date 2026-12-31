"""Tests for SEO metadata, zoomable viewport, secondary page CSP, and private route guard ($0.00)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSeoAccessibilityAndRoutes(unittest.TestCase):
    def test_robots_and_sitemap_use_ai_ambulkar_com_with_showcase(self) -> None:
        robots = (REPO_ROOT / "robots.txt").read_text(encoding="utf-8")
        sitemap = (REPO_ROOT / "sitemap.xml").read_text(encoding="utf-8")
        self.assertNotIn("cortex-research.org", robots)
        self.assertNotIn("cortex-research.org", sitemap)
        self.assertIn("https://ai.ambulkar.com/sitemap.xml", robots)
        for url in (
            "https://ai.ambulkar.com/",
            "https://ai.ambulkar.com/showcase/site/",
            "https://ai.ambulkar.com/help.html",
            "https://ai.ambulkar.com/privacy.html",
            "https://ai.ambulkar.com/terms.html",
        ):
            self.assertIn(f"<loc>{url}</loc>", sitemap)
        self.assertNotIn("404.html", sitemap)

    def test_index_viewport_zoom_cache_meta_removed_and_secondary_csp(self) -> None:
        idx = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        vp_m = re.search(r'<meta\s+name="viewport"\s+content="([^"]+)"', idx, re.I)
        self.assertIsNotNone(vp_m)
        vp = vp_m.group(1).lower()
        self.assertNotIn("maximum-scale", vp)
        self.assertNotIn("user-scalable=no", vp)
        self.assertNotIn('http-equiv="Cache-Control"', idx)
        self.assertNotIn('http-equiv="Pragma"', idx)
        self.assertNotIn('http-equiv="Expires"', idx)
        self.assertIn('name="referrer" content="strict-origin-when-cross-origin"', idx)

        for page in ("help.html", "privacy.html", "terms.html", "thank-you.html", "404.html"):
            txt = (REPO_ROOT / page).read_text(encoding="utf-8")
            self.assertIn('name="referrer" content="strict-origin-when-cross-origin"', txt, page)
            csp_m = re.search(r'<meta\s+http-equiv="Content-Security-Policy"\s+content="([^"]+)"', txt, re.I)
            self.assertIsNotNone(csp_m, f"Missing CSP meta in {page}")
            csp = csp_m.group(1)
            self.assertIn("default-src 'self'", csp, page)
            script_m = re.search(r"script-src\s+([^;]+)", csp, re.I)
            self.assertIsNotNone(script_m, page)
            self.assertNotIn("unsafe-inline", script_m.group(1).lower(), page)
            self.assertNotIn("unsafe-eval", csp.lower(), page)
            # No inline executable <script> blocks in secondary pages
            for sm in re.finditer(r"<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)</script>", txt, re.I):
                self.assertEqual(sm.group(1).strip(), "", f"Inline script found in {page}")

    def test_private_routes_do_not_404_on_public_site_and_work_on_laptop(self) -> None:
        for page in ("index.html", "help.html"):
            txt = (REPO_ROOT / page).read_text(encoding="utf-8")
            self.assertNotIn('href="/scorecard"', txt, f"Bare /scorecard link in {page}")
            self.assertNotIn('href="/health"', txt, f"Bare /health link in {page}")
            self.assertIn("src/core/public_route_guard.js", txt, page)
            self.assertIn("./showcase/site/#panel-scorecard", txt, page)

        node = shutil.which("node")
        self.assertIsNotNone(node)
        script = r"""
const fs = require("fs");
const vm = require("vm");
function runForHost(hostname) {
  const el1 = {
    attrs: { href: "./showcase/site/#panel-health", "data-private-route": "/health", "data-private-label": "Health Check" },
    textContent: "Sample Health View",
    getAttribute(k) { return this.attrs[k] || null; },
    setAttribute(k, v) { this.attrs[k] = v; }
  };
  const el2 = {
    attrs: { href: "./showcase/site/#panel-scorecard", "data-private-route": "/scorecard", "data-private-label": "Scorecard" },
    textContent: "Sample Scorecard",
    getAttribute(k) { return this.attrs[k] || null; },
    setAttribute(k, v) { this.attrs[k] = v; }
  };
  const ctx = {
    location: { hostname },
    document: { readyState: "complete", querySelectorAll: () => [el1, el2], addEventListener: () => {} },
    window: null
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(fs.readFileSync("src/core/public_route_guard.js", "utf8"), ctx);
  return { h: el1.attrs.href, hLabel: el1.textContent, s: el2.attrs.href, sLabel: el2.textContent };
}
console.log(JSON.stringify({
  pub: runForHost("ai.ambulkar.com"),
  local: runForHost("localhost"),
  ts: runForHost("machine.example.ts.net"),
  tsIp: runForHost("100.80.10.5")
}));
"""
        res = subprocess.run([node, "-e", script], cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        out = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertEqual(out["pub"]["h"], "./showcase/site/#panel-health")
        self.assertEqual(out["pub"]["s"], "./showcase/site/#panel-scorecard")
        self.assertEqual(out["local"]["h"], "/health")
        self.assertEqual(out["local"]["s"], "/scorecard")
        self.assertEqual(out["ts"]["h"], "/health")
        self.assertEqual(out["ts"]["s"], "/scorecard")
        self.assertEqual(out["tsIp"]["h"], "/health")
        self.assertEqual(out["tsIp"]["s"], "/scorecard")


if __name__ == "__main__":
    unittest.main()
