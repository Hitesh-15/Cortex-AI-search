# BUILD.md — Cortex Public Site Honesty, Public Demo Proxy & Cross-Device Threads

> **Status: Approved (2026-12-10) — Executing Phase 2 (Part A only on `fix/public-fallback-honesty`)**
> Part A is implemented first as PR 1. Parts B and C will start on separate branches only after Part A PR review. Nothing is merged or deployed automatically.

---

## 1. Scope, Branching & Hard Rules

### Delivery Sequence (Separate Branches & PRs from Latest `origin/main` = `5ac6400`)
| PR Order | Part | Feature Branch | Release Version | Prerequisite |
| :--- | :--- | :--- | :--- | :--- |
| **PR 1** | **Part A:** Public Site Honesty + Owner Browser Key | `fix/public-fallback-honesty` | `v7.4.1` | User approves `BUILD.md` |
| **PR 2** | **Part B:** Public Demo Proxy for Visitors | `feat/public-demo-proxy` | `v7.4.2` | PR 1 opened (or branched after Part A) |
| **PR 3** | **Part C:** Cross-Device Search Threads (Laptop + Phone) | `feat/cross-device-threads` | `v7.4.3` | PR 1 opened (independent of Part B) |

### Hard Invariants (Enforced Across Parts A, B, and C)
1. **Zero Keys in Repo, Static Assets, JS Source, Logs, or Public `.env`:** Never store or log any OpenRouter key in the repo, GitHub Pages files, JS source, server logs, or `.env.example`. The sole exception is an owner-entered key stored locally in that browser's `localStorage["ambu_key_openrouter"]` (Part A Story 5), which is transmitted **only** to `https://openrouter.ai`.
2. **Private Server Isolation:** `cortex_server.py` stays bound strictly to `127.0.0.1` and Tailscale CGNAT (`100.64.0.0/10`) — never exposed to the public internet.
3. **Zero Personal Data to Cloud:** Personal data (Gmail, Private Vault files, notes, holdings, private threads) NEVER leaves local SQLite / local Ollama and is NEVER sent to OpenRouter or the public demo proxy.
4. **No Legacy Relay / No Firestore Writes:** Keep `CortexLiveSyncEngine.RELAY_DISABLED = true` (`ntfy.sh` stays dead). Never write threads or settings to Firestore; Firebase remains strictly Auth sign-in (`getIdToken()`).
5. **No Paid Host Provisioning:** Use Cloudflare Workers Free Plan for Part B with no paid host, no billing dependency, and no automatic account creation or deployment.
6. **Dual Changelog Updates on Every PR:** Every PR updates both `RELEASE_NOTES.md` (repo changelog) and `#releaseNotesModal` in `index.html` (in-app release notes) with its new version entry (`v7.4.1`, `v7.4.2`, `v7.4.3`), plus `PROGRESS.md`.
7. **Branch + PR + Full Tests Only:** Never merge PRs or deploy sites (`ai.ambulkar.com`, `lab.ambulkar.com`, `ambulkar.com`, or proxy). Follow the `GEMINI.md` 5-role workflow (`Builder -> Reviewer + Safety & Spend Auditor -> Commit`, pre-commit hook `.githooks/pre-commit` active) and paste full test results in each PR description.

---

## 2. Part A — Public Site Honesty + Owner Browser Key (`fix/public-fallback-honesty`, `v7.4.1`)

### Problem Summary (Observed Today on `ai.ambulkar.com` for `"Nano Banana 3"`)
1. `src/core/local_ai_gateway.js` (`tryDeskAnswer`) sets `cloudCallsEnabled = false` by default (`!hasBackend` and `!serverConfigLoaded`) and returns `isOpenRouterNotice: true`, `modelUsed: "Extractive Fallback (Cloud Calls Disabled)"`, `error: "Cloud LLM calls are disabled by global kill switch (CLOUD_CALLS_ENABLED=false)."`.
2. `app.js` (`~4315–4320`) unconditionally renders an `<h4>OpenRouter Server Key Ready</h4>` blue card whenever `localRoute.isOpenRouterNotice` is true — even on static GitHub Pages with no backend — followed by `"Extractive Fallback (No AI Key)"` in `renderUnifiedTelemetryBar` (`app.js:4177–4195`).
3. `app.js` (`3506–3539`, `7582–7588`) attaches `metaPoints` and `metaComments` from HN Algolia directly after `"Primary source on <strong>blog.google</strong>"` without attributing them to Hacker News (`(1,259 upvotes, 575 comments)` appears as `blog.google` engagement).
4. `app.js` (`generateRelatedQuestions`, `9143–9155`) triggers Frontier LLM templates mentioning `"SWE-bench Verified"` and `"chain-of-thought verification"` on queries like `"Nano Banana 3"` because retrieved snippets contain broad terms like `"Gemini"`, `"Google"`, `"AI"`, or `"model"`.
5. On the static public site (`!hasBackend`), even if the owner saved a personal key in `localStorage["ambu_key_openrouter"]`, `decidePublicCloudRoute` (`local_ai_gateway.js:592–626`) blocks `browser_direct` because `CortexBrowserSpendGuard.cloudCallsEnabled` defaults to `false` when no `/api/config` backend exists; Settings (`index.html:833–851`) also lacks a dedicated **Remove key** button.

### Architecture & Flow (Part A)

