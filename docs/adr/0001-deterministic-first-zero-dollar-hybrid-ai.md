# ADR-0001: Deterministic-First, `$0.00`-Background Hybrid AI (Why We Killed Auto Cloud Escalation)

- **Status:** Final Draft (Verified 2026-12-06)
- **Deciders:** Hitesh Ambulkar (`Hitesh-15/Cortex-AI-search`)

---

## Context & Problem Statement
Enterprise AI automation routinely fails security and FinOps review on two vectors:
1. **Unbounded background cloud spend** when scheduled polling retries LLM calls overnight without hard circuit breakers.
2. **Probabilistic math hallucinations** when language models compute returns, drawdowns, RSI, or financial ratios in prose instead of deterministic code.

Early design explored permitting limited automatic background cloud escalation (`<= 3` OpenRouter escalations/month). For an enterprise-grade local platform holding personal Gmail, local documents, and financial notes, even occasional unassisted background cloud calls create unnecessary financial risk and data-boundary ambiguity.

---

## Decision
1. **Eliminate all automatic background cloud escalation (`$0.00` background invariant):**
   - Scheduled background engines (`MarketsWorker` in `private_assistant/markets/worker.py`, `GmailScheduler`, `AdvisorScheduler`, and default MCP/Intelligence Desk agents in `intel_desk/agents.py`) operate strictly at **`$0.00` cloud spend**.
2. **Compute every quantitative figure in deterministic code before AI runs:**
   - Technical indicators, XBRL accounting ratios, FRED deltas, anti-look-ahead backtests, and ProofLedger ROI metrics run strictly in deterministic Python (`indicators.py`, `sec_edgar.py`, `fred_macro.py`, `backtest.py`, `proofledger/domains.py`).
   - Core evidence tools in `private_assistant/mcp/cortex_mcp.py` return explicit `null` (`None`) with `missing_reason` whenever upstream feeds are absent—never interpolating or guessing numbers.
3. **Restrict cloud models to explicit manual action under hard circuit breakers:**
   - Cloud escalation (`OpenRouter` via `private_assistant/cost_controls.py` or manual `manual_cloud_escalation=True` in `intel_desk/agents.py`) runs ONLY on public data scopes, never personal/vault/holdings data, and enforces per-minute velocity, daily call caps, and hard monthly `$` caps (`check_openrouter_hard_limits`, `AegisGateway` `MONTHLY_BUDGET_EXCEEDED`).
4. **Enforce fail-closed kill switches defaulting to `false`:**
   - Every autonomous subsystem stays off by default (`MARKETS_ENABLED=false`, `MCP_ENABLED=false`, `AEGIS_ENABLED=false`, `PROOFLEDGER_ENABLED=false`, `INTEL_DESK_ENABLED=false` in `private_assistant/config.py` and `.env.example`).

---

## Measured Evidence & Verification
- **Local Production Memo Verification (`2026-12-06`, `$0.00` offline):** Running `synthesize_local_decision_memo` on `gemma4:26b` (`format_json=True`, `think=False`) on local hardware (`83SE`, Intel Core Ultra 7 355, 31.52 GB RAM, Ollama `0.40.20`) produced **`11/11` required structured JSON keys** cleanly in **`123.11s` cold** (`520` compact chars, `fallback_reason=null`), followed by **`33.28s` and `38.95s` warm** across repeated runs in [local-llm.md](../benchmarks/local-llm.md).
- **Aegis Hybrid FinOps Test (`tests/test_aegis_gateway.py`, simulated on synthetic data):** Across `3` allowed synthetic calls (`2` local `$0.00` + `1` `cheap_cloud` `$0.054`) and `1` blocked private-to-cloud leak attempt (`300k` prompt / `60k` completion tokens), simulated spend was **`$0.054`** vs. **`$2.400`** naive all-frontier-cloud baseline (**`$2.346` / `97.75%` savings, simulated on synthetic data**).
- **Regression Verification (`$0.00` mocked):** Verified across `55/55` core backend (`test_req*.py`), `29/29` Markets (`test_markets_*.py`), `9/9` MCP (`test_mcp_*.py`), `12/12` Aegis (`test_aegis_*.py`), `8/8` ProofLedger (`test_proofledger*.py`), and `8/8` Intel Desk (`test_intel_desk*.py`) unit tests (`121/121` passing, `0` JS errors).

---

## Trade-offs & Enterprise Transferability
- **Consequence (+):** Zero surprise overnight cloud bills, provable offline DLP boundary, and `$0.00` full-suite CI testability.
- **Consequence (-):** Background JSON latency depends on local CPU/RAM throughput and requires compact prompts (`<= 1800` chars) with `think=False` to stay fast on 32 GB RAM.
- **Enterprise CAIO Pattern:** Reusable **DLP + FinOps Gate** (implemented cleanly in `aegis/` with zero product-specific imports): deterministic computation first, free local small/MoE models by default, and paid cloud models strictly behind explicit human approval and monthly `$` circuit breakers.
