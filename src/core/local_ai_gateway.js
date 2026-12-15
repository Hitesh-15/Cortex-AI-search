/**
 * Cortex Private Local AI Runtime Gateway
 * Zero-cost ($0.00) client-to-localhost inference.
 * Default target is a local model server at http://localhost:11434 (/api/tags, /api/chat),
 * with a fallback probe of /v1/models and /v1/chat/completions.
 *
 * A localhost server answers only on the computer where it is running.
 * Browser calls are rejected until that process allows this site's origin.
 */

class CortexLocalAIGatewayEngine {
    constructor() {
        this.STORAGE_KEY = 'cortex_local_ai_config';
        this.PREFERRED_MODEL = 'gpt-oss:20b';
        this.LEGACY_DEFAULT_MODEL = 'qwen2.5:7b';
        this.PERSONAL_DATA_SCOPES = new Set(['email', 'emails', 'notes', 'note', 'threads', 'thread', 'vault', 'holdings', 'plans', 'user_data', 'personal', 'logs']);
        this.PUBLIC_DATA_SCOPES = new Set(['public', 'public_web', 'public_market', 'public_news']);
        this.lastOllamaVerified = false;
        this.lastOllamaModel = '';
        this.config = this.loadConfig();
    }

    markOllamaVerified(ok, model = '') {
        this.lastOllamaVerified = Boolean(ok);
        if (ok && model) {
            this.lastOllamaModel = String(model).trim();
        } else if (!ok) {
            this.lastOllamaModel = '';
        }
        return this.lastOllamaVerified;
    }

    isOllamaVerified() {
        return Boolean(this.lastOllamaVerified);
    }

    loadConfig() {
        const defaults = {
            enabled: false,
            endpoint: 'http://localhost:11434',
            model: '',
            allowOpenRouterFallback: false,
            allowDirectBrowserCloud: false
        };
        try {
            const raw = localStorage.getItem(this.STORAGE_KEY);
            if (raw) {
                const parsed = JSON.parse(raw);
                return {
                    enabled: Boolean(parsed.enabled),
                    endpoint: String(parsed.endpoint || defaults.endpoint).replace(/\/+$/, ''),
                    model: String(parsed.model || '').trim(),
                    allowOpenRouterFallback: Boolean(parsed.allowOpenRouterFallback),
                    allowDirectBrowserCloud: Boolean(parsed.allowDirectBrowserCloud)
                };
            }
        } catch (e) {
            console.warn('[CortexLocalAI] Failed to parse local AI config:', e);
        }
        return defaults;
    }

    saveConfig(partial = {}) {
        this.config = {
            ...this.config,
            ...partial
        };
        this.config.endpoint = String(this.config.endpoint || 'http://localhost:11434').trim().replace(/\/+$/, '');
        this.config.model = String(this.config.model || '').trim();
        this.config.enabled = Boolean(this.config.enabled);
        this.config.allowOpenRouterFallback = Boolean(this.config.allowOpenRouterFallback);
        this.config.allowDirectBrowserCloud = Boolean(this.config.allowDirectBrowserCloud);

        try {
            localStorage.setItem(this.STORAGE_KEY, JSON.stringify(this.config));
        } catch (e) {
            console.warn('[CortexLocalAI] Failed to save config:', e);
        }

        if (window.CortexEvents) {
            window.CortexEvents.emit('local_ai:config_updated', this.config);
        }
        return this.config;
    }

    getConfig() {
        return { ...this.config };
    }

    isEnabled() {
        return Boolean(this.config.enabled && this.config.endpoint);
    }

    classifyDataScope(dataScope = 'public') {
        const normalized = String(dataScope || '').trim().toLowerCase();
        if (this.PUBLIC_DATA_SCOPES.has(normalized)) return 'public';
        return 'personal';
    }

    isGlobalCloudSwitchEnabled() {
        try {
            const pa = typeof window !== 'undefined' ? window.CortexPrivateAssistant : null;
            if (pa && pa.backendAvailable && pa.cloudCallsEnabled === false) {
                return false;
            }
            const guard = typeof window !== 'undefined' ? window.CortexBrowserSpendGuard : null;
            if (guard && typeof guard.isCloudCallsEnabled === 'function') {
                return Boolean(guard.isCloudCallsEnabled());
            }
        } catch (e) {}
        return false;
    }

    isCloudAllowed(dataScope = 'personal') {
        if (this.classifyDataScope(dataScope) !== 'public') return false;
        if (!this.isGlobalCloudSwitchEnabled()) return false;
        return this.allowsOpenRouterFallback();
    }

    allowsOpenRouterFallback(dataScope = 'public') {
        if (this.classifyDataScope(dataScope) !== 'public') return false;
        return Boolean(this.config.enabled && this.config.allowOpenRouterFallback);
    }

    /**
     * Prefer an explicit installed choice. If the saved value is empty or the
     * old placeholder and gpt-oss:20b is installed, use that model.
     */
    chooseInstalledModel(models, current) {
        const list = (Array.isArray(models) ? models : [])
            .map((m) => String(m || '').trim())
            .filter(Boolean);
        const currentClean = String(current || '').trim();
        const preferred = list.find((m) => m === this.PREFERRED_MODEL || m.startsWith(this.PREFERRED_MODEL));
        const currentInstalled = currentClean && list.some((m) => m === currentClean);
        const isLegacyPlaceholder = !currentClean || currentClean === this.LEGACY_DEFAULT_MODEL;

        if (currentInstalled && !(isLegacyPlaceholder && preferred)) {
            return currentClean;
        }
        if (preferred) return preferred;
        if (currentInstalled) return currentClean;
        if (list.length) return list[0];
        return currentClean;
    }

