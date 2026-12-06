# Local LLM Benchmarks on 32 GB CPU-Only Laptop (`$0.00` Offline)

> **Purpose:** Measure real end-to-end latency, throughput (`tok/s`), timeout reliability, and structured JSON output consistency across Cortex's installed local Ollama models with `thinking` toggled `False` vs. `True` across 3 consecutive runs per configuration (`12` runs total).

## Test Hardware & Software Environment
- **System Model:** `83SE` (`31.52 GB` physical RAM, no discrete GPU — `Intel(R) Graphics` only)
- **Processor:** `Intel(R) Core(TM) Ultra 7 355` (`8` cores / `8` logical processors)
- **OS:** Microsoft Windows 11 Home (`10.0.26300`)
- **Runtime:** Python `3.14.6` | Ollama `0.40.20` (CPU inference)
- **Models Compared:**
  - `gpt-oss:20b` (`13 GB`, `20.9B` MoE, `MXFP4`, Apache-2.0)
  - `gemma4:26b` (`18 GB`, `25.2B` MoE, `Q4_K_M`, Apache-2.0)

## Exact Benchmark Command & Workload
- **Workload:** Compact Cortex `MU` `value_drawdown_watch` Decision Memo prompt built via `private_assistant.markets.attribution._build_compact_memo_evidence(sample_snapshot, max_chars=1800)` expecting structured JSON (`verdict`, `observation`, `evidence`, `counterevidence`, `buffett_way_8_tests.score`, `plain_language_context`, `next_action`).
- **HTTP Endpoint & Timeout:** `POST http://localhost:11434/api/chat` (`stream=False`, `format="json"`, `timeout=180.0` matching Cortex production timeout).
- **Reproducible Command:** Run sequentially via Python (`requests.post` with `think=False` and `think=True`, 3 runs per `(model, think)` pair, zero concurrent CPU tasks; raw output captured in `%TEMP%\cortex_llm_bench_phaseA.json` on 2026-12-06).

---

## Raw Per-Run Measurements (`12` Runs, `2026-12-06`)

| Model | `think` | Run | Wall Time | Model Load | Prompt Eval | Output Tokens | Gen Speed | HTTP / Outcome | `valid_json` | Verdict / Next Action | Buffett Score |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `gpt-oss:20b` | `false` | 1 (cold) | `61.62s` | `21.76s` | `11.73s` | `287` | `11.02 tok/s` | `200 OK` | `true` | `wait` / `monitor` | `2` |
| `gpt-oss:20b` | `false` | 2 (warm) | `45.75s` | `0.03s` | `0.16s` | `444` | `10.21 tok/s` | `200 OK` | `true` | `wait` / `monitor` | `4` |
| `gpt-oss:20b` | `false` | 3 (warm) | `20.74s` | `0.01s` | `0.19s` | `189` | `10.23 tok/s` | `200 OK` | `true` | `veto` / `monitor` | `2` |
| `gpt-oss:20b` | `true` | 1 (warm) | `865.57s`* | — | — | — | — | Timed out (`180s`) | `false` | — | — |
| `gpt-oss:20b` | `true` | 2 (warm) | `105.81s` | `0.01s` | `0.38s` | `989` | `9.61 tok/s` | `200 OK` | `true` | `insufficient_data` / `research` | `3` |
| `gpt-oss:20b` | `true` | 3 (warm) | `103.38s` | `0.03s` | `0.34s` | `979` | `9.70 tok/s` | `200 OK` | `true` | `wait` / `monitor` | `3` |
| `gemma4:26b` | `false` | 1 (cold) | `127.31s` | `53.09s` | `33.03s` | `298` | `7.65 tok/s` | `200 OK` | `true` | `wait` / `monitor` | `6` |
| `gemma4:26b` | `false` | 2 (warm) | `33.28s` | `0.10s` | `0.56s` | `252` | `8.27 tok/s` | `200 OK` | `true` | `wait` / `monitor` | `5` |
| `gemma4:26b` | `false` | 3 (warm) | `38.95s` | `0.02s` | `0.58s` | `283` | `7.80 tok/s` | `200 OK` | `true` | `wait` / `monitor` | `5` |
| `gemma4:26b` | `true` | 1 | `182.05s` | — | — | — | — | Timed out (`180s`) | `false` | — | — |
| `gemma4:26b` | `true` | 2 | `182.06s` | — | — | — | — | Timed out (`180s`) | `false` | — | — |
| `gemma4:26b` | `true` | 3 | `182.05s` | — | — | — | — | Timed out (`180s`) | `false` | — | — |

