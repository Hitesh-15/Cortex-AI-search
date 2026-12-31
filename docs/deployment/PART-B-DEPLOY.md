# Part B — Public Demo Proxy Deployment Runbook

> **STATUS: DEPLOYED & ENABLED IN CLOUDFLARE; `"false"` BY DESIGN IN GIT.** The live Cloudflare Worker at `https://cortex-demo-proxy.ambulkar.workers.dev` has `DEMO_PROXY_ENABLED` enabled in its deployed environment, while `workers/wrangler.toml` in public git intentionally keeps `DEMO_PROXY_ENABLED = "false"` as a safe fail-closed default so forks or accidental bare deploys cannot spend money unexpectedly. When enabled, `POST /api/demo/chat` serves `Live Intelligence` under hard caps; when set to `"false"`, chat returns **Live demo is off** (`503 DEMO_DISABLED`) and the page shows a source summary. Do **not** commit `"true"` or any API key into git.

The public site (`ai.ambulkar.com`) is static GitHub Pages. The demo Worker holds `OPENROUTER_API_KEY` as a Cloudflare secret. No API keys are stored in the browser or `localStorage`. On visitor requests, the Worker dynamically selects active cheap OpenAI or Google text models from OpenRouter's free live catalog (hard-capped at `<= $0.50/$2.50` per 1M tokens, with automatic fallback to a second candidate and `openai/gpt-4o-mini` offline fallback). `openrouter/auto` is not permitted.

DNS for `ambulkar.com` stays on Google Cloud DNS. Use the `workers.dev` address (`https://cortex-demo-proxy.ambulkar.workers.dev`). You do **not** need a custom route such as `ai.ambulkar.com/api/*`.

Spend and rate-limit counters use Workers KV (free tier; Durable Objects are not used). Keep total KV writes below the free `1,000` writes/day limit: public tickers, model catalogs, and source responses use free edge/in-memory caching (`fix/worker-kv-budget-and-sources`), consolidating worst-case daily KV writes to `<= 351/day`. Chat fails closed (`503 SPEND_STORE_UNAVAILABLE`) before any paid OpenRouter call if spend counters cannot be read or written.

---

## 1. One-Time Setup Reference (Already Completed)

These resources already exist on the free Cloudflare Workers plan (listed here for disaster recovery only):

1. Free Cloudflare account (`https://dash.cloudflare.com/sign-up`) — do **not** add `ambulkar.com` DNS to Cloudflare.
2. Node.js LTS + Wrangler (`npm install -g wrangler` and `wrangler login`).
3. KV namespace binding `DEMO_KV` already configured in `workers/wrangler.toml` (`id = "6a93fd5d2e8144baa1be218b16c60c85"`).
4. Secrets stored strictly in Cloudflare (never in git):
   ```powershell
   cd workers
   wrangler secret put OPENROUTER_API_KEY
   # Optional private salt for visitor IP hashing:
   wrangler secret put DEMO_VISITOR_SALT
   ```
5. Static site target already configured in `src/core/demo_proxy_client.js`:
   ```javascript
   const DEMO_PROXY_BASE_URL = "https://cortex-demo-proxy.ambulkar.workers.dev";
   ```

---

## 2. Single Approved Deployment Procedure (Preserves Your Live Toggle)

Never edit `DEMO_PROXY_ENABLED = "false"` in `workers/wrangler.toml` just to deploy code. Always choose the exact command matching your intended live state:

### A. Routine Code Deploy (Preserve Current Live On/Off State)

Use `--keep-vars` so Cloudflare keeps the currently deployed `DEMO_PROXY_ENABLED` setting intact:

```powershell
cd workers
wrangler deploy --keep-vars
```

### B. Explicitly Deploy with Live Demo ON (Without Editing Git)

```powershell
cd workers
wrangler deploy --var DEMO_PROXY_ENABLED:true
```

*(Alternatively, toggle `DEMO_PROXY_ENABLED` to `true` in Cloudflare Dashboard -> Workers & Pages -> `cortex-demo-proxy` -> Settings -> Variables and redeploy.)*

### C. Emergency Kill Switch — Turn Live Demo OFF Immediately

A bare `wrangler deploy` deploys git's safe default (`DEMO_PROXY_ENABLED = "false"`):

```powershell
cd workers
wrangler deploy
```

*(Or set `DEMO_PROXY_ENABLED` to `false` in Cloudflare Dashboard -> Workers & Pages -> `cortex-demo-proxy` -> Settings -> Variables.)*

---

## 3. Post-Deploy Verification ($0.00 — Free Endpoints Only)

Do **not** test deploys by calling `POST /api/demo/chat` in scripts. Verify strictly against these free endpoints in Windows PowerShell:

```powershell
$base = "https://cortex-demo-proxy.ambulkar.workers.dev"
$hdr = @{ Origin = "https://ai.ambulkar.com" }

# 1. Status: confirm ok=true, configured=true, expected enabled=true/false, no secret leaked
Invoke-RestMethod -Uri "$base/api/demo/status" -Headers $hdr | ConvertTo-Json -Depth 4

# 2. Tickers: confirm 8 market instruments load cleanly
(Invoke-RestMethod -Uri "$base/api/demo/tickers" -Headers $hdr).tickers.PSObject.Properties.Name

# 3. Sources: confirm HTTP 200 and non-empty trending items (fixes pre-deploy 404)
$src = Invoke-RestMethod -Uri "$base/api/demo/sources?kind=trending&mode=web" -Headers $hdr
"sources ok=$($src.ok) count=$($src.items.Count) cached=$($src.cached)"

# 4. Models: confirm free frontier catalog responds
$mod = Invoke-RestMethod -Uri "$base/api/demo/models" -Headers $hdr
"models ok=$($mod.ok) families=$($mod.latest_by_family.Count) cached=$($mod.cached)"
```

Expected:
- Status returns `ok: true`, `configured: true`, `monthly_budget_usd: 5`, `max_daily_requests: 100`, and your intended `enabled` boolean (`true` if live, `false` if paused).
- Tickers returns all 8 keys (`gold`, `silver`, `copper`, `oil`, `sp500`, `nasdaq`, `us10y`, `vix`).
- Sources returns `ok=True` and `count >= 1` with **no 404**.
- Running any command a second time returns `cached=True` using edge/in-memory caching with zero extra KV writes.

---

## 4. What Stays Unchanged

- `workers/wrangler.toml` keeps `DEMO_PROXY_ENABLED = "false"` in git.
- Google Cloud DNS for `ambulkar.com` stays untouched (no custom Worker route).
- The private laptop server (`cortex_server.py`), Tailscale, and `data/cortex_private.db` stay disconnected from this Worker.
- Caps remain: `$5.00/month`, `10` AI requests per visitor/day, `100` AI requests/day global, and `600` max output tokens.
