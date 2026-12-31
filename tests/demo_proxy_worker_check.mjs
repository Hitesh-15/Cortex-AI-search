/**
 * Mocked Worker checks ($0.00). openrouter/auto is not permitted for visitors.
 */
import {
    PRICE_CAP,
    FALLBACK_VISITOR_MODEL,
    LIMITS,
    ALLOWED_SOURCE_HOSTS,
    SOURCES_LIMITS,
    KV_WRITE_BUDGET,
    createPublicCache,
    fetchAllowedSourceText,
    handleDemoProxy,
    createMemoryStore,
    originAllowed,
    isVisitorModel,
    selectCheapModelsFromCatalog,
    selectFrontierModelsFromCatalog,
    FRONTIER_CATALOG_CACHE,
    FRONTIER_SPECIALTY_EXCLUDED_TOKENS,
    parseFrontierVersion,
    estimateUsd,
} from "../workers/demo_proxy_core.js";

const checks = [];
function check(name, ok, detail = "") {
    checks.push({ name, ok, detail });
    if (!ok) {
        throw new Error(`${name}: ${detail}`);
    }
}

const MOCK_CATALOG = {
    data: [
        {
            id: "openrouter/auto", // openrouter/auto is not permitted
            created: 1799000000,
            architecture: { input_modalities: ["text"], output_modalities: ["text"] },
            pricing: { prompt: "-1", completion: "-1" },
        },
        {
            id: "openai/gpt-6-luna-pro",
            created: 1790100791,
            architecture: { input_modalities: ["text"], output_modalities: ["text"] },
            pricing: { prompt: "0.0000001", completion: "0.0000005" },
            supported_parameters: ["max_tokens", "reasoning", "reasoning_effort"],
        },
        {
            id: "openai/gpt-6-luna-pro:free",
            created: 1790100799,
            architecture: { input_modalities: ["text"], output_modalities: ["text"] },
            pricing: { prompt: "0", completion: "0" },
        },
        {
            id: "google/gemini-3.5-flash-lite",
            created: 1784646726,
            architecture: { input_modalities: ["text"], output_modalities: ["text"] },
            pricing: { prompt: "0.0000003", completion: "0.0000025" },
            supported_parameters: ["max_tokens", "temperature", "top_p"],
        },
        {
            id: "google/gemini-2.5-flash-image",
            created: 1790000000,
            architecture: { input_modalities: ["text"], output_modalities: ["image", "text"] },
            pricing: { prompt: "0.0000003", completion: "0.0000025" },
        },
        {
            id: "anthropic/claude-opus-4",
            created: 1790000000,
            architecture: { input_modalities: ["text"], output_modalities: ["text"] },
            pricing: { prompt: "0.000015", completion: "0.000075" },
        },
        {
            id: "openai/gpt-4o-mini",
            created: 1721260800,
            architecture: { input_modalities: ["text"], output_modalities: ["text"] },
            pricing: { prompt: "0.00000015", completion: "0.0000006" },
            supported_parameters: ["max_tokens", "temperature", "top_p"],
        },
    ],
};

const selected = selectCheapModelsFromCatalog(MOCK_CATALOG);
check("price ceiling caps", PRICE_CAP.maxPromptPerM === 0.5 && PRICE_CAP.maxCompletionPerM === 2.5);
check("selects newest cheap model first", selected[0] && selected[0].id === "openai/gpt-6-luna-pro", JSON.stringify(selected));
check("selects distinct non-reasoning fallback second", selected[1] && selected[1].id === "google/gemini-3.5-flash-lite", JSON.stringify(selected));
check("excludes auto/free/image/expensive", selected.every((m) => !m.id.startsWith("openrouter/") && !m.id.includes(":") && !m.id.includes("image") && m.id !== "anthropic/claude-opus-4"));
check("auto router is not permitted", isVisitorModel("openrouter/auto") === false); // openrouter/auto is not permitted
check("localhost origin", originAllowed("http://localhost:8080") && originAllowed("http://127.0.0.1:8080"));
check("wildcard origin rejected", originAllowed("*") === false && originAllowed("https://evil.example") === false);
check("max tokens", LIMITS.maxOutputTokens === 600 && LIMITS.visitorDaily === 10 && LIMITS.globalDaily === 100 && LIMITS.monthlyUsd === 5);
check("estimateUsd works with catalog entry and string", estimateUsd(selected[0], 1_000_000, 1_000_000) === 0.6 && estimateUsd("openai/gpt-4o-mini", 1_000_000, 1_000_000) === 0.75);

const SECRET = "test-openrouter-key";
const NOW = () => new Date("2026-12-10T15:00:00.000Z");

function chatRequest(body, origin = "https://ai.ambulkar.com", ip = "203.0.113.10") {
    return new Request("https://proxy.example/api/demo/chat", {
        method: "POST",
        headers: {
            Origin: origin,
            "Content-Type": "application/json",
            "CF-Connecting-IP": ip,
        },
        body: JSON.stringify(body),
    });
}

function upstreamOk(model = "openai/gpt-6-luna-pro", extra = {}) {
    return new Response(JSON.stringify({
        model,
        choices: [{ message: { content: "CPI rose 2.5 percent." } }],
        usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: 28, cost: 0.00001, ...extra },
    }), { status: 200, headers: { "Content-Type": "application/json" } });
}

async function runChat(env, store, body, opts = {}) {
    const calls = [];
    const catalogCalls = [];
    const fetchImpl = async (url, init = {}) => {
        const u = String(url);
        if (u.startsWith("https://openrouter.ai/api/v1/models")) {
            catalogCalls.push({ url: u, headers: init.headers || {} });
            if (opts.catalogFail) return new Response("down", { status: 503 });
            return new Response(JSON.stringify(opts.catalogJson || MOCK_CATALOG), { status: 200 });
        }
        calls.push({ url: u, init });
        if (typeof opts.chatHandler === "function") return opts.chatHandler(u, init, calls.length);
        if (opts.fail) return new Response("no", { status: 500 });
        return opts.upstream || upstreamOk();
    };
    const res = await handleDemoProxy(chatRequest(body, opts.origin, opts.ip), env, {
        store,
        fetchImpl,
        now: NOW,
    });
    const json = await res.json();
    return { status: res.status, json, calls, catalogCalls, headers: Object.fromEntries(res.headers.entries()) };
}

const enabled = { DEMO_PROXY_ENABLED: "true", OPENROUTER_API_KEY: SECRET };

