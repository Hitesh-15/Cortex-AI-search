# A6. Executive Showcase Plan (`lab.ambulkar.com` & 90-Day Rollout)

> **Privacy Boundary:** Personal assistant, Vault, and Tailscale (`*.ts.net` / `100.64.0.0/10`) endpoints remain **100% private**. Every public AI Governance showcase artifact lives in a clean public layer (proposed subdomain: **`lab.ambulkar.com`**) backed strictly by synthetic fixtures and fail-closed startup guards — prepared for review and never deployed without explicit approval (`ai.ambulkar.com` hosts the public Cortex AI Search experience, separate from private Tailscale data).

---

## 1. 90-Day Rollout & Publishing Timeline

| Window | Milestone | Engineering Deliverable | External Showcase Output |
| :--- | :--- | :--- | :--- |
| **Days 1–15** | **Foundation & Blueprint (`Phase A + Phase B`)** | Audited CAIO blueprint, `docs/benchmarks/local-llm.md`, 4 ADR outlines, and `cortex_mcp.py` (`MCP_ENABLED=false`) exposing verified SEC/FRED/Price/Backtest/Vault tools. | Publish **ADR #1** (`Deterministic-First Hybrid AI`) + **ADR #3** (`32 GB Local MoE Benchmarks`) on GitHub & Post #1/#2 on LinkedIn/X. |
| **Days 16–35** | **Control Plane for Agents (`Phase C: Aegis`)** | Reusable `aegis/` policy & FinOps gateway with per-agent YAML policies, scope firewall, append-only audit log, and naive-vs-hybrid savings report. | Publish `AGENT-CONTROL-PLANE.md` control-plane matrix + Post #3 showcasing policy-blocked cloud leakage tests. |
| **Days 36–55** | **Provable ROI (`Phase D: ProofLedger`)** | Domain-agnostic `proofledger/` comparing Rule vs. Local vs. Cloud vs. Human ROI vs. baseline + automated noise-rule proposal generator. | Publish **ADR #2** (`Immutable Counterfactual Attribution`) + Post #4 highlighting weekly noise-pruning proposals. |
| **Days 56–75** | **Autonomous B2B Desk (`Phase E: Intelligence Desk`)** | 4 MCP-connected agents (Scout, Analyst, Red-Team, Self-Review) running primary B2B Competitive Intelligence + secondary Markets workflows at `$0.00` default. | Publish **ADR #4** (`Multi-Agent Engineering With Teeth`) + Post #5 walking through an anonymized B2B competitor dossier caught by Red-Team. |
| **Days 76–90** | **Interactive Public Demo (`Phase F: lab.ambulkar.com`)** | Fail-closed synthetic demo mode + Portfolio Hub page (live interactive Health, Scorecard, Attribution ROI, FinOps Savings, and Charts panels) + human-reviewed deployment plan. | Launch **`lab.ambulkar.com`** (after explicit sign-off) + anchor LinkedIn Featured section, resume links, and 3-minute executive walkthrough video. |

---

## 2. Portfolio Hub Page Outline (`lab.ambulkar.com`)

1. **Above-the-Fold Executive Positioning:**
   - Headline: *"After years leading enterprise platforms, I build and govern AI agent fleets."*
   - Background credibility line: Enterprise platform leadership -> AI governance, deterministic tooling, unit economics, and counterfactual evaluation.
   - Live CTA strip: **Explore Interactive Demo** | **Read Architecture & ADRs** | **View GitHub**.
2. **Interactive System Flywheel Diagram:**
   - Clickable 4-node flow (`Cortex Core MCP` <-> `Aegis Gateway` <-> `Intelligence Desk` <-> `ProofLedger Eval`) showing live sample MCP request/response JSON and policy decisions as visitors click each edge.
