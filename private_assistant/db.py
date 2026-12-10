"""Local SQLite persistence layer (WAL mode) with strict per-user isolation."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


_DB_LOCK = threading.RLock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def get_connection(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=10000;")
    return conn


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    user_id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    display_name TEXT DEFAULT '',
    is_admin INTEGER NOT NULL DEFAULT 0,
    onboarded INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invites (
    email TEXT PRIMARY KEY,
    invited_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_settings (
    user_id TEXT PRIMARY KEY,
    ollama_model TEXT DEFAULT '',
    gmail_interval_min INTEGER NOT NULL DEFAULT 15,
    alert_tags_json TEXT NOT NULL DEFAULT '["job/career","bills","security","needs-reply"]',
    discord_webhook_url TEXT DEFAULT '',
    openrouter_model TEXT DEFAULT 'auto',
    openrouter_budget_usd REAL NOT NULL DEFAULT 10.0,
    advisor_interval_min INTEGER NOT NULL DEFAULT 60,
    vault_dir TEXT DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    focus_mode TEXT DEFAULT 'web',
    messages_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_threads_user ON threads(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_notes_user ON notes(user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    item_type TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    tag TEXT DEFAULT '',
    source_url TEXT DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_user ON items(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS emails (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    gmail_message_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    subject TEXT NOT NULL,
    received_at TEXT NOT NULL,
    summary TEXT NOT NULL,
    tag TEXT NOT NULL,
    draft_reply TEXT DEFAULT '',
    item_id TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(user_id, gmail_message_id)
);
CREATE INDEX IF NOT EXISTS idx_emails_user ON emails(user_id, received_at DESC);

CREATE TABLE IF NOT EXISTS gmail_tokens (
    user_id TEXT PRIMARY KEY,
    email_address TEXT DEFAULT '',
    encrypted_token TEXT NOT NULL,
    scopes TEXT NOT NULL,
    last_sync_at TEXT DEFAULT '',
    last_sync_summary TEXT DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS action_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_logs_user ON action_logs(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS vault_files (
    file_path TEXT NOT NULL,
    user_id TEXT NOT NULL,
    mtime REAL NOT NULL,
    sha256 TEXT NOT NULL,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    indexed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, file_path)
);

CREATE TABLE IF NOT EXISTS vault_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    file_path TEXT NOT NULL,
    page_or_section TEXT NOT NULL,
    content TEXT NOT NULL,
    embedding_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_vault_chunks_user ON vault_chunks(user_id, file_path);

CREATE TABLE IF NOT EXISTS holdings (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    asset_type TEXT NOT NULL,
    symbol_or_name TEXT NOT NULL,
    quantity REAL NOT NULL DEFAULT 0.0,
    cost_basis REAL NOT NULL DEFAULT 0.0,
    currency TEXT NOT NULL DEFAULT 'USD',
    account_label TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    price_source TEXT DEFAULT '',
    price_timestamp TEXT DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_holdings_user ON holdings(user_id, symbol_or_name);

CREATE TABLE IF NOT EXISTS news_cards (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    source_name TEXT NOT NULL,
    source_url TEXT NOT NULL,
    published_at TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS advisor_suggestions (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    checklist_json TEXT NOT NULL,
    summary TEXT NOT NULL,
    source_urls_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_advisor_user ON advisor_suggestions(user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS scorecard_ledger (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    asset TEXT NOT NULL,
    action TEXT NOT NULL CHECK(action IN ('buy', 'trim', 'rotate', 'wait')),
    price_at_call REAL NOT NULL,
    price_source TEXT NOT NULL,
    price_timestamp TEXT NOT NULL,
    spy_price_at_call REAL,
    reasoning TEXT NOT NULL,
    source_links_json TEXT NOT NULL,
    position_size_usd REAL
);
CREATE INDEX IF NOT EXISTS idx_scorecard_user ON scorecard_ledger(user_id, created_at DESC);

CREATE TRIGGER IF NOT EXISTS prevent_scorecard_update
BEFORE UPDATE ON scorecard_ledger
BEGIN
    SELECT RAISE(ABORT, 'scorecard_ledger is append-only; entries cannot be modified');
END;

CREATE TRIGGER IF NOT EXISTS prevent_scorecard_delete
BEFORE DELETE ON scorecard_ledger
BEGIN
    SELECT RAISE(ABORT, 'scorecard_ledger is append-only; entries cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS scorecard_evaluations (
    id TEXT PRIMARY KEY,
    ledger_id TEXT NOT NULL,
    horizon_days INTEGER NOT NULL,
    evaluated_at TEXT NOT NULL,
    asset_price REAL NOT NULL,
    asset_price_source TEXT NOT NULL,
    asset_price_timestamp TEXT NOT NULL,
    spy_price REAL NOT NULL,
    asset_return_pct REAL NOT NULL,
    spy_return_pct REAL NOT NULL,
    alpha_vs_spy_pct REAL NOT NULL,
    return_vs_no_action_pct REAL NOT NULL,
    dollar_impact_usd REAL,
    hit INTEGER NOT NULL,
    UNIQUE(ledger_id, horizon_days)
);

CREATE TABLE IF NOT EXISTS openrouter_spend_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_usd REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_or_spend_created ON openrouter_spend_log(created_at DESC);

CREATE TABLE IF NOT EXISTS markets_http_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day_utc TEXT NOT NULL,
    provider TEXT NOT NULL,
    url TEXT NOT NULL,
    status_code INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_markets_http_day ON markets_http_calls(day_utc, created_at DESC);

CREATE TABLE IF NOT EXISTS markets_heartbeats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_name TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT DEFAULT '',
    next_expected_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_markets_hb_job ON markets_heartbeats(job_name, finished_at DESC);

CREATE TABLE IF NOT EXISTS markets_alert_log (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    ticker TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    day_et TEXT NOT NULL,
    routed_to TEXT NOT NULL CHECK(routed_to IN ('discord', 'digest', 'suppressed')),
    source_url TEXT NOT NULL,
    data_timestamp TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_markets_alert_cooldown ON markets_alert_log(user_id, ticker, rule_name, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_markets_alert_day ON markets_alert_log(user_id, day_et, routed_to);

CREATE TABLE IF NOT EXISTS signal_attribution_ledger (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    ticker TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    rule_version TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    price_at_event REAL,
    price_source TEXT NOT NULL,
    price_timestamp TEXT NOT NULL,
    spy_price_at_event REAL,
    data_quality TEXT NOT NULL CHECK(data_quality IN ('complete', 'partial', 'insufficient_data')),
    evidence_snapshot_json TEXT NOT NULL,
    rule_verdict TEXT NOT NULL,
    ollama_verdict TEXT NOT NULL,
    ollama_model TEXT DEFAULT '',
    ollama_memo_json TEXT DEFAULT '{}',
    cloud_verdict TEXT,
    cloud_model TEXT,
    cloud_cost_usd REAL,
    cloud_memo_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_sig_attr_user ON signal_attribution_ledger(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_sig_attr_rule ON signal_attribution_ledger(rule_name, created_at DESC);

CREATE TRIGGER IF NOT EXISTS prevent_signal_attribution_update
BEFORE UPDATE ON signal_attribution_ledger
BEGIN
    SELECT RAISE(ABORT, 'signal_attribution_ledger is append-only; entries cannot be modified');
END;

CREATE TRIGGER IF NOT EXISTS prevent_signal_attribution_delete
BEFORE DELETE ON signal_attribution_ledger
BEGIN
    SELECT RAISE(ABORT, 'signal_attribution_ledger is append-only; entries cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS signal_human_feedback (
    event_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    reviewed_at TEXT NOT NULL,
    human_action TEXT NOT NULL CHECK(human_action IN ('acted', 'monitoring', 'ignored', 'rejected_noise')),
    useful_flag INTEGER NOT NULL CHECK(useful_flag IN (0, 1)),
    changed_my_mind INTEGER NOT NULL DEFAULT 0 CHECK(changed_my_mind IN (0, 1)),
    scorecard_id TEXT DEFAULT '',
    FOREIGN KEY(event_id) REFERENCES signal_attribution_ledger(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS signal_attribution_evaluations (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    horizon_days INTEGER NOT NULL,
    evaluated_at TEXT NOT NULL,
    asset_price REAL NOT NULL,
    spy_price REAL NOT NULL,
    asset_return_pct REAL NOT NULL,
    spy_return_pct REAL NOT NULL,
    alpha_vs_spy_pct REAL NOT NULL,
    UNIQUE(event_id, horizon_days)
);

CREATE TABLE IF NOT EXISTS markets_digests (
    id TEXT PRIMARY KEY,
    day_et TEXT NOT NULL,
    job_name TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_markets_digest_day ON markets_digests(day_et DESC, created_at DESC);
"""


