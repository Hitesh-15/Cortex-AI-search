# Part C — Reach Your Laptop over Tailscale

> **STATUS: NOT DEPLOYED.** Do not put an API key in the website, in git, or in the browser. The key stays in the laptop `.env`.

The public site no longer has an OpenRouter key box. Your laptop answers when the phone or browser can reach it on your tailnet. If the laptop is asleep, the page waits at most 1.2 seconds, then uses the public demo proxy, then a source summary.

## 1. Turn on HTTPS in the Tailscale admin

1. Install Tailscale on the Windows laptop if it is not installed: https://tailscale.com/download/windows
2. Sign in to the same tailnet you use on your phone.
3. Open https://login.tailscale.com/admin/dns
4. Enable MagicDNS.
5. Open https://login.tailscale.com/admin/dns and enable HTTPS Certificates.
6. On the laptop, in an Administrator PowerShell, run:

```powershell
tailscale cert
```

You only need this once so the machine can receive an HTTPS name. The name looks like `https://machine.example.ts.net`.

## 2. Put the key on the laptop

1. In the Cortex repo on the laptop, copy `.env.example` to `.env` if you do not already have one.
2. Set these lines in `.env` and nowhere else:

```text
OPENROUTER_API_KEY=your-key-here
CLOUD_CALLS_ENABLED=true
```

3. Do not commit `.env`. The browser never sees this value.

## 3. Start the backend and publish it with tailscale serve

From the repo, in PowerShell:

```powershell
python -u cortex_server.py
```

Leave that window open. In a second PowerShell window:

```powershell
tailscale serve --bg 8080
```

That serves `http://127.0.0.1:8080` as `https://machine.example.ts.net` for devices on your tailnet only. It does not change Google Cloud DNS and it is not a public website.

Check from the laptop:

```powershell
curl https://machine.example.ts.net/health?format=json
```

To turn the share off later:

```powershell
tailscale serve off
```

## 4. Put the tailnet URL in the site

1. Open `src/core/owner_backend_client.js`.
2. Set the one empty string:

```javascript
const OWNER_BACKEND_BASE_URL = "https://machine.example.ts.net";
```

3. Publish the static site when you want the phone to use that address. Until then the page keeps using the demo proxy or a source summary.

The laptop only accepts browser calls from `https://ai.ambulkar.com`, `http://localhost`, `http://127.0.0.1`, and the exact configured owner tailnet host (`CORTEX_OWNER_TAILNET_HOST` in `.env`, never wildcards or `lab.ambulkar.com`). Every `/api/owner/*` call also requires a per-device `X-Cortex-Owner-Token` (`CORTEX_OWNER_TOKEN` in `.env`, entered in Settings). Other websites or unauthenticated callers get `401`/`403`. The server still refuses addresses that are not Tailscale or loopback.

## 5. Install Tailscale on the phone

1. Install the Tailscale app from the App Store or Play Store.
2. Sign in to the same tailnet as the laptop.
3. Leave the VPN toggle on.
4. Open `https://ai.ambulkar.com` in the phone browser.
5. Ask a public question.

You should see **Answered by your laptop** while the laptop is on. Turn the laptop off or run `tailscale serve off` and ask again. Within about a second the status should change to **Answered by the public demo** or the honest source summary. The small line **sync paused** means thread sync is waiting for the laptop. Threads still stay on the phone. When the laptop is back, the newer copy of each thread wins.

## 6. What you do not do

- Do not paste the OpenRouter key into Settings or the account modal. Those fields are gone.
- Do not open port 8080 on your router.
- Do not point Google Cloud DNS at the laptop.
