"""Fail-closed Intelligence Desk orchestrator coordinating the 4 MCP-only agents."""

from __future__ import annotations

import os
from typing import Any, Callable

from intel_desk.agents import AnalystAgent, MCPCaller, RedTeamAgent, ScoutAgent, SelfReviewAgent


class IntelligenceDesk:
    """Autonomous multi-agent Intelligence Desk behind INTEL_DESK_ENABLED=false."""

    def __init__(
        self,
        mcp_client: MCPCaller,
        *,
        enabled: bool | None = None,
        llm_runner: Callable[..., dict[str, Any]] | None = None,
    ):
        self.mcp = mcp_client
        if enabled is None:
            raw = os.environ.get("INTEL_DESK_ENABLED", "false").strip().lower()
            self.enabled = raw in ("1", "true", "yes", "on")
        else:
            self.enabled = bool(enabled)
        self.scout = ScoutAgent(mcp_client)
        self.analyst = AnalystAgent(mcp_client, llm_runner=llm_runner)
        self.red_team = RedTeamAgent(mcp_client)
        self.self_review = SelfReviewAgent(mcp_client)

    def _disabled_response(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": "INTEL_DESK_DISABLED",
            "error": "Intelligence Desk is disabled (INTEL_DESK_ENABLED=false).",
        }

    def run_competitive_intel(
        self,
        company: str,
        as_of_date: str,
        *,
        manual_cloud_escalation: bool = False,
        requested_cloud_tier: str | None = None,
    ) -> dict[str, Any]:
        """Execute primary domain B2B competitive-intel flow: Scout -> Analyst -> Red-Team -> ProofLedger."""
        if not self.enabled:
            return self._disabled_response()

        scout_res = self.scout.collect_comp_intel(company, as_of_date)
        if not scout_res.get("ok") or not scout_res.get("packet"):
            return {"ok": False, "stage": "scout", **scout_res}

        analyst_res = self.analyst.draft_memo(
            scout_res["packet"],
            manual_cloud_escalation=manual_cloud_escalation,
            requested_cloud_tier=requested_cloud_tier,
        )
        if not analyst_res.get("ok") or not analyst_res.get("draft"):
            return {"ok": False, "stage": "analyst", **analyst_res}

        rt_res = self.red_team.audit_and_freeze(analyst_res["draft"], allow_freeze=True)
        return {
            "ok": bool(rt_res.get("ok")),
            "stage": "red_team",
            "domain": "competitive_intel",
            "scout": scout_res["packet"],
            "draft": analyst_res["draft"],
            "red_team": rt_res,
        }

    def run_markets_research(
        self,
        ticker: str,
        as_of_date: str,
        *,
        manual_cloud_escalation: bool = False,
        requested_cloud_tier: str | None = None,
    ) -> dict[str, Any]:
        """Execute secondary Markets domain flow reusing Cortex Core MCP + Red-Team + ProofLedger."""
        if not self.enabled:
            return self._disabled_response()

        scout_res = self.scout.collect_markets_signal(ticker, as_of_date)
        if not scout_res.get("ok") or not scout_res.get("packet"):
            return {"ok": False, "stage": "scout", **scout_res}

        analyst_res = self.analyst.draft_memo(
            scout_res["packet"],
            manual_cloud_escalation=manual_cloud_escalation,
            requested_cloud_tier=requested_cloud_tier,
        )
        if not analyst_res.get("ok") or not analyst_res.get("draft"):
            return {"ok": False, "stage": "analyst", **analyst_res}

        rt_res = self.red_team.audit_and_freeze(analyst_res["draft"], allow_freeze=True)
        return {
            "ok": bool(rt_res.get("ok")),
            "stage": "red_team",
            "domain": "markets",
            "scout": scout_res["packet"],
            "draft": analyst_res["draft"],
            "red_team": rt_res,
        }

    def run_weekly_review(
        self,
        domain: str,
        proposals_dir: str,
        *,
        window_days: int = 30,
        noise_threshold_pct: float = 50.0,
        min_feedback_samples: int = 5,
    ) -> dict[str, Any]:
        """Execute Self-Review Agent over ProofLedger + Aegis MCP servers."""
        if not self.enabled:
            return self._disabled_response()
        return self.self_review.run_review(
            domain,
            proposals_dir,
            window_days=window_days,
            noise_threshold_pct=noise_threshold_pct,
            min_feedback_samples=min_feedback_samples,
        )
