"""FinOps savings calculator: naive all-cloud baseline vs. logged Aegis routed spend."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from aegis.audit import _AUDIT_LOCK, init_audit_db, utc_now_iso
from aegis.costs import normalize_tier


def generate_savings_report(
    conn: sqlite3.Connection,
    *,
    window_days: int = 30,
    baseline_tier: str = "frontier_cloud",
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """
    Compare logged hybrid spend against counterfactual naive all-cloud spend
    using ALLOW rows recorded in `aegis_audit_log`
    (simulated on synthetic fixture data in offline tests and demos).
    """
    days = max(1, int(window_days))
    ref_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff_iso = utc_now_iso(ref_dt - timedelta(days=days))
    norm_baseline = normalize_tier(baseline_tier)
    init_audit_db(conn)

    with _AUDIT_LOCK:
        rows = conn.execute(
            """
            SELECT agent_id, routed_tier, decision, reason_code,
                   prompt_tokens, completion_tokens, actual_cost_usd, naive_cloud_cost_usd
            FROM aegis_audit_log
            WHERE timestamp_utc >= ?
            """,
            (cutoff_iso,),
        ).fetchall()

    allowed_calls = 0
    denied_calls = 0
    private_cloud_blocks = 0
    total_prompt = 0
    total_completion = 0
    actual_usd = 0.0
    naive_usd = 0.0
    by_agent: dict[str, dict[str, Any]] = {}
    by_tier: dict[str, dict[str, Any]] = {}

    for r in rows:
        decision = str(r["decision"] or "").upper()
        agent_id = str(r["agent_id"] or "unknown")
        tier = str(r["routed_tier"] or "unknown")
        code = str(r["reason_code"] or "")
        if decision == "DENY":
            denied_calls += 1
            if code == "PRIVATE_DATA_CLOUD_BLOCKED":
                private_cloud_blocks += 1
            continue

        if decision != "ALLOW":
            continue

        allowed_calls += 1
        p_tok = int(r["prompt_tokens"] or 0)
        c_tok = int(r["completion_tokens"] or 0)
        act = float(r["actual_cost_usd"] or 0.0)
        nv = float(r["naive_cloud_cost_usd"] or 0.0)

        total_prompt += p_tok
        total_completion += c_tok
        actual_usd += act
        naive_usd += nv

        ag_bucket = by_agent.setdefault(
            agent_id,
            {"allowed_calls": 0, "actual_cost_usd": 0.0, "naive_cloud_cost_usd": 0.0, "savings_usd": 0.0},
        )
        ag_bucket["allowed_calls"] += 1
        ag_bucket["actual_cost_usd"] = round(ag_bucket["actual_cost_usd"] + act, 6)
        ag_bucket["naive_cloud_cost_usd"] = round(ag_bucket["naive_cloud_cost_usd"] + nv, 6)
        ag_bucket["savings_usd"] = round(ag_bucket["naive_cloud_cost_usd"] - ag_bucket["actual_cost_usd"], 6)

        t_bucket = by_tier.setdefault(
            tier,
            {"allowed_calls": 0, "actual_cost_usd": 0.0, "naive_cloud_cost_usd": 0.0},
        )
        t_bucket["allowed_calls"] += 1
        t_bucket["actual_cost_usd"] = round(t_bucket["actual_cost_usd"] + act, 6)
        t_bucket["naive_cloud_cost_usd"] = round(t_bucket["naive_cloud_cost_usd"] + nv, 6)

    actual_r = round(actual_usd, 6)
    naive_r = round(naive_usd, 6)
    savings_usd = round(naive_r - actual_r, 6)
    savings_pct = round((savings_usd / naive_r) * 100.0, 2) if naive_r > 0.0 else None

    return {
        "window_days": days,
        "since_utc": cutoff_iso,
        "generated_at": utc_now_iso(ref_dt),
        "baseline_tier": norm_baseline,
        "data_source": "sqlite:aegis_audit_log (simulated on synthetic fixture data)",
        "logged_allowed_calls": allowed_calls,
        "logged_denied_calls": denied_calls,
        "private_cloud_blocks": private_cloud_blocks,
        "total_prompt_tokens": total_prompt,
        "total_completion_tokens": total_completion,
        "actual_routed_cost_usd": actual_r,
        "naive_all_cloud_cost_usd": naive_r,
        "savings_usd": savings_usd,
        "savings_pct": savings_pct,
        "by_agent": by_agent,
        "by_routed_tier": by_tier,
    }
