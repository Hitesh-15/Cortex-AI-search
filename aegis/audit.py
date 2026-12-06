"""Append-only SQLite audit log with trigger-enforced immutability for Aegis."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from aegis.classifier import redact_for_audit


_AUDIT_LOCK = threading.RLock()

AUDIT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS aegis_audit_log (
    audit_id TEXT PRIMARY KEY,
    timestamp_utc TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    owner TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    data_scope TEXT NOT NULL,
    dlp_upgraded INTEGER NOT NULL DEFAULT 0,
    routed_tier TEXT NOT NULL,
    routed_model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    actual_cost_usd REAL NOT NULL DEFAULT 0.0,
    naive_cloud_cost_usd REAL NOT NULL DEFAULT 0.0,
    decision TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    target_host TEXT DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_aegis_audit_agent_ts
    ON aegis_audit_log(agent_id, timestamp_utc DESC);
CREATE INDEX IF NOT EXISTS idx_aegis_audit_decision_ts
    ON aegis_audit_log(decision, timestamp_utc DESC);

CREATE TRIGGER IF NOT EXISTS prevent_aegis_audit_update
BEFORE UPDATE ON aegis_audit_log
BEGIN
    SELECT RAISE(ABORT, 'aegis_audit_log is append-only: UPDATE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS prevent_aegis_audit_delete
BEFORE DELETE ON aegis_audit_log
BEGIN
    SELECT RAISE(ABORT, 'aegis_audit_log is append-only: DELETE is forbidden');
END;
"""


def utc_now_iso(now_utc: datetime | None = None) -> str:
    dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def init_audit_db(conn: sqlite3.Connection) -> None:
    """Create the append-only audit table, indexes, and UPDATE/DELETE ABORT triggers."""
    with _AUDIT_LOCK:
        conn.executescript(AUDIT_SCHEMA_SQL)
        conn.commit()


def append_audit_event(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    owner: str,
    tool_name: str,
    data_scope: str,
    dlp_upgraded: bool,
    routed_tier: str,
    routed_model: str,
    prompt_tokens: int,
    completion_tokens: int,
    actual_cost_usd: float,
    naive_cloud_cost_usd: float,
    decision: str,
    reason_code: str,
    reason: str,
    target_host: str = "",
    metadata: dict[str, Any] | None = None,
    timestamp_utc: str | None = None,
) -> dict[str, Any]:
    """Append one immutable redacted authorization event to aegis_audit_log."""
    audit_id = f"aud_{uuid.uuid4().hex[:16]}"
    ts = (timestamp_utc or "").strip() or utc_now_iso()
    clean_reason = str(redact_for_audit(reason or "", max_str_len=400))
    clean_meta = redact_for_audit(metadata or {}, max_str_len=200)
    clean_meta_json = json.dumps(clean_meta, default=str, separators=(",", ":"))
    decision_norm = (decision or "DENY").strip().upper()

    with _AUDIT_LOCK:
        conn.execute(
            """
            INSERT INTO aegis_audit_log (
                audit_id, timestamp_utc, agent_id, owner, tool_name, data_scope,
                dlp_upgraded, routed_tier, routed_model, prompt_tokens, completion_tokens,
                actual_cost_usd, naive_cloud_cost_usd, decision, reason_code, reason,
                target_host, metadata_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                audit_id,
                ts,
                (agent_id or "unknown").strip().lower(),
                (owner or "unknown").strip(),
                (tool_name or "unknown").strip(),
                (data_scope or "private").strip().lower(),
                1 if dlp_upgraded else 0,
                (routed_tier or "none").strip().lower(),
                (routed_model or "none").strip(),
                max(0, int(prompt_tokens or 0)),
                max(0, int(completion_tokens or 0)),
                round(max(0.0, float(actual_cost_usd or 0.0)), 6),
                round(max(0.0, float(naive_cloud_cost_usd or 0.0)), 6),
                decision_norm,
                (reason_code or "UNKNOWN").strip().upper(),
                clean_reason,
                (target_host or "").strip().lower(),
                clean_meta_json,
            ),
        )
        conn.commit()

    return {
        "audit_id": audit_id,
        "timestamp_utc": ts,
        "agent_id": (agent_id or "unknown").strip().lower(),
        "owner": (owner or "unknown").strip(),
        "tool_name": (tool_name or "unknown").strip(),
        "data_scope": (data_scope or "private").strip().lower(),
        "dlp_upgraded": bool(dlp_upgraded),
        "routed_tier": (routed_tier or "none").strip().lower(),
        "routed_model": (routed_model or "none").strip(),
        "prompt_tokens": max(0, int(prompt_tokens or 0)),
        "completion_tokens": max(0, int(completion_tokens or 0)),
        "actual_cost_usd": round(max(0.0, float(actual_cost_usd or 0.0)), 6),
        "naive_cloud_cost_usd": round(max(0.0, float(naive_cloud_cost_usd or 0.0)), 6),
        "decision": decision_norm,
        "reason_code": (reason_code or "UNKNOWN").strip().upper(),
        "reason": clean_reason,
        "target_host": (target_host or "").strip().lower(),
    }


def get_agent_monthly_spend_usd(
    conn: sqlite3.Connection,
    agent_id: str,
    now_utc: datetime | None = None,
) -> float:
    """Return total logged USD spend for an agent in the current UTC calendar month."""
    dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    month_start = dt.strftime("%Y-%m-01T00:00:00Z")
    clean_id = (agent_id or "").strip().lower()
    init_audit_db(conn)
    with _AUDIT_LOCK:
        row = conn.execute(
            """
            SELECT COALESCE(SUM(actual_cost_usd), 0.0)
            FROM aegis_audit_log
            WHERE agent_id = ? AND decision = 'ALLOW' AND timestamp_utc >= ?
            """,
            (clean_id, month_start),
        ).fetchone()
    return round(float(row[0] or 0.0), 6)


def query_audit_events(
    conn: sqlite3.Connection,
    *,
    agent_id: str | None = None,
    decision: str | None = None,
    since_utc: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Query redacted append-only audit log rows with optional filters."""
    clauses: list[str] = []
    params: list[Any] = []
    if agent_id:
        clauses.append("agent_id = ?")
        params.append(agent_id.strip().lower())
    if decision:
        clauses.append("decision = ?")
        params.append(decision.strip().upper())
    if since_utc:
        clauses.append("timestamp_utc >= ?")
        params.append(since_utc.strip())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(1, min(1000, int(limit)))
    sql = f"SELECT * FROM aegis_audit_log {where_sql} ORDER BY timestamp_utc DESC, audit_id DESC LIMIT ?"
    params.append(safe_limit)
    init_audit_db(conn)

    with _AUDIT_LOCK:
        rows = conn.execute(sql, tuple(params)).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        item = dict(r)
        item["dlp_upgraded"] = bool(item.get("dlp_upgraded"))
        try:
            item["metadata"] = json.loads(item.pop("metadata_json") or "{}")
        except Exception:
            item["metadata"] = {}
        out.append(item)
    return out
