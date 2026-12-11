/**
 * Public demo proxy logic for the free Cloudflare Workers plan.
 * The Worker entrypoint is demo_proxy.js. This module has no secrets of its own.
 *
 * Caps live in Workers KV (free tier). Durable Objects are not on the free plan.
 * KV is eventually consistent, which is acceptable at the 100 request/day cap.
 * Questions, answers, and raw IP addresses are never written to KV.
 */

export const PRICE_CAP = Object.freeze({
    maxPromptPerM: 0.50,
    maxCompletionPerM: 2.50,
    catalogTtlSeconds: 3600,
    catalogKey: "catalog:models:v1",
    maxCandidates: 25,
});

export const FRONTIER_CATALOG_CACHE = Object.freeze({
    key: "frontier:models:v1",
    ttlSeconds: 1800,
    refreshLockKey: "frontier:refresh:lock",
    refreshCooldownSeconds: 60,
    perFamilyLimit: 8,
});

export const FRONTIER_FAMILIES = Object.freeze([
    { id: "openai", prefix: "openai/gpt-", label: "OpenAI GPT" },
    { id: "anthropic", prefix: "anthropic/claude-", label: "Anthropic Claude" },
    { id: "google", prefix: "google/gemini-", label: "Google Gemini" },
    { id: "deepseek", prefix: "deepseek/deepseek-", label: "DeepSeek" },
    { id: "qwen", prefix: "qwen/qwen", label: "Qwen" },
    { id: "x-ai", prefix: "x-ai/grok", label: "xAI Grok" },
    { id: "meta-llama", prefix: "meta-llama/", label: "Meta Llama" },
]);

const FRONTIER_EXCLUDED_SLUG = /(?:preview|beta|alpha|audio|image|embed|realtime|guard|codex|whisper|tts|vision|vl-|ocr|moderation|safeguard|deep-research)/i;

export const FALLBACK_VISITOR_MODEL = Object.freeze({
    id: "openai/gpt-4o-mini",
    promptPerM: 0.15,
    completionPerM: 0.60,
    created: 0,
    supportsTemperature: true,
    supportsReasoning: false,
});

export const VISITOR_MODELS = Object.freeze([
    "openai/gpt-4o-mini",
]);

export const MODEL_RATES = Object.freeze({
    "openai/gpt-4o-mini": { promptPerM: 0.15, completionPerM: 0.60 },
});

const EXCLUDED_MODEL_TOKEN = /(?:image|audio|embed|tts|whisper|realtime|search|codex|guard|preview|vision)/i;
export const TICKERS_CACHE = Object.freeze({
    key: "tickers:v1",
    ttlSeconds: 300,
});

const MARKET_TICKER_SPECS = Object.freeze([
    ["gold", "GC=F", "currency_oz"],
    ["silver", "SI=F", "currency_oz"],
    ["copper", "HG=F", "currency_lb"],
    ["oil", "CL=F", "currency_bbl"],
    ["sp500", "%5EGSPC", "index"],
    ["nasdaq", "%5EIXIC", "index"],
    ["us10y", "%5ETNX", "yield_bps"],
    ["vix", "%5EVIX", "index"],
]);

const ALLOWED_PROVIDERS = new Set(["openai", "google"]);

