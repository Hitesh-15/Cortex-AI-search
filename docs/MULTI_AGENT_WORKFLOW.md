# Cortex Reviewed 5-Role Multi-Agent Workflow

Works identically inside **Antigravity IDE** (`.agents/skills/cortex-*/SKILL.md` + subagents) and **Gemini CLI** (`.gemini/commands/team/*.toml`: `/team:plan`, `/team:build`, `/team:review`, `/team:audit`, `/team:release`).

## 1. Execution Flow (Per Feature / Checkpoint)
```
Planner (reads GEMINI.md + code, writes PLAN-<feature>.md; NO code edits)
   ↓
Builder (implements 1 step + mocked tests on feature branch)
   ↓
Reviewer (read-only diff vs plan audit)  +  Safety & Spend Auditor (read-only safety/secrets/cost audit)
   ├── Either outputs BLOCK? -> Builder fixes (MAX 2 fix loops, then STOP & report)
   └── Both output APPROVE + PASS?
          ↓
Release & Docs -> Full test suite -> Commit -> Push to feature branch -> Update PROGRESS.md
```

## 2. Usage-Limit Continuation Protocol
If any session reaches a usage/quota limit mid-checkpoint:
1. Stop cleanly after saving current files (never leave partial/untested commits on `main`).
2. Output a self-contained **Continuation Prompt** containing:
   - Whole-task objective + active branch (`feature/markets-v7.4`)
   - Exact items `DONE` & verified (with commit hashes and test counts)
   - Exact item in `PROGRESS` / `NOT STARTED` and why
   - Exact remaining ordered steps + all rules from `GEMINI.md`
