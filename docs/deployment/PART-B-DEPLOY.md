# Part B — Turn On the Public Demo Proxy

> **STATUS: DEPLOYED & ENABLED IN CLOUDFLARE; `"false"` BY DESIGN IN GIT.** The live Cloudflare Worker at `https://cortex-demo-proxy.ambulkar.workers.dev` has `DEMO_PROXY_ENABLED` enabled in its deployed environment, while `workers/wrangler.toml` in public git intentionally keeps `DEMO_PROXY_ENABLED = "false"` as a safe fail-closed default so forks or accidental deploys cannot spend money unexpectedly. When live, `POST /api/demo/chat` serves `Live Intelligence` under hard caps; when toggled to `"false"`, chat returns **Live demo is off** and the page shows a source summary. Do not paste an API key or commit `"true"` into any file that git tracks.

The public site is static GitHub Pages. The demo Worker holds the key. Visitors may use only fixed, named cheap models (`google/gemini-2.5-flash` and `openai/gpt-4o-mini`). `openrouter/auto` is not permitted.

DNS for `ambulkar.com` stays on Google Cloud DNS. Use the `workers.dev` address the deploy command prints. You do **not** need a custom route such as `ai.ambulkar.com/api/*`. That route would require moving or duplicating DNS onto Cloudflare. The static site calls the `workers.dev` URL directly. The Worker allows the site's origin.

Counters use Workers KV, which is included on the free plan. Durable Objects are not on the free plan, so they are not used. KV can lag by a moment between regions. At 100 requests a day that lag cannot run the bill up in a meaningful way. The Worker still stops before the model call when the stored counters are already at the cap.

## 1. Create a free Cloudflare account

1. Open a browser and go to `https://dash.cloudflare.com/sign-up`.
2. Sign up with an email address and a password. The Workers free plan does not ask for a credit card.
3. Confirm the email if Cloudflare sends one.
4. Stop on the dashboard. Do not add the `ambulkar.com` domain to this account.

## 2. Install Node.js and Wrangler on Windows

1. If `node -v` in PowerShell does not print a version, install the current Node.js LTS from `https://nodejs.org` and reopen PowerShell.
2. In PowerShell:

```powershell
npm install -g wrangler
wrangler --version
```

`npx wrangler` works too if you prefer not to install it globally.

## 3. Log in

```powershell
wrangler login
```

A browser window opens. Approve access for the account from step 1. Wrangler stores the login on this PC. It does not write the token into the repo.

## 4. Create the KV namespace

PowerShell, from the repo:

```powershell
cd workers
wrangler kv namespace create DEMO_KV
```

The namespace id is already in `workers/wrangler.toml` (`6a93fd5d2e8144baa1be218b16c60c85`). Leave this line exactly as it is:

```toml
DEMO_PROXY_ENABLED = "false"
```

Do not put `OPENROUTER_API_KEY` in `wrangler.toml`.

## 5. Store the key as a secret

```powershell
wrangler secret put OPENROUTER_API_KEY
```

Paste the key when prompted and press Enter. The key is stored by Cloudflare. It is not printed back and it is not written into git. If the paste looks wrong, run the same command again. The new value replaces the old one.

Optional, for a private visitor hash salt:

```powershell
wrangler secret put DEMO_VISITOR_SALT
```

If you skip the salt, the Worker creates a daily salt in KV. Either way the raw visitor address is never stored.

## 6. Deploy while the demo is still off

```powershell
wrangler deploy
```

Stay in the `workers` folder. The live address is `https://cortex-demo-proxy.ambulkar.workers.dev`.

Check it. This does not spend model credit, because the demo is still off:

```powershell
curl -H "Origin: https://ai.ambulkar.com" https://cortex-demo-proxy.ambulkar.workers.dev/api/demo/status
```

You should see `"enabled": false` and `"configured": true` after the secret is set. The JSON has no key in it.

## 7. Point the static site at that URL

1. Open `src/core/demo_proxy_client.js`.
2. Change the one empty string:

```javascript
const DEMO_PROXY_BASE_URL = "https://cortex-demo-proxy.ambulkar.workers.dev";
```

Do not add a trailing path. The site appends `/api/demo/chat` and `/api/demo/status`.
3. Commit that URL and let GitHub Pages publish `ai.ambulkar.com` when you are ready. Until `DEMO_PROXY_ENABLED` is `"true"`, visitors still see **Live demo is off** and a source summary.

A saved key in this browser (`ambu_key_openrouter`) does not use the proxy. That search still says **Using your OpenRouter key**.

## 8. Turn the live demo on

When you want visitors to get real answers:

1. In `workers/wrangler.toml`, set `DEMO_PROXY_ENABLED = "true"`.
2. From the `workers` folder, run `wrangler deploy` again.

The next request can call the model. The home page status panel shows calls used today and the estimated spend for the month. Caps are 10 requests per visitor per day, 100 requests per day for everyone, 600 output tokens, and $5.00 per month.

## 9. Switch it off immediately

1. Set `DEMO_PROXY_ENABLED = "false"` in `workers/wrangler.toml`.
2. Run `wrangler deploy` again.

You can do the same in the dashboard: Workers & Pages → `cortex-demo-proxy` → Settings → Variables → edit `DEMO_PROXY_ENABLED` to `false` and deploy. The next chat request returns **Live demo is off** and does not call the model. The site shows that sentence and a source summary. It does not invent an AI answer.

To confirm:

```powershell
curl -H "Origin: https://ai.ambulkar.com" https://cortex-demo-proxy.ambulkar.workers.dev/api/demo/status
```

`"enabled"` must be `false`.

## 10. What you do not need to change

- Google Cloud DNS for `ambulkar.com`. Leave it where it is.
- No `ai.ambulkar.com/api/*` route.
- No custom domain on the Worker.
- The private Cortex server, Tailscale, and `data/cortex_private.db` stay disconnected from this proxy.
