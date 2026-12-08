"""Fail-closed synthetic-data showcase generator for public executive demo (lab.ambulkar.com prep)."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

from aegis import AegisGateway, PolicyRegistry, generate_savings_report, query_audit_events
from intel_desk import ALLOWED_PUBLIC_SOURCE_TYPES, IntelligenceDesk
from intel_desk.mcp_servers import MCPBusClient, create_aegis_mcp_server, create_comp_intel_mcp_server, create_proofledger_mcp_server
from proofledger import ProofLedgerEngine


SHOWCASE_DIR = Path(__file__).resolve().parent
REPO_ROOT = SHOWCASE_DIR.parent
DEFAULT_DEMO_CONFIG_PATH = SHOWCASE_DIR / "demo_config.json"

FORBIDDEN_SECRET_ENV_VARS: frozenset[str] = frozenset({
    "OPENROUTER_API_KEY",
    "FRED_API_KEY",
    "SEC_USER_AGENT_EMAIL",
    "DISCORD_WEBHOOK_URL",
    "TOKEN_ENCRYPTION_KEY",
    "GMAIL_CLIENT_ID",
    "GMAIL_CLIENT_SECRET",
    "FIREBASE_PROJECT_ID",
    "ADMIN_EMAIL",
    "CORTEX_TAILSCALE_BASE_URL",
})


class ShowcaseIsolationError(RuntimeError):
    """Raised immediately whenever demo mode detects real DB, .env, secrets, or private hostname."""


def load_demo_config(config_path: Path | str | None = None) -> dict[str, Any]:
    target = Path(config_path) if config_path else DEFAULT_DEMO_CONFIG_PATH
    if not target.exists():
        raise ShowcaseIsolationError(f"Missing isolated demo config: {target}")
    data = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ShowcaseIsolationError("demo_config.json must be a JSON object.")
    return data


def assert_strict_demo_isolation(
    *,
    config: Mapping[str, Any],
    env: Mapping[str, str] | None = None,
    db_path: str | Path = ":memory:",
    env_path: str | Path | None = None,
    hostname: str | None = None,
    runtime_dir: str | Path | None = None,
) -> None:
    """Fail closed if showcase mode sees real credentials, real SQLite DB, .env, or private Tailscale host."""
    if not bool(config.get("demo_mode")) or not bool(config.get("synthetic_only")):
        raise ShowcaseIsolationError("Showcase refuses to run unless demo_mode=true and synthetic_only=true.")

    if str(config.get("sqlite_target") or "").strip() != ":memory:":
        raise ShowcaseIsolationError("Showcase demo_config.json sqlite_target must strictly equal `:memory:`.")

    eff_db = str(db_path if db_path is not None else config.get("sqlite_target") or ":memory:").strip()
    if eff_db != ":memory:":
        lower_db = eff_db.lower().replace("\\", "/")
        if "cortex_private.db" in lower_db or "/data/" in lower_db or lower_db.startswith("data/"):
            raise ShowcaseIsolationError(f"Showcase refused real/private database path `{eff_db}`.")
        if Path(eff_db).exists():
            raise ShowcaseIsolationError(f"Showcase refuses existing on-disk database `{eff_db}`; only :memory: is permitted.")
        raise ShowcaseIsolationError(f"Showcase permits only `:memory:` SQLite target; refused `{eff_db}`.")

    if env_path is not None and str(env_path).strip():
        raise ShowcaseIsolationError(f"Showcase refuses loading `.env` file `{env_path}`.")

    if runtime_dir is not None and str(runtime_dir).strip():
        root = Path(runtime_dir).resolve()
        if not root.exists() or not root.is_dir():
            raise ShowcaseIsolationError(f"Showcase runtime_dir does not exist or is not a directory: `{root}`.")
        forbidden_names = {".env", ".env.local", ".env.prod", ".env.production", "cortex_private.db"}
        direct_targets = [
            root / ".env",
            root / ".env.local",
            root / "cortex_private.db",
            root / "data" / "cortex_private.db",
        ]
        for candidate in direct_targets:
            if candidate.exists():
                raise ShowcaseIsolationError(
                    f"Showcase refused to start because private asset `{candidate.name}` is visible at `{candidate}`."
                )
        for child in root.iterdir():
            if child.name in (".git", "__pycache__", ".venv"):
                continue
            if child.is_file() and child.name.lower() in forbidden_names:
                raise ShowcaseIsolationError(f"Showcase refused to start; visible forbidden file `{child}`.")
            if child.is_dir():
                for grandchild in child.iterdir():
                    if grandchild.is_file() and grandchild.name.lower() in forbidden_names:
                        raise ShowcaseIsolationError(f"Showcase refused to start; visible forbidden file `{grandchild}`.")

    eff_env = env if env is not None else os.environ
    for key in sorted(FORBIDDEN_SECRET_ENV_VARS):
        if str(eff_env.get(key) or "").strip():
            raise ShowcaseIsolationError(f"Showcase detected non-empty private/secret env var `{key}`; aborting fail-closed.")

    raw_db_env = str(eff_env.get("CORTEX_DB_PATH") or "").strip().lower()
    if raw_db_env and ("cortex_private.db" in raw_db_env or "data" in raw_db_env):
        raise ShowcaseIsolationError(f"Showcase refused CORTEX_DB_PATH=`{raw_db_env}`.")

    host_check = str(hostname or config.get("public_hostname") or "").strip().lower()
    if not host_check:
        raise ShowcaseIsolationError("Showcase requires explicit public_hostname (e.g. lab.ambulkar.com).")
    if ".ts.net" in host_check or host_check.startswith("100.") or host_check in ("localhost", "127.0.0.1"):
        raise ShowcaseIsolationError(f"Showcase refused private/Tailscale host `{host_check}`.")
    if host_check != "lab.ambulkar.com":
        raise ShowcaseIsolationError(f"Showcase only permits dedicated target hostname `lab.ambulkar.com`, got `{host_check}`.")


def assert_demo_runtime_isolated(
    runtime_dir: str | Path = ".",
    *,
    config_path: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    db_path: str | Path = ":memory:",
    hostname: str | None = None,
) -> dict[str, Any]:
    """Fail-closed startup guard validating config, environment variables, and visible files on disk."""
    config = load_demo_config(config_path)
    assert_strict_demo_isolation(
        config=config,
        env=env if env is not None else os.environ,
        db_path=db_path,
        hostname=hostname,
        runtime_dir=runtime_dir,
    )
    return config


def _build_synthetic_comp_intel_data() -> dict[str, list[dict[str, Any]]]:
    return {
        "SYNTH-ACME": [
            {
                "source_type": "company_filing",
                "title": "SyntheticCloud Corp FY26 10-K Segment Expansion",
                "summary": "Public 10-K discloses 28% net dollar retention expansion across regulated enterprise fleets.",
                "filed_at": "2026-11-10",
                "source_url": "https://www.sec.gov/Archives/edgar/data/0000000000/synthetic-10k.htm",
                "signal_tag": "sec_risk_delta",
                "metric_delta": "+28% enterprise NDR (synthetic)",
            },
            {
                "source_type": "press_release",
                "title": "SyntheticCloud Achieves FedRAMP Moderate Authorization",
                "summary": "Public announcement details enterprise governance module availability for compliance teams.",
                "published_at": "2026-11-18",
                "source_url": "https://example.org/syntheticcloud/news/fedramp",
                "signal_tag": "compliance_milestone",
            },
            {
                "source_type": "job_posting",
                "title": "14 Enterprise Platform Governance Architect Openings",
                "summary": "Public careers feed indicates regulated onboarding ramp in Q4.",
                "published_at": "2026-11-25",
                "source_url": "https://example.org/syntheticcloud/careers/gov-arch",
                "signal_tag": "enterprise_hiring",
                "metric_delta": "14 roles (synthetic)",
            },
            {
                "source_type": "product_page",
                "title": "Enterprise Policy Add-On Tier Introduced (+18%)",
                "summary": "Public pricing table lists $25/seat governance tier with audit-trail retention.",
                "published_at": "2026-12-01",
                "source_url": "https://example.org/syntheticcloud/pricing",
                "signal_tag": "pricing_change",
                "metric_delta": "+18% enterprise tier (synthetic)",
            },
        ],
        "SYNTH-LOOKAHEAD": [
            {
                "source_type": "company_filing",
                "title": "Synthetic Future-Dated Filing Leak Test",
                "summary": "Synthetic test filing intentionally timestamped after evaluation date.",
                "filed_at": "2026-12-20",
                "source_url": "https://www.sec.gov/Archives/edgar/data/0000000000/future-leak.htm",
                "signal_tag": "sec_risk_delta",
            }
        ],
    }


def _build_synthetic_chart_and_macro() -> dict[str, Any]:
    start = date(2026, 9, 15)
    series: list[dict[str, Any]] = []
    asset_px = 100.0
    spy_px = 100.0
    for idx in range(55):
        day = (start + timedelta(days=idx)).isoformat()
        if idx < 22:
            asset_px += 0.55
            spy_px += 0.22
        elif idx < 34:
            asset_px -= 1.35  # deliberate synthetic drawdown around day 33 -> value_drawdown_watch
            spy_px += 0.08
        else:
            asset_px += 0.85
            spy_px += 0.18
        series.append({
            "date": day,
            "synth_asset": round(asset_px, 2),
            "spy_baseline": round(spy_px, 2),
        })

    markers = [
        {
            "date": series[33]["date"],
            "price": series[33]["synth_asset"],
            "label": "Rule Trigger + Local Memo (WAIT -> CONFIRM)",
            "variant": "local_model",
        },
        {
            "date": series[44]["date"],
            "price": series[44]["synth_asset"],
            "label": "30d Counterfactual Beat SPY (+6.4% synthetic)",
            "variant": "proofledger",
        },
    ]

    macro_cards = [
        {"series_id": "DGS10", "title": "10Y Treasury Yield (Synthetic Sample)", "value": "4.18%", "delta": "+5 bps wk", "source": "FRED public_domain sample"},
        {"series_id": "T10Y2Y", "title": "10Y-2Y Spread (Synthetic Sample)", "value": "+0.22%", "delta": "uninverted", "source": "FRED public_domain sample"},
        {"series_id": "FEDFUNDS", "title": "Effective Fed Funds (Synthetic Sample)", "value": "4.58%", "delta": "steady", "source": "FRED public_domain sample"},
        {"series_id": "UNRATE", "title": "Unemployment Rate (Synthetic Sample)", "value": "4.1%", "delta": "+0.0pp mo", "source": "FRED public_domain sample"},
    ]
    return {
        "synthetic_sample": True,
        "symbol": "SYNTH-SEMI (Demo Ticker)",
        "baseline": "SPY (Synthetic Normalized Baseline = 100)",
        "series": series,
        "markers": markers,
        "macro_cards": macro_cards,
    }


def generate_showcase_bundle(
    *,
    config_path: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    db_path: str | Path = ":memory:",
    env_path: str | Path | None = None,
    hostname: str | None = None,
) -> dict[str, Any]:
    """Generate the complete fail-closed synthetic demo bundle powering lab.ambulkar.com."""
    config = load_demo_config(config_path)
    assert_strict_demo_isolation(
        config=config,
        env=env if env is not None else {},
        db_path=db_path,
        env_path=env_path,
        hostname=hostname,
    )

    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        # 1. Load declarative policies strictly in memory and disarm kill switches for simulated trace
        registry = PolicyRegistry.load_from_directory(REPO_ROOT / "intel_desk" / "policies")
        for pid in ("scout-agent", "analyst-agent", "red-team-agent", "self-review-agent"):
            if registry.get(pid) is not None:
                registry.set_kill_switch(pid, False)

        aegis = AegisGateway(conn, registry, enabled=True, cloud_enabled=True)
        proofledger = ProofLedgerEngine(conn, enabled=True)
        comp_data = _build_synthetic_comp_intel_data()

        comp_srv = create_comp_intel_mcp_server(lambda co, dt: comp_data.get(co.upper(), []))
        aegis_srv = create_aegis_mcp_server(aegis)
        proof_srv = create_proofledger_mcp_server(proofledger)
        bus = MCPBusClient({
            "comp-intel": comp_srv,
            "aegis-gateway": aegis_srv,
            "proofledger": proof_srv,
        })
        desk = IntelligenceDesk(bus, enabled=True)

        # 2. Simulate Primary B2B Competitive Intel E2E pass + Look-Ahead Rejection
        trace_pass = desk.run_competitive_intel("SYNTH-ACME", "2026-12-06")
        trace_lookahead = desk.run_competitive_intel("SYNTH-LOOKAHEAD", "2026-12-06")

        # 3. Simulate realistic Aegis hybrid savings + DLP Policy Blocks (using synthetic strings only)
        dlp_blocked = aegis.authorize_call(
            agent_id="analyst-agent",
            tool_name="draft_decision_memo",
            payload_text="Customer SSN 000-00-0000 with Bearer demo-redacted-token",
            declared_scope="public",
            requested_tier="cheap_cloud",
            prompt_tokens=18_000,
            completion_tokens=4_000,
        )
        tier_blocked = aegis.authorize_call(
            agent_id="analyst-agent",
            tool_name="draft_decision_memo",
            payload_text="Synthetic public pricing comparison summary",
            declared_scope="public",
            requested_tier="frontier_cloud",
            prompt_tokens=18_000,
            completion_tokens=4_000,
        )
        aegis.authorize_call(
            agent_id="scout-agent",
            tool_name="get_competitor_public_signals",
            payload_text="Synthetic batch 10-K scan",
            declared_scope="public",
            requested_tier="local",
            prompt_tokens=120_000,
            completion_tokens=24_000,
        )
        aegis.authorize_call(
            agent_id="analyst-agent",
            tool_name="draft_decision_memo",
            payload_text="Synthetic manual escalation deep synthesis",
            declared_scope="public",
            requested_tier="cheap_cloud",
            prompt_tokens=80_000,
            completion_tokens=16_000,
        )
        savings_report = generate_savings_report(conn, window_days=30)
        savings_report["simulation_note"] = (
            "All cost and savings figures are simulated on synthetic fixture data. "
            "This 9-call interactive showcase trace yields 97.33% simulated savings "
            "($0.0432 routed vs. $1.6166 naive all-cloud), whereas the standalone 3-call "
            "unit-test fixture in tests/test_aegis_gateway.py yields 97.75% simulated savings "
            "($0.0540 routed vs. $2.4000 naive all-cloud)."
        )
        recent_audits = query_audit_events(conn, limit=12)

        # 4. Simulate ProofLedger counterfactual ROI (B2B CompIntel + Markets) & Weekly Proposal
        variants_seed = [
            ("rule_only", "keyword_watcher", 0.0, False, 1.0),
            ("local_model", "gemma4:26b", 0.0, True, 4.0),
            ("cloud_model", "openrouter/cheap", 0.04, True, 3.5),
            ("human", "human-analyst", 0.0, True, 5.0),
        ]
        for variant, model, cost, actionable, hrs in variants_seed:
            for idx in range(5):
                eid = f"demo_ci_{variant}_{idx}"
                is_act = (idx < 2) if variant == "rule_only" else (idx < 4 if actionable else False)
                if variant == "cloud_model":
                    is_act = idx < 2  # illustrate noisy/low-ROI cloud triggering downgrade recommendation
                proofledger.freeze_prediction(
                    domain="competitive_intel",
                    agent_id="analyst-agent",
                    variant=variant,
                    model_name=model,
                    rule_name="competitor_pricing_or_product_shift",
                    subject_id=f"RIVAL{idx}",
                    verdict="confirm",
                    ai_cost_usd=cost,
                    event_id=eid,
                )
                proofledger.record_outcome(
                    event_id=eid,
                    horizon_label="7d",
                    outcome_payload={"actionable": is_act, "analyst_hours_saved": hrs, "baseline_hours_saved": 1.0},
                )

        # Seed noisy rule feedback (>50% noise) to generate synthetic weekly proposal preview
        for idx in range(6):
            eid = f"demo_noise_{idx}"
            proofledger.freeze_prediction(
                domain="competitive_intel",
                agent_id="scout-agent",
                variant="rule_only",
                model_name="keyword_watcher",
                rule_name="broad_press_release_chatter",
                subject_id=f"PRESS{idx}",
                verdict="alert",
                event_id=eid,
            )
            proofledger.record_feedback(
                event_id=eid,
                human_action="rejected_noise" if idx < 4 else "acted",
                useful_flag=(idx >= 4),
            )

        with tempfile.TemporaryDirectory() as prop_tmp:
            weekly_review = proofledger.run_weekly_self_review(
                "competitive_intel",
                prop_tmp,
                noise_threshold_pct=50.0,
                min_feedback_samples=5,
                now_utc=datetime(2026, 12, 6, 23, 0, 0, tzinfo=timezone.utc),
            )
            proposal_markdown = ""
            if weekly_review.get("proposal_path"):
                proposal_markdown = Path(weekly_review["proposal_path"]).read_text(encoding="utf-8")
                proposal_markdown = proposal_markdown.replace(
                    "- **STATUS:** `PENDING_HUMAN_APPROVAL`\n",
                    "- **STATUS:** `PENDING_HUMAN_APPROVAL`\n- **DATASET:** `SIMULATED_ON_SYNTHETIC_DATA` (`$0.00` offline fixture trace)\n",
                ).replace("**66.67%**", "**66.67%** *(simulated on synthetic data)*")

        comp_roi = weekly_review["roi_summary"]

        # Seed Markets synthetic ROI vs SPY baseline
        mkt_seed = [
            ("rule_only", "deterministic", 0.0, 1.1),
            ("local_model", "gemma4:26b", 0.0, 3.4),
            ("cloud_model", "openrouter/cheap", 0.06, 3.6),
            ("human", "human-analyst", 0.0, 4.1),
        ]
        for variant, model, cost, alpha in mkt_seed:
            for idx in range(5):
                eid = f"demo_mkt_{variant}_{idx}"
                proofledger.freeze_prediction(
                    domain="markets",
                    agent_id="analyst-agent",
                    variant=variant,
                    model_name=model,
                    rule_name="value_drawdown_watch",
                    subject_id=f"SYNTH{idx}",
                    verdict="confirm",
                    ai_cost_usd=cost,
                    event_id=eid,
                )
                proofledger.record_outcome(
                    event_id=eid,
                    horizon_label="30d",
                    outcome_payload={
                        "entry_price": 100.0,
                        "exit_price": 100.0 * (1.0 + (2.0 + alpha) / 100.0),
                        "spy_entry_price": 100.0,
                        "spy_exit_price": 102.0,
                        "notional_usd": 10_000.0,
                    },
                )
        mkt_roi = proofledger.evaluate_roi("markets", min_sample_size=5, horizon_label="30d")

        return {
            "meta": {
                "synthetic_only": True,
                "private_data_touched": False,
                "public_hostname": str(config["public_hostname"]),
                "generated_at": "2026-12-06T12:00:00Z",
                "thesis": "After years leading enterprise platforms, I build and govern AI agent fleets.",
            },
            "health": {
                "synthetic_sample": True,
                "status": "healthy (synthetic sandbox)",
                "kill_switches": {
                    "MARKETS_ENABLED": False,
                    "MCP_ENABLED": False,
                    "AEGIS_ENABLED": False,
                    "PROOFLEDGER_ENABLED": False,
                    "INTEL_DESK_ENABLED": False,
                },
                "measured_local_llm_benchmark": {
                    "hardware": "83SE Intel Core Ultra 7 355, 31.52 GB RAM (CPU-only, $0.00)",
                    "primary_model": "gemma4:26b (think=False, format=json)",
                    "cold_latency_sec": 127.31,
                    "warm_latency_sec": [33.28, 38.95],
                    "json_success_rate": "3/3 (100%)",
                    "think_true_timeout_rate": "3/3 timed out at 180s (disabled in production)",
                    "phase_b5_memo_check_sec": 123.11,
                    "phase_b5_schema_keys": "11/11",
                },
                "verified_suite_counts": {
                    "mocked_python_tests": 121,
                    "browser_js_errors": 0,
                    "allowed_public_source_types": sorted(ALLOWED_PUBLIC_SOURCE_TYPES),
                },
            },
            "intel_desk_trace": {
                "synthetic_sample": True,
                "passing_b2b_run": trace_pass,
                "blocked_lookahead_run": trace_lookahead,
                "mcp_call_log": bus.call_log,
            },
            "aegis": {
                "synthetic_sample": True,
                "dlp_block_demo": dlp_blocked,
                "tier_ceiling_block_demo": tier_blocked,
                "savings_report": savings_report,
                "recent_audit_log": recent_audits,
            },
            "proofledger": {
                "synthetic_sample": True,
                "domains": {
                    "competitive_intel": comp_roi,
                    "markets": mkt_roi,
                },
                "weekly_proposal": {
                    "auto_applied": False,
                    "flagged_noisy_rules": weekly_review["flagged_noisy_rules"],
                    "cloud_downgrade_advisories": weekly_review["cloud_downgrade_advisories"],
                    "proposal_markdown": proposal_markdown,
                },
            },
            "charts_and_macro": _build_synthetic_chart_and_macro(),
        }
    finally:
        conn.close()


def export_static_demo_json(output_path: Path | str, *, config_path: Path | str | None = None) -> Path:
    bundle = generate_showcase_bundle(config_path=config_path, env={}, db_path=":memory:")
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(bundle, indent=2) + "\n", encoding="utf-8")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Export isolated synthetic showcase bundle (never reads .env).")
    parser.add_argument("--export", default="", help="Output JSON path (e.g. showcase/site/demo-data.json)")
    parser.add_argument(
        "--check-startup",
        action="store_true",
        help="Fail closed (exit code 2) if runtime directory or environment exposes .env, private DB, or secrets.",
    )
    parser.add_argument("--runtime-dir", default=".", help="Directory checked for visible .env or cortex_private.db files.")
    args = parser.parse_args()
    if args.check_startup:
        try:
            cfg = assert_demo_runtime_isolated(args.runtime_dir, env=os.environ)
        except ShowcaseIsolationError as exc:
            print(f"STARTUP_REFUSED: {exc}", file=sys.stderr)
            return 2
        print(
            json.dumps(
                {
                    "ok": True,
                    "mode": "synthetic_isolated",
                    "public_hostname": cfg.get("public_hostname"),
                }
            )
        )
        return 0
    if args.export:
        target = export_static_demo_json(args.export)
        print(f"Exported synthetic showcase JSON to {target}")
        return 0
    bundle = generate_showcase_bundle(env={}, db_path=":memory:")
    print(json.dumps(bundle["meta"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
