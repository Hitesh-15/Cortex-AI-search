# 4 Case-Study Post Drafts (DRAFT — DO NOT PUBLISH)

> **Status:** `DRAFT — DO NOT PUBLISH` (pre-review working drafts on `feature/pre-review`)
> **Strict Claims Policy:** Every numeric benchmark in these drafts comes exclusively from [`docs/benchmarks/local-llm.md`](../benchmarks/local-llm.md) and cites the exact command/workload behind it. Where an architecture pattern is verified only by synthetic unit tests rather than a file in `docs/benchmarks/`, these drafts intentionally describe the mechanism qualitatively without extrapolating unit-test percentages into production claims. Employer-neutral framing is used throughout.

---

## Post 1 (ADR-0001): Why I Eliminated Automatic Cloud AI Escalation
*(Mapped to [`docs/adr/0001-deterministic-first-zero-dollar-hybrid-ai.md`](../adr/0001-deterministic-first-zero-dollar-hybrid-ai.md))*

When teams wire an LLM into scheduled background pipelines, two failures show up almost immediately:
1. A retry loop turns an overnight job into an unexpected cloud API bill.
2. The model gets asked to summarize metrics or calculate ratios in prose and silently invents numbers.

While building an autonomous research and intelligence platform after years leading enterprise platforms, I enforced three simple rules across the entire backend:
- **Deterministic code runs before AI ever gets a token.** Every technical ratio, filing check, and delta is calculated in Python first. If an upstream source field is missing, tools return explicit `null` with a `missing_reason`—never a guessed estimate.
- **Background jobs run locally at `$0.00` cloud spend.** Scheduled tasks use local open-weight models (`gemma4:26b` or `gpt-oss:20b` over Ollama) and start fail-closed (`enabled=false` kill switches by default).
- **Cloud APIs require explicit manual intent + hard circuit breakers.** Sensitive local notes stay on-device; only anonymized public text can cross an outbound gateway capped by rate limits and monthly spend limits.

On a standard CPU-only laptop (`Intel Core Ultra 7 355`, `31.52 GB` RAM, zero discrete GPU), tuning the local synthesis pipeline to pass compact prompts (`520` chars) with `format_json=True` and `think=False` produced all **`11/11`** required JSON schema keys cleanly at **`$0.00`** cost (`123.11s` cold load; **`33.28s` and `38.95s` warm** across repeated API runs).

