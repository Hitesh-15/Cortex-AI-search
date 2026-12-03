# PLAN-private-assistant.md

## 1. Existing Architecture (`v7.2.2` @ `ec58c63`)
Cortex (`ai.ambulkar.com`) is a zero-build Vanilla JS/CSS/HTML application paired with Python utility scripts (`cortex_bot.py`).
- **Frontend**: `index.html`, `app.js`, `styles.css`, `sw.js`, plus modular engines under `src/`:
  - `src/core/local_ai_gateway.js`: Browser-side local AI gateway targeting `http://localhost:11434` with `gpt-oss:20b` preference and `allowOpenRouterFallback: false` default.
  - `src/core/firebase_sync.js`: Currently connects Firebase Auth + **Firestore** for thread/profile sync.
  - `src/core/device_key.js` & `src/core/autonomous_bot.js`: Client vault encryption helper and autonomous briefing engine.
- **Python Utilities**: `cortex_bot.py` and `scratch/` test suites (`check_js.py`, `test_modular_runtime.py`, `test_every_feature.py`, etc.).

## 2. What We Will Add & Modify
To preserve zero-build compatibility and all `v7.2.2` working features while satisfying strict hardware-local privacy, multi-user isolation, scheduled Gmail/advisor background tasks, and Tailscale phone access, we add a pure-Python 3 modular backend alongside thin browser integration:

### New Backend Package (`private_assistant/`) & Server (`cortex_server.py`)
- `cortex_server.py`: Multi-threaded HTTP server (`ThreadingHTTPServer`) serving existing static Cortex files plus `/api/*`, `/items/<id>`, `/health`, `/help`, and `/scorecard` routes.
- `private_assistant/config.py`: Loads `.env` and per-install settings without external deps.
- `private_assistant/ollama_client.py`: Dynamic `/api/tags` model discovery, `personal` vs `public` data-scope classification, hard cloud-fallback block for personal data, actionable offline error messages.
- `private_assistant/db.py`: SQLite WAL database (`data/cortex_private.db`) with `user_id` isolation across `users`, `invites`, `user_settings`, `threads`, `notes`, `emails`, `gmail_tokens`, `items`, `action_logs`, `vault_files`, `vault_chunks`, `holdings`, `news_cards`, `advisor_suggestions`, `scorecard_ledger` (immutable append-only triggers), and `scorecard_evaluations`. Includes per-user JSON export and delete-all-my-data purge.
- `private_assistant/safety.py`: Read/summarize/alert/draft capability boundary and log/error secret+PII redaction.
- `private_assistant/guardrails.py`: Outbound URL/domain allowlist, personal-data cloud block, per-user rate limiter, structured `{ok, error, next_step}` errors, and rich state summaries.
- `private_assistant/items.py` & `private_assistant/discord_alerts.py`: Stable `/items/<id>` deep links with 404 item-not-found handling, tag-filtered short Discord alerts (zero full email bodies), and original source links.
- `private_assistant/gmail_service.py`: Strict `gmail.readonly` OAuth, Fernet-encrypted local token storage, background sync scheduler (default 15m), local summarization + 5-tag classification + local-only drafts.
- `private_assistant/network.py`: Tailscale CGNAT (`100.64.0.0/10`) and loopback (`127.0.0.1`) bind & request guard middleware.
- `private_assistant/auth.py` & `private_assistant/llm_queue.py`: Firebase ID token verification, invite-only user allowlist & admin controls, and thread-safe FIFO Ollama queue (`"busy, you're in line"`).
- `private_assistant/action_log.py`: Redacted per-user audit log + assistant log Q&A.
- `private_assistant/vault_rag.py`: Local Vault document parser (TXT, MD, CSV, DOCX, PDF, optional Tesseract OCR), Ollama/local embeddings, auto re-index on change, cited RAG answers with hard cloud block.
- `private_assistant/health.py`: `/health` JSON & HTML diagnostics dashboard.
- `private_assistant/cost_controls.py`: Public-only OpenRouter routing (cheap default model, explicit premium opt-in), month-to-date usage query, and configurable budget warnings.
- `private_assistant/advisor.py`: Stage 2 one-way market/news monitor, local holdings store, local Buffett Way 8-test checklist generator, strict public anonymizer, and Discord deep-link suggestions.
- `private_assistant/scorecard.py`: SQLite trigger-enforced append-only decision ledger, 30/90/180-day evaluation vs `SPY` buy-and-hold & vs no action, hit rate, local dollar impact, and `/scorecard` dashboard.

### Frontend, Docs & Tests
- **Modified Frontend**:
  - `src/core/local_ai_gateway.js`: Enforce `isCloudAllowed(dataScope)` hard-block, dynamic installed models, and actionable offline guidance.
  - `src/core/firebase_sync.js`: Strip Firestore SDK and all Firestore content writes; retain Firebase Auth + `getIdToken()` only.
  - `src/core/private_assistant_client.js` (new): Connects UI panels (Export/Delete-All, Onboarding Wizard, Help link, Settings model/alert/cost controls, Action Log, Vault, Advisor, Scorecard) to `cortex_server.py`.
  - `index.html`, `styles.css`, `help.html`, `app.js`, `cortex_bot.py`, `src/core/autonomous_bot.js`: Minimal additions preserving all existing DOM IDs/classes tested by `scratch/test_every_feature.py`.
- **Documentation**: `docs/TAILSCALE.md` (Windows laptop + phone + sharing + always-on setup) and `docs/BACKUP.md` (optional OFF-by-default Cryptomator + OneDrive backup guidance).
- **Tests**: Modular `unittest` suites `tests/test_req1_*.py` through `tests/test_req16_*.py` + `tests/test_dogfood_e2e.py`.
