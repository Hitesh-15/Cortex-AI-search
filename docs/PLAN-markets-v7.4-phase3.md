# Plan: Cortex Markets `v7.4.0` Phase 3 (`feature/markets-v7.4-phase3`)

> Branch: `feature/markets-v7.4-phase3` (from `main` at `4ab1bc1`).  
> Contract: Strictly `$0.00` background spend, zero cloud fallback for personal/holdings data, zero `app.js` edits, leave user's local `markets_watchlist.json` edits unstaged/untouched, and verify all mocked unit suites + JS checks + 59-check Selenium Edge suite before opening PR.

## Checkpoints & Acceptance Criteria

### Checkpoint 3.1 — Live-Scan Reliability Fixes
- **Files:** `scripts/install_markets_tasks.ps1`, `private_assistant/markets/attribution.py`, `tests/test_markets_05_attribution_and_hygiene.py`
- **Changes:**
  1. Auto-resolve `python.exe` path via `sys.executable` when `$PythonExe -eq "python"` and add `-User "$env:USERDOMAIN\$env:USERNAME"` on `New-ScheduledTaskTrigger -AtLogOn` so non-admin installs of `Cortex-Markets-WakeCatchup` succeed.
  2. Add `_build_compact_memo_evidence()` in `attribution.py` distilling frozen snapshots to `<= 1800` chars (scalar price metrics, source/stale meta, ROE/FCF/D/E fundamentals, insider totals, latest FRED macro scalars) so local `gpt-oss:20b` fits comfortably within `timeout=180.0` at `$0.00`. Record `compact_evidence_chars` and `fallback_reason` cleanly.
- **Acceptance Test:** Mocked unit test verifies large snapshot distills to `<= 1800` chars preserving scalar metrics and `fallback_reason` is populated when Ollama fails cleanly.

### Checkpoint 3.2 — Signals Ledger API & 1-Click `Useful / Acted / Noise` UI
- **Files:** `private_assistant/markets/attribution.py`, `cortex_server.py`, `index.html`, `src/core/private_stage2_ui.js`, `tests/test_markets_07_phase3_charts_and_signals.py`
- **Changes:**
  1. Add `list_signal_events(conn, user_id, limit=25, ticker=None)` joining `signal_attribution_ledger`, `signal_human_feedback`, and `signal_attribution_evaluations` (strictly scoped by `user_id`), returning parsed memos without modifying immutable ledger rows.
  2. Add `GET /api/markets/signals` in `cortex_server.py` returning user-scoped signals + attribution summary.
  3. Add `#stage2MarketsAttributionBar` and `#stage2MarketsSignalsList` under the Markets Watchlist pane (`index.html` + `private_stage2_ui.js`) with 1-click **Useful**, **Acted**, and **Noise** buttons calling `POST /api/markets/feedback`.
- **Acceptance Test:** Mocked tests verify `GET /api/markets/signals`, `POST /api/markets/feedback` upsert preserves immutable ledger triggers, and per-user data isolation.

### Checkpoint 3.3 — On-Demand Interactive Market Charts
- **Files:** `private_assistant/markets/indicators.py`, `cortex_server.py`, `index.html`, `src/core/private_stage2_ui.js`, `tests/test_markets_07_phase3_charts_and_signals.py`
- **Changes:**
  1. Add anti-look-ahead `compute_chart_overlays(bars)` computing SMA-50, SMA-200, and Bollinger-20 exclusively from `bars[:i+1]` with short-array and zero-variance safety.
  2. Add `GET /api/markets/chart?symbol=...&range=...` (strict symbol/range validation, using spend-capped `PriceProvider.fetch_history` + user's `signal_attribution_ledger` markers).
  3. Add initially hidden `#stage2MarketsChartBox` with lazy-loaded Apache-2.0 Lightweight Charts™ (`4.2.3`, loaded only when user clicks **Chart**) plus a zero-network pure HTML5 `<canvas>` fallback when offline/blocked.
- **Acceptance Test:** Anti-look-ahead test proves mutating future bars never alters historical SMA/Bollinger points; mocked `GET /api/markets/chart` returns 400 on invalid symbol and 200 with bars, overlays, and signal markers at `$0.00`.

### Checkpoint 3.4 — Parallel Review & Safety Audit + Docs & PR Prep
- **Files:** `docs/ARCHITECTURE.md`, `PROGRESS.md`, `RELEASE_NOTES.md`, `THIRD_PARTY_LICENSES.md`
- **Changes:**
  1. Parallel independent audit via `cortex_reviewer` (`APPROVE`) and `cortex_safety_auditor` (`PASS`).
  2. Brand-neutral documentation updates + 59-check Selenium Edge regression run + clean PR push (NO merge to `main`, NO `v7.4.0` tag without explicit approval).
