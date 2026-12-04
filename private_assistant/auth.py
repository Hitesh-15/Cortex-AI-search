"""Firebase Auth ID token verification and invite-only multi-user access control."""

from __future__ import annotations

import sqlite3
from typing import Any, Callable

from google.auth.transport import requests as google_requests
from google.oauth2 import id_token as google_id_token

from private_assistant.config import AppConfig
from private_assistant.db import _DB_LOCK, delete_user_data, ensure_user, utc_now_iso
from private_assistant.guardrails import OutboundGuard


class AuthError(PermissionError):
    def __init__(self, status: int, code: str, error: str, next_step: str):
        super().__init__(error)
        self.status = status
        self.code = code
        self.error = error
        self.next_step = next_step


def verify_firebase_id_token(
    token: str,
    project_id: str,
    verifier_fn: Callable[[str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify a Firebase Auth JWT ID token using Google's public certs (no Firestore)."""
    clean_token = (token or "").strip()
    if not clean_token:
        raise AuthError(401, "MISSING_TOKEN", "Sign-in token is missing.", "Sign in with Firebase Auth first.")

    if verifier_fn is not None:
        claims = verifier_fn(clean_token, project_id)
        if not isinstance(claims, dict) or not (claims.get("email") or claims.get("sub") or claims.get("user_id")):
            raise AuthError(401, "INVALID_TOKEN", "Sign-in token could not be verified.", "Sign in again with Firebase Auth.")
        return claims

    if not project_id:
        raise AuthError(
            500,
            "FIREBASE_PROJECT_NOT_SET",
            "FIREBASE_PROJECT_ID is not configured on the server.",
            "Set FIREBASE_PROJECT_ID in .env before verifying Firebase tokens.",
        )

    OutboundGuard.validate_url(
        "https://www.googleapis.com/robot/v1/metadata/x509/securetoken@system.gserviceaccount.com",
        purpose="firebase_auth",
        data_scope="personal",
        method="GET",
    )
    try:
        req = google_requests.Request()
        claims = google_id_token.verify_firebase_token(clean_token, req, audience=project_id)
        if not claims:
            raise ValueError("Empty claims")
        return claims
    except Exception as exc:
        raise AuthError(
            401,
            "INVALID_FIREBASE_TOKEN",
            f"Firebase sign-in token is invalid or expired: {exc}",
            "Refresh your sign-in session in Settings -> Sign In.",
        ) from exc


def invite_user(conn: sqlite3.Connection, admin_user_id: str, email: str) -> dict[str, Any]:
    clean_email = (email or "").strip().lower()
    if not clean_email or "@" not in clean_email:
        raise ValueError("Provide a valid email address to invite.")
    now = utc_now_iso()
    with _DB_LOCK:
        conn.execute(
            "INSERT OR IGNORE INTO invites(email, invited_by, created_at) VALUES (?, ?, ?)",
            (clean_email, admin_user_id, now),
        )
        conn.commit()
    return {"ok": True, "email": clean_email, "invited_by": admin_user_id, "created_at": now}


def revoke_invite(conn: sqlite3.Connection, email: str) -> bool:
    clean_email = (email or "").strip().lower()
    with _DB_LOCK:
        cur = conn.execute("DELETE FROM invites WHERE LOWER(email) = ?", (clean_email,))
        conn.commit()
        return cur.rowcount > 0


def list_invites_and_users(conn: sqlite3.Connection) -> dict[str, Any]:
    invites = [dict(r) for r in conn.execute("SELECT email, invited_by, created_at FROM invites ORDER BY created_at DESC").fetchall()]
    users = [
        dict(r)
        for r in conn.execute("SELECT user_id, email, display_name, is_admin, onboarded, created_at FROM users ORDER BY created_at DESC").fetchall()
    ]
    return {"ok": True, "invites": invites, "users": users}


def remove_user_and_access(conn: sqlite3.Connection, target_user_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT email FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
    if row:
        revoke_invite(conn, row["email"])
    return delete_user_data(conn, target_user_id)


def authorize_claims(conn: sqlite3.Connection, config: AppConfig, claims: dict[str, Any]) -> dict[str, Any]:
    """Enforce admin or invite-only allowlist before granting a user session."""
    email = str(claims.get("email") or "").strip().lower()
    uid = str(claims.get("user_id") or claims.get("sub") or email).strip()
    display_name = str(claims.get("name") or "").strip()
    if not uid or not email:
        raise AuthError(401, "INVALID_CLAIMS", "Token missing required email or user ID.", "Sign in with a verified email.")

    admin_email = (config.admin_email or "").strip().lower()
    is_admin = bool(admin_email and email == admin_email)
    if not is_admin:
        invited = conn.execute("SELECT email FROM invites WHERE LOWER(email) = ?", (email,)).fetchone()
        if invited is None:
            raise AuthError(
                403,
                "INVITE_REQUIRED",
                f"Access denied for `{email}`: this private Cortex assistant is invite-only.",
                "Ask the server admin to invite your email via Admin -> Invite User.",
            )

    return ensure_user(conn, uid, email, display_name=display_name, is_admin=is_admin)
