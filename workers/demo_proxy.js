/**
 * Cloudflare Worker entry. The API key is read only from the Worker secret
 * OPENROUTER_API_KEY. DEMO_PROXY_ENABLED defaults to "false" in wrangler.toml.
 */
import { handleDemoProxy } from "./demo_proxy_core.js";

export default {
    async fetch(request, env) {
        return handleDemoProxy(request, env);
    },
};
