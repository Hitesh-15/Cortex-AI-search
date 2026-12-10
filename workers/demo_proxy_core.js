/**
 * Public demo proxy logic for the free Cloudflare Workers plan.
 * The Worker entrypoint is demo_proxy.js. This module has no secrets of its own.
 *
 * Caps live in Workers KV (free tier). Durable Objects are not on the free plan.
 * KV is eventually consistent, which is acceptable at the 100 request/day cap.
 * Questions, answers, and raw IP addresses are never written to KV.
 */

export const VISITOR_MODELS = Object.freeze([
    "google/gemini-2.5-flash",
    "openai/gpt-4o-mini",
]);

export const MODEL_RATES = Object.freeze({
    "google/gemini-2.5-flash": { promptPerM: 0.30, completionPerM: 2.50 },
    "openai/gpt-4o-mini": { promptPerM: 0.15, completionPerM: 0.60 },
});

export const LIMITS = Object.freeze({
    maxQuestionChars: 1000,
    maxOutputTokens: 600,
    visitorDaily: 10,
    globalDaily: 100,
    monthlyUsd: 5,
    reservePromptTokens: 2000,
    reserveCompletionTokens: 600,
});

const EXACT_ORIGINS = new Set([
    "https://ai.ambulkar.com",
    "https://lab.ambulkar.com",
]);

export function createMemoryStore(nowFn = () => Date.now()) {
    const map = new Map();
    return {
        async get(key) {
            const row = map.get(key);
            if (!row) return null;
            if (row.expires && row.expires <= nowFn()) {
                map.delete(key);
                return null;
            }
            return row.value;
        },
        async put(key, value, opts = {}) {
            const ttl = Number(opts && opts.expirationTtl) || 0;
            map.set(String(key), {
                value: String(value),
                expires: ttl > 0 ? nowFn() + ttl * 1000 : 0,
            });
        },
        dump() {
            const out = {};
            for (const [key, row] of map.entries()) out[key] = row.value;
            return out;
        },
    };
}

export function originAllowed(origin) {
    const value = String(origin || "").trim();
    if (!value || value === "*" || value === "null") return false;
    if (EXACT_ORIGINS.has(value)) return true;
    let parsed;
    try {
        parsed = new URL(value);
    } catch (e) {
        return false;
    }
    if (parsed.protocol !== "http:") return false;
    if (parsed.username || parsed.password) return false;
    if (parsed.hostname !== "localhost" && parsed.hostname !== "127.0.0.1") return false;
    return true;
}

export function isVisitorModel(model) {
    return VISITOR_MODELS.includes(String(model || "").trim());
}

export function estimateUsd(model, promptTokens, completionTokens) {
    const rate = MODEL_RATES[String(model || "").trim()];
    if (!rate) return null;
    const prompt = Math.max(0, Number(promptTokens) || 0);
    const completion = Math.max(0, Number(completionTokens) || 0);
    const usd = (prompt / 1_000_000) * rate.promptPerM + (completion / 1_000_000) * rate.completionPerM;
    return Number(Math.max(0, usd).toFixed(6));
}

function roundUsd(value) {
    return Number(Math.max(0, Number(value) || 0).toFixed(6));
}

function emptyDay() {
    return { requests: 0, spendUsd: 0, latencySumMs: 0, latencyCount: 0, models: {} };
}

function emptyMonth() {
    return { spendUsd: 0 };
}

async function readJson(store, key, fallback) {
    const raw = await store.get(key);
    if (!raw) return fallback();
    try {
        const parsed = JSON.parse(raw);
        if (!parsed || typeof parsed !== "object") return fallback();
        return parsed;
    } catch (e) {
        return fallback();
    }
}

function adaptKv(kv) {
    if (!kv || typeof kv.get !== "function" || typeof kv.put !== "function") return null;
    return {
        async get(key) {
            const value = await kv.get(key);
            return value == null ? null : String(value);
        },
        async put(key, value, opts) {
            await kv.put(key, String(value), opts || {});
        },
    };
}

