"""Zero-DB Intelligence Desk agents communicating exclusively via MCP tools."""

from __future__ import annotations

import json
import re
from datetime import date
from typing import Any, Callable, Protocol


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class MCPCaller(Protocol):
    def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        ...


def _parse_iso_day(raw: Any) -> date | None:
    clean = str(raw or "").strip()[:10]
    if not clean or not _ISO_DATE_RE.fullmatch(clean):
        return None
    try:
        return date.fromisoformat(clean)
    except ValueError:
        return None


def _estimate_tokens(text: str, out_tokens: int = 450) -> tuple[int, int]:
    in_tok = max(120, len(text or "") // 4)
    return in_tok, max(100, int(out_tokens))


class ScoutAgent:
    """Pulls verified public competitive-intel or Markets triggers exclusively through Aegis + MCP."""

    agent_id = "scout-agent"

    def __init__(self, mcp: MCPCaller):
        self.mcp = mcp

    def collect_comp_intel(self, company: str, as_of_date: str) -> dict[str, Any]:
        auth = self.mcp.call_tool(
            "aegis-gateway",
            "authorize_call",
            {
                "agent_id": self.agent_id,
                "tool_name": "get_competitor_public_signals",
                "payload_text": f"Public B2B sources for {company} as of {as_of_date}",
                "declared_scope": "public",
                "requested_tier": "local",
            },
        )
        if not auth.get("allowed"):
            return {"ok": False, "code": auth.get("reason_code", "AEGIS_DENIED"), "aegis": auth, "packet": None}

        res = self.mcp.call_tool(
            "comp-intel",
            "get_competitor_public_signals",
            {"company": company, "as_of_date": as_of_date},
        )
        if not res.get("ok"):
            return {
                "ok": False,
                "code": res.get("code", "SCOUT_FAILED"),
                "error": res.get("missing_reason") or "Failed to collect public B2B signals.",
                "aegis": auth,
                "packet": None,
            }

        signals = res.get("signals") or []
        return {
            "ok": True,
            "code": "OK",
            "aegis": auth,
            "packet": {
                "domain": "competitive_intel",
                "subject_id": res["company"],
                "as_of_date": res["as_of_date"],
                "rule_name": res.get("rule_name") or "competitive_signal_watch",
                "source_types_present": res.get("source_types_present") or [],
                "evidence": signals,
                "rejected_count": int(res.get("rejected_count") or 0),
                "fundamentals_filed_at": None,
            },
        }

    def collect_markets_signal(self, ticker: str, as_of_date: str) -> dict[str, Any]:
        auth = self.mcp.call_tool(
            "aegis-gateway",
            "authorize_call",
            {
                "agent_id": self.agent_id,
                "tool_name": "get_verified_snapshot",
                "payload_text": f"Verified market snapshot for {ticker} as of {as_of_date}",
                "declared_scope": "public_market",
                "requested_tier": "local",
            },
        )
        if not auth.get("allowed"):
            return {"ok": False, "code": auth.get("reason_code", "AEGIS_DENIED"), "aegis": auth, "packet": None}

        snap_env = self.mcp.call_tool("cortex-core", "get_verified_snapshot", {"ticker": ticker})
        if not snap_env.get("ok") or not isinstance(snap_env.get("data"), dict):
            return {
                "ok": False,
                "code": snap_env.get("code", "SCOUT_FAILED"),
                "error": snap_env.get("missing_reason") or f"Snapshot unavailable for {ticker}.",
                "aegis": auth,
                "packet": None,
            }

        data = snap_env["data"]
        price = data.get("price") or {}
        ind = data.get("indicators") or {}
        fund = data.get("fundamentals") or {}
        px_ts = str(price.get("price_timestamp") or as_of_date)[:10]
        filed_at = str(fund.get("latest_filed_at") or "")[:10] or None

        dd = ind.get("drawdown_52w_pct")
        rsi = ind.get("rsi14")
        fcf = fund.get("fcf_ttm")
        roe = fund.get("roe_pct")
        r1d = ind.get("return_1d_pct")
        vol_ratio = ind.get("volume_ratio")

        rule_name = "market_snapshot_monitor"
        if (
            not price.get("is_stale")
            and fcf is not None
            and roe is not None
            and float(fcf) > 0.0
            and float(roe) >= 12.0
            and ((dd is not None and float(dd) >= 12.0) or (rsi is not None and float(rsi) <= 32.0))
        ):
            rule_name = "value_drawdown_watch"
        elif r1d is not None and vol_ratio is not None and abs(float(r1d)) >= 4.0 and float(vol_ratio) >= 1.8:
            rule_name = "trend_or_volume_anomaly"

        evidence: list[dict[str, Any]] = [
            {
                "source_type": "market_price",
                "title": f"{data.get('ticker', ticker)} EoD snapshot ({price.get('price_source', 'MCP')})",
                "summary": f"close={price.get('latest_close')}, drawdown_52w={dd}%, rsi14={rsi}, return_1d={r1d}%",
                "observed_at": px_ts,
                "filed_at": px_ts,
                "source_url": str(price.get("source_url") or ""),
            }
        ]
        if fund:
            evidence.append({
                "source_type": "sec_edgar_xbrl",
                "title": f"{data.get('ticker', ticker)} SEC EDGAR XBRL fundamentals",
                "summary": f"fcf_ttm={fcf}, roe_pct={roe}, op_margin_pct={fund.get('operating_margin_pct')}",
                "observed_at": filed_at or px_ts,
                "filed_at": filed_at or px_ts,
                "source_url": str(fund.get("source_url") or ""),
            })

        return {
            "ok": True,
            "code": "OK",
            "aegis": auth,
            "packet": {
                "domain": "markets",
                "subject_id": str(data.get("ticker") or ticker).upper(),
                "as_of_date": as_of_date,
                "rule_name": rule_name,
                "evidence": evidence,
                "snapshot": data,
                "fundamentals_filed_at": filed_at,
            },
        }


class AnalystAgent:
    """Synthesizes structured Decision Memos locally by default; cloud escalation is manual & Aegis-gated."""

    agent_id = "analyst-agent"

    def __init__(self, mcp: MCPCaller, llm_runner: Callable[..., dict[str, Any]] | None = None):
        self.mcp = mcp
        self.llm_runner = llm_runner

    def draft_memo(
        self,
        scout_packet: dict[str, Any],
        *,
        manual_cloud_escalation: bool = False,
        requested_cloud_tier: str | None = None,
        declared_scope: str = "public",
    ) -> dict[str, Any]:
        target_tier = "local"
        if manual_cloud_escalation:
            target_tier = (requested_cloud_tier or "cheap_cloud").strip().lower()
            if target_tier in ("", "auto", "local"):
                target_tier = "cheap_cloud"

        payload_summary = json.dumps(scout_packet, default=str, separators=(",", ":"))
        p_tok, c_tok = _estimate_tokens(payload_summary)
        auth = self.mcp.call_tool(
            "aegis-gateway",
            "authorize_call",
            {
                "agent_id": self.agent_id,
                "tool_name": "draft_decision_memo",
                "payload_text": payload_summary[:1500],
                "declared_scope": declared_scope,
                "requested_tier": target_tier,
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
            },
        )
        if not auth.get("allowed"):
            return {
                "ok": False,
                "code": auth.get("reason_code", "AEGIS_DENIED"),
                "error": auth.get("reason") or "Analyst call blocked by Aegis policy.",
                "aegis": auth,
                "draft": None,
            }

        routed_tier = str(auth.get("routed_tier") or "local")
        routed_model = str(auth.get("routed_model") or "gemma4:26b")
        ai_cost_usd = float(auth.get("actual_cost_usd") or 0.0)
        variant = "cloud_model" if routed_tier != "local" else "local_model"

        evidence = list(scout_packet.get("evidence") or [])
        subject_id = str(scout_packet.get("subject_id") or "")
        domain = str(scout_packet.get("domain") or "competitive_intel")
        rule_name = str(scout_packet.get("rule_name") or "unspecified")
        as_of_date = str(scout_packet.get("as_of_date") or "")

        if self.llm_runner is not None:
            generated = self.llm_runner(
                scout_packet=scout_packet,
                model=routed_model,
                tier=routed_tier,
                manual_cloud=manual_cloud_escalation,
            )
            memo_body = dict(generated or {})
        else:
            src_summary = ", ".join(str(e.get("title") or e.get("source_type")) for e in evidence[:3])
            memo_body = {
                "verdict": "confirm" if evidence else "insufficient_data",
                "thesis": (
                    f"{subject_id} triggered `{rule_name}` across {len(evidence)} verified public source(s): {src_summary}."
                ),
                "counterevidence": [
                    "Public announcements or job clusters may lag actual commercial adoption or reflect seasonal pipeline timing.",
                ],
                "invalidation_triggers": [
                    f"Reversal or contradiction of {subject_id} `{rule_name}` signal in the subsequent quarterly filing or pricing update.",
                ],
            }

        draft = {
            "domain": domain,
            "agent_id": self.agent_id,
            "variant": variant,
            "model_name": routed_model,
            "routed_tier": routed_tier,
            "ai_cost_usd": ai_cost_usd,
            "subject_id": subject_id,
            "rule_name": rule_name,
            "as_of_date": as_of_date,
            "verdict": str(memo_body.get("verdict") or "wait"),
            "thesis": str(memo_body.get("thesis") or ""),
            "evidence": memo_body.get("evidence") if isinstance(memo_body.get("evidence"), list) else evidence,
            "counterevidence": list(memo_body.get("counterevidence") or []),
            "invalidation_triggers": list(memo_body.get("invalidation_triggers") or []),
            "aegis_audit_id": auth.get("audit_id"),
        }
        return {"ok": True, "code": "OK", "aegis": auth, "draft": draft}


class RedTeamAgent:
    """Enforces counterevidence, anti-look-ahead bias, and invalidation triggers before ProofLedger freeze."""

    agent_id = "red-team-agent"

    def __init__(self, mcp: MCPCaller):
        self.mcp = mcp

    def audit_and_freeze(self, draft: dict[str, Any], *, allow_freeze: bool = True) -> dict[str, Any]:
        auth_audit = self.mcp.call_tool(
            "aegis-gateway",
            "authorize_call",
            {
                "agent_id": self.agent_id,
                "tool_name": "audit_decision_memo",
                "payload_text": f"Red-Team audit for {draft.get('subject_id')} as of {draft.get('as_of_date')}",
                "declared_scope": "public",
                "requested_tier": "local",
            },
        )
        if not auth_audit.get("allowed"):
            return {
                "ok": False,
                "approved": False,
                "frozen": False,
                "code": auth_audit.get("reason_code", "AEGIS_DENIED"),
                "rejection_reasons": [auth_audit.get("reason") or "Red-Team blocked by Aegis."],
            }

        reasons: list[str] = []
        as_of_raw = draft.get("as_of_date")
        as_of_d = _parse_iso_day(as_of_raw)
        if as_of_d is None:
            reasons.append("LOOKAHEAD_BIAS_DETECTED: Missing or invalid as_of_date (YYYY-MM-DD required).")

        evidence = draft.get("evidence") or []
        if not isinstance(evidence, list) or not evidence:
            reasons.append("MISSING_EVIDENCE: At least one verified evidence item is required.")
        elif as_of_d is not None:
            for idx, ev in enumerate(evidence):
                if not isinstance(ev, dict):
                    reasons.append(f"LOOKAHEAD_BIAS_DETECTED: Evidence item {idx} lacks structured metadata/date.")
                    continue
                ev_date_raw = ev.get("filed_at") or ev.get("published_at") or ev.get("observed_at") or ev.get("as_of")
                ev_d = _parse_iso_day(ev_date_raw)
                if ev_d is None:
                    reasons.append(f"LOOKAHEAD_BIAS_DETECTED: Evidence item {idx} has no valid publication/filing date.")
                elif ev_d > as_of_d:
                    reasons.append(
                        f"LOOKAHEAD_BIAS_DETECTED: Evidence date {ev_d.isoformat()} exceeds as_of_date {as_of_d.isoformat()}."
                    )

        counterevidence = [str(c).strip() for c in (draft.get("counterevidence") or []) if len(str(c).strip()) >= 12]
        if not counterevidence:
            reasons.append("MISSING_COUNTEREVIDENCE: Draft must include substantive counterevidence.")

        invalidation = [str(x).strip() for x in (draft.get("invalidation_triggers") or []) if len(str(x).strip()) >= 10]
        if not invalidation:
            reasons.append("MISSING_INVALIDATION_TRIGGERS: Draft must include falsifiable invalidation triggers.")

        if reasons:
            return {
                "ok": True,
                "approved": False,
                "frozen": False,
                "code": "RED_TEAM_REJECTED",
                "rejection_reasons": reasons,
                "prediction": None,
            }

        if not allow_freeze:
            return {
                "ok": True,
                "approved": True,
                "frozen": False,
                "code": "APPROVED_NO_FREEZE",
                "rejection_reasons": [],
                "prediction": None,
            }

        auth_freeze = self.mcp.call_tool(
            "aegis-gateway",
            "authorize_call",
            {
                "agent_id": self.agent_id,
                "tool_name": "freeze_prediction",
                "payload_text": f"Freeze Red-Team vetted call for {draft.get('subject_id')}",
                "declared_scope": "public",
                "requested_tier": "local",
            },
        )
        if not auth_freeze.get("allowed"):
            return {
                "ok": False,
                "approved": True,
                "frozen": False,
                "code": auth_freeze.get("reason_code", "AEGIS_DENIED"),
                "rejection_reasons": [auth_freeze.get("reason") or "ProofLedger freeze blocked by Aegis."],
                "prediction": None,
            }

        thesis_payload = {
            "thesis": draft.get("thesis"),
            "evidence": evidence,
            "counterevidence": counterevidence,
            "invalidation_triggers": invalidation,
            "as_of_date": as_of_d.isoformat() if as_of_d else "",
            "aegis_audit_id": draft.get("aegis_audit_id"),
            "red_team_approved": True,
        }
        freeze_res = self.mcp.call_tool(
            "proofledger",
            "freeze_prediction",
            {
                "domain": str(draft.get("domain") or "competitive_intel"),
                "agent_id": str(draft.get("agent_id") or "analyst-agent"),
                "variant": str(draft.get("variant") or "local_model"),
                "model_name": str(draft.get("model_name") or "gemma4:26b"),
                "rule_name": str(draft.get("rule_name") or "unspecified"),
                "subject_id": str(draft.get("subject_id") or ""),
                "verdict": str(draft.get("verdict") or "confirm"),
                "thesis_json": json.dumps(thesis_payload, default=str, separators=(",", ":")),
                "ai_cost_usd": float(draft.get("ai_cost_usd") or 0.0),
                "created_at": f"{as_of_d.isoformat()}T16:00:00Z" if as_of_d else "",
            },
        )
        if not freeze_res.get("ok"):
            return {
                "ok": False,
                "approved": True,
                "frozen": False,
                "code": freeze_res.get("code", "FREEZE_FAILED"),
                "rejection_reasons": [freeze_res.get("error") or "ProofLedger rejected prediction freeze."],
                "prediction": None,
            }

        return {
            "ok": True,
            "approved": True,
            "frozen": True,
            "code": "FROZEN",
            "rejection_reasons": [],
            "prediction": freeze_res.get("prediction"),
        }


class SelfReviewAgent:
    """Evaluates weekly outcomes and FinOps savings exclusively through ProofLedger + Aegis MCP tools."""

    agent_id = "self-review-agent"

    def __init__(self, mcp: MCPCaller):
        self.mcp = mcp

    def run_review(
        self,
        domain: str,
        proposals_dir: str,
        *,
        window_days: int = 30,
        noise_threshold_pct: float = 50.0,
        min_feedback_samples: int = 5,
    ) -> dict[str, Any]:
        auth_rev = self.mcp.call_tool(
            "aegis-gateway",
            "authorize_call",
            {
                "agent_id": self.agent_id,
                "tool_name": "run_weekly_self_review",
                "payload_text": f"Weekly ProofLedger self-review for {domain}",
                "declared_scope": "public",
                "requested_tier": "local",
            },
        )
        if not auth_rev.get("allowed"):
            return {"ok": False, "code": auth_rev.get("reason_code", "AEGIS_DENIED"), "error": auth_rev.get("reason")}

        review_res = self.mcp.call_tool(
            "proofledger",
            "run_weekly_self_review",
            {
                "domain": domain,
                "proposals_dir": proposals_dir,
                "noise_threshold_pct": noise_threshold_pct,
                "min_feedback_samples": min_feedback_samples,
            },
        )
        if not review_res.get("ok"):
            return review_res

        auth_sav = self.mcp.call_tool(
            "aegis-gateway",
            "authorize_call",
            {
                "agent_id": self.agent_id,
                "tool_name": "get_savings_report",
                "payload_text": f"Aegis FinOps savings summary ({window_days}d)",
                "declared_scope": "public",
                "requested_tier": "local",
            },
        )
        savings: dict[str, Any] | None = None
        if auth_sav.get("allowed"):
            savings = self.mcp.call_tool("aegis-gateway", "get_savings_report", {"window_days": window_days})

        return {
            **review_res,
            "savings_report": savings,
        }