```
Query on Public/Local Page
  │
  ├─ Personal Scope? ──► Local Ollama only (never cloud)
  │
  └─ Public Scope (`dataScope = "public"`)
       │
       ├─ Backend Connected (`hasBackend = true`, loaded via `/api/config`):
       │    ├─ `openRouterConfiguredInEnv && cloudCallsEnabled` ──► Route: `server` (`/api/public/chat`)
       │    │    Status: "OpenRouter Server Key Ready"
       │    ├─ `openRouterConfiguredInEnv && !cloudCallsEnabled` ─► Route: `cloud_disabled`
       │    │    Status: "Key found, cloud calls switched off"
       │    ├─ `hasBrowserCloudKey && allowDirectBrowserCloud && cloudCallsEnabled` ─► Route: `browser_direct`
       │    │    Status: "Using your OpenRouter key"
       │    └─ Otherwise ──► Local Ollama (if enabled) or Source Summary (`extractive`)
       │
       └─ Static Public Site (`hasBackend = false`, `!serverConfigLoaded`):
            ├─ Owner saved key (`ambu_key_openrouter` present):
            │    └─ Route: `browser_direct` (Direct `openrouter.ai` call under `CortexBrowserSpendGuard` caps)
            │       Status: "Using your OpenRouter key"
            │       Footer: Model + prompt/completion/total tokens + cost (or estimated) + latency
            │
            └─ Visitor without saved key:
                 └─ Route: `public_extractive` (Source Summary — zero cloud calls)
                    Status: "Live AI answers aren't on for this public demo yet. Showing a summary of the sources."
                    Single label: "Source Summary (Extractive)"
```

#### Story-by-Story Design
1. **Story 1 — Single Honest Status Line & No Contradictory Model Labels:**
   - Update `src/core/local_ai_gateway.js` (`decidePublicCloudRoute` & `tryDeskAnswer`):
     - Return structured fields on every non-LLM/fallback result: `statusLine`, `noticeTitle`, `routeMode` (`"public_extractive" | "server" | "cloud_disabled" | "browser_direct" | "local_ollama" | "extractive"`), and a single clean `modelUsed`.
     - **State Matrix:**
       - Static site (`!hasBackend`), no saved key: `routeMode = "public_extractive"`, `statusLine = "Live AI answers aren't on for this public demo yet. Showing a summary of the sources."`, `modelUsed = "Source Summary (Extractive)"`. Zero `"OpenRouter Server Key Ready"` heading, zero `"CLOUD_CALLS_ENABLED=false"` error.
       - Backend present (`hasBackend === true`) with `openRouterConfiguredInEnv === true && cloudCallsEnabled === true`: `"OpenRouter Server Key Ready"` ONLY when both flags are true and sign-in/call needs attention.
       - Backend present (`hasBackend === true`) with `openRouterConfiguredInEnv === true && cloudCallsEnabled === false`: `noticeTitle = "Key found, cloud calls switched off"`, `statusLine = "Key found, cloud calls switched off. Showing a summary of the sources."`, `modelUsed = "Source Summary (Cloud Calls Off)"`.
       - Owner browser key active (`routeMode = "browser_direct"`): `statusLine = "Using your OpenRouter key"`, telemetry bar shows single model name + token breakdown + cost + latency.
       - Backend present (`hasBackend === true`) without env key (`!openRouterConfiguredInEnv`): clear local/source-summary state without claiming any server key exists.
   - Update `app.js` (`~4280–4372` and `renderUnifiedTelemetryBar` `4177–4195`, plus `updateGatewayStatusBadge` `9430–9464`):
     - Replace the hardcoded `"OpenRouter Server Key Ready"` banner (`app.js:4316`) with conditional rendering driven by `localRoute.noticeTitle` / `localRoute.statusLine` and render ONE neutral/info notice card (or concise single status line) with no contradicting `"Extractive Fallback (No AI Key)"` footer suffix.

2. **Story 2 — Honest Engagement Attribution (`blog.google` vs Hacker News):**
   - In `app.js` (`3506–3539`, HN Algolia retrieval, and `7573–7590`, grounded lead builder):
     - Tag HN Algolia entries with `engagementSource: "Hacker News"` alongside `hnDiscussionUrl`.
     - Format external domain attribution explicitly so HN engagement never appears as the target publisher's metrics:
       - If `nonStubSource.metaPoints > 0 && nonStubSource.hnDiscussionUrl`:
         render ` (<a href="${escapeHTML(nonStubSource.hnDiscussionUrl)}" target="_blank" rel="noopener noreferrer">HN: ${pts.toLocaleString()} points, ${cmts.toLocaleString()} comments</a>).`
       - Otherwise: drop engagement numbers cleanly (`.`).
     - Update `app.js:3512` and `app.js:3514–3516` so snippet strings also say `HN: <pts> points, <cmts> comments` instead of attributing upvotes directly to `dom` (`blog.google`).

