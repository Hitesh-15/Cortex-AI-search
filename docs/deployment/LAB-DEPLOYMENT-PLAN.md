# Public Showcase Deployment Plan — `lab.ambulkar.com`

> **STATUS:** `PREPARED ONLY — NOT DEPLOYED`
> Do **not** run `firebase deploy`, configure DNS, or provision hosting without explicit operator sign-off after reviewing `feature/showcase`.

---

## 1. Hard Privacy & Architecture Boundaries

| Domain | Purpose | Network Boundary | Data Allowed | Backend Compute |
| :--- | :--- | :--- | :--- | :--- |
| **`*.ts.net` (`100.64.0.0/10`)** | Personal Cortex Assistant + Private Vault + Markets Assistant | Tailscale CGNAT (`100.64.0.0/10`) HTTPS only | Personal SQLite (`data/cortex_private.db`), Gmail `readonly`, Vault | Local laptop Python server (`cortex_server.py`) + Ollama |
| **`ai.ambulkar.com`** | Public Cortex AI Search Engine (formerly `cortex.ambulkar.com`) | Public HTTPS | Public search synthesis & client-side crypto vault only | Public static + manual spend-capped routes |
| **`lab.ambulkar.com`** | Public CAIO Executive Portfolio Hub & Interactive Demo | Public HTTPS (Firebase Hosting CDN) | **100% synthetic `showcase/site/` bundle only** | **None (`$0.00/mo` static HTML/CSS/JS/JSON)** |

### Fail-Closed Isolation Controls
1. `showcase/demo_mode.py` enforces `assert_strict_demo_isolation()` and raises `ShowcaseIsolationError` if:
   - `demo_config.json` has `demo_mode != true` or `synthetic_only != true`.
   - Any database target other than `:memory:` (or mentioning `cortex_private.db` / `data/`) is passed.
   - Any `.env` path or production secret variable (`OPENROUTER_API_KEY`, `FRED_API_KEY`, `SEC_USER_AGENT_EMAIL`, `DISCORD_WEBHOOK_URL`, `TOKEN_ENCRYPTION_KEY`, `GMAIL_CLIENT_*`, `FIREBASE_PROJECT_ID`, `ADMIN_EMAIL`) is set.
   - A hostname other than `lab.ambulkar.com` (such as a `.ts.net` / `100.x` private Tailscale host, `localhost`, or `ai.ambulkar.com`) appears as a target hostname.
2. **Zero secrets or backend files** exist inside `showcase/site/` (`index.html`, `styles.css`, `app.js`, `demo-data.json`).

---

## 2. Zero-Spend Hosting & Hard Billing Caps

- **Hosting Tier:** **Firebase Hosting Spark Plan (`$0.00/month`)** — stays strictly on the no-cost Spark tier with no Cloud Functions, no Cloud Run, no Firestore, no external API keys, and no automated scheduled jobs.
- **Public Bandwidth / Storage Footprint:** Static bundle under `showcase/site/` only (~`50 KB` total assets). Even on Firebase Spark free quota (`10 GB` storage / `360 MB/day` free CDN transfer), static text/JSON serves comfortably within `$0.00/mo`.
- **GCP Budget Cap Guardrail (If Linked to a Dedicated Public Showcase Project):**
  1. Create a **separate, dedicated** Firebase project solely for `lab.ambulkar.com` (never reuse private Firebase Auth project IDs).
  2. Leave billing unlinked on Spark Plan (`$0.00` hard floor — Firebase cannot bill overage when no billing account is attached).
  3. If a billing account is ever attached later, configure a GCP Billing Budget capped at **`$1.00/month`** with email/PubSub alerts at **`50%` (`$0.50`)**, **`90%` (`$0.90`)**, and **`100%` (`$1.00`)** plus disabling Blaze compute APIs (`cloudfunctions.googleapis.com`, `run.googleapis.com`, `aiplatform.googleapis.com`).

---

## 3. Reference Static Hosting Templates (Do Not Commit Real Project IDs)

### Template `firebase.json` (Generate Only Upon Approval)
```json
{
  "hosting": {
    "public": "showcase/site",
    "ignore": [
      "firebase.json",
      "**/.*",
      "**/node_modules/**"
    ],
    "headers": [
      {
        "source": "**/*",
        "headers": [
          { "key": "X-Content-Type-Options", "value": "nosniff" },
          { "key": "X-Frame-Options", "value": "DENY" },
          { "key": "Referrer-Policy", "value": "strict-origin-when-cross-origin" }
        ]
      }
    ]
  }
}
```

### Template `.firebaserc`
```json
{
  "projects": {
    "default": "<YOUR_PUBLIC_SHOWCASE_FIREBASE_PROJECT_ID>"
  }
}
```

---

## 4. Pre-Deployment Verification Checklist (Before User Approval)

1. Run `python -m unittest discover -s tests -p "test_showcase*.py" -v` and confirm all isolation, static hygiene, and bundle consistency checks pass (`$0.00`).
2. Confirm `showcase/site/demo-data.json` matches a fresh run of `python -m showcase.demo_mode --export showcase/site/demo-data.json`.
3. Preview locally over loopback HTTP (`python -m http.server 8090 --directory showcase/site`) and inspect all 5 tabs cleanly.
4. Verify zero references to real user emails, `data/cortex_private.db`, `.env`, or `.ts.net` / private Tailscale hosts in `showcase/site/`.

---

## 5. Manual Launch & Instant Rollback Runbook (For Operator Execution Only)

```powershell
# Executed ONLY after explicit operator sign-off:
# 1. Authenticate CLI to separate public showcase project
npx.cmd firebase-tools login
npx.cmd firebase-tools use <YOUR_PUBLIC_SHOWCASE_FIREBASE_PROJECT_ID>

# 2. Deploy ONLY static showcase/site/
npx.cmd firebase-tools deploy --only hosting

# 3. Map custom domain `lab.ambulkar.com` in Firebase Hosting Console (DNS A/TXT records)

# Instant Rollback / Disable Public Demo:
npx.cmd firebase-tools hosting:disable --project <YOUR_PUBLIC_SHOWCASE_FIREBASE_PROJECT_ID>
```
