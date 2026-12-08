# 2-Minute Governance Demo Script (DRAFT — DO NOT PUBLISH)

> **Status:** `DRAFT — DO NOT PUBLISH` (pre-review working draft on `feature/pre-review`)
> **Framing Constraint:** Uses neutral platform-leadership positioning (zero employer names, device counts, or Android-specific branding) and cites **only** empirical measurements recorded in [`docs/benchmarks/local-llm.md`](../benchmarks/local-llm.md) with their exact command. All Gateway/ROI walk-through steps use synthetic sandbox fixtures (`:memory:` SQLite).

---

## Screen Setup Before Recording
1. Have the synthetic showcase open locally (`http://127.0.0.1:8090/`) at the top **"Start Here: 60-Second Guided Tour"** section.
2. Confirm the green top banner (`SYNTHETIC DEMO SANDBOX`) is visible so viewers immediately see no private files, live API keys, or production databases are connected.

---

## Spoken Talk Track (`2:00` Total)

### `0:00 – 0:20` | The Hook (Why Most AI Demos Miss Executive Needs)
> "Most AI demos just show a chatbot answering a prompt. After years leading enterprise platforms—where uptime, security boundaries, and predictable costs actually matter—I wanted to answer three harder questions enterprise leaders ask before shipping AI agents:
> **How do you stop sensitive data leaks, cap surprise API bills, and prove whether an AI model actually beats a simple deterministic rule?**
> Everything on screen right now runs inside an isolated, synthetic demo sandbox—zero private files, zero live API keys."

### `0:20 – 0:50` | Click Scenario 1: Catch an Accidental Data Leak (`Aegis Gateway`)
*(Action: Click Scenario 1 card -> scrolls to Aegis Gateway tab & shows blocked DLP call)*
> "First: stopping data leaks and surprise cloud spend. In this architecture, every agent operates behind a declarative policy gateway—think of it like fleet policy control, but for AI agents.
> When I click this leak simulation, an agent tries to send a sensitive SSN and token disguised as `'public'` data to a paid cloud model. The gateway scans the payload, catches the misclassification, and blocks external egress immediately.
> Safe, public tasks route locally at **$0.00** per call using open-weight models—which we tuned on a regular `31.52 GB` RAM CPU-only laptop without a discrete GPU to return structured JSON reliably in **`33.28s` to `38.95s` warm** once loaded."

### `0:50 – 1:20` | Click Scenario 2: Catch Look-Ahead Bias (`Intelligence Desk`)
*(Action: Click Scenario 2 card -> shows Scout / Analyst / Red-Team trace rejecting future-dated report)*
> "Second: preventing quiet reasoning failures. Inside our competitive-intelligence workflow, research agents can't touch databases directly—they only talk through typed MCP tool boundaries.
> When the Analyst drafts a memo, an independent Red-Team checker audits it before anything gets saved. Here, a simulated filing dated in the future slips into evidence. Red-Team blocks it on the spot for look-ahead bias—nothing gets written to the ledger."

### `1:20 – 1:45` | Click Scenario 3: End "AI Theater" (`ProofLedger`)
*(Action: Click Scenario 3 card -> shows 4-variant counterfactual table & human-only cleanup proposal)*
> "Third: proving real value instead of guessing. When Red-Team approves a signal, it's frozen in an append-only ledger before outcomes happen, then scored side-by-side: a simple deterministic rule, a `$0.00` local model, paid cloud AI, and human triage.
> If a trigger rule generates too much noise, the weekly review writes a markdown proposal—never changing live rules automatically—so a human decides what stays."

### `1:45 – 2:00` | Close & Architecture Grounding
*(Action: Scroll briefly to show clean Architecture Case Studies 0001–0004)*
> "The entire control plane runs in pure Python standard library and vanilla web components, backed by measured local-model benchmarks at `$0.00` runtime cost. All four architecture decision records and source code are open to inspect in the repository."

---

## Numbers & Exact Commands Appendix (Strictly From `docs/benchmarks/local-llm.md`)

Every quantitative claim in this script traces exclusively to [`docs/benchmarks/local-llm.md`](../benchmarks/local-llm.md) on system `83SE` (`Intel(R) Core(TM) Ultra 7 355`, `31.52 GB` RAM, Windows 11 `10.0.26300`, Python `3.14.6`, Ollama `0.40.20`):

| Number Cited in Script | Source Measurement in `docs/benchmarks/local-llm.md` | Exact Command / Workload Behind It |
| :--- | :--- | :--- |
| **`31.52 GB` RAM CPU-only laptop (no discrete GPU)** | System `83SE`, `31.52 GB` physical RAM, `Intel(R) Core(TM) Ultra 7 355` (`8` cores / `8` threads), integrated `Intel(R) Graphics` only | Hardware inventory recorded in [`docs/benchmarks/local-llm.md`](../benchmarks/local-llm.md#L5-L9) alongside sequential `requests.post("http://localhost:11434/api/chat", json={"model": "gemma4:26b", "think": False, "format": "json", "stream": False}, timeout=180.0)` |
| **`33.28s` to `38.95s` warm** (`gemma4:26b`, `think=false`) | Run 2 warm = `33.28s` (`8.27 tok/s`), Run 3 warm = `38.95s` (`7.80 tok/s`), mean `7.91 tok/s`, `3/3` valid JSON (Run 1 cold = `127.31s`) | Sequential Python loop calling `POST http://localhost:11434/api/chat` (`stream=False`, `format="json"`, `timeout=180.0`) with compact evidence prompt from `private_assistant.markets.attribution._build_compact_memo_evidence(sample_snapshot, max_chars=1800)` (captured 2026-12-06, `12` runs total) |
| **`$0.00` local inference cost** | Local Ollama CPU inference across all `12` benchmark runs (`gpt-oss:20b` + `gemma4:26b`) and Phase B5 check | `python -c "... synthesize_local_decision_memo(OllamaClient(base_url='http://localhost:11434', default_model='gemma4:26b'), 'MU', 'value_drawdown_watch', ...)"` (`123.11s` cold, `520` chars, `11/11` keys, `fallback_reason=null`) |

> **Honesty Boundary:** Interactive numbers displayed inside the `lab.ambulkar.com` UI (`97.33%` in the 9-call showcase trace and `97.75%` in the 3-call unit-test fixture — both **simulated on synthetic data** — plus `$4.00 / $1` ROI **simulated on synthetic data**) come from synthetic Python fixtures (`showcase/demo_mode.py`, `tests/test_aegis_gateway.py`, `tests/test_proofledger.py`), **not** from `docs/benchmarks/`. Do not present synthetic demo figures as live production telemetry.