3. **Story 3 — Topic-Grounded Follow-Up Suggestions:**
   - Refactor `generateRelatedQuestions(query, focusMode, answerHTML, sources, previousSteps)` in `app.js` (`~8949–9255`):
     - Add a topic-grounding helper (`buildSourceGroundedFollowUps(query, coreSubject, sources, learnedEntities)`) that inspects retrieved `sources` (`title`, `snippet`, `urlTopicContext`, `domain`) to generate domain-authentic follow-ups anchored to actual entities/concepts in the retrieved articles (e.g. image quality/resolution/editing workflow/licensing for image generation tools like `"Nano Banana 3"`, or earnings/valuation/segment revenue/catalysts for stock tickers like `"AAPL"`).
     - Add an explicit **Image / Video / Multimodal Generative Media** classification branch (`nano banana`, `image generation`, `text-to-image`, `diffusion`, `imagen`, `midjourney`, `flux`, `dall-e`, `video generation`) evaluated *before* any LLM coding/reasoning branch.
     - Tighten Branch 13 (Frontier LLM Reasoning, `app.js:9143–9155`) so `"SWE-bench Verified"` and `"chain-of-thought verification"` only appear when coding/reasoning-LLM signals (`swe-bench`, `chain of thought`, `reasoning model`, `coding agent`, `llm benchmark`) are verified AND NOT contradicted by image/media generation or stock-ticker/finance signals.
   - Extend `test_prompt_relevance.py` with:
     - `"Nano Banana 3"` test case (asserting zero `"SWE-bench"` and zero `"chain-of-thought"`, plus topic grounding to image generation/retrieved sources).
     - Non-AI stock ticker test case (`"AAPL"`, asserting finance relevance and zero LLM/SWE-bench templates).

4. **Story 4 — Local `cortex_server.py` Parity:**
   - Preserve all existing local SQLite, Ollama, `/api/config`, and `/api/public/chat` server behavior; only `/api/config`-driven status text in browser UI becomes clearer (`"OpenRouter Server Key Ready"` vs `"Key found, cloud calls switched off"`).

5. **Story 5 — Owner Saved Browser Key Direct Route, Token/Cost Telemetry & Remove Key:**
   - **Routing & Kill Switch Compatibility:**
     - In `src/core/local_ai_gateway.js` (`decidePublicCloudRoute`): when `!hasBackend && !serverConfigLoaded && hasBrowserCloudKey` (static public site where no backend `.env` kill switch exists), return `{ route: 'browser_direct', skipServerCap: false, ownerBrowserKey: true }`.
     - When `hasBackend === true` or `serverConfigLoaded === true`: keep `CLOUD_CALLS_ENABLED` fail-closed behavior (`cloudCallsEnabled === false` -> `'cloud_disabled'`), so `test_step4_global_kill_switch_blocks_browser_gateway_and_providers` continues to pass 100%.
     - In `src/core/browser_spend_guard.js`:
       - Pass `isOwnerStaticMode: (!hasBackend && !serverConfigLoaded)` inside `enforceBrowserCloudSpendCap`; when `serverConfigLoaded` is false AND caller explicitly passes `ownerKeyMode: true` (direct owner browser key on static host), `checkAndReserve` still enforces hard caps (`<= 150 calls/day`, `<= $10.00/month`) without tripping on unconfigured server state, while if `serverConfigLoaded === true && cloudCallsEnabled === false` it ALWAYS blocks fail-closed.
       - Add `settle(reservedUsd, actualUsd, nowMs)` so the reserved worst-case amount is reconciled with actual token/OpenRouter cost after response.
   - **Provider Telemetry & Pricing (`app.js:5252–5432` and `4295–4372`):**
     - Measure `const t0 = Date.now()` around `callOpenRouterProvider` (`latencyMs = Math.max(1, Date.now() - t0)`).
     - Request `stream_options: { include_usage: true }` in streaming payloads; parse `json.usage` from SSE tail chunk or non-streaming JSON.
     - Read `promptTokens`, `completionTokens`, `totalTokens`; read OpenRouter `usage.cost` when numeric (`costSource = "openrouter"`), else compute from `KNOWN_MODEL_RATES` / `CortexBrowserSpendGuard` (`costSource = "estimated"`).
     - Settle spend in `CortexBrowserSpendGuard.settle(...)`.
     - Render single consistent status line `"Using your OpenRouter key"`, exact `modelUsed`, `"<prompt> in / <completion> out (<total> total tokens)"`, `"$<cost>"` (suffixed `(estimated)` when `costSource === "estimated"`), and `"<latencyMs> ms"`.
   - **Settings `"Remove key"` Control (`index.html:~833` & `app.js:~9553–9780`):**
     - Add `<button type="button" id="btnRemoveApiKey" class="btn-secondary" onclick="removeOpenRouterApiKey()">Remove key</button>` next to **Test Key** (`#btnTestApiKey`).
     - `removeOpenRouterApiKey()` removes `localStorage["ambu_key_openrouter"]`, clears `appState.settings.apiKeys.openrouter`, clears `#apiKeyInput.value`, clears runtime `CortexAuthVault` key if active, updates `#apiKeyStatusMessage` to `"Removed OpenRouter key from this browser."`, and refreshes `updateGatewayStatusBadge()` so subsequent searches immediately revert to visitor source summary.

### Response / Answer Object Fields (Part A)
| Field | Type | Description |
| :--- | :--- | :--- |
| `statusLine` | `string` | Single non-contradictory status line shown to user |
| `routeMode` | `string` | `"public_extractive" \| "server" \| "cloud_disabled" \| "browser_direct" \| "local_ollama" \| "extractive"` |
| `modelUsed` | `string` | Exact model ID (`openrouter/auto`, `google/gemini-2.5-flash`, `Source Summary (Extractive)`, etc.) |
| `promptTokens` | `number` | Input tokens reported by OpenRouter (or `0` in extractive mode) |
| `completionTokens` | `number` | Output tokens reported by OpenRouter (or `0` in extractive mode) |
| `totalTokens` | `number` | `promptTokens + completionTokens` |
| `costUSD` | `number` | Reported OpenRouter USD cost or computed fallback cost |
| `costSource` | `string` | `"openrouter" \| "estimated" \| "free"` |
| `latencyMs` | `number` | End-to-end call latency in milliseconds |

