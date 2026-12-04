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


def render_scorecard_html(dashboard: dict[str, Any]) -> str:
    rows_html = []
    for e in dashboard.get("entries") or []:
        ev_str = ", ".join(
            f"{ev['horizon_days']}d: {'HIT' if ev['hit'] else 'MISS'} (Alpha {ev['alpha_vs_spy_pct']:+.2f}%, Action {ev['return_vs_no_action_pct']:+.2f}%)"
            for ev in e.get("evaluations") or []
        ) or "Pending 30/90/180d horizon"
        rows_html.append(
            f"<tr><td>{html.escape(str(e['created_at'])[:10])}</td>"
            f"<td><strong>{html.escape(e['asset'])}</strong></td>"
            f"<td>{html.escape(e['action'].upper())}</td>"
            f"<td>{e['price_at_call']} <small>({html.escape(e['price_source'])})</small></td>"
            f"<td>{html.escape(ev_str)}</td></tr>"
        )
    table_body = "\n".join(rows_html) or '<tr><td colspan="5">No recorded calls yet.</td></tr>'
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Prove-It Scorecard • Cortex</title>
<style>
body {{ background:#090d16; color:#f8fafc; font-family:system-ui,-apple-system,sans-serif; margin:0; padding:28px 18px; }}
.wrap {{ max-width:920px; margin:0 auto; }}
.stats {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:12px; margin-bottom:18px; }}
.stat {{ background:#111827; border:1px solid rgba(56,189,248,0.25); border-radius:10px; padding:14px; }}
table {{ width:100%; border-collapse:collapse; background:#111827; border-radius:10px; overflow:hidden; }}
th, td {{ padding:10px 12px; border-bottom:1px solid rgba(255,255,255,0.08); text-align:left; font-size:0.9rem; }}
th {{ color:#38bdf8; }}
a {{ color:#38bdf8; text-decoration:none; font-weight:600; }}
</style>
</head>
<body>
  <div class="wrap">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;">
      <h1 style="margin:0;">Prove-It Scorecard (Immutable Ledger)</h1>
      <div><a href="/">← Home</a> &nbsp;•&nbsp; <a href="/health">Health</a></div>
    </div>
    <div class="stats">
      <div class="stat"><strong>Total Calls</strong><br>{dashboard['total_calls']}</div>
      <div class="stat"><strong>Evaluated Horizons</strong><br>{dashboard['total_evaluations']}</div>
      <div class="stat"><strong>Hit Rate</strong><br>{dashboard['hit_rate_pct']}%</div>
      <div class="stat"><strong>Avg Alpha vs SPY</strong><br>{dashboard['avg_alpha_vs_spy_pct']:+.2f}%</div>
      <div class="stat"><strong>Local Impact</strong><br>${dashboard['total_dollar_impact_usd']:,.2f}</div>
    </div>
    <table>
      <thead><tr><th>Date</th><th>Asset</th><th>Action</th><th>Price at Call</th><th>30/90/180d Score</th></tr></thead>
      <tbody>{table_body}</tbody>
    </table>
  </div>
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