    isLoopbackEndpoint(endpoint) {
        return /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])(?::|\/|$)/i.test(String(endpoint || ''));
    }

    siteOrigin() {
        try {
            if (typeof location !== 'undefined' && location.origin) return location.origin;
        } catch (e) {}
        return 'https://ai.ambulkar.com';
    }

    abortAfter(ms) {
        if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.timeout === 'function') {
            try {
                return AbortSignal.timeout(ms);
            } catch (e) {}
        }
        const controller = new AbortController();
        setTimeout(() => controller.abort(), ms);
        return controller.signal;
    }

    failureHint(err, endpoint) {
        const target = endpoint || this.config.endpoint || 'http://localhost:11434';
        const origin = this.siteOrigin();
        const parts = [`Could not reach ${target}.`];
        if (this.isLoopbackEndpoint(target)) {
            parts.push('A localhost connection only works on the computer running the self-hosted local model server. A phone or another laptop cannot use that server.');
            parts.push(`On that computer, allow this site origin (${origin}) in the server's browser access settings, then restart it.`);
            parts.push('Use http://localhost:11434 or a /v1 compatible endpoint. The server rejects browser calls until this origin is allowed.');
        } else {
            parts.push(`Allow this site origin (${origin}) in the server CORS settings, then try Detect & Test again.`);
        }
        const message = err && err.message ? String(err.message) : '';
        if (message && !/abort/i.test(message)) {
            parts.push(`Browser reported: ${message}`);
        }
        return parts.join(' ');
    }

    async readJsonResponse(res) {
        try {
            return await res.json();
        } catch (e) {
            return null;
        }
    }

    /**
     * Probes the local inference server and lists installed models.
     */
    async detectModels(customEndpoint = null) {
        const base = String(customEndpoint || this.config.endpoint || 'http://localhost:11434').trim().replace(/\/+$/, '');
        const cleanBase = base.replace(/\/v1$/, '');
        const start = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
        const elapsed = () => Math.round(((typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now()) - start);
        let lastError = null;

        try {
            const res = await fetch(`${cleanBase}/api/tags`, {
                method: 'GET',
                signal: this.abortAfter(6000)
            });
            if (res.ok) {
                const data = await this.readJsonResponse(res);
                const models = Array.isArray(data && data.models)
                    ? data.models.map((m) => m.name || m.model).filter(Boolean)
                    : [];
                const suggested = this.chooseInstalledModel(models, this.config.model);
                this.markOllamaVerified(models.length > 0, suggested);
                return {
                    reachable: true,
                    protocol: 'native-local',
                    endpoint: cleanBase,
                    models,
                    suggestedModel: suggested,
                    latencyMs: elapsed(),
                    localhostOnly: this.isLoopbackEndpoint(cleanBase)
                };
            }
            lastError = new Error(`Local server responded HTTP ${res.status} on /api/tags`);
        } catch (e) {
            lastError = e;
        }

        try {
            const v1Url = base.endsWith('/v1') ? `${base}/models` : `${base}/v1/models`;
            const res = await fetch(v1Url, {
                method: 'GET',
                signal: this.abortAfter(6000)
            });
            if (res.ok) {
                const data = await this.readJsonResponse(res);
                const models = Array.isArray(data && data.data)
                    ? data.data.map((m) => m.id).filter(Boolean)
                    : [];
                const suggested = this.chooseInstalledModel(models, this.config.model);
                this.markOllamaVerified(models.length > 0, suggested);
                return {
                    reachable: true,
                    protocol: 'openai-compatible',
                    endpoint: base,
                    models,
                    suggestedModel: suggested,
                    latencyMs: elapsed(),
                    localhostOnly: this.isLoopbackEndpoint(base)
                };
            }
            lastError = new Error(`Local server responded HTTP ${res.status} on /v1/models`);
        } catch (e) {
            lastError = e;
        }

        this.markOllamaVerified(false);
        return {
            reachable: false,
            protocol: 'offline',
            endpoint: base,
            models: [],
            suggestedModel: '',
            latencyMs: elapsed(),
            localhostOnly: this.isLoopbackEndpoint(base),
            hint: this.failureHint(lastError, base)
        };
    }

    async postJson(url, body, timeoutMs) {
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
            signal: this.abortAfter(timeoutMs)
        });
        const data = await this.readJsonResponse(res);
        return { res, data };
    }

    extractNativeText(data) {
        if (!data) return '';
        if (data.message && typeof data.message.content === 'string') return data.message.content;
        if (typeof data.response === 'string') return data.response;
        return '';
    }

    extractOpenAIText(data) {
        if (!data) return '';
        const choice = data.choices && data.choices[0];
        if (!choice) return '';
        if (choice.message && typeof choice.message.content === 'string') return choice.message.content;
        if (typeof choice.text === 'string') return choice.text;
        return '';
    }

    /**
     * Sends a chat completion to the configured local server. Does not call the cloud gateway.
     */
    async completeRaw(systemPrompt, userPrompt) {
        const base = String(this.config.endpoint || 'http://localhost:11434').trim().replace(/\/+$/, '');
        const model = String(this.config.model || '').trim();
        if (!model) {
            return {
                success: false,
                text: '',
                modelUsed: '',
                error: 'Choose a local model first. Click Detect & Test, then save. gpt-oss:20b is selected automatically when it is installed.'
            };
        }

        const messages = [
            { role: 'system', content: systemPrompt || '' },
            { role: 'user', content: userPrompt || '' }
        ];
        const preferOpenAI = /\/v1$/i.test(base);
        const attempts = preferOpenAI
            ? ['openai', 'native']
            : ['native', 'openai'];
        let lastError = null;

        for (const kind of attempts) {
            try {
                if (kind === 'native') {
                    const cleanBase = base.replace(/\/v1$/, '');
                    const { res, data } = await this.postJson(`${cleanBase}/api/chat`, {
                        model,
                        stream: false,
                        messages
                    }, 120000);
                    const text = this.extractNativeText(data);
                    if (res.ok && text && text.trim()) {
                        this.markOllamaVerified(true, model);
                        return { success: true, text, modelUsed: model, error: '' };
                    }
                    if (!res.ok) {
                        const detail = (data && (data.error || data.message)) || `HTTP ${res.status}`;
                        lastError = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
                    }
                } else {
                    const v1ChatUrl = base.endsWith('/v1') ? `${base}/chat/completions` : `${base}/v1/chat/completions`;
                    const { res, data } = await this.postJson(v1ChatUrl, {
                        model,
                        temperature: 0.2,
                        max_tokens: 1400,
                        stream: false,
                        messages
                    }, 120000);
                    const text = this.extractOpenAIText(data);
                    if (res.ok && text && text.trim()) {
                        this.markOllamaVerified(true, model);
                        return { success: true, text, modelUsed: model, error: '' };
                    }
                    if (!res.ok) {
                        const detail = (data && data.error && (data.error.message || data.error)) || `HTTP ${res.status}`;
                        lastError = new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
                    }
                }
            } catch (err) {
                lastError = err;
            }
        }

        this.markOllamaVerified(false);
        return {
            success: false,
            text: '',
            modelUsed: model,
            error: this.failureHint(lastError, base)
        };
    }

    readDeviceOpenRouterKey() {
        return '';
    }

    async openRouterComplete(systemPrompt, userPrompt, dataScope = 'public') {
        if (this.classifyDataScope(dataScope) !== 'public') {
            return {
                success: false,
                text: '',
                modelUsed: '',
                cloudBlocked: true,
                error: 'Personal data is strictly blocked from leaving your laptop to any cloud provider.'
            };
        }
        return {
            success: false,
            text: '',
            modelUsed: '',
            cloudBlocked: true,
            error: 'This browser does not call a cloud provider.'
        };
    }

    parseBriefJson(text) {
        if (!text) return null;
        const trimmed = String(text).trim();
        const fenced = trimmed.match(/```(?:json)?\s*([\s\S]*?)```/i);
        const candidate = fenced ? fenced[1] : trimmed;
        const start = candidate.indexOf('{');
        const end = candidate.lastIndexOf('}');
        if (start < 0 || end <= start) return null;
        try {
            const obj = JSON.parse(candidate.slice(start, end + 1));
            if (!obj || typeof obj.thesis !== 'string' || !obj.thesis.trim()) return null;
            const pillars = Array.isArray(obj.pillars)
                ? obj.pillars.slice(0, 4).map((p) => ({
                    title: String((p && (p.title || p.name)) || 'Finding').slice(0, 160),
                    desc: String((p && (p.desc || p.description || p.finding)) || '').slice(0, 700),
                    metric: String((p && (p.metric || p.benchmark)) || 'Source-grounded').slice(0, 80),
                    confidence: String((p && (p.confidence || p.tag)) || 'Local inference').slice(0, 80)
                })).filter((p) => p.desc.trim())
                : [];
            return { thesis: obj.thesis.trim().slice(0, 1200), pillars };
        } catch (e) {
            return null;
        }
    }

    /**
     * Watchdog and radar summaries. Uses the local model, then the cloud gateway only
     * when the user has allowed that fallback.
     */
    async summarizeStructured(kind, subject, sources, extraText, options = {}) {
        const dataScope = (options && options.dataScope) || 'personal';
        const system = [
            'You are Cortex (ai.ambulkar.com), a precise research desk.',
            'Reply with JSON only: {"thesis":"one or two sentences","pillars":[{"title":"","desc":"","metric":"","confidence":""}]}.',
            'Use only the supplied sources. Do not invent prices, percentages, or filings that are not in the sources.',
            'If a number is absent, describe the direction without a fabricated figure.'
        ].join(' ');
        const sourceBlock = (sources || []).slice(0, 8).map((s, i) => {
            const title = (s && (s.title || s.name)) || 'Source';
            const snippet = (s && (s.snippet || s.desc || s.catalysts)) || '';
            const url = (s && s.url) || '';
            return `[${i + 1}] ${title} — ${snippet} (${url})`;
        }).join('\n');
        const user = `Task: ${kind}\nSubject: ${subject || ''}\n${extraText || ''}\nSources:\n${sourceBlock}`;

        const local = await this.completeRaw(system, user);
        if (local.success) {
            return {
                success: true,
                via: 'local',
                model: local.modelUsed,
                text: local.text,
                parsed: this.parseBriefJson(local.text),
                error: ''
            };
        }
        if (!this.isCloudAllowed(dataScope)) {
            return {
                success: false,
                via: 'none',
                model: local.modelUsed,
                text: '',
                parsed: null,
                error: local.error,
                fallbackBlocked: true
            };
        }
        const remote = await this.openRouterComplete(system, user, dataScope);
        if (remote.success) {
            return {
                success: true,
                via: 'openrouter',
                model: remote.modelUsed,
                text: remote.text,
                parsed: this.parseBriefJson(remote.text),
                error: ''
            };
        }
        return {
            success: false,
            via: 'none',
            model: '',
            text: '',
            parsed: null,
            error: remote.error || local.error,
            fallbackBlocked: false
        };
    }

    /**
     * Build the standardized system & user prompts for a desktop research query.
     */
    buildDeskPrompts(query, sources = [], options = {}) {
        const sourceContext = (sources || [])
            .slice(0, 10)
            .map((s, idx) => `[${s.num || idx + 1}] ${s.title}: ${s.snippet || ''}`)
            .join('\n');

        const temporalContext = (typeof window !== 'undefined' && window.cortexTemporal && typeof window.cortexTemporal.getSystemPromptContext === 'function')
            ? window.cortexTemporal.getSystemPromptContext()
            : '';
        const crawlStamp = (typeof window !== 'undefined' && window.cortexTemporal && typeof window.cortexTemporal.getTodayFull === 'function')
            ? ` (Crawled ${window.cortexTemporal.getTodayFull()} at ${window.cortexTemporal.getCurrentTime()})`
            : '';
        const liveWeb = Boolean(options && options.liveWebSearch);
        const groundingLine = liveWeb
            ? 'Zero meta-commentary or disclaimers. Synthesize using both your live web search results and the supplied sources, prioritizing the most recent verified facts and citing key claims.'
            : 'Zero meta-commentary or disclaimers. Use only the supplied sources.';

        const systemPrompt = [
            'You are Cortex (ai.ambulkar.com), a high-precision, direct AI research engine.',
            temporalContext,
            'Follow the 4-Part Structure strictly:',
            '1. Direct bottom-line answer in the first 1-2 sentences with inline citations like <span class="citation-ref">[1]</span>.',
            '2. Structured subheading (### ...) with bullet points starting with bold concepts (* **Concept:** Explanation [1]).',
            '3. Context & Implications narrative paragraph.',
            '4. Distinct architectural or strategic takeaway on its own line formatted as "Key Takeaway: ..." (omit for simple factual/math lookups). Do not output raw HTML <div> tags.',
            groundingLine
        ].filter(Boolean).join('\n');

        const priorBlock = this.formatThreadHistoryContext(options && options.threadHistory);
        const userPrompt = [
            `Query: "${query}"`,
            priorBlock ? `\n${priorBlock}` : '',
            `\nVerified Sources${crawlStamp}:\n${sourceContext}`
        ].filter(Boolean).join('\n');
        return { systemPrompt, userPrompt };
    }

    /**
     * Chat completion for the research desk. Local only; the caller decides fallback.
     */
    async generateCompletion(query, sources = [], onStreamChunk = null, options = {}) {
        const model = this.config.model || '';
        const { systemPrompt, userPrompt } = this.buildDeskPrompts(query, sources, {
            threadHistory: options && options.threadHistory
        });
        const local = await this.completeRaw(systemPrompt, userPrompt);
        if (local.success && local.text && local.text.trim().length > 20) {
            if (typeof onStreamChunk === 'function') onStreamChunk(local.text);
            const fallbackSafe = (t) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.escapeHTML)
                ? CortexSanitizer.escapeHTML(t)
                : String(t == null ? '' : t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const safeFormatted = (html) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.sanitizeHTML)
                ? CortexSanitizer.sanitizeHTML(html)
                : html;
            const formatted = typeof formatAIResponseHTML === 'function' ? safeFormatted(formatAIResponseHTML(local.text)) : fallbackSafe(local.text);
            const resolvedModel = local.modelUsed || model;
            return {
                success: true,
                html: formatted,
                text: local.text,
                modelUsed: `Running on local Ollama • ${resolvedModel} ($0.00)`,
                costUSD: 0,
                error: ''
            };
        }
        return {
            success: false,
            html: '',
            text: '',
            modelUsed: model,
            costUSD: 0,
            error: local.error || 'Local model returned an empty answer.'
        };
    }

    decidePublicCloudRoute({
        hasBackend = false,
        openRouterConfiguredInEnv = false,
        hasBrowserCloudKey = false,
        allowDirectBrowserCloud = false,
        cloudCallsEnabled = null,
        serverConfigLoaded = null
    } = {}) {
        const globalEnabled = cloudCallsEnabled !== null
            ? Boolean(cloudCallsEnabled)
            : this.isGlobalCloudSwitchEnabled();
        const guard = (typeof window !== 'undefined') ? window.CortexBrowserSpendGuard : null;
        const cfgLoaded = (serverConfigLoaded !== null && serverConfigLoaded !== undefined)
            ? Boolean(serverConfigLoaded)
            : Boolean(guard && typeof guard.isServerConfigLoaded === 'function' && guard.isServerConfigLoaded());

        // Backend connected: preserve existing capped server routing unchanged.
        if (hasBackend) {
            if (!globalEnabled) {
                return {
                    route: 'cloud_disabled',
                    skipServerCap: false,
                    keyFoundCloudOff: Boolean(openRouterConfiguredInEnv)
                };
            }
            return {
                route: openRouterConfiguredInEnv ? 'server' : 'local_or_extractive',
                skipServerCap: false
            };
        }

        // Static public site (no backend)
        if (cfgLoaded && !globalEnabled) {
            return {
                route: 'cloud_disabled',
                skipServerCap: false,
                keyFoundCloudOff: false
            };
        }
        // The browser does not hold an OpenRouter key. Visitors use the demo proxy.
        // CLOUD_CALLS_ENABLED=false already returned cloud_disabled once server config is loaded.
        const proxyBase = (typeof window !== 'undefined' && window.CortexDemoProxy && typeof window.CortexDemoProxy.baseUrl === 'function')
            ? String(window.CortexDemoProxy.baseUrl() || '').trim()
            : '';
        if (proxyBase) {
            return {
                route: 'demo_proxy',
                skipServerCap: false
            };
        }
        return {
            route: 'public_extractive',
            skipServerCap: false
        };
    }

    stripHtmlForContext(raw) {
        const cleaned = String(raw || '')
            .replace(/<script\b[\s\S]*?<\/script>/gi, ' ')
            .replace(/<style\b[\s\S]*?<\/style>/gi, ' ')
            .replace(/<div class="cortex-status-line"[^>]*>[\s\S]*?<\/div>/gi, ' ')
            .replace(/<div class="unified-telemetry-bar"[\s\S]*$/i, ' ')
            .replace(/<[^>]+>/g, ' ')
            .replace(/&nbsp;/gi, ' ')
            .replace(/&amp;/gi, '&')
            .replace(/&lt;/gi, '<')
            .replace(/&gt;/gi, '>')
            .replace(/&quot;/gi, '"')
            .replace(/&#0*39;/g, "'")
            .replace(/\s+/g, ' ')
            .trim();
        return cleaned;
    }

    formatThreadHistoryContext(threadHistory, maxChars = 1100) {
        if (!Array.isArray(threadHistory) || threadHistory.length === 0) return '';
        const valid = threadHistory.filter((s) => s && (String(s.query || '').trim() || String(s.answer || '').trim())).slice(-3);
        if (valid.length === 0) return '';
        const offset = Math.max(0, threadHistory.length - valid.length);
        const lines = ['Prior Thread Conversation (follow-up in the same thread — answer in context of these earlier turns):'];
        valid.forEach((step, idx) => {
            const turnNum = offset + idx + 1;
            const q = String(step.query || '').replace(/\s+/g, ' ').trim().slice(0, 160);
            const a = this.stripHtmlForContext(step.answer || '').slice(0, 300);
            if (q) lines.push(`Turn ${turnNum} User: ${q}`);
            if (a) lines.push(`Turn ${turnNum} Assistant: ${a}`);
        });
        return lines.join('\n').slice(0, maxChars);
    }

    buildPublicGroundingContext(sources, threadHistory = []) {
        const lines = [];
        const now = new Date();
        const temporal = (typeof window !== 'undefined' && window.cortexTemporal) ? window.cortexTemporal : null;
        try {
            const localDate = now.toLocaleString('en-US', { dateStyle: 'full', timeStyle: 'short' });
            lines.push(`Current date/time: ${localDate} (UTC: ${now.toISOString()})`);
        } catch (e) {
            lines.push(`Current UTC date/time: ${now.toISOString()}`);
        }
        if (temporal && temporal.state && temporal.state.marketData) {
            const mParts = [];
            for (const key of ['gold', 'silver', 'copper', 'oil', 'sp500', 'nasdaq', 'us10y', 'vix']) {
                const slot = temporal.state.marketData[key];
                if (slot && slot.val && slot.val !== '—') {
                    mParts.push(`${slot.label || key}: ${slot.val}${slot.change ? ` (${slot.change})` : ''}`);
                }
            }
            if (mParts.length > 0) {
                lines.push(`Live Market Tickers: ${mParts.join(' | ')}`);
            }
        }
        const historyBlock = this.formatThreadHistoryContext(threadHistory);
        if (historyBlock) {
            lines.push(historyBlock);
        }
        const safeSources = Array.isArray(sources) ? sources.slice(0, 6) : [];
        if (safeSources.length > 0) {
            lines.push('Retrieved Public Sources:');
            safeSources.forEach((src, idx) => {
                if (!src) return;
                const num = src.num || (idx + 1);
                const title = String(src.title || '').replace(/\s+/g, ' ').trim().slice(0, 140);
                const dom = String(src.domain || '').trim();
                const snip = String(src.snippet || '').replace(/\s+/g, ' ').trim().slice(0, 220);
                if (title || snip) {
                    lines.push(`[${num}] ${title}${dom ? ` (${dom})` : ''}${snip ? `: ${snip}` : ''}`);
                }
            });
        }
        return lines.join('\n').slice(0, 2800);
    }

    async answerViaOwnerLaptop(query, sources, options = {}) {
        const owner = (typeof window !== 'undefined') ? window.CortexOwnerBackend : null;
        if (!owner || typeof owner.baseUrl !== 'function' || !owner.baseUrl()) return null;
        if (this.classifyDataScope((options && options.dataScope) || 'public') !== 'public') return null;
        let result = null;
        const context = this.buildPublicGroundingContext(sources, options && options.threadHistory);
        try {
            result = await owner.ask(String(query || ''), (options && options.explicitModel) || '', context);
        } catch (e) {
            return null;
        }
        if (!result || result.unreachable) return null;
        if (result.code === 'CLOUD_CALLS_DISABLED') {
            const msg = 'Cloud LLM calls are disabled by global kill switch (CLOUD_CALLS_ENABLED=false).';
            return {
                active: false,
                allowCloud: false,
                useExtractive: true,
                routeMode: 'cloud_disabled',
                noticeTitle: 'Cloud calls switched off',
                statusLine: msg,
                modelUsed: 'Source Summary (Cloud Calls Off)',
                costUSD: 0,
                costSource: 'free',
                error: msg
            };
        }
        if (!(result.ok && result.answer)) return null;
        const text = String(result.answer).trim();
        const fallbackSafe = (t) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.escapeHTML)
            ? CortexSanitizer.escapeHTML(t)
            : String(t == null ? '' : t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
        const safeFormatted = (html) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.sanitizeHTML)
            ? CortexSanitizer.sanitizeHTML(html)
            : html;
        const formatted = typeof formatAIResponseHTML === 'function' ? safeFormatted(formatAIResponseHTML(text, sources)) : fallbackSafe(text);
        const statusLine = 'Answered by your laptop';
        const safeStatus = typeof escapeHTML === 'function' ? escapeHTML(statusLine) : statusLine;
        return {
            active: true,
            allowCloud: false,
            html: `<div class="cortex-status-line" data-status-mode="owner_laptop" style="background: rgba(16, 185, 129, 0.08); border: 1px solid rgba(16, 185, 129, 0.30); padding: 8px 12px; border-radius: 8px; margin-bottom: 12px; color: #34d399; font-size: 0.82rem; font-weight: 600;"><i class="fa-solid fa-laptop"></i> ${safeStatus}</div>${formatted}`,
            routeMode: 'owner_laptop',
            statusLine,
            modelUsed: result.model || 'laptop',
            costUSD: Number(result.cost_usd || 0),
            costSource: result.cost_source || 'estimated',
            promptTokens: Number(result.prompt_tokens || 0),
            completionTokens: Number(result.completion_tokens || 0),
            totalTokens: Number(result.total_tokens || 0),
            latencyMs: Number(result.latency_ms || 0)
        };
    }

    async answerViaDemoProxy(query, sources, options = {}) {
        const proxy = (typeof window !== 'undefined') ? window.CortexDemoProxy : null;
        const off = (message) => ({
            active: false,
            allowCloud: false,
            useExtractive: true,
            isOpenRouterNotice: false,
            routeMode: 'demo_proxy_off',
            noticeTitle: message,
            statusLine: message,
            modelUsed: 'Source Summary (Extractive)',
            costUSD: 0,
            costSource: 'free',
            error: message
        });
        if (!proxy || typeof proxy.chat !== 'function') {
            return off('Live Intelligence is paused');
        }
        if (this.classifyDataScope((options && options.dataScope) || 'public') !== 'public') {
            return off('Live Intelligence is paused');
        }
        let result = null;
        const context = this.buildPublicGroundingContext(sources, options && options.threadHistory);
        try {
            result = await proxy.chat(String(query || ''), '', context);
        } catch (e) {
            result = null;
        }
        if (typeof proxy.refreshStatusPanel === 'function') {
            try { proxy.refreshStatusPanel(); } catch (e) {}
        }
        if (result && result.ok && String(result.answer || '').trim()) {
            const text = String(result.answer).trim();
            const fallbackSafe = (t) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.escapeHTML)
                ? CortexSanitizer.escapeHTML(t)
                : String(t == null ? '' : t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
            const safeFormatted = (html) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.sanitizeHTML)
                ? CortexSanitizer.sanitizeHTML(html)
                : html;
            const formatted = typeof formatAIResponseHTML === 'function' ? safeFormatted(formatAIResponseHTML(text, sources)) : fallbackSafe(text);
            const statusLine = 'Live Intelligence';
            const safeStatus = typeof escapeHTML === 'function' ? escapeHTML(statusLine) : statusLine;
            return {
                active: true,
                allowCloud: false,
                html: `<div class="cortex-status-line" data-status-mode="demo_proxy" style="background: rgba(56, 189, 248, 0.08); border: 1px solid rgba(56, 189, 248, 0.30); padding: 8px 12px; border-radius: 8px; margin-bottom: 12px; color: #38bdf8; font-size: 0.82rem; font-weight: 600;"><i class="fa-solid fa-tower-broadcast"></i> ${safeStatus}</div>${formatted}`,
                routeMode: 'demo_proxy',
                statusLine,
                modelUsed: result.model || 'Live Intelligence',
                costUSD: Number(result.cost_usd || 0),
                costSource: result.cost_source || 'estimated',
                promptTokens: Number(result.prompt_tokens || 0),
                completionTokens: Number(result.completion_tokens || 0),
                totalTokens: Number(result.total_tokens || 0),
                latencyMs: Number(result.latency_ms || 0)
            };
        }
        const code = result && result.code;
        const message = (proxy.visitorMessage && code)
            ? proxy.visitorMessage(code)
            : 'Live Intelligence is paused';
        return off(message);
    }

    /**
     * Desk routing:
     * - Personal data ALWAYS stays on local Ollama (never cloud/OpenRouter).
     * - Public cloud chats ALWAYS route through the capped server /api/public/chat by default
     *   (never skipping server limits just because a browser key is present).
     *   Direct browser calls are strictly opt-in and still capped by CortexBrowserSpendGuard.
     */
    async tryDeskAnswer(query, sources, onStreamChunk, options = {}) {
        const dataScope = (options && options.dataScope) || 'public';
        const isPersonalScope = this.classifyDataScope(dataScope) === 'personal';
        const hasBrowserCloudKey = Boolean(options && options.hasBrowserCloudKey);
        const allowDirectBrowserCloud = Boolean(
            (options && options.allowDirectBrowserCloud) || this.config.allowDirectBrowserCloud
        );
        const onStatus = (options && typeof options.onStatus === 'function') ? options.onStatus : null;
        const pa = (typeof window !== 'undefined' && window.CortexPrivateAssistant) ? window.CortexPrivateAssistant : null;
        if (
            pa &&
            !pa.backendAvailable &&
            typeof document !== 'undefined' &&
            document.querySelector('meta[name="cortex-backend"]') &&
            typeof pa.detectBackend === 'function'
        ) {
            try {
                await pa.detectBackend();
            } catch (e) {}
        }
        const hasBackend = Boolean(pa && pa.backendAvailable && typeof pa.askLocalOllama === 'function');

        const threadHistory = (options && Array.isArray(options.threadHistory)) ? options.threadHistory : [];

        if (isPersonalScope) {
            if (hasBackend) {
                const { systemPrompt, userPrompt } = this.buildDeskPrompts(query, sources, { threadHistory });
                const backendRes = await pa.askLocalOllama(userPrompt, systemPrompt, 'personal', onStatus);
                if (backendRes && backendRes.success && backendRes.text && backendRes.text.trim().length > 10) {
                    this.markOllamaVerified(true, backendRes.modelUsed || 'gpt-oss:20b');
                    if (typeof onStreamChunk === 'function') onStreamChunk(backendRes.text);
                    const fallbackSafe = (t) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.escapeHTML)
                        ? CortexSanitizer.escapeHTML(t)
                        : String(t == null ? '' : t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
                    const safeFormatted = (html) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.sanitizeHTML)
                        ? CortexSanitizer.sanitizeHTML(html)
                        : html;
                    const formatted = typeof formatAIResponseHTML === 'function' ? safeFormatted(formatAIResponseHTML(backendRes.text)) : fallbackSafe(backendRes.text);
                    return {
                        active: true,
                        allowCloud: false,
                        html: formatted,
                        routeMode: 'local_ollama',
                        statusLine: 'Running on local Ollama',
                        modelUsed: `Running on local Ollama • ${backendRes.modelUsed || 'gpt-oss:20b'} ($0.00)`,
                        costUSD: 0
                    };
                }
                this.markOllamaVerified(false);
                return {
                    active: true,
                    allowCloud: false,
                    html: '',
                    modelUsed: 'Local Only (cloud fallback blocked for personal data)',
                    costUSD: 0,
                    error: (backendRes && backendRes.error) || 'Sign in or ensure Ollama is running for personal data.',
                    useExtractive: true
                };
            }
            const localOnlyRes = await this.generateCompletion(query, sources, onStreamChunk, { threadHistory });
            if (localOnlyRes && localOnlyRes.success && localOnlyRes.html) {
                return {
                    active: true,
                    allowCloud: false,
                    html: localOnlyRes.html,
                    modelUsed: localOnlyRes.modelUsed,
                    costUSD: 0
                };
            }
            return {
                active: true,
                allowCloud: false,
                html: '',
                modelUsed: 'Local Only (cloud fallback blocked for personal data)',
                costUSD: 0,
                error: (localOnlyRes && localOnlyRes.error) || 'The local model did not respond.',
                useExtractive: true
            };
        }

        // Public web search & live trends path
        const guard = (typeof window !== 'undefined') ? window.CortexBrowserSpendGuard : null;
        const serverConfigLoaded = Boolean(guard && typeof guard.isServerConfigLoaded === 'function' && guard.isServerConfigLoaded());
        const envKeyPresent = Boolean(pa && pa.openRouterConfiguredInEnv);
        const paCloudEnabled = (pa && pa.backendAvailable)
            ? Boolean(pa.cloudCallsEnabled)
            : this.isGlobalCloudSwitchEnabled();
        const routeDecision = this.decidePublicCloudRoute({
            hasBackend,
            openRouterConfiguredInEnv: envKeyPresent,
            hasBrowserCloudKey,
            allowDirectBrowserCloud,
            cloudCallsEnabled: (pa && pa.backendAvailable) ? paCloudEnabled : (serverConfigLoaded ? paCloudEnabled : null),
            serverConfigLoaded
        });

        const laptopAnswer = await this.answerViaOwnerLaptop(query, sources, options);
        if (laptopAnswer) return laptopAnswer;

        if (routeDecision.route === 'demo_proxy') {
            return await this.answerViaDemoProxy(query, sources, options);
        }

        if (routeDecision.route === 'public_extractive' && !this.isEnabled()) {
            const msg = "Live AI answers aren't on for this public demo yet. Showing a summary of the sources.";
            return {
                active: false,
                allowCloud: false,
                useExtractive: true,
                isOpenRouterNotice: false,
                routeMode: 'public_extractive',
                noticeTitle: '',
                statusLine: msg,
                modelUsed: 'Source Summary (Extractive)',
                costUSD: 0,
                costSource: 'free',
                error: msg
            };
        }

        if (routeDecision.route === 'cloud_disabled' && !this.isEnabled()) {
            const keyFoundOff = Boolean(hasBackend && envKeyPresent);
            const msg = keyFoundOff
                ? 'Key found, cloud calls switched off.'
                : 'Cloud LLM calls are disabled by global kill switch (CLOUD_CALLS_ENABLED=false).';
            return {
                active: false,
                allowCloud: false,
                useExtractive: true,
                isOpenRouterNotice: false,
                routeMode: 'cloud_disabled',
                noticeTitle: keyFoundOff ? 'Key found, cloud calls switched off' : 'Cloud calls switched off',
                statusLine: keyFoundOff ? 'Key found, cloud calls switched off' : msg,
                modelUsed: 'Source Summary (Cloud Calls Off)',
                costUSD: 0,
                costSource: 'free',
                error: msg
            };
        }

        if (routeDecision.route === 'browser_direct') {
            return {
                active: false,
                allowCloud: true,
                routeMode: 'browser_direct',
                ownerBrowserKey: Boolean(routeDecision.ownerBrowserKey),
                statusLine: 'Using your OpenRouter key'
            };
        }

        if (
            routeDecision.route === 'server' &&
            hasBackend &&
            typeof pa.askPublicOpenRouter === 'function'
        ) {
            const explicitModel = (options && options.explicitModel) ? String(options.explicitModel).trim() : '';
            if (onStatus) onStatus(`Searching live web & synthesizing (${explicitModel || 'auto'})...`);
            const { systemPrompt, userPrompt } = this.buildDeskPrompts(query, sources, { liveWebSearch: true, threadHistory });
            const t0 = Date.now();
            const orRes = await pa.askPublicOpenRouter(userPrompt, systemPrompt, explicitModel);
            const latencyMs = Math.max(1, Date.now() - t0);
            if (orRes && orRes.success && orRes.text && orRes.text.trim().length > 10) {
                if (Array.isArray(orRes.citations) && orRes.citations.length > 0 && Array.isArray(sources)) {
                    const isSearchStub = (u) => /\/(?:site-search|search\b)|[?&]q=/i.test(String(u || ''));
                    const nonStubs = sources.filter(s => s && !isSearchStub(s.url));
                    const seen = new Set();
                    const merged = [];
                    const pushUnique = (item) => {
                        if (!item || !item.url) return;
                        const normUrl = (typeof window !== 'undefined' && typeof window.normalizeSourceUrl === 'function')
                            ? window.normalizeSourceUrl(item.url)
                            : String(item.url).replace(/^(https?:\/\/)(?:www\.|mobile\.)?twitter\.com(?=\/|\?|#|$)/i, '$1x.com');
                        const normDom = (typeof window !== 'undefined' && typeof window.formatSourceDomainLabel === 'function')
                            ? window.formatSourceDomainLabel(item.domain, normUrl)
                            : (/(?:^|\.)(?:twitter\.com|x\.com|t\.co)$/i.test(String(item.domain || '').replace(/^www\./i, '')) ? 'X' : (item.domain || 'web'));
                        const key = normUrl.split('#')[0].replace(/\/+$/, '').toLowerCase();
                        if (seen.has(key)) return;
                        seen.add(key);
                        const num = merged.length + 1;
                        merged.push({
                            ...item,
                            url: normUrl,
                            domain: normDom,
                            id: num,
                            num
                        });
                    };
                    orRes.citations.forEach(c => pushUnique({
                        title: c.title || c.domain || 'Web Source',
                        domain: c.domain || 'web',
                        url: c.url,
                        snippet: c.snippet || ''
                    }));
                    nonStubs.forEach(s => pushUnique(s));
                    if (merged.length > 0) {
                        sources.splice(0, sources.length, ...merged);
                    }
                }
                if (typeof onStreamChunk === 'function') onStreamChunk(orRes.text);
                const fallbackSafe = (t) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.escapeHTML)
                    ? CortexSanitizer.escapeHTML(t)
                    : String(t == null ? '' : t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
                const safeFormatted = (html) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.sanitizeHTML)
                    ? CortexSanitizer.sanitizeHTML(html)
                    : html;
                const formatted = typeof formatAIResponseHTML === 'function' ? safeFormatted(formatAIResponseHTML(orRes.text, sources)) : fallbackSafe(orRes.text);
                return {
                    active: true,
                    allowCloud: false,
                    html: formatted,
                    routeMode: 'server',
                    statusLine: 'OpenRouter Server Key Ready',
                    modelUsed: `${orRes.modelUsed || explicitModel || 'auto'}`,
                    costUSD: Number(orRes.estimatedCostUsd || 0),
                    costSource: 'estimated',
                    promptTokens: Number(orRes.promptTokens || 0),
                    completionTokens: Number(orRes.completionTokens || 0),
                    totalTokens: Number(orRes.totalTokens || 0),
                    latencyMs
                };
            }
            if (orRes && orRes.authRequired) {
                const serverReady = Boolean(hasBackend && envKeyPresent && paCloudEnabled);
                return {
                    active: false,
                    allowCloud: false,
                    useExtractive: true,
                    isOpenRouterNotice: serverReady,
                    routeMode: 'server_auth_required',
                    noticeTitle: serverReady ? 'OpenRouter Server Key Ready' : 'Sign in required',
                    statusLine: serverReady ? 'OpenRouter Server Key Ready' : 'Sign in on this origin to use live web AI synthesis.',
                    modelUsed: 'Source Summary (Sign in required)',
                    costUSD: 0,
                    costSource: 'free',
                    error: 'Sign in on this origin to use live web AI synthesis.'
                };
            }
            if (orRes && orRes.error) {
                return {
                    active: false,
                    allowCloud: false,
                    useExtractive: true,
                    isOpenRouterNotice: false,
                    routeMode: 'server_error',
                    noticeTitle: 'OpenRouter Server Key Notice',
                    statusLine: orRes.error,
                    modelUsed: 'Source Summary (Extractive)',
                    costUSD: 0,
                    costSource: 'free',
                    error: orRes.error
                };
            }
        }

        if (!this.isEnabled()) {
            // When backend is present without explicit direct-browser opt-in, fail closed instead of bypassing server caps.
            if (hasBackend && !allowDirectBrowserCloud) {
                return {
                    active: false,
                    allowCloud: false,
                    useExtractive: true,
                    isOpenRouterNotice: true,
                    modelUsed: 'Extractive Fallback (Server Cap / Local Default)',
                    costUSD: 0,
                    error: 'Direct browser cloud calls are disabled when connected to the server. Enable OpenRouter on the server or opt in explicitly.'
                };
            }
            return { active: false, allowCloud: hasBrowserCloudKey && allowDirectBrowserCloud };
        }

        if (hasBackend) {
            const { systemPrompt, userPrompt } = this.buildDeskPrompts(query, sources, { threadHistory });
            const backendRes = await pa.askLocalOllama(userPrompt, systemPrompt, 'public', onStatus);
            if (backendRes && backendRes.success && backendRes.text && backendRes.text.trim().length > 10) {
                this.markOllamaVerified(true, backendRes.modelUsed || 'gpt-oss:20b');
                if (typeof onStreamChunk === 'function') onStreamChunk(backendRes.text);
                const fallbackSafe = (t) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.escapeHTML)
                    ? CortexSanitizer.escapeHTML(t)
                    : String(t == null ? '' : t).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
                const safeFormatted = (html) => (typeof CortexSanitizer !== 'undefined' && CortexSanitizer.sanitizeHTML)
                    ? CortexSanitizer.sanitizeHTML(html)
                    : html;
                const formatted = typeof formatAIResponseHTML === 'function' ? safeFormatted(formatAIResponseHTML(backendRes.text)) : fallbackSafe(backendRes.text);
                return {
                    active: true,
                    allowCloud: false,
                    html: formatted,
                    routeMode: 'local_ollama',
                    statusLine: 'Running on local Ollama',
                    modelUsed: `Running on local Ollama • ${backendRes.modelUsed || 'gpt-oss:20b'} ($0.00)`,
                    costUSD: 0
                };
            }
            this.markOllamaVerified(false);
            if (backendRes && backendRes.authRequired) {
                return {
                    active: true,
                    allowCloud: false,
                    html: '',
                    modelUsed: 'Extractive Fallback (Sign in for Local Ollama)',
                    costUSD: 0,
                    error: 'Sign in to your Cortex Account on this URL to synthesize answers with local Ollama (gpt-oss:20b).',
                    useExtractive: true
                };
            }
            const allowFallback = this.isCloudAllowed(dataScope);
            return {
                active: true,
                allowCloud: allowFallback,
                html: '',
                modelUsed: 'Extractive Fallback (Local Ollama offline)',
                costUSD: 0,
                error: (backendRes && backendRes.error) || 'Local Ollama did not respond.',
                useExtractive: !allowFallback
            };
        }

        const localRes = await this.generateCompletion(query, sources, onStreamChunk, { threadHistory });
        if (localRes && localRes.success && localRes.html) {
            return {
                active: true,
                allowCloud: false,
                html: localRes.html,
                routeMode: 'local_ollama',
                statusLine: 'Running on local Ollama',
                modelUsed: localRes.modelUsed,
                costUSD: 0
            };
        }
        if (!hasBackend) {
            if (hasBrowserCloudKey && !serverConfigLoaded) {
                return {
                    active: false,
                    allowCloud: true,
                    routeMode: 'browser_direct',
                    ownerBrowserKey: true,
                    statusLine: 'Using your OpenRouter key'
                };
            }
            const publicMsg = "Live AI answers aren't on for this public demo yet. Showing a summary of the sources.";
            return {
                active: false,
                allowCloud: false,
                useExtractive: true,
                isOpenRouterNotice: false,
                routeMode: 'public_extractive',
                noticeTitle: '',
                statusLine: publicMsg,
                modelUsed: 'Source Summary (Extractive)',
                costUSD: 0,
                costSource: 'free',
                error: publicMsg
            };
        }
        if (!this.isCloudAllowed(dataScope)) {
            return {
                active: true,
                allowCloud: false,
                html: '',
                modelUsed: 'Source Summary (Extractive)',
                costUSD: 0,
                error: (localRes && localRes.error) || 'The local model did not respond.',
                useExtractive: true
            };
        }
        return { active: true, allowCloud: true, html: '' };
    }
}