{
    const store = createMemoryStore();
    let called = false;
    const res = await handleDemoProxy(chatRequest({ question: "What is CPI?" }), {
        DEMO_PROXY_ENABLED: "false",
        OPENROUTER_API_KEY: SECRET,
    }, {
        store,
        now: NOW,
        fetchImpl: async () => { called = true; return upstreamOk(); },
    });
    const json = await res.json();
    check("disabled flag skips catalog and chat", res.status === 503 && json.code === "DEMO_DISABLED" && called === false, JSON.stringify(json));
    check("disabled body has no secret", !JSON.stringify(json).includes(SECRET));
}

{
    const store = createMemoryStore();
    const bad = await runChat(enabled, store, { question: "What is CPI?" }, { origin: "https://evil.example" });
    check("bad origin", bad.status === 403 && bad.json.code === "ORIGIN_NOT_ALLOWED" && bad.calls.length === 0 && bad.catalogCalls.length === 0);
    const star = await handleDemoProxy(chatRequest({ question: "What is CPI?" }, "*"), enabled, { store, now: NOW, fetchImpl: async () => upstreamOk() });
    const starJson = await star.json();
    check("star origin", star.status === 403 && starJson.code === "ORIGIN_NOT_ALLOWED");
    const local = await runChat(enabled, store, {
        question: "What is CPI?",
        context: "Current date/time: Thu, Dec 10, 2026\n[1] BLS CPI Release (bls.gov): CPI rose 2.5%.",
    }, { origin: "http://localhost:8080" });
    check("localhost dynamic selection picks newest cheap model", local.status === 200 && local.json.model === "openai/gpt-6-luna-pro", JSON.stringify(local.json));
    const sent = JSON.parse(local.calls[0].init.body);
    check("reasoning model omits temperature and sets low effort", sent.temperature === undefined && sent.reasoning && sent.reasoning.effort === "low" && sent.max_tokens === 600, JSON.stringify(sent));
    check("system prompt injects UTC date/time and user message includes live context", sent.messages[0].content.includes("Current UTC date/time: 2026-12-10T15:00:00.000Z") && sent.messages[1].content.includes("BLS CPI Release"), JSON.stringify(sent.messages));
    check("live context is never written to KV store", !JSON.stringify(store.dump()).includes("BLS CPI Release"));
    check("catalog fetch sends no api key", !local.catalogCalls[0].headers.Authorization);
    const second = await runChat(enabled, store, { question: "Second question" }, { origin: "http://localhost:8080" });
    check("24h KV cache prevents repeat catalog fetches", second.status === 200 && second.catalogCalls.length === 0, JSON.stringify(second.catalogCalls));
}

{
    const store = createMemoryStore();
    const fallbackRun = await runChat(enabled, store, { question: "Test fallback" }, {
        chatHandler: (_url, _init, idx) => {
            if (idx === 1) return new Response("upstream hiccup", { status: 503 });
            return upstreamOk("google/gemini-3.5-flash-lite");
        },
    });
    check("automatic fallback to second candidate on 503", fallbackRun.status === 200 && fallbackRun.calls.length === 2 && fallbackRun.json.model === "google/gemini-3.5-flash-lite", JSON.stringify(fallbackRun.json));
    const secondSent = JSON.parse(fallbackRun.calls[1].init.body);
    check("fallback candidate uses temperature=0.2 and omits reasoning", secondSent.temperature === 0.2 && secondSent.reasoning === undefined, JSON.stringify(secondSent));
}

{
    const store = createMemoryStore();
    const offlineCat = await runChat(enabled, store, { question: "Catalog down" }, {
        catalogFail: true,
        upstream: upstreamOk(FALLBACK_VISITOR_MODEL.id),
    });
    check("offline catalog uses emergency gpt-4o-mini fallback without crashing", offlineCat.status === 200 && offlineCat.json.model === FALLBACK_VISITOR_MODEL.id);
    check("offline catalog fallback is not pinned in KV", (await store.get(PRICE_CAP.catalogKey)) === null);
}

{
    const store = createMemoryStore();
    const banned = await runChat(enabled, store, { question: "What is CPI?", model: "openrouter/auto" }); // openrouter/auto is not permitted
    check("rejects auto router", banned.status === 400 && banned.json.code === "OPENROUTER_MODEL_NOT_ALLOWED" && banned.calls.length === 0, JSON.stringify(banned.json));
    const other = await runChat(enabled, store, { question: "What is CPI?", model: "anthropic/claude-opus-4" });
    check("rejects unlisted model", other.status === 400 && other.calls.length === 0);
    const mini = await runChat(enabled, createMemoryStore(), { question: "What is CPI?", model: "openai/gpt-4o-mini" }, {
        upstream: upstreamOk("openai/gpt-4o-mini"),
    });
    const sent = JSON.parse(mini.calls[0].init.body);
    check("mini model allowed", mini.status === 200 && sent.model === "openai/gpt-4o-mini" && sent.max_tokens === 600);
    check("auth header stays on upstream", mini.calls[0].init.headers.Authorization === `Bearer ${SECRET}`);
    check("response has no secret", !JSON.stringify(mini.json).includes(SECRET));
}

{
    const store = createMemoryStore();
    const ip = "198.51.100.20";
    const question = "Where is the public demo cap tested?";
    for (let i = 0; i < 10; i += 1) {
        const ok = await runChat(enabled, store, { question }, { ip });
        if (ok.status !== 200) check("visitor slot " + i, false, JSON.stringify(ok.json));
    }
    const blocked = await runChat(enabled, store, { question }, { ip });
    check("visitor daily cap", blocked.status === 429 && blocked.json.code === "VISITOR_DAILY_CAP" && blocked.json.error === "Daily limit reached, try tomorrow" && blocked.calls.length === 0, JSON.stringify(blocked.json));
    const otherIp = await runChat(enabled, store, { question: "A different visitor" }, { ip: "198.51.100.21" });
    check("other visitor still allowed", otherIp.status === 200 && otherIp.calls.length === 1);
    const dumped = JSON.stringify(store.dump());
    check("raw ip not stored", !dumped.includes(ip) && !dumped.includes("198.51.100.21"));
    check("question not stored", !dumped.includes(question) && !dumped.includes("A different visitor"));
}

{
    const store = createMemoryStore();
    await store.put("day:2026-12-10", JSON.stringify({ requests: 100, spendUsd: 0, latencySumMs: 0, latencyCount: 0, models: {} }));
    await store.put("month:2026-12", JSON.stringify({ spendUsd: 0 }));
    const blocked = await runChat(enabled, store, { question: "Global cap" });
    check("global daily cap", blocked.status === 429 && blocked.json.code === "GLOBAL_DAILY_CAP" && blocked.calls.length === 0);
}

