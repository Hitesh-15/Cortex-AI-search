# ADR-0001: Deterministic-First, `$0.00`-Background Hybrid AI (Why We Killed Auto Cloud Escalation)

- **Status:** Outline (Phase A Draft)
- **Context & Problem Statement**
  - Enterprise AI agents fail board scrutiny on two predictable vectors: **unbounded token spend** during background automation and **probabilistic hallucination** of numeric calculations.
  - Early design considered permitting "up to 3 automatic cloud escalations/month" during overnight scans.
- **Decision**
  - Lock all background workers (`MarketsWorker`, `GmailScheduler`, `AdvisorScheduler`) strictly to `$0.00` deterministic Python computation + offline local Ollama (`gpt-oss:20b` / `gemma4:26b`).
  - Route cloud calls (`POST /api/public/chat`) exclusively through **manual user invocation**, strictly on anonymized `public` data scopes, under hard budget & rate circuit breakers (`openrouter_monthly_budget_usd`, `openrouter_max_daily_requests`, `PerUserRateLimiter`, `MarketsHttpClient` per-run/day caps).
  - Isolate every background module behind a fail-closed `.env` kill switch defaulting to `false` (`MARKETS_ENABLED=false`, `MCP_ENABLED=false`, `AEGIS_ENABLED=false`, `INTEL_DESK_ENABLED=false`).
- **Architectural Mechanisms**
  - Deterministic calculation layer first (`indicators.py`, `sec_edgar.py`, `fred_macro.py`); LLM synthesizes memos *only* when deterministic rules trip.
  - Personal-scope fail-closed barrier (`classify_data_scope` -> `403 PERSONAL_DATA_CLOUD_BLOCKED` in `ollama_client.py` & `cortex_server.py`).
- **Trade-offs & Consequences**
  - *(+)* Zero surprise overnight cloud bills; personal Vault/holdings/email never cross machine boundary.
  - *(+)* Enables deterministic unit test suites (`29` Markets + `55` core backend tests) at `$0.00`.
  - *(-)* Background local memos depend on single-node hardware speed and must use compact payloads (`<= 1800` chars) + fast non-thinking JSON mode (`think=False`) to stay within latency bounds.
- **Enterprise Transferability (CAIO Signal)**
  - Applies directly to enterprise FinOps & DLP governance (Aegis gateway pattern: cheap/local deterministic gates first, human-approved frontier spend only where proven).
