# Cortex System Architecture (`v7.4.13`)

Cortex (`github.com/Hitesh-15/Cortex-AI-search`) is a zero-build, local-first research engine operating across four isolated surfaces: the public static product (`ai.ambulkar.com`), its public Cloudflare Worker proxy (`cortex-demo-proxy`), the synthetic case-study showcase (`lab.ambulkar.com`), and the private owner laptop server (`cortex_server.py`) with local Ollama, SQLite WAL, and the Markets `v7.4` worker.

## Multi-Surface Component Architecture

```mermaid
flowchart TB
    subgraph PublicWeb["Public Static Client (ai.ambulkar.com - GitHub Pages)"]
        UI["Spotlight Research UI, Frontier Dock and Follow-Up Threads"]
        Delegation["Static data-* Event Delegation (ui_event_delegation.js)"]
        Sanitizer["Fail-Closed HTML Sanitizer (html_sanitizer.js)"]
        PublicSandbox["Code Runner Disabled (Laptop Only Notice)"]
    end

    subgraph Worker["Public Cloudflare Worker (cortex-demo-proxy)"]
        WorkerAPI["/api/demo/{chat,models,tickers,sources,status}"]
        KV["Workers KV (Model Catalog, Tickers, Source Cache and Daily Caps)"]
        PublicFeeds["Allowlisted HTTPS Sources (Wikipedia, OpenAlex, HN Firebase, Yahoo RSS)"]
    end

    subgraph Lab["Case-Study Showcase (lab.ambulkar.com - Firebase Hosting Spark)"]
        Showcase["Synthetic showcase/site Bundle (sample data only)"]
        LabGuard["Fail-Closed Guard (showcase/demo_mode.py)"]
    end

    subgraph Laptop["Private Owner Laptop Server (cortex_server.py - Loopback + Tailscale CGNAT)"]
        LocalCSP["Exact-Host CSP Injector (_apply_local_server_csp)"]
        OwnerAPI["/api/owner/{ping,threads,public-chat} (32+ char X-Cortex-Owner-Token)"]
        PrivateAPI["Private API (/api/vault/*, /api/gmail/*, /api/holdings, /api/scorecard)"]
        MarketsAPI["Markets API (/api/markets/{status,watchlist,signals,feedback,chart,run,backtest})"]
    end

    subgraph LocalStorage["Local-First Runtime and Persistence ($0.00)"]
        DB["SQLite WAL (data/cortex_private.db + Immutable Attribution Ledger)"]
        Ollama["Local Ollama (gpt-oss:20b, Private Scopes Only)"]
        Vault["Local Vault Directory (TXT, MD, CSV, DOCX, PDF)"]
    end

    subgraph MarketsWorker["Isolated Markets v7.4 Worker (scripts/run_markets_job.py)"]
        Scheduler["Windows Task Scheduler (US ET, NYSE Calendar, Wake Catch-up)"]
        Feeds["Bounded Public Feeds (Stooq CSV, Yahoo Chart Fallback, SEC EDGAR, FRED)"]
        Rules["Deterministic Indicators and 7 Trigger Rules (Anti-Look-Ahead)"]
        Attribution["Trigger-Only Ollama Decision Memo, 5/day + 7d Hygiene, Sunday Self-Review"]
    end

    UI --> Delegation
    UI --> Sanitizer
    UI --> PublicSandbox
    UI -->|"Strict CSP: no *.ts.net, no API keys"| WorkerAPI
    WorkerAPI --> KV
    WorkerAPI -->|"Cache-first 60/visitor, 2000/day"| PublicFeeds
    WorkerAPI -->|"Chat caps: 600 tok, 10/visitor, 100/day, $5/mo"| OpenRouter["OpenRouter (Dynamic Cheap Models <= $0.50/$2.50 per 1M)"]

    Showcase -.->|"Link only (no live AI panel)"| UI
    LabGuard --> Showcase

    LocalCSP --> OwnerAPI
    OwnerAPI --> DB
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

## Surface Breakdown

1. **Public Static Client (`ai.ambulkar.com`, GitHub Pages):**
   - Zero-build ES6+ vanilla JS/HTML/CSS (`index.html`, `app.js`, `src/`), zero API keys stored in browser or `localStorage`.
   - Strict `<meta>` Content-Security-Policy (`default-src 'self'`; `script-src 'self' https://cdn.jsdelivr.net https://cdnjs.cloudflare.com`; `style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://cdnjs.cloudflare.com`; `connect-src 'self' https://cortex-demo-proxy.ambulkar.workers.dev`; `object-src 'none'`; `base-uri 'self'`) — no `'unsafe-inline'` in `script-src`, no `'unsafe-eval'`, and no `https://*.ts.net`.
   - All interactive controls route through static `data-*` event delegation (`src/core/ui_event_delegation.js`), zero inline `on*=` attributes remain across HTML/JS, and `src/sandbox/code_sandbox.js` disables live JS execution on the public site with a visible `"Code runner is available only on the owner's laptop."` notice.
   - `src/core/owner_backend_client.js` skips `*.ts.net` probes on public origins (`isLaptopServerOrigin()`) and displays `"Laptop answers are available when Cortex is opened from the laptop server."`.
