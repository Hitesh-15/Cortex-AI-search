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
    key: "frontier:models:v2",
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

export const FRONTIER_SPECIALTY_EXCLUDED_TOKENS = Object.freeze([
    "cyber",
    "codex",
    "audio",
    "realtime",
    "search",
    "image",
    "tts",
    "transcribe",
    "embed",
    "moderation",
    "guard",
    "preview",
    "beta",
    "alpha",
    "whisper",
    "vision",
    "vl-",
    "ocr",
    "safeguard",
    "deep-research",
]);

function isSpecialtyFrontierId(idLow) {
    return FRONTIER_SPECIALTY_EXCLUDED_TOKENS.some((tok) => idLow.includes(tok));
}

function isProVariantId(id) {
    const slug = String(id || "").toLowerCase().split("/").slice(1).join("/");
    return /(?:^|[-_])pro(?:$|[-_])/.test(slug);
}

export function parseFrontierVersion(id) {
    const raw = String(id || "").trim().toLowerCase();
    const slash = raw.indexOf("/");
    const slug = slash >= 0 ? raw.slice(slash + 1) : raw;
    if (!slug) return null;
    // Strip trailing 4-digit release date stamp (e.g. -1214, -0813, -0902)
    const cleaned = slug.replace(/-(?:20\d{2}|\d{4})$/, "");
    const m = /(?:^|[-_]|qwen|gpt|grok|llama|gemini|claude|v)(\d+(?:\.\d+)?)(?=$|[-_]|o(?=$|[-_]))/.exec(cleaned);
    if (!m) return null;
    const ver = Number(m[1]);
    if (!Number.isFinite(ver) || ver <= 0 || ver >= 100) return null;
    return ver;
}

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

export const ALLOWED_SOURCE_HOSTS = Object.freeze(new Set([
    "en.wikipedia.org",
    "api.openalex.org",
    "hacker-news.firebaseio.com",
    "feeds.finance.yahoo.com",
]));

export const SOURCES_LIMITS = Object.freeze({
    maxQueryChars: 240,
    maxUpstreamBytes: 262144,
    timeoutMs: 3500,
    searchCacheTtlSeconds: 900,
    trendingCacheTtlSeconds: 600,
    hnTopCacheTtlSeconds: 600,
    visitorDaily: 20,
    globalDaily: 150,
});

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

export const KV_WRITE_BUDGET = Object.freeze({
    maxDailySaltWrites: 1,
    maxChatWritesPerRequest: 2,
    maxChatDailyWrites: LIMITS.globalDaily * 2,
    maxSourceWritesPerMiss: 1,
    maxSourceDailyWrites: SOURCES_LIMITS.globalDaily,
    worstCaseDailyTotal: 1 + (LIMITS.globalDaily * 2) + SOURCES_LIMITS.globalDaily,
    freeTierLimit: 1000,
});

const PUBLIC_CACHE_MAX_ENTRIES = 200;
const DEFAULT_CACHE_BUCKET = Object.freeze({});
const ISOLATE_L1_BUCKETS = new WeakMap();

function getL1Map(bucketKey) {
    const key = (bucketKey && (typeof bucketKey === "object" || typeof bucketKey === "function"))
        ? bucketKey
        : DEFAULT_CACHE_BUCKET;
    let map = ISOLATE_L1_BUCKETS.get(key);
    if (!map) {
        map = new Map();
        ISOLATE_L1_BUCKETS.set(key, map);
    }
    return map;
}

function getDefaultEdgeCache(deps) {
    if (deps && deps.edgeCache !== undefined) return deps.edgeCache;
    try {
        if (typeof caches !== "undefined" && caches && caches.default) {
            return caches.default;
        }
    } catch (e) {}
    return null;
}

function cacheRequestUrl(key) {
    return `https://cache.cortex-demo-proxy.internal/${encodeURIComponent(String(key))}`;
}

export function createPublicCache({ edgeCache = null, l1Bucket = null, nowFn = () => Date.now() } = {}) {
    const l1 = getL1Map(edgeCache || l1Bucket || DEFAULT_CACHE_BUCKET);
    return {
        async get(key) {
            const k = String(key);
            const row = l1.get(k);
            if (row) {
                if (!row.expires || row.expires > nowFn()) {
                    return row.value;
                }
                l1.delete(k);
            }
            if (edgeCache && typeof edgeCache.match === "function") {
                try {
                    const hit = await edgeCache.match(cacheRequestUrl(k));
                    if (hit && hit.ok) {
                        const text = await hit.text();
                        const ttlSec = Number(hit.headers && hit.headers.get("X-Cache-Ttl")) || 60;
                        if (l1.size >= PUBLIC_CACHE_MAX_ENTRIES) {
                            const oldest = l1.keys().next().value;
                            if (oldest !== undefined) l1.delete(oldest);
                        }
                        l1.set(k, { value: text, expires: nowFn() + ttlSec * 1000 });
                        return text;
                    }
                } catch (e) {}
            }
            return null;
        },
        async put(key, value, opts = {}) {
            const k = String(key);
            const strVal = String(value);
            const ttlSec = Math.max(1, Number(opts && opts.expirationTtl) || 60);
            if (l1.size >= PUBLIC_CACHE_MAX_ENTRIES && !l1.has(k)) {
                const oldest = l1.keys().next().value;
                if (oldest !== undefined) l1.delete(oldest);
            }
            l1.set(k, { value: strVal, expires: nowFn() + ttlSec * 1000 });
            if (edgeCache && typeof edgeCache.put === "function") {
                try {
                    const res = new Response(strVal, {
                        status: 200,
                        headers: {
                            "Content-Type": "application/json; charset=utf-8",
                            "Cache-Control": `public, max-age=${Math.round(ttlSec)}`,
                            "X-Cache-Ttl": String(Math.round(ttlSec)),
                        },
                    });
                    await edgeCache.put(cacheRequestUrl(k), res);
                } catch (e) {}
            }
        },
    };
}

