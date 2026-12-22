"""Offline mocked unit tests for cortex_bot.py freshness, deduplication, and feed-health ($0.00)."""

from __future__ import annotations

import datetime
import email.utils
import json
import os
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

import cortex_bot


class _FakeResponse:
    def __init__(self, body: str, status: int = 200):
        self._body = body.encode("utf-8")
        self.status = status

    def read(self, amt: int = -1) -> bytes:
        return self._body if amt is None or amt < 0 else self._body[:amt]

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _rss_xml(items: list[tuple[str, str, datetime.datetime, str]]) -> str:
    rows = []
    for title, link, dt, desc in items:
        pub = email.utils.format_datetime(dt.astimezone(datetime.timezone.utc))
        rows.append(
            f"<item><title>{title}</title><link>{link}</link>"
            f"<pubDate>{pub}</pubDate><description>{desc}</description></item>"
        )
    return "<rss><channel>" + "".join(rows) + "</channel></rss>"


def _sec_atom_xml(entries: list[tuple[str, str, datetime.datetime]]) -> str:
    rows = []
    for title, link, dt in entries:
        iso = dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append(
            f"<entry><title>{title}</title><link href=\"{link}\"/>"
            f"<updated>{iso}</updated></entry>"
        )
    return '<feed xmlns="http://www.w3.org/2005/Atom">' + "".join(rows) + "</feed>"


