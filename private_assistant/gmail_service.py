"""Read-only Gmail OAuth2 tracking, Fernet encrypted token storage, and local Ollama summarization."""

from __future__ import annotations

import base64
import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

import requests
from cryptography.fernet import Fernet, InvalidToken

from private_assistant.action_log import log_action
from private_assistant.config import AppConfig
from private_assistant.db import _DB_LOCK, get_user_settings, update_user_settings, utc_now_iso
from private_assistant.discord_alerts import dispatch_email_alert_if_important
from private_assistant.guardrails import OutboundGuard, format_error, format_sync_summary
from private_assistant.items import create_item
from private_assistant.ollama_client import OllamaClient
from private_assistant.safety import assert_capability_allowed


GMAIL_READONLY_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GMAIL_LIST_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
VALID_EMAIL_TAGS = ("job/career", "bills", "security", "needs-reply", "deliveries", "promos", "fyi")

_AUTOMATED_SENDER_MARKERS = (
    "no-reply@",
    "noreply@",
    "do-not-reply@",
    "donotreply@",
    "notifications@",
    "notification@",
    "mailer-daemon@",
    "automated@",
    "newsletter@",
    "updates@",
)

_SECURITY_ALERT_MARKERS = (
    "security alert",
    "password was changed",
    "password changed",
    "new passkey",
    "passkey was added",
    "new sign-in",
    "suspicious sign-in",
    "unauthorized access",
    "two-step verification",
)

_HUMAN_REPLY_CUES = (
    "?",
    "please reply",
    "let me know",
    "rsvp",
    "schedule",
    "can you",
    "could you",
    "confirm",
)


class GmailScopeViolationError(PermissionError):
    """Raised whenever an OAuth request or token includes any non-readonly scope."""


class TokenCrypto:
    """Encrypt and decrypt OAuth tokens locally using Fernet symmetric authenticated encryption."""

    def __init__(self, key_str: str = "", fallback_key_file: Path | None = None):
        key_bytes = self._resolve_key(key_str, fallback_key_file)
        self._fernet = Fernet(key_bytes)

    @staticmethod
    def _resolve_key(key_str: str, fallback_key_file: Path | None) -> bytes:
        clean = (key_str or "").strip()
        if clean and "replace-with" not in clean.lower():
            return clean.encode("utf-8")
        if fallback_key_file is not None:
            fallback_key_file.parent.mkdir(parents=True, exist_ok=True)
            if fallback_key_file.exists():
                return fallback_key_file.read_bytes().strip()
            generated = Fernet.generate_key()
            fallback_key_file.write_bytes(generated)
            return generated
        return Fernet.generate_key()

    def encrypt_dict(self, data: dict[str, Any]) -> str:
        raw = json.dumps(data).encode("utf-8")
        return self._fernet.encrypt(raw).decode("utf-8")

    def decrypt_dict(self, token_blob: str) -> dict[str, Any]:
        try:
            raw = self._fernet.decrypt((token_blob or "").encode("utf-8"))
            parsed = json.loads(raw.decode("utf-8"))
            return parsed if isinstance(parsed, dict) else {}
        except (InvalidToken, Exception) as exc:
            raise ValueError("Stored Gmail token could not be decrypted. Disconnect and re-authorize Gmail.") from exc


def validate_readonly_scopes(scope_str: str) -> list[str]:
    """Ensure ONLY gmail.readonly (plus optional openid/email profile) and NO write scopes are granted."""
    scopes = [s.strip() for s in str(scope_str or "").replace(",", " ").split() if s.strip()]
    if GMAIL_READONLY_SCOPE not in scopes:
        raise GmailScopeViolationError(
            f"OAuth token rejected: missing required `{GMAIL_READONLY_SCOPE}` scope."
        )
    for sc in scopes:
        if "gmail" in sc.lower() and sc != GMAIL_READONLY_SCOPE:
            raise GmailScopeViolationError(
                f"Blocked non-readonly Gmail scope `{sc}`. Only `{GMAIL_READONLY_SCOPE}` is permitted."
            )
        if "mail.google.com" in sc.lower():
            raise GmailScopeViolationError("Blocked full-access mail scope.")
    return scopes


