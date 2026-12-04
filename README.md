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

- 🎯 **4-Part Structured Answering Framework**: Direct, authoritative executive lead answers with bold core facts, topical subheadings with scannable bullet points led by bold concept labels (`<strong>Concept:</strong> Explanation`), cohesive narrative context syntheses, and dedicated Key Takeaway cards (`.cortex-takeaway-card`).
- 📁 **Pure Research Topic Desks**: Left sidebar navigation is strictly dedicated to subject-matter domains (**Market & Web**, **Financial Markets**, **Academic & Research**, **Engineering & Code**, **Executive Memos**) with zero artificial mode clutter.
- ⚡ **Smart Intent-Based Deliverable Suite**: Automatically launches the 5-stage autonomous execution stepper, Executive Whitepaper (`.docx`), and Interactive 16:9 Presentation Deck (`.pptx`) when user queries ask for presentations, slide decks, slides, or whitepapers—no manual mode toggling required.
- 🧠 **Autonomous Reasoning Effort Allocation**: Removed the manual "Effort: Auto / Low / Medium / High" dropdown menu. The system autonomously resolves and scales reasoning depth, test-time compute tokens, and web crawl width dynamically on every query without user friction.
- 📊 **Interactive In-App Slide Viewer & 1-Click Deck Generator**: 16:9 widescreen presentation viewer with dark titanium theme, diamond glyph bullet hierarchy, takeaway callouts, slide counter, and 1-click native Microsoft PowerPoint export.
- 🖥️ **Large Monitor & Ultrawide Alignment Engine**: Full layout alignment across 27-inch (`1240px`), 33"/34" ultrawide (`1420px`), and 4K displays with synchronized vertical bounding guidelines between header tickers, suggested prompts, memo answers, and search dock.
- 📱 **Installable Android & iOS PWA (`sw.js` + `pwa_manager.js`)**: Full-screen standalone app support on Android (Chrome/Edge 1-tap Install) and iOS (Safari Share ➔ Add to Home Screen) with `viewport-fit=cover`, safe-area insets, and network-first offline shell caching.
- ⏱️ **Live 1-Second Precision Clock & Recency Anchoring**: Continuous 1000ms temporal clock engine injecting live UTC ISO-8601 timestamps and local timezone into all LLM prompts, with 15-minute cache TTL eviction and 1-click header clock sync.
- 🔑 **Universal WebCrypto Auth Vault (AES-256-GCM + PBKDF2)**: Bank-grade client-side key encryption. Unlock your frontier models using a memorable PIN on any device without copying raw API keys.
- 🔐 **Auth-Only Firebase Sign-In & Local SQLite Storage**: Local-first by default (zero cloud storage for guests). Google/Email Firebase sign-in handles authentication and `HttpOnly` session cookies (`cortex_session`) across Tailscale & localhost while all threads, notes, settings, holdings, and logs stay strictly in local SQLite (`data/cortex_private.db`) — with 1-click **Disconnect** (clears local & server Firebase web config), **Export My Data**, and **Delete All My Data**.
- 🎨 **2026 Modern Design & UI/UX Revamp**:
  - **OLED Void Backdrop (`#030712`)**: Atmospheric radial glow meshes and sleek dark mode aesthetics.
  - **Glassmorphism 2.0**: High-clarity frosted glass blurs (`backdrop-filter: blur(28px) saturate(190%)`), specular inner highlights, and translucent borders.
  - **Floating Spotlight Command Dock**: Multi-line elastic search bar with quick model chips, file attachments, and comparison triggers.
  - **Bento-Box Research Viewport**: Scannable briefing cards, interactive citation badges `[1]`, `[2]`, horizontal sources ribbon with real domain favicons, and unified telemetry.
- ⚡ **Zero-Boilerplate Dynamic Factual Synthesis**: Automatically extracts and synthesizes authentic news quotes, statistics, and domain facts from live crawled web sources in free/offline mode.
- 🌐 **Deep Web Crawler (20+ Sources per Query)**: Simultaneously crawls and cross-references DuckDuckGo, Wikipedia, HackerNews, Reuters, Bloomberg, ArXiv, MIT Technology Review, Nature, SEC EDGAR, GitHub, StackOverflow, and PubMed.
- ⚖️ **Head-to-Head Comparison Mode**: Compare two technologies, companies, or frameworks side-by-side with structured trade-off matrices (`React vs Vue`, `NVDA vs AMD`).
- 🌅 **Executive Daily Digest**: Generates instant multi-domain briefings spanning AI Frontier Models, Distributed Cloud Infrastructure, and Capital Markets with concrete metrics.
- 📥 **Executive Memo Export Suite**: Instant Markdown (`.md`) download, multi-page clean print/PDF generation, and 1-click rich text clipboard copy.
- 🔔 **Autonomous Topic Tracker**: Continuous background monitoring with instant Discord alerts on breaking news.
- 📱 **Responsive Dark Glassmorphic Design**: Built purely with high-performance Vanilla HTML5, CSS3, and ES6+ JavaScript optimized across desktop, ultrawide, tablet, and mobile viewports.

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
