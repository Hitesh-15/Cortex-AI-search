"""Official MCP==2.3.0 server adapters & bus client bridging Cortex, Comp-Intel, Aegis, and ProofLedger."""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
from typing import Any, Callable

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from aegis import AegisGateway, generate_savings_report
from intel_desk.comp_intel import normalize_public_signals
from private_assistant.mcp import CortexCoreMCP, create_mcp_server
from proofledger import ProofLedgerEngine


def _read_only_hints() -> ToolAnnotations:
    return ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def _append_only_hints() -> ToolAnnotations:
    return ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)


def _run_async(coro: Any) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def create_comp_intel_mcp_server(
    signal_provider: Callable[[str, str], list[dict[str, Any]]],
) -> MCPServer:
    """Expose public B2B competitive-intelligence evidence collection via official MCPServer."""
    server = MCPServer(
        name="comp-intel",
        instructions="Read-only public B2B competitive intelligence collector (filings, press releases, jobs, product pages).",
    )

    @server.tool(
        name="get_competitor_public_signals",
        description="Fetch normalized public-only B2B competitive intelligence signals for a target company.",
        annotations=_read_only_hints(),
        structured_output=True,
    )
    def get_competitor_public_signals(company: str, as_of_date: str) -> dict[str, Any]:
        raw = signal_provider(company, as_of_date)
        return normalize_public_signals(company=company, raw_items=raw, as_of_date=as_of_date)

    return server


def create_aegis_mcp_server(gateway: AegisGateway) -> MCPServer:
    """Expose Aegis policy authorization and FinOps savings reports over official MCPServer."""
    server = MCPServer(
        name="aegis-gateway",
        instructions="Agent policy gateway, DLP scope firewall, rate/budget enforcement, and FinOps savings MCP server.",
    )

    @server.tool(
        name="authorize_call",
        description="Authorize an agent tool/model request through Aegis DLP, scope, rate-limit, and monthly $ cap.",
        annotations=_append_only_hints(),
        structured_output=True,
    )
    def authorize_call(
        agent_id: str,
        tool_name: str,
        payload_text: str = "",
        declared_scope: str = "public",
        requested_tier: str = "local",
        target_url: str = "",
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        retry_attempt: int = 0,
    ) -> dict[str, Any]:
        return gateway.authorize_call(
            agent_id=agent_id,
            tool_name=tool_name,
            payload_text=payload_text,
            declared_scope=declared_scope,
            requested_tier=requested_tier,
            target_url=target_url,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            retry_attempt=retry_attempt,
        )

    @server.tool(
        name="get_savings_report",
        description="Return Aegis FinOps savings comparing naive all-cloud cost vs logged hybrid spend (simulated on synthetic fixture data in offline demos).",
        annotations=_read_only_hints(),
        structured_output=True,
    )
    def get_savings_report(window_days: int = 30) -> dict[str, Any]:
        return generate_savings_report(gateway.conn, window_days=window_days)

    return server


