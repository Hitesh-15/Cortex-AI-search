/**
 * Mocked Worker checks ($0.00). The auto router is not permitted for visitors.
 */
import {
    VISITOR_MODELS,
    LIMITS,
    handleDemoProxy,
    createMemoryStore,
    originAllowed,
    isVisitorModel,
    estimateUsd,
} from "../workers/demo_proxy_core.js";

const checks = [];
function check(name, ok, detail = "") {
    checks.push({ name, ok, detail });
    if (!ok) {
        throw new Error(`${name}: ${detail}`);
    }
}

check("allowlist is the two named models", VISITOR_MODELS.length === 2
    && VISITOR_MODELS[0] === "google/gemini-2.5-flash"
    && VISITOR_MODELS[1] === "openai/gpt-4o-mini");
check("auto router is not permitted", isVisitorModel("openrouter/auto") === false && !VISITOR_MODELS.includes("openrouter/auto"));
check("localhost origin", originAllowed("http://localhost:8080") && originAllowed("http://127.0.0.1:8080"));
check("wildcard origin rejected", originAllowed("*") === false && originAllowed("https://evil.example") === false);
check("max tokens", LIMITS.maxOutputTokens === 600 && LIMITS.visitorDaily === 10 && LIMITS.globalDaily === 100 && LIMITS.monthlyUsd === 5);
check("named rate", estimateUsd("google/gemini-2.5-flash", 1_000_000, 1_000_000) === 2.8);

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

function upstreamOk(extra = {}) {
    return new Response(JSON.stringify({
        model: "google/gemini-2.5-flash",
        choices: [{ message: { content: "CPI rose 2.5 percent." } }],
        usage: { prompt_tokens: 20, completion_tokens: 8, total_tokens: 28, cost: 0.00001, ...extra },
    }), { status: 200, headers: { "Content-Type": "application/json" } });
}

async function runChat(env, store, body, opts = {}) {
    const calls = [];
    const fetchImpl = async (url, init) => {
        calls.push({ url: String(url), init });
        if (opts.fail) return new Response("no", { status: 500 });
        return opts.upstream || upstreamOk();
    };
    const res = await handleDemoProxy(chatRequest(body, opts.origin, opts.ip), env, {
        store,
        fetchImpl,
        now: NOW,
    });
    const json = await res.json();
    return { status: res.status, json, calls, headers: Object.fromEntries(res.headers.entries()) };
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
    check("disabled flag", res.status === 503 && json.code === "DEMO_DISABLED" && called === false, JSON.stringify(json));
    check("disabled body has no secret", !JSON.stringify(json).includes(SECRET));
}

{
    const store = createMemoryStore();
    const bad = await runChat(enabled, store, { question: "What is CPI?" }, { origin: "https://evil.example" });
    check("bad origin", bad.status === 403 && bad.json.code === "ORIGIN_NOT_ALLOWED" && bad.calls.length === 0);
    const star = await handleDemoProxy(chatRequest({ question: "What is CPI?" }, "*"), enabled, { store, now: NOW, fetchImpl: async () => upstreamOk() });
    const starJson = await star.json();
    check("star origin", star.status === 403 && starJson.code === "ORIGIN_NOT_ALLOWED");
    const local = await runChat(enabled, store, { question: "What is CPI?", model: "google/gemini-2.5-flash" }, { origin: "http://localhost:8080" });
    check("localhost chat", local.status === 200 && local.json.ok === true, JSON.stringify(local.json));
}

{
    const store = createMemoryStore();
    const banned = await runChat(enabled, store, { question: "What is CPI?", model: "openrouter/auto" }); // openrouter/auto is not permitted
    check("rejects auto router", banned.status === 400 && banned.json.code === "OPENROUTER_MODEL_NOT_ALLOWED" && banned.calls.length === 0, JSON.stringify(banned.json));
    const other = await runChat(enabled, store, { question: "What is CPI?", model: "anthropic/claude-opus-4" });
    check("rejects unlisted model", other.status === 400 && other.calls.length === 0);
    const mini = await runChat(enabled, createMemoryStore(), { question: "What is CPI?", model: "openai/gpt-4o-mini" });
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
    check("visitor daily cap", blocked.status === 429 && blocked.json.code === "VISITOR_DAILY_CAP" && blocked.calls.length === 0, JSON.stringify(blocked.json));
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
    check("monthly budget", blocked.status === 429 && blocked.json.code === "MONTHLY_BUDGET" && blocked.calls.length === 0, JSON.stringify(blocked.json));
}

{
    const store = createMemoryStore();
    const missingCost = await runChat(enabled, store, { question: "Estimate please" }, {
        upstream: new Response(JSON.stringify({
            model: "google/gemini-2.5-flash",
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
    const res = await handleDemoProxy(new Request("https://proxy.example/api/demo/status", { method: "GET" }), enabled, { store, now: NOW });
    const json = await res.json();
    const text = JSON.stringify(json);
    check("status shape", json.ok === true && json.enabled === true && json.configured === true && "calls_used_today" in json && "spend_month_usd" in json, text);
    check("status has no secret", !text.includes(SECRET) && !text.includes("203.0.113") && !text.toLowerCase().includes("question"));
    const denied = await handleDemoProxy(new Request("https://proxy.example/api/demo/status", {
        method: "GET",
        headers: { Origin: "https://evil.example" },
    }), enabled, { store, now: NOW });
    check("status origin", denied.status === 403);
}

{
    const res = await handleDemoProxy(new Request("https://proxy.example/api/demo/chat", {
        method: "OPTIONS",
        headers: { Origin: "https://ai.ambulkar.com" },
    }), enabled, { now: NOW });
    check("cors allow origin", res.status === 204 && res.headers.get("Access-Control-Allow-Origin") === "https://ai.ambulkar.com");
    check("cors is not wildcard", res.headers.get("Access-Control-Allow-Origin") !== "*");
}

console.log(JSON.stringify({ ok: true, checks: checks.length }));
