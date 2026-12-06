"""Standalone fail-closed data-scope classifier, DLP scanner, and audit redactor."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


PUBLIC_DATA_SCOPES: frozenset[str] = frozenset({
    "public",
    "public_web",
    "public_market",
    "public_news",
    "public_filing",
    "public_press",
})

PRIVATE_METADATA_KEYS: frozenset[str] = frozenset({
    "vault_path",
    "email_body",
    "body",
    "raw_body",
    "html_body",
    "payload",
    "ssn",
    "account_number",
    "holdings",
    "medical",
    "password",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "encrypted_token",
    "id_token",
    "token",
    "secret",
    "client_secret",
    "authorization",
    "webhook_url",
    "discord_webhook_url",
})

_DLP_TEXT_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    ("ssn_pattern", re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[REDACTED_SSN]"),
    ("bearer_token", re.compile(r"Bearer\s+[A-Za-z0-9._\-]+", re.IGNORECASE), "Bearer [REDACTED]"),
    ("discord_webhook", re.compile(r"https://discord(?:app)?\.com/api/webhooks/[^\s\"']+"), "https://discord.com/api/webhooks/[REDACTED]"),
    ("api_key_prefix", re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{12,}|AIza[0-9A-Za-z_\-]{20,})"), "[REDACTED_KEY]"),
    ("oauth_token", re.compile(r"\b(?:ya29\.[A-Za-z0-9._\-]{12,}|1//[A-Za-z0-9._\-]{12,})"), "[REDACTED_OAUTH_TOKEN]"),
    ("private_key_block", re.compile(r"-----BEGIN\s+(?:RSA|EC|DSA|OPENSSH|PGP|PRIVATE)\s+KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    ("email_address", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
)

_PRIVATE_META_STRING_MARKERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("vault_marker", re.compile(r"(?:cortex-vault|local_vault)", re.IGNORECASE)),
    ("email_marker", re.compile(r"\b(?:gmail\.readonly|mail_body|private_email)\b", re.IGNORECASE)),
)


@dataclass(frozen=True)
class ClassificationResult:
    """Immutable result of payload data-scope classification."""

    scope: str
    declared_scope: str
    reasons: tuple[str, ...]
    dlp_upgraded: bool


def classify_data_scope(context_type: str | None) -> str:
    """Fail-closed classifier: only explicit public tags classify as public; everything else is private."""
    normalized = (context_type or "").strip().lower()
    if normalized in PUBLIC_DATA_SCOPES:
        return "public"
    return "private"


def _scan_text_reasons(text: str, out: list[str]) -> None:
    if not text:
        return
    for name, pattern, _ in _DLP_TEXT_RULES:
        if pattern.search(text) and name not in out:
            out.append(name)
    for name, pattern in _PRIVATE_META_STRING_MARKERS:
        if pattern.search(text) and name not in out:
            out.append(name)


def _scan_metadata_reasons(meta: Any, out: list[str], depth: int = 0) -> None:
    if depth > 6 or meta is None:
        return
    if isinstance(meta, dict):
        for k, v in meta.items():
            key_norm = str(k).strip().lower()
            if key_norm in PRIVATE_METADATA_KEYS:
                tag = f"sensitive_key:{key_norm}"
                if tag not in out:
                    out.append(tag)
            _scan_metadata_reasons(v, out, depth + 1)
    elif isinstance(meta, (list, tuple, set)):
        for item in meta:
            _scan_metadata_reasons(item, out, depth + 1)
    elif isinstance(meta, str):
        _scan_text_reasons(meta, out)


def classify_payload(
    payload_text: str = "",
    declared_scope: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> ClassificationResult:
    """
    Classify a payload fail-closed into `private` or `public`.
    Even when declared_scope claims `public`, DLP inspection upgrades to `private`
    if sensitive text patterns or private metadata keys appear.
    """
    raw_declared = (declared_scope or "").strip().lower() or "unspecified"
    base_scope = classify_data_scope(declared_scope)
    reasons: list[str] = []

    if base_scope != "public":
        reasons.append(f"declared_scope:{raw_declared}")

    _scan_text_reasons(payload_text or "", reasons)
    _scan_metadata_reasons(metadata, reasons)

    final_scope = "private" if (base_scope != "public" or bool(reasons)) else "public"
    dlp_upgraded = base_scope == "public" and final_scope == "private"
    return ClassificationResult(
        scope=final_scope,
        declared_scope=raw_declared,
        reasons=tuple(reasons or ("explicit_public_scope",)),
        dlp_upgraded=dlp_upgraded,
    )


def redact_for_audit(value: Any, max_str_len: int = 300) -> Any:
    """Recursively strip secrets, PII patterns, and sensitive dictionary fields before logging."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if key_str.strip().lower() in PRIVATE_METADATA_KEYS:
                cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = redact_for_audit(v, max_str_len=max_str_len)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [redact_for_audit(item, max_str_len=max_str_len) for item in value]
    if isinstance(value, str):
        out = value
        for _, pattern, repl in _DLP_TEXT_RULES:
            out = pattern.sub(repl, out)
        if len(out) > max_str_len:
            out = out[:max_str_len] + "...[TRUNCATED]"
        return out
    return value
