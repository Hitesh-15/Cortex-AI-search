# A2. Cortex AI Operating System — Four Connected MCP Systems

> **Core Thesis:** *"After years leading enterprise platforms, I build and govern AI agent fleets."*  
> Managing enterprise AI agents mirrors enterprise control-plane governance: enrollment, cryptographic identity, policy profiles, compliance gates, spend caps, remote kill switches, and immutable audit trails applied to autonomous software agents.

---

## System Topology & MCP Data Flow

```mermaid
flowchart LR
    S1["1. Cortex Core MCP\n(Deterministic Evidence Engine:\nSEC, FRED, Prices, Backtest, Vault)"]
    S2["2. Aegis Policy & Spend MCP\n(Agent Control Plane:\nEnrollment, Scope Gate, Budget Caps, Kill Switch)"]
    S3["3. ProofLedger Eval MCP\n(Immutable Attribution:\nRule vs Local vs Cloud vs Human ROI)"]
    S4["4. Intelligence Desk\n(Scout -> Analyst -> Red-Team -> Self-Review\nPrimary: B2B Comp Intel | Secondary: Markets)"]

    S1 -->|"1 feeds verified metrics & evidence"| S4
    S2 -->|"2 governs outbound calls, models & spend"| S1
    S2 -->|"2 governs all LLM & web calls"| S4
    S4 -->|"4 freezes reviewed calls & costs"| S3
    S3 -->|"3 scores rules vs baseline -> tunes thresholds"| S1
    S3 -->|"3 flags low-ROI AI spend -> downgrades tier"| S2
```

---

## 1. Cortex Core MCP (`private_assistant/mcp/cortex_mcp.py` — Phase B)

- **Purpose:** Deterministic evidence and quantitative computation runtime. Code computes every price return, indicator, XBRL ratio, and backtest; LLMs never guess numbers or cite unverified filings.
- **Typed MCP Tools** *(all return `{ok, data, source, as_of, confidence, missing_reason}`; missing values return `null` with explicit reason)*:
  - `get_health()`: Inputs none -> Outputs system component readiness, Ollama model list, SQLite WAL status, Markets quota & kill-switch state.
  - `get_verified_snapshot(ticker)`: Inputs `ticker: str` -> Outputs EoD prices, SMA/RSI/ATR/Bollinger/drawdown metrics, SEC EDGAR fundamentals (`filed_date` capped), and FRED macro snapshot with exact `source` and `as_of`.
  - `get_markets_digest(date)`: Inputs `date: str (YYYY-MM-DD, ET)` -> Outputs daily scanned symbols, triggered events, and alert routing breakdown (`discord` vs. `digest` vs. `suppressed`).
  - `run_backtest(rule, ticker, start, end)`: Inputs `rule`, `ticker`, `start`, `end` -> Outputs historical win rate, avg alpha vs. `SPY`, max drawdown, and signal timestamps enforced strictly against `filed <= eval_date`.
  - `query_local_vault(query)`: Inputs `query: str` -> Outputs cited snippets from local Vault documents (`[file — page/section]`) via offline Ollama. **Local-only:** hard-refuses execution if caller/transport is non-local.
- **Data It May Touch:** Public U.S. government APIs (`data.sec.gov`, `api.stlouisfed.org`), personal-research price feeds (`stooq.com`, `query1.finance.yahoo.com`), local SQLite (`data/cortex_private.db`), and local Vault files (`~/Documents/Cortex-Vault`) strictly via `query_local_vault`.
- **Policy It Obeys:** Disabled by default (`MCP_ENABLED=false`), outbound URLs validated by `OutboundGuard`, bounded call caps (`40/run`, `300/day`), `query_local_vault` blocks non-local callers and sets `allow_cloud_fallback=False`.

### What an enterprise would reuse
- A read-only, citation-locked **Quantitative Truth Layer** that stops customer-facing or internal copilots from hallucinating KPIs, financial filings, or RAG citations, with deterministic `null` handling when data is incomplete.

---

## 2. Aegis Policy & Spend Gateway (`aegis/` — Phase C)

- **Purpose:** "Policy Control Plane for Agents" — central policy enforcement, data-classification firewall, model router, and FinOps circuit breaker governing every agent across all domains.
- **Typed MCP Tools:**
  - `enroll_agent(agent_id, policy_path)`: Registers an agent identity against a declarative `aegis/policies/*.yaml` profile.
  - `authorize_call(agent_id, tool_name, payload_meta, estimated_cost_usd)`: Classifies data sensitivity (`private`/`regulated` vs. `public`), checks allowlisted tools, verifies remaining budget & rate limits, checks agent kill switch, and returns `{allowed, routed_model_tier, reason, audit_id}`.
  - `log_execution_event(audit_id, actual_cost_usd, tokens, status)`: Appends immutable execution & cost record to the audit log.
  - `get_savings_report(window_days)`: Compares logged actual hybrid-routed spend against counterfactual naive all-frontier-cloud cost using logged audit calls (simulated on synthetic fixture data in offline tests/demos).
