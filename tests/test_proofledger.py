"""Synthetic ledger fixture tests for ProofLedger evaluation & ROI engine (Phase D, $0.00)."""

from __future__ import annotations

import ast
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from private_assistant.config import AppConfig
from proofledger import (
    CompetitiveIntelDomainPlugin,
    DomainValidationError,
    MarketsDomainPlugin,
    ProofLedgerEngine,
    VALID_VARIANTS,
    freeze_prediction,
    get_prediction,
)


PROOFLEDGER_DIR = Path(__file__).resolve().parent.parent / "proofledger"


def _seed_markets_fixture(conn: sqlite3.Connection, engine: ProofLedgerEngine, cloud_alpha_delta_pct: float = -1.0) -> None:
    """
    Seed a synthetic 4-variant markets fixture (6 events each):
    - rule_only: +1.0% alpha vs SPY ($100 value per event on $10k notional, $0.00 cost)
    - local_model: +3.0% alpha vs SPY ($300 value per event, $0.00 cost)
    - cloud_model: +(1.0 + cloud_alpha_delta_pct)% alpha vs SPY at $50/call AI spend (for clear ROI math)
    - human: +4.0% alpha vs SPY ($400 value per event, $0.00 AI cost)
    """
    cases = [
        ("rule_only", "deterministic", 0.0, 1.0),
        ("local_model", "gemma4:26b", 0.0, 3.0),
        ("cloud_model", "openrouter/frontier", 50.0, 1.0 + cloud_alpha_delta_pct),
        ("human", "human-analyst", 0.0, 4.0),
    ]
    for variant, model_name, cost, target_alpha_pct in cases:
        for idx in range(6):
            eid = f"mkt_{variant}_{idx}"
            created = f"2026-11-0{idx + 1}T15:00:00Z"
            fr = engine.freeze_prediction(
                domain="markets",
                agent_id="intel-agent",
                variant=variant,
                model_name=model_name,
                rule_name="value_drawdown_watch",
                subject_id=f"SYM{idx}",
                verdict="confirm",
                thesis_payload={"sample": idx},
                ai_cost_usd=cost,
                created_at=created,
                event_id=eid,
            )
            assert fr["ok"], fr
            # SPY +2.0% (100 -> 102); asset = 100 -> 100 * (1 + (2 + target_alpha_pct)/100)
            exit_px = 100.0 * (1.0 + ((2.0 + target_alpha_pct) / 100.0))
            oc = engine.record_outcome(
                event_id=eid,
                horizon_label="30d",
                outcome_payload={
                    "entry_price": 100.0,
                    "exit_price": exit_px,
                    "spy_entry_price": 100.0,
                    "spy_exit_price": 102.0,
                    "notional_usd": 10_000.0,
                },
                evaluated_at="2026-12-05T18:00:00Z",
            )
            assert oc["ok"], oc


class ProofLedgerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "proofledger_test.db"
        # Intentionally leave row_factory unset (raw tuple mode) to test compatibility
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)

    def tearDown(self) -> None:
        self.conn.close()
        self.tmp.cleanup()

    def test_proofledger_has_zero_cortex_imports(self) -> None:
        py_files = sorted(PROOFLEDGER_DIR.glob("*.py"))
        self.assertGreaterEqual(len(py_files), 5)
        for path in py_files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".", 1)[0]
                        self.assertNotIn(top, ("private_assistant", "cortex_server", "aegis", "mcp"), f"{path.name} imported {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    mod = (node.module or "").split(".", 1)[0]
                    self.assertNotIn(mod, ("private_assistant", "cortex_server", "aegis", "mcp"), f"{path.name} imported {node.module}")

    def test_proofledger_disabled_by_default_and_blocks_operations(self) -> None:
        self.assertFalse(AppConfig().proofledger_enabled)
        env_path = Path(self.tmp.name) / ".env.blank"
        env_path.write_text("# blank\n", encoding="utf-8")
        with patch.dict(os.environ, {}, clear=True):
            loaded = AppConfig.from_env(env_path=env_path)
            self.assertFalse(loaded.proofledger_enabled)
            engine = ProofLedgerEngine(self.conn)
            self.assertFalse(engine.enabled)

        res = engine.freeze_prediction(
            domain="markets",
            agent_id="scout-agent",
            variant="rule_only",
            model_name="deterministic",
            rule_name="value_drawdown_watch",
            subject_id="MU",
            verdict="buy_watch",
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["code"], "PROOFLEDGER_DISABLED")
        self.assertEqual(engine.record_outcome(event_id="x", horizon_label="30d", outcome_payload={})["code"], "PROOFLEDGER_DISABLED")
        self.assertEqual(engine.record_feedback(event_id="x", human_action="acted", useful_flag=True)["code"], "PROOFLEDGER_DISABLED")
        self.assertEqual(engine.evaluate_roi("markets")["code"], "PROOFLEDGER_DISABLED")
        self.assertEqual(engine.run_weekly_self_review("markets", self.tmp.name)["code"], "PROOFLEDGER_DISABLED")
        count = self.conn.execute("SELECT COUNT(*) FROM proof_predictions").fetchone()[0]
        self.assertEqual(count, 0)

    def test_immutability_triggers_forbid_update_and_delete(self) -> None:
        engine = ProofLedgerEngine(self.conn, enabled=True)
        fr = engine.freeze_prediction(
            domain="markets",
            agent_id="scout-agent",
            variant="local_model",
            model_name="gemma4:26b",
            rule_name="value_drawdown_watch",
            subject_id="NVDA",
            verdict="wait",
            ai_cost_usd=0.0,
            event_id="evt_immutable_1",
        )
        self.assertTrue(fr["ok"])
        oc = engine.record_outcome(
            event_id="evt_immutable_1",
            horizon_label="30d",
            outcome_payload={"entry_price": 100.0, "exit_price": 110.0, "spy_entry_price": 100.0, "spy_exit_price": 103.0},
        )
        self.assertTrue(oc["ok"])

        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("UPDATE proof_predictions SET verdict = 'confirm' WHERE event_id = 'evt_immutable_1'")
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("DELETE FROM proof_predictions WHERE event_id = 'evt_immutable_1'")
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("UPDATE proof_outcomes SET value_usd = 99999.0 WHERE event_id = 'evt_immutable_1'")
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("DELETE FROM proof_outcomes WHERE event_id = 'evt_immutable_1'")

        # Feedback goes to separate table without mutating frozen prediction
        fb = engine.record_feedback(event_id="evt_immutable_1", human_action="acted", useful_flag=True)
        self.assertTrue(fb["ok"])
        self.assertEqual(get_prediction(self.conn, "evt_immutable_1")["verdict"], "wait")

    def test_markets_plugin_spy_baseline_and_incremental_roi_per_ai_dollar(self) -> None:
        engine = ProofLedgerEngine(self.conn, enabled=True)
        # Seed fixture where cloud_model beats rule_only by +2.0% alpha ($200 incremental/event vs $50 cost = 4.0x ROI/$)
        _seed_markets_fixture(self.conn, engine, cloud_alpha_delta_pct=2.0)

        roi = engine.evaluate_roi("markets", min_sample_size=5)
        self.assertTrue(roi["ok"])
        self.assertEqual(roi["total_predictions"], 24)
        for v in VALID_VARIANTS:
            self.assertEqual(roi["variants"][v]["evaluated_count"], 6)
            self.assertEqual(roi["variants"][v]["sample_status"], "sufficient")

        self.assertAlmostEqual(roi["variants"]["rule_only"]["avg_lift_over_baseline"], 1.0, places=3)
        self.assertAlmostEqual(roi["variants"]["local_model"]["avg_lift_over_baseline"], 3.0, places=3)
        self.assertEqual(roi["variants"]["local_model"]["total_ai_cost_usd"], 0.0)
        self.assertAlmostEqual(roi["variants"]["cloud_model"]["avg_lift_over_baseline"], 3.0, places=3)
        self.assertEqual(roi["variants"]["cloud_model"]["total_ai_cost_usd"], 300.0)
        self.assertAlmostEqual(roi["variants"]["human"]["avg_lift_over_baseline"], 4.0, places=3)

        cf_local = roi["counterfactual_vs_rule"]["local_model"]
        self.assertAlmostEqual(cf_local["incremental_lift_vs_rule"], 2.0, places=3)
        self.assertIsNone(cf_local["incremental_roi_per_ai_dollar"])
        self.assertEqual(cf_local["recommendation"], "keep_local_default")

        cf_cloud = roi["counterfactual_vs_rule"]["cloud_model"]
        self.assertAlmostEqual(cf_cloud["incremental_lift_vs_rule"], 2.0, places=3)
        self.assertAlmostEqual(cf_cloud["total_incremental_value_usd"], 1200.0, places=2)
        self.assertAlmostEqual(cf_cloud["incremental_roi_per_ai_dollar"], 4.0, places=3)
        self.assertEqual(cf_cloud["recommendation"], "keep_manual_cloud_escalation")

    def test_competitive_intel_plugin_baseline_and_roi(self) -> None:
        engine = ProofLedgerEngine(self.conn, enabled=True)
        # Seed 5 rule_only (2 actionable = 40% avg precision matching baseline -> 0pp avg lift)
        for idx in range(5):
            eid = f"ci_rule_{idx}"
            actionable = idx < 2
            engine.freeze_prediction(
                domain="competitive_intel",
                agent_id="scout-agent",
                variant="rule_only",
                model_name="keyword_watcher",
                rule_name="competitor_pricing_change",
                subject_id=f"RIVAL{idx}",
                verdict="alert",
                ai_cost_usd=0.0,
                event_id=eid,
            )
            engine.record_outcome(
                event_id=eid,
                horizon_label="7d",
                outcome_payload={"actionable": actionable, "analyst_hours_saved": 1.0, "baseline_hours_saved": 1.0},
            )

        # Seed 5 local_model (4 actionable = 80% precision -> +40pp avg lift, 3 net hrs saved = $300 value each at $0 cost)
        for idx in range(5):
            eid = f"ci_local_{idx}"
            actionable = idx < 4
            engine.freeze_prediction(
                domain="competitive_intel",
                agent_id="analyst-agent",
                variant="local_model",
                model_name="gemma4:26b",
                rule_name="competitor_pricing_change",
                subject_id=f"RIVAL{idx}",
                verdict="confirm",
                ai_cost_usd=0.0,
                event_id=eid,
            )
            engine.record_outcome(
                event_id=eid,
                horizon_label="7d",
                outcome_payload={"actionable": actionable, "analyst_hours_saved": 4.0, "baseline_hours_saved": 1.0},
            )

        # Seed 2 cloud_model below min_sample_size=5 -> insufficient_sample
        for idx in range(2):
            eid = f"ci_cloud_{idx}"
            engine.freeze_prediction(
                domain="competitive_intel",
                agent_id="analyst-agent",
                variant="cloud_model",
                model_name="openrouter/cheap",
                rule_name="competitor_pricing_change",
                subject_id=f"CLD{idx}",
                verdict="confirm",
                ai_cost_usd=0.05,
                event_id=eid,
            )
            engine.record_outcome(
                event_id=eid,
                horizon_label="7d",
                outcome_payload={"actionable": True, "analyst_hours_saved": 3.0, "baseline_hours_saved": 1.0},
            )

        roi = engine.evaluate_roi("competitive_intel", min_sample_size=5)
        self.assertAlmostEqual(roi["variants"]["rule_only"]["avg_lift_over_baseline"], 0.0, places=2)
        self.assertAlmostEqual(roi["variants"]["local_model"]["avg_lift_over_baseline"], 40.0, places=2)
        self.assertAlmostEqual(roi["counterfactual_vs_rule"]["local_model"]["incremental_lift_vs_rule"], 40.0, places=2)
        self.assertAlmostEqual(roi["variants"]["local_model"]["total_value_usd"], 1200.0, places=2)
        self.assertEqual(roi["variants"]["cloud_model"]["sample_status"], "insufficient_sample")
        self.assertEqual(roi["counterfactual_vs_rule"]["cloud_model"]["recommendation"], "collect_more_samples")

    def test_weekly_self_review_flags_over_50pct_noise_and_writes_proposal_only(self) -> None:
        engine = ProofLedgerEngine(self.conn, enabled=True)
        # Seed negative cloud ROI (-0.5% alpha vs rule +1.0%) -> triggers cloud downgrade advisory too
        _seed_markets_fixture(self.conn, engine, cloud_alpha_delta_pct=-1.5)

        # Noisy rule: 4 of 6 noise (66.7% > 50%, meets min_feedback_samples=5) -> MUST flag
        for idx in range(6):
            eid = f"noisy_{idx}"
            engine.freeze_prediction(
                domain="markets",
                agent_id="scout-agent",
                variant="rule_only",
                model_name="deterministic",
                rule_name="noisy_volume_spike",
                subject_id=f"N{idx}",
                verdict="buy_watch",
                event_id=eid,
            )
            engine.record_feedback(
                event_id=eid,
                human_action="rejected_noise" if idx < 4 else "acted",
                useful_flag=False if idx < 4 else True,
            )

        # Low-noise rule: 1 of 6 noise (16.7% <= 50%) -> MUST NOT flag
        for idx in range(6):
            eid = f"clean_{idx}"
            engine.freeze_prediction(
                domain="markets",
                agent_id="scout-agent",
                variant="rule_only",
                model_name="deterministic",
                rule_name="clean_insider_cluster",
                subject_id=f"C{idx}",
                verdict="buy_watch",
                event_id=eid,
            )
            engine.record_feedback(
                event_id=eid,
                human_action="rejected_noise" if idx == 0 else "acted",
                useful_flag=False if idx == 0 else True,
            )

        # Exact 50.0% noise boundary rule: 3 of 6 noise (50.0% is NOT > 50.0%) -> MUST NOT flag
        for idx in range(6):
            eid = f"half_{idx}"
            engine.freeze_prediction(
                domain="markets",
                agent_id="scout-agent",
                variant="rule_only",
                model_name="deterministic",
                rule_name="exact_half_noise_rule",
                subject_id=f"H{idx}",
                verdict="buy_watch",
                event_id=eid,
            )
            engine.record_feedback(
                event_id=eid,
                human_action="rejected_noise" if idx < 3 else "acted",
                useful_flag=False if idx < 3 else True,
            )

        # Small-N noisy rule: 2 of 2 noise (100% > 50%, but < min_feedback_samples=5) -> MUST NOT flag
        for idx in range(2):
            eid = f"smalln_{idx}"
            engine.freeze_prediction(
                domain="markets",
                agent_id="scout-agent",
                variant="rule_only",
                model_name="deterministic",
                rule_name="small_sample_rule",
                subject_id=f"S{idx}",
                verdict="buy_watch",
                event_id=eid,
            )
            engine.record_feedback(event_id=eid, human_action="rejected_noise", useful_flag=False)

        before_pred_count = self.conn.execute("SELECT COUNT(*) FROM proof_predictions").fetchone()[0]
        proposals_dir = Path(self.tmp.name) / "proposals"
        review = engine.run_weekly_self_review(
            "markets",
            proposals_dir,
            noise_threshold_pct=50.0,
            min_feedback_samples=5,
            now_utc=datetime(2026, 12, 6, 23, 0, 0, tzinfo=timezone.utc),
        )
        self.assertTrue(review["ok"])
        self.assertFalse(review["auto_applied"])
        self.assertTrue(review["proposal_written"])

        flagged_names = [r["rule_name"] for r in review["flagged_noisy_rules"]]
        self.assertEqual(flagged_names, ["noisy_volume_spike"])
        self.assertEqual(len(review["cloud_downgrade_advisories"]), 1)
        self.assertEqual(review["cloud_downgrade_advisories"][0]["variant"], "cloud_model")

        prop_path = Path(review["proposal_path"])
        self.assertTrue(prop_path.exists())
        text = prop_path.read_text(encoding="utf-8")
        self.assertIn("PENDING_HUMAN_APPROVAL", text)
        self.assertIn("AUTO_APPLIED:** `FALSE`", text)
        self.assertIn("noisy_volume_spike", text)
        self.assertIn("66.67%", text)
        self.assertIn("Downgrade `model_tier` to `local`", text)
        self.assertNotIn("clean_insider_cluster", text)
        self.assertNotIn("exact_half_noise_rule", text)
        self.assertNotIn("small_sample_rule", text)

        # Weekly review must never mutate ledger rows or thresholds
        after_pred_count = self.conn.execute("SELECT COUNT(*) FROM proof_predictions").fetchone()[0]
        self.assertEqual(before_pred_count, after_pred_count)

    def test_empty_ledger_and_validation_guards(self) -> None:
        engine = ProofLedgerEngine(self.conn, enabled=True)
        empty_roi = engine.evaluate_roi("markets")
        self.assertTrue(empty_roi["ok"])
        self.assertEqual(empty_roi["total_predictions"], 0)
        self.assertIsNone(empty_roi["variants"]["rule_only"]["avg_lift_over_baseline"])
        self.assertEqual(empty_roi["counterfactual_vs_rule"]["cloud_model"]["recommendation"], "collect_more_samples")

        self.assertEqual(engine.evaluate_roi("unknown_domain")["code"], "UNKNOWN_DOMAIN")
        self.assertEqual(engine.record_feedback(event_id="missing_evt", human_action="acted", useful_flag=True)["code"], "NOT_FOUND")

        with self.assertRaises(ValueError):
            freeze_prediction(
                self.conn,
                domain="markets",
                agent_id="a",
                variant="local_model",
                model_name="gemma4:26b",
                rule_name="r",
                subject_id="MU",
                baseline_id="SPY",
                verdict="wait",
                ai_cost_usd=1.25,  # local_model must stay $0.00
            )
        with self.assertRaises(ValueError):
            freeze_prediction(
                self.conn,
                domain="markets",
                agent_id="a",
                variant="cloud_model",
                model_name="openrouter/cheap",
                rule_name="r",
                subject_id="MU",
                baseline_id="SPY",
                verdict="wait",
                ai_cost_usd=-0.5,  # negative AI cost must be rejected
            )
        with self.assertRaises(DomainValidationError):
            MarketsDomainPlugin().score_outcome({}, {"entry_price": 0.0, "exit_price": 100.0, "spy_entry_price": 100.0, "spy_exit_price": 100.0})
        with self.assertRaises(DomainValidationError):
            MarketsDomainPlugin().score_outcome({}, {"entry_price": 100.0, "exit_price": 105.0, "spy_entry_price": 100.0, "spy_exit_price": 101.0, "notional_usd": 0.0})
        with self.assertRaises(DomainValidationError):
            MarketsDomainPlugin().score_outcome({}, {"entry_price": float("nan"), "exit_price": 105.0, "spy_entry_price": 100.0, "spy_exit_price": 101.0})
        with self.assertRaises(DomainValidationError):
            CompetitiveIntelDomainPlugin().score_outcome({}, {"analyst_hours_saved": 2.0})
        with self.assertRaises(DomainValidationError):
            CompetitiveIntelDomainPlugin().score_outcome({}, {"actionable": True, "analyst_hourly_rate_usd": 0.0})

    def test_multi_outcome_and_multi_feedback_deduplication_and_row_factory(self) -> None:
        self.conn.row_factory = sqlite3.Row
        engine = ProofLedgerEngine(self.conn, enabled=True)

        # 3 predictions x 2 horizons each -> MUST NOT exceed min_sample_size=5 via outcome fanout!
        for idx in range(3):
            eid = f"fan_{idx}"
            engine.freeze_prediction(
                domain="markets",
                agent_id="analyst-agent",
                variant="cloud_model",
                model_name="openrouter/cheap",
                rule_name="multi_horizon_rule",
                subject_id=f"FH{idx}",
                verdict="confirm",
                ai_cost_usd=10.0,
                event_id=eid,
            )
            # 7d outcome (+1% alpha = $100) then later 30d outcome (+4% alpha = $400)
            engine.record_outcome(
                event_id=eid,
                horizon_label="7d",
                outcome_payload={"entry_price": 100.0, "exit_price": 101.0, "spy_entry_price": 100.0, "spy_exit_price": 100.0, "notional_usd": 10_000.0},
                evaluated_at="2026-12-01T12:00:00Z",
            )
            engine.record_outcome(
                event_id=eid,
                horizon_label="30d",
                outcome_payload={"entry_price": 100.0, "exit_price": 104.0, "spy_entry_price": 100.0, "spy_exit_price": 100.0, "notional_usd": 10_000.0},
                evaluated_at="2026-12-06T12:00:00Z",
            )
            # Initial noise feedback corrected later by useful feedback -> latest wins (1 per event)
            engine.record_feedback(
                event_id=eid,
                human_action="rejected_noise",
                useful_flag=False,
                recorded_at="2026-12-01T13:00:00Z",
            )
            engine.record_feedback(
                event_id=eid,
                human_action="acted",
                useful_flag=True,
                recorded_at="2026-12-06T13:00:00Z",
            )

        roi_latest = engine.evaluate_roi("markets", min_sample_size=5)
        st = roi_latest["variants"]["cloud_model"]
        self.assertEqual(st["evaluated_count"], 3)
        self.assertEqual(st["sample_status"], "insufficient_sample")
        self.assertAlmostEqual(st["total_value_usd"], 1200.0, places=2)  # 3 x $400 (30d latest), not $1500
        self.assertEqual(st["feedback_count"], 3)
        self.assertEqual(st["noise_rate_pct"], 0.0)

        roi_7d = engine.evaluate_roi("markets", min_sample_size=5, horizon_label="7d")
        self.assertEqual(roi_7d["horizon_label"], "7d")
        self.assertEqual(roi_7d["variants"]["cloud_model"]["evaluated_count"], 3)
        self.assertAlmostEqual(roi_7d["variants"]["cloud_model"]["total_value_usd"], 300.0, places=2)


if __name__ == "__main__":
    unittest.main()