6. **Story 6 — `"X"` Source Labels & URL Normalization (`app.js`, `src/core/local_ai_gateway.js`, `src/core/autonomous_bot.js`):**
   - `formatSourceDomainLabel` displays `"X"` (never `"twitter.com"`) for any `twitter.com`, `x.com`, `mobile.twitter.com`, or `t.co` source across chips, source drawers, citation popovers, primary-source attribution, thread history, and follow-up suggestions.
   - `normalizeSourceUrl` rewrites `twitter.com` / `www.twitter.com` / `mobile.twitter.com` links to `x.com` preserving path, query, and hash (keeping `t.co` shortlinks untouched).
7. **Story 7 — Honest `"Running on local Ollama"` Status (`src/core/local_ai_gateway.js`, `src/core/private_assistant_client.js`, `app.js`, `index.html`):**
   - Show `"Running on local Ollama"` strictly after Ollama actually responds (`detectModels`, `completeRaw`, `askLocalOllama`, or backend `/health` `ollama.status === 'ok'`). On `ai.ambulkar.com` where Ollama is unreachable, show the Story 1 honest fallback (`"Live AI answers aren't on for this public demo yet. Showing a summary of the sources."`).
8. **Sidebar Footer Cleanup & Host-Aware Layouts (`index.html`, `app.js`, `src/core/autonomous_bot.js`):**
   - Merged `Executive Daily Digest` into the `Research Bot` modal (`#btnBotGenerateDigest`: `"Generate today's digest"` calling `generateExecutiveMorningDigest()`). Renamed sidebar button to `Research Bot` (`#btnOpenAutonomousBot`) and removed duplicate digest/bot triggers.
   - Private/local or Tailscale host (`hasBackend = true`): footer shows `Private Vault & Advisor` + `Research Bot`.
   - Public static site (`!hasBackend`): hides `Private Vault & Advisor` & `Research Bot` scheduler (and timer never auto-starts), showing a single on-demand `Daily Digest` button (`#btnGenerateMorningDigest`) that runs under owner-key/demo caps.
   - Updated `test_sidebar_desks.py` and `test_cortex_ui.py` to test both layouts.

### Files Touched (Part A)
- `src/core/local_ai_gateway.js`
- `src/core/browser_spend_guard.js`
- `src/core/private_assistant_client.js`
- `src/core/autonomous_bot.js`
- `app.js`
- `index.html` (Settings **Remove key**, `?v=7.4.1`, `Research Bot` / `Daily Digest` sidebar + modal, `v7.4.1` `#releaseNotesModal` card)
- `test_prompt_relevance.py`, `test_sidebar_desks.py`, `test_cortex_ui.py`
- `tests/test_part_a_honesty.py` (new mocked `$0.00` unit suite)
- `RELEASE_NOTES.md`, `PROGRESS.md`

---

## 3. Part B — Public Demo Proxy (`ai.ambulkar.com`) & Case Study (`lab.ambulkar.com`) (`feat/part-b-demo-proxy`, `v7.4.2`) *(Coded — Not Deployed)*

### Purpose of Each Public Site
- **`ai.ambulkar.com` (Product):** Live public search & AI workstation where visitors ask real public questions and see real AI answers with exact **model, prompt/completion/total tokens, cost (`openrouter` or `estimated`), and latency (`ms`)**, plus a real-time **Aggregate Demo Status Panel**.
- **`lab.ambulkar.com` (Case Study for Hiring Managers):** Architectural showcase explaining how Cortex is engineered (architecture, privacy boundary, global kill switch, spend caps, ADRs) and demonstrating private features (Health, Scorecard, Attribution, FinOps, Gmail) strictly on **synthetic fixtures**, with every panel explicitly labeled **"sample data"**. It links directly to `ai.ambulkar.com` for live visitor questions and has **no live AI synthesis panel of its own**.
- **Privacy Isolation Invariant:** Neither `ai.ambulkar.com` nor `lab.ambulkar.com` nor the demo proxy EVER connects to the private Cortex server, Tailscale, `data/cortex_private.db`, or the local laptop `.env`.

### Why GitHub Pages Cannot Run the Proxy
GitHub Pages (`ai.ambulkar.com`) is a static file host with no server-side runtime and no private secret environment variables; any secret or `.env` published there is publicly downloadable over HTTPS. Therefore, live visitor inference requires a small stateless proxy running on a free serverless host capable of holding secrets.

### Demo Proxy Architecture (`Cloudflare Workers Free Plan`)
- **Single Proxy Serving `ai.ambulkar.com`:**
  - Target runtime: **Cloudflare Workers Free Plan** (`workers/demo_proxy.js` + `workers/wrangler.toml` + setup guide `docs/deployment/PART-B-DEPLOY.md` — **do NOT create accounts or deploy automatically**). Counters use **Workers KV** (included on the free plan). Durable Objects are not used because they require the paid plan. KV is eventually consistent; at `100` requests/day that is an acceptable bound.
  - Secret handling: Reads `OPENROUTER_API_KEY` solely from a **Cloudflare Worker secret** (`wrangler secret put OPENROUTER_API_KEY`). Hitesh will bind his OpenRouter key (which already carries an OpenRouter-side usage limit), while the proxy independently enforces its own **`$5.00/month` hard cap** so visitors cannot exhaust the full key limit. The key is NEVER embedded in JS, NEVER logged, and NEVER returned in any response or error payload.
  - Default fail-closed flag: **`DEMO_PROXY_ENABLED = false`** (Worker var / KV flag). When disabled or when any cap is hit, the proxy returns a structured JSON error (`503 DEMO_DISABLED` / `429`) and **does NOT call OpenRouter**; the page shows one clear message and falls back cleanly to the source summary.