class TestCortexBotFreshness(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
        self.fresh_dt = self.now - datetime.timedelta(hours=4)
        self.stale_dt = self.now - datetime.timedelta(days=10)

    def test_recency_cutoff_when_param_and_no_wikipedia_or_fake_metrics(self) -> None:
        requested_urls: list[str] = []
        posted_payloads: list[dict] = []

        def fake_urlopen(req, timeout=6):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            requested_urls.append(url)
            if "discord.example/webhook" in url:
                posted_payloads.append(json.loads(req.data.decode("utf-8")))
                return _FakeResponse("", status=204)
            if "news.google.com/rss/search" in url:
                return _FakeResponse(
                    _rss_xml([
                        ("Fresh Chip News", "https://example.com/fresh-1", self.fresh_dt, "New foundry update"),
                        ("Old Stale News", "https://example.com/stale-1", self.stale_dt, "Outdated report"),
                    ])
                )
            raise AssertionError(f"Unexpected network URL: {url}")

        with tempfile.TemporaryDirectory() as tmpdir, \
                patch.dict(os.environ, {"CORTEX_TAILSCALE_BASE_URL": ""}, clear=False), \
                patch("urllib.request.urlopen", side_effect=fake_urlopen):
            bot = cortex_bot.CortexAutonomousBotCLI(
                outdir=tmpdir,
                webhook_url="https://discord.example/webhook",
                max_age_hours=48,
            )
            brief = bot.synthesize_brief("Semiconductors", "CoWoS packaging HBM4")

        self.assertIsNotNone(brief)
        gn_urls = [u for u in requested_urls if "news.google.com" in u]
        self.assertTrue(gn_urls and "when%3A2d" in gn_urls[0])
        self.assertFalse(any("wikipedia.org" in u for u in requested_urls))

        self.assertEqual(len(brief["sources"]), 1)
        self.assertIn("Fresh Chip News", brief["sources"][0]["title"])
        self.assertIn("h ago", brief["sources"][0]["title"])
        self.assertEqual(brief["feed_health"]["stale_filtered"], 1)

        rendered = json.dumps(brief) + json.dumps(posted_payloads)
        for banned in ("+38.4%", "-42%", "50 Institutional", "127.0.0.1", "ai.ambulkar.com/?q="):
            self.assertNotIn(banned, rendered)

        embed = posted_payloads[0]["embeds"][0]
        self.assertEqual(embed["url"], "https://example.com/fresh-1")
        self.assertIn("Feeds OK: 1/1", embed["footer"]["text"])
        self.assertIn("Stale filtered: 1", embed["footer"]["text"])

    def test_empty_fresh_results_skip_wikipedia_fallback_and_send_heartbeat(self) -> None:
        requested_urls: list[str] = []
        posted_payloads: list[dict] = []

        def fake_urlopen(req, timeout=6):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            requested_urls.append(url)
            if "discord.example/webhook" in url:
                posted_payloads.append(json.loads(req.data.decode("utf-8")))
                return _FakeResponse("", status=204)
            if "news.google.com/rss/search" in url:
                return _FakeResponse(
                    _rss_xml([
                        ("Ancient Article", "https://example.com/old", self.stale_dt, "Way too old"),
                    ])
                )
            raise AssertionError(f"Unexpected network URL: {url}")

        with tempfile.TemporaryDirectory() as tmpdir, \
                patch.dict(os.environ, {"CORTEX_TAILSCALE_BASE_URL": ""}, clear=False), \
                patch("urllib.request.urlopen", side_effect=fake_urlopen):
            bot = cortex_bot.CortexAutonomousBotCLI(
                outdir=tmpdir,
                webhook_url="https://discord.example/webhook",
                max_age_hours=48,
                heartbeat=True,
            )
            results = bot.run_cycle([{"title": "Test Topic", "query": "test topic"}])

        self.assertEqual(results, [])
        self.assertFalse(any("wikipedia.org" in u for u in requested_urls))
        self.assertEqual(len(posted_payloads), 1)
        hb_embed = posted_payloads[0]["embeds"][0]
        self.assertIn("0 New Updates", hb_embed["title"])
        self.assertEqual(hb_embed["url"], "https://ai.ambulkar.com")
        self.assertIn("Stale filtered: 1", hb_embed["footer"]["text"])

    def test_smart_money_dedupe_and_feed_failure_audit(self) -> None:
        posted_payloads: list[dict] = []
        phase = {"num": 1}

        def fake_urlopen(req, timeout=6):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "discord.example/webhook" in url:
                posted_payloads.append(json.loads(req.data.decode("utf-8")))
                return _FakeResponse("", status=204)
            if "openinsider.com" in url:
                if phase["num"] == 1:
                    return _FakeResponse('<a href="/screener?s=AAA">AAA</a>')
                raise urllib.error.URLError("blocked")
            if "sec.gov/cgi-bin/browse-edgar" in url:
                entries = [("13F-HR Fund A", "https://www.sec.gov/filing/a", self.fresh_dt)]
                if phase["num"] == 3:
                    entries.append(("13F-HR Fund B", "https://www.sec.gov/filing/b", self.fresh_dt))
                entries.append(("13F-HR Stale Fund", "https://www.sec.gov/filing/old", self.stale_dt))
                return _FakeResponse(_sec_atom_xml(entries))
            if "federalreserve.gov/feeds/press_all.xml" in url:
                return _FakeResponse(
                    _rss_xml([
                        ("Fresh Fed Release", "https://www.federalreserve.gov/new/1", self.fresh_dt, "Policy update"),
                        ("Old Fed Release", "https://www.federalreserve.gov/old/1", self.stale_dt, "Old policy"),
                    ])
                )
            if "news.google.com/rss/search" in url:
                return _FakeResponse(_rss_xml([]))
            raise urllib.error.HTTPError(url, 403, "Forbidden", None, None)

        with tempfile.TemporaryDirectory() as tmpdir, \
                patch.dict(os.environ, {"CORTEX_TAILSCALE_BASE_URL": ""}, clear=False), \
                patch("urllib.request.urlopen", side_effect=fake_urlopen):
            bot = cortex_bot.CortexAutonomousBotCLI(
                outdir=tmpdir,
                webhook_url="https://discord.example/webhook",
                max_age_hours=48,
            )

            # Run 1: new ticker + filing A + fresh Fed post -> sends 1 alert
            b1 = bot.run_smart_money_radar()
            self.assertIsNotNone(b1)
            self.assertEqual(len(posted_payloads), 1)
            self.assertIn("AAA", json.dumps(b1))
            self.assertNotIn("Stale Fund", json.dumps(b1))
            self.assertIn("Failed:", posted_payloads[0]["embeds"][0]["footer"]["text"])

            # Run 2: no new items (and OpenInsider now fails) -> returns None, no duplicate webhook
            phase["num"] = 2
            b2 = bot.run_smart_money_radar()
            self.assertIsNone(b2)
            self.assertEqual(len(posted_payloads), 1)

            # Run 3: only Fund B is new -> sends alert with Fund B ONLY (not Fund A or Fed Release)
            phase["num"] = 3
            b3 = bot.run_smart_money_radar()
            self.assertIsNotNone(b3)
            self.assertEqual(len(posted_payloads), 2)
            b3_json = json.dumps(b3)
            self.assertIn("Fund B", b3_json)
            self.assertNotIn("Fund A", b3_json)
            self.assertNotIn("Fresh Fed Release", b3_json)
            self.assertIn("OpenInsider (URLError)", posted_payloads[1]["embeds"][0]["footer"]["text"])

    def test_embed_url_uses_tailscale_when_explicitly_set(self) -> None:
        with patch.dict(os.environ, {"CORTEX_TAILSCALE_BASE_URL": "https://machine.example.ts.net"}, clear=False):
            url = cortex_bot.CortexAutonomousBotCLI._resolve_embed_url(
                {"title": "T", "query": "Q", "sources": [{"url": "https://example.com/src"}]}
            )
            self.assertTrue(url.startswith("https://machine.example.ts.net/items/"))
        with patch.dict(os.environ, {"CORTEX_TAILSCALE_BASE_URL": ""}, clear=False):
            url = cortex_bot.CortexAutonomousBotCLI._resolve_embed_url(
                {"title": "T", "query": "Q", "sources": [{"url": "https://example.com/src"}]}
            )
            self.assertEqual(url, "https://example.com/src")
            fallback = cortex_bot.CortexAutonomousBotCLI._resolve_embed_url(
                {"title": "T", "query": "Q", "sources": []}
            )
            self.assertEqual(fallback, "https://ai.ambulkar.com")

    def test_line_safe_discord_truncation_and_webhook_failure_retries(self) -> None:
        posted_payloads: list[dict] = []
        fail_webhook = {"flag": True}

        def fake_urlopen(req, timeout=6):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "discord.example/webhook" in url:
                if fail_webhook["flag"]:
                    raise urllib.error.URLError("discord 503")
                posted_payloads.append(json.loads(req.data.decode("utf-8")))
                return _FakeResponse("", status=204)
            if "news.google.com/rss/search" in url:
                long_slug = "a" * 280
                items = [
                    (f"Headline {i} " + ("x" * 60), f"https://news.google.com/rss/articles/{i}_{long_slug}", self.fresh_dt, "desc")
                    for i in range(5)
                ]
                return _FakeResponse(_rss_xml(items))
            raise AssertionError(f"Unexpected URL: {url}")

        with tempfile.TemporaryDirectory() as tmpdir, \
                patch.dict(os.environ, {"CORTEX_TAILSCALE_BASE_URL": ""}, clear=False), \
                patch("urllib.request.urlopen", side_effect=fake_urlopen):
            bot = cortex_bot.CortexAutonomousBotCLI(
                outdir=tmpdir,
                webhook_url="https://discord.example/webhook",
                max_age_hours=48,
            )
            # First attempt: webhook fails -> items must NOT be marked seen
            b1 = bot.synthesize_brief("Long URLs", "long urls")
            self.assertIsNotNone(b1)
            self.assertEqual(bot.state["seen_urls"], {})

            # Second attempt: webhook succeeds -> items are retried and links are never sliced mid-URL
            fail_webhook["flag"] = False
            b2 = bot.synthesize_brief("Long URLs", "long urls")
            self.assertIsNotNone(b2)
            self.assertEqual(len(posted_payloads), 1)
            field_val = posted_payloads[0]["embeds"][0]["fields"][0]["value"]
            self.assertLessEqual(len(field_val), 1024)
            for line in field_val.splitlines():
                self.assertTrue(line.endswith(")"), f"Link truncated mid-URL: {line}")
            self.assertTrue(len(bot.state["seen_urls"]) > 0)

    def test_malformed_xml_and_readable_rss_failure_labels(self) -> None:
        def fake_urlopen(req, timeout=6):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "openinsider.com" in url:
                return _FakeResponse("")
            if "sec.gov/cgi-bin/browse-edgar" in url:
                return _FakeResponse("<broken><unclosed")
            raise urllib.error.URLError("timeout")

        with tempfile.TemporaryDirectory() as tmpdir, \
                patch("urllib.request.urlopen", side_effect=fake_urlopen):
            bot = cortex_bot.CortexAutonomousBotCLI(outdir=tmpdir, max_age_hours=48)
            signals = bot.fetch_live_insider_and_edgar_signals()

        failed = signals["feed_health"]["failed"]
        self.assertTrue(any("SEC EDGAR (ParseError)" in f for f in failed), failed)
        self.assertTrue(any("Of Dollars And Data" in f for f in failed), failed)
        self.assertTrue(any("A Wealth of Common Sense" in f for f in failed), failed)
        self.assertFalse(any(f.startswith(("A (", "Of (", "Our (")) for f in failed), failed)

    def test_run_cycle_bundles_all_monitors_into_one_discord_message_and_retries_on_failure(self) -> None:
        posted_payloads: list[dict] = []
        fail_webhook = {"flag": True}

        def fake_urlopen(req, timeout=6):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "discord.example/webhook" in url:
                if fail_webhook["flag"]:
                    raise urllib.error.URLError("discord 503")
                posted_payloads.append(json.loads(req.data.decode("utf-8")))
                return _FakeResponse("", status=204)
            if "oaktreecapital.example/memos" in url:
                return _FakeResponse("<html><body><p>New investor memo published for Q4 2026 review cycle.</p></body></html>")
            if "openinsider.com" in url:
                return _FakeResponse('<a href="/screener?s=XYZ">XYZ</a>')
            if "sec.gov/cgi-bin/browse-edgar" in url:
                return _FakeResponse(_sec_atom_xml([("13F-HR Fund X", "https://www.sec.gov/filing/x", self.fresh_dt)]))
            if "news.google.com/rss/search" in url:
                if "ai%20agents" in url.lower():
                    return _FakeResponse(_rss_xml([("AI Launch", "https://example.com/ai-1", self.fresh_dt, "New model")]))
                if "solid-state" in url.lower():
                    return _FakeResponse(_rss_xml([("Battery Plant", "https://example.com/bat-1", self.fresh_dt, "Gigafactory")]))
                if "oaktree" in url.lower():
                    return _FakeResponse(_rss_xml([]))
                return _FakeResponse(_rss_xml([("Macro Update", "https://example.com/macro-1", self.fresh_dt, "Yields")]))
            return _FakeResponse(_rss_xml([]))

        page_monitors = [{"name": "Oaktree Memos", "url": "https://oaktreecapital.example/memos", "query": "oaktree"}]
        topics = [
            cortex_bot.DEFAULT_PRESETS["smart_money_50"],
            {"title": "AI Agents", "query": "ai agents"},
            {"title": "Solid-State Batteries", "query": "solid-state"},
        ]

        with tempfile.TemporaryDirectory() as tmpdir, \
                patch.dict(os.environ, {"CORTEX_TAILSCALE_BASE_URL": ""}, clear=False), \
                patch("urllib.request.urlopen", side_effect=fake_urlopen):
            bot = cortex_bot.CortexAutonomousBotCLI(
                outdir=tmpdir,
                webhook_url="https://discord.example/webhook",
                max_age_hours=48,
                heartbeat=True,
                bundled=True,
            )

            # Run 1: webhook fails -> 0 sent, NO state (incl. page_snapshots/topic_hashes) committed to memory or disk
            r1 = bot.run_cycle(topics, page_monitors=page_monitors)
            self.assertEqual(len(r1), 4)
            self.assertEqual(len(posted_payloads), 0)
            self.assertEqual(bot.state["seen_urls"], {})
            self.assertEqual(bot.state["seen_insider_tickers"], {})
            self.assertEqual(bot.state["topic_hashes"], {})
            self.assertEqual(bot.state["page_snapshots"], {})
            self.assertFalse(os.path.exists(os.path.join(tmpdir, "monitor_state.json")))
            self.assertFalse(any("_pending_state" in b for b in r1))
            for fn in os.listdir(tmpdir):
                if fn.startswith("brief_") and fn.endswith(".json"):
                    with open(os.path.join(tmpdir, fn), "r", encoding="utf-8") as f:
                        self.assertNotIn("_pending_state", f.read())

            # Run 2: webhook succeeds -> EXACTLY 1 bundled Discord message for all 4 monitors
            fail_webhook["flag"] = False
            r2 = bot.run_cycle(topics, page_monitors=page_monitors)
            self.assertEqual(len(r2), 4)
            self.assertEqual(len(posted_payloads), 1)
            self.assertEqual(len(posted_payloads[0]["embeds"]), 1)
            embed = posted_payloads[0]["embeds"][0]
            self.assertIn("Cortex Daily Digest", embed["title"])
            self.assertEqual(len(embed["fields"]), 4)
            self.assertLessEqual(len(embed["footer"]["text"]), 2048)
            self.assertIn("Feeds OK:", embed["footer"]["text"])
            total_chars = (
                len(embed["title"])
                + len(embed["description"])
                + len(embed["footer"]["text"])
                + sum(len(f["name"]) + len(f["value"]) for f in embed["fields"])
            )
            self.assertLessEqual(total_chars, 5500)
            for f in embed["fields"]:
                self.assertLessEqual(len(f["value"]), 1024)
                for line in f["value"].splitlines():
                    if line.startswith("• ["):
                        self.assertTrue(line.endswith(")"), f"Broken link in bundled field: {line}")
            self.assertIn("XYZ", bot.state["seen_insider_tickers"])
            self.assertIn("https://example.com/ai-1", bot.state["seen_urls"])
            self.assertIn("AI Agents", bot.state["topic_hashes"])
            self.assertIn("https://oaktreecapital.example/memos", bot.state["page_snapshots"])
            self.assertTrue(os.path.exists(os.path.join(tmpdir, "monitor_state.json")))

            # Run 3: no new updates -> 1 compact heartbeat message
            r3 = bot.run_cycle(topics, page_monitors=page_monitors)
            self.assertEqual(len(r3), 0)
            self.assertEqual(len(posted_payloads), 2)
            self.assertIn("0 New Updates", posted_payloads[1]["embeds"][0]["title"])

    def test_digest_formatting_strips_tooltip_js_preserves_age_dedupes_prefix_and_uses_et_date(self) -> None:
        # 1. HTMLParser text extraction strips script/style and inline tooltip attributes
        raw_html = (
            "<html><head><style>.tip{color:red}</style>"
            "<script>var x = 'onmouseover=Tip(1)';</script></head><body><table>"
            "<tr><td><a onmouseover=\"Tip('<b>BPRE</b>', DELAY, 1)\" onmouseout=\"UnTip()\">BPRE</a></td>"
            "<td>Bluerock Private Real Estate Fund</td></tr>"
            "<tr><td><a onmouseover=\"Tip('<b>CRH</b>', DELAY, 1)\" onmouseout=\"UnTip()\">CRH</a></td>"
            "<td>CRH plc Ordinary Shares Filing Update</td></tr>"
            "</table></body></html>"
        )
        lines = cortex_bot.CortexAutonomousBotCLI._extract_clean_lines(raw_html)
        self.assertTrue(lines, "Expected extracted visible lines")
        joined = "\n".join(lines)
        self.assertIn("BPRE", joined)
        self.assertIn("Bluerock Private Real Estate Fund", joined)
        for bad in ("onmouseout", "onmouseover", "UnTip", "DELAY", ">"):
            self.assertNotIn(bad, joined)

        # Also drop any residual line containing tooltip JS even without HTML tags
        noisy_lines = cortex_bot.CortexAutonomousBotCLI._extract_clean_lines(
            "<p>Normal clean line that is long enough to keep.</p>"
            "<p>Residual ', DELAY, 1)\" onmouseout=\"UnTip()\">BPRE text line</p>"
        )
        self.assertEqual(len(noisy_lines), 1)
        self.assertIn("Normal clean line", noisy_lines[0])

        # 2. Deduplicated, clean source prefixes
        self.assertEqual(
            cortex_bot._format_source_title("SEC 13F-HR", "13F-HR - Invst, LLC (0001867587) (Filer)", "12h ago"),
            "SEC 13F-HR: Invst, LLC (0001867587) (Filer) (12h ago)",
        )
        self.assertEqual(
            cortex_bot._format_source_title("SEC 13F-HR", "13F-HR/A - Example Fund", "2h ago"),
            "SEC 13F-HR/A: Example Fund (2h ago)",
        )
        self.assertEqual(
            cortex_bot._format_source_title(
                "Federal Reserve Policy",
                "Federal Reserve Board announces capital requirement",
                "8h ago",
            ),
            "Federal Reserve Board announces capital requirement (8h ago)",
        )
        self.assertEqual(
            cortex_bot._format_source_title(
                "European Central Bank",
                "ECB updates macroprudential policy strategy",
                "5h ago",
            ),
            "ECB updates macroprudential policy strategy (5h ago)",
        )

        # 3. Word-safe Discord link truncation preserving (Xh ago)
        long_ecb = "ECB updates macroprudential policy strategy for banking sector focusing on build-up of resilience across Europe (12h ago)"
        label = cortex_bot._format_discord_link_label(long_ecb, 72)
        self.assertLessEqual(len(label), 72)
        self.assertTrue(label.endswith("… (12h ago)"), label)
        prefix_without_suffix = label[: -len("… (12h ago)")]
        last_word = prefix_without_suffix.split()[-1]
        self.assertIn(last_word, long_ecb.split(), f"Truncated mid-word: {label}")

        long_fed = "Federal Reserve Board announces that its additional capital requirement for the largest banking organizations remains unchanged (6h ago)"
        fed_label = cortex_bot._format_discord_link_label(long_fed, 68)
        self.assertLessEqual(len(fed_label), 68)
        self.assertTrue(fed_label.endswith("… (6h ago)"), fed_label)
        self.assertIn(fed_label[: -len("… (6h ago)")].split()[-1], long_fed.split())

        # 4. US Eastern (ET) dates in title and footer (winter EST + summer EDT)
        winter_utc = datetime.datetime(2026, 12, 22, 2, 46, tzinfo=datetime.timezone.utc)
        summer_utc = datetime.datetime(2026, 7, 15, 2, 30, tzinfo=datetime.timezone.utc)
        self.assertEqual(cortex_bot._to_et(winter_utc).strftime("%Y-%m-%d"), "2026-12-21")
        self.assertEqual(cortex_bot._format_et_stamp(winter_utc), "2026-12-21 9:46 PM EST")
        self.assertEqual(cortex_bot._to_et(summer_utc).strftime("%Y-%m-%d"), "2026-07-14")
        self.assertIn("EDT", cortex_bot._format_et_stamp(summer_utc))
        self.assertTrue(cortex_bot._format_et_stamp(summer_utc).startswith("2026-07-14 10:30 PM "))

        posted_payloads: list[dict] = []

        def fake_urlopen(req, timeout=8):
            posted_payloads.append(json.loads(req.data.decode("utf-8")))
            return _FakeResponse("", status=204)

        sample_results = [
            {
                "title": "Institutional Filings, Insiders & Central Bank Radar",
                "query": "radar",
                "executiveThesis": "1 new item",
                "pillars": [],
                "sources": [{"title": long_ecb, "url": "https://www.ecb.europa.eu/press/pr/date/2026/html/test.en.html"}],
            }
        ]
        with tempfile.TemporaryDirectory() as tmpdir, \
                patch.dict(os.environ, {"CORTEX_TAILSCALE_BASE_URL": ""}, clear=False), \
                patch("cortex_bot._utc_now", return_value=winter_utc), \
                patch("urllib.request.urlopen", side_effect=fake_urlopen):
            bot = cortex_bot.CortexAutonomousBotCLI(
                outdir=tmpdir,
                webhook_url="https://discord.example/webhook",
                max_age_hours=48,
                bundled=True,
            )
            ok = bot.dispatch_bundled_digest(sample_results, {"ok": 18, "total": 18, "failed": [], "stale_filtered": 48})
        self.assertTrue(ok)
        embed = posted_payloads[0]["embeds"][0]
        self.assertEqual(embed["title"], "Cortex Daily Digest • 2026-12-21")
        self.assertIn("2026-12-21 9:46 PM EST", embed["footer"]["text"])
        self.assertIn("… (12h ago)", embed["fields"][0]["value"])


if __name__ == "__main__":
    unittest.main()
