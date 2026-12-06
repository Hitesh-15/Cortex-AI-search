# ADR-0003: Local Model Selection & Non-Thinking Structured JSON on 32 GB CPU RAM

- **Status:** Outline (Phase A Draft — Grounded Strictly in [local-llm.md](../benchmarks/local-llm.md))
- **Context & Hardware Constraints**
  - Target host is a local-first `83SE` laptop (`Intel(R) Core(TM) Ultra 7 355` 8C/8T, `31.52 GB` RAM, integrated `Intel(R) Graphics`, Windows 11 Home, Ollama `0.40.20`) running background financial/email pipelines at `$0.00` without discrete GPU VRAM.
  - Background triggers earlier fell back to `deterministic_fallback` when default thinking-enabled models exceeded socket read timeouts.
- **Measured Evidence (`12` Consecutive Runs, 2026-12-06)**
  - **`gemma4:26b` (`18 GB`, Q4_K_M MoE) with `think=True`:** **`0/3` succeeded** (`182.05s–182.06s`, 100% timed out at `180s`).
  - **`gemma4:26b` with `think=False, format="json"`:** **`3/3` succeeded** — `127.31s` cold (`53.09s` load + `33.03s` prompt eval), then **`33.28s`** and **`38.95s`** warm (`7.65–8.27 tok/s`), **`3/3` identical `wait`/`monitor` verdicts** (Buffett score `6, 5, 5`).
  - **`gpt-oss:20b` (`13 GB`, MXFP4 MoE) with `think=False, format="json"`:** **`3/3` succeeded** — `61.62s` cold (`21.76s` load), `45.75s` and `20.74s` warm (`10.21–11.02 tok/s`), `2/3 wait` + `1/3 veto` (Buffett score `2, 4, 2`).
  - **`gpt-oss:20b` with `think=True`:** `2/3` succeeded (`105.81s`, `103.38s` warm, `~984` tokens vs. `~307` mean tokens without thinking); Run 2 misclassified complete data as `insufficient_data`.
- **Decision (`b8f2e67` + `local-llm.md` Empirical Benchmark)**
  - Add `format_json` and `think=False` support (with automatic HTTP 400 retry compatibility) for deterministic-first background JSON pipelines (`attribution.py`, `gmail_service.py`, `advisor.py`).
  - Standardize on a single warm local MoE model (`gemma4:26b`) to avoid `53s` cold swaps while keeping `$0.00` marginal inference cost and full privacy isolation.
- **Trade-offs & Enterprise Transferability (CAIO Signal)**
  - *(+)* Proves that architectural prompt & reasoning-mode tuning beats brute-force hardware spending (`>180s timeout` -> `33–39s` warm on existing hardware).
  - *(-)* Disables chain-of-thought reasoning tokens on structured triage/memo JSON calls; free-form interactive Vault Q&A keeps full model reasoning available.