def create_oauth_state(crypto: TokenCrypto, user_id: str) -> str:
    """Create a short-lived Fernet-signed OAuth state token binding callback redirects to user_id."""
    return crypto.encrypt_dict({"user_id": user_id, "ts": int(time.time()), "nonce": uuid.uuid4().hex})


def verify_oauth_state(crypto: TokenCrypto, state_token: str, max_age_seconds: int = 600) -> str:
    """Decrypt and validate signed OAuth state token, returning the bound user_id."""
    if not (state_token or "").strip():
        raise ValueError("Missing Gmail OAuth state token.")
    try:
        payload = crypto.decrypt_dict(state_token.strip())
    except Exception as exc:
        raise ValueError("Invalid Gmail OAuth state token.") from exc
    uid = str(payload.get("user_id") or "").strip()
    ts = int(payload.get("ts") or 0)
    if not uid or ts <= 0:
        raise ValueError("Malformed Gmail OAuth state payload.")
    if (time.time() - ts) > max_age_seconds:
        raise ValueError("Gmail OAuth state expired. Start Connect Gmail again from Cortex.")
    return uid


def build_auth_url(
    config: AppConfig,
    user_id: str,
    state: str = "",
    crypto: TokenCrypto | None = None,
) -> dict[str, Any]:
    """Generate read-only Gmail OAuth2 consent URL for a secondary account."""
    if not config.gmail_client_id:
        return format_error(
            "GMAIL_NOT_CONFIGURED",
            "Gmail OAuth Client ID is not configured in .env.",
            "Set GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET in .env and restart Cortex.",
        )
    OutboundGuard.validate_url(GOOGLE_AUTH_ENDPOINT, purpose="gmail_oauth", data_scope="personal", method="GET")
    resolved_state = state.strip() if state else (create_oauth_state(crypto, user_id) if crypto is not None else user_id)
    params = {
        "client_id": config.gmail_client_id,
        "redirect_uri": config.gmail_redirect_uri,
        "response_type": "code",
        "scope": GMAIL_READONLY_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": resolved_state,
    }
    return {
        "ok": True,
        "auth_url": f"{GOOGLE_AUTH_ENDPOINT}?{urlencode(params)}",
        "scope": GMAIL_READONLY_SCOPE,
        "state": resolved_state,
    }


def save_encrypted_gmail_token(
    conn: sqlite3.Connection,
    crypto: TokenCrypto,
    user_id: str,
    token_payload: dict[str, Any],
    email_address: str = "",
) -> dict[str, Any]:
    scopes = validate_readonly_scopes(str(token_payload.get("scope") or GMAIL_READONLY_SCOPE))
    encrypted = crypto.encrypt_dict(token_payload)
    now = utc_now_iso()
    with _DB_LOCK:
        conn.execute(
            """
            INSERT INTO gmail_tokens(user_id, email_address, encrypted_token, scopes, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                email_address = COALESCE(NULLIF(excluded.email_address, ''), gmail_tokens.email_address),
                encrypted_token = excluded.encrypted_token,
                scopes = excluded.scopes,
                updated_at = excluded.updated_at
            """,
            (user_id, email_address, encrypted, " ".join(scopes), now),
        )
        conn.commit()
    return {"ok": True, "user_id": user_id, "scopes": scopes, "email_address": email_address}


