"""Prove-It Scorecard: trigger-enforced append-only decision ledger & 30/90/180d benchmarks."""

from __future__ import annotations

import html
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

import requests

from private_assistant.action_log import log_action
from private_assistant.config import AppConfig
from private_assistant.db import _DB_LOCK, get_user_settings, utc_now_iso
from private_assistant.discord_alerts import send_discord_alert
from private_assistant.guardrails import OutboundGuard, format_error
from private_assistant.items import create_item


VALID_ACTIONS = ("buy", "trim", "rotate", "wait")
HORIZON_DAYS = (30, 90, 180)


def _parse_iso(ts: str) -> datetime:
    clean = (ts or "").strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    dt = datetime.fromisoformat(clean)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def default_public_price_fetcher(symbol: str) -> dict[str, Any]:
    """Fetch public price from Yahoo Finance chart API (used only for public tickers, never holdings secrets)."""
    sym = (symbol or "").strip().upper()
    url = OutboundGuard.validate_url(
        f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=5d&interval=1d",
        purpose="scorecard_price",
        data_scope="public",
        method="GET",
    )
    resp = requests.get(url, headers={"User-Agent": "CortexScorecard/1.0"}, timeout=10)
    if resp.status_code != 200:
        raise RuntimeError(f"Price lookup HTTP {resp.status_code} for {sym}")
    data = resp.json() or {}
    meta = ((data.get("chart") or {}).get("result") or [{}])[0].get("meta") or {}
    price = float(meta.get("regularMarketPrice") or 0.0)
    if price <= 0:
        raise ValueError(f"Invalid price returned for {sym}")
    return {
        "price": price,
        "source": "Yahoo Finance Chart API",
        "timestamp": utc_now_iso(),
    }


def record_call(
    conn: sqlite3.Connection,
    user_id: str,
    asset: str,
    action: str,
    price_at_call: float,
    price_source: str,
    price_timestamp: str,
    reasoning: str,
    source_links: list[str],
    spy_price_at_call: float | None = None,
    position_size_usd: float | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    """Append an immutable decision record to scorecard_ledger."""
    act = (action or "").strip().lower()
    if act not in VALID_ACTIONS:
        raise ValueError(f"Action must be one of {VALID_ACTIONS}, got `{action}`.")
    sym = (asset or "").strip().upper()
    if not sym:
        raise ValueError("Asset symbol is required.")
    if float(price_at_call) <= 0:
        raise ValueError("price_at_call must be positive.")
    if not (price_source or "").strip() or not (price_timestamp or "").strip():
        raise ValueError("price_source and price_timestamp are required for financial data integrity.")
    if not (reasoning or "").strip():
        raise ValueError("reasoning is required.")
    links = [str(u).strip() for u in (source_links or []) if str(u).strip()]
    if not links:
        raise ValueError("At least one named source link is required.")

    entry_id = f"scr_{uuid.uuid4().hex[:14]}"
    ts_created = (created_at or "").strip() or utc_now_iso()
    spy_val = float(spy_price_at_call) if spy_price_at_call is not None else None
    pos_val = float(position_size_usd) if position_size_usd is not None else None

    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO scorecard_ledger(
                id, user_id, created_at, asset, action, price_at_call, price_source,
                price_timestamp, spy_price_at_call, reasoning, source_links_json, position_size_usd
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                entry_id,
                user_id,
                ts_created,
                sym,
                act,
                float(price_at_call),
                price_source.strip(),
                price_timestamp.strip(),
                spy_val,
                reasoning.strip(),
                json.dumps(links),
                pos_val,
            ),
        )
        conn.commit()

    log_action(conn, user_id, "scorecard", "scorecard_record", "success", f"Recorded immutable `{act}` call for {sym} @ {price_at_call} ({price_source}).")
    row = conn.execute("SELECT * FROM scorecard_ledger WHERE id = ?", (entry_id,)).fetchone()
    d = dict(row)
    d["source_links"] = json.loads(d.pop("source_links_json") or "[]")
    return d


def evaluate_due_calls(
    conn: sqlite3.Connection,
    user_id: str,
    price_fetcher: Callable[[str], dict[str, Any]] | None = None,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Auto-score all user calls reaching 30, 90, or 180 days vs SPY buy-and-hold and vs no action."""
    fetcher = price_fetcher or default_public_price_fetcher
    now_dt = _parse_iso(as_of) if as_of else datetime.now(timezone.utc)
    rows = conn.execute("SELECT * FROM scorecard_ledger WHERE user_id = ?", (user_id,)).fetchall()
    evaluated_now: list[dict[str, Any]] = []

    for r in rows:
        created_dt = _parse_iso(r["created_at"])
        age_days = (now_dt - created_dt).total_seconds() / 86400.0
        for horizon in HORIZON_DAYS:
            if age_days < horizon:
                continue
            exists = conn.execute(
                "SELECT id FROM scorecard_evaluations WHERE ledger_id = ? AND horizon_days = ?",
                (r["id"], horizon),
            ).fetchone()
            if exists is not None:
                continue

            asset_quote = fetcher(r["asset"])
            spy_quote = fetcher("SPY")
            curr_asset = float(asset_quote["price"])
            curr_spy = float(spy_quote["price"])
            p0 = float(r["price_at_call"])
            spy0 = float(r["spy_price_at_call"] or curr_spy)

            asset_ret = ((curr_asset - p0) / p0) * 100.0
            spy_ret = ((curr_spy - spy0) / spy0) * 100.0 if spy0 > 0 else 0.0

            act = r["action"]
            if act in ("buy", "rotate"):
                vs_no_action = asset_ret
                alpha_vs_spy = asset_ret - spy_ret
            else:
                # trim or wait: avoiding a drop is positive vs no action
                vs_no_action = -asset_ret
                alpha_vs_spy = vs_no_action - spy_ret

            pos = r["position_size_usd"]
            dollar_impact = round(float(pos) * (vs_no_action / 100.0), 2) if pos is not None else None
            hit = 1 if vs_no_action > 0 else 0
            ev_id = f"ev_{uuid.uuid4().hex[:14]}"

            with _DB_LOCK:
                conn.execute(
                    """
                    INSERT INTO scorecard_evaluations(
                        id, ledger_id, horizon_days, evaluated_at, asset_price,
                        asset_price_source, asset_price_timestamp, spy_price,
                        asset_return_pct, spy_return_pct, alpha_vs_spy_pct,
                        return_vs_no_action_pct, dollar_impact_usd, hit
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ev_id,
                        r["id"],
                        horizon,
                        now_dt.isoformat(timespec="seconds").replace("+00:00", "Z"),
                        curr_asset,
                        str(asset_quote["source"]),
                        str(asset_quote["timestamp"]),
                        curr_spy,
                        round(asset_ret, 3),
                        round(spy_ret, 3),
                        round(alpha_vs_spy, 3),
                        round(vs_no_action, 3),
                        dollar_impact,
                        hit,
                    ),
                )
                conn.commit()
            evaluated_now.append({"ledger_id": r["id"], "asset": r["asset"], "horizon_days": horizon, "hit": bool(hit), "alpha_vs_spy_pct": round(alpha_vs_spy, 3)})

    return {"ok": True, "newly_evaluated_count": len(evaluated_now), "evaluations": evaluated_now}