{
    const store = createMemoryStore();
    await store.put("month:2026-12", JSON.stringify({ spendUsd: 5 }));
    await store.put("day:2026-12-10", JSON.stringify({ requests: 0, spendUsd: 0, latencySumMs: 0, latencyCount: 0, models: {} }));
    const blocked = await runChat(enabled, store, { question: "Budget" });
    check("monthly budget", blocked.status === 429 && blocked.json.code === "MONTHLY_BUDGET" && blocked.json.error === "Monthly budget limit reached" && blocked.calls.length === 0, JSON.stringify(blocked.json));
}

{
    const store = createMemoryStore();
    const missingCost = await runChat(enabled, store, { question: "Estimate please" }, {
        upstream: new Response(JSON.stringify({
            model: "openai/gpt-6-luna-pro",
            choices: [{ message: { content: "Estimated answer for the public question." } }],
            usage: { prompt_tokens: 1000, completion_tokens: 100, total_tokens: 1100 },
        }), { status: 200 }),
    });
    check("estimated cost", missingCost.json.cost_source === "estimated" && missingCost.json.cost_usd > 0, JSON.stringify(missingCost.json));
    const reported = await runChat(enabled, createMemoryStore(), { question: "Reported cost" });
    check("openrouter cost", reported.json.cost_source === "openrouter" && reported.json.cost_usd === 0.00001);
}

{
    const store = createMemoryStore();
    await store.put(PRICE_CAP.catalogKey, JSON.stringify(selected), { expirationTtl: 86400 });
    const res = await handleDemoProxy(new Request("https://proxy.example/api/demo/status", { method: "GET" }), enabled, { store, now: NOW });
    const json = await res.json();
    const text = JSON.stringify(json);
    check("status shape includes active_default_model", json.ok === true && json.enabled === true && json.configured === true && json.active_default_model === "openai/gpt-6-luna-pro" && "calls_used_today" in json && "spend_month_usd" in json, text);
    check("status has no secret", !text.includes(SECRET) && !text.includes("203.0.113") && !text.toLowerCase().includes("question"));
    const coldStore = createMemoryStore();
    const coldStatus = await handleDemoProxy(new Request("https://proxy.example/api/demo/status", { method: "GET" }), enabled, {
        store: coldStore,
        now: NOW,
        catalogFetchImpl: async () => new Response(JSON.stringify(MOCK_CATALOG), { status: 200 }),
    });
    const coldJson = await coldStatus.json();
    check("cold cache status matches live default model", coldJson.active_default_model === "openai/gpt-6-luna-pro", JSON.stringify(coldJson));
    const denied = await handleDemoProxy(new Request("https://proxy.example/api/demo/status", {
        method: "GET",
        headers: { Origin: "https://evil.example" },
    }), enabled, { store, now: NOW });
    check("status origin", denied.status === 403);
    const labDenied = await handleDemoProxy(new Request("https://proxy.example/api/demo/status", {
        method: "GET",
        headers: { Origin: "https://lab.ambulkar.com" },
    }), enabled, { store, now: NOW });
    check("lab origin removed from worker status", labDenied.status === 403);
    const labChatDenied = await runChat(enabled, createMemoryStore(), { question: "Hello" }, { origin: "https://lab.ambulkar.com" });
    check("lab origin removed from worker chat", labChatDenied.status === 403 && labChatDenied.json.code === "ORIGIN_NOT_ALLOWED");
}

{
    const res = await handleDemoProxy(new Request("https://proxy.example/api/demo/chat", {
        method: "OPTIONS",
        headers: { Origin: "https://ai.ambulkar.com" },
    }), enabled, { now: NOW });
    check("cors allow origin", res.status === 204 && res.headers.get("Access-Control-Allow-Origin") === "https://ai.ambulkar.com");
    check("cors is not wildcard", res.headers.get("Access-Control-Allow-Origin") !== "*");
}

{
    const store = createMemoryStore();
    let yahooFetches = 0;
    const mockPrices = {
        "GC=F": [3650.25, 3600.0],
        "SI=F": [44.1, 43.0],
        "HG=F": [4.95, 4.9],
        "CL=F": [71.4, 70.0],
        "%5EGSPC": [6120.5, 6100.0],
        "%5EIXIC": [19850.2, 19800.0],
        "%5ETNX": [4.18, 4.12],
        "%5EVIX": [14.25, 15.0],
    };
    const tickerFetchImpl = async (url) => {
        yahooFetches += 1;
        const m = String(url).match(/\/chart\/([^?]+)/);
        const sym = m ? m[1] : "";
        const pair = mockPrices[sym];
        if (!pair) return new Response("not found", { status: 404 });
        return new Response(JSON.stringify({
            chart: { result: [{ meta: { regularMarketPrice: pair[0], chartPreviousClose: pair[1] } }] },
        }), { status: 200 });
    };
    const res = await handleDemoProxy(new Request("https://proxy.example/api/demo/tickers", {
        method: "GET",
        headers: { Origin: "https://ai.ambulkar.com" },
    }), { DEMO_PROXY_ENABLED: "false", OPENROUTER_API_KEY: SECRET }, { store, tickerFetchImpl, now: NOW });
    const json = await res.json();
    check("tickers return all 8 instruments even when demo chat off", res.status === 200 && json.ok === true && Object.keys(json.tickers).length === 8, JSON.stringify(json));
    check("tickers format check", json.tickers.gold.val === "$3,650.25/oz" && json.tickers.copper.val === "$4.95/lb" && json.tickers.us10y.change === "+6 bps", JSON.stringify(json.tickers));
    check("tickers contain no secret", !JSON.stringify(json).includes(SECRET));
    const cachedRes = await handleDemoProxy(new Request("https://proxy.example/api/demo/tickers", {
        method: "GET",
        headers: { Origin: "https://ai.ambulkar.com" },
    }), { DEMO_PROXY_ENABLED: "false", OPENROUTER_API_KEY: SECRET }, { store, tickerFetchImpl, now: NOW });
    const cachedJson = await cachedRes.json();
    check("tickers 5-min KV cache prevents repeat Yahoo fetches", cachedRes.status === 200 && cachedJson.tickers.sp500.val === "6,120.50" && yahooFetches === 8);
    const badTickers = await handleDemoProxy(new Request("https://proxy.example/api/demo/tickers", {
        method: "GET",
        headers: { Origin: "https://evil.example" },
    }), enabled, { store, tickerFetchImpl, now: NOW });
    check("tickers origin allowlist enforced", badTickers.status === 403);

    const nullPriceStore = createMemoryStore();
    const nullRes = await handleDemoProxy(new Request("https://proxy.example/api/demo/tickers", {
        method: "GET",
        headers: { Origin: "https://ai.ambulkar.com" },
    }), enabled, {
        store: nullPriceStore,
        now: NOW,
        tickerFetchImpl: async (url) => {
            const m = String(url).match(/\/chart\/([^?]+)/);
            const sym = m ? m[1] : "";
            if (sym === "HG=F") {
                return new Response(JSON.stringify({ chart: { result: [{ meta: { regularMarketPrice: null, chartPreviousClose: 4.9 } }] } }), { status: 200 });
            }
            const pair = mockPrices[sym];
            return new Response(JSON.stringify({ chart: { result: [{ meta: { regularMarketPrice: pair[0], chartPreviousClose: pair[1] } }] } }), { status: 200 });
        },
    });
    const nullJson = await nullRes.json();
    check("null regularMarketPrice is omitted rather than formatted as $0.00", nullJson.tickers && nullJson.tickers.copper === undefined && Object.keys(nullJson.tickers).length === 7, JSON.stringify(nullJson));
}

