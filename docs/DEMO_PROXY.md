# Public Demo Proxy

GitHub Pages (`ai.ambulkar.com`) serves static files. It cannot keep a secret. Any key placed in `index.html`, `app.js`, or a committed `.env` can be downloaded by every visitor.

Live visitor answers therefore go through a small Cloudflare Worker. The Worker reads `OPENROUTER_API_KEY` from a Worker secret only. The static site never sees that key.

`DEMO_PROXY_ENABLED` defaults to `"false"`. While it is false, `POST /api/demo/chat` returns `503` and does not call the model. Visitors may use only fixed, named cheap models (`google/gemini-2.5-flash`, `openai/gpt-4o-mini`). `openrouter/auto` is not permitted.

The proxy is coded and not deployed. No account was created by the implementation.

Setup steps for Windows, including how to turn the demo on and off, are in [docs/deployment/PART-B-DEPLOY.md](deployment/PART-B-DEPLOY.md).