def exchange_code(
    conn: sqlite3.Connection,
    crypto: TokenCrypto,
    config: AppConfig,
    user_id: str,
    code: str,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    if not config.gmail_client_id or not config.gmail_client_secret:
        return format_error(
            "GMAIL_NOT_CONFIGURED",
            "GMAIL_CLIENT_ID or GMAIL_CLIENT_SECRET missing in .env.",
            "Fill GMAIL_CLIENT_ID and GMAIL_CLIENT_SECRET in .env and restart Cortex.",
        )
    OutboundGuard.validate_url(GOOGLE_TOKEN_ENDPOINT, purpose="gmail_oauth_token", data_scope="personal", method="POST")
    poster = http_post or requests.post
    resp = poster(
        GOOGLE_TOKEN_ENDPOINT,
        data={
            "code": code,
            "client_id": config.gmail_client_id,
            "client_secret": config.gmail_client_secret,
            "redirect_uri": config.gmail_redirect_uri,
            "grant_type": "authorization_code",
        },
        timeout=15,
    )
    if getattr(resp, "status_code", 500) != 200:
        return format_error(
            "GMAIL_OAUTH_FAILED",
            f"Google OAuth code exchange failed with HTTP {getattr(resp, 'status_code', 'error')}.",
            "Re-open the Gmail Connect link and complete consent with your secondary Gmail account.",
        )
    payload = resp.json()
    try:
        saved = save_encrypted_gmail_token(conn, crypto, user_id, payload)
    except GmailScopeViolationError as exc:
        return format_error("GMAIL_SCOPE_REJECTED", str(exc), "Grant only the read-only Gmail permission.")
    return {"ok": True, **saved}


def _decode_base64url(data: str) -> str:
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _extract_email_fields(msg_json: dict[str, Any]) -> dict[str, str]:
    payload = msg_json.get("payload") or {}
    headers = {str(h.get("name") or "").lower(): str(h.get("value") or "") for h in (payload.get("headers") or []) if isinstance(h, dict)}
    sender = headers.get("from", "Unknown Sender")
    subject = headers.get("subject", "(No Subject)")
    received_at = headers.get("date", "") or utc_now_iso()

    body_text = ""
    parts = payload.get("parts") or []
    if parts:
        for p in parts:
            if isinstance(p, dict) and p.get("mimeType") == "text/plain":
                body_text = _decode_base64url((p.get("body") or {}).get("data") or "")
                if body_text:
                    break
    if not body_text:
        body_text = _decode_base64url((payload.get("body") or {}).get("data") or "")
    if not body_text:
        body_text = str(msg_json.get("snippet") or "")

    return {
        "gmail_message_id": str(msg_json.get("id") or uuid.uuid4().hex[:12]),
        "sender": sender,
        "subject": subject,
        "received_at": received_at,
        "body_text": body_text.strip(),
    }


def _is_automated_sender(sender: str) -> bool:
    low = (sender or "").lower()
    return any(marker in low for marker in _AUTOMATED_SENDER_MARKERS)


def _is_security_alert(subject: str, body_text: str) -> bool:
    txt = f"{subject} {body_text}".lower()
    return any(marker in txt for marker in _SECURITY_ALERT_MARKERS)


def _is_older_than_hours(received_at: str, max_age_hours: float = 24.0) -> bool:
    raw = (received_at or "").strip()
    if not raw:
        return False
    dt: datetime | None = None
    try:
        dt = parsedate_to_datetime(raw)
    except Exception:
        dt = None
    if dt is None:
        try:
            iso = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            dt = datetime.fromisoformat(iso)
        except Exception:
            return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    else:
        dt = dt.astimezone(timezone.utc)
    return (datetime.now(timezone.utc) - dt) > timedelta(hours=max_age_hours)


def _heuristic_tag(subject: str, body_text: str, sender: str = "") -> str:
    if _is_security_alert(subject, body_text):
        return "security"
    txt = f"{subject} {body_text}".lower()
    if any(k in txt for k in ("interview", "recruiter", "offer", "application", "job", "role", "career")):
        return "job/career"
    if any(k in txt for k in ("invoice", "bill", "statement", "payment due", "autopay", "amount due")):
        return "bills"
    if any(k in txt for k in ("shipped", "delivery", "tracking", "arriving", "out for delivery", "package")):
        return "deliveries"
    if any(k in txt for k in ("sale", "discount", "promo", "unsubscribe", "% off", "deal")):
        return "promos"
    if _is_automated_sender(sender):
        return "fyi"
    if any(cue in txt for cue in _HUMAN_REPLY_CUES):
        return "needs-reply"
    return "fyi"


def _summarize_with_local_ollama(ollama: OllamaClient, email_fields: dict[str, str]) -> dict[str, str]:
    assert_capability_allowed("summarize")
    system = (
        "Summarize this private email in one clear sentence, assign ONE tag from "
        "[job/career, bills, security, needs-reply, deliveries, promos, fyi] "
        "(use fyi for automated/no-reply notices & confirmations; security for login/password/passkey alerts; "
        "needs-reply ONLY when a real person expects a reply), and write an optional short local-only draft reply "
        "if needed (otherwise empty string). Reply strictly as JSON: "
        '{"summary":"...","tag":"...","draft_reply":"..."}.'
    )
    prompt = f"From: {email_fields['sender']}\nSubject: {email_fields['subject']}\nBody:\n{email_fields['body_text'][:3000]}"
    res = ollama.generate(
        prompt=prompt,
        system_prompt=system,
        data_scope="email",
        allow_cloud_fallback=False,
        format_json=True,
        think=False,
    )
    if not res.ok:
        raise RuntimeError(res.error)

    raw = res.text.strip()
    start = raw.find("{")
    end = raw.rfind("}")
    summary = ""
    tag = ""
    draft = ""
    if 0 <= start < end:
        try:
            obj = json.loads(raw[start : end + 1])
            summary = str(obj.get("summary") or "").strip()
            tag = str(obj.get("tag") or "").strip().lower()
            draft = str(obj.get("draft_reply") or "").strip()
        except Exception:
            pass
    if not summary:
        summary = " ".join(raw.splitlines()[:2]).strip()[:240]
    if tag not in VALID_EMAIL_TAGS:
        tag = _heuristic_tag(email_fields["subject"], email_fields["body_text"], sender=email_fields["sender"])
    if _is_automated_sender(email_fields["sender"]) and tag == "needs-reply":
        tag = "security" if _is_security_alert(email_fields["subject"], email_fields["body_text"]) else "fyi"
        draft = ""
    if tag == "needs-reply":
        assert_capability_allowed("draft")
    return {"summary": summary, "tag": tag, "draft_reply": draft}


def _fetch_unread_messages_readonly(
    access_token: str,
    max_results: int = 10,
    http_get: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    getter = http_get or requests.get
    list_url = OutboundGuard.validate_url(GMAIL_LIST_URL, purpose="gmail_list", data_scope="personal", method="GET")
    headers = {"Authorization": f"Bearer {access_token}"}
    list_resp = getter(list_url, headers=headers, params={"maxResults": max_results, "q": "in:inbox"}, timeout=15)
    if getattr(list_resp, "status_code", 500) == 401:
        raise PermissionError("Gmail access token expired or revoked. Re-authorize read-only Gmail access in Onboarding/Settings.")
    if getattr(list_resp, "status_code", 500) != 200:
        raise RuntimeError(f"Gmail list messages failed with HTTP {getattr(list_resp, 'status_code', 'error')}.")
    ids = [m.get("id") for m in (list_resp.json().get("messages") or []) if isinstance(m, dict) and m.get("id")]
    results: list[dict[str, Any]] = []
    for mid in ids[:max_results]:
        msg_url = OutboundGuard.validate_url(f"{GMAIL_LIST_URL}/{mid}", purpose="gmail_get_message", data_scope="personal", method="GET")
        m_resp = getter(msg_url, headers=headers, timeout=15)
        if getattr(m_resp, "status_code", 500) == 200:
            results.append(m_resp.json())
    return results


def sync_user_gmail(
    conn: sqlite3.Connection,
    crypto: TokenCrypto,
    config: AppConfig,
    user_id: str,
    ollama: OllamaClient,
    http_get: Callable[..., Any] | None = None,
    http_post: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Read-only Gmail sync: pull new messages, summarize locally via Ollama, tag, and send Discord alerts."""
    assert_capability_allowed("read")
    row = conn.execute("SELECT * FROM gmail_tokens WHERE user_id = ?", (user_id,)).fetchone()
    if row is None:
        err = format_error(
            "GMAIL_NOT_CONNECTED",
            "Gmail is not connected for your account.",
            "Click Connect Gmail (read-only) in Settings or Onboarding to authorize your secondary Gmail account.",
        )
        log_action(conn, user_id, "gmail_scheduler", "gmail_sync", "blocked", err["error"])
        return err

    try:
        validate_readonly_scopes(row["scopes"])
        token_dict = crypto.decrypt_dict(row["encrypted_token"])
    except (GmailScopeViolationError, ValueError) as exc:
        err = format_error("GMAIL_TOKEN_INVALID", str(exc), "Reconnect your secondary Gmail account using read-only OAuth.")
        log_action(conn, user_id, "gmail_scheduler", "gmail_sync", "failed", err["error"])
        return err

    access_token = str(token_dict.get("access_token") or "")
    if not access_token:
        err = format_error(
            "GMAIL_TOKEN_EXPIRED",
            "Stored Gmail access token is missing or expired.",
            "Re-authorize your secondary Gmail account (gmail.readonly).",
        )
        log_action(conn, user_id, "gmail_scheduler", "gmail_sync", "failed", err["error"])
        return err

    try:
        raw_messages = _fetch_unread_messages_readonly(access_token, max_results=15, http_get=http_get)
    except PermissionError as exc:
        return format_error("GMAIL_TOKEN_EXPIRED", str(exc), "Reconnect Gmail in Settings -> Gmail.")
    except Exception as exc:
        return format_error("GMAIL_FETCH_ERROR", f"Failed to fetch Gmail inbox: {exc}", "Check network access and try syncing again.")

    synced_count = 0
    alerts_sent = 0
    now_display = datetime.now().strftime("%I:%M %p").lstrip("0")

    for msg_json in raw_messages:
        fields = _extract_email_fields(msg_json)
        existing = conn.execute(
            "SELECT id FROM emails WHERE user_id = ? AND gmail_message_id = ?",
            (user_id, fields["gmail_message_id"]),
        ).fetchone()
        if existing is not None:
            continue

        try:
            analyzed = _summarize_with_local_ollama(ollama, fields)
        except Exception as exc:
            return format_error(
                "OLLAMA_UNAVAILABLE",
                f"{exc}",
                "Start Ollama with `ollama serve` on this laptop. Cloud AI is hard-blocked for email content.",
            )

        item = create_item(
            conn,
            user_id=user_id,
            item_type="email_summary",
            title=fields["subject"],
            summary=analyzed["summary"],
            tag=analyzed["tag"],
            source_url="",
            metadata={"sender": fields["sender"], "received_at": fields["received_at"], "draft_reply": analyzed["draft_reply"]},
        )
        email_id = f"eml_{uuid.uuid4().hex[:14]}"
        with _DB_LOCK:
            conn.execute(
                """
                INSERT INTO emails(id, user_id, gmail_message_id, sender, subject, received_at, summary, tag, draft_reply, item_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    email_id,
                    user_id,
                    fields["gmail_message_id"],
                    fields["sender"],
                    fields["subject"],
                    fields["received_at"],
                    analyzed["summary"],
                    analyzed["tag"],
                    analyzed["draft_reply"],
                    item["id"],
                    utc_now_iso(),
                ),
            )
            conn.commit()
        synced_count += 1

        if _is_older_than_hours(fields["received_at"], max_age_hours=24.0):
            alert_res = {
                "ok": True,
                "sent": False,
                "skipped_reason": "Email older than 24h (indexed silently without backfill alert)",
            }
        else:
            alert_res = dispatch_email_alert_if_important(
                conn=conn,
                user_id=user_id,
                default_webhook_url=config.discord_webhook_url,
                base_url=config.tailscale_base_url,
                email_record={
                    "sender": fields["sender"],
                    "subject": fields["subject"],
                    "summary": analyzed["summary"],
                    "tag": analyzed["tag"],
                    "item_id": item["id"],
                },
                http_post=http_post,
            )
        if alert_res.get("sent"):
            alerts_sent += 1
            log_action(
                conn,
                user_id,
                "discord_alerts",
                "discord_alert",
                "sent",
                f"Sent alert for `{fields['subject']}` [{analyzed['tag']}] -> /items/{item['id']}",
                details={"item_id": item["id"], "tag": analyzed["tag"]},
            )
        else:
            log_action(
                conn,
                user_id,
                "discord_alerts",
                "discord_alert_skipped",
                "skipped" if alert_res.get("skipped_reason") else "failed",
                str(alert_res.get("skipped_reason") or alert_res.get("error") or "Alert not sent"),
                details={"item_id": item["id"], "tag": analyzed["tag"]},
            )

    summary_text = format_sync_summary(synced_count, now_display, alerts_sent)
    with _DB_LOCK:
        conn.execute(
            "UPDATE gmail_tokens SET last_sync_at = ?, last_sync_summary = ?, updated_at = ? WHERE user_id = ?",
            (utc_now_iso(), summary_text, utc_now_iso(), user_id),
        )
        conn.commit()
    log_action(conn, user_id, "gmail_scheduler", "gmail_sync", "success", summary_text, details={"synced_count": synced_count, "alerts_sent": alerts_sent})
    return {
        "ok": True,
        "synced_count": synced_count,
        "alerts_sent": alerts_sent,
        "last_sync": now_display,
        "summary": summary_text,
    }


def set_gmail_schedule(conn: sqlite3.Connection, user_id: str, interval_minutes: int) -> dict[str, Any]:
    val = max(1, int(interval_minutes))
    updated = update_user_settings(conn, user_id, {"gmail_interval_min": val})
    return {"ok": True, "gmail_interval_min": updated["gmail_interval_min"]}


class GmailScheduler:
    """Periodic read-only background sync scheduler with exponential backoff on failed syncs."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        crypto: TokenCrypto,
        config: AppConfig,
        ollama: OllamaClient,
        *,
        base_backoff_seconds: float = 60.0,
        max_backoff_seconds: float = 1800.0,
    ):
        self.conn = conn
        self.crypto = crypto
        self.config = config
        self.ollama = ollama
        self.base_backoff_seconds = max(1.0, float(base_backoff_seconds))
        self.max_backoff_seconds = max(self.base_backoff_seconds, float(max_backoff_seconds))
        self._failure_counts: dict[str, int] = {}
        self._next_retry_ts: dict[str, float] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once_for_due_users(self, now_ts: float | None = None) -> list[dict[str, Any]]:
        results = []
        rows = self.conn.execute("SELECT user_id, last_sync_at FROM gmail_tokens").fetchall()
        now = float(now_ts) if now_ts is not None else datetime.now().timestamp()
        for r in rows:
            uid = r["user_id"]
            if now < self._next_retry_ts.get(uid, 0.0):
                continue
            interval_sec = get_user_settings(self.conn, uid).get("gmail_interval_min", 15) * 60
            last_iso = r["last_sync_at"]
            due = True
            if last_iso:
                try:
                    last_dt = datetime.fromisoformat(last_iso.replace("Z", "+00:00"))
                    due = (now - last_dt.timestamp()) >= interval_sec
                except Exception:
                    due = True
            if due:
                try:
                    res = sync_user_gmail(self.conn, self.crypto, self.config, uid, self.ollama)
                except Exception as exc:
                    res = {"ok": False, "code": "GMAIL_SYNC_EXCEPTION", "error": str(exc)}
                if res.get("ok"):
                    self._failure_counts.pop(uid, None)
                    self._next_retry_ts.pop(uid, None)
                    results.append({"user_id": uid, **res})
                else:
                    fails = self._failure_counts.get(uid, 0) + 1
                    self._failure_counts[uid] = fails
                    backoff = min(self.max_backoff_seconds, self.base_backoff_seconds * (2 ** (fails - 1)))
                    self._next_retry_ts[uid] = now + backoff
                    results.append({"user_id": uid, **res, "backoff_seconds": backoff, "failure_count": fails})
        return results

    def start(self, poll_seconds: float = 60.0) -> None:
        if self._thread and self._thread.is_alive():
            return

        def _loop() -> None:
            while not self._stop_event.wait(poll_seconds):
                try:
                    self.run_once_for_due_users()
                except Exception:
                    pass

        self._thread = threading.Thread(target=_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
