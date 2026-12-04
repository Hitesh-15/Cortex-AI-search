"""Per-user redacted Action Log and assistant log Q&A."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from private_assistant.db import _DB_LOCK, utc_now_iso
from private_assistant.safety import redact_secrets_and_pii


def log_action(
    conn: sqlite3.Connection,
    user_id: str,
    actor: str,
    action: str,
    status: str,
    summary: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Record a redacted per-user audit log entry (never stores email bodies or secrets)."""
    safe_summary = str(redact_secrets_and_pii(summary or "", max_str_len=400))
    safe_details = redact_secrets_and_pii(details or {}, max_str_len=300)
    now = utc_now_iso()
    with _DB_LOCK:
        cur = conn.execute(
            """
            INSERT INTO action_logs(user_id, actor, action, status, summary, details_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (user_id, actor or "system", action, status, safe_summary, json.dumps(safe_details), now),
        )
        conn.commit()
        row_id = cur.lastrowid
    return {
        "id": row_id,
        "user_id": user_id,
        "actor": actor or "system",
        "action": action,
        "status": status,
        "summary": safe_summary,
        "details": safe_details,
        "created_at": now,
    }


def get_user_logs(
    conn: sqlite3.Connection,
    user_id: str,
    limit: int = 50,
    action_filter: str | None = None,
) -> list[dict[str, Any]]:
    if action_filter:
        rows = conn.execute(
            "SELECT * FROM action_logs WHERE user_id = ? AND action = ? ORDER BY id DESC LIMIT ?",
            (user_id, action_filter, max(1, int(limit))),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM action_logs WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, max(1, int(limit))),
        ).fetchall()

    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["details"] = json.loads(d.pop("details_json") or "{}")
        except Exception:
            d["details"] = {}
        out.append(d)
    return out


def answer_log_question(conn: sqlite3.Connection, user_id: str, question: str) -> dict[str, Any]:
    """Answer user troubleshooting questions directly from their isolated SQLite action log."""
    q = (question or "").strip().lower()
    all_logs = get_user_logs(conn, user_id, limit=50)

    if any(k in q for k in ("gmail", "sync", "email", "mail")):
        sync_logs = [l for l in all_logs if l["action"] in ("gmail_sync", "gmail_oauth")]
        if not sync_logs:
            return {
                "ok": True,
                "answer": "No Gmail sync has run yet for your account. Connect your secondary Gmail account (gmail.readonly) and trigger a sync.",
                "matched_logs": [],
            }
        latest = sync_logs[0]
        return {
            "ok": True,
            "answer": f"Latest Gmail action ({latest['action']}) at {latest['created_at']}: status `{latest['status']}` — {latest['summary']}",
            "matched_logs": sync_logs[:5],
        }

    if any(k in q for k in ("alert", "discord", "ping", "notification", "why didn't")):
        alert_logs = [l for l in all_logs if l["action"] in ("discord_alert", "discord_alert_skipped", "gmail_sync")]
        if not alert_logs:
            return {
                "ok": True,
                "answer": "No alert or sync attempts appear in your action log yet. Check DISCORD_WEBHOOK_URL and trigger a test alert.",
                "matched_logs": [],
            }
        reasons = [
            f"- {l['created_at']} [{l['action']} / {l['status']}]: {l['summary']}"
            for l in alert_logs[:5]
        ]
        return {
            "ok": True,
            "answer": "Here is what your log recorded for alerts:\n" + "\n".join(reasons),
            "matched_logs": alert_logs[:5],
        }

    if not all_logs:
        return {"ok": True, "answer": "Your action log is currently empty.", "matched_logs": []}

    lines = [f"- {l['created_at']} [{l['action']} / {l['status']}]: {l['summary']}" for l in all_logs[:5]]
    return {
        "ok": True,
        "answer": "Most recent actions in your account:\n" + "\n".join(lines),
        "matched_logs": all_logs[:5],
    }
