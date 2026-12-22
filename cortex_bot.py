#!/usr/bin/env python3
"""
Cortex Daily Watchdog, Webpage Diff & Institutional Radar (CLI Runner)
Continuous, freshness-verified market, technology, macro, and webpage-diff tracker.
Features:
  1. Strict recency cutoff (default 48h via --max-age-hours) with publish-age labels.
  2. Stateful deduplication memory (briefs/monitor_state.json) across topics, page diffs,
     OpenInsider tickers, SEC 13F-HR filings, and institutional RSS feeds.
  3. Zero hardcoded boilerplate or synthetic metrics — only real fetched signals & diffs.
  4. Transparent feed-health audit line in every Discord embed footer + 0-update heartbeat.
Zero external dependencies (pure Python 3 standard library).
"""

import argparse
import datetime
import difflib
import email.utils
import hashlib
import html
from html.parser import HTMLParser
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

try:
    from zoneinfo import ZoneInfo
    _ET_ZONE = ZoneInfo("America/New_York")
except Exception:
    _ET_ZONE = None

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

DEFAULT_MAX_AGE_HOURS = 48

DEFAULT_PRESETS = {
    "smart_money_50": {
        "title": "Institutional Filings, Insiders & Central Bank Radar",
        "query": "SEC 13F institutional filings Form 4 insider buying central bank gold reserves Treasury yields",
        "desk": "finance",
        "category": "smart_money",
        "goal": "Surface newly detected Form 4 cluster buys, SEC 13F-HR filings, central bank updates, and fresh macro headlines."
    },
    "ai_compute": {
        "title": "AI Compute & Commodity Markets",
        "query": "AI compute hyperscaler capex GPU clusters datacenter power",
        "desk": "finance",
        "category": "tech_commodity",
        "goal": "Track hyperscaler CapEx revisions, GPU cluster supply, and power grid bottlenecks."
    },
    "semiconductors": {
        "title": "Frontier Semiconductor & Advanced Packaging",
        "query": "CoWoS packaging HBM3e HBM4 memory supply 2nm foundry",
        "desk": "web",
        "category": "semiconductors",
        "goal": "Report foundry yield milestones, HBM supply commitments, and wafer pricing changes."
    },
    "macro_finance": {
        "title": "Global Macro & Liquidity Indicators",
        "query": "US Treasury yield FOMC monetary policy Gold spot liquidity",
        "desk": "finance",
        "category": "macro_finance",
        "goal": "Identify central bank rate shifts, sovereign bond stress, and hard-asset reserve flows."
    },
    "frontier_ai": {
        "title": "Autonomous AI Agents & Reasoning Architecture",
        "query": "Autonomous AI agents test-time compute reasoning benchmarks",
        "desk": "academic",
        "category": "ai_architecture",
        "goal": "Surface peer-reviewed reasoning architectures and production agent benchmarks."
    }
}

# Reference Directory (used by --list-50; automated daily radar fetches the 9 live feeds + Google News below)
INSTITUTIONAL_50_SOURCES = [
    (1, "Dataroma", "https://www.dataroma.com/m/home.php", "insider_13f", "Superinvestor 13F portfolios & consensus buys"),
    (2, "WhaleWisdom", "https://whalewisdom.com/", "insider_13f", "Quarterly hedge fund 13F trades"),
    (3, "Capitol Trades", "https://www.capitoltrades.com/trades", "insider_13f", "US politician asset transactions"),
    (4, "OpenInsider", "http://openinsider.com/latest-cluster-buys", "insider_13f", "Executive Form 4 cluster buys & sales"),
    (5, "13f.info", "https://13f.info/", "insider_13f", "Readable institutional 13F filings"),
    (6, "SEC EDGAR", "https://www.sec.gov/edgar/searchedgar/companysearch", "insider_13f", "Official 10-K, 10-Q, 8-K, 13F & Form 4 filings"),
    (7, "Berkshire Hathaway", "https://www.berkshirehathaway.com/letters/letters.html", "letters_memos", "Shareholder letters since 1977"),
    (8, "Buffett Archive", "https://buffett.cnbc.com/", "letters_memos", "Annual meeting Q&A archive"),
    (9, "Oaktree Capital", "https://www.oaktreecapital.com/insights/memos", "letters_memos", "Howard Marks credit & risk cycle memos"),
    (10, "Bridgewater", "https://www.bridgewater.com/research-and-insights", "letters_memos", "Global macro & debt cycle research"),
    (11, "Principles", "https://www.principles.com/", "letters_memos", "Economic machine & cycle frameworks"),
    (12, "GMO", "https://www.gmo.com/americas/research-library/", "letters_memos", "Jeremy Grantham 7-year asset class forecasts"),
    (13, "AQR Capital", "https://www.aqr.com/Insights/Research", "letters_memos", "Quantitative factor & momentum research"),
    (14, "Damodaran Data", "https://pages.stern.nyu.edu/~adamodar/", "valuation", "Global ERP, WACC & country risk datasets"),
    (15, "Musings on Markets", "https://aswathdamodaran.blogspot.com/", "commentary", "Aswath Damodaran valuation blog"),
    (16, "Collaborative Fund", "https://collabfund.com/blog/", "commentary", "Morgan Housel behavioral finance essays"),
    (17, "Farnam Street", "https://fs.blog/blog/", "commentary", "Mental models for decision-making"),
    (18, "J.P. Morgan Guide", "https://am.jpmorgan.com/us/en/asset-management/adv/insights/market-insights/guide-to-the-markets/", "letters_memos", "Quarterly global Guide to the Markets"),
    (19, "ARK Invest Research", "https://www.ark-invest.com/research", "insider_13f", "Thematic innovation research & active trades"),
    (20, "a16z", "https://a16z.com/news-content/", "letters_memos", "Venture capital & frontier tech theses"),
    (21, "CSInvesting", "https://csinvesting.org/", "commentary", "Deep-value capital cycle lecture archive"),
    (22, "Columbia Value Investing", "https://business.columbia.edu/heilbrunn", "commentary", "Graham & Dodd value investing archive"),
    (23, "FRED (St. Louis Fed)", "https://fred.stlouisfed.org/", "macro", "Global economic, liquidity & yield time series"),
    (24, "Federal Reserve", "https://www.federalreserve.gov/newsevents.htm", "macro", "FOMC rate decisions & monetary statements"),
    (25, "European Central Bank", "https://www.ecb.europa.eu/press/html/index.en.html", "macro", "ECB policy & Eurozone sovereign data"),
    (26, "BIS", "https://www.bis.org/", "macro", "Central bank of central banks credit & gold reports"),
    (27, "Trading Economics", "https://tradingeconomics.com/", "macro", "196-country macro, FX & commodity indicators"),
    (28, "Macrotrends", "https://www.macrotrends.net/", "valuation", "100-year commodity, yield & equity ratios"),
    (29, "Stock Analysis", "https://stockanalysis.com/", "valuation", "Company financials & ETF holdings"),
    (30, "CompaniesMarketCap", "https://companiesmarketcap.com/", "valuation", "Global market cap rankings across asset classes"),
    (31, "Finviz", "https://finviz.com/map.ashx", "valuation", "Global heatmaps, futures, FX & insider screener"),
    (32, "Portfolio Visualizer", "https://www.portfoliovisualizer.com/", "valuation", "Multi-asset Sharpe & drawdown backtesting"),
    (33, "TradingView", "https://www.tradingview.com/markets/", "valuation", "World indices, bonds, commodities & FX charts"),
    (34, "Koyfin", "https://www.koyfin.com/", "valuation", "Institutional macro & valuation screener"),
    (35, "AnnualReports.com", "https://www.annualreports.com/", "valuation", "Corporate annual report & 10-K archive"),
    (36, "Investor.gov", "https://www.investor.gov/", "commentary", "SEC investor protection & filing guides"),
    (37, "Bogleheads Wiki", "https://www.bogleheads.org/wiki/Main_Page", "commentary", "Global asset allocation & indexing wiki"),
    (38, "Investopedia", "https://www.investopedia.com/", "commentary", "Financial & derivatives reference"),
    (39, "CFI", "https://corporatefinanceinstitute.com/resources/", "commentary", "Financial modeling & credit guides"),
    (40, "CFA Institute", "https://rpc.cfainstitute.org/", "commentary", "Institutional capital markets research"),
    (41, "Morningstar", "https://www.morningstar.com/", "valuation", "Moat ratings, fair value & fund flows"),
    (42, "Simply Wall St", "https://simplywall.st/", "valuation", "Visual balance-sheet & insider ownership checks"),
    (43, "Value Investors Club", "https://www.valueinvestorsclub.com/", "insider_13f", "Vetted institutional long/short theses"),
    (44, "ETFdb", "https://etfdb.com/", "valuation", "Global ETF inflows across commodities, bonds & EM"),
    (45, "Curvo", "https://curvo.eu/backtest/en", "valuation", "European & global fund backtesting"),
    (46, "Of Dollars And Data", "https://ofdollarsanddata.com/", "commentary", "Empirical multi-asset wealth studies"),
    (47, "A Wealth of Common Sense", "https://awealthofcommonsense.com/", "commentary", "Historical market cycle & bond analytics"),
    (48, "The Irrelevant Investor", "https://www.theirrelevantinvestor.com/", "commentary", "Institutional flow & market structure notes"),
    (49, "Visual Capitalist", "https://www.visualcapitalist.com/", "commentary", "Global commodities, debt & trade visualizations"),
    (50, "Our Finite World", "https://ourfiniteworld.com/", "macro", "Global energy, physical resources & debt limits")
]