async function sha256Hex(text) {
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(text)));
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function visitorKey(store, day, ip, envSalt) {
    let salt = String(envSalt || "").trim();
    if (!salt) {
        const saltKey = `salt:${day}`;
        salt = (await store.get(saltKey)) || "";
        if (!salt) {
            const bytes = new Uint8Array(16);
            crypto.getRandomValues(bytes);
            salt = [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
            await store.put(saltKey, salt, { expirationTtl: 172800 });
        }
    }
    const hash = await sha256Hex(`${salt}|${day}|${ip}`);
    return `vis:${day}:${hash}`;
}

function demoEnabled(env) {
    return String(env && env.DEMO_PROXY_ENABLED || "").trim().toLowerCase() === "true";
}

function configured(env) {
    return Boolean(env && String(env.OPENROUTER_API_KEY || "").trim());
}

function corsHeaders(origin) {
    return {
        "Access-Control-Allow-Origin": origin,
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
        Vary: "Origin",
        "Cache-Control": "no-store",
    };
}

function jsonResponse(status, body, origin) {
    const headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
    };
    if (origin && originAllowed(origin)) {
        Object.assign(headers, corsHeaders(origin));
    }
    return new Response(JSON.stringify(body), { status, headers });
}

function statusPayload(env, dayStats, monthStats) {
    const requests = Math.max(0, Math.round(Number(dayStats.requests) || 0));
    const remaining = Math.max(0, LIMITS.globalDaily - requests);
    const latencyCount = Math.max(0, Math.round(Number(dayStats.latencyCount) || 0));
    const latencySum = Math.max(0, Number(dayStats.latencySumMs) || 0);
    return {
        ok: true,
        enabled: demoEnabled(env),
        configured: configured(env),
        spend_today_usd: roundUsd(dayStats.spendUsd),
        spend_month_usd: roundUsd(monthStats.spendUsd),
        monthly_budget_usd: LIMITS.monthlyUsd,
        requests_today: requests,
        calls_used_today: requests,
        max_daily_requests: LIMITS.globalDaily,
        requests_remaining_today: remaining,
        avg_latency_ms: latencyCount > 0 ? Math.round(latencySum / latencyCount) : 0,
        models_used: dayStats.models && typeof dayStats.models === "object" ? dayStats.models : {},
    };
}

async function loadStats(store, day, month) {
    const dayStats = await readJson(store, `day:${day}`, emptyDay);
    const monthStats = await readJson(store, `month:${month}`, emptyMonth);
    dayStats.requests = Math.max(0, Math.round(Number(dayStats.requests) || 0));
    dayStats.spendUsd = roundUsd(dayStats.spendUsd);
    dayStats.latencySumMs = Math.max(0, Number(dayStats.latencySumMs) || 0);
    dayStats.latencyCount = Math.max(0, Math.round(Number(dayStats.latencyCount) || 0));
    if (!dayStats.models || typeof dayStats.models !== "object") dayStats.models = {};
    monthStats.spendUsd = roundUsd(monthStats.spendUsd);
    return { dayStats, monthStats };
}

async function saveStats(store, day, month, dayStats, monthStats) {
    await store.put(`day:${day}`, JSON.stringify(dayStats), { expirationTtl: 172800 });
    await store.put(`month:${month}`, JSON.stringify(monthStats), { expirationTtl: 3456000 });
}

function applySpend(dayStats, monthStats, delta) {
    dayStats.spendUsd = roundUsd(roundUsd(dayStats.spendUsd) + delta);
    monthStats.spendUsd = roundUsd(roundUsd(monthStats.spendUsd) + delta);
}

