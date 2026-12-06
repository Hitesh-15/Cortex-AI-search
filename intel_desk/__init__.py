"""Intelligence Desk — Zero-DB MCP-Orchestrated 4-Agent Research Desk (Phase E)."""

from __future__ import annotations

from intel_desk.agents import AnalystAgent, RedTeamAgent, ScoutAgent, SelfReviewAgent
from intel_desk.comp_intel import ALLOWED_PUBLIC_SOURCE_TYPES, normalize_public_signals, sanitize_untrusted_text
from intel_desk.mcp_servers import (
    MCPBusClient,
    build_local_mcp_bus,
    create_aegis_mcp_server,
    create_comp_intel_mcp_server,
    create_proofledger_mcp_server,
)
from intel_desk.orchestrator import IntelligenceDesk

__all__ = [
    "ALLOWED_PUBLIC_SOURCE_TYPES",
    "AnalystAgent",
    "IntelligenceDesk",
    "MCPBusClient",
    "RedTeamAgent",
    "ScoutAgent",
    "SelfReviewAgent",
    "build_local_mcp_bus",
    "create_aegis_mcp_server",
    "create_comp_intel_mcp_server",
    "create_proofledger_mcp_server",
    "normalize_public_signals",
    "sanitize_untrusted_text",
]