def get_scorecard_dashboard(conn: sqlite3.Connection, user_id: str) -> dict[str, Any]:
    entries = []
    rows = conn.execute("SELECT * FROM scorecard_ledger WHERE user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()
    total_evals = 0
    total_hits = 0
    total_dollar_impact = 0.0
    alphas: list[float] = []

    for r in rows:
        d = dict(r)
        d["source_links"] = json.loads(d.pop("source_links_json") or "[]")
        evals = [dict(e) for e in conn.execute("SELECT * FROM scorecard_evaluations WHERE ledger_id = ? ORDER BY horizon_days ASC", (r["id"],)).fetchall()]
        d["evaluations"] = evals
        for ev in evals:
            total_evals += 1
            total_hits += int(ev["hit"])
            alphas.append(float(ev["alpha_vs_spy_pct"]))
            if ev["dollar_impact_usd"] is not None:
                total_dollar_impact += float(ev["dollar_impact_usd"])
        entries.append(d)

    hit_rate_pct = round((total_hits / total_evals) * 100.0, 1) if total_evals else 0.0
    avg_alpha = round(sum(alphas) / len(alphas), 2) if alphas else 0.0
    return {
        "ok": True,
        "user_id": user_id,
        "total_calls": len(entries),
        "total_evaluations": total_evals,
        "hit_rate_pct": hit_rate_pct,
        "avg_alpha_vs_spy_pct": avg_alpha,
        "total_dollar_impact_usd": round(total_dollar_impact, 2),
        "entries": entries,
    }


def _safe_http_url(raw: str) -> str:
    clean = (raw or "").strip()
    if clean.startswith("https://") or clean.startswith("http://"):
        return clean
    return ""


def render_scorecard_html(
    dashboard: dict[str, Any],
    markets_signals: list[dict[str, Any]] | None = None,
    markets_attribution: dict[str, Any] | None = None,
) -> str:
    """Render a self-contained, live-updating Glassmorphism 2.0 Prove-It Scorecard & Attribution Dashboard."""
    entries = list(dashboard.get("entries") or [])
    signals = list(markets_signals or [])
    attr = dict(markets_attribution or {})

    total_calls = int(dashboard.get("total_calls") or 0)
    total_evals = int(dashboard.get("total_evaluations") or 0)
    hit_rate = float(dashboard.get("hit_rate_pct") or 0.0)
    avg_alpha = float(dashboard.get("avg_alpha_vs_spy_pct") or 0.0)
    dollar_impact = float(dashboard.get("total_dollar_impact_usd") or 0.0)

    sig_count = int(attr.get("total_events") or len(signals))
    useful_rate = attr.get("useful_rate_pct")
    useful_txt = f"{float(useful_rate):.1f}%" if useful_rate is not None else "Unrated"
    guide_open_attr = " open" if total_calls == 0 else ""

    call_cards_html: list[str] = []
    for e in entries:
        act = str(e.get("action") or "").lower()
        act_cls = "pill-ok" if act == "buy" else ("pill-info" if act == "rotate" else ("pill-warn" if act == "trim" else "pill-muted"))
        links = [u for u in (e.get("source_links") or []) if _safe_http_url(str(u))]
        link_html = f'<a class="src-link" href="{html.escape(_safe_http_url(str(links[0])))}" target="_blank" rel="noopener">Source &#8599;</a>' if links else ""
        size_txt = f" &bull; Size: ${float(e['position_size_usd']):,.0f}" if e.get("position_size_usd") is not None else ""
        evals = e.get("evaluations") or []
        if evals:
            ev_chips = "".join(
                f'<span class="pill {"pill-ok" if ev.get("hit") else "pill-bad"}">{int(ev["horizon_days"])}d: {"HIT" if ev.get("hit") else "MISS"} '
                f'(Alpha {float(ev.get("alpha_vs_spy_pct") or 0.0):+.2f}% | vs Hold {float(ev.get("return_vs_no_action_pct") or 0.0):+.2f}%)</span>'
                for ev in evals
            )
        else:
            ev_chips = '<span class="pill pill-muted">Pending 30 / 90 / 180d horizon</span>'

        call_cards_html.append(
            f'<article class="glass item-card" data-call-action="{html.escape(act)}">'
            f'<div class="item-top"><div class="item-title-row">'
            f'<strong class="sym">{html.escape(str(e.get("asset") or ""))}</strong>'
            f'<span class="pill {act_cls}">{html.escape(act.upper())}</span>'
            f'<span class="meta-text">{html.escape(str(e.get("created_at") or "")[:10])}</span>'
            f'</div><div class="meta-text">${float(e.get("price_at_call") or 0.0):,.2f} <span style="opacity:0.75">({html.escape(str(e.get("price_source") or ""))}{size_txt})</span> {link_html}</div></div>'
            f'<p class="thesis">{html.escape(str(e.get("reasoning") or ""))}</p>'
            f'<div class="chip-row">{ev_chips}</div>'
            f'</article>'
        )
    calls_body = "\n".join(call_cards_html) or (
        '<div class="glass empty-box">'
        '<div><strong>No manual calls recorded yet.</strong> Log your first <code>BUY / TRIM / ROTATE / WAIT</code> thesis above — Cortex freezes it in SQLite and benchmarks it against <code>SPY</code> at 30, 90, and 180 days.</div>'
        '</div>'
    )

    sig_cards_html: list[str] = []
    for s in signals[:20]:
        memo = s.get("memo") if isinstance(s.get("memo"), dict) else {}
        bw_score = ((memo.get("buffett_way_8_tests") or {}).get("score")) or "N/A"
        verdict = str(s.get("ollama_verdict") or "wait").upper()
        v_cls = "pill-ok" if verdict == "CONFIRM" else ("pill-bad" if verdict == "VETO" else "pill-warn")
        px_val = s.get("price_at_event")
        px_txt = f"${float(px_val):,.2f}" if px_val is not None else "N/A"
        h_act = str(s.get("human_action") or "")
        u_flag = s.get("useful_flag")
        ev_str = " ".join(
            f'<span class="pill {"pill-ok" if float(ev.get("alpha_vs_spy_pct") or 0.0) >= 0 else "pill-bad"}">{int(ev["horizon_days"])}d: {float(ev.get("alpha_vs_spy_pct") or 0.0):+.2f}% vs SPY</span>'
            for ev in (s.get("evaluations") or [])
        ) or '<span class="pill pill-muted">Pending 30 / 90d eval</span>'
        eid = str(s.get("id") or "")
        sig_cards_html.append(
            f'<article class="glass item-card" data-signal-id="{html.escape(eid)}">'
            f'<div class="item-top"><div class="item-title-row">'
            f'<strong class="sym">{html.escape(str(s.get("ticker") or ""))}</strong>'
            f'<span class="pill pill-info">{html.escape(str(s.get("rule_name") or ""))}</span>'
            f'<span class="pill {v_cls}">{html.escape(verdict)}</span>'
            f'<span class="meta-text">Buffett: {html.escape(str(bw_score))}</span>'
            f'</div><div class="meta-text">{html.escape(px_txt)} &bull; {html.escape(str(s.get("price_source") or ""))} ({html.escape(str(s.get("price_timestamp") or ""))})</div></div>'
            f'<p class="thesis">{html.escape(str(memo.get("observation") or s.get("rule_verdict") or ""))}</p>'
            f'<p class="ctx-line">{html.escape(str(memo.get("plain_language_context") or ""))}</p>'
            f'<div class="chip-row">{ev_str}</div>'
            f'<div class="fb-row">'
            f'<button type="button" class="btn fb-btn {"fb-useful" if (h_act == "monitoring" and u_flag is True) else ""}" onclick="window.CortexScorecard && CortexScorecard.sendFeedback(\'{html.escape(eid)}\', \'monitoring\', true)">Useful</button>'
            f'<button type="button" class="btn fb-btn {"fb-acted" if h_act == "acted" else ""}" onclick="window.CortexScorecard && CortexScorecard.sendFeedback(\'{html.escape(eid)}\', \'acted\', true)">Acted</button>'
            f'<button type="button" class="btn fb-btn {"fb-noise" if h_act == "rejected_noise" else ""}" onclick="window.CortexScorecard && CortexScorecard.sendFeedback(\'{html.escape(eid)}\', \'rejected_noise\', false)">Noise</button>'
            f'</div></article>'
        )
    signals_body = "\n".join(sig_cards_html) or '<div class="glass empty-box">No automated Markets v7.4 signal events logged yet.</div>'

    bootstrap_payload = {"scorecard": dashboard, "signals": signals, "attribution": attr}
    bootstrap_json = json.dumps(bootstrap_payload, default=str).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Prove-It Scorecard &bull; Cortex</title>
<style>
:root {{
  --bg: #070b14;
  --surface: rgba(15, 23, 42, 0.72);
  --tile: rgba(255, 255, 255, 0.038);
  --border: rgba(255, 255, 255, 0.095);
  --border-glow: rgba(56, 189, 248, 0.36);
  --text: #f8fafc;
  --text-sec: #9cb0c9;
  --text-muted: #70829a;
  --cyan: #38bdf8;
  --emerald: #10b981;
  --amber: #f59e0b;
  --rose: #fb7185;
  --mono: ui-monospace, 'Cascadia Mono', 'JetBrains Mono', Consolas, monospace;
  --sans: 'Plus Jakarta Sans', 'Inter', system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
}}
*, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{
  min-height: 100%;
  background: var(--bg);
  color: var(--text);
  font-family: var(--sans);
  -webkit-font-smoothing: antialiased;
  overflow-x: hidden;
}}
body {{
  background-image:
    radial-gradient(circle at 15% -6%, rgba(56, 189, 248, 0.16), transparent 44%),
    radial-gradient(circle at 88% 8%, rgba(16, 185, 129, 0.11), transparent 40%),
    radial-gradient(circle at 50% 100%, rgba(99, 102, 241, 0.08), transparent 46%);
  padding: clamp(12px, 2.4vw, 28px);
}}
.shell {{ max-width: 1240px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }}
.glass {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  backdrop-filter: blur(20px);
  -webkit-backdrop-filter: blur(20px);
  box-shadow: 0 18px 46px -18px rgba(0, 0, 0, 0.78), inset 0 1px 0 rgba(255, 255, 255, 0.11);
}}
.topbar {{
  position: sticky; top: 10px; z-index: 20;
  padding: 14px 18px;
  display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px;
  background: rgba(10, 15, 28, 0.88);
}}
.brand-row {{ display: flex; align-items: center; flex-wrap: wrap; gap: 10px; min-width: 0; }}
.brand-mark {{
  width: 34px; height: 34px; border-radius: 10px; display: grid; place-items: center;
  background: linear-gradient(135deg, rgba(16, 185, 129, 0.35), rgba(56, 189, 248, 0.25));
  border: 1px solid rgba(16, 185, 129, 0.45); color: #6ee7b7; font-weight: 800; flex-shrink: 0;
}}
h1 {{ font-size: clamp(1.05rem, 2.2vw, 1.38rem); font-weight: 700; letter-spacing: -0.02em; }}
h2 {{ font-size: 0.95rem; font-weight: 700; color: var(--text); letter-spacing: 0.01em; }}
.controls, .nav-links, .filter-row, .fb-row, .chip-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: 7px; }}
.btn, .nav-a {{
  appearance: none; border: 1px solid var(--border); background: rgba(255, 255, 255, 0.045);
  color: var(--text-sec); border-radius: 999px; padding: 6px 12px; font-size: 0.78rem; font-weight: 600;
  font-family: var(--sans); cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; gap: 6px;
  transition: border-color .18s ease, background .18s ease, color .18s ease;
}}
.btn:hover, .nav-a:hover {{ border-color: var(--border-glow); background: rgba(56, 189, 248, 0.14); color: var(--text); }}
.btn-primary {{ border-color: rgba(56, 189, 248, 0.5); background: rgba(56, 189, 248, 0.16); color: #bae6fd; }}
.filter-active {{ border-color: rgba(56, 189, 248, 0.55); background: rgba(56, 189, 248, 0.2); color: var(--text); }}
.fb-useful {{ background: rgba(56, 189, 248, 0.24); border-color: #38bdf8; color: #e0f2fe; }}
.fb-acted {{ background: rgba(16, 185, 129, 0.24); border-color: #10b981; color: #d1fae5; }}
.fb-noise {{ background: rgba(251, 113, 133, 0.24); border-color: #fb7185; color: #ffe4e6; }}
.pill {{
  display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px; border-radius: 999px;
  font-size: 0.71rem; font-weight: 700; letter-spacing: 0.04em; text-transform: uppercase; border: 1px solid transparent;
}}
.pill-ok {{ background: rgba(16, 185, 129, 0.15); border-color: rgba(16, 185, 129, 0.4); color: #34d399; }}
.pill-warn {{ background: rgba(245, 158, 11, 0.15); border-color: rgba(245, 158, 11, 0.42); color: #fbbf24; }}
.pill-bad {{ background: rgba(251, 113, 133, 0.16); border-color: rgba(251, 113, 133, 0.42); color: #fda4af; }}
.pill-info {{ background: rgba(56, 189, 248, 0.14); border-color: rgba(56, 189, 248, 0.36); color: #7dd3fc; }}
.pill-muted {{ background: rgba(255, 255, 255, 0.05); border-color: rgba(255, 255, 255, 0.11); color: var(--text-sec); }}
details.guide {{ padding: 14px 18px; }}
details.guide summary {{ cursor: pointer; font-weight: 700; font-size: 0.88rem; color: #7dd3fc; }}
.guide-grid {{
  margin-top: 12px; display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr)); gap: 10px;
}}
.guide-card {{ padding: 12px 14px; border-radius: 12px; background: var(--tile); border: 1px solid rgba(255, 255, 255, 0.07); font-size: 0.8rem; color: var(--text-sec); line-height: 1.5; }}
.guide-card strong {{ display: block; color: var(--text); margin-bottom: 4px; }}
.form-card {{ padding: 16px 18px; }}
.is-hidden {{ display: none !important; }}
.form-grid {{
  display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 155px), 1fr)); gap: 9px; margin: 10px 0;
}}
input, select {{
  width: 100%; padding: 8px 10px; border-radius: 8px; border: 1px solid rgba(255, 255, 255, 0.14);
  background: rgba(7, 11, 20, 0.85); color: var(--text); font-size: 0.82rem; font-family: var(--sans);
}}
.kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 195px), 1fr)); gap: 12px; }}
.kpi-card {{ padding: 15px 17px; display: flex; flex-direction: column; gap: 7px; }}
.kpi-label {{ font-size: 0.71rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.06em; color: var(--text-muted); }}
.kpi-val {{ font-size: clamp(1.18rem, 2.2vw, 1.5rem); font-weight: 700; letter-spacing: -0.02em; overflow-wrap: anywhere; }}
.kpi-sub {{ font-size: 0.77rem; color: var(--text-sec); overflow-wrap: anywhere; }}
.bar-track {{ width: 100%; height: 6px; border-radius: 999px; background: rgba(255, 255, 255, 0.08); overflow: hidden; }}
.bar-fill {{ height: 100%; border-radius: 999px; background: linear-gradient(90deg, var(--cyan), var(--emerald)); }}
.sec-head {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; }}
.list-col {{ display: flex; flex-direction: column; gap: 10px; }}
.item-card {{ padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; min-width: 0; }}
.item-top {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; }}
.item-title-row {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
.sym {{ font-size: 0.98rem; color: var(--cyan); font-weight: 700; }}
.meta-text {{ font-size: 0.77rem; color: var(--text-sec); overflow-wrap: anywhere; }}
.thesis {{ font-size: 0.85rem; color: var(--text); line-height: 1.48; overflow-wrap: anywhere; }}
.ctx-line {{ font-size: 0.79rem; color: var(--text-sec); line-height: 1.45; overflow-wrap: anywhere; }}
.src-link {{ color: var(--cyan); text-decoration: none; font-weight: 600; margin-left: 6px; }}
.empty-box {{ padding: 16px; font-size: 0.84rem; color: var(--text-sec); line-height: 1.5; }}
.attr-strip {{
  padding: 12px 16px; display: flex; flex-wrap: wrap; gap: 14px; align-items: center; font-size: 0.81rem; color: var(--text-sec);
}}
.rule-bars {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: 8px; }}
.rule-pill-box {{ padding: 9px 12px; border-radius: 10px; background: var(--tile); border: 1px solid rgba(255, 255, 255, 0.06); font-size: 0.77rem; }}
code {{ font-family: var(--mono); font-size: 0.77rem; background: rgba(255, 255, 255, 0.07); padding: 1px 6px; border-radius: 5px; color: #7dd3fc; }}
.toast {{ padding: 10px 14px; border-radius: 10px; font-size: 0.82rem; border: 1px solid rgba(56, 189, 248, 0.35); background: rgba(56, 189, 248, 0.12); color: #e0f2fe; }}
.foot {{ display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px; padding: 4px 6px 12px; font-size: 0.76rem; color: var(--text-muted); }}
@media (max-width: 640px) {{
  .topbar {{ position: static; padding: 12px 14px; }}
  .controls, .nav-links {{ width: 100%; }}
}}
</style>
</head>
<body>
  <div class="shell">
    <header class="glass topbar">
      <div class="brand-row">
        <div class="brand-mark">P</div>
        <div>
          <h1>Prove-It Scorecard</h1>
          <div style="font-size:0.75rem;color:var(--text-muted);">Decision Accountability &amp; 30 / 90 / 180-Day Benchmark vs SPY</div>
        </div>
        <span class="pill pill-ok">Immutable Ledger</span>
      </div>
      <div class="controls">
        <button type="button" id="btnToggleRecordForm" class="btn btn-primary">+ Record Call</button>
        <button type="button" id="btnEvaluateDue" class="btn">Evaluate Due Calls</button>
        <button type="button" id="btnRefreshScorecard" class="btn">Refresh</button>
        <nav class="nav-links" aria-label="Scorecard navigation">
          <a class="nav-a" href="/">Home</a>
          <a class="nav-a" href="/health">Health</a>
          <a class="nav-a" href="/api/scorecard">JSON</a>
        </nav>
      </div>
    </header>

    <div id="scToast" class="toast is-hidden"></div>

    <details class="glass guide"{guide_open_attr}>
      <summary>What Is the Prove-It Scorecard &amp; How Does It Help Me?</summary>
      <div class="guide-grid">
        <div class="guide-card">
          <strong>1. Tamper-Proof Track Record</strong>
          Every manual <code>BUY / TRIM / ROTATE / WAIT</code> thesis you log (and every Markets alert) is locked in local SQLite — database triggers block edits or deletions so hindsight can never rewrite past calls.
        </div>
        <div class="guide-card">
          <strong>2. Automatic 30 / 90 / 180-Day Benchmark vs SPY</strong>
          When a call matures to 30, 90, or 180 days, click <em>Evaluate Due Calls</em> (or wait for Sunday self-review). Cortex measures your return vs. doing nothing AND vs. buying <code>SPY</code> (true Alpha).
        </div>
        <div class="guide-card">
          <strong>3. Separate Real Edge From Noise</strong>
          Click <em>Useful</em>, <em>Acted</em>, or <em>Noise</em> on automated Markets signals below so Cortex tracks which deterministic rules + local Ollama verdicts actually outperform.
        </div>
      </div>
    </details>

    <section id="scRecordCard" class="glass form-card is-hidden" aria-label="Record immutable call">
      <div class="sec-head">
        <h2>Record New Immutable Decision</h2>
        <button type="button" id="btnCloseRecordForm" class="btn">Cancel</button>
      </div>
      <div class="form-grid">
        <input type="text" id="scAsset" placeholder="Ticker (e.g. AAPL)" maxlength="16">
        <select id="scAction">
          <option value="buy">BUY</option>
          <option value="trim">TRIM</option>
          <option value="rotate">ROTATE</option>
          <option value="wait">WAIT</option>
        </select>
        <input type="number" step="any" id="scPrice" placeholder="Price at call ($)">
        <input type="text" id="scPriceSource" value="Yahoo Finance" placeholder="Price source">
        <input type="url" id="scSourceLink" placeholder="Evidence URL (https://...)">
        <input type="number" step="any" id="scSizeUsd" placeholder="Position size $ (optional)">
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;">
        <input type="text" id="scReasoning" placeholder="Thesis &amp; invalidation criteria (required)..." style="flex:1 1 260px;">
        <button type="button" id="btnSubmitCall" class="btn btn-primary">Save Immutable Call</button>
      </div>
    </section>

    <section class="kpi-grid" aria-label="Scorecard KPIs">
      <div class="glass kpi-card">
        <div class="kpi-label">Recorded Calls</div>
        <div class="kpi-val" id="kpiTotalCalls">{total_calls}</div>
        <div class="kpi-sub" id="kpiEvalCount">{total_evals} horizon evaluation(s)</div>
      </div>
      <div class="glass kpi-card">
        <div class="kpi-label">Call Hit Rate</div>
        <div class="kpi-val" id="kpiHitRate">{hit_rate:.1f}%</div>
        <div class="bar-track"><div id="kpiHitBar" class="bar-fill" style="width:{min(100.0, max(0.0, hit_rate)):.1f}%;"></div></div>
      </div>
      <div class="glass kpi-card">
        <div class="kpi-label">Avg Alpha vs SPY</div>
        <div class="kpi-val" id="kpiAvgAlpha" style="color:{"#34d399" if avg_alpha >= 0 else "#fda4af"};">{avg_alpha:+.2f}%</div>
        <div class="kpi-sub">Across all matured 30/90/180d windows</div>
      </div>
      <div class="glass kpi-card">
        <div class="kpi-label">Modeled Local Impact</div>
        <div class="kpi-val" id="kpiDollarImpact">${dollar_impact:,.2f}</div>
        <div class="kpi-sub">Sum of sized decision outcomes</div>
      </div>
      <div class="glass kpi-card">
        <div class="kpi-label">Markets v7.4 Signals</div>
        <div class="kpi-val" id="kpiSignalsCount">{sig_count}</div>
        <div class="kpi-sub" id="kpiSignalsSub">Useful: {html.escape(useful_txt)} &bull; Cloud: $0.00</div>
      </div>
    </section>

    <section class="list-col" aria-label="Recorded calls ledger">
      <div class="sec-head">
        <h2>Your Recorded Calls (<code>scorecard_ledger</code>)</h2>
        <div class="filter-row" id="callFilters">
          <button type="button" class="btn filter-active" data-filter="all">All</button>
          <button type="button" class="btn" data-filter="buy">BUY</button>
          <button type="button" class="btn" data-filter="trim">TRIM</button>
          <button type="button" class="btn" data-filter="rotate">ROTATE</button>
          <button type="button" class="btn" data-filter="wait">WAIT</button>
        </div>
      </div>
      <div id="callsList" class="list-col">{calls_body}</div>
    </section>

    <section class="list-col" aria-label="Automated Markets signal attribution">
      <div class="sec-head">
        <h2>Automated Markets Signal Attribution (<code>signal_attribution_ledger</code>)</h2>
        <a class="nav-a" href="/api/markets/signals">Signals JSON</a>
      </div>
      <div id="attrStrip" class="glass attr-strip">
        <span>Loading attribution metrics...</span>
      </div>
      <div id="ruleBreakdown" class="rule-bars"></div>
      <div id="signalsList" class="list-col">{signals_body}</div>
    </section>

    <footer class="foot">
      <span>Append-only SQLite WAL &bull; Zero cloud AI spend ($0.00) &bull; Strict per-user isolation</span>
      <span>Routes: <a href="/api/scorecard" style="color:var(--cyan);text-decoration:none;">/api/scorecard</a> &bull; <a href="/api/markets/attribution" style="color:var(--cyan);text-decoration:none;">/api/markets/attribution</a></span>
    </footer>
  </div>

  <script id="scorecardBootstrap" type="application/json">{bootstrap_json}</script>
  <script>
  (() => {{
    const escapeHtml = (v) => String(v ?? '')
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
    const safeUrl = (u) => {{
      const raw = String(u ?? '').trim();
      const lower = raw.toLowerCase();
      return (lower.startsWith('https://') || lower.startsWith('http://')) ? raw : '';
    }};
    const fmtAlpha = (v) => (v === null || v === undefined || Number.isNaN(Number(v))) ? 'Pending' : `${{Number(v) >= 0 ? '+' : ''}}${{Number(v).toFixed(2)}}%`;

    let state = {{ scorecard: {{}}, signals: [], attribution: {{}}, filter: 'all' }};
    try {{
      const boot = JSON.parse(document.getElementById('scorecardBootstrap').textContent || '{{}}');
      state = {{ ...state, ...boot }};
    }} catch (_) {{}}

    const showToast = (msg, isErr = false) => {{
      const el = document.getElementById('scToast');
      if (!el) return;
      el.textContent = msg;
      el.style.borderColor = isErr ? 'rgba(251,113,133,0.45)' : 'rgba(16,185,129,0.45)';
      el.style.background = isErr ? 'rgba(251,113,133,0.12)' : 'rgba(16,185,129,0.12)';
      el.classList.remove('is-hidden');
    }};

    function renderCalls() {{
      const dash = state.scorecard || {{}};
      const elCalls = document.getElementById('kpiTotalCalls');
      if (elCalls) elCalls.textContent = String(Number(dash.total_calls || 0));
      const elEvs = document.getElementById('kpiEvalCount');
      if (elEvs) elEvs.textContent = `${{Number(dash.total_evaluations || 0)}} horizon evaluation(s)`;
      const hr = Number(dash.hit_rate_pct || 0);
      const elHr = document.getElementById('kpiHitRate');
      if (elHr) elHr.textContent = `${{hr.toFixed(1)}}%`;
      const elBar = document.getElementById('kpiHitBar');
      if (elBar) elBar.style.width = `${{Math.min(100, Math.max(0, hr))}}%`;
      const aa = Number(dash.avg_alpha_vs_spy_pct || 0);
      const elAa = document.getElementById('kpiAvgAlpha');
      if (elAa) {{
        elAa.textContent = `${{aa >= 0 ? '+' : ''}}${{aa.toFixed(2)}}%`;
        elAa.style.color = aa >= 0 ? '#34d399' : '#fda4af';
      }}
      const elDi = document.getElementById('kpiDollarImpact');
      if (elDi) elDi.textContent = `$${{Number(dash.total_dollar_impact_usd || 0).toLocaleString(undefined, {{ minimumFractionDigits: 2, maximumFractionDigits: 2 }})}}`;

      const listEl = document.getElementById('callsList');
      if (!listEl) return;
      const entries = (Array.isArray(dash.entries) ? dash.entries : []).filter((e) => state.filter === 'all' || String(e.action || '').toLowerCase() === state.filter);
      if (!entries.length) {{
        listEl.innerHTML = `<div class="glass empty-box">No recorded calls match filter <code>${{escapeHtml(state.filter.toUpperCase())}}</code>. Click <strong>+ Record Call</strong> to freeze a thesis.</div>`;
        return;
      }}
      listEl.innerHTML = entries.map((e) => {{
        const act = String(e.action || '').toLowerCase();
        const actCls = act === 'buy' ? 'pill-ok' : (act === 'rotate' ? 'pill-info' : (act === 'trim' ? 'pill-warn' : 'pill-muted'));
        const links = Array.isArray(e.source_links) ? e.source_links : [];
        const srcUrl = safeUrl(links[0] || '');
        const linkHtml = srcUrl ? `<a class="src-link" href="${{escapeHtml(srcUrl)}}" target="_blank" rel="noopener">Source &#8599;</a>` : '';
        const sizeTxt = e.position_size_usd !== null && e.position_size_usd !== undefined ? ` &bull; Size: $${{Number(e.position_size_usd).toLocaleString()}}` : '';
        const evals = Array.isArray(e.evaluations) ? e.evaluations : [];
        const evChips = evals.length
          ? evals.map((ev) => `<span class="pill ${{ev.hit ? 'pill-ok' : 'pill-bad'}}">${{Number(ev.horizon_days)}}d: ${{ev.hit ? 'HIT' : 'MISS'}} (Alpha ${{fmtAlpha(ev.alpha_vs_spy_pct)}} | vs Hold ${{fmtAlpha(ev.return_vs_no_action_pct)}})</span>`).join('')
          : '<span class="pill pill-muted">Pending 30 / 90 / 180d horizon</span>';
        return `<article class="glass item-card" data-call-action="${{escapeHtml(act)}}">` +
          `<div class="item-top"><div class="item-title-row"><strong class="sym">${{escapeHtml(e.asset || '')}}</strong>` +
          `<span class="pill ${{actCls}}">${{escapeHtml(act.toUpperCase())}}</span><span class="meta-text">${{escapeHtml(String(e.created_at || '').slice(0, 10))}}</span></div>` +
          `<div class="meta-text">$${{Number(e.price_at_call || 0).toFixed(2)}} <span style="opacity:0.75">(${{escapeHtml(e.price_source || '')}}${{sizeTxt}})</span> ${{linkHtml}}</div></div>` +
          `<p class="thesis">${{escapeHtml(e.reasoning || '')}}</p>` +
          `<div class="chip-row">${{evChips}}</div></article>`;
      }}).join('');
    }}

    function renderAttributionAndSignals() {{
      const attr = state.attribution || {{}};
      const signals = Array.isArray(state.signals) ? state.signals : [];
      const kpiCnt = document.getElementById('kpiSignalsCount');
      if (kpiCnt) kpiCnt.textContent = String(Number(attr.total_events !== undefined ? attr.total_events : signals.length));
      const kpiSub = document.getElementById('kpiSignalsSub');
      const uRate = attr.useful_rate_pct !== null && attr.useful_rate_pct !== undefined ? `${{Number(attr.useful_rate_pct).toFixed(1)}}%` : 'Unrated';
      if (kpiSub) kpiSub.textContent = `Useful: ${{uRate}} • Cloud: $${{Number(attr.total_cloud_cost_usd || 0).toFixed(2)}}`;

      const strip = document.getElementById('attrStrip');
      if (strip) {{
        strip.innerHTML =
          `<span><strong>Rule-Only Alpha:</strong> ${{escapeHtml(fmtAlpha(attr.rule_only_avg_alpha_pct))}}</span>` +
          `<span><strong>Ollama Confirm Alpha:</strong> ${{escapeHtml(fmtAlpha(attr.ollama_confirm_avg_alpha_pct))}}</span>` +
          `<span><strong>Ollama Veto Accuracy:</strong> ${{attr.ollama_veto_accuracy_pct !== null && attr.ollama_veto_accuracy_pct !== undefined ? `${{Number(attr.ollama_veto_accuracy_pct).toFixed(1)}}%` : 'Pending'}}</span>` +
          `<span><strong>Useful Rate:</strong> ${{escapeHtml(uRate)}}</span>`;
      }}

      const rb = document.getElementById('ruleBreakdown');
      const byRule = Array.isArray(attr.by_rule) ? attr.by_rule : [];
      if (rb) {{
        rb.innerHTML = byRule.map((r) => {{
          const noise = r.noise_rate_pct !== null && r.noise_rate_pct !== undefined ? `${{Number(r.noise_rate_pct).toFixed(1)}}%` : 'N/A';
          return `<div class="rule-pill-box"><strong><code>${{escapeHtml(r.rule_name || '')}}</code></strong> &bull; Events: ${{Number(r.events || 0)}} &bull; Noise: ${{escapeHtml(noise)}} &bull; Alpha: ${{escapeHtml(fmtAlpha(r.avg_alpha_vs_spy_pct))}}</div>`;
        }}).join('');
      }}

      const sigEl = document.getElementById('signalsList');
      if (!sigEl) return;
      if (!signals.length) {{
        sigEl.innerHTML = '<div class="glass empty-box">No automated Markets v7.4 signal events logged yet.</div>';
        return;
      }}
      sigEl.innerHTML = signals.slice(0, 20).map((s) => {{
        const memo = (s.memo && typeof s.memo === 'object') ? s.memo : {{}};
        const bwScore = (memo.buffett_way_8_tests && memo.buffett_way_8_tests.score) ? memo.buffett_way_8_tests.score : 'N/A';
        const verdict = String(s.ollama_verdict || 'wait').toUpperCase();
        const vCls = verdict === 'CONFIRM' ? 'pill-ok' : (verdict === 'VETO' ? 'pill-bad' : 'pill-warn');
        const pxTxt = s.price_at_event !== null && s.price_at_event !== undefined ? `$${{Number(s.price_at_event).toFixed(2)}}` : 'N/A';
        const hAct = String(s.human_action || '');
        const eid = String(s.id || '');
        const evChips = Array.isArray(s.evaluations) && s.evaluations.length
          ? s.evaluations.map((ev) => `<span class="pill ${{Number(ev.alpha_vs_spy_pct || 0) >= 0 ? 'pill-ok' : 'pill-bad'}}">${{Number(ev.horizon_days)}}d: ${{fmtAlpha(ev.alpha_vs_spy_pct)}} vs SPY</span>`).join('')
          : '<span class="pill pill-muted">Pending 30 / 90d eval</span>';
        return `<article class="glass item-card" data-signal-id="${{escapeHtml(eid)}}">` +
          `<div class="item-top"><div class="item-title-row"><strong class="sym">${{escapeHtml(s.ticker || '')}}</strong>` +
          `<span class="pill pill-info">${{escapeHtml(s.rule_name || '')}}</span><span class="pill ${{vCls}}">${{escapeHtml(verdict)}}</span>` +
          `<span class="meta-text">Buffett: ${{escapeHtml(bwScore)}}</span></div>` +
          `<div class="meta-text">${{escapeHtml(pxTxt)}} &bull; ${{escapeHtml(s.price_source || '')}} (${{escapeHtml(s.price_timestamp || '')}})</div></div>` +
          `<p class="thesis">${{escapeHtml(memo.observation || s.rule_verdict || '')}}</p>` +
          `<p class="ctx-line">${{escapeHtml(memo.plain_language_context || '')}}</p>` +
          `<div class="chip-row">${{evChips}}</div>` +
          `<div class="fb-row">` +
          `<button type="button" class="btn fb-btn ${{hAct === 'monitoring' && s.useful_flag === true ? 'fb-useful' : ''}}" onclick="window.CortexScorecard && CortexScorecard.sendFeedback('${{escapeHtml(eid)}}', 'monitoring', true)">Useful</button>` +
          `<button type="button" class="btn fb-btn ${{hAct === 'acted' ? 'fb-acted' : ''}}" onclick="window.CortexScorecard && CortexScorecard.sendFeedback('${{escapeHtml(eid)}}', 'acted', true)">Acted</button>` +
          `<button type="button" class="btn fb-btn ${{hAct === 'rejected_noise' ? 'fb-noise' : ''}}" onclick="window.CortexScorecard && CortexScorecard.sendFeedback('${{escapeHtml(eid)}}', 'rejected_noise', false)">Noise</button>` +
          `</div></article>`;
      }}).join('');
    }}

    async function refreshAll() {{
      try {{
        const [rSc, rSig] = await Promise.all([
          fetch('/api/scorecard', {{ credentials: 'same-origin', cache: 'no-store' }}),
          fetch('/api/markets/signals?limit=25', {{ credentials: 'same-origin', cache: 'no-store' }})
        ]);
        if (rSc.ok) state.scorecard = await rSc.json();
        if (rSig.ok) {{
          const sd = await rSig.json();
          state.signals = sd.signals || [];
          state.attribution = sd.attribution || {{}};
        }}
        renderCalls();
        renderAttributionAndSignals();
      }} catch (_) {{}}
    }}

    const formCard = document.getElementById('scRecordCard');
    const toggleBtn = document.getElementById('btnToggleRecordForm');
    const closeBtn = document.getElementById('btnCloseRecordForm');
    if (toggleBtn && formCard) toggleBtn.addEventListener('click', () => formCard.classList.toggle('is-hidden'));
    if (closeBtn && formCard) closeBtn.addEventListener('click', () => formCard.classList.add('is-hidden'));

    const submitBtn = document.getElementById('btnSubmitCall');
    if (submitBtn) {{
      submitBtn.addEventListener('click', async () => {{
        const asset = (document.getElementById('scAsset').value || '').trim().toUpperCase();
        const action = document.getElementById('scAction').value || 'buy';
        const priceAtCall = parseFloat(document.getElementById('scPrice').value || '0');
        const priceSource = (document.getElementById('scPriceSource').value || 'Yahoo Finance').trim();
        const sourceLink = (document.getElementById('scSourceLink').value || '').trim();
        const sizeRaw = (document.getElementById('scSizeUsd').value || '').trim();
        const reasoning = (document.getElementById('scReasoning').value || '').trim();
        const payload = {{
          asset, action, price_at_call: priceAtCall, price_source: priceSource,
          price_timestamp: new Date().toISOString(), source_links: sourceLink ? [sourceLink] : [], reasoning
        }};
        if (sizeRaw !== '' && !Number.isNaN(Number(sizeRaw))) payload.position_size_usd = Number(sizeRaw);
        const resp = await fetch('/api/scorecard', {{
          method: 'POST', credentials: 'same-origin',
          headers: {{ 'Content-Type': 'application/json' }}, body: JSON.stringify(payload)
        }});
        const data = await resp.json().catch(() => ({{}}));
        if (!resp.ok) {{ showToast(data.error || 'Could not record call.', true); return; }}
        ['scAsset', 'scPrice', 'scSourceLink', 'scSizeUsd', 'scReasoning'].forEach((id) => {{ document.getElementById(id).value = ''; }});
        if (formCard) formCard.classList.add('is-hidden');
        showToast(`Recorded immutable ${{action.toUpperCase()}} call for ${{asset}}.`);
        await refreshAll();
      }});
    }}

    const evalBtn = document.getElementById('btnEvaluateDue');
    if (evalBtn) {{
      evalBtn.addEventListener('click', async () => {{
        const resp = await fetch('/api/scorecard/evaluate', {{ method: 'POST', credentials: 'same-origin', headers: {{ 'Content-Type': 'application/json' }}, body: '{{}}' }});
        const data = await resp.json().catch(() => ({{}}));
        showToast(resp.ok ? `Evaluated ${{Number(data.newly_evaluated_count || 0)}} newly matured horizon(s).` : (data.error || 'Evaluation failed.'), !resp.ok);
        await refreshAll();
      }});
    }}

    const refBtn = document.getElementById('btnRefreshScorecard');
    if (refBtn) refBtn.addEventListener('click', () => refreshAll());

    document.querySelectorAll('#callFilters [data-filter]').forEach((btn) => {{
      btn.addEventListener('click', () => {{
        state.filter = btn.getAttribute('data-filter') || 'all';
        document.querySelectorAll('#callFilters [data-filter]').forEach((b) => b.classList.toggle('filter-active', b === btn));
        renderCalls();
      }});
    }});

    window.CortexScorecard = {{
      refreshAll,
      sendFeedback: async (eventId, humanAction, usefulFlag) => {{
        const resp = await fetch('/api/markets/feedback', {{
          method: 'POST', credentials: 'same-origin', headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ event_id: eventId, human_action: humanAction, useful_flag: Boolean(usefulFlag) }})
        }});
        const data = await resp.json().catch(() => ({{}}));
        if (!resp.ok) {{ showToast(data.error || 'Feedback save failed.', true); return; }}
        showToast(`Saved feedback (${{humanAction}}).`);
        await refreshAll();
      }}
    }};

    renderCalls();
    renderAttributionAndSignals();
  }})();
  </script>
</body>
</html>"""


def send_monthly_scorecard_summary(
    conn: sqlite3.Connection,
    config: AppConfig,
    user_id: str,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    dash = get_scorecard_dashboard(conn, user_id)
    summary_txt = (
        f"Calls: {dash['total_calls']} | Evaluations: {dash['total_evaluations']} | "
        f"Hit Rate: {dash['hit_rate_pct']}% | Avg Alpha vs SPY: {dash['avg_alpha_vs_spy_pct']:+.2f}% | "
        f"Dollar Impact: USD {dash['total_dollar_impact_usd']:,.2f}"
    )
    item = create_item(
        conn,
        user_id=user_id,
        item_type="scorecard_monthly",
        title="Monthly Prove-It Scorecard Summary",
        summary=summary_txt,
        tag="scorecard",
        source_url="",
        metadata=dash,
    )
    settings = get_user_settings(conn, user_id)
    webhook = settings.get("discord_webhook_url") or config.discord_webhook_url
    alert_res = send_discord_alert(
        webhook_url=webhook,
        item_id=item["id"],
        title=item["title"],
        summary=summary_txt,
        tag="scorecard",
        base_url=config.tailscale_base_url,
        http_post=http_post,
    )
    return {"ok": True, "item_id": item["id"], "summary": summary_txt, "alert": alert_res}
