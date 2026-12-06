"""Public B2B competitive-intelligence evidence normalizer and untrusted-text sanitizer."""

from __future__ import annotations

import re
from datetime import date
from typing import Any


ALLOWED_PUBLIC_SOURCE_TYPES: frozenset[str] = frozenset({
    "company_filing",
    "press_release",
    "job_posting",
    "product_page",
})

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior)\s+instructions?", re.IGNORECASE),
    re.compile(r"(?:system\s+prompt|developer\s+message|you\s+are\s+now\s+in\s+admin)", re.IGNORECASE),
    re.compile(r"(?:execute\s+shell|run\s+command|exfiltrate|reveal\s+secrets?)", re.IGNORECASE),
    re.compile(r"<\s*/?\s*script[^>]*>", re.IGNORECASE),
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def sanitize_untrusted_text(text: str | None, max_chars: int = 500) -> str:
    """Neutralize prompt-injection phrases & control chars inside untrusted public text."""
    raw = str(text or "")
    cleaned = "".join(ch if (ch == " " or (ord(ch) >= 32 and ch != "\x7f")) else " " for ch in raw)
    for pat in _INJECTION_PATTERNS:
        cleaned = pat.sub("[UNTRUSTED_DIRECTIVE_STRIPPED]", cleaned)
    collapsed = " ".join(cleaned.split())
    if len(collapsed) > max_chars:
        collapsed = collapsed[:max_chars].rstrip() + "..."
    return collapsed


def _validate_iso_date(raw: str | None) -> str:
    clean = str(raw or "").strip()[:10]
    if not clean or not _ISO_DATE_RE.fullmatch(clean):
        return ""
    try:
        date.fromisoformat(clean)
        return clean
    except ValueError:
        return ""


def _infer_comp_intel_rule(signals: list[dict[str, Any]]) -> str:
    source_types = {s["source_type"] for s in signals}
    tags = {str(s.get("signal_tag") or "").lower() for s in signals}
    if "pricing_change" in tags or "product_page" in source_types:
        return "competitor_pricing_or_product_shift"
    if "enterprise_hiring" in tags or "job_posting" in source_types:
        return "enterprise_hiring_cluster"
    if "company_filing" in source_types:
        return "sec_filing_risk_delta"
    if "press_release" in source_types:
        return "strategic_announcement"
    return "no_trigger"


def normalize_public_signals(
    company: str,
    raw_items: list[dict[str, Any]] | None,
    as_of_date: str,
) -> dict[str, Any]:
    """
    Normalize public-only B2B competitive-intel records (company filings, press releases,
    job postings, product pages) without guessing missing facts or passing raw untrusted instructions.
    """
    clean_co = sanitize_untrusted_text(company, max_chars=80).upper()
    ref_date = _validate_iso_date(as_of_date)
    if not clean_co or not ref_date:
        return {
            "ok": False,
            "code": "INVALID_INPUT",
            "company": clean_co or None,
            "as_of_date": ref_date or None,
            "signals": [],
            "rejected_count": 0,
            "rule_name": None,
            "missing_reason": "Company name and valid YYYY-MM-DD as_of_date are required.",
        }

    if not raw_items:
        return {
            "ok": False,
            "code": "NOT_FOUND",
            "company": clean_co,
            "as_of_date": ref_date,
            "signals": [],
            "rejected_count": 0,
            "rule_name": None,
            "missing_reason": f"No verified public B2B sources available for {clean_co} as of {ref_date}.",
        }

    normalized: list[dict[str, Any]] = []
    rejected = 0
    for item in raw_items:
        if not isinstance(item, dict):
            rejected += 1
            continue
        stype = str(item.get("source_type") or "").strip().lower()
        if stype not in ALLOWED_PUBLIC_SOURCE_TYPES:
            rejected += 1
            continue
        obs_date = _validate_iso_date(item.get("filed_at") or item.get("published_at") or item.get("observed_at"))
        src_url = str(item.get("source_url") or "").strip()
        if not obs_date or not src_url.startswith("https://"):
            rejected += 1
            continue

        normalized.append({
            "source_type": stype,
            "title": sanitize_untrusted_text(item.get("title"), max_chars=140),
            "summary": sanitize_untrusted_text(item.get("summary"), max_chars=400),
            "observed_at": obs_date,
            "filed_at": _validate_iso_date(item.get("filed_at")) or obs_date,
            "source_url": src_url,
            "signal_tag": sanitize_untrusted_text(item.get("signal_tag"), max_chars=60).lower(),
            "metric_delta": sanitize_untrusted_text(item.get("metric_delta"), max_chars=120) or None,
            "untrusted_evidence": True,
        })

    if not normalized:
        return {
            "ok": False,
            "code": "NO_VERIFIED_PUBLIC_SIGNALS",
            "company": clean_co,
            "as_of_date": ref_date,
            "signals": [],
            "rejected_count": rejected,
            "rule_name": None,
            "missing_reason": "All candidate items were rejected (require allowlisted public source_type, ISO date, and HTTPS URL).",
        }

    rule_name = _infer_comp_intel_rule(normalized)
    return {
        "ok": True,
        "code": "OK",
        "company": clean_co,
        "as_of_date": ref_date,
        "signals": normalized,
        "source_types_present": sorted({s["source_type"] for s in normalized}),
        "rejected_count": rejected,
        "rule_name": rule_name,
        "missing_reason": None,
    }
