# Switching GitHub Pages to the Allowlisted Build Workflow

This repository includes `.github/workflows/pages-build.yml` and `scripts/build_pages_bundle.py` so `https://ai.ambulkar.com` publishes **only** the public frontend, static pages, icons/OG images, `src/**/*.js`, and `showcase/site/` — excluding backend Python code, Worker source, tests, scratch scripts, internal docs, and config templates.

> **Status:** Prepared for review only. GitHub Pages Source has **not** been switched automatically.

## 1. Local Dry-Run Check (Optional)

```powershell
python scripts/build_pages_bundle.py --out _site
Get-ChildItem _site
Remove-Item -Recurse -Force _site
```

Expected: prints file count and `0 violations`.

## 2. Manual Switch to GitHub Actions (After Merging This PR)

1. Open **GitHub** -> `Hitesh-15/Cortex-AI-search` -> **Settings** -> **Pages**.
2. Under **Build and deployment** -> **Source**, change **Deploy from a branch** to **GitHub Actions**.
3. Open the **Actions** tab, select **Build & Deploy Allowlisted GitHub Pages Bundle**, and click **Run workflow** (Branch: `main`) — or wait for the next push to `main`.
4. Confirm **Custom domain** remains `ai.ambulkar.com` and enable **Enforce HTTPS**.

## 3. Post-Switch Verification Checklist

```powershell
$base = "https://ai.ambulkar.com"
# Public routes must return HTTP 200
foreach ($p in @("/", "/help", "/showcase/site/", "/privacy.html", "/terms.html", "/robots.txt", "/sitemap.xml")) {
    $code = (Invoke-WebRequest -Uri "$base$p" -UseBasicParsing -MaximumRedirection 0 -ErrorAction SilentlyContinue).StatusCode
    Write-Host "$p -> $code"
}
# Backend & internal files must return HTTP 404
foreach ($p in @("/cortex_server.py", "/cortex_bot.py", "/docs/ARCHITECTURE.md", "/workers/demo_proxy_core.js", "/PROGRESS.md")) {
    try {
        $code = (Invoke-WebRequest -Uri "$base$p" -UseBasicParsing -ErrorAction Stop).StatusCode
    } catch {
        $code = $_.Exception.Response.StatusCode.value__
    }
    Write-Host "$p -> $code (expect 404)"
}
```

## 4. Rollback Plan

If anything breaks on `ai.ambulkar.com`:

1. Go to **Settings** -> **Pages** -> **Build and deployment** -> **Source**.
2. Switch back to **Deploy from a branch**.
3. Select Branch **`main`** and folder **`/ (root)`**, then click **Save**.
4. GitHub Pages automatically restores the branch-root deployment within ~1–2 minutes.