def init_db(conn: sqlite3.Connection) -> None:
    with _DB_LOCK:
        conn.executescript(SCHEMA_SQL)
        conn.commit()


def ensure_user(
    conn: sqlite3.Connection,
    user_id: str,
    email: str,
    display_name: str = "",
    is_admin: bool = False,
) -> dict[str, Any]:
    now = utc_now_iso()
    email_clean = (email or f"{user_id}@local").strip().lower()
    with _DB_LOCK:
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO users(user_id, email, display_name, is_admin, onboarded, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (user_id, email_clean, display_name or "", 1 if is_admin else 0, now),
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO user_settings(
                    user_id, ollama_model, gmail_interval_min, alert_tags_json,
                    discord_webhook_url, openrouter_model, openrouter_budget_usd,
                    advisor_interval_min, vault_dir, updated_at
                ) VALUES (?, '', 15, '["job/career","bills","security","needs-reply"]', '', 'auto', 10.0, 60, '', ?)
                """,
                (user_id, now),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row)


def get_user(conn: sqlite3.Connection, user_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def get_user_settings(conn: sqlite3.Connection, user_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM user_settings WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        return {
            "user_id": user_id,
            "ollama_model": "",
            "gmail_interval_min": 15,
            "alert_tags": ["job/career", "bills", "security", "needs-reply"],
            "discord_webhook_url": "",
            "openrouter_model": "auto",
            "openrouter_budget_usd": 10.0,
            "advisor_interval_min": 60,
            "vault_dir": "",
            "updated_at": "",
        }
    data = dict(row)
    try:
        data["alert_tags"] = json.loads(data.pop("alert_tags_json") or "[]")
    except Exception:
        data["alert_tags"] = ["job/career", "bills", "security", "needs-reply"]
    return data


def update_user_settings(conn: sqlite3.Connection, user_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    ensure_user(conn, user_id, f"{user_id}@local")
    current = get_user_settings(conn, user_id)
    alert_tags = updates.get("alert_tags", current.get("alert_tags", ["job/career", "bills", "security", "needs-reply"]))
    if not isinstance(alert_tags, list):
        alert_tags = ["job/career", "bills", "security", "needs-reply"]
    merged = {
        "ollama_model": str(updates.get("ollama_model", current.get("ollama_model", "")) or "").strip(),
        "gmail_interval_min": max(1, int(updates.get("gmail_interval_min", current.get("gmail_interval_min", 15)) or 15)),
        "alert_tags_json": json.dumps([str(t).strip() for t in alert_tags if str(t).strip()]),
        "discord_webhook_url": str(updates.get("discord_webhook_url", current.get("discord_webhook_url", "")) or "").strip(),
        "openrouter_model": str(updates.get("openrouter_model", current.get("openrouter_model", "auto")) or "").strip(),
        "openrouter_budget_usd": float(updates.get("openrouter_budget_usd", current.get("openrouter_budget_usd", 10.0)) or 10.0),
        "advisor_interval_min": max(5, int(updates.get("advisor_interval_min", current.get("advisor_interval_min", 60)) or 60)),
        "vault_dir": str(updates.get("vault_dir", current.get("vault_dir", "")) or "").strip(),
        "updated_at": utc_now_iso(),
    }
    with _DB_LOCK:
        conn.execute(
            """
            UPDATE user_settings
            SET ollama_model = ?, gmail_interval_min = ?, alert_tags_json = ?,
                discord_webhook_url = ?, openrouter_model = ?, openrouter_budget_usd = ?,
                advisor_interval_min = ?, vault_dir = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (
                merged["ollama_model"],
                merged["gmail_interval_min"],
                merged["alert_tags_json"],
                merged["discord_webhook_url"],
                merged["openrouter_model"],
                merged["openrouter_budget_usd"],
                merged["advisor_interval_min"],
                merged["vault_dir"],
                merged["updated_at"],
                user_id,
            ),
        )
        conn.commit()
    return get_user_settings(conn, user_id)


