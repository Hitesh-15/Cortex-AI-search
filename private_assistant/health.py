"""System health diagnostics (/health JSON & Glassmorphism live dashboard) without leaking personal data."""

from __future__ import annotations

import html
import json
import time
from datetime import datetime, timezone
from typing import Any

from private_assistant.cost_controls import (
    get_local_openrouter_spend_summary,
    is_auto_openrouter_model,
    resolve_best_openrouter_model,
)
from private_assistant.network import is_loopback_ip, is_tailscale_ip


def _fmt_uptime(seconds: float) -> str:
    sec = max(0, int(seconds))
    days, rem = divmod(sec, 86400)
    hrs, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hrs}h {mins}m"
    if hrs:
        return f"{hrs}h {mins}m {secs}s"
    if mins:
        return f"{mins}m {secs}s"
    return f"{secs}s"


def collect_health(ctx: Any) -> dict[str, Any]:
    """Collect component status across server, bind safety, SQLite, Ollama, Markets, and quotas."""
    uptime_sec = round(max(0.0, time.time() - float(getattr(ctx, "started_at_epoch", time.time()))), 1)
    now_utc = datetime.now(timezone.utc)
    timestamp_utc = now_utc.isoformat(timespec="seconds").replace("+00:00", "Z")
    day_utc = now_utc.strftime("%Y-%m-%d")

    host = ctx.config.host
    bind_safe = (not ctx.config.allow_unsafe_bind) and (is_loopback_ip(host) or is_tailscale_ip(host))

    # SQLite status
    db_ok = False
    wal_mode = False
    db_size_kb = 0.0
    try:
        chk = ctx.conn.execute("PRAGMA quick_check").fetchone()
        db_ok = bool(chk and str(chk[0]).lower() == "ok")
        jm = ctx.conn.execute("PRAGMA journal_mode").fetchone()
        wal_mode = bool(jm and str(jm[0]).lower() == "wal")
        if ctx.config.db_path.exists():
            db_size_kb = round(ctx.config.db_path.stat().st_size / 1024.0, 1)
    except Exception:
        db_ok = False

    # Ollama live probe
    ollama_info = ctx.ollama.list_models(timeout=3.0)
    ollama_ok = bool(ollama_info.get("reachable"))

    # Aggregate non-sensitive operational counters (zero personal text or tokens)
    gmail_connections = ctx.conn.execute("SELECT COUNT(*) FROM gmail_tokens").fetchone()[0]
    vault_files = ctx.conn.execute("SELECT COUNT(*) FROM vault_files").fetchone()[0]
    queue_depth = ctx.llm_queue.depth() if hasattr(ctx, "llm_queue") else 0

    # Isolated Markets v7.4 operational telemetry (boolean flags & counts only)
    markets_enabled = bool(getattr(ctx.config, "markets_enabled", False))
    markets_max_daily = int(getattr(ctx.config, "markets_max_calls_per_day", 300))
    markets_calls_today = 0
    markets_signals_logged = 0
    latest_heartbeat: dict[str, Any] | None = None
    try:
        row_calls = ctx.conn.execute(
            "SELECT COUNT(*) FROM markets_http_calls WHERE day_utc = ?",
            (day_utc,),
        ).fetchone()
        markets_calls_today = int(row_calls[0]) if row_calls else 0
    except Exception:
        markets_calls_today = 0
    try:
        row_sigs = ctx.conn.execute("SELECT COUNT(*) FROM signal_attribution_ledger").fetchone()
        markets_signals_logged = int(row_sigs[0]) if row_sigs else 0
    except Exception:
        markets_signals_logged = 0
    try:
        hb_row = ctx.conn.execute(
            """
            SELECT job_name, status, finished_at, summary, next_expected_at
            FROM markets_heartbeats ORDER BY id DESC LIMIT 1
            """
        ).fetchone()
        if hb_row:
            latest_heartbeat = {
                "job_name": str(hb_row["job_name"] or ""),
                "status": str(hb_row["status"] or ""),
                "finished_at": str(hb_row["finished_at"] or ""),
                "summary": str(hb_row["summary"] or ""),
                "next_expected_at": str(hb_row["next_expected_at"] or ""),
            }
    except Exception:
        latest_heartbeat = None

    cloud_calls_enabled = bool(getattr(ctx.config, "cloud_calls_enabled", False))
    or_configured = bool((ctx.config.openrouter_api_key or "").strip())
    or_default = (ctx.config.openrouter_default_model or "auto").strip() or "auto"
    or_auto = is_auto_openrouter_model(or_default)
    spend_summary = get_local_openrouter_spend_summary(ctx.conn)
    or_health: dict[str, Any] = {
        "cloud_calls_enabled": cloud_calls_enabled,
        "configured_in_env": or_configured,
        "default_model": or_default,
        "auto_selection": or_auto,
        "resolved_model": None,
        "selection_mode": "auto" if or_auto else "pinned",
        "hard_cap_enforced": True,
        "monthly_budget_usd": round(float(ctx.config.openrouter_monthly_budget_usd), 2),
        "max_daily_requests": int(getattr(ctx.config, "openrouter_max_daily_requests", 150)),
        "web_search_enabled": bool(getattr(ctx.config, "openrouter_web_search", True)),
        "web_search_max_results": int(getattr(ctx.config, "openrouter_web_search_max_results", 3)),
        "local_mtd_usd": spend_summary["local_mtd_usd"],
        "calls_today": spend_summary["calls_today"],
    }
    if or_configured and cloud_calls_enabled:
        resolved = resolve_best_openrouter_model(or_default, cloud_calls_enabled=cloud_calls_enabled)
        or_health["resolved_model"] = resolved.get("model")
        or_health["selection_mode"] = resolved.get("mode", or_health["selection_mode"])
        if "prompt_per_m" in resolved and "completion_per_m" in resolved:
            or_health["pricing_per_m"] = {
                "prompt_usd": resolved["prompt_per_m"],
                "completion_usd": resolved["completion_per_m"],
            }

    overall_ok = bool(db_ok and bind_safe and ollama_ok)
    degraded_reasons = []
    if not ollama_ok:
        degraded_reasons.append("Ollama isn't running, start it with `ollama serve`.")
    if not bind_safe:
        degraded_reasons.append("Server bind host is outside Tailscale/loopback (`CORTEX_HOST`).")
    if not db_ok:
        degraded_reasons.append("Local SQLite database check failed.")

    return {
        "ok": True,
        "status": "healthy" if overall_ok else "degraded",
        "timestamp_utc": timestamp_utc,
        "uptime_seconds": uptime_sec,
        "degraded_reasons": degraded_reasons,
        "components": {
            "network": {
                "status": "ok" if bind_safe else "warning",
                "host": host,
                "port": ctx.config.port,
                "tailscale_only": bind_safe,
            },
            "database": {
                "status": "ok" if db_ok else "error",
                "engine": "sqlite3-wal",
                "wal_mode": wal_mode,
                "size_kb": db_size_kb,
            },
            "ollama": {
                "status": "ok" if ollama_ok else "offline",
                "base_url": ctx.config.ollama_base_url,
                "selected_model": ollama_info.get("selected_model") or ctx.config.ollama_default_model,
                "installed_models": ollama_info.get("models") or [],
                "error": ollama_info.get("error", ""),
            },
            "gmail": {
                "connected_accounts": int(gmail_connections),
                "scheduler_interval_min_default": ctx.config.gmail_sync_interval_minutes,
            },
            "vault_rag": {
                "indexed_files": int(vault_files),
            },
            "llm_queue": {
                "depth": int(queue_depth),
            },
            "discord": {
                "configured_in_env": bool(ctx.config.discord_webhook_url and "REPLACE_" not in ctx.config.discord_webhook_url),
            },
            "openrouter": or_health,
            "markets": {
                "enabled": markets_enabled,
                "status": "ok" if markets_enabled else "paused",
                "calls_today": markets_calls_today,
                "max_calls_per_day": markets_max_daily,
                "signals_logged": markets_signals_logged,
                "latest_heartbeat": latest_heartbeat,
            },
            "security": {
                "tailscale_only": bind_safe,
                "firebase_auth_configured": bool((getattr(ctx.config, "firebase_project_id", "") or "").strip()),
                "cloud_personal_data_blocked": True,
                "cloud_calls_enabled": cloud_calls_enabled,
                "sec_ua_configured": bool((getattr(ctx.config, "sec_user_agent_email", "") or "").strip()),
                "fred_key_configured": bool((getattr(ctx.config, "fred_api_key", "") or "").strip()),
            },
        },
    }