- **Origin & Method Security:**
  - CORS & Origin allowlist: `https://ai.ambulkar.com`, `https://lab.ambulkar.com`, and `http://localhost` / `http://127.0.0.1` (`*` wildcard rejected fail-closed with `403 ORIGIN_NOT_ALLOWED`).
- **Caps & Cheap-Model Allowlist:**
  - **Model allowlist:** Visitors may use only fixed, named cheap models (`google/gemini-2.5-flash`, `openai/gpt-4o-mini`). `openrouter/auto` is not permitted, because it can route a visitor to any model, including expensive ones, and is rejected with every other unlisted model (`400 OPENROUTER_MODEL_NOT_ALLOWED`).
  - **Output token ceiling:** `600` max output tokens (`max_tokens <= 600`).
  - **Per-visitor daily cap:** `10` requests per visitor per day (tracked via daily ephemeral hashed key `SHA-256(daily_salt + CF-Connecting-IP)` inside Cloudflare KV / Durable Object with automatic daily TTL expiration — never persisted as raw IP).
  - **Global daily request cap:** `100` requests per day total across all visitors.
  - **Hard monthly USD budget:** `$5.00/month` total demo spend (reserves worst-case/model rate before OpenRouter `fetch`, settles actual/estimated USD immediately after response).
  - **Zero Question Storage:** The proxy NEVER stores, logs, or writes visitor questions or answers anywhere (zero analytics logs of prompt text, zero writes to `data/cortex_private.db`).
- **Browser -> Proxy Flow (`src/core/demo_proxy_client.js`, `src/core/local_ai_gateway.js`, `app.js`):**
  1. Browser sends **only** `{ "question": "<trimmed public query>", "model"?: "google/gemini-2.5-flash" | "openai/gpt-4o-mini" }` to `POST <WORKER_URL>/api/demo/chat` (never personal data, emails, vault docs, or holdings). Visitors may use only fixed, named cheap models.
  2. Worker validates `Origin`, `DEMO_PROXY_ENABLED`, `OPENROUTER_API_KEY` presence, `question` length (`<= 1000` chars), model allowlist, per-visitor (`10/day`), global daily (`100/day`), and `$5.00/month` budget atomically.
  3. Worker calls `https://openrouter.ai/api/v1/chat/completions` with `max_tokens <= 600` (single grounded public web prompt), measures `latency_ms`, reads `usage.prompt_tokens`, `usage.completion_tokens`, `usage.total_tokens`, and OpenRouter's `usage.cost` (`cost_source: "openrouter"`). If `usage.cost` is omitted, Worker computes USD from token counts and allowlist rates and sets `cost_source: "estimated"`.
  4. Worker updates aggregate counters (`spend_today_usd`, `spend_month_usd`, `requests_today`, `latency_sum_ms`, `latency_count`, `models_used` counts) and returns `{ ok, answer, model, prompt_tokens, completion_tokens, total_tokens, cost_usd, cost_source, latency_ms }`.
  5. Frontend renders the answer, exact model, token breakdown (`prompt / completion / total`), cost (explicitly labeled `"estimated"` when `cost_source === "estimated"`), and latency (`ms`).

### Aggregate Demo Status Panel (`ai.ambulkar.com`)
- New lightweight panel on `ai.ambulkar.com` fed by `GET <WORKER_URL>/api/demo/status` with **real aggregate numbers only**:
  - **Live status:** `on` / `off` (`enabled`)
  - **Spend today & MTD vs cap:** `spend_today_usd`, `spend_month_usd`, and `monthly_budget_usd` (`5.00`)
  - **Requests remaining today:** `requests_remaining_today` (`100 - requests_today`, bounded `>= 0`)
  - **Average latency:** `avg_latency_ms`
  - **Models used:** `models_used` (e.g. `{ "google/gemini-2.5-flash": 12 }`)
- **Zero PII / Visitor Data:** Never returns or tracks visitor questions, prompts, answers, IP addresses, user IDs, or visitor hashes.

### `lab.ambulkar.com` Boundary (`showcase/site/`)
- Uses the existing `showcase/site/` static bundle (`demo-data.json` synthetic fixtures), `showcase/demo_mode.py` fail-closed startup guard, and `docs/deployment/LAB-DEPLOYMENT-PLAN.md` (separate Firebase project on Spark free plan).
- Every demo panel stays strictly labeled **"sample data"**, preserves the fail-closed guard (refuses live `.env` / `cortex_private.db`), includes no live AI chat/OpenRouter panel of its own, and links to `https://ai.ambulkar.com` for live visitor questions.

### Exact JSON Contracts & Files for Part B *(Coded — Not Deployed)*
- **`POST /api/demo/chat` (`200 OK`):**
  ```json
  {
    "ok": true,
    "answer": "...",
    "model": "google/gemini-2.5-flash",
    "prompt_tokens": 312,
    "completion_tokens": 184,
    "total_tokens": 496,
    "cost_usd": 0.000554,
    "cost_source": "openrouter",
    "latency_ms": 842
  }
  ```
