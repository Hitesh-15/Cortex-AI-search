/**
 * Client-side browser spend guard & daily/monthly circuit breaker.
 * Enforces hard per-day (<=150) call caps and per-month (<=$10.00) USD caps
 * for opt-in direct browser cloud calls (OpenRouter, OpenAI, Anthropic).
 */
(function (root) {
    const STORAGE_KEY = 'cortex_browser_spend_guard_v1';
    const HARD_MAX_DAILY_CALLS = 150;
    const HARD_MAX_MONTHLY_USD = 10.0;
    const WORST_CASE_PROMPT_PER_M = 15.0;
    const WORST_CASE_COMPLETION_PER_M = 75.0;

    const KNOWN_MODEL_RATES = Object.freeze({
        'google/gemini-2.5-flash-lite': { promptPerM: 0.10, completionPerM: 0.40 },
        'openai/gpt-4o-mini': { promptPerM: 0.15, completionPerM: 0.60 },
        'openrouter/auto': { promptPerM: WORST_CASE_PROMPT_PER_M, completionPerM: WORST_CASE_COMPLETION_PER_M }
    });

    let memoryFallbackState = null;
    let cloudCallsEnabled = false;
    let serverConfigLoaded = false;
    let configuredMaxDailyCalls = HARD_MAX_DAILY_CALLS;
    let configuredMaxMonthlyUsd = HARD_MAX_MONTHLY_USD;

    function utcDayKey(nowMs) {
        return new Date(nowMs).toISOString().slice(0, 10);
    }

    function utcMonthKey(nowMs) {
        return new Date(nowMs).toISOString().slice(0, 7);
    }

    function freshState(nowMs) {
        return {
            day: utcDayKey(nowMs),
            callsToday: 0,
            month: utcMonthKey(nowMs),
            monthlyUsd: 0.0
        };
    }

    function readState(nowMs) {
        const day = utcDayKey(nowMs);
        const month = utcMonthKey(nowMs);
        let parsed = null;
        try {
            if (typeof localStorage !== 'undefined' && localStorage) {
                const raw = localStorage.getItem(STORAGE_KEY);
                if (raw) parsed = JSON.parse(raw);
            }
        } catch (e) {}
        if (!parsed && memoryFallbackState) {
            parsed = { ...memoryFallbackState };
        }
        if (!parsed || typeof parsed !== 'object') {
            return freshState(nowMs);
        }
        return {
            day,
            callsToday: parsed.day === day ? Math.max(0, Number(parsed.callsToday || 0)) : 0,
            month,
            monthlyUsd: parsed.month === month ? Math.max(0, Number(parsed.monthlyUsd || 0)) : 0.0
        };
    }

    function writeState(state) {
        memoryFallbackState = { ...state };
        try {
            if (typeof localStorage !== 'undefined' && localStorage) {
                localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
            }
        } catch (e) {}
    }

    function estimateCallUsd(provider, model, promptChars = 4000, maxOutputTokens = 1400) {
        const cleanModel = String(model || '').trim().toLowerCase();
        const rate = KNOWN_MODEL_RATES[cleanModel] || {
            promptPerM: WORST_CASE_PROMPT_PER_M,
            completionPerM: WORST_CASE_COMPLETION_PER_M
        };
        const estPromptTokens = Math.max(250, Math.ceil(Math.max(0, Number(promptChars || 0)) / 4));
        const estOutputTokens = Math.max(128, Number(maxOutputTokens || 1400));
        const raw =
            (estPromptTokens / 1_000_000) * rate.promptPerM +
            (estOutputTokens / 1_000_000) * rate.completionPerM;
        return Number(Math.max(0.001, raw).toFixed(6));
    }

    function computeCostUsd(model, promptTokens = 0, completionTokens = 0) {
        const cleanModel = String(model || '').trim().toLowerCase();
        const rate = KNOWN_MODEL_RATES[cleanModel] || {
            promptPerM: WORST_CASE_PROMPT_PER_M,
            completionPerM: WORST_CASE_COMPLETION_PER_M
        };
        const pRaw = Number(promptTokens);
        const cRaw = Number(completionTokens);
        const pTok = Number.isFinite(pRaw) ? Math.max(0, pRaw) : 0;
        const cTok = Number.isFinite(cRaw) ? Math.max(0, cRaw) : 0;
        const raw =
            (pTok / 1_000_000) * rate.promptPerM +
            (cTok / 1_000_000) * rate.completionPerM;
        return Number(Math.max(0, raw).toFixed(6));
    }

    const guard = {
        STORAGE_KEY,
        HARD_MAX_DAILY_CALLS,
        HARD_MAX_MONTHLY_USD,
        KNOWN_MODEL_RATES,
        estimateCallUsd,
        computeCostUsd,

        setServerConfig(cfg = {}) {
            if (!cfg || typeof cfg !== 'object') return;
            serverConfigLoaded = true;
            if ('cloud_calls_enabled' in cfg) {
                cloudCallsEnabled = Boolean(cfg.cloud_calls_enabled);
            } else if ('cloudCallsEnabled' in cfg) {
                cloudCallsEnabled = Boolean(cfg.cloudCallsEnabled);
            }
            const dCap = Number(cfg.openrouter_max_daily_requests || cfg.maxDailyCalls || HARD_MAX_DAILY_CALLS);
            if (Number.isFinite(dCap) && dCap > 0) {
                configuredMaxDailyCalls = Math.min(HARD_MAX_DAILY_CALLS, dCap);
            }
            const mCap = Number(cfg.openrouter_monthly_budget_usd || cfg.maxMonthlyUsd || HARD_MAX_MONTHLY_USD);
            if (Number.isFinite(mCap) && mCap > 0) {
                configuredMaxMonthlyUsd = Math.min(HARD_MAX_MONTHLY_USD, mCap);
            }
        },

        isCloudCallsEnabled() {
            return Boolean(cloudCallsEnabled);
        },

        isServerConfigLoaded() {
            return Boolean(serverConfigLoaded);
        },

        checkAndReserve(options = {}) {
            const ownerStaticAllowed = Boolean(!serverConfigLoaded && options.ownerBrowserKey === true && options.cloudCallsEnabled !== false);
            const forceDisabled =
                options.cloudCallsEnabled === false ||
                (!cloudCallsEnabled && options.cloudCallsEnabled !== true && !ownerStaticAllowed);
            if (forceDisabled) {
                return {
                    allowed: false,
                    code: 'CLOUD_CALLS_DISABLED',
                    callsToday: readState(Number(options.nowMs || Date.now())).callsToday,
                    monthlyUsd: Number(readState(Number(options.nowMs || Date.now())).monthlyUsd.toFixed(6)),
                    error: 'Cloud LLM calls are disabled by global kill switch (CLOUD_CALLS_ENABLED=false). Use free Local Ollama or enable CLOUD_CALLS_ENABLED=true.'
                };
            }
            const nowMs = Number(options.nowMs || Date.now());
            const reqDaily = Number(options.maxDailyCalls || configuredMaxDailyCalls || HARD_MAX_DAILY_CALLS);
            const reqMonthly = Number(options.maxMonthlyUsd || configuredMaxMonthlyUsd || HARD_MAX_MONTHLY_USD);
            const effectiveDaily = Math.max(1, Math.min(HARD_MAX_DAILY_CALLS, Number.isFinite(reqDaily) ? reqDaily : HARD_MAX_DAILY_CALLS));
            const effectiveMonthly = Math.max(0.0001, Math.min(HARD_MAX_MONTHLY_USD, Number.isFinite(reqMonthly) ? reqMonthly : HARD_MAX_MONTHLY_USD));

            const state = readState(nowMs);
            if (state.callsToday >= effectiveDaily) {
                return {
                    allowed: false,
                    code: 'BROWSER_DAILY_CAP_REACHED',
                    callsToday: state.callsToday,
                    monthlyUsd: Number(state.monthlyUsd.toFixed(6)),
                    error: `Browser direct cloud daily limit (${effectiveDaily} calls/day) reached. Switch to Local Ollama or server-managed mode.`
                };
            }

            const explicitUsd = options.estimatedUsd != null ? Number(options.estimatedUsd) : NaN;
            const reserveUsd = Number.isFinite(explicitUsd) && explicitUsd > 0
                ? Number(explicitUsd.toFixed(6))
                : estimateCallUsd(options.provider, options.model, options.promptChars, options.maxOutputTokens);

            if ((state.monthlyUsd + reserveUsd) > effectiveMonthly) {
                return {
                    allowed: false,
                    code: 'BROWSER_MONTHLY_BUDGET_EXCEEDED',
                    callsToday: state.callsToday,
                    monthlyUsd: Number(state.monthlyUsd.toFixed(6)),
                    reservedUsd: reserveUsd,
                    error: `Browser direct cloud monthly budget ($${effectiveMonthly.toFixed(2)}) reached ($${state.monthlyUsd.toFixed(4)} spent). Direct cloud call blocked.`
                };
            }

            state.callsToday += 1;
            state.monthlyUsd = Number((state.monthlyUsd + reserveUsd).toFixed(6));
            writeState(state);

            return {
                allowed: true,
                code: 'AUTHORIZED',
                reservedUsd: reserveUsd,
                callsToday: state.callsToday,
                monthlyUsd: state.monthlyUsd,
                maxDailyCalls: effectiveDaily,
                maxMonthlyUsd: effectiveMonthly
            };
        },

        settle(reservedUsd, actualUsd, options = {}) {
            const nowMs = Number(options.nowMs || Date.now());
            const state = readState(nowMs);
            const res = Math.max(0, Number(reservedUsd || 0));
            const act = Math.max(0, Number(actualUsd || 0));
            state.monthlyUsd = Number(Math.max(0, state.monthlyUsd - res + act).toFixed(6));
            writeState(state);
            return {
                callsToday: state.callsToday,
                monthlyUsd: state.monthlyUsd
            };
        },

        getSummary(nowMs = Date.now()) {
            return readState(nowMs);
        },

        resetForTests() {
            memoryFallbackState = null;
            cloudCallsEnabled = false;
            serverConfigLoaded = false;
            configuredMaxDailyCalls = HARD_MAX_DAILY_CALLS;
            configuredMaxMonthlyUsd = HARD_MAX_MONTHLY_USD;
            try {
                if (typeof localStorage !== 'undefined' && localStorage) {
                    localStorage.removeItem(STORAGE_KEY);
                }
            } catch (e) {}
        }
    };

    if (typeof window !== 'undefined') {
        window.CortexBrowserSpendGuard = guard;
    }
    if (typeof module !== 'undefined' && module.exports) {
        module.exports = guard;
    }
    if (root && typeof root === 'object') {
        root.CortexBrowserSpendGuard = guard;
    }
})(typeof globalThis !== 'undefined' ? globalThis : this);