def create_proofledger_mcp_server(engine: ProofLedgerEngine) -> MCPServer:
    """Expose ProofLedger prediction freezes, outcomes, feedback, ROI, and weekly self-review via MCPServer."""
    server = MCPServer(
        name="proofledger",
        instructions="Immutable counterfactual ROI ledger and proposal-only weekly governance server.",
    )

    @server.tool(
        name="freeze_prediction",
        description="Append an immutable Red-Team-vetted prediction record into ProofLedger.",
        annotations=_append_only_hints(),
        structured_output=True,
    )
    def freeze_prediction(
        domain: str,
        agent_id: str,
        variant: str,
        model_name: str,
        rule_name: str,
        subject_id: str,
        verdict: str,
        thesis_json: str = "{}",
        ai_cost_usd: float = 0.0,
        created_at: str = "",
    ) -> dict[str, Any]:
        try:
            thesis = json.loads(thesis_json or "{}")
            if not isinstance(thesis, dict):
                thesis = {"summary": str(thesis)}
        except Exception:
            thesis = {"raw_thesis": str(thesis_json or "")[:400]}
        return engine.freeze_prediction(
            domain=domain,
            agent_id=agent_id,
            variant=variant,
            model_name=model_name,
            rule_name=rule_name,
            subject_id=subject_id,
            verdict=verdict,
            thesis_payload=thesis,
            ai_cost_usd=ai_cost_usd,
            created_at=created_at or None,
        )

    @server.tool(
        name="record_outcome",
        description="Record a scored baseline-compared outcome against a frozen prediction.",
        annotations=_append_only_hints(),
        structured_output=True,
    )
    def record_outcome(event_id: str, horizon_label: str, outcome_json: str = "{}") -> dict[str, Any]:
        payload = json.loads(outcome_json or "{}")
        return engine.record_outcome(event_id=event_id, horizon_label=horizon_label, outcome_payload=payload)

    @server.tool(
        name="record_feedback",
        description="Record human triage feedback (acted, monitoring, ignored, rejected_noise) for an event.",
        annotations=_append_only_hints(),
        structured_output=True,
    )
    def record_feedback(event_id: str, human_action: str, useful_flag: bool, notes: str = "") -> dict[str, Any]:
        return engine.record_feedback(
            event_id=event_id,
            human_action=human_action,
            useful_flag=useful_flag,
            notes=notes,
        )

    @server.tool(
        name="evaluate_roi",
        description="Evaluate Rule-Only vs Local vs Cloud vs Human incremental ROI per AI dollar.",
        annotations=_read_only_hints(),
        structured_output=True,
    )
    def evaluate_roi(domain: str, min_sample_size: int = 5, horizon_label: str = "") -> dict[str, Any]:
        return engine.evaluate_roi(
            domain,
            min_sample_size=min_sample_size,
            horizon_label=horizon_label or None,
        )

    @server.tool(
        name="run_weekly_self_review",
        description="Flag >50% noise rules and write a proposal-only markdown file for human approval.",
        annotations=_append_only_hints(),
        structured_output=True,
    )
    def run_weekly_self_review(
        domain: str,
        proposals_dir: str,
        noise_threshold_pct: float = 50.0,
        min_feedback_samples: int = 5,
    ) -> dict[str, Any]:
        return engine.run_weekly_self_review(
            domain,
            proposals_dir,
            noise_threshold_pct=noise_threshold_pct,
            min_feedback_samples=min_feedback_samples,
        )

    return server


class MCPBusClient:
    """Routes every agent call strictly through registered MCPServer.call_tool endpoints."""

    def __init__(self, servers: dict[str, MCPServer]):
        self._servers = dict(servers)
        self.call_log: list[tuple[str, str]] = []

    def list_tools(self, server_name: str) -> list[str]:
        srv = self._servers[server_name]
        return [t.name for t in _run_async(srv.list_tools())]

    def call_tool(self, server_name: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        if server_name not in self._servers:
            return {"ok": False, "code": "UNKNOWN_MCP_SERVER", "error": f"Unknown MCP server `{server_name}`."}
        srv = self._servers[server_name]
        self.call_log.append((server_name, tool_name))
        res = _run_async(srv.call_tool(tool_name, arguments or {}))
        if bool(getattr(res, "is_error", False)):
            txt = ""
            if getattr(res, "content", None):
                txt = str(getattr(res.content[0], "text", ""))
            return {"ok": False, "code": "MCP_TOOL_ERROR", "error": txt or f"MCP tool {tool_name} failed."}
        structured = getattr(res, "structured_content", None)
        if isinstance(structured, dict):
            return structured
        if getattr(res, "content", None):
            try:
                parsed = json.loads(str(getattr(res.content[0], "text", "{}")))
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
        return {"ok": False, "code": "INVALID_MCP_RESPONSE", "error": "Missing structured_content from MCP server."}


def build_local_mcp_bus(
    *,
    cortex_service: CortexCoreMCP,
    aegis_gateway: AegisGateway,
    proofledger_engine: ProofLedgerEngine,
    comp_intel_provider: Callable[[str, str], list[dict[str, Any]]],
) -> MCPBusClient:
    """Assemble the 4 MCP servers cleanly behind an in-process MCPBusClient."""
    return MCPBusClient({
        "cortex-core": create_mcp_server(cortex_service),
        "comp-intel": create_comp_intel_mcp_server(comp_intel_provider),
        "aegis-gateway": create_aegis_mcp_server(aegis_gateway),
        "proofledger": create_proofledger_mcp_server(proofledger_engine),
    })
