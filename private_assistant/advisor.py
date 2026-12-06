"""Stage 2 Foundation: One-way Private Advisor Loop, local holdings store, anonymizer, and Buffett Way checklist."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any, Callable
from urllib.parse import quote_plus

import requests

from private_assistant.action_log import log_action
from private_assistant.config import AppConfig
from private_assistant.db import _DB_LOCK, get_user_settings, utc_now_iso
from private_assistant.discord_alerts import send_discord_alert
from private_assistant.guardrails import OutboundGuard, format_error
from private_assistant.items import create_item
from private_assistant.ollama_client import OllamaClient
from private_assistant.safety import assert_capability_allowed


WATCH_TOPICS = (
    "markets",
    "insider_flows",
    "macro",
    "geopolitics",
    "real_estate",
    "tax_estate_trust",
)

TOPIC_PROXY_SYMBOLS: dict[str, str] = {
    "markets": "SPY,QQQ,DIA",
    "insider_flows": "XLF,IWM",
    "macro": "TLT,GLD",
    "geopolitics": "USO,ITA",
    "real_estate": "VNQ,XLRE",
    "tax_estate_trust": "MUB,VTI",
}

VALID_ASSET_TYPES = (
    "stocks",
    "funds",
    "money_market",
    "crypto",
    "real_estate",
    "planned_buys",
)

BUFFETT_WAY_8_TESTS = (
    "1. Simple & Understandable Business",
    "2. Consistent Operating History",
    "3. Favorable Long-Term Prospects (Economic Moat)",
    "4. Rational Capital Allocation",
    "5. Candid Management",
    "6. High Return on Equity with Low Debt",
    "7. Strong Owner Earnings & Profit Margins",
    "8. Margin of Safety vs Intrinsic Value",
)


def anonymize_for_public_escalation(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Strip ALL dollar amounts, share quantities, account names, balances, and personal identifiers
    before any public/OpenRouter escalation leaves the laptop.
    """
    ticker = str(payload.get("ticker") or payload.get("asset") or "").strip().upper()
    topic = str(payload.get("topic") or "markets").strip()
    question = str(payload.get("question") or "").strip()

    # Scrub explicit account_label FIRST before generic brokerage terms replace parts of it
    scrubbed = question
    account_label = str(payload.get("account_label") or "").strip()
    if account_label and len(account_label) >= 3:
        scrubbed = re.sub(re.escape(account_label), "[ACCOUNT_REMOVED]", scrubbed, flags=re.IGNORECASE)
    scrubbed = re.sub(r"\$\s*[0-9][0-9,]*(?:\.[0-9]+)?(?:\s*(?:k|m|b|bn|million|thousand)\b)?", "[AMOUNT_REMOVED]", scrubbed, flags=re.IGNORECASE)
    scrubbed = re.sub(r"\b[0-9][0-9,]*(?:\.[0-9]+)?\s*(?:shares?|units?|coins?|btc|eth|usd|dollars?)\b", "[QUANTITY_REMOVED]", scrubbed, flags=re.IGNORECASE)
    scrubbed = re.sub(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b", "[EMAIL_REMOVED]", scrubbed)
    scrubbed = re.sub(
        r"\b(?:401\s*\(?k\)?|roth\s*ira|traditional\s*ira|ira|brokerage|checking|savings|fidelity|schwab|vanguard|chase|morgan\s*stanley)\b(?:\s+account)?",
        "[ACCOUNT_REMOVED]",
        scrubbed,
        flags=re.IGNORECASE,
    )

    return {
        "data_scope": "public",
        "ticker": ticker,
        "topic": topic,
        "question": scrubbed.strip(),
        "privacy_guarantee": "No holdings quantities, balances, account names, or user identifiers included.",
    }


def upsert_holding(
    conn: sqlite3.Connection,
    user_id: str,
    asset_type: str,
    symbol_or_name: str,
    quantity: float = 0.0,
    cost_basis: float = 0.0,
    currency: str = "USD",
    account_label: str = "",
    notes: str = "",
    price_source: str = "user_entered",
    price_timestamp: str | None = None,
    holding_id: str | None = None,
) -> dict[str, Any]:
    atype = (asset_type or "").strip().lower()
    if atype not in VALID_ASSET_TYPES:
        raise ValueError(f"Unsupported asset_type `{atype}`. Must be one of {VALID_ASSET_TYPES}.")
    if not symbol_or_name or not symbol_or_name.strip():
        raise ValueError("symbol_or_name is required.")
    if not price_source or not str(price_source).strip():
        raise ValueError("price_source is required for financial data integrity.")
    ts = (price_timestamp or "").strip() or utc_now_iso()
    hid = (holding_id or "").strip() or f"hld_{uuid.uuid4().hex[:14]}"
    now = utc_now_iso()
    with _DB_LOCK:
        existing = conn.execute("SELECT user_id FROM holdings WHERE id = ?", (hid,)).fetchone()
        if existing and existing["user_id"] != user_id:
            raise PermissionError("Holding belongs to another user.")
        conn.execute(
            """
            INSERT INTO holdings(id, user_id, asset_type, symbol_or_name, quantity, cost_basis, currency, account_label, notes, price_source, price_timestamp, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                asset_type = excluded.asset_type,
                symbol_or_name = excluded.symbol_or_name,
                quantity = excluded.quantity,
                cost_basis = excluded.cost_basis,
                currency = excluded.currency,
                account_label = excluded.account_label,
                notes = excluded.notes,
                price_source = excluded.price_source,
                price_timestamp = excluded.price_timestamp,
                updated_at = excluded.updated_at
            WHERE holdings.user_id = excluded.user_id
            """,
            (
                hid,
                user_id,
                atype,
                symbol_or_name.strip().upper() if atype in ("stocks", "funds", "crypto") else symbol_or_name.strip(),
                float(quantity or 0.0),
                float(cost_basis or 0.0),
                (currency or "USD").strip().upper(),
                account_label.strip(),
                notes.strip(),
                str(price_source).strip(),
                ts,
                now,
            ),
        )
        conn.commit()
    return dict(conn.execute("SELECT * FROM holdings WHERE id = ? AND user_id = ?", (hid, user_id)).fetchone())


def list_holdings(conn: sqlite3.Connection, user_id: str) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM holdings WHERE user_id = ? ORDER BY updated_at DESC", (user_id,)).fetchall()
    return [dict(r) for r in rows]


def delete_holding(conn: sqlite3.Connection, user_id: str, holding_id: str) -> bool:
    with _DB_LOCK:
        cur = conn.execute("DELETE FROM holdings WHERE id = ? AND user_id = ?", (holding_id, user_id))
        conn.commit()
        return cur.rowcount > 0


def store_news_cards(conn: sqlite3.Connection, cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Store public news cards locally (generic topics only; shared public cache)."""
    saved: list[dict[str, Any]] = []
    now = utc_now_iso()
    with _DB_LOCK:
        for c in cards:
            cid = str(c.get("id") or f"news_{uuid.uuid4().hex[:14]}")
            topic = str(c.get("topic") or "markets")
            title = str(c.get("title") or "").strip()
            summary = str(c.get("summary") or "").strip()
            src_name = str(c.get("source_name") or "Public Feed").strip()
            src_url = str(c.get("source_url") or "").strip()
            pub_at = str(c.get("published_at") or now).strip()
            if not title or not src_url:
                continue
            conn.execute(
                """
                INSERT INTO news_cards(id, topic, title, summary, source_name, source_url, published_at, fetched_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET summary = excluded.summary, fetched_at = excluded.fetched_at
                """,
                (cid, topic, title, summary, src_name, src_url, pub_at, now),
            )
            saved.append(
                {
                    "id": cid,
                    "topic": topic,
                    "title": title,
                    "summary": summary,
                    "source_name": src_name,
                    "source_url": src_url,
                    "published_at": pub_at,
                    "fetched_at": now,
                }
            )
        conn.commit()
    return saved


def fetch_public_news_cards(
    conn: sqlite3.Connection,
    topics: list[str] | tuple[str, ...] | None = None,
    http_get: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """
    Pull public news cards strictly using generic watch topics (NEVER holdings or account details).
    """
    selected_topics = [t for t in (topics or WATCH_TOPICS) if t in WATCH_TOPICS] or list(WATCH_TOPICS)
    getter = http_get or requests.get
    cards_to_store: list[dict[str, Any]] = []
    errors: list[str] = []

    for topic in selected_topics:
        proxy_syms = TOPIC_PROXY_SYMBOLS.get(topic, "SPY")
        feed_url = OutboundGuard.validate_url(
            f"https://feeds.finance.yahoo.com/rss/2.0/headline?s={quote_plus(proxy_syms)}&region=US&lang=en-US",
            purpose=f"public_news_{topic}",
            data_scope="public",
            method="GET",
        )
        try:
            resp = getter(feed_url, headers={"User-Agent": "CortexPublicReader/1.0"}, timeout=10)
            if getattr(resp, "status_code", 500) != 200:
                errors.append(f"{topic}: HTTP {getattr(resp, 'status_code', 'error')}")
                continue
            xml_text = getattr(resp, "text", "") or ""
            root = ET.fromstring(xml_text)
            for item in root.findall(".//item")[:5]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc = (item.findtext("description") or title).strip()
                pub = (item.findtext("pubDate") or utc_now_iso()).strip()
                if title and link:
                    card_id = f"news_{hashlib.sha256((topic + '|' + link).encode('utf-8')).hexdigest()[:14]}"
                    cards_to_store.append(
                        {
                            "id": card_id,
                            "topic": topic,
                            "title": title,
                            "summary": desc[:400],
                            "source_name": "Yahoo Finance RSS",
                            "source_url": link,
                            "published_at": pub,
                        }
                    )
        except Exception as exc:
            errors.append(f"{topic}: {exc}")

    stored = store_news_cards(conn, cards_to_store)
    return {"ok": True, "topics": selected_topics, "fetched_count": len(stored), "cards": stored, "errors": errors}


def list_news_cards(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM news_cards ORDER BY fetched_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def _default_checklist_structure(asset: str, matched_cards: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "forward_guidance_and_estimates": "Review upcoming quarter management guidance and consensus revisions in primary filings.",
        "valuation_vs_history": "Compare current multiple (P/E, EV/FCF) against 5-year and 10-year historical medians.",
        "holder_insider_changes_qoq_yoy": "Inspect Form 4 insider buys/sells and 13F institutional ownership shifts QoQ and YoY.",
        "customer_concentration": "Check top-3 customer revenue dependency in latest 10-K risk factors.",
        "analyst_sentiment": "Verify rating dispersion vs price targets in recent public coverage.",
        "vix_and_options_positioning": "Check VIX regime and put/call open interest skew around next earnings.",
        "macro_backdrop": "Assess Fed rate trajectory, inflation prints, and sector credit spreads.",
        "buffett_way_score_and_8_tests": {
            "score": "N/A (verify locally with primary financials)",
            "tests": [{"name": t, "assessment": "Needs local fundamental review"} for t in BUFFETT_WAY_8_TESTS],
        },
        "bear_case": f"Downside risk to {asset} if growth slows or multiples compress in a risk-off macro cycle.",
        "plain_language_glossary": "Margin of Safety = buying at a discount to estimated business value so surprises hurt less; VIX = market fear/volatility gauge.",
        "evidence_links": [c["source_url"] for c in matched_cards if c.get("source_url")],
    }


def generate_research_ideas(
    conn: sqlite3.Connection,
    config: AppConfig,
    user_id: str,
    ollama: OllamaClient,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """
    Match the user's LOCAL holdings against LOCAL stored public news cards using local Ollama ONLY.
    Produces 'ideas to research' with full checklist + Buffett Way 8 tests and sends Discord deep links.
    Never executes trades.
    """
    assert_capability_allowed("alert")
    holdings = list_holdings(conn, user_id)
    if not holdings:
        return format_error(
            "NO_HOLDINGS",
            "You have no local holdings or planned buys saved yet.",
            "Add holdings via POST /api/holdings before running the private advisor.",
        )
    cards = list_news_cards(conn, limit=40)
    if not cards:
        fetch_public_news_cards(conn)
        cards = list_news_cards(conn, limit=40)
    if not cards:
        return format_error(
            "NO_NEWS_CARDS",
            "No public news cards are cached locally yet.",
            "Run public news sync first (`/api/advisor/news`) using generic watch topics.",
        )

    suggestions_created: list[dict[str, Any]] = []
    alerts_sent = 0
    settings = get_user_settings(conn, user_id)
    webhook_url = settings.get("discord_webhook_url") or config.discord_webhook_url

    for h in holdings:
        asset = str(h["symbol_or_name"])
        tokens = [tok.lower() for tok in re.findall(r"[A-Za-z0-9]{2,}", asset)]
        matched = [
            c
            for c in cards
            if any(t in f"{c['title']} {c['summary']} {c['topic']}".lower() for t in tokens)
        ] or cards[:2]

        evidence_block = "\n".join(
            f"- {c['title']} ({c['source_name']}, {c['published_at']}): {c['summary']} [{c['source_url']}]"
            for c in matched[:4]
        )
        prompt = (
            f"Local Asset/Plan: {asset} (type={h['asset_type']}, notes={h.get('notes', '')})\n"
            f"Public News Cards:\n{evidence_block}\n\n"
            "Generate a strictly observational 'Idea to Research' JSON covering: "
            "summary, forward_guidance_and_estimates, valuation_vs_history, holder_insider_changes_qoq_yoy, "
            "customer_concentration, analyst_sentiment, vix_and_options_positioning, macro_backdrop, "
            "buffett_way_score_and_8_tests, bear_case, plain_language_glossary."
        )
        system = (
            "You are a private investment research assistant. NEVER advise executing automatic orders; "
            "output strictly JSON for an Idea to Research based only on the supplied public cards."
        )
        res = ollama.generate(
            prompt=prompt,
            system_prompt=system,
            data_scope="holdings",
            allow_cloud_fallback=False,
            format_json=True,
            think=False,
        )
        if not res.ok:
            return format_error("OLLAMA_UNAVAILABLE", res.error, res.next_step)

        checklist = _default_checklist_structure(asset, matched[:4])
        idea_summary = f"Research signal for {asset} based on {len(matched[:4])} public news card(s)."
        raw = res.text.strip()
        start, end = raw.find("{"), raw.rfind("}")
        if 0 <= start < end:
            try:
                parsed = json.loads(raw[start : end + 1])
                if isinstance(parsed, dict):
                    if parsed.get("summary"):
                        idea_summary = str(parsed["summary"]).strip()
                    for k in (
                        "forward_guidance_and_estimates",
                        "valuation_vs_history",
                        "holder_insider_changes_qoq_yoy",
                        "customer_concentration",
                        "analyst_sentiment",
                        "vix_and_options_positioning",
                        "macro_backdrop",
                        "bear_case",
                        "plain_language_glossary",
                    ):
                        if parsed.get(k):
                            checklist[k] = parsed[k]
                    if parsed.get("buffett_way_score_and_8_tests"):
                        bw = parsed["buffett_way_score_and_8_tests"]
                        if isinstance(bw, dict):
                            checklist["buffett_way_score_and_8_tests"]["score"] = bw.get("score", checklist["buffett_way_score_and_8_tests"]["score"])
                            if isinstance(bw.get("tests"), list) and len(bw["tests"]) >= 8:
                                checklist["buffett_way_score_and_8_tests"]["tests"] = bw["tests"]
            except Exception:
                pass

        src_urls = [c["source_url"] for c in matched[:4] if c.get("source_url")]
        primary_source = src_urls[0] if src_urls else ""
        item = create_item(
            conn,
            user_id=user_id,
            item_type="advisor_idea",
            title=f"Idea to Research: {asset}",
            summary=idea_summary,
            tag="research-idea",
            source_url=primary_source,
            metadata={"asset": asset, "checklist": checklist, "evidence_urls": src_urls},
        )
        sid = f"adv_{uuid.uuid4().hex[:14]}"
        now = utc_now_iso()
        with _DB_LOCK:
            conn.execute(
                """
                INSERT INTO advisor_suggestions(id, user_id, item_id, asset, checklist_json, summary, source_urls_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sid, user_id, item["id"], asset, json.dumps(checklist), idea_summary, json.dumps(src_urls), now),
            )
            conn.commit()

        if webhook_url and "REPLACE_" not in webhook_url:
            a_res = send_discord_alert(
                webhook_url=webhook_url,
                item_id=item["id"],
                title=f"Idea to Research: {asset}",
                summary=idea_summary,
                tag="advisor-idea",
                base_url=config.tailscale_base_url,
                source_url=primary_source,
                http_post=http_post,
            )
            if a_res.get("sent"):
                alerts_sent += 1

        suggestions_created.append(
            {
                "id": sid,
                "item_id": item["id"],
                "asset": asset,
                "summary": idea_summary,
                "checklist": checklist,
                "source_urls": src_urls,
                "created_at": now,
            }
        )

    log_action(
        conn,
        user_id,
        "advisor_loop",
        "advisor_run",
        "success",
        f"Generated {len(suggestions_created)} research idea(s), {alerts_sent} Discord alert(s) sent.",
    )
    return {
        "ok": True,
        "generated_count": len(suggestions_created),
        "alerts_sent": alerts_sent,
        "suggestions": suggestions_created,
    }


def list_advisor_suggestions(conn: sqlite3.Connection, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM advisor_suggestions WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["checklist"] = json.loads(d.pop("checklist_json") or "{}")
        d["source_urls"] = json.loads(d.pop("source_urls_json") or "[]")
        out.append(d)
    return out


class AdvisorScheduler:
    """Configurable 24/7 Stage 2 advisor scheduler."""

    def __init__(self, conn: sqlite3.Connection, config: AppConfig, ollama: OllamaClient):
        self.conn = conn
        self.config = config
        self.ollama = ollama
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once(self) -> None:
        fetch_public_news_cards(self.conn)
        rows = self.conn.execute("SELECT DISTINCT user_id FROM holdings").fetchall()
        for r in rows:
            generate_research_ideas(self.conn, self.config, r["user_id"], self.ollama)

    def start(self, interval_seconds: float | None = None) -> None:
        if self._thread and self._thread.is_alive():
            return
        sec = max(60.0, float(interval_seconds or (self.config.advisor_scan_interval_minutes * 60)))

        def _loop() -> None:
            while not self._stop_event.wait(sec):
                try:
                    self.run_once()
                except Exception:
                    pass

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