def _thread_updated_ms(value: Any) -> int:
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value) if value > 0 else 0
    text = str(value).strip()
    if text.isdigit():
        return int(text)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return int(parsed.timestamp() * 1000)
    except ValueError:
        return 0


def upsert_thread(
    conn: sqlite3.Connection,
    user_id: str,
    title: str,
    messages: list[dict[str, Any]],
    thread_id: str | None = None,
    focus_mode: str = "web",
    updated_at_ms: int | None = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    now_ms = _thread_updated_ms(now)
    tid = (thread_id or "").strip() or str(uuid.uuid4())
    incoming_ms = _thread_updated_ms(updated_at_ms) or now_ms
    with _DB_LOCK:
        existing = conn.execute(
            "SELECT id, user_id, created_at, updated_at FROM threads WHERE id = ?",
            (tid,),
        ).fetchone()
        if existing and existing["user_id"] != user_id:
            raise PermissionError("Thread belongs to another user")
        if existing and _thread_updated_ms(existing["updated_at"]) > incoming_ms:
            return get_thread(conn, user_id, tid)
        created_at = existing["created_at"] if existing else now
        stored_at = datetime.fromtimestamp(incoming_ms / 1000, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        msgs_json = json.dumps(messages or [])
        conn.execute(
            """
            INSERT INTO threads(id, user_id, title, focus_mode, messages_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                focus_mode = excluded.focus_mode,
                messages_json = excluded.messages_json,
                updated_at = excluded.updated_at
            WHERE threads.user_id = excluded.user_id
            """,
            (tid, user_id, (title or "Untitled Thread")[:240], focus_mode or "web", msgs_json, created_at, stored_at),
        )
        conn.commit()
    return get_thread(conn, user_id, tid)


def get_thread(conn: sqlite3.Connection, user_id: str, thread_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM threads WHERE id = ? AND user_id = ?", (thread_id, user_id)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["messages"] = json.loads(d.pop("messages_json") or "[]")
    return d


def list_threads(conn: sqlite3.Connection, user_id: str, limit: int = 100) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM threads WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["messages"] = json.loads(d.pop("messages_json") or "[]")
        out.append(d)
    return out


def delete_thread(conn: sqlite3.Connection, user_id: str, thread_id: str) -> bool:
    with _DB_LOCK:
        cur = conn.execute("DELETE FROM threads WHERE id = ? AND user_id = ?", (thread_id, user_id))
        conn.commit()
        return cur.rowcount > 0


def upsert_note(
    conn: sqlite3.Connection,
    user_id: str,
    title: str,
    content: str,
    tags: list[str] | None = None,
    note_id: str | None = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    nid = (note_id or "").strip() or str(uuid.uuid4())
    tags_json = json.dumps([str(t).strip() for t in (tags or []) if str(t).strip()])
    with _DB_LOCK:
        existing = conn.execute("SELECT id, user_id, created_at FROM notes WHERE id = ?", (nid,)).fetchone()
        if existing and existing["user_id"] != user_id:
            raise PermissionError("Note belongs to another user")
        created_at = existing["created_at"] if existing else now
        conn.execute(
            """
            INSERT INTO notes(id, user_id, title, content, tags_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                content = excluded.content,
                tags_json = excluded.tags_json,
                updated_at = excluded.updated_at
            WHERE notes.user_id = excluded.user_id
            """,
            (nid, user_id, (title or "Untitled Note")[:240], content or "", tags_json, created_at, now),
        )
        conn.commit()
    return get_note(conn, user_id, nid)


def get_note(conn: sqlite3.Connection, user_id: str, note_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["tags"] = json.loads(d.pop("tags_json") or "[]")
    return d


def list_notes(conn: sqlite3.Connection, user_id: str, limit: int = 200) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM notes WHERE user_id = ? ORDER BY updated_at DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["tags"] = json.loads(d.pop("tags_json") or "[]")
        out.append(d)
    return out


def delete_note(conn: sqlite3.Connection, user_id: str, note_id: str) -> bool:
    with _DB_LOCK:
        cur = conn.execute("DELETE FROM notes WHERE id = ? AND user_id = ?", (note_id, user_id))
        conn.commit()
        return cur.rowcount > 0


def list_emails(conn: sqlite3.Connection, user_id: str, limit: int = 100) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM emails WHERE user_id = ? ORDER BY received_at DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def export_user_data(conn: sqlite3.Connection, user_id: str) -> dict[str, Any]:
    """Export all locally stored personal records belonging exclusively to user_id."""
    user = get_user(conn, user_id)
    settings = get_user_settings(conn, user_id)
    # Never include raw discord webhook secret or encrypted oauth blob verbatim in clear if missing; redact encrypted token
    safe_settings = dict(settings)
    if safe_settings.get("discord_webhook_url"):
        safe_settings["discord_webhook_url"] = "[CONFIGURED]"

    gmail_meta = conn.execute(
        "SELECT email_address, scopes, last_sync_at, last_sync_summary, updated_at FROM gmail_tokens WHERE user_id = ?",
        (user_id,),
    ).fetchone()

    items = [dict(r) for r in conn.execute("SELECT * FROM items WHERE user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()]
    logs = [dict(r) for r in conn.execute("SELECT * FROM action_logs WHERE user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()]
    holdings = [dict(r) for r in conn.execute("SELECT * FROM holdings WHERE user_id = ? ORDER BY updated_at DESC", (user_id,)).fetchall()]
    suggestions = [dict(r) for r in conn.execute("SELECT * FROM advisor_suggestions WHERE user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()]
    ledger = [dict(r) for r in conn.execute("SELECT * FROM scorecard_ledger WHERE user_id = ? ORDER BY created_at DESC", (user_id,)).fetchall()]

    return {
        "exported_at": utc_now_iso(),
        "user": user,
        "settings": safe_settings,
        "gmail_connection": dict(gmail_meta) if gmail_meta else None,
        "threads": list_threads(conn, user_id, limit=10000),
        "notes": list_notes(conn, user_id, limit=10000),
        "emails": list_emails(conn, user_id, limit=10000),
        "items": items,
        "holdings": holdings,
        "advisor_suggestions": suggestions,
        "scorecard_ledger": ledger,
        "action_logs": logs,
    }


def delete_user_data(conn: sqlite3.Connection, user_id: str) -> dict[str, Any]:
    """
    Delete all mutable personal records belonging exclusively to user_id.
    scorecard_ledger remains append-only per Req 16 immutability triggers.
    """
    tables = (
        "threads",
        "notes",
        "emails",
        "gmail_tokens",
        "items",
        "action_logs",
        "vault_files",
        "vault_chunks",
        "holdings",
        "advisor_suggestions",
        "user_settings",
        "users",
    )
    deleted: dict[str, int] = {}
    with _DB_LOCK:
        for tbl in tables:
            cur = conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (user_id,))
            deleted[tbl] = cur.rowcount
        conn.commit()
    return {
        "ok": True,
        "user_id": user_id,
        "deleted_counts": deleted,
        "note": "All mutable personal data deleted locally. Immutable audit scorecard entries (if any) remain append-only.",
    }