- **`GET /api/demo/status` (`200 OK`):**
  ```json
  {
    "ok": true,
    "enabled": false,
    "configured": true,
    "spend_today_usd": 0.0042,
    "spend_month_usd": 0.184,
    "monthly_budget_usd": 5.00,
    "requests_today": 14,
    "max_daily_requests": 100,
    "requests_remaining_today": 86,
    "avg_latency_ms": 790,
    "models_used": { "google/gemini-2.5-flash": 14 }
  }
  ```
- **Part B Files (implemented, not deployed):**
  - `workers/demo_proxy.js` and `workers/demo_proxy_core.js` (Worker + CORS, caps, cost calculator, aggregate status endpoint)
  - `workers/wrangler.toml` (non-secret config with `DEMO_PROXY_ENABLED = "false"` and a KV id placeholder)
  - `docs/DEMO_PROXY.md` and `docs/deployment/PART-B-DEPLOY.md` (why GitHub Pages cannot hold secrets, and the numbered setup steps — no account creation or deployment performed)
  - `src/core/demo_proxy_client.js` (`DEMO_PROXY_BASE_URL` is the single proxy URL setting; empty until the owner pastes a workers.dev URL)
  - `src/core/local_ai_gateway.js`, `app.js`, `index.html` (`v7.4.2` UI + Demo Status Panel + release notes). A saved owner key stays on `browser_direct`.
  - `showcase/site/index.html` & `tests/test_showcase.py` (`lab.ambulkar.com` stays `"sample data"` with a link to `ai.ambulkar.com` and no live AI panel)
  - `tests/test_demo_proxy.py` (`$0.00` mocked Worker/JS/Python test suite)
  - `RELEASE_NOTES.md`, `PROGRESS.md`

---

## 4. Part C — Laptop Route and Cross-Device Threads (`feat/part-c-sync-no-browser-key`, `v7.4.3`) *(Coded — Not Deployed)*

The browser no longer stores an OpenRouter key. The owner laptop, reached over Tailscale HTTPS, answers with the key in its `.env`. If that laptop is unreachable within 1.2 seconds, the page uses the Part B demo proxy, then a source summary. Threads sync only to `/api/owner/threads` on that laptop. The same thread id keeps the newer `updatedAt` (last edit wins). A tie keeps the laptop copy.

## 4a. Original Part C plan — Continue a Search Across Laptop & Phone (`feat/cross-device-threads`, `v7.4.3`)

### Problem Summary (Observed Today)
- `src/core/firebase_sync.js` calls `pushAllLocalThreads()` after Google/Email sign-in (`324`, `361`), which only pushes `appState.threads` via `POST /api/threads` (`saveThread`).
- `src/core/private_assistant_client.js` has `saveThread()` (`69–85`) and `deleteThread()` (`87–91`), but **never** calls `GET /api/threads` on page load or sign-in (`onSignedIn` only calls `syncSessionCookie`, `loadInstalledModels`, `checkOnboarding`).
- `private_assistant/db.py` (`upsert_thread`, lines `467–497`) blindly overwrites `messages_json = excluded.messages_json`, so if Device A and Device B both modify the same thread ID offline or concurrently before fetching, one device can silently overwrite the other device's messages!

### Architecture & Flow (Part C)
```
Laptop Browser (localhost:8080)  ◄──►  cortex_server.py (127.0.0.1 + Tailscale CGNAT)  ◄──►  SQLite WAL `threads` table
                                              ▲                                                    (Strict `user_id` scoping)
Phone Browser (https://<tailnet>:8080) ───────┘

Page Load / Sign-In Sequence:
  1. Verify auth (`cortex_session` cookie or Firebase `getIdToken()`)
  2. Call `GET /api/threads` (pull remote SQLite threads for `uid`)
  3. Merge `localThreads` (`localStorage["ambu_threads"]`) + `remoteThreads` via `CortexThreadMerge.mergeThreadLists(...)`
  4. Persist merged list locally (`appState.threads` + `localStorage["ambu_threads"]`), re-render sidebar + active thread viewport
  5. Push any locally-newer or local-only threads/steps back to `POST /api/threads`
  6. Whenever either device adds/completes a search step: stamp `stepId` + `createdAtMs`, set `thread.updatedAt`, POST to `/api/threads`, and reconcile response (server also merges on `upsert_thread`!)
```

### Deterministic Thread & Message Merge Algorithm (`src/core/thread_merge.js` & `private_assistant/db.py`)
1. **Identity & Deletion Boundary:**
   - Every thread is keyed by `id` (e.g., `thread_<ts>_<rand>` or existing `thread_<ts>`).
   - Explicitly deleted thread IDs trigger `DELETE /api/threads/<id>` on the active server; deleted IDs recorded in a bounded local tombstone set for the session prevent re-resurrection from stale memory, while multi-device union merges all surviving threads.
2. **Thread Metadata Resolution (`mergeThread(localT, remoteT)`):**
   - Normalize timestamps (`updatedAt` ms / `updated_at` ISO) to UTC epoch milliseconds (`localMs`, `remoteMs`).
   - `title` and `focusMode` come from the side with the strictly newer `updatedAt` (ties prefer `remoteT` as canonical server record).
   - `mergedUpdatedAt = Math.max(localMs, remoteMs)`.
