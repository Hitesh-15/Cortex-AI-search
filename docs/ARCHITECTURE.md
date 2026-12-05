# Cortex System Architecture

Cortex (`github.com/Hitesh-15/Cortex-AI-search`) is a zero-build, local-first intelligence engine paired with a private personal assistant (`cortex_server.py`) and an isolated `v7.4.0` Markets & Decision Attribution worker.

## High-Level Component Architecture

```mermaid
flowchart TB
    subgraph Client["Zero-Build Browser Client (index.html, app.js, src/)"]
        UI["Spotlight Research UI & Compute Sandbox"]
        AuthUI["Firebase Auth-Only Identity & HttpOnly Session"]
        Stage2UI["Private Stage 2 Modal (Vault, Advisor, Watchlist, Signals & On-Demand Charts)"]
    end

    subgraph Server["Local Assistant Server (cortex_server.py - Tailscale CGNAT + Loopback)"]
        PublicAPI["/api/public/chat (Manual Cloud Escalation Under Hard Budget Caps)"]
        PrivateAPI["Private API (/api/vault/*, /api/gmail/*, /api/holdings, /api/scorecard)"]
        MarketsAPI["Markets API (/api/markets/{status,watchlist,signals,feedback,chart,run,backtest})"]
    end

    subgraph LocalStorage["Local-First Runtime & Persistence ($0.00)"]
        DB["SQLite WAL (data/cortex_private.db + Immutable Attribution Ledger)"]
        Ollama["Local Ollama (gpt-oss:20b, Cloud Blocked for Personal/Holdings Scopes)"]
        Vault["Local Vault Directory (TXT, MD, CSV, DOCX, PDF)"]
    end

    subgraph MarketsWorker["Isolated Markets v7.4 Worker (scripts/run_markets_job.py)"]
        Scheduler["Windows Task Scheduler (US ET, NYSE Calendar, Wake Catch-up)"]
        Feeds["Bounded Public Feeds (Stooq CSV, Yahoo Chart Fallback, SEC EDGAR <=8 req/s, FRED)"]
        Rules["Deterministic Indicators & 7 Trigger Rules (Anti-Look-Ahead)"]
        Attribution["Trigger-Only Ollama Decision Memo, 5/day + 7d Hygiene, Sunday Self-Review"]
    end

    UI -->|"Public queries (manual-only)"| PublicAPI
    AuthUI --> PrivateAPI
    Stage2UI --> MarketsAPI
    Stage2UI -->|"Lazy-loaded on click only (Apache-2.0 + offline canvas fallback)"| Stage2UI

    PrivateAPI --> DB
    PrivateAPI --> Ollama
    PrivateAPI --> Vault
    MarketsAPI --> DB
    MarketsAPI --> Feeds

    Scheduler -->|"Kill switch: MARKETS_ENABLED"| Feeds
    Feeds --> Rules
    Rules -->|"Only when rule trips"| Attribution
    Attribution --> Ollama
    Attribution --> DB
```

## Security, Privacy & Spend Invariants

1. **Strict Cloud Isolation (`OLLAMA_CLIENT`):** All personal scopes (`email`, `notes`, `threads`, `vault`, `holdings`, `plans`, `logs`) execute exclusively on local Ollama (`gpt-oss:20b`) and local SQLite WAL. Automated market scans set `allow_cloud_fallback=False` and `cloud_verdict=None`.
2. **Spend Circuit Breakers:** Every external market HTTP request routes through `MarketsHttpClient` with `OutboundGuard` allowlists, per-run (`40`) and per-day (`300`) call caps, bounded retries/backoff, `10s` HTTP timeouts, and a global fail-closed kill switch (`MARKETS_ENABLED=false`).
3. **Immutable Decision Accountability:** `signal_attribution_ledger` is protected by SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers (`ABORT`), preventing retrospective editing of frozen snapshots, prices, or AI verdicts. Human feedback (`Useful`, `Acted`, `Noise`) lives in `signal_human_feedback` and 30/90/180-day outcomes vs. `SPY` in `signal_attribution_evaluations`.
4. **Anti-Look-Ahead Guarantees:** SEC XBRL facts filter strictly on `filed <= evaluation_date`, indicators & chart overlays compute strictly chronologically on `bars[:i+1]`, and historical backtests replay those exact frozen constraints.