*\*Note on `gpt-oss:20b` (`think=true`, Run 1): Total elapsed wall clock (`865.57s`) reflects an OS sleep/idle pause during the run before hitting the `180.0s` socket read timeout.*

---

## Summary Comparison (`3-Run` Aggregates)

| Configuration | Success Rate (under `180s`) | Cold Run 1 Wall Time | Warm Median Wall Time | Mean Gen Speed (`tok/s`) | Verdict Consistency | Output Quality Notes |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`gpt-oss:20b` (`think=false`)** | **3 / 3 (100%)** | `61.62s` | `33.25s` *(avg warm)* / `45.75s` overall median | `10.49 tok/s` | `2/3 wait`, `1/3 veto` | Fast cold start (`21.76s`), all `3/3` included `plain_language_context`, but verdict & Buffett score (`2, 4, 2`) drifted on identical numbers. |
| **`gpt-oss:20b` (`think=true`)** | 2 / 3 (67%) | — *(warm)* | `104.60s` | `9.66 tok/s` | `1/2 insufficient_data`, `1/2 wait` | Generated `~984` tokens (~`3×` `think=false`); Run 2 returned `insufficient_data` even though snapshot `data_quality` was `"complete"`. |
| **`gemma4:26b` (`think=false`)** | **3 / 3 (100%)** | `127.31s` | **`36.12s`** *(avg warm)* / **`38.95s`** overall median | `7.91 tok/s` | **3 / 3 `wait` / `monitor`** | Slow initial cold load (`53.09s` + `33.03s` prompt eval), then fast & highly consistent warm runs (`33.28s`, `38.95s`, Buffett score `6, 5, 5`, `3/3` plain-language context). |
| **`gemma4:26b` (`think=true`)** | **0 / 3 (0%)** | Timed out | Timed out | — | — | **100% timeout failure** at `180s` limit on 32 GB CPU RAM when hidden reasoning tokens are enabled. |

## Key Engineering Conclusions
1. **Disable Hidden Thinking (`think=False`) for Structured Background JSON:** Leaving `think=True` causes `3/3` timeouts (`182s`) on `gemma4:26b` and `2.5–3.5×` slower runs (`103–106s`) on `gpt-oss:20b`. With `think=False` + `format="json"`, warm latency stays **`33–46s`** at `100%` valid JSON across both models.
2. **Avoid Frequent Model Swapping on 32 GB RAM:** Cold loading `gemma4:26b` (`18 GB`) costs `53.09s` vs. `21.76s` for `gpt-oss:20b` (`13 GB`). Keeping a single primary local model loaded prevents `50s+` swap penalties.
3. **Why `gemma4:26b` (`think=False`) Is the Recommended Primary:** Identical `3/3` verdict consistency (`wait` / `monitor`), steadier Buffett scoring (`5–6` vs. `2–4`), and fast warm latency (`33.28s–38.95s`).

---

## Phase B5 Production Memo Quality Verification (`2026-12-06`)
- **Production Path Verified:** `private_assistant.markets.attribution.synthesize_local_decision_memo` -> `OllamaClient.generate(..., format_json=True, think=False, allow_cloud_fallback=False)` (with automatic HTTP 400 fallback for non-thinking models in `private_assistant/ollama_client.py`).
- **Command Run (`$0.00`, offline Ollama on `83SE` / `Intel Core Ultra 7 355` / `31.52 GB` RAM / Ollama `0.40.20`):**
  `python -c "... synthesize_local_decision_memo(OllamaClient(base_url='http://localhost:11434', default_model='gemma4:26b'), 'MU', 'value_drawdown_watch', ...) ..."`
- **Measured Result (Cold Run):** `123.11s` wall time, `520` compact evidence chars, `fallback_reason=null`, **`11/11` required structured memo keys present**, `verdict="wait"`, `next_action="monitor"`, `buffett_score="6"`, `has_plain_context=true`.
- **Kept Production Setting:** `format_json=True`, `think=False`, `gemma4:26b` default (`OLLAMA_DEFAULT_MODEL`). `think=True` remains disabled because `3/3` runs timed out at `180s` (`182.05s–182.06s`) on `gemma4:26b` on 32 GB CPU RAM.
