"""Hard safety boundaries and log/error secret & PII redaction."""

from __future__ import annotations

import re
from typing import Any


ALLOWED_CAPABILITIES = frozenset({"read", "summarize", "alert", "draft"})
FORBIDDEN_ACTIONS = frozenset({
    "send_email",
    "delete_email",
    "archive_email",
    "label_email",
    "modify_email",
    "buy",
    "purchase",
    "trade_execute",
    "place_order",
    "post_social",
    "modify_external_account",
    "write_gmail",
})

SENSITIVE_KEYS = frozenset({
    "body",
    "raw_body",
    "html_body",
    "email_body",
    "payload",
    "access_token",
    "refresh_token",
    "encrypted_token",
    "token",
    "id_token",
    "api_key",
    "apikey",
    "secret",
    "client_secret",
    "password",
    "authorization",
    "discord_webhook_url",
    "webhook_url",
})

_SECRET_PATTERNS = [
    (re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE), "Bearer [REDACTED]"),
    (re.compile(r"https://discord(?:app)?\.com/api/webhooks/[^\s\"']+"), "https://discord.com/api/webhooks/[REDACTED]"),
    (re.compile(r"AIza[0-9A-Za-z_\-]{25,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bya29\.[A-Za-z0-9._\-]{16,}"), "[REDACTED_OAUTH_TOKEN]"),
    (re.compile(r"\b1//[A-Za-z0-9._\-]{16,}"), "[REDACTED_REFRESH_TOKEN]"),
]


class SafetyViolationError(PermissionError):
    """Raised when code attempts a disallowed external mutation or forbidden capability."""

    def __init__(self, reason: str, next_step: str = "Cortex is restricted to read, summarize, alert, and local draft actions only."):
        super().__init__(reason)
        self.next_step = next_step


def assert_capability_allowed(action: str) -> None:
    """Enforce read/summarize/alert/draft-only capability invariant."""
    norm = (action or "").strip().lower()
    if norm in ALLOWED_CAPABILITIES:
        return
    if norm in FORBIDDEN_ACTIONS:
        raise SafetyViolationError(
            f"Action `{norm}` is hard-blocked: Cortex never sends email, modifies external accounts, buys assets, or posts externally."
        )
    raise SafetyViolationError(
        f"Unrecognized action `{norm}` is blocked by default. Only {sorted(ALLOWED_CAPABILITIES)} are permitted."
    )


def redact_secrets_and_pii(value: Any, max_str_len: int = 500) -> Any:
    """Recursively strip secrets, tokens, webhook URLs, and email body fields before logging."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.lower() in SENSITIVE_KEYS:
                cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = redact_secrets_and_pii(v, max_str_len=max_str_len)
        return cleaned
    if isinstance(value, list):
        return [redact_secrets_and_pii(item, max_str_len=max_str_len) for item in value]
    if isinstance(value, str):
        out = value
        for pattern, repl in _SECRET_PATTERNS:
            out = pattern.sub(repl, out)
        if len(out) > max_str_len:
            out = out[:max_str_len] + "...[TRUNCATED]"
        return out
    return value