export async function handleDemoProxy(request, env = {}, deps = {}) {
    const now = deps.now ? new Date(deps.now()) : new Date();
    const day = now.toISOString().slice(0, 10);
    const month = day.slice(0, 7);
    const origin = request.headers.get("Origin") || "";
    const method = String(request.method || "GET").toUpperCase();
    let pathname = "/";
    try {
        pathname = new URL(request.url).pathname;
    } catch (e) {
        pathname = "/";
    }

    if (method === "OPTIONS") {
        if (!originAllowed(origin)) {
            return jsonResponse(403, { ok: false, code: "ORIGIN_NOT_ALLOWED", error: "Origin not allowed" }, "");
        }
        return new Response(null, { status: 204, headers: corsHeaders(origin) });
    }

    const store = deps.store || adaptKv(env.DEMO_KV);
    const needsOrigin = method === "POST" || Boolean(origin);
    if (needsOrigin && !originAllowed(origin)) {
        return jsonResponse(403, { ok: false, code: "ORIGIN_NOT_ALLOWED", error: "Origin not allowed" }, "");
    }

    if (method === "GET" && pathname === "/api/demo/status") {
        if (!store) {
            return jsonResponse(200, statusPayload(env, emptyDay(), emptyMonth()), origin);
        }
        const { dayStats, monthStats } = await loadStats(store, day, month);
        return jsonResponse(200, statusPayload(env, dayStats, monthStats), origin);
    }

    if (!(method === "POST" && pathname === "/api/demo/chat")) {
        return jsonResponse(404, { ok: false, code: "NOT_FOUND", error: "Not found" }, origin);
    }

    if (!demoEnabled(env) || !configured(env) || !store) {
        return jsonResponse(503, { ok: false, code: "DEMO_DISABLED", error: "Live demo is off" }, origin);
    }

    let payload = null;
    try {
        payload = await request.json();
    } catch (e) {
        payload = null;
    }
    if (!payload || typeof payload !== "object") {
        return jsonResponse(400, { ok: false, code: "BAD_REQUEST", error: "Question is required" }, origin);
    }

    const question = String(payload.question || "").trim();
    if (!question) {
        return jsonResponse(400, { ok: false, code: "QUESTION_REQUIRED", error: "Question is required" }, origin);
    }
    if (question.length > LIMITS.maxQuestionChars) {
        return jsonResponse(400, { ok: false, code: "QUESTION_TOO_LONG", error: "Question is too long" }, origin);
    }

    const requestedModel = payload.model == null || String(payload.model).trim() === ""
        ? VISITOR_MODELS[0]
        : String(payload.model).trim();
    if (!isVisitorModel(requestedModel)) {
        return jsonResponse(400, {
            ok: false,
            code: "OPENROUTER_MODEL_NOT_ALLOWED",
            error: "Visitors may use only fixed, named cheap models",
        }, origin);
    }

    const ip = String(request.headers.get("CF-Connecting-IP") || "").trim();
    if (!ip) {
        return jsonResponse(400, { ok: false, code: "VISITOR_IP_REQUIRED", error: "Visitor address is required" }, origin);
    }

    const visKey = await visitorKey(store, day, ip, env.DEMO_VISITOR_SALT);
    const visitorCount = Math.max(0, Math.round(Number(await store.get(visKey)) || 0));
    const { dayStats, monthStats } = await loadStats(store, day, month);
    if (visitorCount >= LIMITS.visitorDaily) {
        return jsonResponse(429, { ok: false, code: "VISITOR_DAILY_CAP", error: "Demo limit reached, try tomorrow" }, origin);
    }
    if (dayStats.requests >= LIMITS.globalDaily) {
        return jsonResponse(429, { ok: false, code: "GLOBAL_DAILY_CAP", error: "Demo limit reached, try tomorrow" }, origin);
    }
    const reserve = estimateUsd(requestedModel, LIMITS.reservePromptTokens, LIMITS.reserveCompletionTokens);
    if (roundUsd(monthStats.spendUsd + reserve) > LIMITS.monthlyUsd) {
        return jsonResponse(429, { ok: false, code: "MONTHLY_BUDGET", error: "Demo monthly limit reached" }, origin);
    }

    dayStats.requests += 1;
    applySpend(dayStats, monthStats, reserve);
    await store.put(visKey, String(visitorCount + 1), { expirationTtl: 172800 });
    await saveStats(store, day, month, dayStats, monthStats);

    const fetchImpl = deps.fetchImpl || fetch;
    const apiKey = String(env.OPENROUTER_API_KEY).trim();
    const started = Date.now();
    let upstream;
    try {
        upstream = await fetchImpl("https://openrouter.ai/api/v1/chat/completions", {
            method: "POST",
            redirect: "manual",
            headers: {
                Authorization: `Bearer ${apiKey}`,
                "Content-Type": "application/json",
            },
            body: JSON.stringify({
                model: requestedModel,
                max_tokens: LIMITS.maxOutputTokens,
                temperature: 0.2,
                messages: [
                    {
                        role: "system",
                        content: "Answer the public question directly and concisely. Do not invent citations.",
                    },
                    { role: "user", content: question },
                ],
            }),
        });
    } catch (e) {
        upstream = null;
    }

    const refund = async () => {
        const currentVisitor = Math.max(0, Math.round(Number(await store.get(visKey)) || 0));
        await store.put(visKey, String(Math.max(0, currentVisitor - 1)), { expirationTtl: 172800 });
        const fresh = await loadStats(store, day, month);
        fresh.dayStats.requests = Math.max(0, fresh.dayStats.requests - 1);
        applySpend(fresh.dayStats, fresh.monthStats, -reserve);
        await saveStats(store, day, month, fresh.dayStats, fresh.monthStats);
    };

    if (!upstream || !upstream.ok || (upstream.status >= 300 && upstream.status < 400)) {
        await refund();
        return jsonResponse(503, { ok: false, code: "DEMO_UPSTREAM", error: "Live demo is off" }, origin);
    }

    let data = null;
    try {
        data = await upstream.json();
    } catch (e) {
        data = null;
    }
    const answer = data && data.choices && data.choices[0] && data.choices[0].message
        ? String(data.choices[0].message.content || "").trim()
        : "";
    if (!answer) {
        await refund();
        return jsonResponse(503, { ok: false, code: "DEMO_UPSTREAM", error: "Live demo is off" }, origin);
    }

    const usage = data && data.usage && typeof data.usage === "object" ? data.usage : {};
    const promptTokens = Math.max(0, Math.round(Number(usage.prompt_tokens) || 0));
    const completionTokens = Math.max(0, Math.round(Number(usage.completion_tokens) || 0));
    const totalTokens = Math.max(0, Math.round(Number(usage.total_tokens) || (promptTokens + completionTokens)));
    let costUsd = null;
    let costSource = "estimated";
    if (usage.cost !== undefined && usage.cost !== null && usage.cost !== "") {
        const reported = Number(usage.cost);
        if (Number.isFinite(reported) && reported >= 0) {
            costUsd = Number(reported.toFixed(6));
            costSource = "openrouter";
        }
    }
    if (costUsd === null) {
        costUsd = estimateUsd(requestedModel, promptTokens, completionTokens) || 0;
        costSource = "estimated";
    }

    const settled = await loadStats(store, day, month);
    applySpend(settled.dayStats, settled.monthStats, costUsd - reserve);
    settled.dayStats.latencySumMs += Math.max(1, Date.now() - started);
    settled.dayStats.latencyCount += 1;
    const modelName = String((data && data.model) || requestedModel);
    const safeModel = isVisitorModel(modelName) ? modelName : requestedModel;
    settled.dayStats.models[safeModel] = Math.max(0, Math.round(Number(settled.dayStats.models[safeModel]) || 0)) + 1;
    await saveStats(store, day, month, settled.dayStats, settled.monthStats);

    return jsonResponse(200, {
        ok: true,
        answer,
        model: safeModel,
        prompt_tokens: promptTokens,
        completion_tokens: completionTokens,
        total_tokens: totalTokens,
        cost_usd: costUsd,
        cost_source: costSource,
        latency_ms: Math.max(1, Date.now() - started),
    }, origin);
}
