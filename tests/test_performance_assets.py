"""Tests for Cortex frontend performance optimizations, SRI hashes, OG image, and SW caching ($0.00)."""

from __future__ import annotations

import re
import struct
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent


def _jpeg_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:2] != b"\xff\xd8":
        raise AssertionError(f"{path.name} is not a JPEG")
    i = 2
    while i < len(data):
        while data[i] == 0xFF:
            i += 1
        marker = data[i]
        i += 1
        if marker in (0xC0, 0xC1, 0xC2):
            _len, _prec, height, width = struct.unpack(">HBHH", data[i : i + 7])
            return width, height
        seg_len = struct.unpack(">H", data[i : i + 2])[0]
        i += seg_len
    raise AssertionError(f"Could not read JPEG dimensions from {path.name}")


class TestPerformanceAssets(unittest.TestCase):
    def test_heavy_vendor_libs_lazy_loaded_with_sri(self) -> None:
        index_html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("pptxgen.bundle.js", index_html)
        self.assertNotIn("qrcode.min.js", index_html)
        self.assertIn('src="src/core/lazy_vendor_loader.js', index_html)

        loader = (REPO_ROOT / "src" / "core" / "lazy_vendor_loader.js").read_text(encoding="utf-8")
        self.assertRegex(loader, re.compile(r'PPTX_SRI\s*=\s*"sha384-[A-Za-z0-9+/=]{64}"'))
        self.assertRegex(loader, re.compile(r'QRCODE_SRI\s*=\s*"sha384-[A-Za-z0-9+/=]{64}"'))
        self.assertIn('script.crossOrigin = "anonymous"', loader)
        self.assertIn('script.integrity = integrity', loader)

        app_js = (REPO_ROOT / "app.js").read_text(encoding="utf-8")
        self.assertIn("CortexVendorLoader.loadPptxGenJS()", app_js)
        self.assertIn("CortexVendorLoader.loadQRCode()", app_js)

    def test_font_awesome_sri_and_trimmed_google_fonts(self) -> None:
        fa_sri = "sha384-t1nt8BQoYMLFN5p42tRAtuAAFQaCQODekUVeKKZrEnEyp4H2R0RHFz0KWpmj7i8g"
        for page in ("index.html", "privacy.html", "terms.html", "thank-you.html", "404.html"):
            txt = (REPO_ROOT / page).read_text(encoding="utf-8")
            self.assertIn(fa_sri, txt, f"Missing Font Awesome SRI in {page}")
            self.assertIn('crossorigin="anonymous"', txt, f"Missing crossorigin in {page}")
            self.assertNotIn("Plus+Jakarta+Sans", txt, f"Untrimmed Google Font in {page}")
            self.assertIn("Inter:wght@400;600;700", txt, f"Expected trimmed Inter weights in {page}")
            self.assertIn('property="og:image" content="https://ai.ambulkar.com/og-image.jpg"', txt, page)
            self.assertIn('name="twitter:image" content="https://ai.ambulkar.com/og-image.jpg"', txt, page)

    def test_compressed_og_image_and_service_worker(self) -> None:
        og = REPO_ROOT / "og-image.jpg"
        self.assertTrue(og.exists(), "og-image.jpg must exist")
        self.assertLess(og.stat().st_size, 200_000, "og-image.jpg should be < 200 KB")
        self.assertEqual(_jpeg_size(og), (1200, 630))

        sw = (REPO_ROOT / "sw.js").read_text(encoding="utf-8")
        self.assertIn("cortex-pwa-v7.4.17", sw)
        for bypassed in ("'/api/'", "'/health'", "'/items/'", "'/scorecard'"):
            self.assertIn(bypassed, sw)


if __name__ == "__main__":
    unittest.main()
