"""Counterfactual variant ROI evaluator: Rule-Only vs. Local vs. Cloud vs. Human."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from proofledger.ledger import (
    _LEDGER_LOCK,
    VALID_VARIANTS,
    fetchall_dicts,
    init_proofledger_db,
    utc_now_iso,
)


def _avg(vals: list[float]) -> float | None:
    return round(sum(vals) / len(vals), 4) if vals else None


def _latest_feedback_by_event(conn: sqlite3.Connection, event_ids: list[str]) -> dict[str, dict[str, Any]]:
    if not event_ids:
        return {}
    placeholders = ",".join("?" for _ in event_ids)
    cur = conn.execute(
        f"""
        SELECT event_id, human_action, useful_flag, recorded_at
        FROM proof_human_feedback
        WHERE event_id IN ({placeholders})
        ORDER BY recorded_at ASC, feedback_id ASC
        """,
        tuple(event_ids),
    )
    latest: dict[str, dict[str, Any]] = {}
    for row in fetchall_dicts(cur):
        latest[str(row["event_id"])] = row
    return latest


def _latest_outcome_by_event(
    conn: sqlite3.Connection,
    event_ids: list[str],
    horizon_label: str | None = None,
) -> dict[str, dict[str, Any]]:
    """Return at most one outcome row per event_id so ROI & sample counts stay 1:1 per prediction."""
    if not event_ids:
        return {}
    placeholders = ",".join("?" for _ in event_ids)
    params: list[Any] = list(event_ids)
    horizon_sql = ""
    clean_horizon = (horizon_label or "").strip()
    if clean_horizon:
        horizon_sql = " AND horizon_label = ?"
        params.append(clean_horizon)
    cur = conn.execute(
        f"""
        SELECT outcome_id, event_id, horizon_label, lift_over_baseline, beat_baseline, value_usd, evaluated_at
        FROM proof_outcomes
        WHERE event_id IN ({placeholders}){horizon_sql}
        ORDER BY evaluated_at ASC, outcome_id ASC
        """,
        tuple(params),
    )
    latest: dict[str, dict[str, Any]] = {}
    for row in fetchall_dicts(cur):
        latest[str(row["event_id"])] = row
    return latest


def _recommend_variant_action(
    variant: str,
    stats: dict[str, Any],
    inc_lift: float | None,
    inc_roi_per_dollar: float | None,
    min_sample_size: int,
) -> str:
    if variant == "rule_only":
        return "baseline_reference"
    if stats["evaluated_count"] < min_sample_size or inc_lift is None:
        return "collect_more_samples"
    if variant == "local_model":
        return "keep_local_default" if inc_lift >= 0.0 else "review_local_prompt_or_veto_threshold"
    if variant == "cloud_model":
        if inc_lift <= 0.0:
            return "downgrade_cloud_to_local"
        if inc_roi_per_dollar is not None and inc_roi_per_dollar < 1.0:
            return "downgrade_cloud_to_local"
        return "keep_manual_cloud_escalation"
    return "human_in_loop_positive" if inc_lift > 0.0 else "audit_human_overrides"


def evaluate_variant_roi(
    conn: sqlite3.Connection,
    domain: str,
    *,
    min_sample_size: int = 5,
    window_days: int | None = None,
    horizon_label: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """
    Compare Rule-Only, Local Model, Cloud Model, and Human variants against domain baseline
    and report counterfactual incremental ROI per AI dollar.
    """
    norm_domain = (domain or "").strip().lower()
    if not norm_domain:
        raise ValueError("domain must be non-empty.")
    min_n = max(1, int(min_sample_size))
    clean_horizon = (horizon_label or "").strip() or None
    ref_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cutoff_iso: str | None = None

    params: list[Any] = [norm_domain]
    where_extra = ""
    if window_days is not None:
        cutoff_iso = utc_now_iso(ref_dt - timedelta(days=max(1, int(window_days))))
        where_extra = " AND created_at >= ?"
        params.append(cutoff_iso)

    init_proofledger_db(conn)
    with _LEDGER_LOCK:
        pred_cur = conn.execute(
            f"SELECT * FROM proof_predictions WHERE domain = ?{where_extra} ORDER BY created_at DESC",
            tuple(params),
        )
        preds = fetchall_dicts(pred_cur)
        event_ids = [str(p["event_id"]) for p in preds]
        outcomes_map = _latest_outcome_by_event(conn, event_ids, horizon_label=clean_horizon)
        feedback_map = _latest_feedback_by_event(conn, event_ids)

    variant_acc: dict[str, dict[str, Any]] = {
        v: {
            "predictions": 0,
            "lifts": [],
            "beats": [],
            "values_usd": [],
            "ai_cost_usd": 0.0,
            "useful": 0,
            "noise": 0,
        }
        for v in VALID_VARIANTS
    }
    rule_acc: dict[str, dict[str, Any]] = {}

    for pred in preds:
        eid = str(pred["event_id"])
        variant = str(pred["variant"])
        rule_name = str(pred["rule_name"])
        cost = float(pred.get("ai_cost_usd") or 0.0)
        out = outcomes_map.get(eid)
        fb = feedback_map.get(eid)

        va = variant_acc.setdefault(
            variant,
            {"predictions": 0, "lifts": [], "beats": [], "values_usd": [], "ai_cost_usd": 0.0, "useful": 0, "noise": 0},
        )
        va["predictions"] += 1
        va["ai_cost_usd"] += cost

        ra = rule_acc.setdefault(
            rule_name,
            {"predictions": 0, "lifts": [], "beats": [], "values_usd": [], "useful": 0, "noise": 0},
        )
        ra["predictions"] += 1

        if fb is not None:
            if int(fb.get("useful_flag") or 0) == 1:
                va["useful"] += 1
                ra["useful"] += 1
            else:
                va["noise"] += 1
                ra["noise"] += 1

        if out is not None:
            lift = float(out["lift_over_baseline"])
            beat = int(out["beat_baseline"])
            val_usd = float(out["value_usd"])
            va["lifts"].append(lift)
            va["beats"].append(beat)
            va["values_usd"].append(val_usd)
            ra["lifts"].append(lift)
            ra["beats"].append(beat)
            ra["values_usd"].append(val_usd)

    variants_report: dict[str, dict[str, Any]] = {}
    for v_name in VALID_VARIANTS:
        acc = variant_acc[v_name]
        eval_n = len(acc["lifts"])
        fb_n = acc["useful"] + acc["noise"]
        tot_val = round(sum(acc["values_usd"]), 4)
        tot_cost = round(acc["ai_cost_usd"], 6)
        variants_report[v_name] = {
            "prediction_count": acc["predictions"],
            "evaluated_count": eval_n,
            "sample_status": "sufficient" if eval_n >= min_n else "insufficient_sample",
            "avg_lift_over_baseline": _avg(acc["lifts"]),
            "beat_baseline_rate_pct": round((sum(acc["beats"]) / eval_n) * 100.0, 2) if eval_n else None,
            "total_value_usd": tot_val,
            "avg_value_usd": _avg(acc["values_usd"]),
            "total_ai_cost_usd": tot_cost,
            "feedback_count": fb_n,
            "useful_rate_pct": round((acc["useful"] / fb_n) * 100.0, 2) if fb_n else None,
            "noise_rate_pct": round((acc["noise"] / fb_n) * 100.0, 2) if fb_n else None,
        }

    rule_base = variants_report["rule_only"]
    counterfactual_vs_rule: dict[str, dict[str, Any]] = {}
    for v_name in VALID_VARIANTS:
        st = variants_report[v_name]
        if v_name == "rule_only":
            counterfactual_vs_rule[v_name] = {
                "incremental_lift_vs_rule": 0.0 if rule_base["avg_lift_over_baseline"] is not None else None,
                "incremental_avg_value_usd": 0.0 if rule_base["avg_value_usd"] is not None else None,
                "total_incremental_value_usd": 0.0 if rule_base["avg_value_usd"] is not None else None,
                "total_ai_cost_usd": st["total_ai_cost_usd"],
                "incremental_roi_per_ai_dollar": None,
                "roi_note": "Deterministic $0.00 baseline reference.",
                "recommendation": "baseline_reference",
            }
            continue

        if st["avg_lift_over_baseline"] is None or rule_base["avg_lift_over_baseline"] is None:
            counterfactual_vs_rule[v_name] = {
                "incremental_lift_vs_rule": None,
                "incremental_avg_value_usd": None,
                "total_incremental_value_usd": None,
                "total_ai_cost_usd": st["total_ai_cost_usd"],
                "incremental_roi_per_ai_dollar": None,
                "roi_note": "Insufficient evaluated baseline/variant outcomes.",
                "recommendation": "collect_more_samples",
            }
            continue

        inc_lift = round(st["avg_lift_over_baseline"] - rule_base["avg_lift_over_baseline"], 4)
        inc_avg_val = round(float(st["avg_value_usd"] or 0.0) - float(rule_base["avg_value_usd"] or 0.0), 4)
        tot_inc_val = round(inc_avg_val * st["evaluated_count"], 4)
        ai_cost = float(st["total_ai_cost_usd"] or 0.0)
        if ai_cost > 0.0:
            roi_per_dollar: float | None = round(tot_inc_val / ai_cost, 4)
            roi_note = f"${roi_per_dollar:.4f} incremental value per $1.00 AI spend."
        else:
            roi_per_dollar = None
            roi_note = "$0.00 AI spend (local/human tier — infinite ROI denominator guarded)."

        rec = _recommend_variant_action(v_name, st, inc_lift, roi_per_dollar, min_n)
        counterfactual_vs_rule[v_name] = {
            "incremental_lift_vs_rule": inc_lift,
            "incremental_avg_value_usd": inc_avg_val,
            "total_incremental_value_usd": tot_inc_val,
            "total_ai_cost_usd": ai_cost,
            "incremental_roi_per_ai_dollar": roi_per_dollar,
            "roi_note": roi_note,
            "recommendation": rec,
        }

    by_rule: list[dict[str, Any]] = []
    for r_name, acc in rule_acc.items():
        eval_n = len(acc["lifts"])
        fb_n = acc["useful"] + acc["noise"]
        noise_pct = round((acc["noise"] / fb_n) * 100.0, 2) if fb_n else None
        by_rule.append({
            "rule_name": r_name,
            "prediction_count": acc["predictions"],
            "evaluated_count": eval_n,
            "feedback_count": fb_n,
            "useful_count": acc["useful"],
            "noise_count": acc["noise"],
            "noise_rate_pct": noise_pct,
            "avg_lift_over_baseline": _avg(acc["lifts"]),
            "beat_baseline_rate_pct": round((sum(acc["beats"]) / eval_n) * 100.0, 2) if eval_n else None,
            "sample_status": "sufficient" if fb_n >= min_n else "insufficient_sample",
        })
    by_rule.sort(
        key=lambda r: (
            -(r["noise_rate_pct"] if r["noise_rate_pct"] is not None else -1.0),
            r["avg_lift_over_baseline"] if r["avg_lift_over_baseline"] is not None else 0.0,
            r["rule_name"],
        )
    )

    return {
        "ok": True,
        "domain": norm_domain,
        "horizon_label": clean_horizon,
        "evaluated_at": utc_now_iso(ref_dt),
        "since_utc": cutoff_iso,
        "min_sample_size": min_n,
        "total_predictions": len(preds),
        "variants": variants_report,
        "counterfactual_vs_rule": counterfactual_vs_rule,
        "by_rule": by_rule,
    }
