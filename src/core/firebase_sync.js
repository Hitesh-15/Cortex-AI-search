/**
 * Cortex Firebase Auth-Only Identity Provider (v7.3.0)
 * -------------------------------------------------------------------------
 * - Firebase is used STRICTLY for sign-in & ID tokens (getIdToken()).
 * - ZERO personal content (threads, notes, keys, emails) is written to
 *   Firestore or any cloud database. All personal data lives in local SQLite.
 */
(function () {
    const STORAGE_CONFIG_KEY = 'cortex_firebase_config_v1';
    const FB_VERSION = '11.0.2';

    class CortexFirebaseAuthOnlyEngine {
        constructor() {
            this.app = null;
            this.auth = null;
            this.sdk = null;
            this.user = null;
            this.isInitialized = false;
            this.syncedThreadCount = 0;
            this.lastSyncIso = null;

            this.importConfigFromUrlHash();
            window.addEventListener('hashchange', () => this.importConfigFromUrlHash());

            if (document.readyState === 'loading') {
                document.addEventListener('DOMContentLoaded', () => this.autoBootIfConfigured());
            } else {
                setTimeout(() => this.autoBootIfConfigured(), 150);
            }
        }

        getConfig() {
            try {
                const stored = localStorage.getItem(STORAGE_CONFIG_KEY);
                if (stored) {
                    const parsed = JSON.parse(stored);
                    if (parsed && parsed.apiKey && parsed.projectId) return parsed;
                }
            } catch (e) {}
            if (window.CORTEX_FIREBASE_CONFIG && window.CORTEX_FIREBASE_CONFIG.apiKey && window.CORTEX_FIREBASE_CONFIG.projectId) {
                return window.CORTEX_FIREBASE_CONFIG;
            }
            return null;
        }

        saveConfigFromInput() {
            const rawEl = document.getElementById('firebaseConfigInput');
            if (!rawEl) return;
            const raw = (rawEl.value || '').trim();
            if (!raw) {
                this.showStatus('Paste your Firebase Web Config JSON object first.', 'error');
                return;
            }
            try {
                let parsed = null;
                const hashIdx = raw.indexOf('#fbcfg=');
                if (hashIdx !== -1) {
                    const b64 = raw.substring(hashIdx + 7).trim();
                    parsed = JSON.parse(decodeURIComponent(atob(b64)));
                } else {
                    const jsonCandidate = raw
                        .replace(/^(?:const|let|var)\s+\w+\s*=\s*/, '')
                        .replace(/;\s*$/, '')
                        .replace(/([{,]\s*)([a-zA-Z0-9_]+)\s*:/g, '$1"$2":')
                        .replace(/'/g, '"')
                        .replace(/,\s*}/g, '}');
                    parsed = JSON.parse(jsonCandidate);
                }
                if (!parsed || !parsed.apiKey || !parsed.projectId || !parsed.authDomain) {
                    throw new Error('Config must include apiKey, authDomain, and projectId.');
                }
                localStorage.setItem(STORAGE_CONFIG_KEY, JSON.stringify(parsed));
                if (window.CortexPrivateAssistant && window.CortexPrivateAssistant.backendAvailable) {
                    fetch('/api/auth/firebase-config', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ config: parsed })
                    }).catch(() => {});
                }
                this.showStatus(`Firebase Auth "${parsed.projectId}" saved. Sign in above (local SQLite stores your data).`, 'success');
                this.ensureInitialized().then(() => this.updateUI());
            } catch (err) {
                this.showStatus(`Invalid Firebase config: ${err.message}`, 'error');
            }
        }

        async clearSavedConfig() {
            await this.signOut(false).catch(() => {});
            localStorage.removeItem(STORAGE_CONFIG_KEY);
            localStorage.removeItem('cortex_firebase_enabled');
            if (window.CortexPrivateAssistant && window.CortexPrivateAssistant.backendAvailable) {
                await fetch('/api/auth/firebase-config', {
                    method: 'DELETE',
                    credentials: 'same-origin'
                }).catch(() => {});
            }
            const cfgInput = document.getElementById('firebaseConfigInput');
            if (cfgInput) cfgInput.value = '';
            const emailInput = document.getElementById('firebaseEmailInput');
            if (emailInput) emailInput.value = '';
            const passInput = document.getElementById('firebasePasswordInput');
            if (passInput) passInput.value = '';
            const qrWrap = document.getElementById('firebasePhoneQrWrap');
            if (qrWrap) qrWrap.style.display = 'none';
            const statusEl = document.getElementById('firebaseSyncStatusMsg');
            if (statusEl) {
                statusEl.textContent = '';
                statusEl.style.display = 'none';
            }
            this.app = null;
            this.auth = null;
            this.isInitialized = false;
            this.user = null;
            this.updateUI();
            if (typeof window.closeAuthModal === 'function') window.closeAuthModal();
            if (typeof window.showToast === 'function') {
                window.showToast('Disconnected and cleared Firebase config.', 'info');
            }
        }

        async autoBootIfConfigured() {
            this.importConfigFromUrlHash();
            let cfg = this.getConfig();
            if (!cfg && window.CortexPrivateAssistant && window.CortexPrivateAssistant.backendAvailable) {
                try {
                    const res = await fetch('/api/auth/firebase-config', { cache: 'no-store' });
                    if (res.ok) {
                        const data = await res.json().catch(() => null);
                        if (data && data.configured && data.config && data.config.apiKey && data.config.projectId) {
                            localStorage.setItem(STORAGE_CONFIG_KEY, JSON.stringify(data.config));
                            cfg = data.config;
                        }
                    }
                } catch (e) {}
            }
            this.updateUI();
            if (!cfg) return;
            if (localStorage.getItem('cortex_firebase_enabled') === 'true') {
                await this.ensureInitialized().catch(() => {});
                this.updateUI();
            }
        }

        importConfigFromUrlHash() {
            try {
                if (!window.location.hash || !window.location.hash.startsWith('#fbcfg=')) return false;
                const rawB64 = window.location.hash.substring(7);
                const decoded = decodeURIComponent(atob(rawB64));
                const parsed = JSON.parse(decoded);
                if (parsed && parsed.apiKey && parsed.projectId && parsed.authDomain) {
                    localStorage.setItem(STORAGE_CONFIG_KEY, JSON.stringify(parsed));
                    if (window.history && window.history.replaceState) {
                        window.history.replaceState(null, '', window.location.pathname + window.location.search);
                    }
                    setTimeout(() => {
                        if (typeof window.showToast === 'function') {
                            window.showToast(`Firebase Auth "${parsed.projectId}" imported! Tap Sign in with Google.`, 'success');
                        }
                        if (typeof window.openAuthModal === 'function' && typeof window.switchAuthTab === 'function') {
                            window.openAuthModal();
                            window.switchAuthTab('cloudSync');
                        }
                    }, 400);
                    return true;
                }
            } catch (e) {}
            return false;
        }

        getPhoneSetupUrl() {
            const cfg = this.getConfig();
            if (!cfg) return null;
            const b64 = btoa(encodeURIComponent(JSON.stringify(cfg)));
            const base = `${window.location.origin}${window.location.pathname}`;
            return `${base}#fbcfg=${b64}`;
        }

        togglePhoneQr() {
            const wrap = document.getElementById('firebasePhoneQrWrap');
            const qrTarget = document.getElementById('firebasePhoneQrCanvas');
            if (!wrap || !qrTarget) return;
            const cfg = this.getConfig();
            if (!cfg) {
                this.showStatus('Save your Firebase Config on this device first, then scan the QR on your phone.', 'error');
                return;
            }
            if (wrap.style.display === 'block') {
                wrap.style.display = 'none';
                return;
            }
            const url = this.getPhoneSetupUrl();
            qrTarget.innerHTML = '';
            const drawPhoneQr = () => {
                if (typeof window.QRCode === 'function') {
                    new window.QRCode(qrTarget, {
                        text: url,
                        width: 170,
                        height: 170,
                        colorDark: '#030712',
                        colorLight: '#ffffff',
                        correctLevel: window.QRCode.CorrectLevel.M
                    });
                }
            };
            if (typeof window.QRCode === 'function') {
                drawPhoneQr();
            } else if (window.CortexVendorLoader && typeof window.CortexVendorLoader.loadQRCode === 'function') {
                window.CortexVendorLoader.loadQRCode().then(drawPhoneQr).catch(() => {});
            }
            wrap.style.display = 'block';
        }

        copyPhoneSetupLink() {
            const url = this.getPhoneSetupUrl();
            if (!url) {
                this.showStatus('Save your Firebase Config on this device first.', 'error');
                return;
            }
            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(url).then(() => {
                    if (typeof window.showToast === 'function') {
                        window.showToast('Phone setup link copied!', 'success');
                    }
                }).catch(() => {});
            }
        }

        async ensureInitialized() {
            if (this.isInitialized && this.auth) return true;
            const cfg = this.getConfig();
            if (!cfg) {
                throw new Error('Firebase project is not configured yet. Expand "Configure Firebase Project" below.');
            }

            if (!this.sdk) {
                // Auth ONLY — never load Firestore SDK
                const [appMod, authMod] = await Promise.all([
                    import(`https://www.gstatic.com/firebasejs/${FB_VERSION}/firebase-app.js`),
                    import(`https://www.gstatic.com/firebasejs/${FB_VERSION}/firebase-auth.js`)
                ]);
                this.sdk = { appMod, authMod };
            }

            const { appMod, authMod } = this.sdk;
            const existing = appMod.getApps();
            this.app = existing.length > 0 ? existing[0] : appMod.initializeApp(cfg);
            this.auth = authMod.getAuth(this.app);
            this.isInitialized = true;

            let handledInitialAuthPrompt = false;
            authMod.onAuthStateChanged(this.auth, async (user) => {
                this.user = user || null;
                if (user) {
                    localStorage.setItem('cortex_firebase_enabled', 'true');
                    if (window.CortexPrivateAssistant && typeof window.CortexPrivateAssistant.onSignedIn === 'function') {
                        await window.CortexPrivateAssistant.onSignedIn(user).catch(() => {});
                    }
                    const nextPath = this.getSafeNextPath();
                    if (nextPath) {
                        window.location.assign(nextPath);
                        return;
                    }
                } else if (!handledInitialAuthPrompt && this.getSafeNextPath()) {
                    handledInitialAuthPrompt = true;
                    if (typeof window.openAuthModal === 'function') {
                        window.openAuthModal();
                    }
                }
                handledInitialAuthPrompt = true;
                this.updateUI();
            });

            return true;
        }

        getSafeNextPath() {
            try {
                const nextRaw = new URLSearchParams(window.location.search || '').get('next') || '';
                const cleaned = nextRaw.trim();
                if (/^\/(?:items\/[A-Za-z0-9_\-]+|scorecard)$/.test(cleaned)) {
                    return cleaned;
                }
            } catch (e) {}
            return '';
        }

        isSignedIn() {
            return Boolean(this.user && this.user.uid);
        }

        async getIdToken(forceRefresh = false) {
            if (!this.user || typeof this.user.getIdToken !== 'function') return '';
            try {
                return await this.user.getIdToken(forceRefresh);
            } catch (e) {
                return '';
            }
        }

        async signInWithGoogle() {
            try {
                await this.ensureInitialized();
                const { authMod } = this.sdk;
                const provider = new authMod.GoogleAuthProvider();
                let cred = null;
                try {
                    cred = await authMod.signInWithPopup(this.auth, provider);
                } catch (popErr) {
                    if (popErr && (popErr.code === 'auth/popup-blocked' || popErr.code === 'auth/operation-not-supported-in-environment')) {
                        await authMod.signInWithRedirect(this.auth, provider);
                        return;
                    }
                    throw popErr;
                }
                if (cred && cred.user) {
                    this.user = cred.user;
                    localStorage.setItem('cortex_firebase_enabled', 'true');
                    if (window.CortexPrivateAssistant && typeof window.CortexPrivateAssistant.syncSessionCookie === 'function') {
                        await window.CortexPrivateAssistant.syncSessionCookie();
                    }
                    this.updateUI();
                    const nextPath = this.getSafeNextPath();
                    if (nextPath) {
                        window.location.assign(nextPath);
                        return;
                    }
                }
                if (typeof window.showToast === 'function') {
                    window.showToast('Signed in via Firebase Auth • Data stored locally in SQLite', 'success');
                }
                await this.pushAllLocalThreads();
            } catch (err) {
                this.showStatus(err.message || 'Google Sign-In failed.', 'error');
            }
        }

        async signInWithEmail(isSignUp = false) {
            const emailEl = document.getElementById('firebaseEmailInput');
            const passEl = document.getElementById('firebasePasswordInput');
            const email = (emailEl?.value || '').trim();
            const password = (passEl?.value || '').trim();
            if (!email || password.length < 6) {
                this.showStatus('Enter a valid email and password (6+ characters).', 'error');
                return;
            }
            try {
                await this.ensureInitialized();
                const { authMod } = this.sdk;
                const cred = isSignUp
                    ? await authMod.createUserWithEmailAndPassword(this.auth, email, password)
                    : await authMod.signInWithEmailAndPassword(this.auth, email, password);
                if (cred && cred.user) {
                    this.user = cred.user;
                    localStorage.setItem('cortex_firebase_enabled', 'true');
                    if (window.CortexPrivateAssistant && typeof window.CortexPrivateAssistant.syncSessionCookie === 'function') {
                        await window.CortexPrivateAssistant.syncSessionCookie();
                    }
                    this.updateUI();
                    const nextPath = this.getSafeNextPath();
                    if (nextPath) {
                        window.location.assign(nextPath);
                        return;
                    }
                }
                if (typeof window.showToast === 'function') {
                    window.showToast('Signed in via Firebase Auth • Local SQLite active', 'success');
                }
                await this.pushAllLocalThreads();
            } catch (err) {
                this.showStatus(err.message || 'Email authentication failed.', 'error');
            }
        }

        async signOut(cleanLocalDevice = false) {
            localStorage.removeItem('cortex_firebase_enabled');
            if (window.CortexPrivateAssistant && typeof window.CortexPrivateAssistant.clearServerSession === 'function') {
                await window.CortexPrivateAssistant.clearServerSession();
            }
            if (this.auth && this.sdk?.authMod) {
                await this.sdk.authMod.signOut(this.auth);
            }
            this.user = null;

            if (cleanLocalDevice) {
                if (typeof window.purgeBrowserOpenRouterKeys === 'function') {
                    window.purgeBrowserOpenRouterKeys();
                }
                const keysToPurge = [
                    'ambu_threads', 'ambu_discord_webhook', 'cortex_library_memos',
                    'cortex_bot_config', 'cortex_local_ai_config'
                ];
                keysToPurge.forEach((k) => {
                    localStorage.removeItem(k);
                    sessionStorage.removeItem(k);
                });
                if (window.CortexAuthVault?.logout) window.CortexAuthVault.logout();
                if (window.appState) {
                    window.appState.threads = [];
                    window.appState.activeThreadId = null;
                }
                if (typeof window.renderThreadHistory === 'function') window.renderThreadHistory();
                if (typeof window.resetToNewSearch === 'function') window.resetToNewSearch();
            }

            this.updateUI();
            if (typeof window.showToast === 'function') {
                window.showToast(cleanLocalDevice ? 'Signed out and cleared browser cache.' : 'Signed out.', 'info');
            }
        }

        async syncThread(thread) {
            if (!thread || !thread.id) return;
            if (window.CortexOwnerBackend && typeof window.CortexOwnerBackend.scheduleSync === 'function' && window.CortexOwnerBackend.baseUrl()) {
                window.CortexOwnerBackend.scheduleSync();
                this.lastSyncIso = new Date().toISOString();
                this.updateUI();
            }
        }

        async pushAllLocalThreads() {
            const threads = (window.appState && Array.isArray(window.appState.threads)) ? window.appState.threads : [];
            const valid = threads.filter((t) => t && t.id && Array.isArray(t.steps) && t.steps.length > 0).slice(0, 50);
            for (const t of valid) {
                await this.syncThread(t);
            }
            this.syncedThreadCount = valid.length;
            this.lastSyncIso = new Date().toISOString();
            this.updateUI();
        }

        async deleteThread(threadId) {
            if (!threadId) return;
            if (window.CortexPrivateAssistant && typeof window.CortexPrivateAssistant.deleteThread === 'function') {
                await window.CortexPrivateAssistant.deleteThread(threadId);
            }
        }

        async syncWorkspaceProfile() {
            // Intentionally no cloud/Firestore write. Local SQLite settings endpoint handles persistence.
            this.lastSyncIso = new Date().toISOString();
            this.updateUI();
        }

        async syncAllNow() {
            await this.pushAllLocalThreads();
            if (typeof window.showToast === 'function') {
                window.showToast('Saved locally to SQLite (Firebase used for Sign-In only).', 'success');
            }
        }

        showStatus(msg, type = 'info') {
            const el = document.getElementById('firebaseSyncStatusMsg');
            if (!el) return;
            const colors = { success: '#34d399', error: '#f87171', info: '#38bdf8' };
            el.style.display = 'block';
            el.style.color = colors[type] || '#94a3b8';
            el.textContent = msg;
        }

        updateUI() {
            const cfg = this.getConfig();
            const signedOutBox = document.getElementById('firebaseSignedOutView');
            const signedInBox = document.getElementById('firebaseSignedInView');
            const userEmailEl = document.getElementById('firebaseUserEmail');
            const syncMetaEl = document.getElementById('firebaseSyncMeta');
            const badgeEl = document.getElementById('firebaseProjectBadge');
            const summaryEl = document.getElementById('firebaseConfigSummary');
            const helperEl = document.getElementById('firebaseConfigHelperText');
            const cfgInput = document.getElementById('firebaseConfigInput');

            if (badgeEl) {
                badgeEl.textContent = cfg ? `Project: ${cfg.projectId} • Local SQLite` : 'Not configured yet';
            }

            if (cfg && cfg.projectId) {
                if (summaryEl) {
                    summaryEl.textContent = `✓ Firebase Config Saved (${cfg.projectId}) — Click to Replace or Pair Phone`;
                    summaryEl.style.color = '#34d399';
                }
                if (helperEl) {
                    helperEl.textContent = `✓ Connected to Firebase project "${cfg.projectId}" (saved in this browser and your local server — no need to paste again unless replacing it).`;
                    helperEl.style.color = '#34d399';
                }
                if (cfgInput) {
                    cfgInput.placeholder = `Already connected to "${cfg.projectId}" — leave blank unless replacing with a new Firebase Web Config JSON`;
                }
            } else {
                if (summaryEl) {
                    summaryEl.textContent = 'Configure Firebase Project (Paste Web Config)';
                    summaryEl.style.color = '#38bdf8';
                }
                if (helperEl) {
                    helperEl.textContent = 'Empty until you paste a config. It is stored locally. Nothing here is a server or admin credential.';
                    helperEl.style.color = '#94a3b8';
                }
                if (cfgInput) {
                    cfgInput.placeholder = '{"apiKey":"AIza...","authDomain":"your-app.firebaseapp.com","projectId":"your-app","appId":"1:..."}';
                }
            }

            if (this.isSignedIn()) {
                if (signedOutBox) signedOutBox.style.display = 'none';
                if (signedInBox) signedInBox.style.display = 'block';
                if (userEmailEl) userEmailEl.textContent = this.user.email || this.user.displayName || this.user.uid;
                if (syncMetaEl) {
                    const syncTime = this.lastSyncIso ? new Date(this.lastSyncIso).toLocaleTimeString() : 'Active';
                    syncMetaEl.textContent = `Auth-only sign-in • Data stored locally (${syncTime})`;
                }
            } else {
                if (signedOutBox) signedOutBox.style.display = 'block';
                if (signedInBox) signedInBox.style.display = 'none';
            }

            if (window.CortexAuthVault && typeof window.CortexAuthVault.updateAuthUI === 'function') {
                window.CortexAuthVault.updateAuthUI();
            }
        }
    }

    window.CortexFirebaseSync = new CortexFirebaseAuthOnlyEngine();
})();
