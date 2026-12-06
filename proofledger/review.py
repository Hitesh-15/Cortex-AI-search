"""Weekly ProofLedger self-review: flags >50% noise rules and writes human-only proposal files."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from proofledger.ledger import utc_now_iso
from proofledger.roi import evaluate_variant_roi


def _render_proposal_markdown(
    *,
    domain: str,
    generated_at: str,
    noise_threshold_pct: float,
    min_feedback_samples: int,
    noisy_rules: list[dict[str, Any]],
    downgrade_advisories: list[dict[str, Any]],
    roi_summary: dict[str, Any],
) -> str:
    lines: list[str] = [
        f"# ProofLedger Weekly Change Proposal — `{domain}`",
        "",
        "- **STATUS:** `PENDING_HUMAN_APPROVAL`",
        "- **AUTO_APPLIED:** `FALSE` *(Weekly Self-Review never mutates thresholds, YAML policies, or ledger rows)*",
        f"- **Generated At (UTC):** `{generated_at}`",
        f"- **Noise Threshold:** `> {noise_threshold_pct:.1f}%` (minimum rated samples: `{min_feedback_samples}`)",
        "",
        "## 1. High-Noise Rules Flagged for Tightening / Pause",
    ]
    if noisy_rules:
        lines.extend([
            "",
            "| Rule | Rated Feedback | Useful / Noise | Noise Rate | Avg Lift vs. Baseline | Proposed Human Action |",
            "| :--- | :---: | :---: | :---: | :---: | :--- |",
        ])
        for r in noisy_rules:
            lift_txt = f"{r['avg_lift_over_baseline']}" if r.get("avg_lift_over_baseline") is not None else "N/A"
            lines.append(
                f"| `{r['rule_name']}` | {r['feedback_count']} | {r['useful_count']} / {r['noise_count']} "
                f"| **{r['noise_rate_pct']}%** | {lift_txt} | Tighten trigger threshold or set rule paused pending PR review |"
            )
    else:
        lines.extend(["", "_No rules exceeded the noise threshold with sufficient sample size._"])

    lines.extend(["", "## 2. Counterfactual AI Spend & Model-Tier Advisories"])
    if downgrade_advisories:
        lines.extend([
            "",
            "| Variant | Incremental Lift vs. Rule | AI Spend (USD) | Incremental ROI / AI $ | Proposed Governance Action |",
            "| :--- | :---: | :---: | :---: | :--- |",
        ])
        for adv in downgrade_advisories:
            roi_txt = (
                f"${adv['incremental_roi_per_ai_dollar']:.4f}"
                if adv.get("incremental_roi_per_ai_dollar") is not None
                else "N/A"
            )
            lines.append(
                f"| `{adv['variant']}` | {adv['incremental_lift_vs_rule']} | ${adv['total_ai_cost_usd']:.4f} "
                f"| {roi_txt} | Downgrade `model_tier` to `local` in agent policy YAML via human PR |"
            )
    else:
        lines.extend(["", "_No low-ROI cloud downgrades triggered this week._"])

    lines.extend([
        "",
        "## 3. Variant Summary Snapshot",
        f"- Total frozen predictions in `{domain}`: **{roi_summary.get('total_predictions', 0)}**",
        "- Human sign-off is required before modifying any rule threshold, watchlist parameter, or `aegis/policies/*.yaml`.",
        "",
    ])
    return "\n".join(lines)


def run_weekly_self_review(
    conn: sqlite3.Connection,
    domain: str,
    proposals_dir: Path | str,
    *,
    noise_threshold_pct: float = 50.0,
    min_feedback_samples: int = 5,
    window_days: int | None = None,
    horizon_label: str | None = None,
    now_utc: datetime | None = None,
) -> dict[str, Any]:
    """
    Evaluate domain ROI and rule noise rates; when noise > 50% (with min sample gate)
    or cloud ROI underperforms, write a proposal markdown file ONLY (zero auto-mutation).
    """
    ref_dt = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    roi_summary = evaluate_variant_roi(
        conn,
        domain,
        min_sample_size=min_feedback_samples,
        window_days=window_days,
        horizon_label=horizon_label,
        now_utc=ref_dt,
    )
    thresh = float(noise_threshold_pct)
    min_n = max(1, int(min_feedback_samples))

    noisy_rules = [
        r
        for r in roi_summary.get("by_rule") or []
        if int(r.get("feedback_count") or 0) >= min_n
        and r.get("noise_rate_pct") is not None
        and float(r["noise_rate_pct"]) > thresh
    ]

    downgrade_advisories: list[dict[str, Any]] = []
    for variant, cf in (roi_summary.get("counterfactual_vs_rule") or {}).items():
        if cf.get("recommendation") == "downgrade_cloud_to_local":
            downgrade_advisories.append({"variant": variant, **cf})

    proposal_path: str | None = None
    proposal_written = False
    generated_at = utc_now_iso(ref_dt)
    if noisy_rules or downgrade_advisories:
        out_dir = Path(proposals_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        day_str = ref_dt.strftime("%Y-%m-%d")
        norm_dom = roi_summary["domain"]
        target_file = out_dir / f"proposal-{norm_dom}-{day_str}.md"
        md_content = _render_proposal_markdown(
            domain=norm_dom,
            generated_at=generated_at,
            noise_threshold_pct=thresh,
            min_feedback_samples=min_n,
            noisy_rules=noisy_rules,
            downgrade_advisories=downgrade_advisories,
            roi_summary=roi_summary,
        )
        target_file.write_text(md_content, encoding="utf-8")
        proposal_path = str(target_file)
        proposal_written = True

    return {
        "ok": True,
        "domain": roi_summary["domain"],
        "generated_at": generated_at,
        "flagged_noisy_rules": noisy_rules,
        "cloud_downgrade_advisories": downgrade_advisories,
        "proposal_written": proposal_written,
        "proposal_path": proposal_path,
        "auto_applied": False,
        "roi_summary": roi_summary,
    }