{
    const FRONTIER_MOCK = {
        data: [
            {
                id: "openrouter/auto",
                name: "Auto Router",
                created: 1799999999,
                context_length: 2000000,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "-1", completion: "-1" },
            },
            {
                id: "google/gemini-nano-banana-3",
                name: "Google: Nano Banana 3",
                created: 1796749366,
                context_length: 131072,
                architecture: { input_modalities: ["image", "text"], output_modalities: ["image", "text"] },
                pricing: { prompt: "0.0000015", completion: "0.0000075" },
            },
            {
                id: "google/gemini-4-neon",
                name: "Google: Gemini 4 Neon",
                created: 1795006977,
                context_length: 1048576,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "0.000003", completion: "0.000015" },
            },
            {
                id: "openai/gpt-6.2-astra-pro",
                name: "OpenAI: GPT-6.2 Astra Pro",
                created: 1794938432,
                context_length: 1050000,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "0.000008", completion: "0.00004" },
            },
            {
                id: "google/gemini-4-hydrogen",
                name: "Google: Gemini 4 Hydrogen",
                created: 1794506460,
                context_length: 1048576,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "0.0000015", completion: "0.0000075" },
            },
            {
                id: "google/gemini-4-carbon",
                name: "Google: Gemini 4 Carbon",
                created: 1794326871,
                context_length: 1048576,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "0.000004", completion: "0.00002" },
            },
            {
                id: "anthropic/claude-fable-5.2",
                name: "Anthropic: Claude Fable 5.2",
                created: 1794253781,
                context_length: 1000000,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "0.000008", completion: "0.00004" },
            },
            {
                id: "anthropic/claude-fable-5.2:batch",
                name: "Anthropic: Claude Fable 5.2 (batch)",
                created: 1794253781,
                context_length: 1000000,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "0.000004", completion: "0.00002" },
            },
            {
                id: "anthropic/claude-mythos-5.2",
                name: "Anthropic: Claude Mythos 5.2",
                created: 1794189415,
                context_length: 1000000,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "0.000008", completion: "0.00004" },
            },
            {
                id: "openai/gpt-6-luna-pro",
                name: "OpenAI: GPT-6 Luna Pro",
                created: 1790100791,
                context_length: 1000000,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "0.0000001", completion: "0.0000005" },
            },
        ],
    };

    const frontierSel = selectFrontierModelsFromCatalog(FRONTIER_MOCK);
    check("frontier excludes image-gen nano-banana-3, :batch, and openrouter/auto",
        frontierSel.models.every((m) => m.id !== "google/gemini-nano-banana-3" && !m.id.includes(":") && !m.id.startsWith("openrouter/")),
        JSON.stringify(frontierSel.models));
    check("frontier includes neon, hydrogen, carbon, fable, mythos, astra",
        ["google/gemini-4-neon", "google/gemini-4-hydrogen", "google/gemini-4-carbon", "anthropic/claude-fable-5.2", "anthropic/claude-mythos-5.2", "openai/gpt-6.2-astra-pro"]
            .every((id) => frontierSel.models.some((m) => m.id === id)),
        JSON.stringify(frontierSel.models));
    check("frontier latest_by_family sorted newest first",
        frontierSel.latest_by_family[0].id === "google/gemini-4-neon"
        && frontierSel.latest_by_family[1].id === "openai/gpt-6.2-astra-pro"
        && frontierSel.latest_by_family[2].id === "anthropic/claude-fable-5.2",
        JSON.stringify(frontierSel.latest_by_family));

    let currentCatalog = FRONTIER_MOCK;
    let catalogFetches = 0;
    let sawAuthHeader = false;
    const store = createMemoryStore();
    const catalogFetchImpl = async (_url, init = {}) => {
        catalogFetches += 1;
        if (init && init.headers && (init.headers.Authorization || init.headers.authorization)) {
            sawAuthHeader = true;
        }
        return new Response(JSON.stringify(currentCatalog), { status: 200 });
    };

    const badModelsOrigin = await handleDemoProxy(new Request("https://proxy.example/api/demo/models", {
        method: "GET",
        headers: { Origin: "https://evil.example" },
    }), enabled, { store, catalogFetchImpl, now: NOW });
    check("models route enforces origin allowlist", badModelsOrigin.status === 403 && catalogFetches === 0);

    const firstModelsRes = await handleDemoProxy(new Request("https://proxy.example/api/demo/models", {
        method: "GET",
        headers: { Origin: "https://ai.ambulkar.com" },
    }), { DEMO_PROXY_ENABLED: "false", OPENROUTER_API_KEY: SECRET }, { store, catalogFetchImpl, now: NOW });
    const firstModelsJson = await firstModelsRes.json();
    check("models route returns live frontier list even with demo chat off and sends no auth",
        firstModelsRes.status === 200
        && firstModelsJson.ok === true
        && firstModelsJson.latest_by_family[0].id === "google/gemini-4-neon"
        && sawAuthHeader === false
        && !JSON.stringify(firstModelsJson).includes(SECRET),
        JSON.stringify(firstModelsJson));

    const cachedModelsRes = await handleDemoProxy(new Request("https://proxy.example/api/demo/models", {
        method: "GET",
        headers: { Origin: "https://ai.ambulkar.com" },
    }), enabled, { store, catalogFetchImpl, now: NOW });
    const cachedModelsJson = await cachedModelsRes.json();
    check("models route uses 30-min KV cache on normal fetch",
        cachedModelsRes.status === 200 && cachedModelsJson.cached === true && catalogFetches === 1);

    currentCatalog = {
        data: [
            {
                id: "google/gemini-5-nova",
                name: "Google: Gemini 5 Nova",
                created: 1797000000,
                context_length: 2097152,
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "0.000003", completion: "0.000015" },
            },
            ...FRONTIER_MOCK.data,
        ],
    };
    const refreshModelsRes = await handleDemoProxy(new Request("https://proxy.example/api/demo/models?refresh=1", {
        method: "GET",
        headers: { Origin: "https://ai.ambulkar.com" },
    }), enabled, { store, catalogFetchImpl, now: NOW });
    const refreshModelsJson = await refreshModelsRes.json();
    check("refresh=1 immediately picks up newly launched model",
        refreshModelsRes.status === 200
        && refreshModelsJson.cached === false
        && refreshModelsJson.latest_by_family[0].id === "google/gemini-5-nova"
        && catalogFetches === 2,
        JSON.stringify(refreshModelsJson));

    const throttledRes = await handleDemoProxy(new Request("https://proxy.example/api/demo/models?refresh=1", {
        method: "GET",
        headers: { Origin: "https://ai.ambulkar.com" },
    }), enabled, { store, catalogFetchImpl, now: NOW });
    const throttledJson = await throttledRes.json();
    check("second immediate refresh=1 respects 60s cooldown with zero KV writes",
        throttledRes.status === 200
        && throttledJson.throttled === true
        && throttledJson.latest_by_family[0].id === "google/gemini-5-nova"
        && catalogFetches === 2
        && (await store.get(FRONTIER_CATALOG_CACHE.key)) === null,
        JSON.stringify(throttledJson));

    const edgePricing = selectFrontierModelsFromCatalog({
        data: [
            {
                id: "openai/gpt-edge-blank-price",
                name: "OpenAI: GPT Edge Blank",
                created: "not-a-timestamp",
                context_length: "bad-ctx",
                architecture: { input_modalities: ["text"], output_modalities: ["text"] },
                pricing: { prompt: "", completion: "NaN" },
            },
        ],
    });
    const edgeItem = edgePricing.models[0];
    check("blank/NaN pricing yields null and invalid created/contextLength default to 0",
        Boolean(edgeItem)
        && edgeItem.promptPerM === null
        && edgeItem.completionPerM === null
        && edgeItem.created === 0
        && edgeItem.contextLength === 0,
        JSON.stringify(edgeItem));

    // --- Flagship latest-model-per-family selection tests ---
    const requiredSpecialty = [
        "cyber", "codex", "audio", "realtime", "search",
        "image", "tts", "transcribe", "embed", "moderation", "guard",
    ];
    check("FRONTIER_SPECIALTY_EXCLUDED_TOKENS exported with all required terms",
        Array.isArray(FRONTIER_SPECIALTY_EXCLUDED_TOKENS)
        && requiredSpecialty.every((t) => FRONTIER_SPECIALTY_EXCLUDED_TOKENS.includes(t)),
        JSON.stringify(FRONTIER_SPECIALTY_EXCLUDED_TOKENS));
    check("FRONTIER_CATALOG_CACHE key bumped to v2 so new picks appear immediately",
        FRONTIER_CATALOG_CACHE.key === "frontier:models:v2",
        FRONTIER_CATALOG_CACHE.key);

    const flagshipFixture = {
        data: [
            { id: "openai/gpt-6.2-cyber", name: "OpenAI: GPT-6.2 Cyber", created: 1797888342, context_length: 1050000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000005", completion: "0.000025" } },
            { id: "openai/gpt-6.3-astra", name: "OpenAI: GPT-6.3 Astra", created: 1796996550, context_length: 1050000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.00001", completion: "0.00005" } },
            { id: "openai/gpt-6.3-astra:batch", name: "OpenAI: GPT-6.3 Astra (batch)", created: 1796996550, context_length: 1050000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000005", completion: "0.000025" } },
            { id: "~openai/gpt-astra-latest", name: "OpenAI: GPT Astra Latest", created: 1798000000, context_length: 1050000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.00001", completion: "0.00005" } },
            { id: "openai/gpt-6.2-astra-pro", name: "OpenAI: GPT-6.2 Astra Pro", created: 1794938432, context_length: 1050000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000015", completion: "0.00006" } },
            { id: "x-ai/grok-4.7", name: "SpaceXSI: Grok 4.7", created: 1790007541, context_length: 500000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000002", completion: "0.000006" } },
            { id: "x-ai/grok-4.20", name: "SpaceXSI: Grok 4.20", created: 1774979019, context_length: 500000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000002", completion: "0.000006" } },
            { id: "google/gemini-helium", name: "Google: Gemini Helium", created: 1797612338, context_length: 1048576, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000003", completion: "0.000015" } },
            { id: "google/gemini-4-neon", name: "Google: Gemini 4 Neon", created: 1795006977, context_length: 1048576, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000003", completion: "0.000015" } },
        ],
    };
    const flagshipRes = selectFrontierModelsFromCatalog(flagshipFixture);
    const byFam = Object.fromEntries(flagshipRes.latest_by_family.map((m) => [m.family, m.id]));
    check("flagship picker chooses gpt-6.3-astra, grok-4.7, and gemini-helium",
        byFam.openai === "openai/gpt-6.3-astra"
        && byFam["x-ai"] === "x-ai/grok-4.7"
        && byFam.google === "google/gemini-helium",
        JSON.stringify(byFam));
    check("version parser handles dotted versions, date suffixes, and unversioned models",
        parseFrontierVersion("openai/gpt-6.3-astra") === 6.3
        && parseFrontierVersion("x-ai/grok-4.7") === 4.7
        && parseFrontierVersion("x-ai/grok-4.20") === 4.2
        && parseFrontierVersion("deepseek/deepseek-v4.1-flash-1214") === 4.1
        && parseFrontierVersion("qwen/qwen4-35b-a3b") === 4
        && parseFrontierVersion("google/gemini-helium") === null,
        "parseFrontierVersion mismatch");

    // Base model beats -pro of the same version even when -pro has a newer created timestamp
    const proTieRes = selectFrontierModelsFromCatalog({
        data: [
            { id: "openai/gpt-6.2-astra", name: "OpenAI: GPT-6.2 Astra", created: 1794938423, context_length: 1050000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.00001", completion: "0.00005" } },
            { id: "openai/gpt-6.2-astra-pro", name: "OpenAI: GPT-6.2 Astra Pro", created: 1794938432, context_length: 1050000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000015", completion: "0.00006" } },
        ],
    });
    check("base model preferred over -pro of the same version",
        proTieRes.latest_by_family[0] && proTieRes.latest_by_family[0].id === "openai/gpt-6.2-astra",
        JSON.stringify(proTieRes.latest_by_family));

    // Empty-after-filter fallback: family with only specialty models still appears (newest by date)
    const fallbackOnlyRes = selectFrontierModelsFromCatalog({
        data: [
            { id: "openai/gpt-5.6-cyber", name: "OpenAI: GPT-5.6 Cyber", created: 1793287256, context_length: 1050000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000005", completion: "0.000025" } },
            { id: "openai/gpt-6.2-cyber", name: "OpenAI: GPT-6.2 Cyber", created: 1797888342, context_length: 1050000, architecture: { input_modalities: ["text"], output_modalities: ["text"] }, pricing: { prompt: "0.000005", completion: "0.000025" } },
        ],
    });
    check("empty-after-filter family falls back to newest by created date",
        fallbackOnlyRes.latest_by_family[0] && fallbackOnlyRes.latest_by_family[0].id === "openai/gpt-6.2-cyber",
        JSON.stringify(fallbackOnlyRes.latest_by_family));
}

{
    const store = createMemoryStore();
    const fetchedHosts = [];
    let upstreamCount = 0;
    const sourcesFetchImpl = async (url, init = {}) => {
        upstreamCount += 1;
        const parsed = new URL(url);
        fetchedHosts.push(parsed.hostname);
        if (init.headers && init.headers.Authorization) {
            throw new Error("API key leaked into /api/demo/sources upstream header");
        }
        if (parsed.hostname === "en.wikipedia.org" && parsed.pathname.includes("/w/api.php")) {
            return new Response(JSON.stringify({
                query: {
                    pages: {
                        "123": {
                            index: 1,
                            title: "Quantum computing",
                            extract: "Quantum computing uses quantum mechanical phenomena such as superposition and entanglement to perform computation.",
                        },
                    },
                },
            }), { status: 200 });
        }
        if (parsed.hostname === "api.openalex.org") {
            return new Response(JSON.stringify({
                results: [{
                    id: "https://openalex.org/W123",
                    title: "Quantum error correction benchmark",
                    primary_location: { landing_page_url: "https://arxiv.org/abs/2501.00001" },
                }],
            }), { status: 200 });
        }
        if (parsed.hostname === "hacker-news.firebaseio.com" && parsed.pathname.endsWith("/topstories.json")) {
            return new Response(JSON.stringify([101, 102]), { status: 200 });
        }
        if (parsed.hostname === "hacker-news.firebaseio.com" && parsed.pathname.endsWith("/item/101.json")) {
            return new Response(JSON.stringify({
                id: 101,
                type: "story",
                title: "Quantum hardware milestone announced",
                url: "https://example.org/quantum-news",
                score: 420,
                descendants: 88,
                time: 1796959000,
                kids: [201],
            }), { status: 200 });
        }
        if (parsed.hostname === "hacker-news.firebaseio.com" && parsed.pathname.endsWith("/item/102.json")) {
            return new Response(JSON.stringify({
                id: 102,
                type: "story",
                title: "Fed holds rates steady",
                url: "https://example.org/fed",
                score: 210,
                descendants: 44,
                time: 1796959000,
            }), { status: 200 });
        }
        if (parsed.hostname === "hacker-news.firebaseio.com" && parsed.pathname.endsWith("/item/201.json")) {
            return new Response(JSON.stringify({
                id: 201,
                text: "Detailed benchmark comment showing error rates dropped below fault-tolerant threshold across 100 qubits.",
            }), { status: 200 });
        }
        if (parsed.hostname === "feeds.finance.yahoo.com") {
            return new Response(
                "<rss><channel><item><title>S&amp;P 500 hits record close</title><link>https://finance.yahoo.com/news/sp500</link><pubDate>Mon, 15 Dec 2026 12:00:00 GMT</pubDate></item></channel></rss>",
                { status: 200 },
            );
        }
        return new Response("not mocked", { status: 404 });
    };

    const searchReq = new Request("https://proxy.example/api/demo/sources?kind=search&q=Quantum&mode=academic", {
        method: "GET",
        headers: { Origin: "https://ai.ambulkar.com", "CF-Connecting-IP": "198.51.100.77" },
    });
    const res1 = await handleDemoProxy(searchReq, enabled, { store, sourcesFetchImpl, now: NOW });
    const j1 = await res1.json();
    check("sources search returns allowlisted multi-domain sources",
        res1.status === 200
        && j1.ok === true
        && j1.cached === false
        && j1.sources.some((s) => s.domain === "wikipedia.org")
        && j1.sources.some((s) => s.domain === "arxiv.org")
        && j1.sources.some((s) => s.domain === "example.org")
        && fetchedHosts.every((h) => ALLOWED_SOURCE_HOSTS.has(h)),
        JSON.stringify(j1));

    check("SOURCES_LIMITS lowered to visitorDaily=20 and globalDaily=150 under 1k KV budget",
        SOURCES_LIMITS.visitorDaily === 20
        && SOURCES_LIMITS.globalDaily === 150
        && KV_WRITE_BUDGET.worstCaseDailyTotal === 351
        && KV_WRITE_BUDGET.worstCaseDailyTotal < KV_WRITE_BUDGET.freeTierLimit,
        JSON.stringify({ SOURCES_LIMITS, KV_WRITE_BUDGET }));

    const callsBeforeCache = upstreamCount;
    const budgetAfterMiss = JSON.parse(await store.get("srcbudget:2026-12-10"));
    const res2 = await handleDemoProxy(searchReq, enabled, { store, sourcesFetchImpl, now: NOW });
    const j2 = await res2.json();
    const budgetAfterCacheHit = JSON.parse(await store.get("srcbudget:2026-12-10"));
    check("sources search uses public cache on repeat query without incrementing quota counters",
        res2.status === 200 && j2.cached === true && upstreamCount === callsBeforeCache && budgetAfterMiss.total === 1 && budgetAfterCacheHit.total === 1,
        JSON.stringify({ j2, budgetAfterMiss, budgetAfterCacheHit }));

    const trendRes = await handleDemoProxy(
        new Request("https://proxy.example/api/demo/sources?kind=trending&mode=finance", {
            method: "GET",
            headers: { Origin: "https://ai.ambulkar.com", "CF-Connecting-IP": "198.51.100.77" },
        }),
        enabled,
        { store, sourcesFetchImpl, now: NOW },
    );
    const trendJson = await trendRes.json();
    check("sources trending finance parses Yahoo RSS XML without rss2json",
        trendRes.status === 200 && trendJson.ok === true && trendJson.items.length === 1 && trendJson.items[0].source === "yahoo_rss",
        JSON.stringify(trendJson));

    // Direct security checks on fetchAllowedSourceText
    const unallowlisted = await fetchAllowedSourceText("https://evil.example/data", async () => {
        throw new Error("should never fetch unallowlisted host");
    });
    check("fetchAllowedSourceText rejects unallowlisted host", !unallowlisted.ok && unallowlisted.code === "SOURCE_HOST_NOT_ALLOWED");
    const nonHttps = await fetchAllowedSourceText("http://en.wikipedia.org/api/rest_v1/page/summary/AI", async () => {
        throw new Error("should never fetch http");
    });
    check("fetchAllowedSourceText rejects http", !nonHttps.ok && nonHttps.code === "SOURCE_HOST_NOT_ALLOWED");
    const oversize = await fetchAllowedSourceText("https://en.wikipedia.org/api/rest_v1/page/summary/Huge", async () => (
        new Response("x".repeat(SOURCES_LIMITS.maxUpstreamBytes + 50), { status: 200 })
    ));
    check("fetchAllowedSourceText enforces maxUpstreamBytes cap", !oversize.ok && oversize.code === "UPSTREAM_TOO_LARGE", JSON.stringify(oversize));

    // Origin rejection & cache-first per-visitor cap (1 uncached search miss used so far -> 19 more search misses allowed = 20 per-kind visitor cap)
    const badOrigin = await handleDemoProxy(
        new Request("https://proxy.example/api/demo/sources?kind=trending&mode=web", {
            method: "GET",
            headers: { Origin: "https://lab.ambulkar.com", "CF-Connecting-IP": "198.51.100.77" },
        }),
        enabled,
        { store, sourcesFetchImpl, now: NOW },
    );
    check("sources rejects disallowed origin", badOrigin.status === 403 && (await badOrigin.json()).code === "ORIGIN_NOT_ALLOWED");

    for (let i = 0; i < 19; i += 1) {
        const missReq = new Request(`https://proxy.example/api/demo/sources?kind=search&q=Quantum+${i}&mode=academic`, {
            method: "GET",
            headers: { Origin: "https://ai.ambulkar.com", "CF-Connecting-IP": "198.51.100.77" },
        });
        const slot = await handleDemoProxy(missReq, enabled, { store, sourcesFetchImpl, now: NOW });
        if (slot.status !== 200) check(`sources visitor slot ${i}`, false, JSON.stringify(await slot.json()));
    }
    const cachedWhileCapped = await handleDemoProxy(searchReq, enabled, { store, sourcesFetchImpl, now: NOW });
    check("cached query still succeeds when visitor is at 20/day miss cap",
        cachedWhileCapped.status === 200 && (await cachedWhileCapped.json()).cached === true);

    const capped = await handleDemoProxy(
        new Request("https://proxy.example/api/demo/sources?kind=search&q=Quantum+61&mode=academic", {
            method: "GET",
            headers: { Origin: "https://ai.ambulkar.com", "CF-Connecting-IP": "198.51.100.77" },
        }),
        enabled,
        { store, sourcesFetchImpl, now: NOW },
    );
    check("sources enforces 20/visitor/day upstream cap without touching chat stats",
        capped.status === 429 && (await capped.json()).code === "VISITOR_DAILY_CAP" && (await store.get("budget:2026-12")) === null);

    await store.put("srcbudget:2026-12-10", JSON.stringify({ total: 150, byKind: { search: 150 }, visitors: {} }), { expirationTtl: 172800 });
    const globalCapped = await handleDemoProxy(
        new Request("https://proxy.example/api/demo/sources?kind=search&q=BrandNewGlobal&mode=academic", {
            method: "GET",
            headers: { Origin: "https://ai.ambulkar.com", "CF-Connecting-IP": "198.51.100.99" },
        }),
        enabled,
        { store, sourcesFetchImpl, now: NOW },
    );
    check("sources enforces 150/day global upstream cap on cache miss",
        globalCapped.status === 429 && (await globalCapped.json()).code === "GLOBAL_DAILY_CAP");
}

// --- Task 1: trending&mode=web, fail-closed KV store, edge cache fallback & worst-case daily KV write budget ---
{
    function makeCountingStore(inner = createMemoryStore()) {
        const stats = { gets: 0, puts: 0, keys: new Map() };
        return {
            stats,
            async get(key) {
                stats.gets += 1;
                return inner.get(key);
            },
            async put(key, value, opts) {
                stats.puts += 1;
                stats.keys.set(key, (stats.keys.get(key) || 0) + 1);
                return inner.put(key, value, opts);
            },
            dump() { return inner.dump(); },
        };
    }

    const store = makeCountingStore();
    const edgeMap = new Map();
    const mockEdgeCache = {
        async match(url) {
            return edgeMap.has(url) ? edgeMap.get(url).clone() : undefined;
        },
        async put(url, res) {
            edgeMap.set(url, res.clone());
        },
    };
    const publicCache = createPublicCache({ edgeCache: mockEdgeCache, nowFn: () => NOW().getTime() });
    const mockFetch = async (url) => {
        const u = String(url);
        if (u.includes("topstories.json")) return new Response(JSON.stringify([301]), { status: 200 });
        if (u.includes("/item/301.json")) {
            return new Response(JSON.stringify({ id: 301, title: "Web Trending Story", url: "https://example.org/t1", score: 50, descendants: 5 }), { status: 200 });
        }
        if (u.includes("finance.yahoo.com")) {
            return new Response(JSON.stringify({ chart: { result: [{ meta: { regularMarketPrice: 100, chartPreviousClose: 99 } }] } }), { status: 200 });
        }
        if (u.includes("openrouter.ai/api/v1/models")) {
            return new Response(JSON.stringify(MOCK_CATALOG), { status: 200 });
        }
        if (u.includes("openrouter.ai/api/v1/chat/completions")) {
            return upstreamOk("openai/gpt-6-luna-pro");
        }
        return new Response("not mocked", { status: 404 });
    };

    // 1. GET /api/demo/sources?kind=trending&mode=web returns 200 with items; repeat hit writes 0 KV keys
    const trendWebReq = () => new Request("https://proxy.example/api/demo/sources?kind=trending&mode=web", {
        method: "GET",
        headers: { Origin: "https://ai.ambulkar.com", "CF-Connecting-IP": "198.51.100.55" },
    });
    const tw1 = await handleDemoProxy(trendWebReq(), enabled, { store, publicCache, sourcesFetchImpl: mockFetch, now: NOW });
    const tw1Json = await tw1.json();
    const putsAfterTw1 = store.stats.puts;
    const tw2 = await handleDemoProxy(trendWebReq(), enabled, { store, publicCache, sourcesFetchImpl: mockFetch, now: NOW });
    const tw2Json = await tw2.json();
    check("trending&mode=web returns 200 with items and repeat hit uses 0 KV writes",
        tw1.status === 200 && tw1Json.items.length === 1 && tw2.status === 200 && tw2Json.cached === true && store.stats.puts === putsAfterTw1,
        JSON.stringify({ tw1Json, tw2Json, putsAfterTw1, putsNow: store.stats.puts }));

    // 2. Tickers, models (incl. refresh=1), and status write 0 KV keys
    const putsBeforePublic = store.stats.puts;
    await handleDemoProxy(new Request("https://proxy.example/api/demo/tickers", { headers: { Origin: "https://ai.ambulkar.com" } }), enabled, { store, publicCache, tickerFetchImpl: mockFetch, now: NOW });
    await handleDemoProxy(new Request("https://proxy.example/api/demo/models", { headers: { Origin: "https://ai.ambulkar.com" } }), enabled, { store, publicCache, catalogFetchImpl: mockFetch, now: NOW });
    await handleDemoProxy(new Request("https://proxy.example/api/demo/models?refresh=1", { headers: { Origin: "https://ai.ambulkar.com" } }), enabled, { store, publicCache, catalogFetchImpl: mockFetch, now: NOW });
    await handleDemoProxy(new Request("https://proxy.example/api/demo/status", { headers: { Origin: "https://ai.ambulkar.com" } }), enabled, { store, publicCache, catalogFetchImpl: mockFetch, now: NOW });
    check("tickers, models, refresh=1, and status write 0 KV keys", store.stats.puts === putsBeforePublic, `delta=${store.stats.puts - putsBeforePublic}`);

    // 3. Fail-closed on KV get throw, corrupt JSON, and KV put throw BEFORE any OpenRouter call
    for (const [label, badStore] of [
        ["kv get throws", { async get() { throw new Error("kv down"); }, async put() {} }],
        ["kv corrupt json", { async get(k) { return k.startsWith("budget:") ? "{corrupt" : "salt123"; }, async put() {} }],
        ["kv put throws", { async get(k) { return k.startsWith("salt:") ? "salt123" : null; }, async put() { throw new Error("quota exceeded"); } }],
    ]) {
        let paidCalls = 0;
        const failRes = await handleDemoProxy(chatRequest({ question: "Should never bill" }), enabled, {
            store: badStore,
            now: NOW,
            fetchImpl: async (u) => {
                if (String(u).includes("chat/completions")) paidCalls += 1;
                return new Response(JSON.stringify(MOCK_CATALOG), { status: 200 });
            },
        });
        const failJson = await failRes.json();
        check(`chat fails closed when ${label}`,
            failRes.status === 503 && failJson.code === "SPEND_STORE_UNAVAILABLE" && paidCalls === 0,
            JSON.stringify({ status: failRes.status, failJson, paidCalls }));
    }

    // 4. Throwing edge cache falls back gracefully to upstream (still 200)
    const brokenEdge = {
        async match() { throw new Error("edge down"); },
        async put() { throw new Error("edge put down"); },
    };
    const fallbackCache = createPublicCache({ edgeCache: brokenEdge, nowFn: () => NOW().getTime() });
    const fbRes = await handleDemoProxy(new Request("https://proxy.example/api/demo/tickers", { headers: { Origin: "https://ai.ambulkar.com" } }), enabled, {
        store: makeCountingStore(),
        publicCache: fallbackCache,
        tickerFetchImpl: mockFetch,
        now: NOW,
    });
    check("edge cache errors fall back gracefully to upstream", fbRes.status === 200 && Object.keys((await fbRes.json()).tickers).length === 8);

    // 5. Full worst-case daily KV write simulation: 100 chats + 150 uncached source misses + 288 ticker checks + 48 model syncs + 50 status checks
    const simStore = makeCountingStore();
    const simCache = createPublicCache({ edgeCache: mockEdgeCache, nowFn: () => NOW().getTime() });
    const simSrcFetch = async (url) => {
        const u = String(url);
        if (u.includes("en.wikipedia.org")) {
            return new Response(JSON.stringify({ query: { pages: { "1": { index: 1, title: "Topic", extract: "Sufficiently long Wikipedia extract text for caching." } } } }), { status: 200 });
        }
        return mockFetch(url);
    };
    for (let i = 0; i < 100; i += 1) {
        const ip = `198.51.101.${Math.floor(i / 5)}`;
        const r = await handleDemoProxy(chatRequest({ question: `Sim chat ${i}` }, "https://ai.ambulkar.com", ip), enabled, {
            store: simStore, publicCache: simCache, fetchImpl: mockFetch, now: NOW,
        });
        if (r.status !== 200) check(`sim chat ${i}`, false, JSON.stringify(await r.json()));
    }
    for (let i = 0; i < 150; i += 1) {
        const ip = `198.51.102.${Math.floor(i / 10)}`;
        const r = await handleDemoProxy(new Request(`https://proxy.example/api/demo/sources?kind=search&q=SimQuery${i}&mode=web`, {
            method: "GET",
            headers: { Origin: "https://ai.ambulkar.com", "CF-Connecting-IP": ip },
        }), enabled, { store: simStore, publicCache: simCache, sourcesFetchImpl: simSrcFetch, now: NOW });
        if (r.status !== 200) check(`sim source ${i}`, false, JSON.stringify(await r.json()));
    }
    for (let i = 0; i < 288; i += 1) {
        await handleDemoProxy(new Request("https://proxy.example/api/demo/tickers", { headers: { Origin: "https://ai.ambulkar.com" } }), enabled, {
            store: simStore, publicCache: simCache, tickerFetchImpl: mockFetch, now: NOW,
        });
    }
    for (let i = 0; i < 48; i += 1) {
        await handleDemoProxy(new Request("https://proxy.example/api/demo/models", { headers: { Origin: "https://ai.ambulkar.com" } }), enabled, {
            store: simStore, publicCache: simCache, catalogFetchImpl: mockFetch, now: NOW,
        });
    }
    for (let i = 0; i < 50; i += 1) {
        await handleDemoProxy(new Request("https://proxy.example/api/demo/status", { headers: { Origin: "https://ai.ambulkar.com" } }), enabled, {
            store: simStore, publicCache: simCache, catalogFetchImpl: mockFetch, now: NOW,
        });
    }
    check("worst-case daily KV writes stay strictly <= 351 and under 1000 free tier",
        simStore.stats.puts <= KV_WRITE_BUDGET.worstCaseDailyTotal && simStore.stats.puts < 1000,
        JSON.stringify({ totalPuts: simStore.stats.puts, budget: KV_WRITE_BUDGET, byKey: Object.fromEntries(simStore.stats.keys) }));
}

console.log(JSON.stringify({ ok: true, checks: checks.length }));