LIVE_INSTITUTIONAL_RSS_FEEDS = [
    ("Federal Reserve Policy", "https://www.federalreserve.gov/feeds/press_all.xml"),
    ("European Central Bank", "https://www.ecb.europa.eu/rss/press.html"),
    ("Damodaran Valuation Blog", "https://aswathdamodaran.blogspot.com/feeds/posts/default?alt=rss"),
    ("A Wealth of Common Sense", "https://awealthofcommonsense.com/feed/"),
    ("Of Dollars And Data", "https://ofdollarsanddata.com/feed/"),
    ("Our Finite World (Energy/Macro)", "https://ourfiniteworld.com/feed/"),
    ("Visual Capitalist Markets", "https://www.visualcapitalist.com/feed/")
]


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _nth_sunday_utc(year: int, month: int, n: int, hour: int) -> datetime.datetime:
    first = datetime.date(year, month, 1)
    offset = (6 - first.weekday()) % 7
    day = first + datetime.timedelta(days=offset + (n - 1) * 7)
    return datetime.datetime(day.year, day.month, day.day, hour, 0, tzinfo=datetime.timezone.utc)


def _to_et(dt_utc: datetime.datetime) -> datetime.datetime:
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=datetime.timezone.utc)
    else:
        dt_utc = dt_utc.astimezone(datetime.timezone.utc)
    if _ET_ZONE is not None:
        return dt_utc.astimezone(_ET_ZONE)
    dst_start = _nth_sunday_utc(dt_utc.year, 3, 2, 7)  # 2nd Sun Mar 02:00 EST (07:00 UTC)
    dst_end = _nth_sunday_utc(dt_utc.year, 11, 1, 6)   # 1st Sun Nov 02:00 EDT (06:00 UTC)
    if dst_start <= dt_utc < dst_end:
        return dt_utc.astimezone(datetime.timezone(datetime.timedelta(hours=-4), "EDT"))
    return dt_utc.astimezone(datetime.timezone(datetime.timedelta(hours=-5), "EST"))


def _format_et_stamp(dt_utc: datetime.datetime) -> str:
    et = _to_et(dt_utc)
    hour_12 = et.strftime("%I:%M %p").lstrip("0")
    tz_label = et.tzname() or "ET"
    return f"{et.strftime('%Y-%m-%d')} {hour_12} {tz_label}"


