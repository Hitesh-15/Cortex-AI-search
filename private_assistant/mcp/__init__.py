"""Cortex Core MCP read-only server package (Phase B)."""

from __future__ import annotations

from private_assistant.mcp.cortex_mcp import (
    LOCAL_MCP_TRANSPORTS,
    MCP_TOOL_NAMES,
    CortexCoreMCP,
    build_tool_envelope,
    create_mcp_server,
    is_local_mcp_caller,
)

__all__ = [
    "CortexCoreMCP",
    "LOCAL_MCP_TRANSPORTS",
    "MCP_TOOL_NAMES",
    "build_tool_envelope",
    "create_mcp_server",
    "is_local_mcp_caller",
]
