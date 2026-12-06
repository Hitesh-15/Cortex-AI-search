# A1. Existing Codebase Audit (`Hitesh-15/Cortex-AI-search`, `v7.4.0` on `main` @ `b8f2e67`)

> Inspected live via AST & file review on 2026-12-06. Percentages reflect honest readiness of each generalized enterprise system today.

| System | Honest Completeness | Evidence Summary |
| :--- | :--- | :--- |
| **1. Cortex Core MCP** | **~65%** | Deterministic market, SEC, FRED, indicator, backtest, Vault RAG, and health functions are built and tested (`29/29` Markets + `55/55` core tests); missing the MCP server transport (`private_assistant/mcp/cortex_mcp.py`), `MCP_ENABLED` kill switch, and standardized `{source, as_of, confidence}` MCP envelopes. |
| **2. Aegis Policy & Spend Gateway** | **~55%** | Core guardrails exist inside Cortex (`OutboundGuard`, `PerUserRateLimiter`, `classify_data_scope`, `check_openrouter_hard_limits`, `safety.assert_capability_allowed`, `log_action`), but they are coupled to `private_assistant/` and SQLite; missing standalone package extraction (`aegis/`), per-agent YAML policy enrollment, agent-level audit log, and naive-vs-hybrid savings report. |
| **3. ProofLedger Evaluation Engine** | **~75%** | Trigger-enforced immutable SQLite ledgers (`scorecard_ledger`, `signal_attribution_ledger`), 30/90/180-day `SPY` evaluation, human feedback (`Useful`/`Acted`/`Noise`), counterfactual rule/Ollama/cloud comparison, and Sunday Self-Review already run; missing domain plugins (B2B competitive intel baseline), dollar-normalized incremental ROI per AI dollar, and PR/proposal file generator for >50% noise rules. |
| **4. Intelligence Desk (Multi-Agent)** | **~30%** | Single-worker linear flow exists in `MarketsWorker` (`worker.py`) alongside developer 5-role workflow instructions (`.agents/skills/cortex-*`, `.gemini/commands/team/*.toml`); missing autonomous runtime Scout / Analyst / Red-Team / Self-Review agents communicating exclusively via MCP tools and primary **B2B Competitive Intelligence** adapters. |

---

## Detailed Subsystem Inventory

### 1. Cortex Core (`cortex-mcp`) — **~65% Complete**
- **Already Implemented & Verified:**
  - `private_assistant/markets/prices.py`: `PriceProvider.fetch_history`, `_parse_stooq_csv`, `_parse_yahoo_chart_json`, `_compute_staleness`
  - `private_assistant/markets/indicators.py`: `load_watchlist`, `save_watchlist`, `upsert_watchlist_ticker`, `remove_watchlist_ticker`, `compute_sma`, `compute_rsi14`, `compute_drawdown_52w`, `compute_volume_ratio`, `compute_annualized_vol`, `compute_atr14`, `compute_bollinger_bands`, `compute_relative_strength`, `compute_chart_overlays`, `compute_snapshot_metrics`, `evaluate_deterministic_triggers`
  - `private_assistant/markets/sec_edgar.py`: `build_sec_headers`, `normalize_cik`, `SecThrottle`, `parse_companyfacts_json`, `fetch_sec_fundamentals`, `parse_form4_open_market_buys`, `fetch_sec_recent_filings_and_form4`, `compute_13f_quarterly_shifts`
  - `private_assistant/markets/fred_macro.py`: `fetch_fred_macro_snapshot`
  - `private_assistant/markets/backtest.py`: `backtest_rule` (anti-look-ahead `filed_date` enforcement)
  - `private_assistant/markets/worker.py`: `MarketsWorker.run_job`, `get_latest_heartbeat`, `get_latest_digest`, `check_missed_run_and_alert`
  - `private_assistant/vault_rag.py`: `reindex_vault`, `query_vault`, `get_vault_status` (strictly local `OllamaClient` + local files)
  - `private_assistant/health.py`: `collect_health`, `render_health_html`
  - **Tests:** `tests/test_markets_01..07*.py` (`29` mocked tests), `tests/test_req11_vault_rag.py`, `tests/test_req12_health.py`
- **What Is Missing (Phase B Scope):**
  - Official MCP Python SDK dependency vetting & explicit user approval
  - `private_assistant/mcp/cortex_mcp.py` behind `MCP_ENABLED=false` kill switch
  - Strict local-caller check refusing `query_local_vault` for non-local transport/caller
  - Uniform `{ok, data, source, as_of, confidence, missing_reason}` typed envelopes returning `null` with explicit reason rather than omitting/guessing

