# ADR-0002: Immutable Counterfactual Attribution Ledger That Proves Whether AI Beats the Baseline

- **Status:** Final Draft (Verified 2026-12-06)
- **Deciders:** Hitesh Ambulkar (`Hitesh-15/Cortex-AI-search`)

---

## Context & Problem Statement
Enterprise AI rollouts frequently degrade into **"AI theater"**: teams count prompts served or positive user vibes without proving whether an LLM delivers incremental economic value over simple deterministic rules or domain baselines. Without immutable prediction freezing before outcomes arrive, hindsight bias silently omits false alarms and cherry-picks winning calls.

---

## Decision
1. **Freeze predictions immediately at trigger/Red-Team time in SQLite WAL:**
   - Domain tables (`scorecard_ledger`, `signal_attribution_ledger` in `private_assistant/db.py`; generalized `proof_predictions` and `proof_outcomes` in `proofledger/ledger.py`) store frozen inputs, baseline ID, verdict, model tier, AI cost, and timestamp.
2. **Enforce database-level immutability via SQLite `ABORT` triggers:**
   - `BEFORE UPDATE` and `BEFORE DELETE` triggers raise `ABORT` on both frozen predictions and scored outcomes (`prevent_proof_predictions_update/delete`, `prevent_proof_outcomes_update/delete`).
   - Post-decision human triage (`acted`, `monitoring`, `ignored`, `rejected_noise`) writes strictly to a separate `proof_human_feedback` / `signal_human_feedback` table.
3. **Evaluate four counterfactual variants side-by-side (`proofledger/roi.py`):**
   - `rule_only` (`$0.00`) vs. `local_model` (`$0.00`) vs. `cloud_model` (`$ai_cost`) vs. `human`, compared against pluggable domain baselines (`SPY` in `MarketsDomainPlugin`; documented `40.0%` keyword baseline & `$100/hr` analyst cost in `CompetitiveIntelDomainPlugin`).
   - Outcomes deduplicate cleanly `1:1` per frozen prediction (or per explicit `horizon_label`) so multi-horizon records never inflate `evaluated_count`, dollar totals, or incremental ROI per AI dollar.
4. **Automate human-only noise pruning proposals (`proofledger/review.py`):**
   - Weekly Self-Review flags rules with **`noise_rate_pct > 50.0%`** (gated by `min_feedback_samples >= 5`) and underperforming paid cloud tiers (`downgrade_cloud_to_local`), emitting a markdown proposal (`PENDING_HUMAN_APPROVAL`, `AUTO_APPLIED: FALSE`). Thresholds and policies never self-mutate without human PR review.

---

## Anti-Look-Ahead Guarantees
- SEC EDGAR XBRL parsing (`private_assistant/markets/sec_edgar.py`) and backtesting (`private_assistant/markets/backtest.py`) enforce `filed_date <= evaluation_date`.
- `RedTeamAgent` (`intel_desk/agents.py`) enforces `evidence_date <= as_of_date` across every signal (`LOOKAHEAD_BIAS_DETECTED`) and requires substantive counterevidence + invalidation triggers before `proofledger.freeze_prediction` may execute.

---

## Measured Verification (`tests/test_proofledger.py` & `tests/test_intel_desk.py`, `$0.00` Synthetic Fixtures)
- **Trigger Immutability Verified:** `UPDATE` and `DELETE` on `proof_predictions` and `proof_outcomes` raise `sqlite3.DatabaseError` in automated tests (`8/8` passing in `0.596s`).
- **Markets Counterfactual Math Verified (`$0.00` synthetic fixtures):** On `6` synthetic events per variant against `SPY`, `+2.0%` incremental alpha over `rule_only` on `$300.0` AI spend yields **`$4.0000` incremental value per `$1.00` AI spend (simulated on synthetic data)**; `-1.5%` incremental alpha cleanly emits a `downgrade_cloud_to_local` governance advisory.
- **Competitive Intel & Proposal Gate Verified (`$0.00` synthetic fixtures):** Local model (`80%` actionable vs. `40%` baseline = `+40.0pp` lift, `$1,200.0` net analyst value at `$0.00` spend, simulated on synthetic data); noisy rule at **`66.67%` noise (simulated on synthetic data, `4/6`)** triggers `proposal-<domain>-<date>.md`, while `50.0%` exact boundary (`3/6`), `16.67%` (`1/6`), and low-N (`2/2 < 5`) do not trigger false alarms.
- **MCP Look-Ahead Rejection Verified:** Future-dated 10-K (`2026-12-20` vs. `as_of_date = 2026-12-06`) was rejected by Red-Team with `0` predictions written to SQLite (`tests/test_intel_desk.py`, `8/8` passing in `0.529s`).

---

## Enterprise Transferability
Directly reusable across enterprise credit underwriting, B2B sales lead scoring, support ticket escalation, and market intelligence: teams gain a verifiable counterfactual audit trail proving where paid models outperform `$0` heuristics + local models—and cleanly shut off wasteful cloud spend where they do not.
