# Cortex 🧠

> **Frontier AI Search Engine, Deep Web Knowledge Aggregator & Parallel Multi-Model Reasoning Gateway**  
> Live App: [ai.ambulkar.com](https://ai.ambulkar.com) • [Release Notes](RELEASE_NOTES.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-purple.svg)](LICENSE)
[![Stack: Vanilla JS](https://img.shields.io/badge/Stack-HTML5%20%7C%20CSS3%20%7C%20ES6%2B-blue.svg)](https://developer.mozilla.org/)
[![AI: Multi-Model Gateway](https://img.shields.io/badge/AI-Parallel%20Multi--Model%20Routing-cyan.svg)](#-features)
[![Changelog](https://img.shields.io/badge/Changelog-Updated%20v7.3.5-emerald.svg)](RELEASE_NOTES.md)

Cortex is a state-of-the-art AI search engine, autonomous deep research workstation, installable Android/iOS PWA, and multi-format deliverable studio. It synthesizes real-time facts across **10 to 20+ verified web sources**, delivers an authoritative **4-Part Structured Answering Framework** (Direct Answer First ➔ Structured Concept Bullets ➔ Context Narrative ➔ Key Takeaway Card), compiles comprehensive executive whitepapers, generates downloadable presentation slide decks (`.pptx`) and Word documents (`.docx`), executes parallel multi-model reasoning across frontier LLMs (**Claude Sonnet 5, Gemini 3.7 Flash, GPT-4o, DeepSeek R1**) or `$0.00` local models, and operates **local-first by default**, with an optional self-hosted **Private Personal Assistant** (`cortex_server.py` + local **SQLite WAL** + local **Ollama** over Tailscale) and **Auth-only Google Firebase** sign-in (zero Firestore content writes).

---

## 🏗 Architecture & Real-Time Research Pipeline

```mermaid
flowchart TD
    subgraph AuthBoundary["1. Access, Auth & Privacy Boundary"]
        TS["Tailscale WireGuard (100.64.0.0/10) + Loopback (127.0.0.1 Gmail OAuth)"]
        FBAuth["Firebase Auth-Only (Google / Email • Zero Firestore Writes)"]
        SessionCookie["HttpOnly Fernet cortex_session Cookie + Live Invite Allowlist"]
        LocalVault["Browser WebCrypto Vault (PBKDF2 100k + AES-256-GCM)"]
        TS --> FBAuth --> SessionCookie
        LocalVault -.->|"Public Key Unlock Only"| PublicLLM
    end

    subgraph LiveFeeds["2. Unified Live Online Trends & Market Telemetry"]
        ClockEngine["1000ms Precision Clock + UTC Prompt Anchor (15m Cache TTL)"]
        UnifiedTrends["Unified Client Trend Pipeline (Zero Host Divergence)<br/>Finance: Yahoo Benchmark RSS via api.rss2json.com + Entity Diversity<br/>Web/Academic/Code/Memos: 7-Day HN Algolia (points > 15)"]
        LiveTickers["8 Live Market Tickers (Zero Hardcoded Fallbacks)<br/>Backend: /api/market/tickers • Static: CoinGecko Spot ('—' when offline)"]
        ClockEngine --> UnifiedTrends & LiveTickers
    end

    subgraph Ingestion["3. Topic Desks, Intent Routing & Data Classification"]
        UserQ["User Query / 5 Pure Topic Desks / @mentions / /commands"]
        DeliverableRouter{"Deliverable Intent?<br/>(Slides, Whitepaper, Deck, Compute)"}
        ScopeClassifier{"Data Scope Classifier<br/>(Personal vs. Public Web)"}
        UserQ --> DeliverableRouter
        DeliverableRouter -->|"Standard Answer"| ScopeClassifier
    end

    subgraph PublicPath["4A. Public Scope (data_scope = public)"]
        WebCrawler["Parallel Public Web Crawler<br/>(DuckDuckGo, Wikipedia, HN Algolia, OpenAlex, Domain Indexes)"]
        PublicLLM["Public AI Router<br/>1. OpenRouter (POST /api/public/chat or Settings Key)<br/>2. Direct Cloud Models (@opus, @sonnet, @gemini, @parallel, @compare)<br/>3. Explicit Local Ollama or Instant Free Neural Engine"]
        ScopeClassifier -->|"Public Web & Live Trends"| WebCrawler --> PublicLLM
    end

    subgraph PersonalPath["4B. Personal Scope (data_scope = personal — Cloud Hard-Blocked)"]
        SQLiteDB["Local SQLite WAL (data/cortex_private.db)<br/>Users • Invites • Threads • Notes • Emails • Items • Holdings • Action Log • Scorecard"]
        OllamaQueue["FIFO OllamaRequestQueue -> Local Ollama (localhost:11434 • gpt-oss:20b)"]
        PrivateAutomations["Private Assistant Automations<br/>gmail.readonly Sync (15m) • Local Drafts • Private Vault RAG<br/>Discord Alerts -> /items/<id> Deep Links • Stage 2 Advisor & /scorecard (SPY)"]
        ScopeClassifier -->|"Gmail, Vault, Notes, Holdings, Logs"| OllamaQueue
        OllamaQueue <--> SQLiteDB
        PrivateAutomations <--> OllamaQueue
        PrivateAutomations <--> SQLiteDB
    end

    subgraph Presentation["5. 4-Part Answer Engine, Deliverables & Adaptive UI"]
        AnswerEngine["4-Part Structured Answer Engine + Clickable Citations<br/>Watchdog Bot & 50-Site Directory (Strict Live-Source Mode)"]
        DeliverableSuite["5-Stage Agent Stepper + Executive Whitepaper (.docx) + 16:9 Slides (.pptx)"]
        ResponsiveUI["Responsive OLED Obsidian UI + Mobile PWA (sw.js bypasses /api/)"]
        PublicLLM --> AnswerEngine
        OllamaQueue --> AnswerEngine
        DeliverableRouter -->|"Deliverable Intent"| DeliverableSuite
        AnswerEngine & DeliverableSuite --> ResponsiveUI
    end
```

---

## ✨ Key Features

### Research & Live Intelligence
- 🎯 **4-Part Structured Answering Framework**: Direct executive lead answer with inline citations `[1][2]`, topical subheadings with bold concept bullets, cohesive context synthesis, and distinct Key Takeaway cards (omitted on direct factual and math lookups).
- 🧠 **Strict Public vs. Personal AI Routing**: Public web searches and live trends route automatically to **OpenRouter** (`POST /api/public/chat` or Settings key), direct cloud models (`@opus`, `@sonnet`, `@gemini`, `@parallel`, `@compare`), or fast on-device synthesis (`<1s`); personal data (`email`, `vault`, `notes`, `holdings`, `logs`) is hard-blocked from cloud (`403 PERSONAL_DATA_CLOUD_BLOCKED`) and runs strictly on **local Ollama (`gpt-oss:20b`)**.
- 📡 **Unified Live Online Trends & Zero Hardcoded Data**: One identical client-side trend pipeline across `ai.ambulkar.com` and local/Tailscale hosts (Yahoo Finance benchmark RSS via `api.rss2json.com` with entity diversity + 7-day HN Algolia `points > 15` feeds) paired with 8 live market tickers (`/api/market/tickers` / CoinGecko; `—` when offline — never fabricated).
- 📁 **5 Pure Topic Desks & Parallel Web Retrieval**: Dedicated **Market & Web**, **Financial Markets**, **Academic & Research**, **Engineering & Code**, and **Executive Memos** desks backed by parallel DuckDuckGo, Wikipedia, Hacker News, OpenAlex, and domain sources.
- ⚡ **Smart Intent-Based Deliverable Suite & Exports**: Automatically generates Executive Whitepapers (`.docx`) and interactive 16:9 Presentation Slide Decks (`.pptx`) when deliverable intent is detected, plus 1-click Markdown (`.md`), Print/PDF, and clipboard export.
- ⚖️ **Head-to-Head Comparison, Live Watchdog Bot & 50-Site Curated Directory**: Side-by-side model/topic comparison (`@compare`), stateful page-diff & topic monitoring with live-source-only briefs (zero synthetic metrics), and a 50-site institutional link & SEC EDGAR CIK directory.

### Private Personal Assistant & Security (`cortex_server.py`)
- 🔐 **Auth-Only Firebase Sign-In, `HttpOnly` Sessions & Local SQLite WAL**: Zero Firestore content writes. Firebase handles sign-in and issues 7-day Fernet-encrypted `HttpOnly` `cortex_session` cookies (with live SQLite invite-revocation checks), cross-origin public config sync, and 1-click **Disconnect**, **Export My Data**, and **Delete All My Data**.
- 📧 **Read-Only Gmail Triage & Local Drafts**: Fernet-encrypted `gmail.readonly` OAuth (via companion `127.0.0.1` loopback callback + signed state), 15-minute scheduled sync, local Ollama summarization into 5 tags (`job/career`, `bills`, `deliveries`, `promos`, `needs-reply`), and local-only reply drafts.
- 🔔 **Tag-Filtered Discord Phone Alerts & `/items/<id>` Deep Links**: Concise alerts (never full email bodies) linking directly to `http://<tailscale-ip>:8080/items/<id>` with explicit 404 handling for missing items.
- 📂 **Private Local Vault RAG**: Offline chunking and Q&A across local `TXT`, `MD`, `CSV`, `DOCX`, and `PDF` files with exact `[file — page/section]` citations.
- 📈 **Stage 2 Private Advisor & Immutable Prove-It Scorecard (`/scorecard`)**: Local holdings matching, Buffett Way 8-test checklist, strict public anonymizer, and SQLite trigger-enforced append-only ledger evaluated at 30/90/180 days vs. `SPY` and vs. no action.
- 🛡️ **Tailscale Isolation, Multi-User Queue, Action Log, `/health` & PWA**: Tailscale CGNAT/loopback binding, invite-only per-user isolation, FIFO `OllamaRequestQueue`, redacted Action Log Q&A, live `/health` & `/help` dashboards, Settings `.env` hydration, and an installable zero-build Vanilla HTML5/CSS3/ES6+ PWA (`sw.js` bypassing `/api/`).

---

## 🔒 Privacy & Data Storage Model (Private Assistant v7.3.5)

- **100% Local Personal Data (SQLite + Local Ollama)**: Chat threads, notes, email summaries, local drafts, Vault documents, holdings, Action Logs, and the immutable Prove-It Scorecard live strictly on your laptop in SQLite (`data/cortex_private.db`) and run exclusively against local Ollama (`http://localhost:11434`, default `gpt-oss:20b`). Cloud fallback is hard-blocked in code (`403 PERSONAL_DATA_CLOUD_BLOCKED`) for personal data.
- **Firebase Auth-Only (Zero Firestore Content Writes)**: Google/Email Firebase sign-in is used **strictly for authentication, `HttpOnly` session cookies (`cortex_session`), and ID tokens** across Tailscale multi-user sessions. Zero personal content ever leaves to Firestore.
- **Public-Only Optional OpenRouter (`POST /api/public/chat`)**: Public web searches & live trends route to OpenRouter when configured in Settings or `.env` (or fast client synthesis otherwise), keeping personal data strictly offline on Ollama.
- **Privacy Controls**: Per-user **Export My Data** (JSON) and **Delete All My Data** endpoints (`/api/data/export`, `/api/data/all`).

---

## 🛡️ Private Personal Assistant Mode (`cortex_server.py`)

Run Cortex as a private Tailscale-accessible assistant hosted on your Windows laptop:

```powershell
# 1. Configure local environment
copy .env.example .env
# Edit .env with your Tailscale IP (CORTEX_HOST), Firebase Project ID, ADMIN_EMAIL,
# Fernet TOKEN_ENCRYPTION_KEY, secondary Gmail OAuth keys (gmail.readonly), and DISCORD_WEBHOOK_URL.

# 2. Ensure Ollama is running locally with gpt-oss:20b (or any model from `ollama list`)
ollama serve

# 3. Start the Private Personal Assistant server
python cortex_server.py
```

Key capabilities & routes:
- `/health` & `/health?format=json`: Live server, Tailscale bind safety, SQLite, Ollama, Gmail, Vault, and queue health.
- `/help`: Troubleshooting guide for Ollama, Windows AC sleep/lid settings, Tailscale, Gmail OAuth, and Discord alerts.
- `/items/<id>`: Stable Discord alert deep links (+ clear 404 page for missing items).
- `/scorecard`: Immutable append-only Prove-It Scorecard comparing calls at 30/90/180 days vs `SPY` and vs no action.
- `/api/public/chat` & `/api/market/tickers`: Public-only OpenRouter chat endpoint (`data_scope="public"` enforced) and live 8-symbol market quote feed for the header ticker strip.
- Guides: [Tailscale & Always-On Windows Laptop Setup](docs/TAILSCALE.md) • [Optional Encrypted Vault Backup (Cryptomator)](docs/BACKUP.md).

---

## 📅 Release Notes & Daily Updates

We maintain a comprehensive changelog documenting all daily, weekly, and monthly improvements:
👉 **[View Full Release Notes & Changelog (RELEASE_NOTES.md)](RELEASE_NOTES.md)**

---

## 🚀 Quick Start

1. Clone the repository:
   ```bash
   git clone https://github.com/Hitesh-15/Cortex-AI-search.git
   cd Cortex-AI-search
   ```
2. Serve locally with any static web server:
   ```bash
   python -m http.server 5173
   ```
3. Open [http://localhost:5173](http://localhost:5173) in your browser.

---

## 🧪 Automated Testing

Run the automated test suites to verify backend contracts, JS syntax, and the 58-step browser UI regression suite:
```powershell
# 1. JS syntax & runtime check
python scratch/check_js.py

# 2. Private Assistant backend & guardrail tests (Requirements 1-16 + dogfood E2E)
python -m unittest discover -s tests -v

# 3. Full 58-check Headless Browser UI Regression Suite
python scratch/test_every_feature.py
```

---

## 📜 License

This project is licensed under the [MIT License](LICENSE) — free to use and modify for open-source contributions and portfolio showcases.