### Command Behind Every Number (Post 1)
- **`$0.00` offline inference, `11/11` schema keys, `520` compact chars, `123.11s` cold wall time** — Verified in [`docs/benchmarks/local-llm.md#L58-L63`](../benchmarks/local-llm.md#L58-L63):
  ```powershell
  python -c "... synthesize_local_decision_memo(OllamaClient(base_url='http://localhost:11434', default_model='gemma4:26b'), 'MU', 'value_drawdown_watch', ...)"
  ```
- **`31.52 GB` RAM, `33.28s` & `38.95s` warm latency (`gemma4:26b`, `think=False`, `format="json"`)** — Verified in [`docs/benchmarks/local-llm.md#L14-L36`](../benchmarks/local-llm.md#L14-L36) via sequential Python `requests.post("http://localhost:11434/api/chat", ..., timeout=180.0)` over prompts built by `private_assistant.markets.attribution._build_compact_memo_evidence(sample_snapshot, max_chars=1800)`.

---

## Post 2 (ADR-0002): Ending "AI Theater" With an Immutable Counterfactual Ledger
*(Mapped to [`docs/adr/0002-immutable-counterfactual-attribution-ledger.md`](../adr/0002-immutable-counterfactual-attribution-ledger.md))*

Counting how many prompts an AI feature answered does not tell a CFO whether AI actually beat a simple `if/else` rule. Even worse, teams often inspect results selectively after the fact—ignoring false alarms and future-dated look-ahead leaks.

To make AI governance auditable, I built **ProofLedger** as a standalone Python standard-library evaluation engine with three architectural guardrails:
1. **Freeze calls before outcomes arrive:** Every approved signal is locked into SQLite with `BEFORE UPDATE` and `BEFORE DELETE` database triggers that raise `ABORT`. Neither predictions nor outcomes can be quietly rewritten after the fact.
2. **Score four counterfactual variants against one baseline:** Deterministic rule-only, local open-weight AI, paid cloud AI, and human judgment are logged side-by-side and deduplicated 1-to-1 per prediction so multi-horizon checks never double-count lift.
3. **Require human approval for threshold changes:** A weekly self-review inspects human feedback separately from frozen predictions, flagging noisy rules or underperforming cloud tiers in a draft markdown proposal (`AUTO_APPLIED: FALSE`)—never mutating production thresholds automatically.

### Command Behind Every Number (Post 2)
- *Benchmark scope disclosure:* This post contains **zero** quantitative performance or ROI numbers because `docs/benchmarks/` currently benchmarks local Ollama inference (`local-llm.md`) rather than long-horizon live ROI outcomes. Ledger immutability triggers, anti-look-ahead gating, 1:1 deduplication, and draft proposal generation are currently verified qualitatively and via `$0.00` offline synthetic unit fixtures (`python -m unittest discover -s tests -p "test_proofledger.py" -v` and `test_intel_desk.py -v`).

---

## Post 3 (ADR-0003): Benchmarking `20B` vs. `26B` Local MoE Models on `32 GB` CPU RAM
*(Mapped to [`docs/benchmarks/local-llm.md`](../benchmarks/local-llm.md) & [`docs/adr/0003-local-model-32gb-ram-benchmarks.md`](../adr/0003-local-model-32gb-ram-benchmarks.md))*

Before deploying local LLMs on consumer laptops (`83SE`, `Intel Core Ultra 7 355`, `31.52 GB` RAM, Windows 11, Ollama `0.40.20`, no discrete GPU), I wanted empirical evidence instead of vibes—especially because structured background jobs kept timing out when chain-of-thought reasoning stayed enabled.

I ran a **`12`-run** sequential benchmark comparing **`gpt-oss:20b`** (`13 GB`, `20.9B` MoE, `MXFP4`) and **`gemma4:26b`** (`18 GB`, `25.2B` MoE, `Q4_K_M`) with `think=false` vs. `think=true` (`3` runs per pair, `format="json"`, `180.0s` HTTP timeout, `<= 1800`-char evidence prompt):

- **`gemma4:26b` (`think=true`):** **`0/3` (`0%`)** finished under `180s`—all three timed out at `182.05s`, `182.06s`, and `182.05s`.
- **`gemma4:26b` (`think=false`):** **`3/3` (`100%`)** returned valid JSON with **`3/3` consistent `wait / monitor` verdicts**. Cold load took **`127.31s`**, then warm runs dropped to **`33.28s`** (`8.27 tok/s`) and **`38.95s`** (`7.80 tok/s`) — mean generation speed **`7.91 tok/s`**.
- **`gpt-oss:20b` (`think=false`):** **`3/3` (`100%`)** valid JSON, faster cold start (`61.62s`), warm runs `45.75s` and `20.74s` (mean **`10.49 tok/s`**), but verdict consistency drifted (`2/3 wait, 1/3 veto`; scores `2, 4, 2`) on identical numeric inputs.
- **`gpt-oss:20b` (`think=true`):** `2/3` (`67%`) succeeded (Run 1 hit `180s` timeout across an OS pause at `865.57s` wall clock; Runs 2–3 took `105.81s` and `103.38s` at `9.66 tok/s`, generating `~984` tokens—roughly `3x` `think=false`).

**Practical takeaway:** Turning off hidden thinking (`think=False`) for structured background JSON eliminated a `100%` CPU-RAM timeout failure (`0/3` -> `3/3`) and brought warm JSON generation down to `33–39s` on a `31.52 GB` laptop at **`$0.00`** API spend.

### Command Behind Every Number (Post 3)
All 12 measurements come verbatim from [`docs/benchmarks/local-llm.md`](../benchmarks/local-llm.md) via sequential `requests.post("http://localhost:11434/api/chat")` (`stream=False`, `format="json"`, `timeout=180.0`, `think=False|True`, `3` runs each) using evidence prompts generated by `private_assistant.markets.attribution._build_compact_memo_evidence(sample_snapshot, max_chars=1800)`.

---

## Post 4 (ADR-0004): Why AI-Assisted Engineering Needs Independent Code Review & Safety Gates
*(Mapped to [`docs/adr/0004-multi-agent-engineering-with-teeth.md`](../docs/adr/0004-multi-agent-engineering-with-teeth.md))*

Coding assistants make generating diffs effortless—which means subtle bugs ship faster unless verification is structurally separated from code generation.

Across our multi-module platform build, I enforced a strict **5-role separation-of-duties workflow**:
1. **Planner:** Decomposes scope and acceptance criteria; writes zero application code.
2. **Builder:** Implements one atomic checkpoint on a feature branch with offline mocked tests.
3. **Code Reviewer (Independent Gate):** Inspects the git diff for correctness flaws, missing zero-division/NaN guards, and look-ahead bias (`APPROVE` or `BLOCK`).
4. **Safety & Spend Auditor (Independent Gate):** Inspects diffs for kill switches, spend ceilings, privacy leaks, secret hygiene, and permissive open-source licenses (`PASS` or `BLOCK`).
5. **Release & Docs:** Updates progress logs, license notices, and PR verification evidence only after both gates clear.

What that gate caught in real diffs before merge:
- **Backtest null-honesty bug:** An early MCP backtest wrapper returned `0` signals with `"high"` confidence when benchmark bars were empty instead of surfacing `PARTIAL_DATA` / `UPSTREAM_ERROR`.
- **Ledger fanout double-counting:** An early ROI aggregator summed multiple horizon outcomes per prediction and bypassed minimum sample guards until flagged for 1-to-1 deduplication.
- **Theme Light-Mode contrast failure:** An inline text color on a dark inspector widget became unreadable when paired with a light-mode surface until caught during pre-commit review.

### Command Behind Every Number (Post 4)
- *Benchmark scope disclosure:* This post contains **zero** numeric latency, cost, or CI speedup claims because workflow gate effectiveness is qualitative (derived from `docs/adr/0004-multi-agent-engineering-with-teeth.md` and real review catches recorded in git history), not measured in `docs/benchmarks/`. Verification commands for each underlying phase are cataloged in [`docs/VERIFICATION.md`](../VERIFICATION.md).
