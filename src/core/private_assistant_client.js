/**
 * Cortex Private Personal Assistant Client (v7.3.0)
 * Connects the browser UI to the local Python SQLite/Ollama backend (cortex_server.py).
 */
(function () {
    class CortexPrivateAssistantClient {
        constructor() {
            this.backendAvailable = Boolean(
                typeof document !== 'undefined' && document.querySelector('meta[name="cortex-backend"]')
            );
            this.openRouterConfiguredInEnv = false;
            this.cloudCallsEnabled = false;
            this.ollamaReachable = false;
            this.ollamaSelectedModel = '';
            this.serverConfig = null;
            if (this.backendAvailable && typeof fetch === 'function') {
                this.loadServerConfig();
            }
            if (typeof window !== 'undefined' && typeof window.syncSidebarFooterForHost === 'function') {
                window.syncSidebarFooterForHost();
            }
        }

        async loadServerConfig() {
            if (!this.backendAvailable || typeof fetch !== 'function') return null;
            try {
                const res = await fetch('/api/config', { cache: 'no-store' });
                if (res.ok) {
                    const cfg = await res.json().catch(() => null);
                    if (cfg && cfg.ok) {
                        this.serverConfig = cfg;
                        this.cloudCallsEnabled = Boolean(cfg.cloud_calls_enabled);
                        this.openRouterConfiguredInEnv = Boolean(cfg.openrouter_configured);
                        if (window.CortexBrowserSpendGuard && typeof window.CortexBrowserSpendGuard.setServerConfig === 'function') {
                            window.CortexBrowserSpendGuard.setServerConfig(cfg);
                        }
                        if (typeof window.syncSidebarFooterForHost === 'function') {
                            window.syncSidebarFooterForHost();
                        }
                        if (typeof window.updateGatewayStatusBadge === 'function') {
                            window.updateGatewayStatusBadge();
                        }
                        return cfg;
                    }
                }
            } catch (e) {}
            try {
                const r = await fetch('/health?format=json', { cache: 'no-store' });
                const h = r.ok ? await r.json() : null;
                if (h && h.components && h.components.openrouter) {
                    const orComp = h.components.openrouter;
                    this.openRouterConfiguredInEnv = Boolean(orComp.configured_in_env);
                    this.cloudCallsEnabled = Boolean(orComp.cloud_calls_enabled);
                    if (window.CortexBrowserSpendGuard && typeof window.CortexBrowserSpendGuard.setServerConfig === 'function') {
                        window.CortexBrowserSpendGuard.setServerConfig(orComp);
                    }
                }
            } catch (e) {}
            return null;
        }

        async headers(extra = {}) {
            const h = { 'Content-Type': 'application/json', ...extra };
            if (window.CortexFirebaseSync && typeof window.CortexFirebaseSync.getIdToken === 'function') {
                const token = await window.CortexFirebaseSync.getIdToken();
                if (token) {
                    h.Authorization = `Bearer ${token}`;
                }
            }
            return h;
        }

        async apiFetch(path, options = {}) {
            const hdrs = await this.headers(options.headers || {});
            const res = await fetch(path, { credentials: 'same-origin', ...options, headers: hdrs });
            const data = await res.json().catch(() => ({}));
            return { res, data };
        }

        async saveThread(thread) {
            if (!thread || !thread.id) return null;
            try {
                const { res, data } = await this.apiFetch('/api/threads', {
                    method: 'POST',
                    body: JSON.stringify({
                        id: thread.id,
                        title: thread.title || 'Research Thread',
                        focusMode: thread.focusMode || 'web',
                        messages: thread.steps || thread.messages || []
                    })
                });
                return res.ok ? data.thread : null;
            } catch (e) {
                return null;
            }
        }

        async deleteThread(threadId) {
            try {
                await this.apiFetch(`/api/threads/${encodeURIComponent(threadId)}`, { method: 'DELETE' });
            } catch (e) {}
        }

        async saveNote(title, content, tags = [], id = null) {
            const { res, data } = await this.apiFetch('/api/notes', {
                method: 'POST',
                body: JSON.stringify({ id, title, content, tags })
            });
            return { ok: res.ok, ...data };
        }

        async exportMyData() {
            try {
                const { res, data } = await this.apiFetch('/api/data/export');
                if (!res.ok) {
                    throw new Error(data.error || 'Could not export local data.');
                }
                const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = `cortex-personal-export-${new Date().toISOString().slice(0, 10)}.json`;
                document.body.appendChild(a);
                a.click();
                a.remove();
                URL.revokeObjectURL(url);
                if (typeof window.showToast === 'function') {
                    window.showToast('Exported all your local data to JSON.', 'success');
                }
                return data;
            } catch (err) {
                if (typeof window.showToast === 'function') {
                    window.showToast(err.message || 'Export failed (is cortex_server.py running?)', 'error');
                }
                return null;
            }
        }

        async deleteAllMyData() {
            const confirmed = typeof window.confirm === 'function'
                ? window.confirm('Permanently delete ALL your local threads, notes, email summaries, settings, and vault index on this laptop?')
                : true;
            if (!confirmed) return null;
            try {
                const { res, data } = await this.apiFetch('/api/data/all', { method: 'DELETE' });
                if (!res.ok) {
                    throw new Error(data.error || 'Failed to delete local data.');
                }
                localStorage.removeItem('ambu_threads');
                if (window.appState) {
                    window.appState.threads = [];
                    window.appState.activeThreadId = null;
                }
                if (typeof window.renderThreadHistory === 'function') window.renderThreadHistory();
                if (typeof window.resetToNewSearch === 'function') window.resetToNewSearch();
                if (typeof window.showToast === 'function') {
                    window.showToast('All your mutable personal data has been deleted locally.', 'info');
                }
                return data;
            } catch (err) {
                if (typeof window.showToast === 'function') {
                    window.showToast(err.message || 'Delete failed (is cortex_server.py running?)', 'error');
                }
                return null;
            }
        }

        async loadInstalledModels() {
            try {
                const { res, data } = await this.apiFetch('/api/models');
                if (res.ok && Array.isArray(data.models) && typeof window.fillLocalModelChoices === 'function') {
                    window.fillLocalModelChoices(data.models, data.selected_model || '');
                }
                return data;
            } catch (e) {
                return { ok: false, models: [], error: 'Assistant backend unreachable.' };
            }
        }

        async syncSessionCookie() {
            if (!this.backendAvailable) return null;
            try {
                const { res, data } = await this.apiFetch('/api/auth/session', {
                    method: 'POST',
                    body: JSON.stringify({})
                });
                return res.ok ? data : null;
            } catch (e) {
                return null;
            }
        }

        async clearServerSession() {
            if (!this.backendAvailable) return;
            try {
                await fetch('/api/auth/logout', {
                    method: 'POST',
                    credentials: 'same-origin',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({})
                });
            } catch (e) {}
        }

        async onSignedIn(user) {
            await this.syncSessionCookie();
            await this.loadInstalledModels();
            await this.checkOnboarding();
            return user;
        }

        async checkOnboarding() {
            try {
                const { res, data } = await this.apiFetch('/api/onboarding/status');
                if (res.ok && data.ok && data.onboarded === false) {
                    const greetEl = document.getElementById('onboardingGreeting');
                    const capEl = document.getElementById('onboardingCapabilities');
                    const modal = document.getElementById('onboardingModal');
                    if (greetEl && data.greeting) greetEl.textContent = data.greeting;
                    if (capEl && Array.isArray(data.capabilities)) {
                        capEl.textContent = '';
                        data.capabilities.forEach((c) => {
                            const li = document.createElement('li');
                            li.textContent = String(c == null ? '' : c);
                            capEl.appendChild(li);
                        });
                    }
                    if (modal) modal.classList.add('active');
                }
            } catch (e) {}
        }

        closeOnboarding() {
            const modal = document.getElementById('onboardingModal');
            if (modal) modal.classList.remove('active');
        }

        async completeOnboarding() {
            try {
                await this.apiFetch('/api/onboarding/complete', { method: 'POST', body: '{}' });
            } catch (e) {}
            this.closeOnboarding();
            if (typeof window.showToast === 'function') {
                window.showToast('Onboarding completed!', 'success');
            }
        }

        async connectGmailReadonly() {
            const { res, data } = await this.apiFetch('/api/gmail/auth-url');
            if (res.ok && data.auth_url) {
                window.open(data.auth_url, '_blank', 'noopener');
            } else if (typeof window.showToast === 'function') {
                window.showToast(data.error || 'Configure GMAIL_CLIENT_ID in .env first.', 'info');
            }
        }

        async testDiscordAlert() {
            const { res, data } = await this.apiFetch('/api/alerts/test', { method: 'POST', body: '{}' });
            if (res.status === 401) {
                if (typeof window.showToast === 'function') {
                    window.showToast('Sign in to your Cortex Account on this URL first to send a test alert.', 'info');
                }
                if (typeof window.closeSettingsModal === 'function') window.closeSettingsModal();
                if (typeof window.openAuthModal === 'function') window.openAuthModal();
                return;
            }
            if (typeof window.showToast === 'function') {
                window.showToast(res.ok ? 'Discord test alert sent!' : (data.error || 'Discord webhook missing.'), res.ok ? 'success' : 'error');
            }
        }

        async askLocalOllama(prompt, systemPrompt = '', dataScope = 'public', onStatus = null) {
            if (!this.backendAvailable) {
                return { success: false, authRequired: false, error: 'Backend unavailable.' };
            }
            try {
                const { res, data } = await this.apiFetch('/api/assistant/chat', {
                    method: 'POST',
                    body: JSON.stringify({
                        prompt,
                        system_prompt: systemPrompt,
                        data_scope: dataScope,
                        wait_seconds: 2.0
                    })
                });
                if (res.status === 401 || res.status === 403) {
                    return {
                        success: false,
                        authRequired: true,
                        status: res.status,
                        error: data.error || 'Sign-in required.'
                    };
                }
                if (data.status === 'completed' && data.text) {
                    return { success: true, text: data.text, modelUsed: data.model_used || 'gpt-oss:20b' };
                }
                if ((data.status === 'queued' || data.status === 'running') && data.job_id) {
                    if (typeof onStatus === 'function' && data.message) onStatus(data.message);
                    const deadline = Date.now() + 90000;
                    while (Date.now() < deadline) {
                        await new Promise((r) => setTimeout(r, 900));
                        const { res: pRes, data: poll } = await this.apiFetch(`/api/assistant/queue-status/${encodeURIComponent(data.job_id)}`);
                        if (pRes.status === 401 || pRes.status === 403) {
                            return { success: false, authRequired: true, status: pRes.status, error: poll.error || 'Sign-in required.' };
                        }
                        if (!pRes.ok && poll.status !== 'queued' && poll.status !== 'running') {
                            return { success: false, authRequired: false, error: poll.error || 'Local Ollama failed.' };
                        }
                        if (typeof onStatus === 'function') {
                            const statusText = poll.status === 'queued'
                                ? (poll.message || 'Queued behind another local Ollama request...')
                                : (poll.message || 'Synthesizing on local Ollama (gpt-oss:20b on CPU)...');
                            onStatus(statusText);
                        }
                        if (poll.status === 'completed' && poll.text) {
                            return { success: true, text: poll.text, modelUsed: poll.model_used || 'gpt-oss:20b' };
                        }
                        if (poll.status === 'failed') {
                            return { success: false, authRequired: false, error: poll.error || 'Local Ollama failed.' };
                        }
                    }
                    return { success: false, authRequired: false, error: 'Local Ollama request timed out after 90s.' };
                }
                return { success: false, authRequired: false, error: data.error || 'Local Ollama did not respond.' };
            } catch (e) {
                return { success: false, authRequired: false, error: (e && e.message) || 'Backend request failed.' };
            }
        }

        async askPublicOpenRouter(prompt, systemPrompt = '', model = '') {
            if (!this.backendAvailable) {
                return { success: false, authRequired: false, error: 'Backend unavailable.' };
            }
            try {
                const { res, data } = await this.apiFetch('/api/public/chat', {
                    method: 'POST',
                    body: JSON.stringify({
                        prompt,
                        system_prompt: systemPrompt,
                        data_scope: 'public',
                        model
                    })
                });
                if (res.status === 401 || res.status === 403) {
                    return {
                        success: false,
                        authRequired: true,
                        status: res.status,
                        error: data.error || 'Sign-in required.'
                    };
                }
                if (res.ok && data.ok && data.text) {
                    return {
                        success: true,
                        text: data.text,
                        modelUsed: data.model_used || 'openrouter/auto',
                        citations: Array.isArray(data.citations) ? data.citations : [],
                        webSearchUsed: Boolean(data.web_search_used),
                        estimatedCostUsd: Number(data.estimated_cost_usd || 0),
                        promptTokens: Number(data.prompt_tokens || 0),
                        completionTokens: Number(data.completion_tokens || 0),
                        totalTokens: Number(data.total_tokens || 0)
                    };
                }
                return { success: false, authRequired: false, error: data.error || 'OpenRouter request failed.' };
            } catch (e) {
                return { success: false, authRequired: false, error: (e && e.message) || 'Backend request failed.' };
            }
        }

        async getActionLogs(limit = 50) {
            const { res, data } = await this.apiFetch(`/api/logs?limit=${encodeURIComponent(limit)}`);
            return res.ok ? (data.logs || []) : [];
        }

        async askActionLog(question) {
            const { res, data } = await this.apiFetch('/api/logs/ask', {
                method: 'POST',
                body: JSON.stringify({ question })
            });
            return res.ok ? data : { ok: false, answer: data.error || 'Could not query action log.' };
        }

        async loadCostSummary() {
            try {
                const { res, data } = await this.apiFetch('/api/costs/summary');
                const el = document.getElementById('openRouterBudgetSummaryText');
                if (el && res.ok && data) {
                    const mtd = Number(data.month_to_date_usd || 0).toFixed(2);
                    const bud = Number(data.budget_usd || 10).toFixed(2);
                    el.textContent = data.warning
                        ? `⚠️ ${data.warning}`
                        : (data.configured
                            ? `OpenRouter MTD: $${mtd} / $${bud} budget (Public tasks only; Personal stays $0.00 local)`
                            : (this.ollamaReachable
                                ? `Running on local Ollama ($0.00/mo) • OpenRouter budget cap: $${bud}`
                                : `Local-first mode ($0.00/mo) • OpenRouter budget cap: $${bud}`));
                }
                return data;
            } catch (e) {
                return null;
            }
        }

        async hydrateSettingsModal() {
            if (!this.backendAvailable) return;
            try {
                const healthRes = await fetch('/health?format=json', { cache: 'no-store' });
                if (!healthRes.ok) return;
                const health = await healthRes.json().catch(() => null);
                if (!health || !health.components) return;
                this.backendAvailable = true;

                const comp = health.components;
                const discordInput = document.getElementById('discordWebhookInput');
                const discordHelp = document.getElementById('discordWebhookHelpText');
                if (comp.discord && comp.discord.configured_in_env) {
                    if (discordInput && !discordInput.value.trim()) {
                        discordInput.placeholder = 'Configured via server .env (optional per-user override)';
                    }
                    if (discordHelp) {
                        discordHelp.style.color = '#34d399';
                        discordHelp.textContent = '✓ Configured via server .env — leave blank above unless setting a per-user override.';
                    }
                }

                const apiStatus = document.getElementById('apiKeyStatusMessage');
                this.openRouterConfiguredInEnv = Boolean(comp.openrouter && comp.openrouter.configured_in_env);
                this.cloudCallsEnabled = Boolean(comp.openrouter && comp.openrouter.cloud_calls_enabled);
                if (comp.openrouter && window.CortexBrowserSpendGuard && typeof window.CortexBrowserSpendGuard.setServerConfig === 'function') {
                    window.CortexBrowserSpendGuard.setServerConfig(comp.openrouter);
                }
                if (this.openRouterConfiguredInEnv && apiStatus) {
                    if (this.cloudCallsEnabled) {
                        apiStatus.style.color = '#34d399';
                        apiStatus.textContent = '✓ OpenRouter Server Key Ready (personal data stays 100% local).';
                    } else {
                        apiStatus.style.color = '#fbbf24';
                        apiStatus.textContent = '⚠ Key found, cloud calls switched off (CLOUD_CALLS_ENABLED=false).';
                    }
                }

                if (comp.ollama && comp.ollama.status === 'ok') {
                    const models = Array.isArray(comp.ollama.installed_models) ? comp.ollama.installed_models : [];
                    const selected = comp.ollama.selected_model || models[0] || '';
                    this.ollamaReachable = models.length > 0;
                    this.ollamaSelectedModel = selected;
                    if (window.CortexLocalAI && typeof window.CortexLocalAI.markOllamaVerified === 'function') {
                        window.CortexLocalAI.markOllamaVerified(this.ollamaReachable, selected);
                    }
                    if (models.length && typeof window.fillLocalModelChoices === 'function') {
                        window.fillLocalModelChoices(models, selected);
                    }
                    const lToggle = document.getElementById('localAiEnabledToggle');
                    const lCfg = window.CortexLocalAI && typeof window.CortexLocalAI.getConfig === 'function'
                        ? window.CortexLocalAI.getConfig()
                        : null;
                    if (lToggle && (!lCfg || !lCfg.model)) {
                        lToggle.checked = true;
                    }
                    const localStatus = document.getElementById('localAiStatusMessage');
                    if (localStatus && selected) {
                        localStatus.style.color = '#34d399';
                        localStatus.textContent = `✓ Connected via local server (${selected}) — personal data never leaves this device.`;
                    }
                }

                await this.loadCostSummary();
            } catch (e) {}
        }
    }

    window.CortexPrivateAssistant = new CortexPrivateAssistantClient();
})();
