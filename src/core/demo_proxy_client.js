/**
 * Public demo proxy client.
 *
 * The proxy base URL is configured in exactly one place: DEMO_PROXY_BASE_URL.
 * The Worker is deployed and stays off until DEMO_PROXY_ENABLED is "true".
 * Tests may set window.CORTEX_DEMO_PROXY_BASE_URL. Production uses the constant.
 */
const DEMO_PROXY_BASE_URL = "https://cortex-demo-proxy.ambulkar.workers.dev";

(function (root) {
    const VISITOR_MODELS = Object.freeze([
        "openai/gpt-4o-mini",
    ]);

    function baseUrl() {
        const override = root && Object.prototype.hasOwnProperty.call(root, "CORTEX_DEMO_PROXY_BASE_URL")
            ? root.CORTEX_DEMO_PROXY_BASE_URL
            : null;
        const raw = override !== null && override !== undefined ? override : DEMO_PROXY_BASE_URL;
        return String(raw || "").trim().replace(/\/+$/, "");
    }

    function resolveVisitorModel(model) {
        const id = String(model || "").trim();
        if (!id || id.startsWith("openrouter/") || !id.includes("/") || /\s/.test(id)) {
            return "";
        }
        return id;
    }

    function visitorMessage(code) {
        if (code === "VISITOR_DAILY_CAP" || code === "GLOBAL_DAILY_CAP") {
            return "Daily limit reached, try tomorrow";
        }
        if (code === "MONTHLY_BUDGET") {
            return "Monthly budget limit reached";
        }
        return "Live Intelligence is paused";
    }

    async function chat(question, model, context) {
        const base = baseUrl();
        if (!base) {
            return { ok: false, status: 503, code: "DEMO_DISABLED", error: "Live Intelligence is paused" };
        }
        const q = String(question || "").trim();
        if (!q || q.length > 1000) {
            return { ok: false, status: 400, code: "QUESTION_REQUIRED", error: "Live Intelligence is paused" };
        }
        const chosen = resolveVisitorModel(model);
        const ctxStr = typeof context === "string" ? context.trim().slice(0, 3200) : "";
        const payloadBody = { question: q };
        if (chosen) payloadBody.model = chosen;
        if (ctxStr) payloadBody.context = ctxStr;
        let res;
        try {
            res = await fetch(base + "/api/demo/chat", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(payloadBody),
            });
        } catch (e) {
            return { ok: false, status: 503, code: "DEMO_DISABLED", error: "Live Intelligence is paused" };
        }
        let data = {};
        try {
            data = await res.json();
        } catch (e) {
            data = {};
        }
        if (!data || typeof data !== "object") data = {};
        return {
            ok: Boolean(data.ok),
            status: res.status,
            code: data.code || (data.ok ? "" : "DEMO_DISABLED"),
            error: data.ok ? "" : visitorMessage(data.code),
            answer: data.ok ? String(data.answer || "") : "",
            model: data.ok ? String(data.model || chosen || VISITOR_MODELS[0]) : "",
            prompt_tokens: Number(data.prompt_tokens || 0),
            completion_tokens: Number(data.completion_tokens || 0),
            total_tokens: Number(data.total_tokens || 0),
            cost_usd: Number(data.cost_usd || 0),
            cost_source: data.cost_source || "estimated",
            latency_ms: Number(data.latency_ms || 0),
        };
    }

    async function status() {
        const base = baseUrl();
        if (!base) {
            return { ok: true, enabled: false, configured: false, requests_today: 0, spend_month_usd: 0, monthly_budget_usd: 5 };
        }
        try {
            const res = await fetch(base + "/api/demo/status", { method: "GET", cache: "no-store" });
            const data = await res.json();
            return data && typeof data === "object" ? data : { ok: false, enabled: false };
        } catch (e) {
            return { ok: false, enabled: false };
        }
    }

    async function tickers() {
        const base = baseUrl();
        if (!base) {
            return { ok: false, tickers: {} };
        }
        try {
            const res = await fetch(base + "/api/demo/tickers", { method: "GET", cache: "no-store" });
            const data = await res.json();
            if (data && typeof data === "object" && data.ok && data.tickers && typeof data.tickers === "object") {
                return data;
            }
            return { ok: false, tickers: {} };
        } catch (e) {
            return { ok: false, tickers: {} };
        }
    }

    async function models(forceRefresh = false) {
        const base = baseUrl();
        if (!base) {
            return { ok: false, models: [], latest_by_family: [], synced_at: null };
        }
        try {
            const qs = forceRefresh ? "?refresh=1" : "";
            const res = await fetch(base + "/api/demo/models" + qs, { method: "GET", cache: "no-store" });
            const data = await res.json();
            if (data && typeof data === "object" && data.ok && Array.isArray(data.models)) {
                return {
                    ok: true,
                    models: data.models,
                    latest_by_family: Array.isArray(data.latest_by_family) ? data.latest_by_family : [],
                    synced_at: data.synced_at || null,
                    cached: Boolean(data.cached),
                    throttled: Boolean(data.throttled),
                };
            }
            return { ok: false, models: [], latest_by_family: [], synced_at: null };
        } catch (e) {
            return { ok: false, models: [], latest_by_family: [], synced_at: null };
        }
    }

    async function sources(params = {}) {
        const base = baseUrl();
        if (!base) {
            return { ok: false, code: "DEMO_DISABLED", sources: [], items: [] };
        }
        const kind = String(params.kind || "search").trim().toLowerCase();
        const mode = String(params.mode || "web").trim().toLowerCase();
        const q = String(params.q || "").trim();
        const qs = new URLSearchParams({ kind, mode });
        if (q) qs.set("q", q);
        try {
            const res = await fetch(base + "/api/demo/sources?" + qs.toString(), { method: "GET", cache: "no-store" });
            const data = await res.json();
            if (data && typeof data === "object" && data.ok) {
                return {
                    ok: true,
                    kind: data.kind || kind,
                    mode: data.mode || mode,
                    sources: Array.isArray(data.sources) ? data.sources : [],
                    items: Array.isArray(data.items) ? data.items : [],
                    cached: Boolean(data.cached),
                };
            }
            return {
                ok: false,
                code: (data && data.code) || "SOURCES_UNAVAILABLE",
                sources: [],
                items: [],
            };
        } catch (e) {
            return { ok: false, code: "SOURCES_UNAVAILABLE", sources: [], items: [] };
        }
    }

    function renderStatus(data) {
        const el = typeof document !== "undefined" ? document.getElementById("demoStatusText") : null;
        const panel = typeof document !== "undefined" ? document.getElementById("demoStatusPanel") : null;
        if (!el) return;
        const enabled = Boolean(data && data.enabled);
        if (!baseUrl() || !enabled) {
            el.textContent = "Live Intelligence is paused";
            if (panel) panel.setAttribute("data-demo-status", "off");
            return;
        }
        const calls = Math.max(0, Math.round(Number(data.requests_today || data.calls_used_today) || 0));
        const spent = Number(data.spend_month_usd || 0);
        const cap = Number(data.monthly_budget_usd || 5);
        const left = Math.max(0, Math.round(Number(data.requests_remaining_today) || 0));
        el.textContent = `Public demo on · ${calls} calls today · $${spent.toFixed(2)} of $${cap.toFixed(2)} this month · ${left} left today`;
        if (panel) panel.setAttribute("data-demo-status", "on");
    }

    async function refreshStatusPanel() {
        const el = typeof document !== "undefined" ? document.getElementById("demoStatusText") : null;
        if (!el) return null;
        const data = await status();
        renderStatus(data);
        return data;
    }

    function boot() {
        if (typeof document !== "undefined" && document.getElementById("demoStatusText")) {
            refreshStatusPanel();
        }
    }

    if (typeof document !== "undefined") {
        if (document.readyState === "loading") {
            document.addEventListener("DOMContentLoaded", boot);
        } else {
            boot();
        }
    }

    root.CortexDemoProxy = {
        baseUrl,
        resolveVisitorModel,
        visitorMessage,
        chat,
        status,
        tickers,
        models,
        sources,
        refreshStatusPanel,
        VISITOR_MODELS,
    };
})(typeof window !== "undefined" ? window : globalThis);