3. **Interactive Demo Command Center (Synthetic Data Only):**
   - **Tab 1 — System Health & Local Runtime:** Responsive Glassmorphism dashboard (`/health` layout, synthetic local MoE & quota metrics).
   - **Tab 2 — Aegis Policy & FinOps Simulator:** Toggle `private` vs. `public` payloads to see Aegis block cloud leakage live + compare Naive All-Cloud spend vs. Hybrid Routed savings.
   - **Tab 3 — ProofLedger & Attribution ROI:** Interactive table comparing Rule-Only vs. Local vs. Cloud vs. Human alpha, noise rate, and weekly tuning proposal output.
   - **Tab 4 — B2B Intelligence Desk Trace + Market Chart:** Step-by-step trace (Scout -> Analyst -> Red-Team -> ProofLedger) alongside on-demand interactive canvas chart with signal markers.
4. **4 One-Page Architecture Decision Records (ADRs):**
   - Clean reader cards linking directly to the finalized ADRs in `docs/adr/`.

---

## 3. Milestone Social Posts (LinkedIn / X — Strictly Verified Numbers Only)

1. **Post 1 (Phase A Benchmark / ADR #3):** *"What happens when you run a 25.2B MoE vs. 11.9B dense model vs. 20.9B MoE on a 32 GB CPU laptop?"* Share exact verified numbers from `docs/benchmarks/local-llm.md` (how turning off default hidden thinking cut JSON memo latency dramatically at `$0.00`).
2. **Post 2 (Phase B — Cortex Core MCP):** *"Rule #1 for enterprise AI: never let an LLM guess a number code can compute."* Walk through `cortex_mcp.py` returning typed `{source, as_of, confidence}` + `null` instead of hallucinating missing SEC/FRED metrics.
3. **Post 3 (Phase C — Aegis):** *"AI Agent Governance Is Control-Plane Engineering With Better Guardrails."* Show the 8-row control-plane table in `AGENT-CONTROL-PLANE.md` (enrollment, identity, DLP policy, kill switches, allowlists, FinOps caps) and how a real `DENY` audit log prevents PII leakage.
4. **Post 4 (Phase D — ProofLedger):** *"Ending AI Theater in 2026: If a paid frontier model doesn't beat your simple rule + local model on ROI per AI dollar, downgrade it automatically (with a human-approved PR)."*
5. **Post 5 (Phase E/F — B2B Intelligence Desk + `lab.ambulkar.com`):** *"How 4 MCP-connected agents (Scout, Analyst, Red-Team, Self-Review) produce B2B competitive intelligence with look-ahead checks and immutable ROI tracking — live sandbox link in comments."*

---

## 4. Adoption & Governance Metrics to Track

| Metric | Definition | Target Source | Executive Signal |
| :--- | :--- | :--- | :--- |
| **`active_users`** | Distinct invite-allowlisted operator accounts actively querying or reviewing outputs over trailing 30d | SQLite `users` + `action_log` (personal) / synthetic telemetry demo (public) | Proves multi-user isolation and real adoption beyond author-only testing. |
| **`weekly_uses`** | Weekly count of completed research queries, scheduled Markets scans, Vault queries, and Scorecard evaluations | `action_log` + `markets_heartbeats` | Measures real daily operational habit vs. one-off demos. |
| **`time_saved`** | Estimated analyst minutes saved per triage/filing/competitor brief (tracked strictly alongside observed baseline durations) | Tagged workflow logs in ProofLedger (labeled clearly as observed vs. estimated) | Translates technical automation into executive unit economics. |
| **`decisions_logged`** | Total frozen decisions in `scorecard_ledger` + `signal_attribution_ledger` + B2B Intel Desk calls | Immutable SQLite attribution tables | Proves long-horizon accountability and measurable sample size (`N`). |
| **`near_misses_caught_by_policy`** | Count of blocked unsafe requests (`403 PERSONAL_DATA_CLOUD_BLOCKED`, unallowlisted outbound URLs, exceeded spend/rate caps, Red-Team rejections, stale/non-`P` Form 4 filters) | `action_log` (`blocked`/`denied`) + Aegis audit log + Red-Team logs | **Board-level proof:** quantifies real risk avoided before incidents happen. |