function isLegacyKvStore(obj) {
    return Boolean(obj && typeof obj.get === "function" && typeof obj.put === "function" && !("isPublicCache" in obj));
}

function resolvePublicCache(cacheOrStore, deps = {}) {
    if (cacheOrStore && cacheOrStore._isPublicCache) return cacheOrStore;
    const edgeCache = getDefaultEdgeCache(deps);
    const cache = createPublicCache({
        edgeCache,
        l1Bucket: cacheOrStore || DEFAULT_CACHE_BUCKET,
        nowFn: deps.now ? () => new Date(deps.now()).getTime() : () => Date.now(),
    });
    cache._isPublicCache = true;
    return cache;
}

const EXACT_ORIGINS = new Set([
    "https://ai.ambulkar.com",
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
    const byFamilyPrimary = Object.create(null);
    const byFamilyFallback = Object.create(null);

    for (const item of items) {
        const id = String(item && item.id || "").trim();
        // Skip empty, duplicates, variant tags (:batch, :free), and aliases (~...)
        if (!id || id.includes(":") || id.startsWith("~") || seen.has(id)) continue;
        const idLow = id.toLowerCase();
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
        const entry = {
            id,
            name: String((item && item.name) || id).trim(),
            family: fam.id,
            familyLabel: fam.label,
            created,
            contextLength,
            promptPerM,
            completionPerM,
        };
        if (!byFamilyFallback[fam.id]) byFamilyFallback[fam.id] = [];
        byFamilyFallback[fam.id].push(entry);
        if (!isSpecialtyFrontierId(idLow)) {
            if (!byFamilyPrimary[fam.id]) byFamilyPrimary[fam.id] = [];
            byFamilyPrimary[fam.id].push(entry);
        }
    }

    const byDateDesc = (a, b) => {
        if (b.created !== a.created) return b.created - a.created;
        if (b.contextLength !== a.contextLength) return b.contextLength - a.contextLength;
        return a.id.localeCompare(b.id);
    };

    const models = [];
    const latest_by_family = [];

    for (const fam of FRONTIER_FAMILIES) {
        const primary = byFamilyPrimary[fam.id] || [];
        const fallback = byFamilyFallback[fam.id] || [];
        const pool = primary.length > 0 ? primary : fallback;
        if (pool.length === 0) continue;

        const sortedByDate = [...pool].sort(byDateDesc);
        let winner = sortedByDate[0];

        if (primary.length > 0) {
            const newestVer = parseFrontierVersion(sortedByDate[0].id);
            if (newestVer !== null) {
                const versioned = primary
                    .map((entry) => ({ entry, ver: parseFrontierVersion(entry.id), isPro: isProVariantId(entry.id) }))
                    .filter((row) => row.ver !== null);
                if (versioned.length > 0) {
                    versioned.sort((a, b) => {
                        if (b.ver !== a.ver) return b.ver - a.ver;
                        if (a.isPro !== b.isPro) return Number(a.isPro) - Number(b.isPro);
                        return byDateDesc(a.entry, b.entry);
                    });
                    winner = versioned[0].entry;
                }
            }
        }

        latest_by_family.push(winner);
        const kept = [winner];
        for (const item of sortedByDate) {
            if (kept.length >= FRONTIER_CATALOG_CACHE.perFamilyLimit) break;
            if (item.id === winner.id) continue;
            kept.push(item);
        }
        models.push(...kept);
    }

    latest_by_family.sort(byDateDesc);
    models.sort(byDateDesc);
    return { models, latest_by_family };
}

export async function loadFrontierCatalog(store, fetchImpl, nowMs = Date.now(), forceRefresh = false, publicCache = null) {
    const cache = resolvePublicCache(publicCache || store, { now: () => nowMs });
    let cachedParsed = null;
    const cachedRaw = await cache.get(FRONTIER_CATALOG_CACHE.key);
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
        const locked = await cache.get(FRONTIER_CATALOG_CACHE.refreshLockKey);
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
                await cache.put(FRONTIER_CATALOG_CACHE.key, JSON.stringify(payload), {
                    expirationTtl: FRONTIER_CATALOG_CACHE.ttlSeconds,
                });
                if (forceRefresh) {
                    await cache.put(FRONTIER_CATALOG_CACHE.refreshLockKey, "1", {
                        expirationTtl: FRONTIER_CATALOG_CACHE.refreshCooldownSeconds,
                    });
                }
                const cheapModels = selectCheapModelsFromCatalog(data);
                if (cheapModels.length > 0) {
                    await cache.put(PRICE_CAP.catalogKey, JSON.stringify(cheapModels), {
                        expirationTtl: PRICE_CAP.catalogTtlSeconds,
                    });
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

export async function loadVisitorCatalog(store, fetchImpl, publicCache = null) {
    const cache = resolvePublicCache(publicCache || store);
    const cachedRaw = await cache.get(PRICE_CAP.catalogKey);
    if (cachedRaw) {
        try {
            const parsed = JSON.parse(cachedRaw);
            if (Array.isArray(parsed) && parsed.length > 0 && parsed.every(isValidCatalogEntry)) {
                return parsed;
            }
        } catch (e) {}
    }
    if (store && isLegacyKvStore(store)) {
        try {
            const legacyRaw = await store.get(PRICE_CAP.catalogKey);
            if (legacyRaw) {
                const parsed = JSON.parse(legacyRaw);
                if (Array.isArray(parsed) && parsed.length > 0 && parsed.every(isValidCatalogEntry)) {
                    await cache.put(PRICE_CAP.catalogKey, legacyRaw, {
                        expirationTtl: PRICE_CAP.catalogTtlSeconds,
                    });
                    return parsed;
                }
            }
        } catch (e) {}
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
                await cache.put(PRICE_CAP.catalogKey, JSON.stringify(models), {
                    expirationTtl: PRICE_CAP.catalogTtlSeconds,
                });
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

async function visitorHash(store, day, ip, envSalt) {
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
    return sha256Hex(`${salt}|${day}|${ip}`);
}

function emptyDayWithVisitors() {
    return { requests: 0, spendUsd: 0, latencySumMs: 0, latencyCount: 0, models: {}, visitors: {} };
}

function normalizeDayStats(raw) {
    const out = raw && typeof raw === "object" ? { ...raw } : emptyDayWithVisitors();
    out.requests = Math.max(0, Math.round(Number(out.requests) || 0));
    out.spendUsd = roundUsd(out.spendUsd);
    out.latencySumMs = Math.max(0, Number(out.latencySumMs) || 0);
    out.latencyCount = Math.max(0, Math.round(Number(out.latencyCount) || 0));
    out.models = out.models && typeof out.models === "object" && !Array.isArray(out.models) ? { ...out.models } : {};
    out.visitors = out.visitors && typeof out.visitors === "object" && !Array.isArray(out.visitors) ? { ...out.visitors } : {};
    return out;
}

function parseStrictJsonObject(raw, key) {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
        throw new Error(`Invalid spend store JSON for ${key}`);
    }
    return parsed;
}

async function readSpendBudgetStrict(store, day, month) {
    const key = `budget:${month}`;
    const raw = await store.get(key);
    if (raw !== null && raw !== undefined && raw !== "") {
        const parsed = parseStrictJsonObject(raw, key);
        const days = parsed.days && typeof parsed.days === "object" && !Array.isArray(parsed.days) ? parsed.days : {};
        const dayStats = normalizeDayStats(days[day]);
        const monthStats = { spendUsd: roundUsd(parsed.monthSpendUsd) };
        return { dayStats, monthStats, key };
    }
    // Backward-compatible read fallback for pre-seeded legacy day:/month: keys
    const legacyDayRaw = await store.get(`day:${day}`);
    const legacyMonthRaw = await store.get(`month:${month}`);
    const dayStats = legacyDayRaw
        ? normalizeDayStats(parseStrictJsonObject(legacyDayRaw, `day:${day}`))
        : emptyDayWithVisitors();
    const monthParsed = legacyMonthRaw
        ? parseStrictJsonObject(legacyMonthRaw, `month:${month}`)
        : emptyMonth();
    const monthStats = { spendUsd: roundUsd(monthParsed.spendUsd) };
    return { dayStats, monthStats, key };
}

async function saveSpendBudget(store, day, month, dayStats, monthStats) {
    const payload = {
        monthSpendUsd: roundUsd(monthStats.spendUsd),
        days: {
            [day]: {
                requests: Math.max(0, Math.round(Number(dayStats.requests) || 0)),
                spendUsd: roundUsd(dayStats.spendUsd),
                latencySumMs: Math.max(0, Number(dayStats.latencySumMs) || 0),
                latencyCount: Math.max(0, Math.round(Number(dayStats.latencyCount) || 0)),
                models: dayStats.models && typeof dayStats.models === "object" ? dayStats.models : {},
                visitors: dayStats.visitors && typeof dayStats.visitors === "object" ? dayStats.visitors : {},
            },
        },
    };
    await store.put(`budget:${month}`, JSON.stringify(payload), { expirationTtl: 3456000 });
}

async function readSourceBudgetStrict(store, day, kind) {
    const key = `srcbudget:${day}`;
    const raw = await store.get(key);
    if (raw !== null && raw !== undefined && raw !== "") {
        const parsed = parseStrictJsonObject(raw, key);
        const byKind = parsed.byKind && typeof parsed.byKind === "object" && !Array.isArray(parsed.byKind) ? { ...parsed.byKind } : {};
        const visitors = parsed.visitors && typeof parsed.visitors === "object" && !Array.isArray(parsed.visitors) ? { ...parsed.visitors } : {};
        return {
            total: Math.max(0, Math.round(Number(parsed.total) || 0)),
            byKind,
            visitors,
        };
    }
    // Backward-compatible read fallback for legacy srcday:{kind}:{day}
    const legacyRaw = await store.get(`srcday:${kind}:${day}`);
    const legacyTotal = legacyRaw ? Math.max(0, Math.round(Number(legacyRaw) || 0)) : 0;
    return {
        total: legacyTotal,
        byKind: legacyTotal > 0 ? { [kind]: legacyTotal } : {},
        visitors: {},
    };
}

async function saveSourceBudget(store, day, budget) {
    await store.put(`srcbudget:${day}`, JSON.stringify(budget), { expirationTtl: 172800 });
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
    try {
        const { dayStats, monthStats } = await readSpendBudgetStrict(store, day, month);
        return { dayStats, monthStats };
    } catch (e) {
        return { dayStats: emptyDayWithVisitors(), monthStats: emptyMonth(), unavailable: true };
    }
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

export async function fetchPublicMarketTickers(store, fetchImpl, publicCache = null) {
    const cache = resolvePublicCache(publicCache || store);
    const cachedRaw = await cache.get(TICKERS_CACHE.key);
    if (cachedRaw) {
        try {
            const parsed = JSON.parse(cachedRaw);
            if (parsed && typeof parsed === "object" && Object.keys(parsed).length > 0) {
                return parsed;
            }
        } catch (e) {}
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
    if (Object.keys(tickers).length > 0) {
        await cache.put(TICKERS_CACHE.key, JSON.stringify(tickers), {
            expirationTtl: TICKERS_CACHE.ttlSeconds,
        });
    }
    return tickers;
}

function decodeXmlEntities(text) {
    return String(text || "")
        .replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, "$1")
        .replace(/&amp;/g, "&")
        .replace(/&lt;/g, "<")
        .replace(/&gt;/g, ">")
        .replace(/&quot;/g, '"')
        .replace(/&#39;|&apos;/g, "'")
        .replace(/<[^>]+>/g, " ")
        .replace(/\s+/g, " ")
        .trim();
}

export async function fetchAllowedSourceText(rawUrl, fetchImpl, opts = {}) {
    let parsed;
    try {
        parsed = new URL(String(rawUrl || ""));
    } catch (e) {
        return { ok: false, code: "SOURCE_HOST_NOT_ALLOWED", text: "" };
    }
    const host = String(parsed.hostname || "").toLowerCase();
    if (parsed.protocol !== "https:" || !ALLOWED_SOURCE_HOSTS.has(host)) {
        return { ok: false, code: "SOURCE_HOST_NOT_ALLOWED", text: "" };
    }
    const maxBytes = Number(opts.maxBytes) > 0 ? Number(opts.maxBytes) : SOURCES_LIMITS.maxUpstreamBytes;
    const timeoutMs = Number(opts.timeoutMs) > 0 ? Number(opts.timeoutMs) : SOURCES_LIMITS.timeoutMs;
    const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : null;
    try {
        const res = await fetchImpl(parsed.toString(), {
            method: "GET",
            redirect: "manual",
            headers: {
                "User-Agent": "CortexResearchBot/7.4 (+https://ai.ambulkar.com)",
                Accept: "application/json, application/xml, text/xml",
            },
            signal: controller ? controller.signal : undefined,
        });
        if (!res || !res.ok || (res.status >= 300 && res.status < 400)) {
            return { ok: false, code: "SOURCE_UPSTREAM_ERROR", text: "" };
        }
        const contentLen = res.headers && typeof res.headers.get === "function"
            ? Number(res.headers.get("Content-Length") || 0)
            : 0;
        if (Number.isFinite(contentLen) && contentLen > maxBytes) {
            return { ok: false, code: "UPSTREAM_TOO_LARGE", text: "" };
        }
        if (res.body && typeof res.body.getReader === "function") {
            const reader = res.body.getReader();
            const chunks = [];
            let total = 0;
            while (true) {
                const step = await reader.read();
                if (step.done) break;
                const val = step.value;
                total += val ? val.byteLength : 0;
                if (total > maxBytes) {
                    try { await reader.cancel(); } catch (e) {}
                    return { ok: false, code: "UPSTREAM_TOO_LARGE", text: "" };
                }
                if (val) chunks.push(val);
            }
            const merged = new Uint8Array(total);
            let offset = 0;
            for (const c of chunks) {
                merged.set(c, offset);
                offset += c.byteLength;
            }
            return { ok: true, code: "", text: new TextDecoder().decode(merged) };
        }
        const text = await res.text();
        if (new TextEncoder().encode(text).byteLength > maxBytes) {
            return { ok: false, code: "UPSTREAM_TOO_LARGE", text: "" };
        }
        return { ok: true, code: "", text };
    } catch (e) {
        return { ok: false, code: "SOURCE_UPSTREAM_TIMEOUT", text: "" };
    } finally {
        if (timer) clearTimeout(timer);
    }
}

function parseYahooRssXml(xmlText) {
    const items = [];
    const itemRe = /<item\b[^>]*>([\s\S]*?)<\/item>/gi;
    let m;
    while ((m = itemRe.exec(String(xmlText || ""))) !== null && items.length < 15) {
        const block = m[1];
        const titleM = /<title\b[^>]*>([\s\S]*?)<\/title>/i.exec(block);
        const linkM = /<link\b[^>]*>([\s\S]*?)<\/link>/i.exec(block);
        const pubM = /<pubDate\b[^>]*>([\s\S]*?)<\/pubDate>/i.exec(block);
        const title = decodeXmlEntities(titleM ? titleM[1] : "");
        const link = decodeXmlEntities(linkM ? linkM[1] : "");
        if (!title || title.length < 10 || !/^https?:\/\//i.test(link)) continue;
        let domain = "finance.yahoo.com";
        try {
            domain = new URL(link).hostname.replace(/^www\./, "").toLowerCase();
        } catch (e) {}
        items.push({
            title,
            url: link,
            domain,
            pubDate: decodeXmlEntities(pubM ? pubM[1] : ""),
        });
    }
    return items;
}

async function fetchHnTopStories(cache, fetchImpl) {
    if (cache) {
        const cached = await cache.get("sources:hn:top:v1");
        if (cached) {
            try {
                const parsed = JSON.parse(cached);
                if (Array.isArray(parsed) && parsed.length > 0) return parsed;
            } catch (e) {}
        }
    }
    const idsRes = await fetchAllowedSourceText("https://hacker-news.firebaseio.com/v0/topstories.json", fetchImpl);
    if (!idsRes.ok) return [];
    let ids = [];
    try {
        const arr = JSON.parse(idsRes.text);
        if (Array.isArray(arr)) ids = arr.slice(0, 18).filter((n) => Number.isFinite(Number(n)));
    } catch (e) {
        ids = [];
    }
    if (ids.length === 0) return [];
    const settled = await Promise.allSettled(
        ids.map(async (id) => {
            const itemRes = await fetchAllowedSourceText(`https://hacker-news.firebaseio.com/v0/item/${encodeURIComponent(id)}.json`, fetchImpl);
            if (!itemRes.ok) return null;
            return JSON.parse(itemRes.text);
        }),
    );
    const stories = [];
    for (const row of settled) {
        if (row.status !== "fulfilled" || !row.value || !row.value.title) continue;
        const s = row.value;
        const id = Number(s.id);
        const hnUrl = `https://news.ycombinator.com/item?id=${id}`;
        const rawUrl = (typeof s.url === "string" && /^https?:\/\//i.test(s.url)) ? s.url : hnUrl;
        let domain = "news.ycombinator.com";
        try {
            domain = new URL(rawUrl).hostname.replace(/^www\./, "").toLowerCase();
        } catch (e) {}
        stories.push({
            id,
            title: String(s.title).trim(),
            url: rawUrl,
            domain,
            hnUrl,
            score: Math.max(0, Math.round(Number(s.score) || 0)),
            descendants: Math.max(0, Math.round(Number(s.descendants) || 0)),
            time: Math.max(0, Math.round(Number(s.time) || 0)),
            text: s.text ? decodeXmlEntities(s.text).slice(0, 350) : "",
            kids: Array.isArray(s.kids) ? s.kids.slice(0, 5) : [],
        });
    }
    if (cache && stories.length > 0) {
        await cache.put("sources:hn:top:v1", JSON.stringify(stories), {
            expirationTtl: SOURCES_LIMITS.hnTopCacheTtlSeconds,
        });
    }
    return stories;
}

const VALID_SOURCE_MODES = new Set(["web", "finance", "academic", "code", "writing"]);
const MODE_KEYWORDS = {
    academic: /\b(quantum|physics|paper|arxiv|study|research|biology|science|math|model|llm|neural)\b/i,
    code: /\b(rust|python|database|compiler|kernel|wasm|linux|git|code|programming|api|js|ts|sql|ai)\b/i,
    finance: /\b(market|stock|revenue|earnings|valuation|fed|rate|bond|oil|gold|bank|ipo|sec|finance|economy)\b/i,
    writing: /\b(strategy|policy|enterprise|management|governance|essay|memo|history|law|design)\b/i,
};

export async function getCachedDemoSources({ kind, q = "", mode = "web" }, storeOrCache) {
    const cache = resolvePublicCache(storeOrCache);
    const cleanMode = VALID_SOURCE_MODES.has(String(mode || "").toLowerCase()) ? String(mode).toLowerCase() : "web";
    if (kind === "trending") {
        const cachedRaw = await cache.get(`sources:trending:v1:${cleanMode}`);
        if (cachedRaw) {
            try {
                const parsed = JSON.parse(cachedRaw);
                if (parsed && Array.isArray(parsed.items)) {
                    return { ok: true, kind: "trending", mode: cleanMode, items: parsed.items, cached: true };
                }
            } catch (e) {}
        }
        return null;
    }
    const cleanQ = String(q || "").trim().slice(0, SOURCES_LIMITS.maxQueryChars);
    const cacheKey = `sources:search:v1:${cleanMode}:${await sha256Hex(cleanQ.toLowerCase())}`;
    const cachedRaw = await cache.get(cacheKey);
    if (cachedRaw) {
        try {
            const parsed = JSON.parse(cachedRaw);
            if (parsed && Array.isArray(parsed.sources)) {
                return { ok: true, kind: "search", mode: cleanMode, sources: parsed.sources, cached: true };
            }
        } catch (e) {}
    }
    return null;
}

export async function fetchDemoSources({ kind, q = "", mode = "web" }, storeOrCache, fetchImpl) {
    const cache = resolvePublicCache(storeOrCache);
    const cleanMode = VALID_SOURCE_MODES.has(String(mode || "").toLowerCase()) ? String(mode).toLowerCase() : "web";
    if (kind === "trending") {
        const cacheKey = `sources:trending:v1:${cleanMode}`;
        const cachedRaw = await cache.get(cacheKey);
        if (cachedRaw) {
            try {
                const parsed = JSON.parse(cachedRaw);
                if (parsed && Array.isArray(parsed.items)) {
                    return { ok: true, kind: "trending", mode: cleanMode, items: parsed.items, cached: true };
                }
            } catch (e) {}
        }
        let items = [];
        if (cleanMode === "finance") {
            const rssUrl = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC,%5EIXIC,%5EDJI,%5ETNX,GC=F,CL=F&region=US&lang=en-US";
            const rssRes = await fetchAllowedSourceText(rssUrl, fetchImpl);
            if (rssRes.ok) {
                items = parseYahooRssXml(rssRes.text).map((it) => ({
                    title: it.title,
                    url: it.url,
                    domain: it.domain || "finance.yahoo.com",
                    source: "yahoo_rss",
                    score: 0,
                    descendants: 0,
                }));
            }
        }
        if (items.length === 0) {
            const stories = await fetchHnTopStories(cache, fetchImpl);
            const kw = MODE_KEYWORDS[cleanMode];
            const filtered = kw ? stories.filter((s) => kw.test(s.title)) : stories;
            const picked = filtered.length >= 3 ? filtered : stories;
            items = picked.slice(0, 8).map((s) => ({
                title: s.title,
                url: s.url,
                domain: s.domain,
                hnUrl: s.hnUrl,
                source: "hn_firebase",
                score: s.score,
                descendants: s.descendants,
            }));
        }
        if (items.length > 0) {
            await cache.put(cacheKey, JSON.stringify({ items }), {
                expirationTtl: SOURCES_LIMITS.trendingCacheTtlSeconds,
            });
        }
        return { ok: true, kind: "trending", mode: cleanMode, items, cached: false };
    }

    const cleanQ = String(q || "").trim().slice(0, SOURCES_LIMITS.maxQueryChars);
    const cacheKey = `sources:search:v1:${cleanMode}:${await sha256Hex(cleanQ.toLowerCase())}`;
    const cachedRaw = await cache.get(cacheKey);
    if (cachedRaw) {
        try {
            const parsed = JSON.parse(cachedRaw);
            if (parsed && Array.isArray(parsed.sources)) {
                return { ok: true, kind: "search", mode: cleanMode, sources: parsed.sources, cached: true };
            }
        } catch (e) {}
    }

    const qTerms = cleanQ.toLowerCase().split(/\s+/).filter((t) => t.length >= 2);
    const wantsAcademic = cleanMode === "academic" || /\b(doi|arxiv|paper|papers|journal|journals|study|research)\b/i.test(cleanQ);
    const wantsFinance = cleanMode === "finance" || /\b(stock|market|yield|oil|gold|silver|copper|s&p|nasdaq|vix|fed|inflation|cpi|earnings)\b/i.test(cleanQ);

    const wikiUrl = `https://en.wikipedia.org/w/api.php?action=query&generator=search&gsrsearch=${encodeURIComponent(cleanQ)}&gsrlimit=5&prop=extracts&exintro=1&explaintext=1&exsentences=4&utf8=&format=json`;
    const oaUrl = `https://api.openalex.org/works?search=${encodeURIComponent(cleanQ)}&per-page=4&select=id,title,primary_location`;
    const yahooRssUrl = "https://feeds.finance.yahoo.com/rss/2.0/headline?s=%5EGSPC,%5EIXIC,%5EDJI,%5ETNX,GC=F,CL=F&region=US&lang=en-US";

    const [wikiRes, hnStories, oaRes, yahooRes] = await Promise.all([
        fetchAllowedSourceText(wikiUrl, fetchImpl),
        fetchHnTopStories(cache, fetchImpl),
        wantsAcademic ? fetchAllowedSourceText(oaUrl, fetchImpl) : Promise.resolve({ ok: false, text: "" }),
        wantsFinance ? fetchAllowedSourceText(yahooRssUrl, fetchImpl) : Promise.resolve({ ok: false, text: "" }),
    ]);

    const combined = [];
    const seen = new Set();
    const pushSource = (row) => {
        if (!row || !row.title || !row.url || combined.length >= 12) return;
        const key = String(row.url).toLowerCase().split("?")[0];
        if (seen.has(key)) return;
        seen.add(key);
        combined.push(row);
    };

    if (wikiRes.ok) {
        try {
            const wJson = JSON.parse(wikiRes.text);
            const pages = wJson && wJson.query && wJson.query.pages ? Object.values(wJson.query.pages) : [];
            pages.sort((a, b) => (a.index || 0) - (b.index || 0));
            for (const p of pages) {
                if (!p || !p.title) continue;
                const snippet = String(p.extract || "").replace(/\s+/g, " ").trim();
                if (snippet.length < 25) continue;
                pushSource({
                    title: String(p.title).trim(),
                    domain: "wikipedia.org",
                    url: `https://en.wikipedia.org/wiki/${encodeURIComponent(String(p.title).replace(/\s+/g, "_"))}`,
                    snippet,
                    provider: "wikipedia",
                });
            }
        } catch (e) {}
    }

    const hnMatches = hnStories.filter((s) => {
        const hay = `${s.title} ${s.domain}`.toLowerCase();
        return qTerms.some((t) => hay.includes(t));
    });
    for (const s of hnMatches.slice(0, 4)) {
        pushSource({
            title: s.title,
            domain: s.domain,
            url: s.url,
            snippet: s.text || `Reported by ${s.domain}: "${s.title}".`,
            hnPoints: s.score,
            hnComments: s.descendants,
            hnDiscussionUrl: s.hnUrl,
            provider: "hn_firebase",
        });
    }
    const topHn = hnMatches[0];
    if (topHn && Array.isArray(topHn.kids) && topHn.kids.length > 0 && topHn.descendants >= 3) {
        const kidSettled = await Promise.allSettled(
            topHn.kids.slice(0, 3).map(async (kidId) => {
                const kr = await fetchAllowedSourceText(`https://hacker-news.firebaseio.com/v0/item/${encodeURIComponent(kidId)}.json`, fetchImpl);
                if (!kr.ok) return null;
                return JSON.parse(kr.text);
            }),
        );
        const excerpts = [];
        for (const k of kidSettled) {
            if (k.status === "fulfilled" && k.value && k.value.text) {
                const txt = decodeXmlEntities(k.value.text);
                if (txt.length >= 60) excerpts.push(txt.slice(0, 260));
            }
        }
        if (excerpts.length > 0) {
            pushSource({
                title: `Hacker News Discussion: ${topHn.title}`,
                domain: "news.ycombinator.com",
                url: topHn.hnUrl,
                snippet: excerpts.join(" "),
                hnPoints: topHn.score,
                hnComments: topHn.descendants,
                isDiscussionExcerpt: true,
                provider: "hn_firebase",
            });
        }
    }

    if (oaRes.ok) {
        try {
            const oaJson = JSON.parse(oaRes.text);
            const works = Array.isArray(oaJson && oaJson.results) ? oaJson.results : [];
            for (const w of works) {
                if (!w || !w.title) continue;
                const landing = w.primary_location && w.primary_location.landing_page_url;
                const url = (typeof landing === "string" && /^https?:\/\//i.test(landing))
                    ? landing
                    : (typeof w.id === "string" && /^https?:\/\//i.test(w.id) ? w.id : "https://openalex.org");
                let dom = "openalex.org";
                try { dom = new URL(url).hostname.replace(/^www\./, "").toLowerCase(); } catch (e) {}
                pushSource({
                    title: String(w.title).trim(),
                    domain: dom,
                    url,
                    snippet: `Scholarly publication indexed by OpenAlex: ${String(w.title).trim()}.`,
                    provider: "openalex",
                });
            }
        } catch (e) {}
    }

    if (yahooRes.ok) {
        const rssItems = parseYahooRssXml(yahooRes.text);
        const matchingRss = rssItems.filter((it) => {
            const hay = it.title.toLowerCase();
            return qTerms.some((t) => hay.includes(t));
        });
        for (const it of (matchingRss.length > 0 ? matchingRss : rssItems).slice(0, 3)) {
            pushSource({
                title: it.title,
                domain: it.domain || "finance.yahoo.com",
                url: it.url,
                snippet: `Market headline (${it.pubDate || "live feed"}): ${it.title}.`,
                provider: "yahoo_rss",
            });
        }
    }

    if (combined.length > 0) {
        await cache.put(cacheKey, JSON.stringify({ sources: combined }), {
            expirationTtl: SOURCES_LIMITS.searchCacheTtlSeconds,
        });
    }
    return { ok: true, kind: "search", mode: cleanMode, sources: combined, cached: false };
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
    const publicCache = deps.publicCache || resolvePublicCache(store || env.DEMO_KV || DEFAULT_CACHE_BUCKET, deps);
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
            publicCache,
        );
        return jsonResponse(200, { ok: true, ...catalogData }, origin);
    }

    if (method === "GET" && pathname === "/api/demo/tickers") {
        const tickers = await fetchPublicMarketTickers(
            store,
            deps.tickerFetchImpl || deps.fetchImpl || fetch,
            publicCache,
        );
        return jsonResponse(200, { ok: true, tickers }, origin);
    }

    if (method === "GET" && pathname === "/api/demo/sources") {
        const kind = String((urlObj && urlObj.searchParams.get("kind")) || "search").trim().toLowerCase();
        const mode = String((urlObj && urlObj.searchParams.get("mode")) || "web").trim().toLowerCase();
        const q = String((urlObj && urlObj.searchParams.get("q")) || "").trim();
        if (kind !== "search" && kind !== "trending") {
            return jsonResponse(400, { ok: false, code: "BAD_REQUEST", error: "Unsupported sources kind" }, origin);
        }
        if (kind === "search") {
            if (!q) {
                return jsonResponse(400, { ok: false, code: "QUESTION_REQUIRED", error: "Query is required" }, origin);
            }
            if (q.length > SOURCES_LIMITS.maxQueryChars) {
                return jsonResponse(400, { ok: false, code: "QUESTION_TOO_LONG", error: "Query is too long" }, origin);
            }
        }
        const ip = String(request.headers.get("CF-Connecting-IP") || "").trim();
        if (!ip) {
            return jsonResponse(400, { ok: false, code: "VISITOR_IP_REQUIRED", error: "Visitor address is required" }, origin);
        }
        const cachedSources = await getCachedDemoSources({ kind, q, mode }, publicCache);
        if (cachedSources) {
            return jsonResponse(200, cachedSources, origin);
        }
        if (store) {
            let srcBudget;
            let visSlotKey;
            try {
                const hash = await visitorHash(store, day, `${kind}:${ip}`, env.DEMO_VISITOR_SALT);
                visSlotKey = `${kind}:${hash.slice(0, 16)}`;
                srcBudget = await readSourceBudgetStrict(store, day, kind);
            } catch (e) {
                return jsonResponse(503, { ok: false, code: "SPEND_STORE_UNAVAILABLE", error: "Live Intelligence is paused" }, origin);
            }
            const visCount = Math.max(0, Math.round(Number(srcBudget.visitors[visSlotKey]) || 0));
            if (visCount >= SOURCES_LIMITS.visitorDaily) {
                return jsonResponse(429, { ok: false, code: "VISITOR_DAILY_CAP", error: "Daily limit reached, try tomorrow" }, origin);
            }
            if (srcBudget.total >= SOURCES_LIMITS.globalDaily) {
                return jsonResponse(429, { ok: false, code: "GLOBAL_DAILY_CAP", error: "Daily limit reached, try tomorrow" }, origin);
            }
            srcBudget.total += 1;
            srcBudget.byKind[kind] = Math.max(0, Math.round(Number(srcBudget.byKind[kind]) || 0)) + 1;
            srcBudget.visitors[visSlotKey] = visCount + 1;
            try {
                await saveSourceBudget(store, day, srcBudget);
            } catch (e) {
                return jsonResponse(503, { ok: false, code: "SPEND_STORE_UNAVAILABLE", error: "Live Intelligence is paused" }, origin);
            }
        }
        const sourceResult = await fetchDemoSources(
            { kind, q, mode },
            publicCache,
            deps.sourcesFetchImpl || deps.fetchImpl || fetch,
        );
        return jsonResponse(200, sourceResult, origin);
    }

    if (method === "GET" && pathname === "/api/demo/status") {
        const fetchImpl = deps.catalogFetchImpl || deps.fetchImpl || fetch;
        if (!store) {
            const catalog = await loadVisitorCatalog(null, fetchImpl, publicCache);
            const activeDefault = catalog.length > 0 ? catalog[0].id : FALLBACK_VISITOR_MODEL.id;
            return jsonResponse(200, statusPayload(env, emptyDay(), emptyMonth(), activeDefault), origin);
        }
        const [{ dayStats, monthStats }, catalog] = await Promise.all([
            loadStats(store, day, month),
            loadVisitorCatalog(store, fetchImpl, publicCache),
        ]);
        const activeDefault = catalog.length > 0 ? catalog[0].id : FALLBACK_VISITOR_MODEL.id;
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

    // Fail closed if spend counters cannot be read from KV before any paid call
    let visSlot;
    let dayStats;
    let monthStats;
    let visitorCount;
    try {
        const hash = await visitorHash(store, day, ip, env.DEMO_VISITOR_SALT);
        visSlot = hash.slice(0, 16);
        const budget = await readSpendBudgetStrict(store, day, month);
        dayStats = budget.dayStats;
        monthStats = budget.monthStats;
        visitorCount = Math.max(0, Math.round(Number(dayStats.visitors[visSlot]) || 0));
    } catch (e) {
        return jsonResponse(503, { ok: false, code: "SPEND_STORE_UNAVAILABLE", error: "Live Intelligence is paused" }, origin);
    }
    if (visitorCount >= LIMITS.visitorDaily) {
        return jsonResponse(429, { ok: false, code: "VISITOR_DAILY_CAP", error: "Daily limit reached, try tomorrow" }, origin);
    }
    if (dayStats.requests >= LIMITS.globalDaily) {
        return jsonResponse(429, { ok: false, code: "GLOBAL_DAILY_CAP", error: "Daily limit reached, try tomorrow" }, origin);
    }

    const fetchImpl = deps.fetchImpl || fetch;
    const catalog = await loadVisitorCatalog(store, deps.catalogFetchImpl || fetchImpl, publicCache);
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

    // Reserve spend + increment daily & visitor counters in 1 single KV write (fail closed if write fails)
    dayStats.requests += 1;
    dayStats.visitors[visSlot] = visitorCount + 1;
    applySpend(dayStats, monthStats, reserve);
    try {
        await saveSpendBudget(store, day, month, dayStats, monthStats);
    } catch (e) {
        return jsonResponse(503, { ok: false, code: "SPEND_STORE_UNAVAILABLE", error: "Live Intelligence is paused" }, origin);
    }

    const apiKey = String(env.OPENROUTER_API_KEY).trim();
    const started = Date.now();
    const refund = async () => {
        try {
            const fresh = await readSpendBudgetStrict(store, day, month);
            const currentVisitor = Math.max(0, Math.round(Number(fresh.dayStats.visitors[visSlot]) || 0));
            fresh.dayStats.visitors[visSlot] = Math.max(0, currentVisitor - 1);
            fresh.dayStats.requests = Math.max(0, fresh.dayStats.requests - 1);
            applySpend(fresh.dayStats, fresh.monthStats, -reserve);
            await saveSpendBudget(store, day, month, fresh.dayStats, fresh.monthStats);
        } catch (e) {
            // Conservative pre-call reserve remains intact if refund write fails
        }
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

    const returnedModel = String((data && data.model) || chosen.id);
    const inCatalog = catalog.some((entry) => entry.id === returnedModel) || returnedModel === chosen.id;
    const safeModel = inCatalog ? returnedModel : chosen.id;
    try {
        const settled = await readSpendBudgetStrict(store, day, month);
        applySpend(settled.dayStats, settled.monthStats, costUsd - reserve);
        settled.dayStats.latencySumMs += Math.max(1, Date.now() - started);
        settled.dayStats.latencyCount += 1;
        settled.dayStats.models[safeModel] = Math.max(0, Math.round(Number(settled.dayStats.models[safeModel]) || 0)) + 1;
        await saveSpendBudget(store, day, month, settled.dayStats, settled.monthStats);
    } catch (e) {
        // Conservative pre-call reserve remains recorded if settle write fails
    }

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
