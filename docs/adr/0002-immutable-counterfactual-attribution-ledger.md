# ADR-0002: Immutable Counterfactual Attribution Ledger That Proves Whether AI Beats the Baseline

- **Status:** Outline (Phase A Draft)
- **Context & Problem Statement**
  - Most enterprise AI deployments suffer from "AI theater": dashboards report token volume or vanity satisfaction instead of **incremental economic lift over a deterministic rule or baseline**.
  - Without append-only frozen records, hindsight bias silently drops bad calls and cherry-picks winners.
- **Decision**
  - Record every trigger decision (`scorecard_ledger` and `signal_attribution_ledger`) with frozen market price, benchmark baseline (`SPY`), evidence snapshot JSON, deterministic rule verdict, local AI verdict/model, manual cloud verdict/cost (null on `$0.00` runs), `rule_version`, and `prompt_version`.
  - Enforce database-level immutability using SQLite `BEFORE UPDATE` and `BEFORE DELETE` `ABORT` triggers (`private_assistant/db.py`).
  - Isolate mutable post-event triage (`acted`, `monitoring`, `ignored`, `rejected_noise`) and 30/90/180-day outcomes into separate joined tables (`signal_human_feedback`, `signal_attribution_evaluations`).
- **Counterfactual Evaluation Loop**
  - Automatically score **4 variants** side-by-side against the baseline (`SPY` for markets; defined signal precision / hours saved for B2B comp intel in ProofLedger):
    1. Deterministic Rule-Only
    2. Rule + Local Model Confirm
    3. Local Model Veto accuracy
    4. Manual Cloud Escalation (tracking `cloud_cost_usd` for incremental ROI per AI dollar)
  - Weekly Sunday 6:00 PM ET Self-Review (`run_weekly_self_review`) ranks high-noise rules (`noise_rate >= 50%` or negative alpha) and emits human-reviewable tuning proposals — never self-mutating production thresholds.
- **Anti-Look-Ahead Guarantees**
  - SEC XBRL queries strictly filter `filed <= evaluation_date` (`sec_edgar.py`, verified in `test_markets_04` and `test_markets_06`), ensuring backtests and live evaluations cannot leak future filings into past signals.
- **Enterprise Transferability (CAIO Signal)**
  - Generalizes directly into `proofledger/` (`Phase D`) to prove ROI—or kill wasteful paid model usage—across B2B competitive intel, underwriting, lead scoring, and support workflows.
