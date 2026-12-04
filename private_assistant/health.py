"""System health diagnostics (/health JSON & HTML dashboard) without leaking personal data."""

from __future__ import annotations

import html
import time
from typing import Any

from private_assistant.cost_controls import (
    get_local_openrouter_spend_summary,
    is_auto_openrouter_model,
    resolve_best_openrouter_model,
)
from private_assistant.network import is_loopback_ip, is_tailscale_ip


def collect_health(ctx: Any) -> dict[str, Any]:
    """Collect component status across server, bind safety, SQLite, Ollama, Gmail, Vault, and queue."""
    uptime_sec = round(max(0.0, time.time() - float(getattr(ctx, "started_at_epoch", time.time()))), 1)
    host = ctx.config.host
    bind_safe = (not ctx.config.allow_unsafe_bind) and (is_loopback_ip(host) or is_tailscale_ip(host))

    # SQLite status
    db_ok = False
    db_size_kb = 0.0
    try:
        chk = ctx.conn.execute("PRAGMA quick_check").fetchone()
        db_ok = bool(chk and str(chk[0]).lower() == "ok")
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

    or_configured = bool((ctx.config.openrouter_api_key or "").strip())
    or_default = (ctx.config.openrouter_default_model or "auto").strip() or "auto"
    or_auto = is_auto_openrouter_model(or_default)
    spend_summary = get_local_openrouter_spend_summary(ctx.conn)
    or_health: dict[str, Any] = {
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
    if or_configured:
        resolved = resolve_best_openrouter_model(or_default)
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
        },
    }


def render_health_html(report: dict[str, Any]) -> str:
    comp = report["components"]
    status = str(report.get("status") or "unknown").upper()
    badge_color = "#34d399" if status == "HEALTHY" else "#fbbf24"
    models_str = ", ".join(comp["ollama"]["installed_models"]) or "None detected (run `ollama serve`)"
    reasons_html = ""
    if report.get("degraded_reasons"):
        items = "".join(f"<li>{html.escape(r)}</li>" for r in report["degraded_reasons"])
        reasons_html = f'<div class="warn"><strong>Action Needed:</strong><ul>{items}</ul></div>'

    or_comp = comp.get("openrouter") or {}
    or_status = "Configured" if or_comp.get("configured_in_env") else "Not configured"
    or_model = or_comp.get("resolved_model") or or_comp.get("default_model") or "auto"
    or_mode = or_comp.get("selection_mode") or "auto"
    or_budget = or_comp.get("monthly_budget_usd", 10.0)
    or_mtd = or_comp.get("local_mtd_usd", 0.0)
    or_calls_today = or_comp.get("calls_today", 0)
    or_max_daily = or_comp.get("max_daily_requests", 150)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Cortex Health Check</title>
<style>
body {{ background:#090d16; color:#f8fafc; font-family:system-ui,-apple-system,sans-serif; margin:0; padding:28px 18px; }}
.wrap {{ max-width:780px; margin:0 auto; }}
.card {{ background:#111827; border:1px solid rgba(56,189,248,0.25); border-radius:12px; padding:22px; margin-bottom:14px; }}
.warn {{ background:rgba(251,191,36,0.12); border:1px solid rgba(251,191,36,0.4); border-radius:8px; padding:12px 16px; margin-bottom:14px; color:#fde68a; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit, minmax(220px, 1fr)); gap:12px; }}
.tile {{ background:rgba(255,255,255,0.03); border:1px solid rgba(255,255,255,0.08); border-radius:8px; padding:12px; }}
h1 {{ margin:0 0 8px 0; font-size:1.45rem; }}
a {{ color:#38bdf8; text-decoration:none; font-weight:600; }}
</style>
</head>
<body>
  <div class="wrap">
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:16px;">
      <h1>Cortex System Health <span style="color:{badge_color};font-size:0.95rem;">[{html.escape(status)}]</span></h1>
      <div><a href="/">← Home</a> &nbsp;•&nbsp; <a href="/help">Help</a></div>
    </div>
    {reasons_html}
    <div class="card">
      <div class="grid">
        <div class="tile"><strong>Network Isolation</strong><br>Host: <code>{html.escape(str(comp['network']['host']))}:{comp['network']['port']}</code><br>Tailscale-only: {comp['network']['tailscale_only']}</div>
        <div class="tile"><strong>Local SQLite DB</strong><br>Status: {html.escape(comp['database']['status'])}<br>Size: {comp['database']['size_kb']} KB</div>
        <div class="tile"><strong>Local Ollama</strong><br>Status: {html.escape(comp['ollama']['status'])}<br>Default: <code>{html.escape(str(comp['ollama']['selected_model']))}</code><br>Installed: {html.escape(models_str)}</div>
        <div class="tile"><strong>Workers &amp; Queue</strong><br>Gmail links: {comp['gmail']['connected_accounts']}<br>Vault files: {comp['vault_rag']['indexed_files']}<br>Queue depth: {comp['llm_queue']['depth']}</div>
        <div class="tile"><strong>Public OpenRouter</strong><br>Key: {html.escape(or_status)}<br>Model ({html.escape(str(or_mode))}): <code>{html.escape(str(or_model))}</code><br>Hard Cap: ${or_budget:.2f}/mo (MTD: ${or_mtd:.4f}, Today: {or_calls_today}/{or_max_daily})</div>
      </div>
      <p style="color:#94a3b8;font-size:0.84rem;margin-top:14px;">Uptime: {report['uptime_seconds']}s • JSON view: <a href="/health?format=json">/health?format=json</a></p>
    </div>
  </div>
</body>
</html>"""
