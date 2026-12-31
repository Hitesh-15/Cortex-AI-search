# Public Demo Proxy

GitHub Pages (`ai.ambulkar.com`) serves static files. It cannot keep a secret. Any key placed in `index.html`, `app.js`, or a committed `.env` can be downloaded by every visitor.

Live visitor answers therefore go through a small Cloudflare Worker (`https://cortex-demo-proxy.ambulkar.workers.dev`). The Worker reads `OPENROUTER_API_KEY` from a Worker secret only. The static site never sees that key, and browser API keys are not used.

## Current State & Safe Defaults

- **Deployed in Cloudflare:** `https://cortex-demo-proxy.ambulkar.workers.dev` (enabled in the live Cloudflare environment).
- **Default in git:** `workers/wrangler.toml` intentionally keeps `DEMO_PROXY_ENABLED = "false"` so forks or accidental bare deploys fail closed (`503 DEMO_DISABLED`) and cannot spend money unexpectedly.
- **Model policy:** On visitor requests, the Worker selects active cheap OpenAI or Google text models from OpenRouter's free live catalog (hard-capped at `<= $0.50/$2.50` per 1M tokens, with automatic fallback to a second candidate and `openai/gpt-4o-mini` offline fallback). `openrouter/auto` is not permitted.
- **Caps:** `$5.00/month`, `10` AI requests per visitor/day, `100` AI requests/day global, `600` max output tokens, plus uncached `/api/demo/sources` limits (`20`/visitor/day, `150`/day global in the KV-budget hardening branch).
- **Free-tier KV safety:** Public read-only caches (tickers, frontier/visitor catalogs, sources) use isolate memory + Cloudflare Cache API (`0` KV writes in `fix/worker-kv-budget-and-sources`); chat and source counters stay consolidated under the `1,000` KV writes/day free-tier cap (`<= 351` worst-case writes/day) and fail closed before any paid OpenRouter call if KV cannot be read or written.

See [docs/deployment/PART-B-DEPLOY.md](deployment/PART-B-DEPLOY.md) for the single approved Windows PowerShell deployment runbook and free post-deploy checks.
