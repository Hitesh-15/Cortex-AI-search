# Cortex Markets & Decision Attribution — Final Blueprint (`v7.4.0`)

## 1. Locked-In Architecture Decisions & Addendum Rules
- **Inside Cortex (not a separate project):** Reuses Cortex's local SQLite WAL DB, Private Vault, local Ollama (`gpt-oss:20b`), Tailscale HTTPS, high-signal Discord alerts, `/scorecard`, and `OutboundGuard` allowlist.
- **Fault-Isolated Background Worker + Single Kill Switch:** Runs as a dedicated `MarketsWorker` (`MARKETS_ENABLED=false|true` in `.env`) on its own schedule so a broken external feed never affects Search, Gmail sync, Vault RAG, or `/health`.
- **Sleep-Resilient Scheduling (US Eastern + NYSE Calendar):** Skips weekends and NYSE holidays, records a SQLite heartbeat after every run, runs missed catch-up via Task Scheduler (`-StartWhenAvailable`), and sends a Discord alert if a scheduled run is >2 hours late.
- **Strict `$0.00` Overnight Guarantee:** Cloud escalation is 100% manual-click only. Automated background work never calls cloud models.
- **Secrets & SEC Hygiene:** `FRED_API_KEY` and `SEC_USER_AGENT_EMAIL` (secondary email only) live strictly in `.env` — never in code, commits, logs, or client JS.
- **Editable Watchlist Config:** All watched symbols, competitor peers, tracked 13F managers, and trigger thresholds live in `markets_watchlist.json`.
- **Alert Hygiene:** Hard cap of 5 Discord alerts/day (excess routes to daily digest), 7-day cooldown per `(ticker, rule)`, and every alert carries its source URL + data timestamp.
- **Counterfactual Decision Attribution:** Append-only `signal_attribution_ledger` freezes point-in-time evidence and separates Observation != Research Suggestion != Human Decision, comparing Rule-Only vs. Rule + Ollama vs. Rule + Manual Cloud vs. Human at 30/90/180 days vs. `SPY`.
- **Weekly Self-Review (Sunday 6:00 PM ET):** Scores past alerts at 30/90 days vs. `SPY` and identifies the noisiest rules.

## 2. Implementation Checkpoints
1. **Checkpoint 1:** Branch `feature/markets-v7.4`, plan doc, `PROGRESS.md`, `markets_watchlist.json`, `.env.example`, `AppConfig`, `OutboundGuard` (`api.stlouisfed.org`), SQLite schema & append-only triggers.
2. **Checkpoint 2:** Spend-safe `MarketsHttpClient` (bounded retries/backoff, per-run & per-day caps) and US Eastern NYSE calendar (`calendar_et.py`).
3. **Checkpoint 3:** Pluggable Stooq/Yahoo `PriceProvider`, pure-Python technical/fundamental math, and 7 deterministic trigger rules (`prices.py`, `indicators.py`).
4. **Checkpoint 4:** Official SEC EDGAR XBRL/Form 4/13F fetcher (`sec_edgar.py`, `filed_date` anti-look-ahead) and FRED macro fetcher (`fred_macro.py`).
5. **Checkpoint 5:** Append-only Decision Attribution Ledger, local Ollama Decision Memo (Buffett score + plain-language line), alert hygiene (5/day, 7d cooldown), and Sunday 6:00 PM ET self-review (`attribution.py`).
6. **Checkpoint 6:** Historical rule backtester (`backtest.py`), isolated `MarketsWorker` + heartbeat catch-up (`worker.py`), `/api/markets/*` endpoints in `cortex_server.py`, Windows Task Scheduler scripts, and `THIRD_PARTY_LICENSES.md`.
7. **Phase 3 (Post-Approval):** On-demand Lightweight Charts UI, `docs/ARCHITECTURE.md`, `RELEASE_NOTES.md`, and `v7.4.0` tag after PR approval.
