"""Aegis enforcement gateway: classify payload, check declarative agent policy, route/block, audit."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from typing import Any, Mapping
from urllib.parse import urlparse

from aegis.audit import append_audit_event, get_agent_monthly_spend_usd, init_audit_db, utc_now_iso
from aegis.classifier import ClassificationResult, classify_payload
from aegis.costs import (
    DEFAULT_TIER_PRICING,
    ModelTierPricing,
    default_model_for_tier,
    estimate_tier_cost_usd,
    is_cloud_tier,
    normalize_tier,
    tier_rank,
)
from aegis.outbound import OutboundBlockedError, OutboundPolicyGuard, SlidingWindowRateLimiter
from aegis.policy import AgentPolicy, PolicyRegistry


class AegisGateway:
    """Fail-closed runtime policy, data-scope firewall, rate limiter, and spend circuit breaker."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        registry: PolicyRegistry,
        *,
        enabled: bool | None = None,
        cloud_enabled: bool = False,
        outbound_guard: OutboundPolicyGuard | None = None,
        rate_limiter: SlidingWindowRateLimiter | None = None,
        pricing: Mapping[str, ModelTierPricing] | None = None,
        baseline_tier: str = "frontier_cloud",
    ):
        self.conn = conn
        self.registry = registry
        if enabled is None:
            env_flag = os.environ.get("AEGIS_ENABLED", "false").strip().lower()
            self.enabled = env_flag in ("1", "true", "yes", "on")
        else:
            self.enabled = bool(enabled)
        self.cloud_enabled = bool(cloud_enabled)
        self.outbound_guard = outbound_guard or OutboundPolicyGuard()
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
        self.pricing = pricing or DEFAULT_TIER_PRICING
        self.baseline_tier = normalize_tier(baseline_tier)
        init_audit_db(self.conn)

    def _deny(
        self,
        *,
        agent_id: str,
        owner: str,
        tool_name: str,
        classified: ClassificationResult,
        reason_code: str,
        reason: str,
        target_host: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        metadata: dict[str, Any] | None = None,
        ts_iso: str,
    ) -> dict[str, Any]:
        audit = append_audit_event(
            self.conn,
            agent_id=agent_id,
            owner=owner,
            tool_name=tool_name,
            data_scope=classified.scope,
            dlp_upgraded=classified.dlp_upgraded,
            routed_tier="blocked",
            routed_model="blocked",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            actual_cost_usd=0.0,
            naive_cloud_cost_usd=0.0,
            decision="DENY",
            reason_code=reason_code,
            reason=reason,
            target_host=target_host,
            metadata={
                "classification_reasons": list(classified.reasons),
                **(metadata or {}),
            },
            timestamp_utc=ts_iso,
        )
        return {
            "allowed": False,
            "decision": "DENY",
            "audit_id": audit["audit_id"],
            "agent_id": audit["agent_id"],
            "owner": audit["owner"],
            "tool_name": audit["tool_name"],
            "data_scope": classified.scope,
            "dlp_upgraded": classified.dlp_upgraded,
            "routed_tier": "blocked",
            "routed_model": "blocked",
            "actual_cost_usd": 0.0,
            "naive_cloud_cost_usd": 0.0,
            "reason_code": reason_code,
            "reason": audit["reason"],
            "timestamp_utc": ts_iso,
        }

    def _select_target_tier(
        self,
        policy: AgentPolicy,
        classified: ClassificationResult,
        requested_tier: str | None,
    ) -> tuple[str | None, str | None, str | None]:
        """Return (routed_tier, error_code, error_reason) under private-local & cheapest-allowed rules."""
        req_clean = (requested_tier or "").strip().lower()
        if req_clean in ("", "auto"):
            if classified.scope != "public":
                return "local", None, None
            cheapest = policy.cheapest_allowed_tier()
            if is_cloud_tier(cheapest) and not self.cloud_enabled:
                return (
                    None,
                    "CLOUD_ESCALATION_DISABLED",
                    f"Cheapest policy tier `{cheapest}` requires cloud_enabled=True.",
                )
            return cheapest, None, None

        try:
            norm_req = normalize_tier(req_clean)
        except ValueError as exc:
            return None, "INVALID_MODEL_TIER", str(exc)

        if classified.scope != "public" and is_cloud_tier(norm_req):
            return (
                None,
                "PRIVATE_DATA_CLOUD_BLOCKED",
                f"Blocked routing `{classified.scope}` payload to cloud tier `{norm_req}`; private data must stay local.",
            )

        if tier_rank(norm_req) > tier_rank(policy.model_tier) or norm_req not in policy.allowed_model_tiers:
            return (
                None,
                "MODEL_TIER_EXCEEDED",
                f"Requested tier `{norm_req}` exceeds agent `{policy.id}` ceiling `{policy.model_tier}`.",
            )

        if is_cloud_tier(norm_req) and not self.cloud_enabled:
            return (
                None,
                "CLOUD_ESCALATION_DISABLED",
                f"Cloud escalation to `{norm_req}` is blocked because cloud_enabled=False.",
            )

        return norm_req, None, None

    def authorize_call(
        self,
        *,
        agent_id: str,
        tool_name: str,
        payload_text: str = "",
        declared_scope: str | None = None,
        metadata: dict[str, Any] | None = None,
        requested_tier: str | None = None,
        target_url: str = "",
        method: str = "GET",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        retry_attempt: int = 0,
        now_monotonic: float | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        """Classify payload, enforce enrollment/scope/outbound/rate/budget policy, and log ALLOW/DENY."""
        ts_iso = utc_now_iso(now_utc)
        classified = classify_payload(payload_text=payload_text, declared_scope=declared_scope, metadata=metadata)
        target_host = (urlparse((target_url or "").strip()).hostname or "").lower()

        if not self.enabled:
            return self._deny(
                agent_id=agent_id,
                owner="system",
                tool_name=tool_name,
                classified=classified,
                reason_code="AEGIS_DISABLED",
                reason="Aegis gateway is disabled (AEGIS_ENABLED=false).",
                target_host=target_host,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                metadata=metadata,
                ts_iso=ts_iso,
            )

        policy = self.registry.get(agent_id)
        if policy is None:
            return self._deny(
                agent_id=agent_id,
                owner="unenrolled",
                tool_name=tool_name,
                classified=classified,
                reason_code="AGENT_NOT_ENROLLED",
                reason=f"Agent `{agent_id}` is not enrolled in Aegis policy registry.",
                target_host=target_host,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                metadata=metadata,
                ts_iso=ts_iso,
            )

        if policy.kill_switch:
            return self._deny(
                agent_id=policy.id,
                owner=policy.owner,
                tool_name=tool_name,
                classified=classified,
                reason_code="AGENT_KILL_SWITCH_ACTIVE",
                reason=f"Agent `{policy.id}` kill_switch is active; all calls are halted.",
                target_host=target_host,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                metadata=metadata,
                ts_iso=ts_iso,
            )

        if not policy.is_tool_allowed(tool_name):
            return self._deny(
                agent_id=policy.id,
                owner=policy.owner,
                tool_name=tool_name,
                classified=classified,
                reason_code="TOOL_NOT_ALLOWED",
                reason=f"Tool `{tool_name}` is not allowlisted for agent `{policy.id}`.",
                target_host=target_host,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                metadata=metadata,
                ts_iso=ts_iso,
            )

        if int(retry_attempt) > policy.max_retries or int(retry_attempt) < 0:
            return self._deny(
                agent_id=policy.id,
                owner=policy.owner,
                tool_name=tool_name,
                classified=classified,
                reason_code="RETRY_CAP_EXCEEDED",
                reason=f"Retry attempt {retry_attempt} violates retry cap (0..{policy.max_retries}) for `{policy.id}`.",
                target_host=target_host,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                metadata=metadata,
                ts_iso=ts_iso,
            )

        if not policy.is_scope_allowed(classified.scope):
            req_check = (requested_tier or "").strip().lower()
            if classified.scope != "public" and req_check and req_check != "auto":
                try:
                    if is_cloud_tier(req_check):
                        return self._deny(
                            agent_id=policy.id,
                            owner=policy.owner,
                            tool_name=tool_name,
                            classified=classified,
                            reason_code="PRIVATE_DATA_CLOUD_BLOCKED",
                            reason=f"Blocked private payload targeting cloud tier `{req_check}` on `{policy.id}`.",
                            target_host=target_host,
                            prompt_tokens=prompt_tokens,
                            completion_tokens=completion_tokens,
                            metadata=metadata,
                            ts_iso=ts_iso,
                        )
                except ValueError:
                    pass
            code = "PRIVATE_DATA_SCOPE_VIOLATION" if classified.scope == "private" else "PUBLIC_DATA_SCOPE_VIOLATION"
            return self._deny(
                agent_id=policy.id,
                owner=policy.owner,
                tool_name=tool_name,
                classified=classified,
                reason_code=code,
                reason=f"Agent `{policy.id}` scope `{policy.allowed_data_scope}` forbids `{classified.scope}` payload.",
                target_host=target_host,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                metadata=metadata,
                ts_iso=ts_iso,
            )

        if (target_url or "").strip():
            try:
                self.outbound_guard.validate_url(
                    target_url,
                    data_scope=classified.scope,
                    method=method,
                    allowed_hosts=policy.allowed_hosts or None,
                )
            except OutboundBlockedError as exc:
                return self._deny(
                    agent_id=policy.id,
                    owner=policy.owner,
                    tool_name=tool_name,
                    classified=classified,
                    reason_code=exc.code,
                    reason=exc.reason,
                    target_host=target_host,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    metadata=metadata,
                    ts_iso=ts_iso,
                )

        routed_tier, tier_err_code, tier_err_reason = self._select_target_tier(policy, classified, requested_tier)
        if routed_tier is None:
            return self._deny(
                agent_id=policy.id,
                owner=policy.owner,
                tool_name=tool_name,
                classified=classified,
                reason_code=tier_err_code or "MODEL_ROUTING_BLOCKED",
                reason=tier_err_reason or "Model routing rejected by policy.",
                target_host=target_host,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                metadata=metadata,
                ts_iso=ts_iso,
            )

        rate_ok, rate_info = self.rate_limiter.check(
            policy.id,
            policy.rate_limit_max_requests,
            policy.rate_limit_window_seconds,
            now=now_monotonic,
        )
        if not rate_ok:
            return self._deny(
                agent_id=policy.id,
                owner=policy.owner,
                tool_name=tool_name,
                classified=classified,
                reason_code="RATE_LIMIT_EXCEEDED",
                reason=str(rate_info.get("reason") or "Rate limit exceeded."),
                target_host=target_host,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                metadata=metadata,
                ts_iso=ts_iso,
            )

        actual_cost = estimate_tier_cost_usd(routed_tier, prompt_tokens, completion_tokens, self.pricing)
        if is_cloud_tier(routed_tier):
            current_mtd = get_agent_monthly_spend_usd(self.conn, policy.id, now_utc=now_utc)
            if policy.monthly_budget_usd <= 0.0 or (current_mtd + actual_cost) > policy.monthly_budget_usd:
                return self._deny(
                    agent_id=policy.id,
                    owner=policy.owner,
                    tool_name=tool_name,
                    classified=classified,
                    reason_code="MONTHLY_BUDGET_EXCEEDED",
                    reason=(
                        f"Agent `{policy.id}` monthly budget ${policy.monthly_budget_usd:.4f} exceeded "
                        f"(spent=${current_mtd:.4f}, projected=${current_mtd + actual_cost:.4f})."
                    ),
                    target_host=target_host,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    metadata=metadata,
                    ts_iso=ts_iso,
                )

        routed_model = default_model_for_tier(routed_tier, self.pricing)
        naive_cost = estimate_tier_cost_usd(self.baseline_tier, prompt_tokens, completion_tokens, self.pricing)
        allow_reason = f"Authorized `{tool_name}` ({classified.scope}) on `{routed_tier}` (`{routed_model}`)."
        audit = append_audit_event(
            self.conn,
            agent_id=policy.id,
            owner=policy.owner,
            tool_name=tool_name,
            data_scope=classified.scope,
            dlp_upgraded=classified.dlp_upgraded,
            routed_tier=routed_tier,
            routed_model=routed_model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            actual_cost_usd=actual_cost,
            naive_cloud_cost_usd=naive_cost,
            decision="ALLOW",
            reason_code="AUTHORIZED",
            reason=allow_reason,
            target_host=target_host,
            metadata={
                "classification_reasons": list(classified.reasons),
                **(metadata or {}),
            },
            timestamp_utc=ts_iso,
        )
        return {
            "allowed": True,
            "decision": "ALLOW",
            "audit_id": audit["audit_id"],
            "agent_id": audit["agent_id"],
            "owner": audit["owner"],
            "tool_name": audit["tool_name"],
            "data_scope": classified.scope,
            "dlp_upgraded": classified.dlp_upgraded,
            "routed_tier": routed_tier,
            "routed_model": routed_model,
            "actual_cost_usd": audit["actual_cost_usd"],
            "naive_cloud_cost_usd": audit["naive_cloud_cost_usd"],
            "reason_code": "AUTHORIZED",
            "reason": audit["reason"],
            "timestamp_utc": ts_iso,
        }
