# ADR-0004: Multi-Agent Engineering With Teeth (Planner, Builder, Reviewer, Spend Auditor)

- **Status:** Outline (Phase A Draft)
- **Context & Problem Statement**
  - Single-prompt AI coding accelerates output volume, but silently introduces subtle edge-case bugs (e.g., look-ahead leakage, missing division-by-zero guards), scope creep, secret leaks, or unbounded cloud API loops.
- **Decision**
  - Split feature execution into **5 isolated specialist roles** codified natively across Antigravity skills (`.agents/skills/cortex-*/SKILL.md`) and terminal CLI commands (`.gemini/commands/team/*.toml`), governed by `GEMINI.md` and `AGENTS.md`:
    1. **Planner (`cortex-planner`)**: Atomic plan + explicit acceptance tests (`docs/PLAN-*.md`); writes **zero code**.
    2. **Builder (`cortex-builder`)**: Implements one checkpoint at a time on a feature branch with mocked `$0.00` tests.
    3. **Reviewer (`cortex-reviewer`)**: Independently audits diff vs. plan for logic flaws, edge cases, XSS/injection, and look-ahead bias (`APPROVE` or `BLOCK`).
    4. **Safety & Spend Auditor (`cortex-safety-auditor`)**: Independently audits diff for cloud spend caps, kill switches, mocked tests, secret hygiene, privacy boundaries, and permissive licenses (`PASS` or `BLOCK`).
    5. **Release & Docs (`cortex-release-docs`)**: Updates `PROGRESS.md`, `RELEASE_NOTES.md`, `docs/ARCHITECTURE.md`, and `THIRD_PARTY_LICENSES.md` after full test verification.
- **Enforcement Gate & Pilot Evidence**
  - Strict parallel gate: `Planner -> Builder -> (Reviewer + Safety & Spend Auditor in parallel — BOTH must clear) -> Commit` (maximum 2 fix loops before stopping).
  - Proven live across Cortex indicators pilot (`0bbbcf1` on `private_assistant/markets/indicators.py`) and `v7.4.0` Phase 3 (`c109eec` on charts/signals), blocking unsafe edits before `main`.
- **Enterprise Transferability (CAIO Signal)**
  - Establishes real **AI SDLC separation of duties** (Maker vs. Independent Checker vs. FinOps/Security Gate) rather than self-approving autonomous code generation.