- **Data It May Touch:** Declarative policy YAML files (`aegis/policies/*.yaml`), redacted request metadata (classifications, token counts, costs), and its append-only audit log SQLite table. Never stores raw PII or secrets.
- **Policy It Obeys:** Fail-closed by default (`AEGIS_ENABLED=false`, per-agent `kill_switch: true` unless explicitly enabled). Private payloads can never route off-machine; unknown tools/domains default-deny.

### What an enterprise would reuse
- A lightweight, drop-in **AI DLP & FinOps Proxy** that gives CISOs cryptographic/policy guarantees against PII leakage and gives CFOs hard per-team dollar circuit breakers with proven hybrid cost savings.

---

## 3. ProofLedger Evaluation & ROI Engine (`proofledger/` — Phase D)

- **Purpose:** Counterfactual accountability engine proving whether AI models add real measurable lift over simple rules and domain baselines — and proposing concrete downgrades/pruning when AI spend stops paying off.
- **Typed MCP Tools:**
  - `freeze_prediction(domain, agent_id, model_tier, rule_name, baseline_id, thesis_payload, ai_cost_usd)`: Appends an immutable record protected by DB `ABORT` triggers on `UPDATE`/`DELETE`.
  - `record_feedback(event_id, human_action, useful_flag)`: Stores human triage (`acted`, `monitoring`, `ignored`, `rejected_noise`) separately without mutating frozen predictions.
  - `evaluate_roi(domain, window_days)`: Scores Rule-Only vs. Local Model vs. Cloud Model vs. Human against the domain baseline (`SPY` for markets; signal precision & analyst-hours saved for B2B comp intel) and computes **incremental lift per AI dollar**.
  - `generate_tuning_proposal(domain)`: Weekly job that flags rules with `noise_rate > 50%` or negative incremental ROI and writes a human-reviewable proposal file (never auto-merges or auto-mutates thresholds).
- **Data It May Touch:** Domain-neutral evaluation ledgers, objective baseline snapshots, human feedback rows, and logged Aegis spend totals.
- **Policy It Obeys:** Ledger entries are strictly immutable after creation; tuning proposals are output artifacts only and require human sign-off.

### What an enterprise would reuse
- An **Anti-"AI Theater" CFO Audit Engine** that separates genuine AI lift from expensive noise across any workflow (underwriting, lead scoring, support triage, market research) before scaling rollout budgets.

---

## 4. Intelligence Desk (`intel_desk/` — Phase E)

- **Purpose:** Autonomous 4-agent workflow executing end-to-end intelligence gathering, memo synthesis, adversarial checking, and self-review strictly over MCP tools with zero direct DB access.
- **Primary Domain:** **B2B Competitive Intelligence** (public SEC 10-K/8-K/S-1 filings, official press releases, public engineering/enterprise job postings, public pricing/product changelogs).  
- **Secondary Domain:** **Markets Research** (reusing Cortex v7.4 deterministic triggers and `SPY` attribution).
- **MCP-Orchestrated Agent Roles:**
  - **Scout Agent:** Calls Cortex Core MCP tools under Aegis policy to detect structured changes (new competitor pricing tier, enterprise job cluster, SEC risk factor delta, or market trigger).
  - **Analyst Agent:** Calls Aegis to route synthesis to local Ollama by default (`think=False` structured JSON) and drafts an executive Decision Memo with concrete citations and invalidation criteria.
  - **Red-Team Agent:** Audits the draft for missing counterevidence, look-ahead bias (`filed_date` check), and fabricated figures; rejects weak drafts or freezes verified calls into ProofLedger MCP.
  - **Self-Review Agent:** Runs weekly via ProofLedger MCP to score past memos against real outcomes and generate threshold/model-routing proposals.
- **Policy It Obeys:** Zero direct filesystem or SQLite imports; every external read & LLM call clears Aegis policy (`INTEL_DESK_ENABLED=false` kill switch by default; cloud escalation manual-only).

### What an enterprise would reuse
- A **Zero-Trust Multi-Agent Analyst Team Blueprint** demonstrating clean separation of duties (Maker -> Checker/Red-Team -> Immutable Ledger) that executives can trust in regulated Strategy, Product, CorpDev, and Competitive Intelligence workflows.