def render_health_html(report: dict[str, Any]) -> str:
    """Render a self-contained, live-polling Glassmorphism 2.0 responsive /health dashboard."""
    comp = report.get("components") or {}
    net = comp.get("network") or {}
    db = comp.get("database") or {}
    oll = comp.get("ollama") or {}
    gmail = comp.get("gmail") or {}
    vault = comp.get("vault_rag") or {}
    queue = comp.get("llm_queue") or {}
    discord = comp.get("discord") or {}
    or_comp = comp.get("openrouter") or {}
    mkt = comp.get("markets") or {}
    sec = comp.get("security") or {}

    status = str(report.get("status") or "unknown").upper()
    is_healthy = status == "HEALTHY"
    status_cls = "pill-ok" if is_healthy else "pill-warn"
    uptime_txt = _fmt_uptime(float(report.get("uptime_seconds") or 0.0))

    installed_models = oll.get("installed_models") or []
    models_chips = "".join(f'<span class="chip">{html.escape(str(m))}</span>' for m in installed_models) or '<span class="chip chip-muted">None detected</span>'

    reasons = report.get("degraded_reasons") or []
    reasons_items = "".join(f"<li>{html.escape(str(r))}</li>" for r in reasons)
    reasons_hidden = "" if reasons else " is-hidden"

    or_budget = max(0.01, float(or_comp.get("monthly_budget_usd") or 10.0))
    or_mtd = float(or_comp.get("local_mtd_usd") or 0.0)
    or_pct = min(100.0, round((or_mtd / or_budget) * 100.0, 1))
    or_calls_today = int(or_comp.get("calls_today") or 0)
    or_max_daily = max(1, int(or_comp.get("max_daily_requests") or 150))
    or_calls_pct = min(100.0, round((or_calls_today / or_max_daily) * 100.0, 1))
    or_model = str(or_comp.get("resolved_model") or or_comp.get("default_model") or "auto")
    or_mode = str(or_comp.get("selection_mode") or "auto")

    mkt_enabled = bool(mkt.get("enabled", False))
    mkt_calls = int(mkt.get("calls_today") or 0)
    mkt_max = max(1, int(mkt.get("max_calls_per_day") or 300))
    mkt_pct = min(100.0, round((mkt_calls / mkt_max) * 100.0, 1))
    mkt_sigs = int(mkt.get("signals_logged") or 0)
    hb = mkt.get("latest_heartbeat")
    if isinstance(hb, dict) and (hb.get("job_name") or hb.get("finished_at")):
        hb_html = (
            f'<div class="hb-box">'
            f'<div class="hb-head"><span><code>{html.escape(str(hb.get("job_name") or "scan"))}</code></span>'
            f'<span class="pill {"pill-ok" if hb.get("status") == "ok" else "pill-warn"}">{html.escape(str(hb.get("status") or "unknown").upper())}</span></div>'
            f'<div class="hb-meta">{html.escape(str(hb.get("finished_at") or ""))}</div>'
            f'<div class="hb-sum">{html.escape(str(hb.get("summary") or ""))}</div>'
            f'</div>'
        )
    else:
        hb_html = '<div class="hb-box"><div class="hb-meta">No scheduled Markets heartbeat recorded yet.</div></div>'

    bootstrap_json = json.dumps(report, default=str).replace("</", "<\\/")
    pretty_json = html.escape(json.dumps(report, indent=2, default=str))

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Cortex System Health</title>
<style>
:root {{
  --bg: #070b14;
  --surface: rgba(15, 23, 42, 0.72);
  --surface-strong: rgba(15, 23, 42, 0.90);
  --tile: rgba(255, 255, 255, 0.035);
  --border: rgba(255, 255, 255, 0.095);
  --border-glow: rgba(56, 189, 248, 0.35);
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
    radial-gradient(circle at 18% -8%, rgba(56, 189, 248, 0.16), transparent 44%),
    radial-gradient(circle at 86% 6%, rgba(99, 102, 241, 0.12), transparent 42%),
    radial-gradient(circle at 50% 100%, rgba(16, 185, 129, 0.07), transparent 45%);
  padding: clamp(12px, 2.4vw, 28px);
}}
.shell {{
  max-width: 1240px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
}}
.glass {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  backdrop-filter: blur(20px);
  -webkit-backdrop-filter: blur(20px);
  box-shadow: 0 18px 46px -18px rgba(0, 0, 0, 0.78), inset 0 1px 0 rgba(255, 255, 255, 0.11);
}}
.topbar {{
  position: sticky;
  top: 10px;
  z-index: 20;
  padding: 14px 18px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background: rgba(10, 15, 28, 0.86);
}}
.brand-row {{
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  min-width: 0;
}}
.brand-mark {{
  width: 34px;
  height: 34px;
  border-radius: 10px;
  display: grid;
  place-items: center;
  background: linear-gradient(135deg, rgba(37, 99, 235, 0.35), rgba(56, 189, 248, 0.25));
  border: 1px solid var(--border-glow);
  color: var(--cyan);
  font-weight: 800;
  font-size: 0.95rem;
  flex-shrink: 0;
}}
h1 {{
  font-size: clamp(1.05rem, 2.2vw, 1.38rem);
  font-weight: 700;
  letter-spacing: -0.02em;
}}
.controls {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}}
.nav-links {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}}
.btn, .nav-a {{
  appearance: none;
  border: 1px solid var(--border);
  background: rgba(255, 255, 255, 0.04);
  color: var(--text-sec);
  border-radius: 999px;
  padding: 6px 12px;
  font-size: 0.78rem;
  font-weight: 600;
  font-family: var(--sans);
  cursor: pointer;
  text-decoration: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: border-color .18s ease, background .18s ease, color .18s ease;
}}
.btn:hover, .nav-a:hover {{
  border-color: var(--border-glow);
  background: rgba(56, 189, 248, 0.12);
  color: var(--text);
}}
.btn-active {{
  border-color: rgba(16, 185, 129, 0.45);
  background: rgba(16, 185, 129, 0.14);
  color: #6ee7b7;
}}
.pill {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 0.72rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  border: 1px solid transparent;
}}
.pill-ok {{
  background: rgba(16, 185, 129, 0.15);
  border-color: rgba(16, 185, 129, 0.4);
  color: #34d399;
}}
.pill-warn {{
  background: rgba(245, 158, 11, 0.15);
  border-color: rgba(245, 158, 11, 0.42);
  color: #fbbf24;
}}
.pill-bad {{
  background: rgba(251, 113, 133, 0.16);
  border-color: rgba(251, 113, 133, 0.42);
  color: #fda4af;
}}
.pill-info {{
  background: rgba(56, 189, 248, 0.14);
  border-color: rgba(56, 189, 248, 0.36);
  color: #7dd3fc;
}}
.pulse-dot {{
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: currentColor;
  box-shadow: 0 0 8px currentColor;
  animation: pulse 2s infinite;
}}
@keyframes pulse {{
  0%, 100% {{ opacity: 1; transform: scale(1); }}
  50% {{ opacity: 0.45; transform: scale(0.82); }}
}}
.banner {{
  padding: 13px 16px;
  border-radius: 12px;
  border: 1px solid rgba(245, 158, 11, 0.42);
  background: rgba(245, 158, 11, 0.11);
  color: #fde68a;
  font-size: 0.85rem;
}}
.banner ul {{ margin: 6px 0 0 18px; }}
.is-hidden {{ display: none !important; }}
.kpi-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr));
  gap: 12px;
}}
.kpi-card {{
  padding: 16px 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.kpi-label {{
  font-size: 0.72rem;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  color: var(--text-muted);
}}
.kpi-val {{
  font-size: clamp(1.2rem, 2.2vw, 1.55rem);
  font-weight: 700;
  color: var(--text);
  letter-spacing: -0.02em;
  overflow-wrap: anywhere;
}}
.kpi-sub {{
  font-size: 0.78rem;
  color: var(--text-sec);
  overflow-wrap: anywhere;
}}
.bento-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
  gap: 14px;
}}
.card {{
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}}
.card-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}}
.card-title {{
  font-size: 0.94rem;
  font-weight: 700;
  color: var(--text);
}}
.kv-list {{
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.kv-row {{
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  gap: 10px;
  padding: 6px 10px;
  border-radius: 8px;
  background: var(--tile);
  border: 1px solid rgba(255, 255, 255, 0.055);
  font-size: 0.81rem;
}}
.kv-k {{ color: var(--text-sec); flex-shrink: 0; }}
.kv-v {{ color: var(--text); font-weight: 600; text-align: right; overflow-wrap: anywhere; }}
code {{
  font-family: var(--mono);
  font-size: 0.78rem;
  background: rgba(255, 255, 255, 0.06);
  padding: 1px 6px;
  border-radius: 5px;
  color: #7dd3fc;
  overflow-wrap: anywhere;
}}
.bar-wrap {{
  display: flex;
  flex-direction: column;
  gap: 5px;
}}
.bar-label {{
  display: flex;
  justify-content: space-between;
  font-size: 0.77rem;
  color: var(--text-sec);
}}
.bar-track {{
  width: 100%;
  height: 8px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.07);
  overflow: hidden;
}}
.bar-fill {{
  height: 100%;
  border-radius: 999px;
  background: linear-gradient(90deg, var(--cyan), var(--emerald));
  transition: width 0.35s ease;
}}
.bar-amber {{ background: linear-gradient(90deg, var(--amber), #fbbf24); }}
.bar-rose {{ background: linear-gradient(90deg, var(--rose), #ef4444); }}
.chip-row {{
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}}
.chip {{
  font-family: var(--mono);
  font-size: 0.73rem;
  padding: 3px 8px;
  border-radius: 6px;
  background: rgba(56, 189, 248, 0.11);
  border: 1px solid rgba(56, 189, 248, 0.25);
  color: #bae6fd;
  overflow-wrap: anywhere;
}}
.chip-muted {{
  background: rgba(255, 255, 255, 0.05);
  border-color: rgba(255, 255, 255, 0.1);
  color: var(--text-muted);
}}
.hb-box {{
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--tile);
  border: 1px solid rgba(255, 255, 255, 0.06);
  display: flex;
  flex-direction: column;
  gap: 4px;
}}
.hb-head {{ display: flex; justify-content: space-between; align-items: center; gap: 8px; }}
.hb-meta {{ font-size: 0.74rem; color: var(--text-muted); }}
.hb-sum {{ font-size: 0.79rem; color: var(--text-sec); line-height: 1.4; overflow-wrap: anywhere; }}
.spark-box {{
  padding: 10px 12px;
  border-radius: 10px;
  background: rgba(7, 11, 20, 0.65);
  border: 1px solid rgba(56, 189, 248, 0.18);
}}
.spark-head {{
  display: flex;
  justify-content: space-between;
  font-size: 0.74rem;
  color: var(--text-sec);
  margin-bottom: 6px;
}}
svg.spark {{ width: 100%; height: 48px; display: block; }}
details.json-card {{
  padding: 14px 18px;
}}
details.json-card summary {{
  cursor: pointer;
  list-style: none;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  font-size: 0.85rem;
  font-weight: 600;
  color: var(--text-sec);
}}
pre#rawJsonPre {{
  margin-top: 12px;
  padding: 12px;
  border-radius: 10px;
  background: rgba(7, 11, 20, 0.85);
  border: 1px solid rgba(255, 255, 255, 0.08);
  font-family: var(--mono);
  font-size: 0.75rem;
  color: #cbd5e1;
  max-height: 360px;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}}
.foot {{
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
  padding: 4px 6px 12px;
  font-size: 0.76rem;
  color: var(--text-muted);
}}
@media (max-width: 640px) {{
  .topbar {{ position: static; padding: 12px 14px; }}
  .controls, .nav-links {{ width: 100%; }}
  .card {{ padding: 15px; }}
}}
</style>
</head>
<body>
  <div class="shell">
    <header class="glass topbar">
      <div class="brand-row">
        <div class="brand-mark">C</div>
        <div>
          <h1>Cortex System Health</h1>
          <div style="font-size:0.75rem;color:var(--text-muted);" id="lastCheckedMeta">Checked: {html.escape(str(report.get("timestamp_utc") or "live"))}</div>
        </div>
        <span id="overallStatusPill" class="pill {status_cls}"><span class="pulse-dot"></span><span id="overallStatusText">{html.escape(status)}</span></span>
      </div>
      <div class="controls">
        <button type="button" id="btnAutoPoll" class="btn btn-active" aria-pressed="true">Auto 10s: ON</button>
        <button type="button" id="btnRefreshNow" class="btn">Refresh Now</button>
        <span id="latencyChip" class="chip">Probe: SSR</span>
        <nav class="nav-links" aria-label="Health navigation">
          <a class="nav-a" href="/">Home</a>
          <a class="nav-a" href="/scorecard">Scorecard</a>
          <a class="nav-a" href="/help">Help</a>
          <a class="nav-a" href="/health?format=json">JSON</a>
        </nav>
      </div>
    </header>

    <div id="degradedBanner" class="banner{reasons_hidden}">
      <strong>Action Needed:</strong>
      <ul id="degradedList">{reasons_items}</ul>
    </div>
    <div id="pollErrorBanner" class="banner is-hidden" style="border-color:rgba(251,113,133,0.45);background:rgba(251,113,133,0.12);color:#fecdd3;"></div>

    <section class="kpi-grid" aria-label="System KPIs">
      <div class="glass kpi-card">
        <div class="kpi-label">System Uptime</div>
        <div class="kpi-val" id="kpiUptime">{html.escape(uptime_txt)}</div>
        <div class="kpi-sub" id="kpiUptimeSub">Raw: {html.escape(str(report.get("uptime_seconds", 0)))}s &bull; Loopback/Tailscale</div>
      </div>
      <div class="glass kpi-card">
        <div class="kpi-label">Local AI Runtime</div>
        <div class="kpi-val" id="kpiOllama">{html.escape(str(oll.get("status", "offline")).upper())}</div>
        <div class="kpi-sub" id="kpiOllamaSub">Model: <code>{html.escape(str(oll.get("selected_model") or ""))}</code> &bull; Queue: {int(queue.get("depth") or 0)}</div>
      </div>
      <div class="glass kpi-card">
        <div class="kpi-label">Cloud Spend Guard</div>
        <div class="kpi-val" id="kpiSpend">${or_mtd:.4f}</div>
        <div class="kpi-sub" id="kpiSpendSub">Budget: ${or_budget:.2f}/mo &bull; Today: {or_calls_today}/{or_max_daily}</div>
      </div>
      <div class="glass kpi-card">
        <div class="kpi-label">Markets 24&times;7 Worker</div>
        <div class="kpi-val" id="kpiMarkets">{"ACTIVE" if mkt_enabled else "PAUSED"}</div>
        <div class="kpi-sub" id="kpiMarketsSub">Signals: {mkt_sigs} &bull; Calls: {mkt_calls}/{mkt_max} today</div>
      </div>
    </section>

    <main class="bento-grid">
      <section class="glass card">
        <div class="card-head">
          <span class="card-title">Local Ollama &amp; FIFO Queue</span>
          <span id="ollamaPill" class="pill {"pill-ok" if oll.get("status") == "ok" else "pill-bad"}">{html.escape(str(oll.get("status") or "offline").upper())}</span>
        </div>
        <div class="kv-list">
          <div class="kv-row"><span class="kv-k">Endpoint</span><span class="kv-v"><code id="ollamaUrl">{html.escape(str(oll.get("base_url") or ""))}</code></span></div>
          <div class="kv-row"><span class="kv-k">Selected Model</span><span class="kv-v"><code id="ollamaSelected">{html.escape(str(oll.get("selected_model") or ""))}</code></span></div>
          <div class="kv-row"><span class="kv-k">FIFO Queue Depth</span><span class="kv-v" id="queueDepth">{int(queue.get("depth") or 0)}</span></div>
        </div>
        <div>
          <div class="kpi-label" style="margin-bottom:6px;">Installed Models</div>
          <div class="chip-row" id="ollamaModels">{models_chips}</div>
        </div>
      </section>

      <section class="glass card">
        <div class="card-head">
          <span class="card-title">Markets v7.4 Worker &amp; Heartbeat</span>
          <span id="marketsPill" class="pill {"pill-ok" if mkt_enabled else "pill-warn"}">{html.escape("ENABLED" if mkt_enabled else "PAUSED (.env)")}</span>
        </div>
        <div class="bar-wrap">
          <div class="bar-label"><span>Daily Public HTTP Quota</span><span id="mktCallsLabel">{mkt_calls} / {mkt_max}</span></div>
          <div class="bar-track"><div id="mktCallsBar" class="bar-fill" style="width:{mkt_pct}%;"></div></div>
        </div>
        <div class="kv-list">
          <div class="kv-row"><span class="kv-k">Immutable Ledger Events</span><span class="kv-v" id="mktSignals">{mkt_sigs}</span></div>
          <div class="kv-row"><span class="kv-k">SEC EDGAR / FRED Ready</span><span class="kv-v" id="mktFeedsReady">SEC: {"Yes" if sec.get("sec_ua_configured") else "No"} &bull; FRED: {"Yes" if sec.get("fred_key_configured") else "No"}</span></div>
        </div>
        <div id="mktHeartbeatBox">{hb_html}</div>
      </section>

      <section class="glass card">
        <div class="card-head">
          <span class="card-title">Public OpenRouter Circuit Breaker</span>
          <span id="orPill" class="pill {"pill-info" if or_comp.get("configured_in_env") else "pill-warn"}">{html.escape("CONFIGURED" if or_comp.get("configured_in_env") else "NOT CONFIGURED")}</span>
        </div>
        <div class="bar-wrap">
          <div class="bar-label"><span>Monthly MTD Spend</span><span id="orSpendLabel">${or_mtd:.4f} / ${or_budget:.2f}</span></div>
          <div class="bar-track"><div id="orSpendBar" class="bar-fill" style="width:{or_pct}%;"></div></div>
        </div>
        <div class="bar-wrap">
          <div class="bar-label"><span>Daily Request Cap</span><span id="orCallsLabel">{or_calls_today} / {or_max_daily}</span></div>
          <div class="bar-track"><div id="orCallsBar" class="bar-fill" style="width:{or_calls_pct}%;"></div></div>
        </div>
        <div class="kv-list">
          <div class="kv-row"><span class="kv-k">Model (<span id="orMode">{html.escape(or_mode)}</span>)</span><span class="kv-v"><code id="orModel">{html.escape(or_model)}</code></span></div>
          <div class="kv-row"><span class="kv-k">Personal Data Route</span><span class="kv-v" style="color:#34d399;">Hard-Blocked Locally</span></div>
        </div>
      </section>

      <section class="glass card">
        <div class="card-head">
          <span class="card-title">Local Storage &amp; Assistant Services</span>
          <span id="dbPill" class="pill {"pill-ok" if db.get("status") == "ok" else "pill-bad"}">{html.escape(str(db.get("status") or "error").upper())}</span>
        </div>
        <div class="kv-list">
          <div class="kv-row"><span class="kv-k">SQLite Engine</span><span class="kv-v" id="dbEngine">{html.escape(str(db.get("engine") or "sqlite3-wal"))} ({"WAL ON" if db.get("wal_mode") else "Check WAL"}) &bull; {db.get("size_kb", 0.0)} KB</span></div>
          <div class="kv-row"><span class="kv-k">Gmail Sync (Read-Only)</span><span class="kv-v" id="gmailMeta">{int(gmail.get("connected_accounts") or 0)} account(s) &bull; {int(gmail.get("scheduler_interval_min_default") or 15)}m interval</span></div>
          <div class="kv-row"><span class="kv-k">Local Vault RAG</span><span class="kv-v" id="vaultMeta">{int(vault.get("indexed_files") or 0)} indexed file(s)</span></div>
          <div class="kv-row"><span class="kv-k">Discord Webhook</span><span class="kv-v" id="discordMeta">{"Configured" if discord.get("configured_in_env") else "Not configured"}</span></div>
        </div>
      </section>

      <section class="glass card">
        <div class="card-head">
          <span class="card-title">Network Isolation &amp; Live Latency</span>
          <span id="netPill" class="pill {"pill-ok" if net.get("tailscale_only") else "pill-warn"}">{html.escape("ISOLATED" if net.get("tailscale_only") else "CHECK BIND")}</span>
        </div>
        <div class="kv-list">
          <div class="kv-row"><span class="kv-k">Bind Address</span><span class="kv-v"><code id="netBind">{html.escape(str(net.get("host") or ""))}:{int(net.get("port") or 8080)}</code></span></div>
          <div class="kv-row"><span class="kv-k">Auth Boundary</span><span class="kv-v" id="secAuth">Firebase Auth-Only: {"On" if sec.get("firebase_auth_configured") else "Local"} &bull; Tailscale: {"Yes" if sec.get("tailscale_only") else "No"}</span></div>
        </div>
        <div class="spark-box">
          <div class="spark-head">
            <span>/health Probe Latency (rolling 20 samples)</span>
            <span id="sparkStat">Waiting for 1st live poll...</span>
          </div>
          <svg id="latencySpark" class="spark" viewBox="0 0 240 48" preserveAspectRatio="none" aria-hidden="true">
            <polyline id="sparkArea" fill="rgba(56,189,248,0.12)" stroke="none" points=""></polyline>
            <polyline id="sparkLine" fill="none" stroke="#38bdf8" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points=""></polyline>
          </svg>
        </div>
      </section>
    </main>

    <details class="glass json-card">
      <summary>
        <span>Raw <code>/health?format=json</code> Telemetry Payload</span>
        <button type="button" id="btnCopyJson" class="btn">Copy JSON</button>
      </summary>
      <pre id="rawJsonPre">{pretty_json}</pre>
    </details>

    <footer class="foot">
      <span>Zero secrets or personal contents exposed &bull; Zero external CDN requests</span>
      <span>Endpoint: <a href="/health?format=json" style="color:var(--cyan);text-decoration:none;">/health?format=json</a></span>
    </footer>
  </div>

  <script id="cortexHealthBootstrap" type="application/json">{bootstrap_json}</script>
  <script>
  (() => {{
    const escapeHtml = (val) => String(val ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');

    const fmtUptime = (secRaw) => {{
      const s = Math.max(0, Math.floor(Number(secRaw) || 0));
      const d = Math.floor(s / 86400);
      const h = Math.floor((s % 86400) / 3600);
      const m = Math.floor((s % 3600) / 60);
      const sec = s % 60;
      if (d > 0) return `${{d}}d ${{h}}h ${{m}}m`;
      if (h > 0) return `${{h}}h ${{m}}m ${{sec}}s`;
      if (m > 0) return `${{m}}m ${{sec}}s`;
      return `${{sec}}s`;
    }};

    const setBar = (id, pct) => {{
      const el = document.getElementById(id);
      if (!el) return;
      const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
      el.style.width = `${{clamped}}%`;
      el.classList.remove('bar-amber', 'bar-rose');
      if (clamped >= 90) el.classList.add('bar-rose');
      else if (clamped >= 70) el.classList.add('bar-amber');
    }};

    let latestReport = null;
    try {{
      latestReport = JSON.parse(document.getElementById('cortexHealthBootstrap').textContent || '{{}}');
    }} catch (_) {{ latestReport = {{}}; }}

    const latencies = [];
    let autoEnabled = true;
    let pollTimer = null;
    let lastUptime = Number(latestReport.uptime_seconds || 0);

    function renderSparkline() {{
      const line = document.getElementById('sparkLine');
      const area = document.getElementById('sparkArea');
      const stat = document.getElementById('sparkStat');
      if (!line || !area) return;
      if (!latencies.length) return;
      const minMs = Math.min(...latencies);
      const maxMs = Math.max(...latencies, minMs + 5);
      const span = Math.max(1, maxMs - minMs);
      const w = 240;
      const h = 44;
      const pts = latencies.length === 1
        ? [`0.0,${{((h) / 2).toFixed(1)}}`, `${{w.toFixed(1)}},${{((h) / 2).toFixed(1)}}`]
        : latencies.map((v, i) => {{
            const x = (i / (latencies.length - 1)) * w;
            const y = 4 + (1 - (v - minMs) / span) * (h - 8);
            return `${{x.toFixed(1)}},${{y.toFixed(1)}}`;
          }});
      line.setAttribute('points', pts.join(' '));
      area.setAttribute('points', `0,${{h}} ${{pts.join(' ')}} ${{w}},${{h}}`);
      if (stat) {{
        const latest = latencies[latencies.length - 1];
        const avg = Math.round(latencies.reduce((a, b) => a + b, 0) / latencies.length);
        stat.textContent = `Latest: ${{latest}}ms • Avg: ${{avg}}ms`;
      }}
    }}

    function applyReport(rep, latencyMs) {{
      if (!rep || typeof rep !== 'object') return;
      latestReport = rep;
      lastUptime = Number(rep.uptime_seconds || 0);
      const c = rep.components || {{}};
      const net = c.network || {{}};
      const db = c.database || {{}};
      const oll = c.ollama || {{}};
      const gmail = c.gmail || {{}};
      const vault = c.vault_rag || {{}};
      const q = c.llm_queue || {{}};
      const disc = c.discord || {{}};
      const orC = c.openrouter || {{}};
      const mkt = c.markets || {{}};
      const sec = c.security || {{}};

      const overall = String(rep.status || 'unknown').toUpperCase();
      const pill = document.getElementById('overallStatusPill');
      const pillTxt = document.getElementById('overallStatusText');
      if (pill) pill.className = `pill ${{overall === 'HEALTHY' ? 'pill-ok' : 'pill-warn'}}`;
      if (pillTxt) pillTxt.textContent = overall;

      const meta = document.getElementById('lastCheckedMeta');
      if (meta) meta.textContent = `Checked: ${{rep.timestamp_utc || new Date().toISOString().slice(0, 19) + 'Z'}}`;
      const latChip = document.getElementById('latencyChip');
      if (latChip && latencyMs !== null && latencyMs !== undefined) latChip.textContent = `Probe: ${{latencyMs}}ms`;

      const reasons = Array.isArray(rep.degraded_reasons) ? rep.degraded_reasons : [];
      const banner = document.getElementById('degradedBanner');
      const list = document.getElementById('degradedList');
      if (banner && list) {{
        if (reasons.length) {{
          list.innerHTML = reasons.map((r) => `<li>${{escapeHtml(r)}}</li>`).join('');
          banner.classList.remove('is-hidden');
        }} else {{
          banner.classList.add('is-hidden');
        }}
      }}

      const kpiUp = document.getElementById('kpiUptime');
      if (kpiUp) kpiUp.textContent = fmtUptime(lastUptime);
      const kpiUpSub = document.getElementById('kpiUptimeSub');
      if (kpiUpSub) kpiUpSub.textContent = `Raw: ${{lastUptime}}s • ${{net.tailscale_only ? 'Tailscale/Loopback' : 'Custom Host'}}`;

      const ollStatus = String(oll.status || 'offline').toUpperCase();
      const kpiOll = document.getElementById('kpiOllama');
      if (kpiOll) kpiOll.textContent = ollStatus;
      const kpiOllSub = document.getElementById('kpiOllamaSub');
      if (kpiOllSub) kpiOllSub.innerHTML = `Model: <code>${{escapeHtml(oll.selected_model || '')}}</code> &bull; Queue: ${{Number(q.depth || 0)}}`;

      const orBudget = Math.max(0.01, Number(orC.monthly_budget_usd || 10));
      const orMtd = Number(orC.local_mtd_usd || 0);
      const orToday = Number(orC.calls_today || 0);
      const orMax = Math.max(1, Number(orC.max_daily_requests || 150));
      const kpiSp = document.getElementById('kpiSpend');
      if (kpiSp) kpiSp.textContent = `$${{orMtd.toFixed(4)}}`;
      const kpiSpSub = document.getElementById('kpiSpendSub');
      if (kpiSpSub) kpiSpSub.textContent = `Budget: $${{orBudget.toFixed(2)}}/mo • Today: ${{orToday}}/${{orMax}}`;

      const mktOn = Boolean(mkt.enabled);
      const mktCalls = Number(mkt.calls_today || 0);
      const mktMax = Math.max(1, Number(mkt.max_calls_per_day || 300));
      const mktSigs = Number(mkt.signals_logged || 0);
      const kpiMkt = document.getElementById('kpiMarkets');
      if (kpiMkt) kpiMkt.textContent = mktOn ? 'ACTIVE' : 'PAUSED';
      const kpiMktSub = document.getElementById('kpiMarketsSub');
      if (kpiMktSub) kpiMktSub.textContent = `Signals: ${{mktSigs}} • Calls: ${{mktCalls}}/${{mktMax}} today`;

      const ollPill = document.getElementById('ollamaPill');
      if (ollPill) {{ ollPill.className = `pill ${{oll.status === 'ok' ? 'pill-ok' : 'pill-bad'}}`; ollPill.textContent = ollStatus; }}
      const ollSel = document.getElementById('ollamaSelected');
      if (ollSel) ollSel.textContent = String(oll.selected_model || '');
      const qEl = document.getElementById('queueDepth');
      if (qEl) qEl.textContent = String(Number(q.depth || 0));
      const modsEl = document.getElementById('ollamaModels');
      if (modsEl) {{
        const mods = Array.isArray(oll.installed_models) ? oll.installed_models : [];
        modsEl.innerHTML = mods.length
          ? mods.map((m) => `<span class="chip">${{escapeHtml(m)}}</span>`).join('')
          : '<span class="chip chip-muted">None detected</span>';
      }}

      const mktPill = document.getElementById('marketsPill');
      if (mktPill) {{ mktPill.className = `pill ${{mktOn ? 'pill-ok' : 'pill-warn'}}`; mktPill.textContent = mktOn ? 'ENABLED' : 'PAUSED (.env)'; }}
      const mktLbl = document.getElementById('mktCallsLabel');
      if (mktLbl) mktLbl.textContent = `${{mktCalls}} / ${{mktMax}}`;
      setBar('mktCallsBar', (mktCalls / mktMax) * 100);
      const mktSigEl = document.getElementById('mktSignals');
      if (mktSigEl) mktSigEl.textContent = String(mktSigs);
      const mktFeedEl = document.getElementById('mktFeedsReady');
      if (mktFeedEl) mktFeedEl.textContent = `SEC: ${{sec.sec_ua_configured ? 'Yes' : 'No'}} • FRED: ${{sec.fred_key_configured ? 'Yes' : 'No'}}`;

      const hbBox = document.getElementById('mktHeartbeatBox');
      if (hbBox) {{
        const hb = mkt.latest_heartbeat;
        if (hb && (hb.job_name || hb.finished_at)) {{
          const hbCls = hb.status === 'ok' ? 'pill-ok' : 'pill-warn';
          hbBox.innerHTML =
            `<div class="hb-box">` +
            `<div class="hb-head"><span><code>${{escapeHtml(hb.job_name || 'scan')}}</code></span><span class="pill ${{hbCls}}">${{escapeHtml(String(hb.status || 'unknown').toUpperCase())}}</span></div>` +
            `<div class="hb-meta">${{escapeHtml(hb.finished_at || '')}}</div>` +
            `<div class="hb-sum">${{escapeHtml(hb.summary || '')}}</div>` +
            `</div>`;
        }} else {{
          hbBox.innerHTML = '<div class="hb-box"><div class="hb-meta">No scheduled Markets heartbeat recorded yet.</div></div>';
        }}
      }}

      const orPill = document.getElementById('orPill');
      if (orPill) {{
        const cfgd = Boolean(orC.configured_in_env);
        orPill.className = `pill ${{cfgd ? 'pill-info' : 'pill-warn'}}`;
        orPill.textContent = cfgd ? 'CONFIGURED' : 'NOT CONFIGURED';
      }}
      const orSpLbl = document.getElementById('orSpendLabel');
      if (orSpLbl) orSpLbl.textContent = `$${{orMtd.toFixed(4)}} / $${{orBudget.toFixed(2)}}`;
      setBar('orSpendBar', (orMtd / orBudget) * 100);
      const orCaLbl = document.getElementById('orCallsLabel');
      if (orCaLbl) orCaLbl.textContent = `${{orToday}} / ${{orMax}}`;
      setBar('orCallsBar', (orToday / orMax) * 100);
      const orModEl = document.getElementById('orModel');
      if (orModEl) orModEl.textContent = String(orC.resolved_model || orC.default_model || 'auto');
      const orModeEl = document.getElementById('orMode');
      if (orModeEl) orModeEl.textContent = String(orC.selection_mode || 'auto');

      const dbPill = document.getElementById('dbPill');
      if (dbPill) {{ dbPill.className = `pill ${{db.status === 'ok' ? 'pill-ok' : 'pill-bad'}}`; dbPill.textContent = String(db.status || 'error').toUpperCase(); }}
      const dbEng = document.getElementById('dbEngine');
      if (dbEng) dbEng.textContent = `${{db.engine || 'sqlite3-wal'}} (${{db.wal_mode ? 'WAL ON' : 'Check WAL'}}) • ${{db.size_kb || 0}} KB`;
      const gmEl = document.getElementById('gmailMeta');
      if (gmEl) gmEl.textContent = `${{Number(gmail.connected_accounts || 0)}} account(s) • ${{Number(gmail.scheduler_interval_min_default || 15)}}m interval`;
      const vEl = document.getElementById('vaultMeta');
      if (vEl) vEl.textContent = `${{Number(vault.indexed_files || 0)}} indexed file(s)`;
      const dEl = document.getElementById('discordMeta');
      if (dEl) dEl.textContent = disc.configured_in_env ? 'Configured' : 'Not configured';

      const netPill = document.getElementById('netPill');
      if (netPill) {{ netPill.className = `pill ${{net.tailscale_only ? 'pill-ok' : 'pill-warn'}}`; netPill.textContent = net.tailscale_only ? 'ISOLATED' : 'CHECK BIND'; }}
      const netBind = document.getElementById('netBind');
      if (netBind) netBind.textContent = `${{net.host || ''}}:${{Number(net.port || 8080)}}`;
      const secAuth = document.getElementById('secAuth');
      if (secAuth) secAuth.textContent = `Firebase Auth-Only: ${{sec.firebase_auth_configured ? 'On' : 'Local'}} • Tailscale: ${{sec.tailscale_only ? 'Yes' : 'No'}}`;

      const pre = document.getElementById('rawJsonPre');
      if (pre) pre.textContent = JSON.stringify(rep, null, 2);
    }}

    async function fetchLiveHealth() {{
      const errBanner = document.getElementById('pollErrorBanner');
      const t0 = performance.now();
      try {{
        const res = await fetch('/health?format=json', {{ cache: 'no-store' }});
        const elapsed = Math.max(1, Math.round(performance.now() - t0));
        if (!res.ok) throw new Error(`HTTP ${{res.status}}`);
        const data = await res.json();
        latencies.push(elapsed);
        if (latencies.length > 20) latencies.shift();
        if (errBanner) errBanner.classList.add('is-hidden');
        applyReport(data, elapsed);
        renderSparkline();
      }} catch (err) {{
        if (errBanner) {{
          errBanner.textContent = `Live telemetry poll failed (${{err && err.message ? err.message : 'network error'}}). Retrying automatically...`;
          errBanner.classList.remove('is-hidden');
        }}
      }}
    }}

    const btnRefresh = document.getElementById('btnRefreshNow');
    if (btnRefresh) btnRefresh.addEventListener('click', () => fetchLiveHealth());

    const btnAuto = document.getElementById('btnAutoPoll');
    if (btnAuto) {{
      btnAuto.addEventListener('click', () => {{
        autoEnabled = !autoEnabled;
        btnAuto.textContent = `Auto 10s: ${{autoEnabled ? 'ON' : 'OFF'}}`;
        btnAuto.setAttribute('aria-pressed', autoEnabled ? 'true' : 'false');
        btnAuto.classList.toggle('btn-active', autoEnabled);
        if (pollTimer) clearInterval(pollTimer);
        if (autoEnabled) {{
          pollTimer = setInterval(fetchLiveHealth, 10000);
          fetchLiveHealth();
        }}
      }});
    }}

    const btnCopy = document.getElementById('btnCopyJson');
    if (btnCopy) {{
      btnCopy.addEventListener('click', async (ev) => {{
        ev.preventDefault();
        ev.stopPropagation();
        try {{
          await navigator.clipboard.writeText(JSON.stringify(latestReport, null, 2));
          btnCopy.textContent = 'Copied!';
          setTimeout(() => {{ btnCopy.textContent = 'Copy JSON'; }}, 1500);
        }} catch (_) {{}}
      }});
    }}

    setInterval(() => {{
      if (autoEnabled) {{
        lastUptime += 1;
        const kpiUp = document.getElementById('kpiUptime');
        if (kpiUp) kpiUp.textContent = fmtUptime(lastUptime);
      }}
    }}, 1000);

    fetchLiveHealth();
    pollTimer = setInterval(fetchLiveHealth, 10000);
  }})();
  </script>
</body>
</html>"""
