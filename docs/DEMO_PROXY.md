# Public Demo Proxy

GitHub Pages (`ai.ambulkar.com`) serves static files. It cannot keep a secret. Any key placed in `index.html`, `app.js`, or a committed `.env` can be downloaded by every visitor.

Live visitor answers therefore go through a small Cloudflare Worker. The Worker reads `OPENROUTER_API_KEY` from a Worker secret only. The static site never sees that key.

`DEMO_PROXY_ENABLED` defaults to `"false"`. While it is false, `POST /api/demo/chat` returns `503` and does not call the model. On visitor requests, the Worker selects active cheap OpenAI or Google text models on the go from OpenRouter's free live catalog (cached 24h in Workers KV, hard-capped at `<= $0.50/$2.50` per 1M tokens, with automatic fallback to a second candidate and `openai/gpt-4o-mini` offline fallback). `openrouter/auto` is not permitted.

The proxy is coded and not deployed. No account was created by the implementation.

Setup steps for Windows, including how to turn the demo on and off, are in [docs/deployment/PART-B-DEPLOY.md](deployment/PART-B-DEPLOY.md).