class _VisibleTextHTMLParser(HTMLParser):
    """Stdlib HTMLParser extracting visible text while ignoring attributes, scripts, and styles."""

    _SKIP_TAGS = {"script", "style", "noscript", "template", "svg"}
    _BLOCK_TAGS = {
        "p", "div", "tr", "li", "br", "h1", "h2", "h3", "h4", "h5", "h6",
        "section", "article", "header", "footer", "dt", "dd", "blockquote", "pre",
    }
    _CELL_TAGS = {"td", "th"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0:
            if t in self._BLOCK_TAGS:
                self.parts.append("\n")
            elif t in self._CELL_TAGS:
                self.parts.append(" ")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif self._skip_depth == 0:
            if t in self._BLOCK_TAGS:
                self.parts.append("\n")
            elif t in self._CELL_TAGS:
                self.parts.append(" ")

    def handle_data(self, data):
        if self._skip_depth == 0 and data:
            self.parts.append(data)

    def get_text(self) -> str:
        return "".join(self.parts)


_FEED_SHORT_LABELS = {
    "Federal Reserve Policy": "Fed",
    "European Central Bank": "ECB",
    "Damodaran Valuation Blog": "Damodaran",
    "A Wealth of Common Sense": "Wealth of Common Sense",
    "Of Dollars And Data": "Of Dollars & Data",
    "Our Finite World (Energy/Macro)": "Our Finite World",
    "Visual Capitalist Markets": "Visual Capitalist",
}


def _format_source_title(source_label: str, raw_title: str, age: str) -> str:
    clean_title = re.sub(r"\s+", " ", (raw_title or "")).strip()
    age_suffix = f" ({age})" if age else ""
    if source_label == "SEC 13F-HR":
        m = re.match(r"^13F-HR(?P<amend>/A)?\s*[-–—:]?\s*", clean_title, re.IGNORECASE)
        if m:
            label = "SEC 13F-HR/A" if m.group("amend") else "SEC 13F-HR"
            body = clean_title[m.end():].strip()
            if body:
                return f"{label}: {body}{age_suffix}"
        return f"SEC 13F-HR: {clean_title}{age_suffix}" if clean_title else f"SEC 13F-HR{age_suffix}"

    short_label = _FEED_SHORT_LABELS.get(source_label, (source_label or "").strip())
    low_title = clean_title.lower()
    if short_label == "Fed":
        if low_title.startswith(("federal reserve", "fomc")):
            return f"{clean_title}{age_suffix}"
        return f"Fed: {clean_title}{age_suffix}"
    if short_label == "ECB":
        if low_title.startswith(("ecb", "european central bank")):
            return f"{clean_title}{age_suffix}"
        return f"ECB: {clean_title}{age_suffix}"
    if not short_label or low_title.startswith(short_label.lower()):
        return f"{clean_title}{age_suffix}"
    return f"{short_label}: {clean_title}{age_suffix}"


def _truncate_word_safe(text: str, max_len: int) -> str:
    clean = re.sub(r"\s+", " ", (text or "")).strip()
    if len(clean) <= max_len:
        return clean
    if max_len <= 1:
        return clean[:max(0, max_len)]
    avail = max_len - 1
    cut = clean[:avail]
    if not clean[avail].isspace() and " " in cut:
        word_cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-–—")
        if len(word_cut) >= max(8, avail // 2):
            return word_cut + "…"
    return cut.rstrip(" ,;:-–—") + "…"


def _format_discord_link_label(title: str, max_len: int) -> str:
    cleaned = str(title or "Source")
    for ch in ("\r", "\n", "[", "]"):
        cleaned = cleaned.replace(ch, " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return "Source"
    m = re.search(r"\s*(\((?:\d+[mhd]\s+ago|date unknown)\))\s*$", cleaned)
    if m:
        body = cleaned[:m.start()].strip()
        suffix = f" {m.group(1)}"
    else:
        body = cleaned
        suffix = ""
    if len(body) + len(suffix) <= max_len:
        return f"{body}{suffix}"
    avail = max_len - len(suffix) - 1
    if avail < 12:
        return _truncate_word_safe(cleaned, max_len)
    cut = body[:avail]
    if len(body) > avail and not body[avail].isspace() and " " in cut:
        word_cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-–—")
        truncated = word_cut if len(word_cut) >= max(8, avail // 2) else cut.rstrip(" ,;:-–—")
    else:
        truncated = cut.rstrip(" ,;:-–—")
    return f"{truncated}…{suffix}"


def _parse_published_dt(raw_str: str):
    """Parse RFC-2822 (RSS pubDate) or ISO-8601 (Atom updated/published) into UTC datetime."""
    text = (raw_str or "").strip()
    if not text:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(text)
        if dt is not None:
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.astimezone(datetime.timezone.utc)
    except Exception:
        pass
    try:
        iso = text[:-1] + "+00:00" if text.endswith("Z") else text
        dt = datetime.datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except Exception:
        return None


def _format_age(dt, now_utc=None) -> str:
    if dt is None:
        return "date unknown"
    now = now_utc or _utc_now()
    seconds = max(0, int((now - dt).total_seconds()))
    if seconds < 3600:
        mins = max(1, seconds // 60)
        return f"{mins}m ago"
    if seconds < 86400:
        return f"{seconds // 3600}h ago"
    days = seconds // 86400
    return f"{days}d ago"


def _empty_health() -> dict:
    return {"ok": 0, "total": 0, "failed": [], "stale_filtered": 0}


def _merge_health(target: dict, delta: dict) -> None:
    target["ok"] += int(delta.get("ok", 0))
    target["total"] += int(delta.get("total", 0))
    target["stale_filtered"] += int(delta.get("stale_filtered", 0))
    target["failed"].extend(delta.get("failed", []))


def _format_health_line(health: dict) -> str:
    ok = int(health.get("ok", 0))
    total = int(health.get("total", 0))
    stale = int(health.get("stale_filtered", 0))
    failed = health.get("failed", [])
    parts = [f"Feeds OK: {ok}/{total}", f"Stale filtered: {stale}"]
    if failed:
        shown = ", ".join(failed[:3])
        if len(failed) > 3:
            shown += f" (+{len(failed) - 3})"
        parts.append(f"Failed: {shown}")
    return " | ".join(parts)


class CortexAutonomousBotCLI:
    def __init__(
        self,
        outdir="briefs",
        webhook_url=None,
        dedupe=True,
        force=False,
        max_age_hours=DEFAULT_MAX_AGE_HOURS,
        heartbeat=True,
        bundled=True,
    ):
        self.outdir = outdir
        self.webhook_url = webhook_url
        self.dedupe = dedupe
        self.force = force
        self.max_age_hours = max(1, int(max_age_hours or DEFAULT_MAX_AGE_HOURS))
        self.heartbeat = bool(heartbeat)
        self.bundled = bool(bundled)
        os.makedirs(self.outdir, exist_ok=True)
        self.state_path = os.path.join(self.outdir, "monitor_state.json")
        self.state = self._load_state()
        self._cycle_health = None

    def _load_state(self):
        if os.path.exists(self.state_path):
            try:
                with open(self.state_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    data.setdefault("seen_urls", {})
                    data.setdefault("seen_insider_tickers", {})
                    data.setdefault("topic_hashes", {})
                    data.setdefault("page_snapshots", {})
                    return data
            except Exception:
                pass
        return {
            "seen_urls": {},
            "seen_insider_tickers": {},
            "topic_hashes": {},
            "page_snapshots": {},
        }

    def _save_state(self):
        try:
            with open(self.state_path, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=2)
        except Exception as e:
            self.log("warn", f"Could not persist monitor state: {e}")

    def log(self, level, msg):
        now = _utc_now().strftime("%Y-%m-%d %H:%M:%S UTC")
        print(f"[{now}] [{level.upper()}] {msg}")

    def _record_health(self, delta: dict) -> None:
        if self._cycle_health is not None:
            _merge_health(self._cycle_health, delta)

    def _is_fresh(self, dt, now_utc) -> bool:
        if dt is None:
            return True
        return (now_utc - dt).total_seconds() <= self.max_age_hours * 3600

    @staticmethod
    def _hash_text(text: str) -> str:
        normalized = re.sub(r"\s+", " ", (text or "").strip())
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def _extract_clean_lines(raw_html: str, max_lines: int = 120) -> list:
        cleaned = re.sub(r"<script[\s\S]*?</script>", " ", raw_html, flags=re.IGNORECASE)
        cleaned = re.sub(r"<style[\s\S]*?</style>", " ", cleaned, flags=re.IGNORECASE)
        try:
            parser = _VisibleTextHTMLParser()
            parser.feed(cleaned)
            parser.close()
            visible_text = parser.get_text()
        except Exception:
            visible_text = html.unescape(re.sub(r"<[^>]+>", "\n", cleaned))
        lines = []
        for raw_line in visible_text.splitlines():
            line = re.sub(r"\s+", " ", raw_line).strip()
            if len(line) < 24 or line.startswith(("©", "Cookie", "Accept all")):
                continue
            if re.search(r"onmouse(?:over|out)\s*=|UnTip\s*\(|DELAY,\s*\d", line, re.IGNORECASE):
                continue
            lines.append(line)
            if len(lines) >= max_lines:
                break
        return lines

    @staticmethod
    def _matches_goal(text: str, goal: str) -> bool:
        if not goal or not goal.strip():
            return True
        stop = {"only", "report", "surface", "track", "when", "with", "from", "that", "this", "changes", "updates", "new"}
        terms = [w for w in re.findall(r"[a-z0-9]{4,}", goal.lower()) if w not in stop]
        if not terms:
            return True
        hay = (text or "").lower()
        return any(t in hay for t in terms)

    @staticmethod
    def _sec_user_agent() -> str:
        contact = (os.environ.get("SEC_USER_AGENT_EMAIL") or "").strip()
        if contact:
            return f"CortexResearchDesk/7.4 ({contact})"
        return "CortexResearchDesk/7.4 (+https://ai.ambulkar.com)"

    @staticmethod
    def _resolve_embed_url(brief_data: dict) -> str:
        explicit_base = (os.environ.get("CORTEX_TAILSCALE_BASE_URL") or "").strip().rstrip("/")
        if explicit_base:
            item_id = brief_data.get("item_id") or hashlib.sha256(
                (brief_data.get("query") or brief_data.get("title", "")).encode("utf-8")
            ).hexdigest()[:16]
            return f"{explicit_base}/items/{item_id}"
        for src in brief_data.get("sources") or []:
            candidate = str((src or {}).get("url") or "").strip()
            if re.match(r"^https?://", candidate, re.IGNORECASE):
                return candidate
        return "https://ai.ambulkar.com"

    def check_page_monitor(self, title: str, url: str, goal: str = "", save_snapshot: bool = True):
        """Stateful Webpage Diff Monitor (difflib)."""
        self.log("info", f"Checking Page-Diff Monitor: '{title}' ({url})...")
        health = _empty_health()
        health["total"] = 1
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CortexMonitor/7.4"}
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw_html = resp.read(2_000_000).decode("utf-8", errors="replace")
            health["ok"] = 1
        except Exception as e:
            self.log("warn", f"Page fetch warning for {url}: {e}")
            health["failed"].append(f"{title[:28]} ({type(e).__name__})")
            return {"changed": False, "error": str(e), "added": [], "removed": [], "feed_health": health}

        current_lines = self._extract_clean_lines(raw_html)
        prev_lines = self.state["page_snapshots"].get(url, [])

        if not prev_lines:
            if save_snapshot:
                self.state["page_snapshots"][url] = current_lines
                self._save_state()
            return {
                "changed": True,
                "baseline_created": True,
                "added": current_lines[:5],
                "removed": [],
                "current_lines": current_lines,
                "summary": f"Initial baseline captured ({len(current_lines)} lines indexed).",
                "feed_health": health,
            }

        diff = list(difflib.unified_diff(prev_lines, current_lines, lineterm="", n=0))
        added = [l[1:].strip() for l in diff if l.startswith("+") and not l.startswith("+++")]
        removed = [l[1:].strip() for l in diff if l.startswith("-") and not l.startswith("---")]

        if goal:
            goal_filtered = [line for line in added if self._matches_goal(line, goal)]
            if added and goal_filtered:
                added = goal_filtered

        if save_snapshot:
            self.state["page_snapshots"][url] = current_lines
            self._save_state()

        changed = len(added) > 0 or len(removed) > 0
        return {
            "changed": changed,
            "baseline_created": False,
            "added": added[:8],
            "removed": removed[:5],
            "current_lines": current_lines,
            "summary": f"+{len(added)} added / -{len(removed)} removed line(s)" if changed else "0 text changes since last check",
            "feed_health": health,
        }

    def _parse_feed_entries(self, xml_bytes: bytes, source_name: str, default_url: str, now_utc, max_items: int = 3):
        """Parse fresh RSS <item> or Atom <entry> entries, enforcing max_age_hours."""
        fresh = []
        stale = 0
        root = ET.fromstring(xml_bytes)
        items = root.findall(".//item")
        is_atom = False
        if not items:
            items = root.findall(".//{http://www.w3.org/2005/Atom}entry") or root.findall(".//entry")
            is_atom = True

        for item in items[:10]:
            if is_atom:
                t = item.find("{http://www.w3.org/2005/Atom}title")
                if t is None:
                    t = item.find("title")
                l = item.find("{http://www.w3.org/2005/Atom}link")
                if l is None:
                    l = item.find("link")
                d_el = item.find("{http://www.w3.org/2005/Atom}updated")
                if d_el is None:
                    d_el = item.find("{http://www.w3.org/2005/Atom}published")
                if d_el is None:
                    d_el = item.find("updated")
                link_str = (l.attrib.get("href", "") if l is not None else "") or default_url
            else:
                t = item.find("title")
                l = item.find("link")
                d_el = item.find("pubDate")
                if d_el is None:
                    d_el = item.find("{http://purl.org/dc/elements/1.1/}date")
                link_str = l.text.strip() if l is not None and l.text else default_url

            if t is None or not t.text:
                continue
            raw_date = d_el.text.strip() if d_el is not None and d_el.text else ""
            pub_dt = _parse_published_dt(raw_date)
            if not self._is_fresh(pub_dt, now_utc):
                stale += 1
                continue
            fresh.append({
                "source": source_name,
                "title": t.text.strip(),
                "url": link_str,
                "published_at": pub_dt.isoformat() if pub_dt else "",
                "age": _format_age(pub_dt, now_utc),
            })
            if len(fresh) >= max_items:
                break
        return fresh, stale

    def fetch_live_insider_and_edgar_signals(self):
        """
        Pull live corporate insider cluster buys (OpenInsider), recent SEC 13F-HR filings,
        and fresh institutional RSS posts with strict recency filtering and explicit feed health.
        """
        now_utc = _utc_now()
        health = _empty_health()
        signals = {
            "insider_buys": [],
            "edgar_13f": [],
            "institutional_reads": [],
            "feed_health": health,
        }

        # 1. Live OpenInsider Cluster Buys table scrape
        health["total"] += 1
        try:
            req = urllib.request.Request(
                "http://openinsider.com/latest-cluster-buys",
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CortexResearch/7.4"}
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                page = resp.read(2_000_000).decode("utf-8", errors="replace")
            tickers = re.findall(r'href="/screener\?s=([A-Z\.]{1,6})"', page)
            seen_t = []
            for t in tickers:
                if t not in seen_t:
                    seen_t.append(t)
                if len(seen_t) >= 8:
                    break
            signals["insider_buys"] = seen_t
            health["ok"] += 1
            if seen_t:
                self.log("info", f"OpenInsider live Form 4 cluster buy tickers detected: {', '.join(seen_t)}")
        except Exception as e:
            health["failed"].append(f"OpenInsider ({type(e).__name__})")
            self.log("warn", f"OpenInsider live check failed: {e}")

        # 2. Live SEC EDGAR latest 13F-HR institutional filings Atom feed
        health["total"] += 1
        try:
            sec_url = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=13F-HR&count=10&output=atom"
            req = urllib.request.Request(
                sec_url,
                headers={"User-Agent": self._sec_user_agent()}
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                atom_xml = resp.read(2_000_000)
            entries, stale = self._parse_feed_entries(
                atom_xml,
                "SEC EDGAR 13F-HR",
                "https://www.sec.gov/edgar/searchedgar/companysearch",
                now_utc,
                max_items=6,
            )
            signals["edgar_13f"] = entries
            health["stale_filtered"] += stale
            health["ok"] += 1
            self.log("info", f"SEC EDGAR live feed returned {len(entries)} fresh 13F-HR filings ({stale} stale filtered).")
        except Exception as e:
            health["failed"].append(f"SEC EDGAR ({type(e).__name__})")
            self.log("warn", f"SEC EDGAR Atom feed failed: {e}")

        # 3. Live RSS/Atom feeds from central banks & institutional commentary
        for feed_name, feed_url in LIVE_INSTITUTIONAL_RSS_FEEDS:
            health["total"] += 1
            try:
                req = urllib.request.Request(
                    feed_url,
                    headers={"User-Agent": "Mozilla/5.0 (compatible; CortexMonitor/7.4)"}
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    xml_bytes = resp.read(2_000_000)
                entries, stale = self._parse_feed_entries(
                    xml_bytes,
                    feed_name,
                    feed_url,
                    now_utc,
                    max_items=2,
                )
                signals["institutional_reads"].extend(entries)
                health["stale_filtered"] += stale
                health["ok"] += 1
            except Exception as e:
                short_name = feed_name.split(" (")[0][:24].strip()
                health["failed"].append(f"{short_name} ({type(e).__name__})")
                self.log("warn", f"RSS feed failed for {feed_name}: {e}")

        return signals

    def fetch_evidence(self, query, goal=""):
        """
        Fetch recency-filtered live news via Google News RSS (zero Wikipedia / fake fallbacks).
        Returns (sources_list, feed_health_dict).
        """
        now_utc = _utc_now()
        days_window = max(1, math.ceil(self.max_age_hours / 24))
        health = _empty_health()
        health["total"] = 1
        sources = []

        try:
            dated_query = f"{query} when:{days_window}d"
            news_url = f"https://news.google.com/rss/search?q={urllib.parse.quote(dated_query)}&hl=en-US&gl=US&ceid=US:en"
            req = urllib.request.Request(
                news_url,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            )
            with urllib.request.urlopen(req, timeout=6) as resp:
                xml_data = resp.read(2_000_000)
            root = ET.fromstring(xml_data)
            items = root.findall(".//item")
            health["ok"] = 1
            for item in items[:10]:
                t = item.find("title")
                l = item.find("link")
                p = item.find("pubDate")
                d = item.find("description")

                title_str = t.text.strip() if t is not None and t.text else ""
                link_str = l.text.strip() if l is not None and l.text else ""
                if not title_str or not link_str:
                    continue
                snippet_str = html.unescape(re.sub(r"<[^>]+>", "", d.text)).strip() if d is not None and d.text else ""
                raw_pub = p.text.strip() if p is not None and p.text else ""
                pub_dt = _parse_published_dt(raw_pub)
                if not self._is_fresh(pub_dt, now_utc):
                    health["stale_filtered"] += 1
                    continue
                if goal and not self._matches_goal(f"{title_str} {snippet_str}", goal):
                    continue

                age_str = _format_age(pub_dt, now_utc)
                sources.append({
                    "title": f"{title_str} ({age_str})",
                    "snippet": snippet_str[:220] if snippet_str else f"Published {age_str}.",
                    "url": link_str,
                    "published_at": pub_dt.isoformat() if pub_dt else "",
                    "age": age_str,
                    "is_live_news": True,
                    "is_new": link_str not in self.state["seen_urls"],
                })
                if len(sources) >= 6:
                    break
            self.log(
                "info",
                f"Google News RSS returned {len(sources)} fresh article(s) "
                f"(window={days_window}d, stale_filtered={health['stale_filtered']}).",
            )
        except Exception as e:
            health["failed"].append(f"Google News ({type(e).__name__})")
            self.log("warn", f"Google News RSS fetch failed: {e}")

        return sources, health

    def run_smart_money_radar(self, dispatch=True):
        """
        Executes the live institutional filings, OpenInsider Form 4, central bank RSS,
        and macro news radar with full deduplication and transparent feed-health tracking.
        """
        start_time = time.time()
        self.log("info", "Running live Institutional Filings, Insider & Central Bank Radar...")
        live_signals = self.fetch_live_insider_and_edgar_signals()
        macro_news, news_health = self.fetch_evidence(
            "SEC 13F filings insider buying Federal Reserve gold Treasury yields"
        )
        health = _empty_health()
        _merge_health(health, live_signals["feed_health"])
        _merge_health(health, news_health)
        self._record_health(health)

        now_utc = _utc_now()
        seen_tickers = self.state["seen_insider_tickers"]
        seen_urls = self.state["seen_urls"]

        if self.dedupe and not self.force:
            new_tickers = [t for t in live_signals["insider_buys"] if t not in seen_tickers]
            new_edgar = [f for f in live_signals["edgar_13f"] if f["url"] not in seen_urls]
            new_reads = [r for r in live_signals["institutional_reads"] if r["url"] not in seen_urls]
            new_macro = [m for m in macro_news if m["url"] not in seen_urls]
        else:
            new_tickers = list(live_signals["insider_buys"])
            new_edgar = list(live_signals["edgar_13f"])
            new_reads = list(live_signals["institutional_reads"])
            new_macro = list(macro_news)

        total_new = len(new_tickers) + len(new_edgar) + len(new_reads) + len(new_macro)
        if self.dedupe and not self.force and total_new == 0:
            self.log(
                "info",
                f"Skipped radar alert — 0 new filings/posts/tickers ({_format_health_line(health)}).",
            )
            return None

        ts_int = int(now_utc.timestamp())
        duration_sec = round(time.time() - start_time, 2)
        date_str = now_utc.strftime("%Y-%m-%d")
        time_str = now_utc.strftime("%H:%M UTC")
        brief_id = f"brief_{ts_int}_institutional_radar"

        combined_sources = []
        seen_in_run = set()
        for f in new_edgar[:4]:
            if f["url"] in seen_in_run:
                continue
            seen_in_run.add(f["url"])
            combined_sources.append({
                "title": _format_source_title("SEC 13F-HR", f["title"], f["age"]),
                "url": f["url"],
                "snippet": f"Published {f['age']} — official SEC EDGAR filing.",
                "age": f["age"],
                "is_live_news": True,
            })
        for r in new_reads[:4]:
            if r["url"] in seen_in_run:
                continue
            seen_in_run.add(r["url"])
            combined_sources.append({
                "title": _format_source_title(r["source"], r["title"], r["age"]),
                "url": r["url"],
                "snippet": f"Published {r['age']} — institutional/central-bank feed.",
                "age": r["age"],
                "is_live_news": True,
            })
        for m in new_macro[:4]:
            if m["url"] in seen_in_run:
                continue
            seen_in_run.add(m["url"])
            combined_sources.append(m)

        pillars = []
        if new_tickers:
            pillars.append({
                "title": "New OpenInsider Form 4 Cluster-Buy Tickers",
                "desc": ", ".join(new_tickers),
                "metric": f"{len(new_tickers)} new ticker(s)",
                "confidence": "OpenInsider live scrape",
            })
        if new_edgar:
            pillars.append({
                "title": "New SEC EDGAR 13F-HR Filings",
                "desc": f"{len(new_edgar)} newly filed 13F-HR item(s) within {self.max_age_hours}h window.",
                "metric": f"{len(new_edgar)} new filing(s)",
                "confidence": "SEC EDGAR Atom feed",
            })
        if new_reads:
            pillars.append({
                "title": "New Central Bank & Institutional Posts",
                "desc": f"{len(new_reads)} fresh post(s) from {len({r['source'] for r in new_reads})} RSS feed(s).",
                "metric": f"{len(new_reads)} new post(s)",
                "confidence": "Live RSS/Atom",
            })

        executive_thesis = (
            f"Live scan checked {health['total']} feeds ({health['ok']} OK, "
            f"{health['stale_filtered']} stale filtered >{self.max_age_hours}h) and found "
            f"{total_new} new item(s): {len(new_tickers)} ticker(s), {len(new_edgar)} 13F-HR filing(s), "
            f"{len(new_reads)} RSS post(s), and {len(new_macro)} macro headline(s)."
        )

        md_lines = [
            "# Cortex Live Institutional, Insider & Central Bank Radar",
            f"**Timestamp:** {date_str} {time_str} ({duration_sec}s scan)  ",
            f"**Feed Health:** {_format_health_line(health)}  ",
            "",
            "---",
            "",
            "### Summary",
            executive_thesis,
            "",
        ]
        if pillars:
            md_lines.append("### New Signals Detected")
            for idx, p in enumerate(pillars, 1):
                md_lines.append(f"{idx}. **{p['title']}:** {p['desc']} (`{p['metric']}`)")
            md_lines.append("")
        md_lines.append("### Verified New Links")
        for idx, s in enumerate(combined_sources[:10], 1):
            md_lines.append(f"{idx}. [{s['title']}]({s['url']}) — *{s['snippet']}*")
        md_lines.append("\n---\n*Research intelligence only — verify primary filings before acting.*\n")
        markdown_content = "\n".join(md_lines)

        brief_data = {
            "id": brief_id,
            "title": "Institutional Filings, Insiders & Central Bank Radar",
            "query": "SEC 13F-HR OpenInsider Form 4 central bank RSS",
            "category": "smart_money_radar",
            "timestamp": now_utc.isoformat(),
            "dateStr": date_str,
            "timeStr": time_str,
            "durationSec": duration_sec,
            "executiveThesis": executive_thesis,
            "pillars": pillars,
            "sources": combined_sources[:10],
            "feed_health": health,
            "markdown": markdown_content,
        }

        md_path = os.path.join(self.outdir, f"{brief_id}.md")
        json_path = os.path.join(self.outdir, f"{brief_id}.json")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(markdown_content)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(brief_data, f, indent=2)

        self.log("info", f"Saved Institutional Radar brief -> {md_path}")
        pending_state = {
            "tickers": list(new_tickers),
            "urls": [item["url"] for item in (new_edgar + new_reads + new_macro) if item.get("url")],
            "ts": ts_int,
        }
        if not dispatch:
            brief_data["_pending_state"] = pending_state
            return brief_data
        delivered = True
        if self.webhook_url:
            delivered = self.dispatch_webhook(brief_data)
        if delivered:
            self._commit_pending_state(pending_state)
        else:
            self.log("warn", "Webhook delivery failed — leaving radar items unmarked for retry next cycle.")
        return brief_data

    def _commit_pending_state(self, pending_state: dict, save: bool = True) -> None:
        if not pending_state:
            return
        ts_int = int(pending_state.get("ts") or int(_utc_now().timestamp()))
        for t in pending_state.get("tickers") or []:
            self.state["seen_insider_tickers"][t] = ts_int
        for u in pending_state.get("urls") or []:
            if u:
                self.state["seen_urls"][u] = ts_int
        topic_title = pending_state.get("topic_title")
        fingerprint = pending_state.get("fingerprint")
        if topic_title and fingerprint:
            self.state["topic_hashes"][topic_title] = fingerprint
        for page_url, lines in (pending_state.get("page_snapshots") or {}).items():
            if page_url:
                self.state["page_snapshots"][page_url] = lines
        if save:
            self._save_state()

    def synthesize_brief(self, topic_title, query, category="general", goal="", page_url=None, dispatch=True):
        if category == "smart_money" or topic_title == DEFAULT_PRESETS["smart_money_50"]["title"]:
            return self.run_smart_money_radar(dispatch=dispatch)

        start_time = time.time()
        self.log("info", f"Executing stateful monitor for: '{topic_title}'...")
        health = _empty_health()

        diff_result = None
        if page_url:
            diff_result = self.check_page_monitor(topic_title, page_url, goal=goal, save_snapshot=False)
            _merge_health(health, diff_result.get("feed_health", {}))
            if self.dedupe and not self.force and not diff_result.get("changed"):
                self._record_health(health)
                self.log("info", f"Skipped alert for '{topic_title}' — 0 page text changes detected.")
                return None

        sources, news_health = self.fetch_evidence(query, goal=goal)
        _merge_health(health, news_health)
        self._record_health(health)

        if self.dedupe and not self.force:
            new_sources = [s for s in sources if s.get("url") not in self.state["seen_urls"]]
        else:
            new_sources = list(sources)

        page_changed = bool(diff_result and diff_result.get("changed"))
        if self.dedupe and not self.force and not page_changed and len(new_sources) == 0:
            self.log(
                "info",
                f"Skipped alert for '{topic_title}' — 0 new fresh items ({_format_health_line(health)}).",
            )
            return None

        now_utc = _utc_now()
        ts_int = int(now_utc.timestamp())
        fingerprint = self._hash_text(
            "|".join(s["url"] for s in new_sources[:6])
            + (json.dumps(diff_result["added"]) if diff_result else "")
        )

        duration_sec = round(time.time() - start_time, 2)
        date_str = now_utc.strftime("%Y-%m-%d")
        time_str = now_utc.strftime("%H:%M UTC")
        slug = re.sub(r"[^a-zA-Z0-9_-]", "_", topic_title.lower())[:32]
        brief_id = f"brief_{ts_int}_{slug}"

        pillars = []
        if diff_result and diff_result.get("changed"):
            sample_added = "; ".join(line[:110] for line in diff_result.get("added", [])[:3])
            pillars.append({
                "title": "Detected Webpage Changes",
                "desc": f"{diff_result['summary']} on {page_url}." + (f" Sample: {sample_added}" if sample_added else ""),
                "metric": diff_result["summary"],
                "confidence": "difflib snapshot",
            })

        executive_thesis = (
            f"{diff_result['summary'] + ' on ' + page_url + '. ' if page_changed else ''}"
            f"{len(new_sources)} new fresh article(s) found within {self.max_age_hours}h "
            f"(state #{fingerprint})."
        ).strip()

        markdown_content = (
            f"# Cortex Monitor Alert: {topic_title}\n"
            f"**Timestamp:** {date_str} {time_str} ({duration_sec}s scan)  \n"
            f"**Monitor Mode:** {'Webpage Diff (' + page_url + ')' if page_url else 'Topic News Monitor'}  \n"
            f"**Feed Health:** {_format_health_line(health)}  \n\n"
            f"---\n\n### Summary\n{executive_thesis}\n\n"
        )
        if diff_result and diff_result.get("added"):
            markdown_content += "### Detected Webpage Text Additions (`difflib`)\n"
            for line in diff_result["added"][:6]:
                markdown_content += f"* `+ {line}`\n"
            markdown_content += "\n"
        if new_sources:
            markdown_content += "### Fresh Verified Headlines\n"
            for i, s in enumerate(new_sources, 1):
                markdown_content += f"{i}. [{s['title']}]({s['url']}) — *{s['snippet']}*\n"

        brief_data = {
            "id": brief_id,
            "title": topic_title,
            "query": query,
            "category": category,
            "fingerprint": fingerprint,
            "timestamp": now_utc.isoformat(),
            "dateStr": date_str,
            "timeStr": time_str,
            "durationSec": duration_sec,
            "executiveThesis": executive_thesis,
            "pillars": pillars,
            "sources": new_sources,
            "feed_health": health,
            "markdown": markdown_content,
        }

        md_path = os.path.join(self.outdir, f"{brief_id}.md")
        json_path = os.path.join(self.outdir, f"{brief_id}.json")
        with open(md_path, "w", encoding="utf-8") as f:
            f.write(markdown_content)
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(brief_data, f, indent=2)

        self.log("info", f"Saved alert brief: '{topic_title}' -> {md_path}")
        pending_state = {
            "urls": [s["url"] for s in new_sources if s.get("url")],
            "topic_title": topic_title,
            "fingerprint": fingerprint,
            "page_snapshots": (
                {page_url: diff_result["current_lines"]}
                if (page_url and diff_result and diff_result.get("current_lines") is not None)
                else {}
            ),
            "ts": ts_int,
        }
        if not dispatch:
            brief_data["_pending_state"] = pending_state
            return brief_data
        delivered = True
        if self.webhook_url:
            delivered = self.dispatch_webhook(brief_data)
        if delivered:
            self._commit_pending_state(pending_state)
        else:
            self.log("warn", f"Webhook delivery failed for '{topic_title}' — leaving items unmarked for retry next cycle.")
        return brief_data

    def _post_webhook_payload(self, payload: dict) -> bool:
        try:
            req = urllib.request.Request(
                self.webhook_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CortexBot/7.4"
                }
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                if resp.status in (200, 202, 204):
                    self.log("info", "Webhook notification dispatched successfully.")
                    return True
        except Exception as e:
            self.log("warn", f"Webhook dispatch error ({type(e).__name__}).")
        return False

    def dispatch_webhook(self, brief_data):
        if not self.webhook_url:
            return False
        is_teams = any(k in self.webhook_url for k in ["office.com", "logic.azure.com", "microsoft.com"])
        embed_url = self._resolve_embed_url(brief_data)
        health_line = _format_health_line(brief_data.get("feed_health") or _empty_health())
        ts_dt = _parse_published_dt(brief_data.get("timestamp") or "") or _utc_now()
        et_stamp = _format_et_stamp(ts_dt)
        footer_text = f"Cortex Daily Watchdog • {et_stamp} • {health_line}"[:2048]

        if is_teams:
            payload = {
                "@type": "MessageCard",
                "@context": "http://schema.org/extensions",
                "themeColor": "0078D4",
                "summary": f"Cortex Alert: {brief_data['title']}",
                "sections": [
                    {
                        "activityTitle": f"**Cortex Alert: {brief_data['title']}**",
                        "activitySubtitle": f"{et_stamp} • {health_line}",
                        "text": brief_data["executiveThesis"],
                        "facts": [
                            {"name": p["title"], "value": f"{p['desc']} ({p['metric']})"}
                            for p in brief_data.get("pillars", [])[:3]
                        ],
                    }
                ],
                "potentialAction": [
                    {"@type": "OpenUri", "name": "Open Primary Source", "targets": [{"os": "default", "uri": embed_url}]}
                ],
            }
        else:
            fields = []
            if brief_data.get("sources"):
                news_lines = []
                running_len = 0
                for idx, s in enumerate(brief_data["sources"][:5], 1):
                    url_str = str(s["url"]).replace("\r", "").replace("\n", "").strip()
                    max_title = max(24, min(140, 1024 - len(url_str) - 12))
                    title_clean = _format_discord_link_label(s["title"], max_title)
                    line = f"**{idx}.** [{title_clean}]({url_str})"
                    added_len = len(line) + (1 if news_lines else 0)
                    if running_len + added_len > 1024:
                        continue
                    news_lines.append(line)
                    running_len += added_len
                if news_lines:
                    fields.append({
                        "name": "Verified Signals & Filings",
                        "value": "\n".join(news_lines),
                        "inline": False,
                    })
            for p in brief_data.get("pillars", [])[:3]:
                fields.append({
                    "name": p["title"][:256],
                    "value": f"{p['desc']}\n*Count:* `{p['metric']}`"[:1024],
                    "inline": False,
                })

            payload = {
                "username": "Cortex Daily Watchdog",
                "avatar_url": "https://ai.ambulkar.com/apple-touch-icon.png",
                "embeds": [
                    {
                        "title": f"Cortex Alert • {brief_data['title']}"[:256],
                        "description": brief_data["executiveThesis"][:4096],
                        "url": embed_url,
                        "color": 3719160,
                        "fields": fields,
                        "footer": {"text": footer_text},
                    }
                ],
            }
        return self._post_webhook_payload(payload)

    def dispatch_heartbeat(self, health: dict) -> bool:
        if not self.webhook_url:
            return False
        now_utc = _utc_now()
        et_stamp = _format_et_stamp(now_utc)
        health_line = _format_health_line(health)
        is_teams = any(k in self.webhook_url for k in ["office.com", "logic.azure.com", "microsoft.com"])
        if is_teams:
            payload = {
                "@type": "MessageCard",
                "@context": "http://schema.org/extensions",
                "themeColor": "10B981" if not health.get("failed") else "F59E0B",
                "summary": "Cortex Daily Check Complete — 0 New Updates",
                "sections": [
                    {
                        "activityTitle": "Cortex Daily Check Complete — 0 New Updates",
                        "activitySubtitle": et_stamp,
                        "text": f"Window: last {self.max_age_hours}h. {health_line}",
                    }
                ],
            }
        else:
            payload = {
                "username": "Cortex Daily Watchdog",
                "avatar_url": "https://ai.ambulkar.com/apple-touch-icon.png",
                "embeds": [
                    {
                        "title": "Daily Check Complete — 0 New Updates",
                        "description": (
                            f"Checked all configured monitors (window: last **{self.max_age_hours}h**). "
                            f"No new filings, page changes, or fresh headlines since the previous run."
                        ),
                        "url": "https://ai.ambulkar.com",
                        "color": 1096065 if not health.get("failed") else 16096779,
                        "footer": {"text": f"Cortex Daily Watchdog • {et_stamp} • {health_line}"[:2048]},
                    }
                ],
            }
        return self._post_webhook_payload(payload)

    def dispatch_bundled_digest(self, results: list, health: dict) -> bool:
        """Dispatch all monitors with new updates in ONE single Discord embed or Teams card."""
        if not self.webhook_url or not results:
            return False
        now_utc = _utc_now()
        et_date = _to_et(now_utc).strftime("%Y-%m-%d")
        et_stamp = _format_et_stamp(now_utc)
        health_line = _format_health_line(health)
        title_text = f"Cortex Daily Digest • {et_date}"[:256]
        desc_text = f"{len(results)} monitor(s) with fresh updates within the last {self.max_age_hours}h."[:4096]
        footer_text = f"Cortex Daily Watchdog • {et_stamp} • {health_line}"[:2048]

        all_sources = []
        for b in results:
            all_sources.extend(b.get("sources") or [])
        embed_url = self._resolve_embed_url({
            "title": title_text,
            "query": title_text,
            "sources": all_sources,
        })

        is_teams = any(k in self.webhook_url for k in ["office.com", "logic.azure.com", "microsoft.com"])
        if is_teams:
            facts = []
            for b in results[:10]:
                top_src = (b.get("sources") or [{}])[0]
                top_label = str(top_src.get("title") or b.get("executiveThesis") or "").strip()[:220]
                facts.append({"name": str(b.get("title") or "Monitor")[:80], "value": top_label or "Updated"})
            payload = {
                "@type": "MessageCard",
                "@context": "http://schema.org/extensions",
                "themeColor": "38BDF8" if not health.get("failed") else "F59E0B",
                "summary": title_text,
                "sections": [
                    {
                        "activityTitle": f"**{title_text}**",
                        "activitySubtitle": f"{et_stamp} • {health_line}",
                        "text": desc_text,
                        "facts": facts,
                    }
                ],
                "potentialAction": [
                    {"@type": "OpenUri", "name": "Open Primary Source", "targets": [{"os": "default", "uri": embed_url}]}
                ],
            }
            return self._post_webhook_payload(payload)

        # Keep total Discord embed size strictly <= 5500 chars (Discord hard limit is 6000) and <= 25 fields
        budget = 5500 - (len(title_text) + len(desc_text) + len(footer_text))
        max_monitor_fields = 24 if len(results) > 25 else 25
        fields = []
        for b in results[:max_monitor_fields]:
            field_name = str(b.get("title") or "Monitor").replace("\r", " ").replace("\n", " ")[:256]
            lines = []
            running_len = 0
            for p in b.get("pillars") or []:
                p_title = str(p.get("title") or "")
                p_desc = str(p.get("desc") or "").strip()
                if "Ticker" in p_title and p_desc:
                    line = f"**New tickers:** {p_desc}"[:220]
                    if running_len + len(line) + (1 if lines else 0) <= 1024:
                        lines.append(line)
                        running_len += len(line) + (1 if len(lines) > 1 else 0)
                elif "Webpage Changes" in p_title and p_desc:
                    line = _truncate_word_safe(f"**Page diff:** {p_desc}", 260)
                    if running_len + len(line) + (1 if lines else 0) <= 1024:
                        lines.append(line)
                        running_len += len(line) + (1 if len(lines) > 1 else 0)
            for s in (b.get("sources") or [])[:3]:
                url_str = str(s.get("url") or "").replace("\r", "").replace("\n", "").strip()
                if not re.match(r"^https?://", url_str, re.IGNORECASE):
                    continue
                max_title = max(24, min(115, 1024 - len(url_str) - 8))
                t_clean = _format_discord_link_label(s.get("title") or "Source", max_title)
                line = f"• [{t_clean}]({url_str})"
                added_len = len(line) + (1 if lines else 0)
                if running_len + added_len > 1024:
                    continue
                lines.append(line)
                running_len += added_len
            if not lines:
                lines.append(str(b.get("executiveThesis") or "Updated.")[:300])
            field_val = "\n".join(lines)[:1024]
            field_cost = len(field_name) + len(field_val)
            if field_cost > budget:
                remaining_note = f"…and {len(results) - len(fields)} more monitor(s) archived."
                if len("More") + len(remaining_note) <= budget:
                    fields.append({"name": "More", "value": remaining_note, "inline": False})
                break
            fields.append({"name": field_name, "value": field_val, "inline": False})
            budget -= field_cost
        else:
            if len(results) > len(fields):
                remaining_note = f"…and {len(results) - len(fields)} more monitor(s) archived."
                if len("More") + len(remaining_note) <= budget and len(fields) < 25:
                    fields.append({"name": "More", "value": remaining_note, "inline": False})

        payload = {
            "username": "Cortex Daily Watchdog",
            "avatar_url": "https://ai.ambulkar.com/apple-touch-icon.png",
            "embeds": [
                {
                    "title": title_text,
                    "description": desc_text,
                    "url": embed_url,
                    "color": 3719160 if not health.get("failed") else 16096779,
                    "fields": fields,
                    "footer": {"text": footer_text},
                }
            ],
        }
        return self._post_webhook_payload(payload)

    def run_cycle(self, topics_list, page_monitors=None):
        page_monitors = page_monitors or []
        self._cycle_health = _empty_health()
        self.log("info", f"Starting cycle across {len(topics_list)} topic(s) and {len(page_monitors)} page monitor(s)...")
        results = []
        pending_updates = []
        dispatch_each = not self.bundled

        for pm in page_monitors:
            if not isinstance(pm, dict) or not pm.get("url"):
                continue
            res = self.synthesize_brief(
                topic_title=pm.get("name") or pm.get("title") or pm["url"],
                query=pm.get("query") or pm.get("name") or pm["url"],
                category="page_diff",
                goal=pm.get("goal", ""),
                page_url=pm["url"],
                dispatch=dispatch_each,
            )
            if res:
                pending = res.pop("_pending_state", None)
                if pending:
                    pending_updates.append(pending)
                results.append(res)
            time.sleep(0.5)

        for item in topics_list:
            if isinstance(item, str):
                title, query, category, goal, page_url = item, item, "custom", "", None
            elif isinstance(item, dict):
                title = item.get("title") or item.get("name") or item.get("query", "Monitored Topic")
                query = item.get("query", title)
                category = item.get("category", "custom")
                goal = item.get("goal", "")
                page_url = item.get("url") or item.get("page_url")
            else:
                continue

            res = self.synthesize_brief(
                title,
                query,
                category=category,
                goal=goal,
                page_url=page_url,
                dispatch=dispatch_each,
            )
            if res:
                pending = res.pop("_pending_state", None)
                if pending:
                    pending_updates.append(pending)
                results.append(res)
            time.sleep(0.8)

        summary_health = dict(self._cycle_health)
        self._cycle_health = None
        self.log("info", f"Cycle complete. {len(results)} monitor(s) updated. {_format_health_line(summary_health)}")

        if len(results) > 0 and self.bundled:
            delivered = True
            if self.webhook_url:
                delivered = self.dispatch_bundled_digest(results, summary_health)
            if delivered:
                for p in pending_updates:
                    self._commit_pending_state(p, save=False)
                self._save_state()
            else:
                self.log("warn", "Bundled digest webhook delivery failed — leaving items unmarked for retry next cycle.")
        elif len(results) == 0 and self.webhook_url and self.heartbeat:
            self.dispatch_heartbeat(summary_health)

        return results

    def run_daemon(self, topics_list, page_monitors=None, interval_seconds=86400):
        hours = round(interval_seconds / 3600, 1)
        self.log("info", f"Starting Watchdog Daemon (Interval: {interval_seconds}s / {hours} hours)...")
        try:
            while True:
                self.run_cycle(topics_list, page_monitors=page_monitors)
                next_run = _utc_now() + datetime.timedelta(seconds=interval_seconds)
                self.log("info", f"Next run scheduled at: {next_run.strftime('%Y-%m-%d %H:%M UTC')}")
                time.sleep(interval_seconds)
        except KeyboardInterrupt:
            self.log("info", "Autonomous Daemon terminated by user.")


def load_config_file(config_path):
    if not os.path.exists(config_path):
        return None
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"[ERROR] Failed to load config file '{config_path}': {e}")
        return None


def main():
    parser = argparse.ArgumentParser(
        description="Cortex Daily Watchdog, Webpage Diff & Institutional Radar CLI",
        formatter_class=argparse.RawTextHelpFormatter,
    )
    parser.add_argument("--config", type=str, default="alerts_config.json" if os.path.exists("alerts_config.json") else None)
    parser.add_argument("--preset", choices=["smart_money_50", "ai_compute", "semiconductors", "macro_finance", "frontier_ai", "all"])
    parser.add_argument("--smart-money", action="store_true", help="Run the live Institutional Filings, Insider & Central Bank Radar")
    parser.add_argument("--list-50", action="store_true", help="Print the 50-site institutional reference directory")
    parser.add_argument("--page-url", type=str, help="Single webpage URL to snapshot & text-diff")
    parser.add_argument("--goal", type=str, default="", help="Optional plain-English filter goal for topic or page monitor")
    parser.add_argument("--topic", type=str, help="Single custom topic title to research")
    parser.add_argument("--query", type=str, help="Custom search query parameters")
    parser.add_argument("--outdir", type=str, default="briefs", help="Directory to save briefs & monitor_state.json")
    parser.add_argument("--webhook", type=str, help="Discord or Teams webhook URL")
    parser.add_argument("--force", action="store_true", help="Bypass stateful deduplication and force brief generation")
    parser.add_argument("--max-age-hours", type=int, default=DEFAULT_MAX_AGE_HOURS, help="Max item publish age in hours (default: 48)")
    parser.add_argument("--no-heartbeat", action="store_true", help="Suppress the compact 0-new-updates heartbeat embed")
    parser.add_argument("--separate-alerts", action="store_true", help="Send separate Discord messages per monitor instead of 1 bundled daily digest")
    parser.add_argument("--daemon", action="store_true", help="Run continuously in background daemon mode")
    parser.add_argument("--interval", type=int, help="Interval in seconds between daemon cycles (default: 86400)")

    args = parser.parse_args()

    if args.list_50:
        print(f"Cortex 50-Site Institutional Reference Directory ({len(INSTITUTIONAL_50_SOURCES)} sources):")
        for num, name, url, cat, desc in INSTITUTIONAL_50_SOURCES:
            print(f"  {num:2d}. [{cat:12s}] {name:26s} -> {url} ({desc})")
        return

    cfg = {}
    if args.config and os.path.exists(args.config):
        cfg = load_config_file(args.config) or {}
    elif os.path.exists("alerts_config.json"):
        cfg = load_config_file("alerts_config.json") or {}
    elif os.path.exists("alerts_config.example.json"):
        cfg = load_config_file("alerts_config.example.json") or {}

    webhook_url = args.webhook or cfg.get("webhook_url") or os.environ.get("CORTEX_WEBHOOK_URL")
    if webhook_url == "YOUR_DISCORD_WEBHOOK_URL":
        webhook_url = os.environ.get("CORTEX_WEBHOOK_URL")
    interval = args.interval or (cfg.get("interval_hours", 24) * 3600) or 86400

    bot = CortexAutonomousBotCLI(
        outdir=args.outdir,
        webhook_url=webhook_url,
        dedupe=True,
        force=args.force,
        max_age_hours=args.max_age_hours,
        heartbeat=not args.no_heartbeat,
        bundled=not args.separate_alerts,
    )

    if args.smart_money:
        bot.run_smart_money_radar()
        return

    if args.page_url:
        bot.synthesize_brief(
            topic_title=args.topic or f"Page Diff: {args.page_url}",
            query=args.query or args.topic or args.page_url,
            category="page_diff",
            goal=args.goal,
            page_url=args.page_url,
        )
        return

    topics_list = []
    page_monitors = cfg.get("page_monitors", [])

    if args.topic:
        topics_list = [{"title": args.topic, "query": args.query or args.topic, "goal": args.goal}]
    elif args.preset:
        if args.preset == "all":
            topics_list = [DEFAULT_PRESETS[k] for k in DEFAULT_PRESETS]
        else:
            topics_list = [DEFAULT_PRESETS[args.preset]]
    elif cfg.get("topics"):
        topics_list = cfg["topics"]
        if cfg.get("enable_smart_money_50", True):
            topics_list = [DEFAULT_PRESETS["smart_money_50"]] + list(topics_list)
    else:
        topics_list = [DEFAULT_PRESETS[k] for k in DEFAULT_PRESETS]

    if args.daemon:
        bot.run_daemon(topics_list, page_monitors=page_monitors, interval_seconds=interval)
    else:
        bot.run_cycle(topics_list, page_monitors=page_monitors)


if __name__ == "__main__":
    main()