2. **Public Cloudflare Worker (`cortex-demo-proxy`, `workers/demo_proxy_core.js`):**
   - Serves `POST /api/demo/chat` and `GET /api/demo/{models,tickers,sources,status}` for exact allowlisted origins (`https://ai.ambulkar.com` and localhost; `https://lab.ambulkar.com` excluded).
   - Holds `OPENROUTER_API_KEY` solely as a Worker secret. Git intentionally keeps `DEMO_PROXY_ENABLED = "false"` and `preview_urls = false` in `workers/wrangler.toml`, while the live Cloudflare deployment sets `DEMO_PROXY_ENABLED = "true"`.
   - Visitor chat enforces dynamic price-capped cheap model selection (`<= $0.50/$2.50` per 1M; `openrouter/auto` is not permitted), `600` max output tokens, `10` requests/visitor/day, `100` requests/day global, and `$5/mo` spend cap.
   - `GET /api/demo/sources` fetches only HTTPS allowlisted hosts (`en.wikipedia.org`, `api.openalex.org`, `hacker-news.firebaseio.com`, `feeds.finance.yahoo.com`) with `redirect: "manual"`, `256 KB` max body, `3.5s` timeout, zero API keys, and **cache-first KV quota counting** (`60` upstream misses/visitor/day and `2,000`/day global, tracked per `kind` [`search` vs `trending`]; cache hits do not increment counters).
3. **Synthetic Case-Study Showcase (`lab.ambulkar.com`, Firebase Hosting Spark):**
   - Serves only the static `showcase/site/` bundle on `$0.00/mo` Spark hosting with strict headers in `firebase.json` (`Content-Security-Policy` with `default-src 'self'`, `script-src 'self'`, `connect-src 'self'`, `frame-ancestors 'none'`).
   - Uses synthetic fixtures labeled `"sample data"`, enforces the fail-closed `showcase/demo_mode.py` guard, and exposes no live AI endpoints.
4. **Private Owner Laptop Server (`cortex_server.py`, Loopback + Tailscale CGNAT):**
   - `_apply_local_server_csp()` injects only the exact configured owner `.ts.net` hostname (via `CORTEX_OWNER_TAILNET_HOST` or `CORTEX_TAILSCALE_BASE_URL`; zero `ts.net` sources if unset), plus Firebase Auth (`www.gstatic.com`, `identitytoolkit.googleapis.com`, `securetoken.googleapis.com`) and local Ollama (`http://localhost:11434`, `http://127.0.0.1:11434`) — never `'unsafe-inline'` in `script-src` and never `'unsafe-eval'`.
   - `/api/owner/*` requires exact origin matching and a minimum 32-character per-device `X-Cortex-Owner-Token` (`CORTEX_OWNER_TOKEN`, checked via `hmac.compare_digest`).
   - Provides last-edit-wins cross-device thread sync (`/api/owner/threads`) backed by local SQLite WAL, multi-turn follow-up context grounding, private Vault RAG, read-only Gmail sync, and the isolated Markets `v7.4` worker.

## Security, Privacy & Spend Invariants

1. **Fail-Closed XSS & URL Defense:** `formatAIResponseHTML` escapes raw model text first; `sanitizeModelAnswerHTML`, `sanitizeSyncedStep`, `safeSanitizeGatewayHtml`, and `isSafeHttpUrl` fail closed to `escapeHTML` / `https?://` whenever `CortexSanitizer` is missing or throws. Trending cards, citation previews, slash commands, library cards, auth alerts, and onboarding items escape or use `textContent` across every sink.
2. **Strict Cloud Isolation (`OLLAMA_CLIENT`):** All personal scopes (`email`, `notes`, `threads`, `vault`, `holdings`, `plans`, `logs`) execute exclusively on local Ollama (`gpt-oss:20b`) and local SQLite WAL. Automated market scans set `allow_cloud_fallback=False` and `cloud_verdict=None`.
3. **Spend Circuit Breakers:** Global `CLOUD_CALLS_ENABLED` kill switch gates laptop/local cloud LLM calls; Worker KV caps bound public chat and source fetches; every external market HTTP request routes through `MarketsHttpClient` with `OutboundGuard` allowlists, per-run (`40`) and per-day (`300`) call caps, bounded retries/backoff, `10s` HTTP timeouts, and `MARKETS_ENABLED=false` fail-closed kill switch.
4. **Immutable Decision Accountability:** `signal_attribution_ledger` is protected by SQLite `BEFORE UPDATE` and `BEFORE DELETE` triggers (`ABORT`), preventing retrospective editing of frozen snapshots, prices, or AI verdicts. Human feedback (`Useful`, `Acted`, `Noise`) lives in `signal_human_feedback` and 30/90/180-day outcomes vs. `SPY` in `signal_attribution_evaluations`.
5. **Anti-Look-Ahead Guarantees:** SEC XBRL facts filter strictly on `filed <= evaluation_date`, indicators & chart overlays compute strictly chronologically on `bars[:i+1]`, and historical backtests replay those exact frozen constraints.
6. **Repository Hygiene:** `.githooks/pre-commit` (`100755`) invokes `scripts/pre_commit_hygiene.py` (blocking secrets, personal emails, non-example `*.ts.net` hostnames, and Rule-8 terms), `requirements.txt` contains runtime/test dependencies only (with `selenium` in `requirements-dev.txt`), and `.wrangler/` / `workers/.wrangler/` are gitignored.
