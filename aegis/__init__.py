"""Aegis — Standalone Agent Policy, DLP Scope Firewall, and FinOps Spend Gateway."""

from __future__ import annotations

from aegis.audit import (
    append_audit_event,
    get_agent_monthly_spend_usd,
    init_audit_db,
    query_audit_events,
)
from aegis.classifier import (
    ClassificationResult,
    PUBLIC_DATA_SCOPES,
    classify_data_scope,
    classify_payload,
    redact_for_audit,
)
from aegis.costs import (
    DEFAULT_TIER_PRICING,
    MODEL_TIER_ORDER,
    ModelTierPricing,
    estimate_tier_cost_usd,
)
from aegis.gateway import AegisGateway
from aegis.outbound import (
    DEFAULT_PUBLIC_HOSTS,
    LOCAL_HOSTS,
    OutboundBlockedError,
    OutboundPolicyGuard,
    SlidingWindowRateLimiter,
)
from aegis.policy import (
    AgentPolicy,
    PolicyRegistry,
    PolicyValidationError,
    load_policy_file,
    parse_simple_yaml,
)
from aegis.savings import generate_savings_report

__all__ = [
    "AegisGateway",
    "AgentPolicy",
    "ClassificationResult",
    "DEFAULT_PUBLIC_HOSTS",
    "DEFAULT_TIER_PRICING",
    "LOCAL_HOSTS",
    "MODEL_TIER_ORDER",
    "ModelTierPricing",
    "OutboundBlockedError",
    "OutboundPolicyGuard",
    "PUBLIC_DATA_SCOPES",
    "PolicyRegistry",
    "PolicyValidationError",
    "SlidingWindowRateLimiter",
    "append_audit_event",
    "classify_data_scope",
    "classify_payload",
    "estimate_tier_cost_usd",
    "generate_savings_report",
    "get_agent_monthly_spend_usd",
    "init_audit_db",
    "load_policy_file",
    "parse_simple_yaml",
    "query_audit_events",
    "redact_for_audit",
]
