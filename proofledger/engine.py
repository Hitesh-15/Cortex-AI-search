"""Fail-closed ProofLedger engine orchestrating domain plugins, ledger freezes, ROI, and proposals."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from proofledger.domains import DomainRegistry
from proofledger.ledger import freeze_prediction, get_prediction, init_proofledger_db, record_feedback, record_outcome
from proofledger.review import run_weekly_self_review
from proofledger.roi import evaluate_variant_roi


class ProofLedgerEngine:
    """Domain-agnostic ROI & counterfactual accountability engine behind PROOFLEDGER_ENABLED."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        domains: DomainRegistry | None = None,
        enabled: bool | None = None,
    ):
        self.conn = conn
        self.domains = domains or DomainRegistry.default()
        if enabled is None:
            raw_flag = os.environ.get("PROOFLEDGER_ENABLED", "false").strip().lower()
            self.enabled = raw_flag in ("1", "true", "yes", "on")
        else:
            self.enabled = bool(enabled)
        init_proofledger_db(self.conn)

    def _disabled_response(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": "PROOFLEDGER_DISABLED",
            "error": "ProofLedger is disabled (PROOFLEDGER_ENABLED=false).",
        }

    def freeze_prediction(
        self,
        *,
        domain: str,
        agent_id: str,
        variant: str,
        model_name: str,
        rule_name: str,
        subject_id: str,
        verdict: str,
        thesis_payload: dict[str, Any] | None = None,
        ai_cost_usd: float = 0.0,
        created_at: str | None = None,
        event_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return self._disabled_response()
        plugin = self.domains.get(domain)
        if plugin is None:
            return {"ok": False, "code": "UNKNOWN_DOMAIN", "error": f"Unknown domain `{domain}`."}
        pred = freeze_prediction(
            self.conn,
            domain=plugin.domain_id,
            agent_id=agent_id,
            variant=variant,
            model_name=model_name,
            rule_name=rule_name,
            subject_id=subject_id,
            baseline_id=plugin.baseline_id,
            verdict=verdict,
            thesis_payload=thesis_payload,
            ai_cost_usd=ai_cost_usd,
            created_at=created_at,
            event_id=event_id,
        )
        return {"ok": True, "prediction": pred}

    def record_outcome(
        self,
        *,
        event_id: str,
        horizon_label: str,
        outcome_payload: dict[str, Any],
        evaluated_at: str | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return self._disabled_response()
        pred = get_prediction(self.conn, event_id)
        if pred is None:
            return {"ok": False, "code": "NOT_FOUND", "error": f"Prediction `{event_id}` not found."}
        plugin = self.domains.get(pred["domain"])
        if plugin is None:
            return {"ok": False, "code": "UNKNOWN_DOMAIN", "error": f"Unknown domain `{pred['domain']}`."}
        scored = plugin.score_outcome(pred, outcome_payload)
        saved = record_outcome(
            self.conn,
            event_id=event_id,
            horizon_label=horizon_label,
            scored=scored,
            outcome_payload=outcome_payload,
            evaluated_at=evaluated_at,
        )
        return {"ok": True, "outcome": saved}

    def record_feedback(
        self,
        *,
        event_id: str,
        human_action: str,
        useful_flag: bool | int,
        notes: str = "",
        recorded_at: str | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return self._disabled_response()
        if get_prediction(self.conn, event_id) is None:
            return {"ok": False, "code": "NOT_FOUND", "error": f"Prediction `{event_id}` not found."}
        fb = record_feedback(
            self.conn,
            event_id=event_id,
            human_action=human_action,
            useful_flag=useful_flag,
            notes=notes,
            recorded_at=recorded_at,
        )
        return {"ok": True, "feedback": fb}

    def evaluate_roi(
        self,
        domain: str,
        *,
        min_sample_size: int = 5,
        window_days: int | None = None,
        horizon_label: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return self._disabled_response()
        plugin = self.domains.get(domain)
        if plugin is None:
            return {"ok": False, "code": "UNKNOWN_DOMAIN", "error": f"Unknown domain `{domain}`."}
        return evaluate_variant_roi(
            self.conn,
            plugin.domain_id,
            min_sample_size=min_sample_size,
            window_days=window_days,
            horizon_label=horizon_label,
            now_utc=now_utc,
        )

    def run_weekly_self_review(
        self,
        domain: str,
        proposals_dir: Path | str,
        *,
        noise_threshold_pct: float = 50.0,
        min_feedback_samples: int = 5,
        window_days: int | None = None,
        horizon_label: str | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return self._disabled_response()
        plugin = self.domains.get(domain)
        if plugin is None:
            return {"ok": False, "code": "UNKNOWN_DOMAIN", "error": f"Unknown domain `{domain}`."}
        return run_weekly_self_review(
            self.conn,
            plugin.domain_id,
            proposals_dir,
            noise_threshold_pct=noise_threshold_pct,
            min_feedback_samples=min_feedback_samples,
            window_days=window_days,
            horizon_label=horizon_label,
            now_utc=now_utc,
        )