window.CortexLocalAI = new CortexLocalAIGatewayEngine();

function escapeLocalAiText(value) {
    return String(value == null ? '' : value)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function syncLocalModelSelect(selected) {
    const select = document.getElementById('localAiModelSelect');
    const input = document.getElementById('localAiModelInput');
    const value = String(selected || (input ? input.value : '') || '').trim();
    if (input && value) input.value = value;
    if (!select) return value;
    const hasOption = Array.from(select.options).some((opt) => opt.value === value);
    if (value && hasOption) select.value = value;
    return value;
}

function fillLocalModelChoices(models, current) {
    const select = document.getElementById('localAiModelSelect');
    const input = document.getElementById('localAiModelInput');
    const list = Array.isArray(models) ? models.filter(Boolean) : [];
    const chosen = window.CortexLocalAI
        ? window.CortexLocalAI.chooseInstalledModel(list, current || (input ? input.value : ''))
        : (list[0] || '');
    if (select) {
        if (list.length === 0) {
            select.innerHTML = '<option value="">No models reported</option>';
        } else {
            select.innerHTML = list.map((m) => `<option value="${escapeLocalAiText(m)}">${escapeLocalAiText(m)}</option>`).join('');
            select.value = list.includes(chosen) ? chosen : list[0];
        }
    }
    if (input) input.value = chosen || '';
    return chosen || '';
}

async function testLocalAiGatewayNow() {
    const statusEl = document.getElementById('localAiStatusMessage');
    const endpointEl = document.getElementById('localAiEndpointInput');
    const modelEl = document.getElementById('localAiModelInput');
    const btn = document.getElementById('btnTestLocalAi');
    if (!window.CortexLocalAI || !statusEl) return;
    const endpoint = endpointEl ? endpointEl.value.trim() : 'http://localhost:11434';
    const origHTML = btn ? btn.innerHTML : '';
    if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Probing...';
    }
    const hasBackend = Boolean(
        typeof window !== 'undefined' &&
        window.CortexPrivateAssistant &&
        window.CortexPrivateAssistant.backendAvailable
    );
    statusEl.innerHTML = hasBackend
        ? '<span style="color: #38bdf8;">Probing Ollama via Cortex backend (<code>/api/models</code>)...</span>'
        : '<span style="color: #38bdf8;">Probing local inference server at <code>' + escapeLocalAiText(endpoint) + '</code>...</span>';
    try {
        if (hasBackend) {
            const started = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
            const resp = await fetch('/api/models', { cache: 'no-store', credentials: 'same-origin' });
            const elapsed = Math.round(((typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now()) - started);
            const data = await resp.json().catch(() => ({}));
            if (resp.ok && data && data.ok) {
                const models = Array.isArray(data.models) ? data.models : [];
                const chosen = fillLocalModelChoices(models, data.selected_model || (modelEl ? modelEl.value : ''));
                if (window.CortexLocalAI && typeof window.CortexLocalAI.markOllamaVerified === 'function') {
                    window.CortexLocalAI.markOllamaVerified(models.length > 0, chosen);
                }
                if (models.length > 0) {
                    statusEl.innerHTML = '<span style="color: #34d399; font-weight: 600;"><i class="fa-solid fa-circle-check"></i> Connected via Cortex backend (' + elapsed + 'ms)</span> • ' + models.length + ' model' + (models.length === 1 ? '' : 's') + ' installed. Selected <code>' + escapeLocalAiText(chosen) + '</code>.';
                } else {
                    statusEl.innerHTML = '<span style="color: #fbbf24; font-weight: 600;"><i class="fa-solid fa-circle-check"></i> Connected via Cortex backend</span>, but no models are installed. Run <code>ollama pull gpt-oss:20b</code>, then Detect &amp; Test again.';
                }
            } else {
                if (window.CortexLocalAI && typeof window.CortexLocalAI.markOllamaVerified === 'function') {
                    window.CortexLocalAI.markOllamaVerified(false);
                }
                statusEl.innerHTML = '<span style="color: #fbbf24;"><i class="fa-solid fa-circle-exclamation"></i> ' + escapeLocalAiText((data && data.error) || 'Ollama is not running on the Cortex server.') + '</span>';
            }
            return;
        }

        const res = await window.CortexLocalAI.detectModels(endpoint);
        if (res.reachable) {
            const chosen = fillLocalModelChoices(res.models, modelEl ? modelEl.value : '');
            const where = res.localhostOnly ? ' This localhost server answers only on the computer running it.' : '';
            if (res.models.length > 0) {
                statusEl.innerHTML = '<span style="color: #34d399; font-weight: 600;"><i class="fa-solid fa-circle-check"></i> Connection confirmed (' + res.latencyMs + 'ms)</span> • ' + res.models.length + ' model' + (res.models.length === 1 ? '' : 's') + ' installed. Selected <code>' + escapeLocalAiText(chosen) + '</code>.' + escapeLocalAiText(where);
            } else {
                statusEl.innerHTML = '<span style="color: #fbbf24; font-weight: 600;"><i class="fa-solid fa-circle-check"></i> Connection confirmed</span>, but no models are installed. Install <code>gpt-oss:20b</code> on that computer, then Detect &amp; Test again.' + escapeLocalAiText(where);
            }
        } else {
            statusEl.innerHTML = '<span style="color: #fbbf24;"><i class="fa-solid fa-circle-exclamation"></i> ' + escapeLocalAiText(res.hint || 'Local server unreachable.') + '</span>';
        }
    } catch (err) {
        statusEl.innerHTML = '<span style="color: #fbbf24;"><i class="fa-solid fa-circle-exclamation"></i> ' + escapeLocalAiText((err && err.message) || 'Local server unreachable.') + '</span>';
    } finally {
        if (btn) {
            btn.disabled = false;
            btn.innerHTML = origHTML;
        }
    }
}

window.syncLocalModelSelect = syncLocalModelSelect;
window.fillLocalModelChoices = fillLocalModelChoices;
window.testLocalAiGatewayNow = testLocalAiGatewayNow;

if (window.CortexTools) {
    window.CortexTools.register({
        name: 'cortex_local_ai',
        description: 'Zero-cost private localhost AI runtime connector for local model discovery and inference',
        parameters: {
            type: 'object',
            properties: {
                action: { type: 'string', enum: ['status', 'detect_models', 'configure'] },
                endpoint: { type: 'string' },
                model: { type: 'string' },
                enabled: { type: 'boolean' },
                allowOpenRouterFallback: { type: 'boolean' }
            },
            required: ['action']
        },
        execute: async (params = {}) => {
            const gateway = window.CortexLocalAI;
            if (params.action === 'status') {
                return gateway.getConfig();
            }
            if (params.action === 'detect_models') {
                return await gateway.detectModels(params.endpoint || null);
            }
            if (params.action === 'configure') {
                const next = {};
                if (typeof params.endpoint === 'string') next.endpoint = params.endpoint;
                if (typeof params.model === 'string') next.model = params.model;
                if (typeof params.enabled === 'boolean') next.enabled = params.enabled;
                if (typeof params.allowOpenRouterFallback === 'boolean') next.allowOpenRouterFallback = params.allowOpenRouterFallback;
                return gateway.saveConfig(next);
            }
            return { error: 'Unsupported action' };
        }
    });
}
