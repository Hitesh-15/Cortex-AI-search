"""Immutable SQLite ledger storing frozen predictions, scored outcomes, and human feedback."""

from __future__ import annotations

import json
import math
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any


_LEDGER_LOCK = threading.RLock()

VALID_VARIANTS: tuple[str, ...] = ("rule_only", "local_model", "cloud_model", "human")
VALID_HUMAN_ACTIONS: frozenset[str] = frozenset({"acted", "monitoring", "ignored", "rejected_noise"})

PROOFLEDGER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS proof_predictions (
    event_id TEXT PRIMARY KEY,
    domain TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    variant TEXT NOT NULL,
    model_name TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    baseline_id TEXT NOT NULL,
    verdict TEXT NOT NULL,
    thesis_json TEXT NOT NULL,
    ai_cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_proof_pred_domain_variant
    ON proof_predictions(domain, variant, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_proof_pred_domain_rule
    ON proof_predictions(domain, rule_name, created_at DESC);

CREATE TABLE IF NOT EXISTS proof_outcomes (
    outcome_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES proof_predictions(event_id),
    domain TEXT NOT NULL,
    horizon_label TEXT NOT NULL,
    baseline_value REAL NOT NULL,
    observed_value REAL NOT NULL,
    lift_over_baseline REAL NOT NULL,
    beat_baseline INTEGER NOT NULL,
    value_usd REAL NOT NULL,
    outcome_json TEXT NOT NULL,
    evaluated_at TEXT NOT NULL,
    UNIQUE(event_id, horizon_label)
);

CREATE INDEX IF NOT EXISTS idx_proof_out_event
    ON proof_outcomes(event_id);

CREATE TABLE IF NOT EXISTS proof_human_feedback (
    feedback_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES proof_predictions(event_id),
    human_action TEXT NOT NULL,
    useful_flag INTEGER NOT NULL,
    notes TEXT DEFAULT '',
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_proof_fb_event
    ON proof_human_feedback(event_id, recorded_at DESC);

CREATE TRIGGER IF NOT EXISTS prevent_proof_predictions_update
BEFORE UPDATE ON proof_predictions
BEGIN
    SELECT RAISE(ABORT, 'proof_predictions is immutable: UPDATE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS prevent_proof_predictions_delete
BEFORE DELETE ON proof_predictions
BEGIN
    SELECT RAISE(ABORT, 'proof_predictions is immutable: DELETE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS prevent_proof_outcomes_update
BEFORE UPDATE ON proof_outcomes
BEGIN
    SELECT RAISE(ABORT, 'proof_outcomes is immutable: UPDATE is forbidden');
END;

CREATE TRIGGER IF NOT EXISTS prevent_proof_outcomes_delete
BEFORE DELETE ON proof_outcomes
BEGIN
    SELECT RAISE(ABORT, 'proof_outcomes is immutable: DELETE is forbidden');
END;
"""


def utc_now_iso(now_utc: datetime | None = None) -> str:
    dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def fetchall_dicts(cursor: sqlite3.Cursor) -> list[dict[str, Any]]:
    """Convert SQLite cursor rows to dicts regardless of connection row_factory."""
    cols = [col[0] for col in (cursor.description or ())]
    rows = cursor.fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        if isinstance(row, sqlite3.Row):
            out.append(dict(row))
        else:
            out.append(dict(zip(cols, row)))
    return out


def fetchone_dict(cursor: sqlite3.Cursor) -> dict[str, Any] | None:
    cols = [col[0] for col in (cursor.description or ())]
    row = cursor.fetchone()
    if row is None:
        return None
    if isinstance(row, sqlite3.Row):
        return dict(row)
    return dict(zip(cols, row))


def init_proofledger_db(conn: sqlite3.Connection) -> None:
    """Create immutable prediction/outcome ledger tables, feedback table, and ABORT triggers."""
    with _LEDGER_LOCK:
        conn.executescript(PROOFLEDGER_SCHEMA_SQL)
        conn.commit()


def freeze_prediction(
    conn: sqlite3.Connection,
    *,
    domain: str,
    agent_id: str,
    variant: str,
    model_name: str,
    rule_name: str,
    subject_id: str,
    baseline_id: str,
    verdict: str,
    thesis_payload: dict[str, Any] | None = None,
    ai_cost_usd: float = 0.0,
    created_at: str | None = None,
    event_id: str | None = None,
) -> dict[str, Any]:
    """Append an immutable prediction record protected against subsequent UPDATE/DELETE."""
    init_proofledger_db(conn)
    norm_domain = (domain or "").strip().lower()
    norm_variant = (variant or "").strip().lower()
    if not norm_domain:
        raise ValueError("domain must be non-empty.")
    if norm_variant not in VALID_VARIANTS:
        raise ValueError(f"Unsupported variant `{variant}`; expected one of {VALID_VARIANTS}.")
    raw_cost = float(ai_cost_usd if ai_cost_usd is not None else 0.0)
    if not math.isfinite(raw_cost) or raw_cost < 0.0:
        raise ValueError(f"ai_cost_usd must be a finite number >= 0 (got {ai_cost_usd}).")
    cost = round(raw_cost, 6)
    if norm_variant in ("rule_only", "local_model") and cost != 0.0:
        raise ValueError(f"Variant `{norm_variant}` must run at $0.00 AI spend (got {cost}).")

    eid = (event_id or "").strip() or f"pl_{uuid.uuid4().hex[:14]}"
    ts = (created_at or "").strip() or utc_now_iso()
    thesis_json = json.dumps(thesis_payload or {}, default=str, separators=(",", ":"))
    clean_agent = (agent_id or "unknown").strip().lower()
    clean_model = (model_name or norm_variant).strip()
    clean_rule = (rule_name or "unspecified").strip()
    clean_subject = (subject_id or "").strip().upper()
    clean_baseline = (baseline_id or "").strip()
    clean_verdict = (verdict or "").strip().lower()

    with _LEDGER_LOCK:
        conn.execute(
            """
            INSERT INTO proof_predictions(
                event_id, domain, agent_id, variant, model_name, rule_name,
                subject_id, baseline_id, verdict, thesis_json, ai_cost_usd, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid,
                norm_domain,
                clean_agent,
                norm_variant,
                clean_model,
                clean_rule,
                clean_subject,
                clean_baseline,
                clean_verdict,
                thesis_json,
                cost,
                ts,
            ),
        )
        conn.commit()

    return {
        "event_id": eid,
        "domain": norm_domain,
        "agent_id": clean_agent,
        "variant": norm_variant,
        "model_name": clean_model,
        "rule_name": clean_rule,
        "subject_id": clean_subject,
        "baseline_id": clean_baseline,
        "verdict": clean_verdict,
        "thesis": thesis_payload or {},
        "ai_cost_usd": cost,
        "created_at": ts,
    }


def get_prediction(conn: sqlite3.Connection, event_id: str) -> dict[str, Any] | None:
    init_proofledger_db(conn)
    with _LEDGER_LOCK:
        cur = conn.execute("SELECT * FROM proof_predictions WHERE event_id = ?", ((event_id or "").strip(),))
        row = fetchone_dict(cur)
    if not row:
        return None
    try:
        row["thesis"] = json.loads(row.pop("thesis_json") or "{}")
    except Exception:
        row["thesis"] = {}
    return row


def list_predictions(
    conn: sqlite3.Connection,
    *,
    domain: str | None = None,
    variant: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    init_proofledger_db(conn)
    clauses: list[str] = []
    params: list[Any] = []
    if domain:
        clauses.append("domain = ?")
        params.append(domain.strip().lower())
    if variant:
        clauses.append("variant = ?")
        params.append(variant.strip().lower())
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    safe_limit = max(1, min(2000, int(limit)))
    params.append(safe_limit)
    with _LEDGER_LOCK:
        cur = conn.execute(
            f"SELECT * FROM proof_predictions {where_sql} ORDER BY created_at DESC, event_id DESC LIMIT ?",
            tuple(params),
        )
        rows = fetchall_dicts(cur)
    for row in rows:
        try:
            row["thesis"] = json.loads(row.pop("thesis_json") or "{}")
        except Exception:
            row["thesis"] = {}
    return rows


def record_outcome(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    horizon_label: str,
    scored: dict[str, Any],
    outcome_payload: dict[str, Any] | None = None,
    evaluated_at: str | None = None,
) -> dict[str, Any]:
    """Persist an immutable domain-scored outcome tied to a frozen prediction."""
    pred = get_prediction(conn, event_id)
    if pred is None:
        raise ValueError(f"Unknown prediction event_id `{event_id}`.")
    horizon = (horizon_label or "default").strip()
    oid = f"plo_{uuid.uuid4().hex[:14]}"
    ts = (evaluated_at or "").strip() or utc_now_iso()
    out_json = json.dumps(outcome_payload or scored.get("detail") or {}, default=str, separators=(",", ":"))
    baseline_val = float(scored["baseline_value"])
    observed_val = float(scored["observed_value"])
    lift_val = float(scored["lift_over_baseline"])
    beat_flag = 1 if scored.get("beat_baseline") else 0
    val_usd = float(scored["value_usd"])

    with _LEDGER_LOCK:
        conn.execute(
            """
            INSERT INTO proof_outcomes(
                outcome_id, event_id, domain, horizon_label, baseline_value,
                observed_value, lift_over_baseline, beat_baseline, value_usd,
                outcome_json, evaluated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                oid,
                pred["event_id"],
                pred["domain"],
                horizon,
                baseline_val,
                observed_val,
                lift_val,
                beat_flag,
                val_usd,
                out_json,
                ts,
            ),
        )
        conn.commit()

    return {
        "outcome_id": oid,
        "event_id": pred["event_id"],
        "domain": pred["domain"],
        "horizon_label": horizon,
        "baseline_value": baseline_val,
        "observed_value": observed_val,
        "lift_over_baseline": lift_val,
        "beat_baseline": bool(beat_flag),
        "value_usd": val_usd,
        "evaluated_at": ts,
    }


def record_feedback(
    conn: sqlite3.Connection,
    *,
    event_id: str,
    human_action: str,
    useful_flag: bool | int,
    notes: str = "",
    recorded_at: str | None = None,
) -> dict[str, Any]:
    """Record human triage feedback separately without mutating the frozen prediction."""
    pred = get_prediction(conn, event_id)
    if pred is None:
        raise ValueError(f"Unknown prediction event_id `{event_id}`.")
    action = (human_action or "").strip().lower()
    if action not in VALID_HUMAN_ACTIONS:
        raise ValueError(f"Unsupported human_action `{human_action}`; expected one of {sorted(VALID_HUMAN_ACTIONS)}.")
    fid = f"plf_{uuid.uuid4().hex[:14]}"
    ts = (recorded_at or "").strip() or utc_now_iso()
    useful = 1 if bool(useful_flag) else 0

    with _LEDGER_LOCK:
        conn.execute(
            """
            INSERT INTO proof_human_feedback(feedback_id, event_id, human_action, useful_flag, notes, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (fid, pred["event_id"], action, useful, (notes or "").strip()[:500], ts),
        )
        conn.commit()

    return {
        "feedback_id": fid,
        "event_id": pred["event_id"],
        "human_action": action,
        "useful_flag": useful,
        "recorded_at": ts,
    }