export const LIMITS = Object.freeze({
    maxQuestionChars: 1000,
    maxContextChars: 3200,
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
    const id = String(model || "").trim();
    if (!id || id.startsWith("openrouter/")) return false;
    return VISITOR_MODELS.includes(id);
}

export function selectCheapModelsFromCatalog(catalogJson) {
    const items = Array.isArray(catalogJson && catalogJson.data) ? catalogJson.data : [];
    const seen = new Set();
    const candidates = [];
    for (const item of items) {
        const id = String(item && item.id || "").trim();
        if (!id || seen.has(id)) continue;
        const slash = id.indexOf("/");
        if (slash <= 0) continue;
        const provider = id.slice(0, slash).toLowerCase();
        if (!ALLOWED_PROVIDERS.has(provider)) continue;
        if (id.includes(":") || EXCLUDED_MODEL_TOKEN.test(id)) continue;

        const arch = item && item.architecture && typeof item.architecture === "object" ? item.architecture : null;
        if (arch && Array.isArray(arch.output_modalities) && !arch.output_modalities.includes("text")) continue;
        if (arch && Array.isArray(arch.input_modalities) && !arch.input_modalities.includes("text")) continue;

        const pricing = item && item.pricing && typeof item.pricing === "object" ? item.pricing : null;
        if (!pricing) continue;
        const promptPerM = Number(pricing.prompt) * 1_000_000;
        const completionPerM = Number(pricing.completion) * 1_000_000;
        if (!Number.isFinite(promptPerM) || !Number.isFinite(completionPerM)) continue;
        if (promptPerM <= 0 || promptPerM > PRICE_CAP.maxPromptPerM) continue;
        if (completionPerM <= 0 || completionPerM > PRICE_CAP.maxCompletionPerM) continue;

        const params = Array.isArray(item.supported_parameters) ? item.supported_parameters : null;
        const supportsTemperature = params ? params.includes("temperature") : true;
        const supportsReasoning = params ? params.includes("reasoning") : false;

        seen.add(id);
        candidates.push({
            id,
            promptPerM: roundUsd(promptPerM),
            completionPerM: roundUsd(completionPerM),
            created: Math.max(0, Number(item.created) || 0),
            supportsTemperature,
            supportsReasoning,
        });
    }
    candidates.sort((a, b) => {
        if (b.created !== a.created) return b.created - a.created;
        const costA = a.promptPerM + a.completionPerM;
        const costB = b.promptPerM + b.completionPerM;
        if (costA !== costB) return costA - costB;
        return a.id.localeCompare(b.id);
    });
    if (candidates.length <= 1) return candidates;
    const primary = candidates[0];
    const rest = candidates.slice(1);
    const primaryProvider = primary.id.split("/")[0];
    let fallbackIdx = rest.findIndex((m) => !m.supportsReasoning && m.id.split("/")[0] !== primaryProvider);
    if (fallbackIdx < 0 && primary.supportsReasoning) {
        fallbackIdx = rest.findIndex((m) => !m.supportsReasoning);
    }
    if (fallbackIdx < 0) {
        fallbackIdx = rest.findIndex((m) => m.id.split("/")[0] !== primaryProvider);
    }
    if (fallbackIdx > 0) {
        const [fallback] = rest.splice(fallbackIdx, 1);
        rest.unshift(fallback);
    }
    return [primary, ...rest].slice(0, PRICE_CAP.maxCandidates);
}

export function selectFrontierModelsFromCatalog(catalogJson) {
    const items = Array.isArray(catalogJson && catalogJson.data) ? catalogJson.data : [];
    const seen = new Set();
    const candidates = [];
    for (const item of items) {
        const id = String(item && item.id || "").trim();
        if (!id || id.includes(":") || seen.has(id)) continue;
        const idLow = id.toLowerCase();
        if (FRONTIER_EXCLUDED_SLUG.test(idLow)) continue;
        const fam = FRONTIER_FAMILIES.find((f) => idLow.startsWith(f.prefix));
        if (!fam) continue;

        const arch = item && item.architecture && typeof item.architecture === "object" ? item.architecture : null;
        if (arch && Array.isArray(arch.output_modalities)) {
            if (!arch.output_modalities.includes("text")) continue;
            if (arch.output_modalities.includes("image") || arch.output_modalities.includes("audio")) continue;
        }
        if (arch && Array.isArray(arch.input_modalities) && !arch.input_modalities.includes("text")) continue;

        const pricing = item && item.pricing && typeof item.pricing === "object" ? item.pricing : null;
        const rawPromptStr = pricing && pricing.prompt !== undefined && pricing.prompt !== null ? String(pricing.prompt).trim() : "";
        const rawCompStr = pricing && pricing.completion !== undefined && pricing.completion !== null ? String(pricing.completion).trim() : "";
        const rawPrompt = rawPromptStr ? Number(rawPromptStr) : NaN;
        const rawComp = rawCompStr ? Number(rawCompStr) : NaN;
        const promptPerM = Number.isFinite(rawPrompt) && rawPrompt >= 0 ? roundUsd(rawPrompt * 1_000_000) : null;
        const completionPerM = Number.isFinite(rawComp) && rawComp >= 0 ? roundUsd(rawComp * 1_000_000) : null;
        const rawCreated = Number(item && item.created);
        const created = Number.isFinite(rawCreated) && rawCreated > 0 ? Math.round(rawCreated) : 0;
        const rawCtx = Number(item && item.context_length);
        const contextLength = Number.isFinite(rawCtx) && rawCtx > 0 ? Math.round(rawCtx) : 0;

        seen.add(id);
        candidates.push({
            id,
            name: String((item && item.name) || id).trim(),
            family: fam.id,
            familyLabel: fam.label,
            created,
            contextLength,
            promptPerM,
            completionPerM,
        });
    }

    candidates.sort((a, b) => {
        if (b.created !== a.created) return b.created - a.created;
        if (b.contextLength !== a.contextLength) return b.contextLength - a.contextLength;
        return a.id.localeCompare(b.id);
    });

    const familyCounts = Object.create(null);
    const models = [];
    const latest_by_family = [];
    for (const candidate of candidates) {
        const count = familyCounts[candidate.family] || 0;
        if (count >= FRONTIER_CATALOG_CACHE.perFamilyLimit) continue;
        familyCounts[candidate.family] = count + 1;
        models.push(candidate);
        if (count === 0) {
            latest_by_family.push(candidate);
        }
    }
    return { models, latest_by_family };
}

export async function loadFrontierCatalog(store, fetchImpl, nowMs = Date.now(), forceRefresh = false) {
    let cachedParsed = null;
    if (store) {
        const cachedRaw = await store.get(FRONTIER_CATALOG_CACHE.key);
        if (cachedRaw) {
            try {
                const parsed = JSON.parse(cachedRaw);
                if (parsed && Array.isArray(parsed.models) && parsed.models.length > 0) {
                    cachedParsed = parsed;
                }
            } catch (e) {}
        }
        if (cachedParsed && !forceRefresh) {
            return {
                synced_at: cachedParsed.synced_at || null,
                latest_by_family: Array.isArray(cachedParsed.latest_by_family) ? cachedParsed.latest_by_family : [],
                models: cachedParsed.models,
                cached: true,
            };
        }
        if (forceRefresh && cachedParsed) {
            const locked = await store.get(FRONTIER_CATALOG_CACHE.refreshLockKey);
            if (locked) {
                return {
                    synced_at: cachedParsed.synced_at || null,
                    latest_by_family: Array.isArray(cachedParsed.latest_by_family) ? cachedParsed.latest_by_family : [],
                    models: cachedParsed.models,
                    cached: true,
                    throttled: true,
                };
            }
        }
    }

    let res = null;
    try {
        res = await fetchImpl("https://openrouter.ai/api/v1/models", {
            method: "GET",
            headers: { Accept: "application/json" },
        });
    } catch (e) {
        res = null;
    }

    if (res && res.ok) {
        try {
            const data = await res.json();
            const { models, latest_by_family } = selectFrontierModelsFromCatalog(data);
            if (models.length > 0) {
                const payload = {
                    synced_at: new Date(nowMs).toISOString(),
                    latest_by_family,
                    models,
                };
                if (store) {
                    await store.put(FRONTIER_CATALOG_CACHE.key, JSON.stringify(payload), {
                        expirationTtl: FRONTIER_CATALOG_CACHE.ttlSeconds,
                    });
                    if (forceRefresh) {
                        await store.put(FRONTIER_CATALOG_CACHE.refreshLockKey, "1", {
                            expirationTtl: FRONTIER_CATALOG_CACHE.refreshCooldownSeconds,
                        });
                    }
                    const cheapModels = selectCheapModelsFromCatalog(data);
                    if (cheapModels.length > 0) {
                        await store.put(PRICE_CAP.catalogKey, JSON.stringify(cheapModels), {
                            expirationTtl: PRICE_CAP.catalogTtlSeconds,
                        });
                    }
                }
                return { ...payload, cached: false };
            }
        } catch (e) {}
    }

    if (cachedParsed) {
        return {
            synced_at: cachedParsed.synced_at || null,
            latest_by_family: Array.isArray(cachedParsed.latest_by_family) ? cachedParsed.latest_by_family : [],
            models: cachedParsed.models,
            cached: true,
            fallback: true,
        };
    }

    return {
        synced_at: null,
        latest_by_family: [],
        models: [],
        cached: false,
        fallback: true,
    };
}

function isValidCatalogEntry(entry) {
    if (!entry || typeof entry !== "object") return false;
    const id = String(entry.id || "").trim();
    if (!id || id.startsWith("openrouter/")) return false;
    const slash = id.indexOf("/");
    if (slash <= 0 || !ALLOWED_PROVIDERS.has(id.slice(0, slash).toLowerCase())) return false;
    const promptPerM = Number(entry.promptPerM);
    const completionPerM = Number(entry.completionPerM);
    return Number.isFinite(promptPerM) && Number.isFinite(completionPerM)
        && promptPerM > 0 && promptPerM <= PRICE_CAP.maxPromptPerM
        && completionPerM > 0 && completionPerM <= PRICE_CAP.maxCompletionPerM;
}

export async function loadVisitorCatalog(store, fetchImpl) {
    if (store) {
        const cachedRaw = await store.get(PRICE_CAP.catalogKey);
        if (cachedRaw) {
            try {
                const parsed = JSON.parse(cachedRaw);
                if (Array.isArray(parsed) && parsed.length > 0 && parsed.every(isValidCatalogEntry)) {
                    return parsed;
                }
            } catch (e) {}
        }
    }
    let res = null;
    try {
        res = await fetchImpl("https://openrouter.ai/api/v1/models", {
            method: "GET",
            headers: { Accept: "application/json" },
        });
    } catch (e) {
        res = null;
    }
    if (res && res.ok) {
        try {
            const data = await res.json();
            const models = selectCheapModelsFromCatalog(data);
            if (models.length > 0) {
                if (store) {
                    await store.put(PRICE_CAP.catalogKey, JSON.stringify(models), {
                        expirationTtl: PRICE_CAP.catalogTtlSeconds,
                    });
                }
                return models;
            }
        } catch (e) {}
    }
    return [FALLBACK_VISITOR_MODEL];
}

export function estimateUsd(modelOrEntry, promptTokens, completionTokens) {
    const rate = modelOrEntry && typeof modelOrEntry === "object"
        ? modelOrEntry
        : MODEL_RATES[String(modelOrEntry || "").trim()];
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

async function readCachedCatalog(store) {
    if (!store) return [];
    const cachedRaw = await store.get(PRICE_CAP.catalogKey);
    if (!cachedRaw) return [];
    try {
        const parsed = JSON.parse(cachedRaw);
        if (Array.isArray(parsed) && parsed.length > 0 && parsed.every(isValidCatalogEntry)) {
            return parsed;
        }
    } catch (e) {}
    return [];
}

function statusPayload(env, dayStats, monthStats, activeDefaultModel = "") {
    const requests = Math.max(0, Math.round(Number(dayStats.requests) || 0));
    const remaining = Math.max(0, LIMITS.globalDaily - requests);
    const latencyCount = Math.max(0, Math.round(Number(dayStats.latencyCount) || 0));
    const latencySum = Math.max(0, Number(dayStats.latencySumMs) || 0);
    return {
        ok: true,
        enabled: demoEnabled(env),
        configured: configured(env),
        active_default_model: activeDefaultModel || FALLBACK_VISITOR_MODEL.id,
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

function formatYahooNumber(val, decimals = 2) {
    return Number(val).toLocaleString("en-US", {
        minimumFractionDigits: decimals,
        maximumFractionDigits: decimals,
    });
}

function parseYahooTicker(spec, payload) {
    const [, , fmtKind] = spec;
    const result = payload && payload.chart && Array.isArray(payload.chart.result)
        ? payload.chart.result[0]
        : null;
    const meta = result && result.meta && typeof result.meta === "object" ? result.meta : null;
    const rawPrice = meta ? meta.regularMarketPrice : null;
    const price = (rawPrice === null || rawPrice === undefined || String(rawPrice).trim() === "") ? NaN : Number(rawPrice);
    if (!Number.isFinite(price)) return null;
    const rawPrev = meta ? (meta.chartPreviousClose ?? meta.previousClose) : null;
    const prevRaw = (rawPrev === null || rawPrev === undefined || String(rawPrev).trim() === "") ? NaN : Number(rawPrev);
    const prevVal = Number.isFinite(prevRaw) && prevRaw > 0 ? prevRaw : price;
    const pct = prevVal ? ((price - prevVal) / prevVal) * 100 : 0;
    const signPct = `${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%`;

    if (fmtKind === "currency_oz") {
        return { val: `$${formatYahooNumber(price)}/oz`, raw: price, change: signPct, isUp: pct >= 0 };
    }
    if (fmtKind === "currency_lb") {
        return { val: `$${formatYahooNumber(price)}/lb`, raw: price, change: signPct, isUp: pct >= 0 };
    }
    if (fmtKind === "currency_bbl") {
        return { val: `$${formatYahooNumber(price)}/bbl`, raw: price, change: signPct, isUp: pct >= 0 };
    }
    if (fmtKind === "yield_bps") {
        const bps = Math.round((price - prevVal) * 100);
        return { val: `${price.toFixed(2)}%`, raw: price, change: `${bps >= 0 ? "+" : ""}${bps} bps`, isUp: bps >= 0 };
    }
    return { val: formatYahooNumber(price), raw: price, change: signPct, isUp: pct >= 0 };
}

export async function fetchPublicMarketTickers(store, fetchImpl) {
    if (store) {
        const cachedRaw = await store.get(TICKERS_CACHE.key);
        if (cachedRaw) {
            try {
                const parsed = JSON.parse(cachedRaw);
                if (parsed && typeof parsed === "object" && Object.keys(parsed).length > 0) {
                    return parsed;
                }
            } catch (e) {}
        }
    }
    const tickers = {};
    const results = await Promise.allSettled(
        MARKET_TICKER_SPECS.map(async (spec) => {
            const [, encodedSym] = spec;
            const res = await fetchImpl(
                `https://query1.finance.yahoo.com/v8/finance/chart/${encodedSym}?interval=1d&range=2d`,
                { method: "GET", headers: { "User-Agent": "Mozilla/5.0" } },
            );
            if (!res || !res.ok) return [spec[0], null];
            const json = await res.json();
            return [spec[0], parseYahooTicker(spec, json)];
        }),
    );
    for (const item of results) {
        if (item.status === "fulfilled" && item.value && item.value[1]) {
            tickers[item.value[0]] = item.value[1];
        }
    }
    if (store && Object.keys(tickers).length > 0) {
        await store.put(TICKERS_CACHE.key, JSON.stringify(tickers), {
            expirationTtl: TICKERS_CACHE.ttlSeconds,
        });
    }
    return tickers;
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
    let urlObj = null;
    let pathname = "/";
    try {
        urlObj = new URL(request.url);
        pathname = urlObj.pathname;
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

    if (method === "GET" && pathname === "/api/demo/models") {
        const forceRefresh = Boolean(urlObj && urlObj.searchParams.get("refresh") === "1");
        const catalogData = await loadFrontierCatalog(
            store,
            deps.catalogFetchImpl || deps.fetchImpl || fetch,
            now.getTime(),
            forceRefresh,
        );
        return jsonResponse(200, { ok: true, ...catalogData }, origin);
    }

    if (method === "GET" && pathname === "/api/demo/tickers") {
        const tickers = await fetchPublicMarketTickers(store, deps.tickerFetchImpl || deps.fetchImpl || fetch);
        return jsonResponse(200, { ok: true, tickers }, origin);
    }

    if (method === "GET" && pathname === "/api/demo/status") {
        if (!store) {
            return jsonResponse(200, statusPayload(env, emptyDay(), emptyMonth()), origin);
        }
        const [{ dayStats, monthStats }, cached] = await Promise.all([
            loadStats(store, day, month),
            readCachedCatalog(store),
        ]);
        const activeDefault = cached.length > 0 ? cached[0].id : FALLBACK_VISITOR_MODEL.id;
        return jsonResponse(200, statusPayload(env, dayStats, monthStats, activeDefault), origin);
    }

    if (!(method === "POST" && pathname === "/api/demo/chat")) {
        return jsonResponse(404, { ok: false, code: "NOT_FOUND", error: "Not found" }, origin);
    }

    if (!demoEnabled(env) || !configured(env) || !store) {
        return jsonResponse(503, { ok: false, code: "DEMO_DISABLED", error: "Live Intelligence is paused" }, origin);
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
    const rawContext = typeof payload.context === "string" ? payload.context.trim() : "";
    const contextBlock = rawContext ? rawContext.slice(0, LIMITS.maxContextChars) : "";

    const requestedModel = payload.model == null ? "" : String(payload.model).trim();
    if (requestedModel && requestedModel.startsWith("openrouter/")) {
        return jsonResponse(400, {
            ok: false,
            code: "OPENROUTER_MODEL_NOT_ALLOWED",
            error: "Visitors may use only price-capped cheap OpenAI or Google models",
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
        return jsonResponse(429, { ok: false, code: "VISITOR_DAILY_CAP", error: "Daily limit reached, try tomorrow" }, origin);
    }
    if (dayStats.requests >= LIMITS.globalDaily) {
        return jsonResponse(429, { ok: false, code: "GLOBAL_DAILY_CAP", error: "Daily limit reached, try tomorrow" }, origin);
    }

    const fetchImpl = deps.fetchImpl || fetch;
    const catalog = await loadVisitorCatalog(store, deps.catalogFetchImpl || fetchImpl);
    let attempts;
    if (requestedModel) {
        const matched = catalog.find((entry) => entry.id === requestedModel)
            || (requestedModel === FALLBACK_VISITOR_MODEL.id ? FALLBACK_VISITOR_MODEL : null);
        if (!matched) {
            return jsonResponse(400, {
                ok: false,
                code: "OPENROUTER_MODEL_NOT_ALLOWED",
                error: "Visitors may use only price-capped cheap OpenAI or Google models",
            }, origin);
        }
        attempts = [matched];
    } else {
        attempts = catalog.slice(0, 2);
    }

    const reserve = Math.max(
        ...attempts.map((entry) => estimateUsd(entry, LIMITS.reservePromptTokens, LIMITS.reserveCompletionTokens) || 0),
    );
    if (roundUsd(monthStats.spendUsd + reserve) > LIMITS.monthlyUsd) {
        return jsonResponse(429, { ok: false, code: "MONTHLY_BUDGET", error: "Monthly budget limit reached" }, origin);
    }

    dayStats.requests += 1;
    applySpend(dayStats, monthStats, reserve);
    await store.put(visKey, String(visitorCount + 1), { expirationTtl: 172800 });
    await saveStats(store, day, month, dayStats, monthStats);

    const apiKey = String(env.OPENROUTER_API_KEY).trim();
    const started = Date.now();
    const refund = async () => {
        const currentVisitor = Math.max(0, Math.round(Number(await store.get(visKey)) || 0));
        await store.put(visKey, String(Math.max(0, currentVisitor - 1)), { expirationTtl: 172800 });
        const fresh = await loadStats(store, day, month);
        fresh.dayStats.requests = Math.max(0, fresh.dayStats.requests - 1);
        applySpend(fresh.dayStats, fresh.monthStats, -reserve);
        await saveStats(store, day, month, fresh.dayStats, fresh.monthStats);
    };

    let chosen = null;
    let data = null;
    let answer = "";
    const systemPrompt = `Current UTC date/time: ${now.toISOString()}. Answer the public question directly and concisely using the live market snapshot and numbered web sources [1]..[N] when provided. Cite sources inline as [1], [2]. Do not invent numbers or citations.`;
    const userContent = contextBlock
        ? `Question: ${question}\n\nLive Context & Retrieved Public Sources:\n${contextBlock}`
        : question;
    for (const candidate of attempts) {
        const reqBody = {
            model: candidate.id,
            max_tokens: LIMITS.maxOutputTokens,
            messages: [
                {
                    role: "system",
                    content: systemPrompt,
                },
                { role: "user", content: userContent },
            ],
        };
        if (candidate.supportsTemperature !== false) {
            reqBody.temperature = 0.2;
        }
        if (candidate.supportsReasoning) {
            reqBody.reasoning = { effort: "low" };
        }
        let upstream = null;
        try {
            upstream = await fetchImpl("https://openrouter.ai/api/v1/chat/completions", {
                method: "POST",
                redirect: "manual",
                headers: {
                    Authorization: `Bearer ${apiKey}`,
                    "Content-Type": "application/json",
                },
                body: JSON.stringify(reqBody),
            });
        } catch (e) {
            upstream = null;
        }
        if (!upstream || !upstream.ok || (upstream.status >= 300 && upstream.status < 400)) {
            continue;
        }
        let parsed = null;
        try {
            parsed = await upstream.json();
        } catch (e) {
            parsed = null;
        }
        const text = parsed && parsed.choices && parsed.choices[0] && parsed.choices[0].message
            ? String(parsed.choices[0].message.content || "").trim()
            : "";
        if (!text) {
            continue;
        }
        chosen = candidate;
        data = parsed;
        answer = text;
        break;
    }

    if (!chosen || !answer) {
        await refund();
        return jsonResponse(503, { ok: false, code: "DEMO_UPSTREAM", error: "Live Intelligence is paused" }, origin);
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
        costUsd = estimateUsd(chosen, promptTokens, completionTokens) || 0;
        costSource = "estimated";
    }

    const settled = await loadStats(store, day, month);
    applySpend(settled.dayStats, settled.monthStats, costUsd - reserve);
    settled.dayStats.latencySumMs += Math.max(1, Date.now() - started);
    settled.dayStats.latencyCount += 1;
    const returnedModel = String((data && data.model) || chosen.id);
    const inCatalog = catalog.some((entry) => entry.id === returnedModel) || returnedModel === chosen.id;
    const safeModel = inCatalog ? returnedModel : chosen.id;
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
