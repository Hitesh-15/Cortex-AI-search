# ADR-0003: Local Model Selection & Non-Thinking Structured JSON on 32 GB CPU RAM

- **Status:** Final Draft (Verified 2026-12-06 against [local-llm.md](../benchmarks/local-llm.md))
- **Deciders:** Hitesh Ambulkar (`Hitesh-15/Cortex-AI-search`)

---

## Context & Hardware Constraints
Cortex runs locally without discrete GPU VRAM on an **`83SE` laptop** (`Intel(R) Core(TM) Ultra 7 355`, `8` cores / `8` threads, `31.52 GB` physical RAM, integrated `Intel(R) Graphics`, Windows 11 Home `10.0.26300`, Python `3.14.6`, Ollama `0.40.20`). Earlier background scans fell back to deterministic templates when thinking-enabled local models consumed the entire `180.0s` HTTP read timeout generating chain-of-thought tokens before emitting JSON.

---

## Measured Empirical Benchmark (`12` Runs + Phase B5 Production Check, `2026-12-06`, `$0.00`)
Workload: `private_assistant.markets.attribution._build_compact_memo_evidence(sample_snapshot, max_chars=1800)` sent to `POST http://localhost:11434/api/chat` (`format="json"`, `timeout=180.0`, 3 sequential runs per configuration):

| Configuration | Success (`< 180s`) | Cold Run 1 Wall Time | Warm Run Wall Times | Mean Gen Speed | Verdict Consistency | Observed Output Behavior |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **`gemma4:26b` (`think=false`)** | **3 / 3 (100%)** | `127.31s` (`53.09s` load + `33.03s` prompt eval) | **`33.28s`**, **`38.95s`** (avg warm **`36.12s`**) | `7.91 tok/s` | **3 / 3 `wait` / `monitor`** | Identical `wait`/`monitor` verdicts; Buffett scores `6, 5, 5`; `3/3` plain-language context |
| **`gemma4:26b` (`think=true`)** | **0 / 3 (0%)** | Timed out (`182.05s`) | Timed out (`182.06s`, `182.05s`) | — | — | **100% timeout failure** at `180s` limit on 32 GB CPU RAM |
| **`gpt-oss:20b` (`think=false`)** | **3 / 3 (100%)** | `61.62s` (`21.76s` load + `11.73s` prompt eval) | `45.75s`, `20.74s` | `10.49 tok/s` | `2/3 wait`, `1/3 veto` | Fast cold load, but verdict drifted and Buffett scores varied (`2, 4, 2`) on identical numbers |
| **`gpt-oss:20b` (`think=true`)** | `2 / 3 (67%)` | — *(warm)* | `105.81s`, `103.38s` (Run 1 hit `180s` timeout across OS pause) | `9.66 tok/s` | `1/2 insufficient_data`, `1/2 wait` | `~984` tokens (~`3x` non-thinking); Run 2 misclassified `"complete"` snapshot as `insufficient_data` |

### Phase B5 Production Path Verification (`synthesize_local_decision_memo` on `gemma4:26b`, `think=False`, `format_json=True`)
- **Command:** Live Python invocation of `synthesize_local_decision_memo(OllamaClient(default_model='gemma4:26b'), 'MU', 'value_drawdown_watch', ...)` at `$0.00`.
- **Measured Result (Cold Run):** `123.11s` elapsed, `520` compact chars, `fallback_reason=null`, **`11 / 11` required JSON schema keys populated**, `verdict="wait"`, `next_action="monitor"`, `buffett_score="6"`, `has_plain_context=true`.

---

## Decision
1. Keep **`format_json=True` and `think=False`** as the production configuration for all structured background pipelines (`attribution.py`, `gmail_service.py`, `advisor.py`) in `private_assistant/ollama_client.py` (with automatic HTTP `400` retry stripping `think`/`format` if a non-thinking model rejects those flags).
2. Standardize on **`gemma4:26b` (`Q4_K_M`, 25.2B MoE, Apache-2.0)** as the primary default local model (`OLLAMA_DEFAULT_MODEL`) to eliminate `53s` model-swap penalties on 32 GB RAM and deliver consistent structured JSON at `33–39s` warm latency.
3. Preserve full model reasoning strictly for interactive on-demand Q&A (never background structured JSON triggers).

---

## Trade-offs & Enterprise Transferability
- **Consequence (+):** Eliminates `100%` timeout rate without buying new GPU hardware (`>180s timeout` -> `33.28s–38.95s` warm) at `$0.00` token cost.
- **Consequence (-):** Structured JSON calls skip hidden chain-of-thought scratchpads, trading free-form exploratory deliberation for schema reliability and predictable latency.
- **Enterprise CAIO Pattern:** Demonstrates empirical model-eval discipline on constrained compute: benchmark exact latency, timeout rates, and verdict consistency before scaling hardware budgets.