3. **Zero-Message-Loss Step/Message Merge:**
   - Every step/message created in `executeSearch` (`app.js:2886–2894`) gets a stable `stepId` (`step_<ts>_<cryptoRandomHex>`) and numeric `createdAtMs` (`Date.now()`).
   - For legacy steps lacking `stepId`, derive a deterministic fallback key: `${step.createdAtMs || step.timestamp || ''}::${normQuery(step.query)}`.
   - Combine `localSteps` and `remoteSteps` by step key:
     - Steps present only on Laptop -> preserved.
     - Steps present only on Phone -> preserved.
     - Steps present on both with the same key -> prefer the copy with a non-empty `answer` (or newer step `updatedAtMs` if both have answers), so an in-progress loading stub never clobbers a finished answer.
   - Sort combined steps stably by `(createdAtMs || fallbackOrderMs, originalIndex)` ascending so chronological order is deterministic across both devices.
4. **Server-Side Merge in `private_assistant/db.py` (`upsert_thread`):**
   - When `POST /api/threads` arrives with an existing `tid`:
     - Enforce `existing["user_id"] == user_id`; if owned by another user, raise `PermissionError` -> HTTP `403 FORBIDDEN_THREAD`.
     - If `messages` differ from stored `messages_json`, apply the exact same Python step-union merge (`_merge_thread_messages(existing_msgs, incoming_msgs)`) keyed by `stepId` / deterministic fallback key, and set `updated_at = max(existing.updated_at, incoming_updated_at or now)` so simultaneous writes from laptop and phone never drop either device's steps!
5. **Strict User Isolation (`cortex_server.py` + `private_assistant/db.py`):**
   - `GET /api/threads`: queries `WHERE user_id = ?` (`401` if unauthenticated).
   - `POST /api/threads`: requires authenticated `uid`; rejects cross-user `thread_id` collisions with `403 FORBIDDEN_THREAD`.
   - `DELETE /api/threads/<id>`: executes `DELETE FROM threads WHERE id = ? AND user_id = ?`; returns `404` or `deleted: false` if owned by another user.

### Response Fields Returned to Browser (Part C)
- **`GET /api/threads` (`200 OK`):**
  `{ "ok": true, "user_id": "<uid>", "threads": [ { "id": "...", "user_id": "<uid>", "title": "...", "focus_mode": "web", "messages": [ { "stepId": "...", "query": "...", "sources": [...], "answer": "...", "related": [...], "telemetry": {...}, "createdAtMs": 1733834000000, "timestamp": "..." } ], "created_at": "ISO-8601", "updated_at": "ISO-8601" } ] }`
- **`POST /api/threads` (`200 OK`):**
  `{ "ok": true, "thread": { ...same merged thread object... } }`
- **`DELETE /api/threads/<id>` (`200 OK`):**
  `{ "ok": true, "deleted": true|false }`

### Files Touched (Part C)
- `src/core/thread_merge.js` (new pure JS conflict-free thread & step merge helper)
- `src/core/private_assistant_client.js` (add `listThreads()`, `syncAndMergeThreads()`, call on load & sign-in, send `updatedAt` on `saveThread`)
- `src/core/firebase_sync.js` (pull + merge before pushing on sign-in; zero Firestore calls)
- `app.js` (hydrate session threads when backend cookie active, add `stepId` + `createdAtMs`, sync merged thread back to UI)
- `index.html` (include `src/core/thread_merge.js` + `v7.4.3` in-app release notes card)
- `private_assistant/db.py` (server-side `_merge_thread_messages` inside `upsert_thread`, preserve newer/max `updated_at`)
- `cortex_server.py` (accept optional `updated_at` / `updatedAt` in `POST /api/threads` body)
- `tests/test_cross_device_threads.py` (new `$0.00` mocked unit suite)
- `RELEASE_NOTES.md`, `PROGRESS.md`

---

## 5. Comprehensive Acceptance & Verification Plan (`$0.00` Mocked Only)

Every check runs offline using mocks (`$0.00` real API spend) and must pass before its PR is opened:

| Verification Category | Concrete Tests & Assertions | Target Files |
| :--- | :--- | :--- |
| **No Key Leakage (Static, JS, Logs, Proxy)** | Assert zero `sk-or-` / `OPENROUTER_API_KEY` in `index.html`, `app.js`, `src/`, `workers/`, HTTP/Worker logs, `/api/config`, `/api/demo/status`, and `/api/demo/chat` (both success and error JSON). Assert `CortexLiveSyncEngine.pushSync` and proxy errors strip all secrets/auth headers. | `tests/test_part_a_honesty.py`, `tests/test_demo_proxy.py`, `tests/test_spend_guards.py` |
| **Kill Switches & Spend Caps** | Assert `CLOUD_CALLS_ENABLED=false` blocks server + server-connected browser calls; assert `DEMO_PROXY_ENABLED=false` blocks Worker proxy (`503 DEMO_DISABLED`); assert per-visitor daily cap (`10/day`), global daily cap (`100/day`), monthly USD cap (`$5.00/mo`), `max_tokens <= 600`, unlisted model rejection, and disallowed `Origin` (`403 ORIGIN_NOT_ALLOWED`, only `ai.ambulkar.com`, `lab.ambulkar.com`, `localhost` allowed) all block before calling OpenRouter; assert the visitor model allowlist is only `google/gemini-2.5-flash` and `openai/gpt-4o-mini` (`openrouter/auto` is not permitted and is rejected before any OpenRouter call); assert `CortexBrowserSpendGuard` caps owner browser calls (`<=150/day`, `<=$10/mo`). | `tests/test_spend_guards.py`, `tests/test_demo_proxy.py`, `tests/test_part_a_honesty.py` |
| **Part A Honesty, Attribution, X & Ollama** | Assert static visitor sees `"Live AI answers aren't on for this public demo yet. Showing a summary of the sources."`, single `"Source Summary (Extractive)"` label, zero `"OpenRouter Server Key Ready"`; assert backend `env_key=true, cloud=false` shows `"Key found, cloud calls switched off"`; assert `"Running on local Ollama"` only shows after Ollama actually responds; assert `blog.google` never carries raw HN counts; assert `twitter.com` / `mobile.twitter.com` / `x.com` / `t.co` label as `"X"` and rewrite `twitter.com` -> `x.com`; assert both public & private sidebar footer layouts + `"Nano Banana 3"` / `"AAPL"` / `"GIL"` / `"LLM"` follow-ups. | `tests/test_part_a_honesty.py`, `test_prompt_relevance.py`, `test_sidebar_desks.py`, `test_cortex_ui.py` |
| **Owner Key Isolation & Remove Key** | Assert owner key saved in `ambu_key_openrouter` on static host uses `browser_direct` route sent ONLY to `openrouter.ai` (never logged or sent elsewhere), showing `"Using your OpenRouter key"`, model, tokens, cost (`openrouter` vs `estimated`), and latency; assert **Remove key** clears key & reverts next search to source summary. | `tests/test_part_a_honesty.py` |
| **Part B Visitor Demo Privacy, Status Panel & Lab** | Assert browser sends `{ "question": ... }` only; assert OpenRouter `usage.cost` sets `cost_source: "openrouter"`, missing `usage.cost` computes cost with `cost_source: "estimated"`; assert visitor questions are never stored in Worker state or `data/cortex_private.db`; assert `/api/demo/status` returns aggregate stats only (no questions, IPs, or visitor IDs); assert `lab.ambulkar.com` (`showcase/site/`) ships synthetic `"sample data"` only with `demo_mode.py` guard and no live AI panel. | `tests/test_demo_proxy.py`, `tests/test_showcase.py` |
| **Part C Cross-Device Sync & User Isolation** | Assert Thread saved by Client 1 loads via `GET /api/threads` on Client 2 of same `user_id`; assert concurrent edits merge keeping newer `updatedAt` and zero dropped messages; assert `firebase_sync.js` does sign-in/identity only (no Firestore thread writes); assert User B cannot read, overwrite (`403`), or delete (`deleted=false`) User A's threads. | `tests/test_cross_device_threads.py` |
| **Full Existing Regression Suite** | Run `python -m unittest discover -s tests`, `python scratch/check_js.py`, `node test_local_ai_gateway.js`, `python test_prompt_relevance.py`, `python test_sidebar_desks.py`, and `python test_cortex_ui.py`. | Existing + new test suites |

---

## 6. What Stays Undeployed & Decisions Left for Hitesh

### What Stays Undeployed
- **`https://ai.ambulkar.com`** (GitHub Pages): NOT deployed or reconfigured; waits for you to review and merge PRs.
- **`https://lab.ambulkar.com` & `https://ambulkar.com`**: Untouched; `ambulkar.com` remains on its placeholder.
- **Public Demo Proxy (Cloudflare Worker, Part B):** Coded in `workers/` with `DEMO_PROXY_ENABLED = "false"` and an empty `DEMO_PROXY_BASE_URL`. Not deployed. No account was created.
- **All 3 PRs (`Part A`, `Part B`, `Part C`):** Opened unmerged for your review.

### Approved Decisions & Extra Guardrails (2026-12-10)
1. **Phase 2 Approval:** Approved — executing Part A only (`fix/public-fallback-honesty`, `v7.4.1`, Stories 1–7 + sidebar footer cleanup). Parts B and C stay paused until Part A PR is reviewed.
2. **Part A Story 2 Attribution (Locked):** Keep `"(HN: 1,259 points, 575 comments)"` explicitly linked to the HN thread (`https://news.ycombinator.com/item?id=...`). Never attach HN numbers to the primary source (`blog.google`).
3. **Part A Extra Guardrails (Locked):**
   - **Backend routing unchanged:** When a local/private backend (`hasBackend === true`) is connected, keep the existing server routing unchanged.
   - **Key isolation proof:** Part A includes an automated test proving a saved owner key is sent ONLY to `openrouter.ai` and is never logged or included in any request to another host.
   - **Public/Private Isolation:** Never connect any public site to the private Cortex server, Tailscale, `data/cortex_private.db`, or real `.env`.
4. **Part B Target Host & Caps (Locked — Plan Only):** Cloudflare Workers free plan using `OPENROUTER_API_KEY` Worker secret (Hitesh's rate-limited OpenRouter key) + Worker's own `$5.00/mo` cap, `600` max output tokens, `10` req/visitor/day, `100` req/day total, `DEMO_PROXY_ENABLED=false` default. Visitors may use only fixed, named cheap models (`google/gemini-2.5-flash`, `openai/gpt-4o-mini`); `openrouter/auto` is not permitted on the visitor allowlist. Do not create Cloudflare accounts or deploy.
5. **Part C Extra Guardrail (Locked):** Part C may touch `src/core/firebase_sync.js` strictly for sign-in or identity — zero thread data goes to Firestore.
