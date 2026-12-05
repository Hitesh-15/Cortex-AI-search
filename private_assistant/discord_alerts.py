"""Discord webhook alert builder & dispatcher (deep links + body exclusion + tag filter)."""

from __future__ import annotations

import sqlite3
from typing import Any, Callable

import requests

from private_assistant.db import get_user_settings
from private_assistant.guardrails import OutboundGuard, format_error
from private_assistant.items import build_item_url
from private_assistant.safety import assert_capability_allowed


DEFAULT_IMPORTANT_TAGS = ["job/career", "bills", "security", "needs-reply"]


def _one_line(text: str, max_len: int = 220) -> str:
    compact = " ".join(str(text or "").split())
    if len(compact) > max_len:
        return compact[: max_len - 3] + "..."
    return compact


def build_alert_payload(
    item_id: str,
    title: str,
    summary: str,
    tag: str,
    base_url: str,
    source_url: str = "",
    sender: str = "",
) -> dict[str, Any]:
    """Build a short Discord webhook payload linking ONLY to /items/<id> plus optional source URL."""
    assert_capability_allowed("alert")
    clean_base = (base_url or "http://127.0.0.1:8080").strip()
    if "100.x.y.z" in clean_base.lower():
        clean_base = "http://127.0.0.1:8080"
    deep_link = build_item_url(item_id, clean_base)
    clean_summary = _one_line(summary, max_len=240)
    lines = [f"[{tag or 'alert'}] {title}"]
    if sender:
        lines.append(f"From: {_one_line(sender, 120)}")
    lines.append(f"Summary: {clean_summary}")
    lines.append(f"Open item: {deep_link}")
    if source_url:
        lines.append(f"Original source: {source_url.strip()}")

    fields = [
        {"name": "Tag", "value": tag or "alert", "inline": True},
        {"name": "Item Link", "value": deep_link, "inline": False},
    ]
    if sender:
        fields.insert(0, {"name": "Sender", "value": _one_line(sender, 120), "inline": True})
    if source_url:
        fields.append({"name": "Original Source", "value": source_url.strip(), "inline": False})

    return {
        "username": "Cortex Private Assistant",
        "content": "\n".join(lines),
        "embeds": [
            {
                "title": _one_line(title, 180),
                "description": clean_summary,
                "url": deep_link,
                "fields": fields,
            }
        ],
    }


def should_send_alert_for_tag(tag: str, important_tags: list[str] | None = None) -> bool:
    allowed = {str(t).strip().lower() for t in (important_tags if important_tags is not None else DEFAULT_IMPORTANT_TAGS) if str(t).strip()}
    return (tag or "").strip().lower() in allowed


def send_discord_alert(
    webhook_url: str,
    item_id: str,
    title: str,
    summary: str,
    tag: str,
    base_url: str,
    source_url: str = "",
    sender: str = "",
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Validate webhook via OutboundGuard and POST concise deep-linked alert to Discord."""
    url = (webhook_url or "").strip()
    if not url or "REPLACE_" in url:
        return format_error(
            "DISCORD_WEBHOOK_MISSING",
            "Discord webhook is not configured yet.",
            "Add your real DISCORD_WEBHOOK_URL in .env or Settings -> Discord Alerts.",
        )

    OutboundGuard.validate_url(url, purpose="discord", data_scope="personal", method="POST")
    payload = build_alert_payload(
        item_id=item_id,
        title=title,
        summary=summary,
        tag=tag,
        base_url=base_url,
        source_url=source_url,
        sender=sender,
    )
    poster = http_post or requests.post
    try:
        resp = poster(url, json=payload, timeout=10)
        status_code = getattr(resp, "status_code", 204)
        if 200 <= status_code < 300 or status_code == 204:
            return {
                "ok": True,
                "sent": True,
                "item_url": build_item_url(item_id, base_url),
                "source_url": source_url,
            }
        detail = ""
        try:
            body_text = (getattr(resp, "text", "") or "").strip()
            if body_text:
                detail = f" Detail: {body_text[:180]}"
        except Exception:
            detail = ""
        return format_error(
            "DISCORD_HTTP_ERROR",
            f"Discord webhook returned HTTP {status_code}.{detail}",
            "Verify DISCORD_WEBHOOK_URL and CORTEX_TAILSCALE_BASE_URL in .env are valid.",
        )
    except requests.RequestException as exc:
        return format_error(
            "DISCORD_NETWORK_ERROR",
            f"Could not reach Discord webhook: {exc}",
            "Check internet connectivity on the laptop and verify DISCORD_WEBHOOK_URL.",
        )


def dispatch_email_alert_if_important(
    conn: sqlite3.Connection,
    user_id: str,
    default_webhook_url: str,
    base_url: str,
    email_record: dict[str, Any],
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Alert only if email tag matches user's configured important tags. Never send full email body."""
    settings = get_user_settings(conn, user_id)
    important_tags = settings.get("alert_tags") or DEFAULT_IMPORTANT_TAGS
    tag = str(email_record.get("tag") or "")
    if not should_send_alert_for_tag(tag, important_tags):
        return {"ok": True, "sent": False, "skipped_reason": f"Tag `{tag}` not in alert tags {important_tags}"}

    webhook = settings.get("discord_webhook_url") or default_webhook_url
    safe_summary = _one_line(str(email_record.get("summary") or ""), max_len=200)
    return send_discord_alert(
        webhook_url=webhook,
        item_id=str(email_record.get("item_id") or ""),
        title=str(email_record.get("subject") or "New Email"),
        summary=safe_summary,
        tag=tag,
        base_url=base_url,
        source_url="",
        sender=str(email_record.get("sender") or ""),
        http_post=http_post,
    )
