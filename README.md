# Cortex 🧠

> **Frontier AI Search Engine, Deep Web Knowledge Aggregator & Parallel Multi-Model Reasoning Gateway**  
> Live App: [ai.ambulkar.com](https://ai.ambulkar.com) • [Release Notes](RELEASE_NOTES.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-purple.svg)](LICENSE)
[![Stack: Vanilla JS](https://img.shields.io/badge/Stack-HTML5%20%7C%20CSS3%20%7C%20ES6%2B-blue.svg)](https://developer.mozilla.org/)
[![AI: Multi-Model Gateway](https://img.shields.io/badge/AI-Parallel%20Multi--Model%20Routing-cyan.svg)](#-features)
[![Changelog](https://img.shields.io/badge/Changelog-Updated%20v7.3.0-emerald.svg)](RELEASE_NOTES.md)

Cortex is a state-of-the-art AI search engine, autonomous deep research workstation, installable Android/iOS PWA, and multi-format deliverable studio. It synthesizes real-time facts across **10 to 20+ verified web sources**, delivers an authoritative **4-Part Structured Answering Framework** (Direct Answer First ➔ Structured Concept Bullets ➔ Context Narrative ➔ Key Takeaway Card), compiles comprehensive executive whitepapers, generates downloadable presentation slide decks (`.pptx`) and Word documents (`.docx`), executes parallel multi-model reasoning across frontier LLMs (**Claude 3.7 Sonnet, Claude Sonnet 5, Gemini 3.7 Flash, GPT-4o, DeepSeek R1**) or `$0.00` local models, and operates **local-first by default** with optional opt-in **Google Firebase Auth & Firestore** cross-device sync.

---

## 🏗 Architecture & Real-Time Research Pipeline

```mermaid
flowchart TD
    subgraph Security["1. Universal WebCrypto Auth Vault & Zero-Config Multi-Device Sync"]
        UserPin["Master Password / PIN"]
        RawKey["OpenRouter Key (sk-or-v1-...)"]
        PBKDF2["PBKDF2 (100k Rounds + SHA-256)"]
        AESGCM["AES-256-GCM Encryption"]
        LocalVault["Encrypted Vault in localStorage"]
        QRSync["1-Second QR Code Multi-Device Sync"]
        PairCode["6-Digit Device Auto-Sync (CTX-XXXXXX)"]
        
        RawKey & UserPin --> PBKDF2 --> AESGCM --> LocalVault
        LocalVault --> QRSync & PairCode
    end

    subgraph TemporalEngine["2. Real-Time Temporal Grounding Engine"]
        ClockTick["1000ms Interval Clock Counter"]
        TimestampFormat["Live UTC ISO-8601 & Local Timezone"]
        HeaderPulse["Live Pulse Header Clock Badge"]
        PromptAnchor["System Prompt Recency Injector (2026 Grounding)"]
        
        ClockTick --> TimestampFormat --> HeaderPulse & PromptAnchor
    end

    subgraph Ingestion["3. Query Ingestion, Pure Topic Desks & Intent Routing"]
        UserQ["User Research Query / + New Search<br/>(In-Chat @mention Autocomplete • Quick Hints)"]
        TopicDesks["Sidebar Topic Desks (Pure Topics Only)<br/>(Market & Web • Financial Markets • Academic • Code • Executive Memos)"]
        IntentRouter{"Smart Deliverable Intent Classifier<br/>(Presentations, Decks, Slides, Whitepapers?)"}
        
        UserQ & TopicDesks --> IntentRouter
    end

    subgraph Crawler["4. Deep Parallel Web Crawler"]
        MultiCrawler["Multi-Engine Parallel Crawler"]
        DDG["DuckDuckGo Instant API"]
        Wiki["Wikipedia Full-Text API"]
        HN["HackerNews Algolia API"]
        DomainIdx["Global Intelligence Index<br/>(Reuters, Bloomberg, ArXiv, SEC, Nature, PubMed, GitHub)"]
        
        IntentRouter -->|Standard Search Route| MultiCrawler
        MultiCrawler --> DDG & Wiki & HN & DomainIdx
        DDG & Wiki & HN & DomainIdx --> SourcesAggregator["20+ Verified Sources Aggregator & Deduplicator"]
    end

    subgraph Gateway["5. Frontier Model & Reasoning Gateway"]
        Router["Dynamic Model Router<br/>(@opus • @sonnet • @gemini • @thinking • @compare)"]
        LocalVault -.->|PIN Unlock| Router
        PromptAnchor --> Router
        SourcesAggregator --> Router
        
        Router -->|"Ensemble Thinking Tournament"| ThinkingTournament["Stage 2: Best-of-N Tournament<br/>(Claude Opus • Claude Sonnet • Gemini Thinking • DeepSeek R1 • o3-mini)"]
        Router -->|"Parallel Pipeline"| Stage1["Stage 1: Fast Fact Extraction<br/>(Gemini 3.7 Flash)"]
        Stage1 --> Stage2["Stage 2: Deep Synthesis & Reasoning<br/>(Claude Sonnet 5)"]
        Router -->|"Comparison Mode"| Compare50["Side-by-Side Comparative Matrix<br/>(Gemini 3.7 Flash vs Claude Sonnet 5)"]
        Router -->|"Direct Model Route"| SingleModel["Frontier LLMs<br/>(Claude Opus • Claude Sonnet • Gemini Flash • Grok • OpenAI o3-mini • DeepSeek R1)"]
        Router -->|"Free Built-In Route"| FreeNeural["Cortex Free Neural Engine (Dynamic Fact Synthesis)"]
    end

    subgraph Processing["6. 4-Part Structured Answering & Deliverable Engine"]
        StructuredAnswer["4-Part Structured Answer Engine<br/>• Part 1: Direct Lead Answer (1-2 sentences with [1][2])<br/>• Part 2: Topical Subheading + Bold Concept Bullets<br/>• Part 3: Context & Real-World Implications<br/>• Part 4: Key Takeaway Card (.cortex-takeaway-card)"]
        DeliverablePipeline["Autonomous 5-Stage Deliverable Pipeline<br/>(Hypotheses ➔ Evidence ➔ Fact-Checking ➔ Whitepaper ➔ Slides)"]
        Whitepaper["Executive Whitepaper (.DOCX Export)"]
        SlideDeck["Interactive 16:9 Slide Deck (.PPTX Export)"]
        Telemetry["Dynamic Model Telemetry & USD Spend Tracker"]
        FollowUps["Dynamic Contextual Smart Follow-up Inquiries"]
        
        Stage2 --> StructuredAnswer
        SingleModel --> StructuredAnswer
        FreeNeural --> StructuredAnswer
        
        IntentRouter -->|Deliverable Intent| DeliverablePipeline
        DeliverablePipeline --> Whitepaper & SlideDeck
        StructuredAnswer --> Telemetry & FollowUps
    end

    subgraph Output["7. Multi-Device Adaptive Presentation Layer"]
        LargeMonitor["Large Monitor & Ultrawide Alignment Engine<br/>(27', 33'/34' Ultrawide, 4K Grid Alignment • Proportional Sidebar)"]
        MobilePWA["Standalone Homescreen PWA Architecture<br/>(iOS Dynamic Island / Notch & Android Safe Areas • 100dvh • 0% Overflow)"]
        ModernUI["OLED Obsidian Canvas + Glassmorphism 2.0<br/>(Floating Spotlight Dock Scrim + Bento Viewport)"]
        
        StructuredAnswer & Whitepaper & SlideDeck --> ModernUI
        ModernUI --> LargeMonitor & MobilePWA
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
- ☁️ **Opt-In Google Firebase Cloud Sync & Privacy-First Storage**: Local-first by default (zero cloud storage for guests). When you optionally sign in with Google or Email/Password, threads sync permanently in real time across Laptop, Android, and iOS under `users/{uid}/threads` isolated by Firestore Security Rules, with optional client-side `AES-256-GCM` encryption and 1-click **Wipe Cloud History**.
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

## 🔒 Privacy & Data Storage Model (Private Assistant v7.3.0)

- **100% Local Personal Data (SQLite + Local Ollama)**: Chat threads, notes, email summaries, local drafts, Vault documents, holdings, Action Logs, and the immutable Prove-It Scorecard live strictly on your laptop in SQLite (`data/cortex_private.db`) and run exclusively against local Ollama (`http://localhost:11434`, default `gpt-oss:20b`). Cloud fallback is hard-blocked in code for personal data.
- **Firebase Auth-Only (Zero Firestore Content Writes)**: Google/Email Firebase sign-in is used **strictly for authentication & ID tokens** across Tailscale multi-user sessions. Zero personal content ever leaves to Firestore.
- **Public-Only Optional OpenRouter**: OpenRouter is OFF by default and permitted strictly for non-personal public queries/news under configurable monthly budget alerts.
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

Run the automated test suites to verify element bindings, DOM structure, responsiveness, and standalone homescreen mode:
```bash
# 1. Full E2E Multi-Device Desktop, Tablet & Phone Test Suite
python test_cortex_ui.py

# 2. Standalone Homescreen PWA Mobile Viewport Audit
python test_mobile_homescreen.py
```

---

## 📜 License

This project is licensed under the [MIT License](LICENSE) — free to use and modify for open-source contributions and portfolio showcases.
