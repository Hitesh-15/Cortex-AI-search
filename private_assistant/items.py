"""Stable item store and /items/<id> deep-link renderer for alerts and briefings."""

from __future__ import annotations

import html
import json
import sqlite3
import uuid
from typing import Any

from private_assistant.db import _DB_LOCK, utc_now_iso


def create_item(
    conn: sqlite3.Connection,
    user_id: str,
    item_type: str,
    title: str,
    summary: str,
    tag: str = "",
    source_url: str = "",
    metadata: dict[str, Any] | None = None,
    item_id: str | None = None,
) -> dict[str, Any]:
    iid = (item_id or "").strip() or f"itm_{uuid.uuid4().hex[:16]}"
    now = utc_now_iso()
    meta_json = json.dumps(metadata or {})
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO items(id, user_id, item_type, title, summary, tag, source_url, metadata_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title = excluded.title,
                summary = excluded.summary,
                tag = excluded.tag,
                source_url = excluded.source_url,
                metadata_json = excluded.metadata_json
            WHERE items.user_id = excluded.user_id
            """,
            (iid, user_id, item_type or "alert", (title or "Alert Item")[:300], (summary or "")[:4000], tag or "", source_url or "", meta_json, now),
        )
        conn.commit()
    item = get_item(conn, iid, user_id=user_id)
    if item is None:
        raise PermissionError("Item ID conflict across users")
    return item


def get_item(conn: sqlite3.Connection, item_id: str, user_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM items WHERE id = ? AND user_id = ?",
        (item_id, user_id),
    ).fetchone()
    if row is None:
        return None
    d = dict(row)
    try:
        d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
    except Exception:
        d["metadata"] = {}
    return d


def build_item_url(item_id: str, base_url: str) -> str:
    clean_base = (base_url or "http://127.0.0.1:8080").strip().rstrip("/")
    clean_id = (item_id or "").strip().lstrip("/")
    return f"{clean_base}/items/{clean_id}"


def render_item_page(item: dict[str, Any] | None, item_id: str) -> tuple[int, str]:
    esc_id = html.escape(item_id or "")
    if item is None:
        return 404, f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Item Not Found • Cortex</title>
<style>
body {{ background:#090d16; color:#f8fafc; font-family:system-ui,-apple-system,sans-serif; margin:0; padding:32px; display:flex; justify-content:center; }}
.card {{ max-width:640px; width:100%; background:#111827; border:1px solid rgba(248,113,113,0.35); border-radius:12px; padding:28px; }}
h1 {{ margin:0 0 10px 0; color:#fca5a5; font-size:1.4rem; }}
p {{ color:#cbd5e1; line-height:1.55; }}
a {{ color:#38bdf8; text-decoration:none; font-weight:600; }}
</style>
</head>
<body>
  <div class="card">
    <h1>404 — Item Not Found</h1>
    <p>No alert or research item matches ID <code>{esc_id}</code> in your account. It may have been deleted or belong to another user.</p>
    <p><a href="/">← Back to Cortex Home</a> &nbsp;•&nbsp; <a href="/help">Help</a></p>
  </div>
</body>
</html>"""

    title = html.escape(str(item.get("title") or "Alert Item"))
    summary = html.escape(str(item.get("summary") or ""))
    tag = html.escape(str(item.get("tag") or item.get("item_type") or "alert"))
    created_at = html.escape(str(item.get("created_at") or ""))
    src = str(item.get("source_url") or "").strip()
    meta = item.get("metadata") or {}
    meta_html = ""
    if isinstance(meta, dict) and meta:
        rows = "".join(
            f"<li><strong>{html.escape(str(k))}:</strong> {html.escape(str(v))}</li>"
            for k, v in meta.items()
            if str(k).lower() not in ("raw_body", "body", "html_body")
        )
        if rows:
            meta_html = f"<ul>{rows}</ul>"
    src_html = (
        f'<p><strong>Original Source:</strong> <a href="{html.escape(src)}" target="_blank" rel="noopener noreferrer">{html.escape(src)}</a></p>'
        if src else "<p><em>Source: Local summary (no external link)</em></p>"
    )
    return 200, f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title} • Cortex Item</title>
<style>
body {{ background:#090d16; color:#f8fafc; font-family:system-ui,-apple-system,sans-serif; margin:0; padding:32px; display:flex; justify-content:center; }}
.card {{ max-width:740px; width:100%; background:#111827; border:1px solid rgba(56,189,248,0.3); border-radius:12px; padding:28px; }}
.badge {{ display:inline-block; padding:3px 10px; border-radius:999px; font-size:0.78rem; background:rgba(16,185,129,0.16); color:#34d399; border:1px solid rgba(16,185,129,0.35); margin-bottom:10px; }}
h1 {{ margin:4px 0 12px 0; font-size:1.35rem; color:#f8fafc; }}
p, li {{ color:#cbd5e1; line-height:1.6; }}
a {{ color:#38bdf8; word-break:break-all; }}
</style>
</head>
<body>
  <div class="card">
    <span class="badge">{tag}</span>
    <h1>{title}</h1>
    <p style="font-size:0.84rem; color:#94a3b8;">Item ID: <code>{esc_id}</code> • Created: {created_at}</p>
    <p>{summary}</p>
    {src_html}
    {meta_html}
    <p style="margin-top:20px;"><a href="/">← Back to Cortex Home</a></p>
  </div>
</body>
</html>"""
