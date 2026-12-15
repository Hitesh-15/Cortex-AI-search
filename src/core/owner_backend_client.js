/**
 * Owner laptop backend. The URL is configured in one place: OWNER_BACKEND_BASE_URL.
 * Leave it empty until Tailscale HTTPS is up.
 * Example: "https://machine.example.ts.net"
 * Tests may set window.CORTEX_OWNER_BACKEND_BASE_URL.
 * This client never sends an API key.
 */
const OWNER_BACKEND_BASE_URL = "";

(function (root) {
    const STORAGE_KEY = "cortex_owner_backend_url";
    const TOKEN_STORAGE_KEY = "cortex_owner_backend_token";
    const PROBE_MS = 1200;
    const CHAT_MS = 20000;
    const CACHE_MS = 15000;
    const TAILNET_HOST_RE = /^[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net$/i;
    const MIN_OWNER_TOKEN_LENGTH = 32;
    const DEMO_PROXY_ORIGIN = "https://cortex-demo-proxy.ambulkar.workers.dev";
    let probeCache = { at: 0, ok: false };
    let syncing = false;

    function applyTightenedOwnerConnectCsp() {
        try {
            if (!root || !root.document || !root.document.head || typeof root.document.createElement !== "function") {
                return false;
            }
            const locHost = String((root.location && root.location.hostname) || "").toLowerCase();
            if (locHost === "localhost" || locHost === "127.0.0.1") {
                return false;
            }
            const cleanBase = baseUrl();
            if (!cleanBase || !/^https:\/\/[a-z0-9-]+(?:\.[a-z0-9-]+)+\.ts\.net$/i.test(cleanBase)) {
                return false;
            }
            let meta = typeof root.document.querySelector === "function"
                ? root.document.querySelector('meta[data-cortex-owner-csp="1"]')
                : null;
            if (!meta) {
                meta = root.document.createElement("meta");
                if (typeof meta.setAttribute === "function") {
                    meta.setAttribute("http-equiv", "Content-Security-Policy");
                    meta.setAttribute("data-cortex-owner-csp", "1");
                }
                if (typeof root.document.head.appendChild === "function") {
                    root.document.head.appendChild(meta);
                }
            }
            if (meta && typeof meta.setAttribute === "function") {
                meta.setAttribute("content", `connect-src 'self' ${DEMO_PROXY_ORIGIN} ${cleanBase}`);
            }
            return true;
        } catch (e) {
            return false;
        }
    }

    function normalizeOwnerBackendUrl(raw) {
        const text = String(raw || "").trim();
        if (!text) return "";
        let parsed;
        try {
            parsed = new URL(text);
        } catch (e) {
            return "";
        }
        if (parsed.username || parsed.password) return "";
        if (parsed.search || parsed.hash) return "";
        if (parsed.pathname && parsed.pathname !== "/") return "";
        const host = String(parsed.hostname || "").toLowerCase();
        if (parsed.protocol === "https:" && TAILNET_HOST_RE.test(host)) {
            return parsed.origin;
        }
        if (parsed.protocol === "http:" && (host === "localhost" || host === "127.0.0.1")) {
            return parsed.origin;
        }
        return "";
    }

    function baseUrl() {
        const hasOverride = root && Object.prototype.hasOwnProperty.call(root, "CORTEX_OWNER_BACKEND_BASE_URL");
        if (hasOverride) {
            return String(root.CORTEX_OWNER_BACKEND_BASE_URL || "").trim().replace(/\/+$/, "");
        }
        const baked = String(OWNER_BACKEND_BASE_URL || "").trim().replace(/\/+$/, "");
        if (baked) return baked;
        try {
            if (typeof localStorage !== "undefined" && localStorage) {
                return normalizeOwnerBackendUrl(localStorage.getItem(STORAGE_KEY) || "");
            }
        } catch (e) {}
        return "";
    }

    function saveBaseUrl(raw) {
        const clean = normalizeOwnerBackendUrl(raw);
        if (!clean) {
            return {
                ok: false,
                url: "",
                error: "Enter a valid Tailscale URL (https://<device>.machine.example.ts.net) or http://127.0.0.1:8080",
            };
        }
        try {
            if (typeof localStorage !== "undefined" && localStorage) {
                localStorage.setItem(STORAGE_KEY, clean);
            }
        } catch (e) {}
        probeCache = { at: 0, ok: false };
        applyTightenedOwnerConnectCsp();
        return { ok: true, url: clean, error: "" };
    }

    function ownerToken() {
        const hasOverride = root && Object.prototype.hasOwnProperty.call(root, "CORTEX_OWNER_BACKEND_TOKEN");
        if (hasOverride) {
            const ov = String(root.CORTEX_OWNER_BACKEND_TOKEN || "").trim();
            return ov.length >= MIN_OWNER_TOKEN_LENGTH ? ov : "";
        }
        try {
            if (typeof localStorage !== "undefined" && localStorage) {
                const stored = String(localStorage.getItem(TOKEN_STORAGE_KEY) || "").trim();
                return stored.length >= MIN_OWNER_TOKEN_LENGTH ? stored : "";
            }
        } catch (e) {}
        return "";
    }

    function saveOwnerToken(raw) {
        const clean = String(raw || "").replace(/[\r\n]/g, "").trim();
        if (!clean || /\s/.test(clean) || clean.length < MIN_OWNER_TOKEN_LENGTH) {
            return {
                ok: false,
                error: `Owner device token must be at least ${MIN_OWNER_TOKEN_LENGTH} characters (no spaces).`,
            };
        }
        try {
            if (typeof localStorage !== "undefined" && localStorage) {
                localStorage.setItem(TOKEN_STORAGE_KEY, clean);
            }
        } catch (e) {}
        probeCache = { at: 0, ok: false };
        return { ok: true, error: "" };
    }

    function clearOwnerToken() {
        try {
            if (typeof localStorage !== "undefined" && localStorage) {
                localStorage.removeItem(TOKEN_STORAGE_KEY);
            }
        } catch (e) {}
        probeCache = { at: 0, ok: false };
        return { ok: true };
    }

    function clearBaseUrl() {
        try {
            if (typeof localStorage !== "undefined" && localStorage) {
                localStorage.removeItem(STORAGE_KEY);
                localStorage.removeItem(TOKEN_STORAGE_KEY);
            }
        } catch (e) {}
        probeCache = { at: 0, ok: false };
        setSyncLabel("");
        return { ok: true };
    }

    function setSyncLabel(text) {
        const el = typeof document !== "undefined" ? document.getElementById("threadSyncStatus") : null;
        if (!el) return;
        el.textContent = text || "";
    }

    function toServerThread(thread) {
        return {
            id: thread.id,
            title: thread.title || "Research Thread",
            focus_mode: thread.focusMode || thread.focus_mode || "web",
            updatedAt: root.CortexThreadMerge ? root.CortexThreadMerge.updatedMs(thread) : Number(thread.updatedAt || 0),
            messages: Array.isArray(thread.steps) ? thread.steps : (Array.isArray(thread.messages) ? thread.messages : []),
        };
    }

    function failClosedEscape(val) {
        return String(val == null ? "" : val)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function sanitizeSyncedStep(step) {
        if (!step || typeof step !== "object") return step;
        const copy = Object.assign({}, step);
        const san = root && root.CortexSanitizer;
        if (typeof copy.answer === "string") {
            let safeAnswer = null;
            try {
                if (san && typeof san.sanitizeHTML === "function") {
                    safeAnswer = san.sanitizeHTML(copy.answer);
                }
            } catch (e) {
                safeAnswer = null;
            }
            copy.answer = safeAnswer !== null ? safeAnswer : failClosedEscape(copy.answer);
        }
        if (Array.isArray(copy.sources)) {
            copy.sources = copy.sources.map((src) => {
                if (!src || typeof src !== "object") return src;
                const sCopy = Object.assign({}, src);
                const rawUrl = String(sCopy.url || "").trim();
                let isSafe = false;
                try {
                    isSafe = (san && typeof san.isSafeUrl === "function")
                        ? san.isSafeUrl(rawUrl)
                        : /^https?:\/\//i.test(rawUrl);
                } catch (e) {
                    isSafe = false;
                }
                if (!isSafe) {
                    sCopy.url = "#";
                }
                return sCopy;
            });
        }
        return copy;
    }

    function fromServerThread(thread) {
        const ms = root.CortexThreadMerge
            ? root.CortexThreadMerge.updatedMs(thread)
            : (Date.parse(thread.updated_at || "") || Number(thread.updatedAt || 0));
        const rawSteps = Array.isArray(thread.messages) ? thread.messages : (Array.isArray(thread.steps) ? thread.steps : []);
        return {
            id: thread.id,
            title: thread.title || "Research Thread",
            focusMode: thread.focus_mode || thread.focusMode || "web",
            updatedAt: ms,
            steps: rawSteps.map(sanitizeSyncedStep),
        };
    }

    async function probe(force) {
        const base = baseUrl();
        if (!base) {
            probeCache = { at: Date.now(), ok: false };
            return { ok: false, reason: "unconfigured" };
        }
        const token = ownerToken();
        if (!token) {
            probeCache = { at: Date.now(), ok: false };
            return { ok: false, reason: "token_missing" };
        }
        const now = Date.now();
        if (!force && (now - probeCache.at) < CACHE_MS) {
            return { ok: probeCache.ok, cached: true };
        }
        const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
        const timer = setTimeout(() => { if (controller) controller.abort(); }, PROBE_MS);
        try {
            const res = await fetch(base + "/api/owner/ping", {
                method: "GET",
                headers: { "X-Cortex-Owner-Token": token },
                cache: "no-store",
                signal: controller ? controller.signal : undefined,
            });
            const ok = Boolean(res && res.ok);
            probeCache = { at: now, ok };
            if (!ok && res && (res.status === 401 || res.status === 403 || res.status === 503)) {
                return { ok: false, reason: "unauthorized", status: res.status };
            }
            return { ok };
        } catch (e) {
            probeCache = { at: now, ok: false };
            return { ok: false, reason: "unreachable" };
        } finally {
            clearTimeout(timer);
        }
    }

    async function ask(question, model, context) {
        const reached = await probe(false);
        if (!reached.ok) return { ok: false, unreachable: reached.reason !== "unauthorized" && reached.reason !== "token_missing", code: reached.reason };
        const base = baseUrl();
        const token = ownerToken();
        if (!token) return { ok: false, unreachable: false, code: "token_missing" };
        const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
        const timer = setTimeout(() => { if (controller) controller.abort(); }, CHAT_MS);
        const q = String(question || "").trim().slice(0, 4000);
        const ctxStr = typeof context === "string" ? context.trim().slice(0, 4000) : "";
        const promptBody = ctxStr ? `Question: ${q}\n\nLive Context & Retrieved Public Sources:\n${ctxStr}` : q;
        try {
            const res = await fetch(base + "/api/owner/public-chat", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Cortex-Owner-Token": token,
                },
                body: JSON.stringify({
                    prompt: promptBody,
                    system_prompt: `Current UTC date/time: ${new Date().toISOString()}. Answer the public question directly and concisely using the live market snapshot and numbered web sources [1]..[N] when provided. Cite sources inline as [1], [2]. When Prior Thread Conversation is included, treat the question as a follow-up in the same thread and build directly on the earlier outcome.`,
                    data_scope: "public",
                    model: model || "",
                }),
                signal: controller ? controller.signal : undefined,
            });
            let data = {};
            try { data = await res.json(); } catch (e) { data = {}; }
            if (data && data.code === "CLOUD_CALLS_DISABLED") {
                return { ok: false, unreachable: false, code: "CLOUD_CALLS_DISABLED" };
            }
            if (!res.ok || !data || !String(data.text || "").trim()) {
                return { ok: false, unreachable: true, code: (data && data.code) || "LAPTOP_UNAVAILABLE" };
            }
            return {
                ok: true,
                answer: String(data.text).trim(),
                model: String(data.model_used || "laptop"),
                cost_usd: Number(data.estimated_cost_usd || 0),
                cost_source: data.cost_source || "estimated",
                prompt_tokens: Number(data.prompt_tokens || 0),
                completion_tokens: Number(data.completion_tokens || 0),
                total_tokens: Number(data.total_tokens || 0),
                latency_ms: Number(data.latency_ms || 0),
            };
        } catch (e) {
            probeCache = { at: Date.now(), ok: false };
            return { ok: false, unreachable: true };
        } finally {
            clearTimeout(timer);
        }
    }

    async function syncThreads(localThreads) {
        if (syncing) return { ok: false, busy: true, threads: localThreads };
        if (!baseUrl()) {
            setSyncLabel("");
            return { ok: false, paused: false, threads: localThreads };
        }
        const reached = await probe(false);
        if (!reached.ok) {
            setSyncLabel("sync paused");
            return { ok: false, paused: true, threads: localThreads };
        }
        syncing = true;
        try {
            const base = baseUrl();
            const token = ownerToken();
            if (!token) {
                setSyncLabel("token missing");
                return { ok: false, paused: true, threads: localThreads };
            }
            const listed = await fetch(base + "/api/owner/threads", {
                method: "GET",
                headers: { "X-Cortex-Owner-Token": token },
                cache: "no-store",
            });
            const payload = listed.ok ? await listed.json() : { threads: [] };
            const remote = (payload.threads || []).map(fromServerThread);
            const merge = root.CortexThreadMerge;
            const merged = merge ? merge.mergeThreadLists(localThreads, remote) : (localThreads || []);
            const remoteById = new Map(remote.map((thread) => [String(thread.id), thread]));
            for (const thread of merged) {
                const other = remoteById.get(String(thread.id));
                const localMs = merge ? merge.updatedMs(thread) : 0;
                const remoteMs = other && merge ? merge.updatedMs(other) : 0;
                if (!other || localMs > remoteMs) {
                    await fetch(base + "/api/owner/threads", {
                        method: "POST",
                        headers: {
                            "Content-Type": "application/json",
                            "X-Cortex-Owner-Token": token,
                        },
                        body: JSON.stringify(toServerThread(thread)),
                    });
                }
            }
            setSyncLabel("synced");
            return { ok: true, paused: false, threads: merged };
        } catch (e) {
            probeCache = { at: Date.now(), ok: false };
            setSyncLabel("sync paused");
            return { ok: false, paused: true, threads: localThreads };
        } finally {
            syncing = false;
        }
    }

    function scheduleSync() {
        const threads = (root.appState && Array.isArray(root.appState.threads)) ? root.appState.threads : [];
        const prevActiveId = (root.appState && root.appState.activeThreadId) || null;
        const prevThread = prevActiveId ? threads.find((t) => t && t.id === prevActiveId) : null;
        const prevStepsCount = (prevThread && Array.isArray(prevThread.steps)) ? prevThread.steps.length : 0;
        syncThreads(threads).then((result) => {
            if (!result || !result.ok || !root.appState) return;
            root.appState.threads = result.threads;
            try {
                localStorage.setItem("ambu_threads", JSON.stringify(result.threads));
            } catch (e) {}
            if (typeof root.renderThreadHistory === "function") root.renderThreadHistory();
            if (prevActiveId && !root.appState.isSearching) {
                const updated = (result.threads || []).find((t) => t && t.id === prevActiveId);
                const nextStepsCount = (updated && Array.isArray(updated.steps)) ? updated.steps.length : 0;
                if (nextStepsCount !== prevStepsCount && nextStepsCount > 0) {
                    if (typeof root.renderViewport === "function") root.renderViewport();
                    if (typeof root.updateActiveThreadContextBar === "function") root.updateActiveThreadContextBar();
                }
            }
        }).catch(() => setSyncLabel("sync paused"));
    }

    applyTightenedOwnerConnectCsp();

    root.CortexOwnerBackend = {
        STORAGE_KEY,
        TOKEN_STORAGE_KEY,
        MIN_OWNER_TOKEN_LENGTH,
        normalizeOwnerBackendUrl,
        applyTightenedOwnerConnectCsp,
        baseUrl,
        saveBaseUrl,
        clearBaseUrl,
        ownerToken,
        saveOwnerToken,
        clearOwnerToken,
        probe,
        ask,
        syncThreads,
        scheduleSync,
        toServerThread,
        fromServerThread,
        PROBE_MS,
    };
})(typeof window !== "undefined" ? window : globalThis);