### 2. Aegis Policy & Spend Gateway — **~55% Complete**
- **Already Implemented & Verified:**
  - `private_assistant/ollama_client.py`: `classify_data_scope`, `OllamaClient.generate` (cloud hard-blocked for personal scopes; `format_json` + `think=False` optimization + non-thinking retry)
  - `private_assistant/guardrails.py`: `OutboundGuard.validate_url`, `PerUserRateLimiter`, `format_error`
  - `private_assistant/safety.py`: `assert_capability_allowed`, `redact_secrets_and_pii`
  - `private_assistant/cost_controls.py`: `route_model`, `resolve_best_openrouter_model`, `check_openrouter_hard_limits`, `record_openrouter_spend`, `get_local_openrouter_spend_summary`
  - `private_assistant/markets/http_client.py`: `MarketsHttpClient` (per-run `40`, per-day `300` caps, `10s` timeout, `max_retries=2`, backoff)
  - `private_assistant/config.py`: `AppConfig.from_env` (`markets_enabled=False` fail-closed default)
  - `private_assistant/action_log.py`: `log_action`, `get_user_logs`
  - **Tests:** `tests/test_req1_local_only.py`, `tests/test_req7_safety.py`, `tests/test_req8_guardrails.py`, `tests/test_req9_action_log.py`, `tests/test_req13_cost_controls.py`, `tests/test_markets_02_http_and_calendar.py`
- **What Is Missing (Phase C Scope):**
  - Extracting zero-Cortex-import reusable package `aegis/`
  - Agent enrollment registry & YAML policies (`aegis/policies/*.yaml` with `id`, `owner`, `allowed_tools`, `allowed_data_scope`, `model_tier`, `monthly_budget_usd`, `rate_limit`, `kill_switch`)
  - Unified pre-flight enforcement gate (`classify payload -> check agent policy -> route/block -> append-only audit log`)
  - Real-log FinOps savings report (`naive all-cloud cost vs. actual hybrid routed cost`)

### 3. ProofLedger Evaluation & ROI Engine — **~75% Complete**
- **Already Implemented & Verified:**
  - `private_assistant/db.py`: Immutable `scorecard_ledger` and `signal_attribution_ledger` tables with SQLite `BEFORE UPDATE` and `BEFORE DELETE` `ABORT` triggers, plus `signal_attribution_evaluations` and `signal_human_feedback`
  - `private_assistant/scorecard.py`: `record_call`, `evaluate_due_calls`, `get_scorecard_dashboard`, `render_scorecard_html`, `send_monthly_scorecard_summary`
  - `private_assistant/markets/attribution.py`: `synthesize_local_decision_memo`, `record_signal_event`, `record_human_feedback`, `list_signal_events`, `dispatch_market_alert_with_hygiene`, `evaluate_attribution_outcomes`, `run_weekly_self_review`
  - `private_assistant/markets/backtest.py`: `backtest_rule`
  - **Tests:** `tests/test_req16_scorecard.py`, `tests/test_markets_05_attribution_and_hygiene.py`, `tests/test_markets_06_worker_backtest_and_api.py`, `tests/test_markets_07_phase3_charts_and_signals.py`
- **What Is Missing (Phase D Scope):**
  - Reusable domain-agnostic `proofledger/` package with pluggable Domain Adapters (`markets` using `SPY` baseline; `competitive_intel` using defined signal-precision / analyst-hours baseline)
  - Explicit **incremental ROI per AI dollar** report comparing Rule-Only vs. Local Model vs. Cloud Model vs. Human
  - Threshold/prompt **Change Proposal writer** (`noise_rate > 50%` drafts a markdown/JSON proposal file strictly for human approval — never auto-applying)

### 4. Intelligence Desk (Multi-Agent Runtime) — **~30% Complete**
- **Already Implemented & Verified:**
  - `private_assistant/markets/worker.py`: `MarketsWorker` linear scan-to-memo-to-ledger-to-alert pipeline (markets domain only)
  - `.agents/skills/cortex-{planner,builder,reviewer,safety-auditor,release-docs}/SKILL.md` and `.gemini/commands/team/{plan,build,review,audit,release}.toml`: Human-assisted dev workflow specifications (not a runtime domain desk)
  - **Tests:** `tests/test_markets_06_worker_backtest_and_api.py`
- **What Is Missing (Phase E Scope):**
  - Four runtime agent roles (**Scout**, **Analyst**, **Red-Team**, **Self-Review**) talking strictly via MCP tools with zero direct SQLite/file shortcuts
  - Primary domain implementation: **B2B Competitive Intelligence** (public SEC filings, official press releases, public job postings, public product pages)
  - Pre-commit Red-Team gate verifying counterevidence, anti-look-ahead compliance, and invalidation triggers before freezing into ProofLedger
  - Secondary markets domain wired through those same 4 MCP-connected agents
