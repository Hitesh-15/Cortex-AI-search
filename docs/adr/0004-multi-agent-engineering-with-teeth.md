# ADR-0004: Multi-Agent Engineering With Teeth (Planner, Builder, Reviewer, Spend Auditor)

- **Status:** Final Draft (Verified 2026-12-06)
- **Deciders:** Hitesh Ambulkar (`Hitesh-15/Cortex-AI-search`)

---

## Context & Problem Statement
AI-assisted software delivery boosts raw line-of-code velocity, but single-agent self-approval misses predictable failure modes: subtle edge cases (look-ahead bias, missing zero-division guards, silent falsy defaults), unapproved dependencies, missing kill switches, and accidental credential or private-file leaks.

---

## Decision
Institutionalize a **5-role separation-of-duties SDLC workflow** enforced across Antigravity skills (`.agents/skills/cortex-*/SKILL.md`), CLI commands (`.gemini/commands/team/*.toml`), and repo contracts (`GEMINI.md`, `AGENTS.md`):
1. **Planner (`cortex-planner`):** Produces atomic steps, explicit acceptance criteria, and pitfall triggers; writes **zero implementation code**.
2. **Builder (`cortex-builder`):** Executes one bounded phase on an isolated `feature/<phase>` branch with `$0.00` mocked tests.
3. **Reviewer (`cortex-reviewer`):** Independently inspects code & diffs for logic flaws, edge cases, schema gaps, and look-ahead bias (`APPROVE` or `BLOCK`).
4. **Safety & Spend Auditor (`cortex-safety-auditor`):** Independently audits code, tests, dependencies, and git branches for kill switches, spend caps, zero cloud leaks, secret hygiene, and permissive licenses (`PASS` or `BLOCK`).
5. **Release & Docs (`cortex-release-docs`):** Records verified milestones, test counts, and commit hashes in `PROGRESS.md`, `THIRD_PARTY_LICENSES.md`, and PR handoffs.

**Non-Negotiable Gate:** `Planner -> Builder -> (Reviewer + Safety & Spend Auditor in parallel — BOTH must clear) -> Commit` (maximum 2 fix loops). Runtime Intelligence Desk (`intel_desk/`) mirrors this same Maker -> Checker pattern (`Scout -> Analyst -> Red-Team -> ProofLedger`).

---

## Verified Catch Record Across Program Delivery
1. **Phase B (`feature/cortex-mcp` -> PR #10 `8dfe8dc`):** `cortex_reviewer` issued **BLOCK** in pass 1 for two real null-honesty gaps in `private_assistant/mcp/cortex_mcp.py` (`run_backtest` silently returning `0` high-confidence signals when `SPY` benchmark bars were empty, and exposing rules lacking fundamental/event history). Builder narrowed `SUPPORTED_BACKTEST_RULES`, added explicit `UPSTREAM_ERROR`/`PARTIAL_DATA` guards + SEC `companyfacts` anti-look-ahead support, expanded tests (`9/9`), and passed both `APPROVE` + `PASS` in loop 1.
2. **Phase C (`feature/aegis` -> PR #11 `aaaa87c`):** `aegis/` passed both `APPROVE` + `PASS` on loop 1 (`12/12` Aegis tests, `0` Cortex imports, pure Python stdlib YAML loader avoiding unapproved `PyYAML`).
3. **Phase D (`feature/proofledger` -> PR #12 `5a097ac`):** `cortex_reviewer` issued **BLOCK** in pass 1 for multi-outcome fanout double-counting (`evaluate_variant_roi` summing multiple horizon rows for a single prediction and bypassing `min_sample_size=5`). Builder added 1:1 `event_id` deduplication + explicit `horizon_label` filtering + `math.isfinite` / `0.0` validation (`8/8` tests), passing `APPROVE` + `PASS` cleanly in loop 1.
4. **Phase E (`feature/intel-desk` -> PR #13 `d72d844`):** Both `APPROVE` + `PASS` cleared cleanly (`8/8` E2E tests verifying zero DB imports in `agents.py`/`orchestrator.py` and Red-Team look-ahead rejection).

---

## Trade-offs & Enterprise Transferability
- **Consequence (+):** Catches real correctness, financial-math, and security flaws before merge without slowing down automated test execution (`121+` mocked tests running in ~`40s` total at `$0.00`).
- **Consequence (-):** Requires two parallel read-only audit passes per milestone; amortized cleanly by keeping phases modular on short-lived feature branches.
- **Enterprise CAIO Pattern:** Separates code synthesis from independent compliance and FinOps attestation—the software engineering counterpart to policy-gateway/Red-Team governance in production AI fleets.
