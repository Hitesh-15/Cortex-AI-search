/**
 * Cortex Stage 2 Private Workspace UI (v7.3.7)
 * Standalone modal controller for Local Vault RAG, Private Holdings & Buffett Way Advisor,
 * and Prove-It Scorecard. Communicates exclusively with cortex_server.py via CortexPrivateAssistant.
 */
(function () {
    function escapeHtml(val) {
        return String(val == null ? '' : val)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function safeUrl(raw) {
        const s = String(raw || '').trim();
        if (!s) return '';
        if (s.startsWith('/')) return s;
        try {
            const u = new URL(s, window.location.origin);
            if (u.protocol === 'http:' || u.protocol === 'https:') {
                return u.href;
            }
        } catch (e) {}
        return '';
    }

    function getClient() {
        return window.CortexPrivateAssistant || null;
    }

    function setAuthNotice(show, customMsg) {
        const el = document.getElementById('stage2AuthNotice');
        if (!el) return;
        if (show) {
            el.style.display = 'flex';
            const msgEl = document.getElementById('stage2AuthNoticeText');
            if (msgEl && customMsg) msgEl.textContent = customMsg;
        } else {
            el.style.display = 'none';
        }
    }

    async function callApi(path, options = {}) {
        const pa = getClient();
        if (!pa || !pa.backendAvailable) {
            return { ok: false, status: 503, data: { error: 'Local Cortex backend is unavailable.' } };
        }
        const { res, data } = await pa.apiFetch(path, options);
        if (res.status === 401 || res.status === 403) {
            setAuthNotice(true, (data && data.error) || 'Sign in to access your local Private Vault, Holdings, and Scorecard.');
        } else if (res.ok) {
            setAuthNotice(false);
        }
        return { ok: res.ok, status: res.status, data: data || {} };
    }

    function switchTab(tabName) {
        const valid = ['vault', 'advisor', 'watchlist', 'scorecard'].includes(tabName) ? tabName : 'vault';
        document.querySelectorAll('#privateStage2Modal .stage2-tab-btn').forEach((btn) => {
            const active = btn.getAttribute('data-stage2-tab') === valid;
            btn.classList.toggle('active', active);
            btn.style.background = active ? 'rgba(56,189,248,0.18)' : 'rgba(255,255,255,0.04)';
            btn.style.color = active ? '#38bdf8' : '#cbd5e1';
            btn.style.borderColor = active ? 'rgba(56,189,248,0.45)' : 'rgba(255,255,255,0.12)';
        });
        document.querySelectorAll('#privateStage2Modal .stage2-tab-pane').forEach((pane) => {
            pane.style.display = pane.getAttribute('data-stage2-pane') === valid ? 'block' : 'none';
        });
        if (valid === 'vault') refreshVaultStatus();
        if (valid === 'advisor') refreshAdvisorPanel();
        if (valid === 'watchlist') refreshWatchlistPanel();
        if (valid === 'scorecard') refreshScorecardPanel();
    }

    async function refreshVaultStatus() {
        const dirEl = document.getElementById('stage2VaultDir');
        const listEl = document.getElementById('stage2VaultFilesList');
        if (dirEl) dirEl.textContent = 'Loading local vault status...';
        const { ok, status, data } = await callApi('/api/vault/status');
        if (!ok) {
            if (dirEl) dirEl.textContent = status === 401 ? 'Sign in required.' : (data.error || 'Could not load Vault status.');
            if (listEl) listEl.innerHTML = '';
            return;
        }
        const files = Array.isArray(data.files) ? data.files : [];
        if (dirEl) {
            dirEl.innerHTML = `<strong>Folder:</strong> <code>${escapeHtml(data.vault_dir || '~/Documents/Cortex-Vault')}</code> &bull; <strong>Files:</strong> ${Number(data.file_count || 0)} &bull; <strong>Chunks:</strong> ${Number(data.total_chunks || 0)}`;
        }
        if (listEl) {
            if (!files.length) {
                listEl.innerHTML = '<div style="color:#94a3b8;font-size:0.84rem;">No files indexed yet. Drop .pdf, .docx, .txt, .md, .csv, or image files into your Vault folder and click Re-index.</div>';
            } else {
                listEl.innerHTML = files.map((f) => (
                    `<div style="display:flex;justify-content:space-between;align-items:center;padding:6px 10px;background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:6px;font-size:0.82rem;margin-bottom:6px;">
                        <span><i class="fa-regular fa-file-lines text-cyan"></i> <code>${escapeHtml(f.file_path)}</code></span>
                        <span style="color:#94a3b8;">${Number(f.chunk_count || 0)} chunks</span>
                    </div>`
                )).join('');
            }
        }
    }

    async function reindexVault() {
        const statusEl = document.getElementById('stage2VaultAnswer');
        if (statusEl) {
            statusEl.style.display = 'block';
            statusEl.innerHTML = '<span style="color:#38bdf8;">Indexing local Vault folder on this laptop...</span>';
        }
        const { ok, data } = await callApi('/api/vault/reindex', { method: 'POST', body: '{}' });
        if (!ok) {
            if (statusEl) statusEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'Re-index failed.')}</span>`;
            return;
        }
        if (statusEl) {
            statusEl.innerHTML = `<span style="color:#34d399;">Indexed ${Number(data.indexed_files || 0)} file(s) (${Number(data.updated_files || 0)} updated, ${Number(data.removed_files || 0)} removed) via ${escapeHtml(data.embed_backend || 'local')}.</span>`;
        }
        await refreshVaultStatus();
    }

    async function queryVault() {
        const input = document.getElementById('stage2VaultQuestion');
        const outEl = document.getElementById('stage2VaultAnswer');
        const question = (input && input.value ? input.value : '').trim();
        if (!question) {
            if (outEl) {
                outEl.style.display = 'block';
                outEl.innerHTML = '<span style="color:#fbbf24;">Enter a question to search your local Vault documents.</span>';
            }
            return;
        }
        if (outEl) {
            outEl.style.display = 'block';
            outEl.innerHTML = '<span style="color:#38bdf8;"><i class="fa-solid fa-spinner fa-spin"></i> Searching local Vault &amp; answering on Ollama ($0.00)...</span>';
        }
        const { ok, data } = await callApi('/api/vault/query', {
            method: 'POST',
            body: JSON.stringify({ question })
        });
        if (!ok) {
            if (outEl) outEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'Vault query failed.')}</span>`;
            return;
        }
        const citations = Array.isArray(data.citations) ? data.citations : [];
        const badges = citations.map((c) => (
            `<span style="display:inline-block;padding:3px 8px;margin:4px 6px 0 0;border-radius:999px;background:rgba(16,185,129,0.14);border:1px solid rgba(16,185,129,0.35);color:#34d399;font-size:0.78rem;">` +
            `[${escapeHtml(c.file)} &bull; ${escapeHtml(c.location)}]` +
            `</span>`
        )).join('');
        const modelLabel = data.model_used ? `<div style="margin-top:8px;font-size:0.76rem;color:#94a3b8;">Local model: ${escapeHtml(data.model_used)} &bull; $0.00 (Cloud Blocked)</div>` : '';
        if (outEl) {
            outEl.innerHTML =
                `<div style="color:#f8fafc;line-height:1.55;white-space:pre-wrap;">${escapeHtml(data.answer || 'No answer returned.')}</div>` +
                (badges ? `<div style="margin-top:8px;">${badges}</div>` : '') +
                modelLabel;
        }
    }

    async function refreshAdvisorPanel() {
        const holdEl = document.getElementById('stage2HoldingsList');
        const newsEl = document.getElementById('stage2MarketNewsList');
        const sugEl = document.getElementById('stage2AdvisorSuggestions');
        const [hRes, nRes, sRes] = await Promise.all([
            callApi('/api/holdings'),
            callApi('/api/advisor/news'),
            callApi('/api/advisor/suggestions')
        ]);
        if (holdEl) {
            if (!hRes.ok) {
                holdEl.innerHTML = `<div style="color:#f87171;font-size:0.84rem;">${escapeHtml(hRes.data.error || 'Sign in to view holdings.')}</div>`;
            } else {
                const items = Array.isArray(hRes.data.holdings) ? hRes.data.holdings : [];
                if (!items.length) {
                    holdEl.innerHTML = '<div style="color:#94a3b8;font-size:0.84rem;">No local holdings added yet.</div>';
                } else {
                    holdEl.innerHTML = items.map((h) => (
                        `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:8px 10px;background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:6px;margin-bottom:6px;font-size:0.82rem;">
                            <div>
                                <strong>${escapeHtml(h.symbol_or_name)}</strong>
                                <span style="color:#38bdf8;margin-left:6px;">(${escapeHtml(h.asset_type)})</span>
                                <span style="color:#cbd5e1;margin-left:8px;">Qty: ${Number(h.quantity || 0)} @ ${Number(h.cost_basis || 0)} ${escapeHtml(h.currency || 'USD')}</span>
                                ${h.account_label ? `<span style="color:#94a3b8;margin-left:6px;">[${escapeHtml(h.account_label)}]</span>` : ''}
                            </div>
                            <button type="button" class="btn-secondary" style="padding:3px 8px;font-size:0.76rem;color:#f87171;" data-action="stage2-delete-holding" data-holding-id="${escapeHtml(h.id)}">Delete</button>
                        </div>`
                    )).join('');
                }
            }
        }
        if (newsEl) {
            if (!nRes.ok) {
                newsEl.innerHTML = `<div style="color:#94a3b8;font-size:0.84rem;">${escapeHtml(nRes.data.error || 'Market news unavailable.')}</div>`;
            } else {
                const cards = Array.isArray(nRes.data.cards) ? nRes.data.cards : [];
                if (!cards.length) {
                    newsEl.innerHTML = '<div style="color:#94a3b8;font-size:0.84rem;">No public market headlines cached yet. Click Fetch Market News.</div>';
                } else {
                    newsEl.innerHTML = cards.slice(0, 6).map((c) => {
                        const url = safeUrl(c.source_url);
                        const titleHtml = url
                            ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener" style="color:#e2e8f0;text-decoration:none;">${escapeHtml(c.title)}</a>`
                            : `<span>${escapeHtml(c.title)}</span>`;
                        return (
                            `<div style="padding:7px 10px;background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:6px;margin-bottom:5px;font-size:0.81rem;">
                                <span style="display:inline-block;padding:1px 6px;border-radius:4px;background:rgba(56,189,248,0.14);color:#38bdf8;font-size:0.72rem;margin-right:6px;">${escapeHtml(c.topic || 'markets')}</span>
                                ${titleHtml}
                                <span style="color:#94a3b8;font-size:0.74rem;margin-left:6px;">(${escapeHtml(c.source_name || 'Public RSS')})</span>
                            </div>`
                        );
                    }).join('');
                }
            }
        }
        if (sugEl) {
            if (!sRes.ok) {
                sugEl.innerHTML = `<div style="color:#94a3b8;font-size:0.84rem;">${escapeHtml(sRes.data.error || 'Advisor suggestions unavailable.')}</div>`;
            } else {
                const sugs = Array.isArray(sRes.data.suggestions) ? sRes.data.suggestions : [];
                if (!sugs.length) {
                    sugEl.innerHTML = '<div style="color:#94a3b8;font-size:0.84rem;">No advisor ideas generated yet. Add a holding, fetch news, and run the Buffett Way Advisor.</div>';
                } else {
                    sugEl.innerHTML = sugs.slice(0, 8).map((s) => {
                        const cl = (s.checklist && typeof s.checklist === 'object') ? s.checklist : {};
                        const bw = (cl.buffett_way_score_and_8_tests && typeof cl.buffett_way_score_and_8_tests === 'object') ? cl.buffett_way_score_and_8_tests : {};
                        const bwScore = bw.score ? `<span style="padding:2px 7px;border-radius:999px;background:rgba(16,185,129,0.15);color:#34d399;font-size:0.75rem;margin-left:8px;">Buffett Score: ${escapeHtml(bw.score)}</span>` : '';
                        const tests = Array.isArray(bw.tests) ? bw.tests : [];
                        const testsHtml = tests.map((t) => (
                            `<li style="margin-bottom:3px;"><strong>${escapeHtml(t.name || '')}:</strong> ${escapeHtml(t.assessment || '')}</li>`
                        )).join('');
                        const linksHtml = (Array.isArray(s.source_urls) ? s.source_urls : []).map((u) => safeUrl(u)).filter(Boolean).map((u, idx) => (
                            `<a href="${escapeHtml(u)}" target="_blank" rel="noopener" style="color:#38bdf8;margin-right:8px;font-size:0.76rem;">[Source ${idx + 1}]</a>`
                        )).join('');
                        const bearHtml = cl.bear_case ? `<div style="margin-top:6px;color:#fbbf24;font-size:0.79rem;"><strong>Bear Case:</strong> ${escapeHtml(cl.bear_case)}</div>` : '';
                        const detailsHtml = (testsHtml || linksHtml)
                            ? `<details style="margin-top:6px;font-size:0.79rem;color:#cbd5e1;"><summary style="cursor:pointer;color:#38bdf8;">Buffett Way 8 Tests &amp; Evidence</summary>${testsHtml ? `<ul style="margin:6px 0 4px 16px;padding:0;">${testsHtml}</ul>` : ''}${linksHtml ? `<div style="margin-top:4px;">${linksHtml}</div>` : ''}</details>`
                            : '';
                        return (
                            `<div style="padding:10px;background:rgba(56,189,248,0.06);border:1px solid rgba(56,189,248,0.22);border-radius:8px;margin-bottom:8px;font-size:0.83rem;">
                                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
                                    <div><strong style="color:#38bdf8;">${escapeHtml(s.asset)}</strong>${bwScore}</div>
                                    <span style="color:#94a3b8;font-size:0.76rem;">${escapeHtml(String(s.created_at || '').slice(0, 16).replace('T', ' '))}</span>
                                </div>
                                <div style="color:#e2e8f0;line-height:1.45;">${escapeHtml(s.summary || '')}</div>
                                ${bearHtml}
                                ${detailsHtml}
                            </div>`
                        );
                    }).join('');
                }
            }
        }
    }

    async function addHolding() {
        const payload = {
            asset_type: (document.getElementById('stage2HoldingType') || {}).value || 'stocks',
            symbol_or_name: ((document.getElementById('stage2HoldingSymbol') || {}).value || '').trim(),
            quantity: parseFloat((document.getElementById('stage2HoldingQty') || {}).value || '0') || 0,
            cost_basis: parseFloat((document.getElementById('stage2HoldingCost') || {}).value || '0') || 0,
            account_label: ((document.getElementById('stage2HoldingAccount') || {}).value || '').trim(),
            notes: ((document.getElementById('stage2HoldingNotes') || {}).value || '').trim(),
            price_source: 'user_entered'
        };
        const statusEl = document.getElementById('stage2AdvisorStatus');
        if (!payload.symbol_or_name) {
            if (statusEl) statusEl.textContent = 'Enter a ticker or asset name.';
            return;
        }
        const { ok, data } = await callApi('/api/holdings', {
            method: 'POST',
            body: JSON.stringify(payload)
        });
        if (!ok) {
            if (statusEl) statusEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'Could not save holding.')}</span>`;
            return;
        }
        if (statusEl) statusEl.innerHTML = `<span style="color:#34d399;">Saved ${escapeHtml(payload.symbol_or_name)} locally.</span>`;
        ['stage2HoldingSymbol', 'stage2HoldingQty', 'stage2HoldingCost', 'stage2HoldingAccount', 'stage2HoldingNotes'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.value = '';
        });
        await refreshAdvisorPanel();
    }

    async function deleteHolding(holdingId) {
        if (!holdingId) return;
        await callApi(`/api/holdings/${encodeURIComponent(holdingId)}`, { method: 'DELETE' });
        await refreshAdvisorPanel();
    }

    async function fetchMarketNews() {
        const statusEl = document.getElementById('stage2AdvisorStatus');
        if (statusEl) statusEl.innerHTML = '<span style="color:#38bdf8;">Fetching public market &amp; macro RSS feeds...</span>';
        const { ok, data } = await callApi('/api/advisor/news', { method: 'POST', body: '{}' });
        if (!ok) {
            if (statusEl) statusEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'News fetch failed.')}</span>`;
            return;
        }
        if (statusEl) {
            statusEl.innerHTML = `<span style="color:#34d399;">Fetched ${Number(data.fetched_count || 0)} public market headlines cleanly.</span>`;
        }
        await refreshAdvisorPanel();
    }

    async function runAdvisor() {
        const pendingSym = ((document.getElementById('stage2HoldingSymbol') || {}).value || '').trim();
        if (pendingSym) {
            await addHolding();
        }
        const statusEl = document.getElementById('stage2AdvisorStatus');
        if (statusEl) statusEl.innerHTML = '<span style="color:#38bdf8;"><i class="fa-solid fa-spinner fa-spin"></i> Running 8-test Buffett Way checklist locally on Ollama...</span>';
        const { ok, data } = await callApi('/api/advisor/run', { method: 'POST', body: '{}' });
        if (!ok) {
            if (statusEl) statusEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'Advisor run failed.')}</span>`;
            return;
        }
        if (statusEl) {
            statusEl.innerHTML = `<span style="color:#34d399;">Generated ${Number(data.generated_count || 0)} idea(s), sent ${Number(data.alerts_sent || 0)} Discord alert(s).</span>`;
        }
        await refreshAdvisorPanel();
    }

    async function refreshScorecardPanel() {
        const statsEl = document.getElementById('stage2ScorecardStats');
        const listEl = document.getElementById('stage2ScorecardList');
        const { ok, data } = await callApi('/api/scorecard');
        if (!ok) {
            if (statsEl) statsEl.textContent = data.error || 'Sign in to view Prove-It Scorecard.';
            if (listEl) listEl.innerHTML = '';
            return;
        }
        if (statsEl) {
            statsEl.innerHTML =
                `<strong>Calls:</strong> ${Number(data.total_calls || 0)} &bull; ` +
                `<strong>Evaluations:</strong> ${Number(data.total_evaluations || 0)} &bull; ` +
                `<strong>Hit Rate:</strong> ${Number(data.hit_rate_pct || 0)}% &bull; ` +
                `<strong>Avg Alpha vs SPY:</strong> ${Number(data.avg_alpha_vs_spy_pct || 0).toFixed(2)}%`;
        }
        const entries = Array.isArray(data.entries) ? data.entries : [];
        if (listEl) {
            if (!entries.length) {
                listEl.innerHTML = '<div style="color:#94a3b8;font-size:0.84rem;">No immutable calls recorded yet.</div>';
            } else {
                listEl.innerHTML = entries.slice(0, 10).map((e) => {
                    const link = safeUrl(Array.isArray(e.source_links) ? e.source_links[0] : '');
                    const linkHtml = link ? ` <a href="${escapeHtml(link)}" target="_blank" rel="noopener" style="color:#38bdf8;">[source]</a>` : '';
                    return (
                        `<div style="padding:8px 10px;background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:6px;margin-bottom:6px;font-size:0.82rem;">
                            <div><strong>${escapeHtml(e.asset)}</strong> &bull; <span style="color:#34d399;">${escapeHtml(String(e.action || '').toUpperCase())}</span> @ ${escapeHtml(e.price_at_call)} (${escapeHtml(e.price_source)})${linkHtml}</div>
                            <div style="color:#cbd5e1;margin-top:3px;">${escapeHtml(e.reasoning || '')}</div>
                        </div>`
                    );
                }).join('');
            }
        }
    }

    async function recordScorecardCall() {
        const statusEl = document.getElementById('stage2ScorecardStatus');
        const asset = ((document.getElementById('stage2ScAsset') || {}).value || '').trim().toUpperCase();
        const action = (document.getElementById('stage2ScAction') || {}).value || 'buy';
        const priceAtCall = parseFloat((document.getElementById('stage2ScPrice') || {}).value || '0');
        const priceSource = ((document.getElementById('stage2ScPriceSource') || {}).value || 'Yahoo Finance').trim();
        const sourceLink = ((document.getElementById('stage2ScSourceLink') || {}).value || '').trim();
        const sizeRaw = ((document.getElementById('stage2ScSizeUsd') || {}).value || '').trim();
        const reasoning = ((document.getElementById('stage2ScReasoning') || {}).value || '').trim();
        const payload = {
            asset,
            action,
            price_at_call: priceAtCall,
            price_source: priceSource,
            price_timestamp: new Date().toISOString(),
            source_links: sourceLink ? [sourceLink] : [],
            reasoning
        };
        if (sizeRaw !== '' && !Number.isNaN(Number(sizeRaw))) {
            payload.position_size_usd = Number(sizeRaw);
        }
        const { ok, data } = await callApi('/api/scorecard', {
            method: 'POST',
            body: JSON.stringify(payload)
        });
        if (!ok) {
            if (statusEl) statusEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'Could not record call.')}</span>`;
            return;
        }
        if (statusEl) statusEl.innerHTML = `<span style="color:#34d399;">Recorded immutable ${escapeHtml(action.toUpperCase())} call for ${escapeHtml(asset)}.</span>`;
        ['stage2ScAsset', 'stage2ScPrice', 'stage2ScSourceLink', 'stage2ScSizeUsd', 'stage2ScReasoning'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.value = '';
        });
        await refreshScorecardPanel();
    }

    function openPrivateStage2Modal(initialTab = 'vault') {
        const modal = document.getElementById('privateStage2Modal');
        if (!modal) return;
        modal.classList.add('active');
        switchTab(initialTab);
    }

    function closePrivateStage2Modal() {
        const modal = document.getElementById('privateStage2Modal');
        if (modal) modal.classList.remove('active');
    }

    document.addEventListener('keydown', (ev) => {
        if (ev.key === 'Escape') {
            const modal = document.getElementById('privateStage2Modal');
            if (modal && modal.classList.contains('active')) {
                closePrivateStage2Modal();
            }
        }
    });

    function fmtAlpha(val) {
        if (val === null || val === undefined || Number.isNaN(Number(val))) return 'pending 30/90d';
        const n = Number(val);
        return `${n >= 0 ? '+' : ''}${n.toFixed(2)}%`;
    }

    function renderMarketsSignalsAndAttribution(sigRes) {
        const barEl = document.getElementById('stage2MarketsAttributionBar');
        const listEl = document.getElementById('stage2MarketsSignalsList');
        if (!sigRes || !sigRes.ok) {
            if (barEl) barEl.textContent = (sigRes && sigRes.data && sigRes.data.error) || 'Sign in to view signal attribution.';
            if (listEl) listEl.innerHTML = '';
            return;
        }
        const attr = sigRes.data.attribution || {};
        if (barEl) {
            barEl.innerHTML =
                `<strong>Signals:</strong> ${Number(attr.total_events || 0)} &bull; ` +
                `<strong>Rule Alpha:</strong> ${escapeHtml(fmtAlpha(attr.rule_only_avg_alpha_pct))} &bull; ` +
                `<strong>Ollama Confirm Alpha:</strong> ${escapeHtml(fmtAlpha(attr.ollama_confirm_avg_alpha_pct))} &bull; ` +
                `<strong>Useful Rate:</strong> ${attr.useful_rate_pct !== null && attr.useful_rate_pct !== undefined ? `${Number(attr.useful_rate_pct)}%` : 'unrated'} &bull; ` +
                `<span style="color:#34d399;">Cloud Spend: $${Number(attr.total_cloud_cost_usd || 0).toFixed(2)}</span>`;
        }
        if (!listEl) return;
        const signals = Array.isArray(sigRes.data.signals) ? sigRes.data.signals : [];
        if (!signals.length) {
            listEl.innerHTML = '<div style="color:#94a3b8;font-size:0.82rem;">No market trigger events recorded yet.</div>';
            return;
        }
        listEl.innerHTML = signals.map((s) => {
            const sym = String(s.ticker || '').toUpperCase();
            const eid = String(s.id || '');
            const memo = (s.memo && typeof s.memo === 'object') ? s.memo : {};
            const bwScore = (memo.buffett_way_8_tests && memo.buffett_way_8_tests.score) ? String(memo.buffett_way_8_tests.score) : 'N/A';
            const verdict = String(s.ollama_verdict || 'wait').toUpperCase();
            const verdictColor = verdict === 'CONFIRM' ? '#34d399' : (verdict === 'VETO' ? '#f87171' : '#fbbf24');
            const pxTxt = s.price_at_event !== null && s.price_at_event !== undefined ? `$${Number(s.price_at_event).toFixed(2)}` : 'N/A';
            const scenarios = (memo.scenarios && typeof memo.scenarios === 'object') ? memo.scenarios : {};
            const ctxLine = memo.plain_language_context ? `<div style="color:#94a3b8;font-size:0.78rem;margin-top:4px;">${escapeHtml(memo.plain_language_context)}</div>` : '';
            const detailsHtml = (scenarios.bull || memo.invalidation)
                ? `<details style="margin-top:6px;"><summary style="cursor:pointer;color:#38bdf8;font-size:0.76rem;">Decision Memo &amp; Scenarios (${escapeHtml(s.ollama_model || 'local')})</summary>` +
                  `<div style="margin-top:4px;font-size:0.76rem;color:#cbd5e1;line-height:1.45;">` +
                  (scenarios.bull ? `<div><strong>Bull:</strong> ${escapeHtml(scenarios.bull)}</div>` : '') +
                  (scenarios.base ? `<div><strong>Base:</strong> ${escapeHtml(scenarios.base)}</div>` : '') +
                  (scenarios.bear ? `<div><strong>Bear:</strong> ${escapeHtml(scenarios.bear)}</div>` : '') +
                  (memo.invalidation ? `<div style="color:#fbbf24;"><strong>Invalidation:</strong> ${escapeHtml(memo.invalidation)}</div>` : '') +
                  `</div></details>`
                : '';
            const act = String(s.human_action || '');
            const btnStyle = (active, color) =>
                `padding:3px 8px;font-size:0.74rem;border-radius:5px;cursor:pointer;` +
                (active
                    ? `background:${color};color:#0f172a;font-weight:700;border:1px solid ${color};`
                    : `background:rgba(255,255,255,0.05);color:#cbd5e1;border:1px solid rgba(255,255,255,0.14);`);
            const evalTxt = Array.isArray(s.evaluations) && s.evaluations.length
                ? s.evaluations.map((ev) => `${ev.horizon_days}d: ${fmtAlpha(ev.alpha_vs_spy_pct)}`).join(' | ')
                : '';
            return (
                `<div data-signal-id="${escapeHtml(eid)}" style="padding:10px 12px;background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:8px;margin-bottom:8px;font-size:0.82rem;">
                    <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:4px;">
                        <div>
                            <strong style="color:#38bdf8;">${escapeHtml(sym)}</strong>
                            <span style="margin-left:6px;padding:1px 6px;border-radius:4px;background:rgba(56,189,248,0.12);color:#7dd3fc;font-size:0.74rem;">${escapeHtml(s.rule_name || '')}</span>
                            <span style="margin-left:6px;color:${verdictColor};font-weight:600;font-size:0.76rem;">${escapeHtml(verdict)}</span>
                            <span style="margin-left:6px;color:#cbd5e1;font-size:0.76rem;">Buffett: ${escapeHtml(bwScore)}</span>
                        </div>
                        <span style="color:#94a3b8;font-size:0.74rem;">${escapeHtml(pxTxt)} &bull; ${escapeHtml(s.price_source || '')} (${escapeHtml(s.price_timestamp || '')})</span>
                    </div>
                    <div style="color:#e2e8f0;line-height:1.4;">${escapeHtml(memo.observation || s.rule_verdict || '')}</div>
                    ${ctxLine}
                    ${evalTxt ? `<div style="color:#34d399;font-size:0.74rem;margin-top:4px;">Evaluated Alpha vs SPY: ${escapeHtml(evalTxt)}</div>` : ''}
                    ${detailsHtml}
                    <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:8px;">
                        <button type="button" style="${btnStyle(act === 'monitoring' && s.useful_flag === true, '#38bdf8')}" data-action="stage2-signal-feedback" data-event-id="${escapeHtml(eid)}" data-human-action="monitoring" data-useful-flag="true">Useful</button>
                        <button type="button" style="${btnStyle(act === 'acted', '#34d399')}" data-action="stage2-signal-feedback" data-event-id="${escapeHtml(eid)}" data-human-action="acted" data-useful-flag="true">Acted</button>
                        <button type="button" style="${btnStyle(act === 'rejected_noise', '#f87171')}" data-action="stage2-signal-feedback" data-event-id="${escapeHtml(eid)}" data-human-action="rejected_noise" data-useful-flag="false">Noise</button>
                        <button type="button" class="btn-secondary" style="padding:3px 8px;font-size:0.74rem;margin-left:auto;color:#38bdf8;" data-action="stage2-open-chart" data-symbol="${escapeHtml(sym)}" data-range="1y">Chart</button>
                    </div>
                </div>`
            );
        }).join('');
    }

    async function submitSignalFeedback(eventId, humanAction, usefulFlag) {
        const fbEl = document.getElementById('stage2WatchlistFeedback');
        const { ok, data } = await callApi('/api/markets/feedback', {
            method: 'POST',
            body: JSON.stringify({
                event_id: eventId,
                human_action: humanAction,
                useful_flag: Boolean(usefulFlag)
            })
        });
        if (!ok) {
            if (fbEl) fbEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'Could not save signal feedback.')}</span>`;
            return;
        }
        if (fbEl) fbEl.innerHTML = `<span style="color:#34d399;">Saved feedback (${escapeHtml(humanAction)}) locally.</span>`;
        await refreshWatchlistPanel();
    }

    async function refreshWatchlistPanel() {
        const statusEl = document.getElementById('stage2MarketsStatus');
        const listEl = document.getElementById('stage2WatchlistItems');
        const [wRes, sRes, sigRes] = await Promise.all([
            callApi('/api/markets/watchlist'),
            callApi('/api/markets/status'),
            callApi('/api/markets/signals?limit=15')
        ]);
        if (statusEl) {
            if (!sRes.ok) {
                statusEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(sRes.data.error || 'Sign in to view Markets status.')}</span>`;
            } else {
                const enabled = Boolean(sRes.data.markets_enabled);
                const hb = sRes.data.latest_heartbeat;
                const hbTxt = hb && hb.finished_at ? `Last heartbeat: ${escapeHtml(String(hb.finished_at).slice(0, 16).replace('T', ' '))} (${escapeHtml(hb.status || '')})` : 'No scan recorded yet';
                statusEl.innerHTML =
                    `<span style="padding:2px 8px;border-radius:999px;background:${enabled ? 'rgba(16,185,129,0.15)' : 'rgba(245,158,11,0.15)'};color:${enabled ? '#34d399' : '#fbbf24'};font-weight:600;">` +
                    `${enabled ? 'MARKETS: ON' : 'MARKETS: OFF (.env)'}</span> &bull; <span style="color:#94a3b8;">${hbTxt}</span>`;
            }
        }
        if (listEl) {
            if (!wRes.ok) {
                listEl.innerHTML = `<div style="color:#f87171;font-size:0.84rem;">${escapeHtml(wRes.data.error || 'Could not load watchlist.')}</div>`;
            } else {
                const tickers = Array.isArray(wRes.data.watchlist && wRes.data.watchlist.tickers) ? wRes.data.watchlist.tickers : [];
                if (!tickers.length) {
                    listEl.innerHTML = '<div style="color:#94a3b8;font-size:0.84rem;">No tickers in watchlist yet. Add one above anytime.</div>';
                } else {
                    listEl.innerHTML = tickers.map((t) => {
                        const sym = String(t.symbol || '').toUpperCase();
                        const peers = Array.isArray(t.peers) && t.peers.length ? `Peers: ${t.peers.map((p) => escapeHtml(p)).join(', ')}` : 'No peers';
                        const earn = t.earnings_date ? ` &bull; Earnings: ${escapeHtml(t.earnings_date)}` : '';
                        const note = t.notes ? `<div style="color:#94a3b8;font-size:0.78rem;margin-top:2px;">${escapeHtml(t.notes)}</div>` : '';
                        return (
                            `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;padding:8px 10px;background:rgba(255,255,255,0.03);border:1px solid rgba(255,255,255,0.08);border-radius:6px;margin-bottom:6px;font-size:0.82rem;">
                                <div>
                                    <strong style="color:#38bdf8;">${escapeHtml(sym)}</strong>
                                    <span style="color:#cbd5e1;margin-left:8px;">${peers}${earn}</span>
                                    ${note}
                                </div>
                                <div style="display:flex;gap:6px;align-items:center;">
                                    <button type="button" class="btn-secondary" style="padding:3px 8px;font-size:0.76rem;color:#38bdf8;" data-action="stage2-open-chart" data-symbol="${escapeHtml(sym)}" data-range="1y">Chart</button>
                                    <button type="button" class="btn-secondary" style="padding:3px 8px;font-size:0.76rem;color:#f87171;" data-action="stage2-remove-watchlist" data-symbol="${escapeHtml(sym)}">Remove</button>
                                </div>
                            </div>`
                        );
                    }).join('');
                }
            }
        }
        renderMarketsSignalsAndAttribution(sigRes);
    }

    async function addWatchlistTicker() {
        const fbEl = document.getElementById('stage2WatchlistFeedback');
        const payload = {
            symbol: ((document.getElementById('stage2WlSymbol') || {}).value || '').trim().toUpperCase(),
            peers: ((document.getElementById('stage2WlPeers') || {}).value || '').trim(),
            earnings_date: ((document.getElementById('stage2WlEarnings') || {}).value || '').trim(),
            notes: ((document.getElementById('stage2WlNotes') || {}).value || '').trim()
        };
        if (!payload.symbol) {
            if (fbEl) fbEl.innerHTML = '<span style="color:#fbbf24;">Enter a ticker symbol first.</span>';
            return;
        }
        const { ok, data } = await callApi('/api/markets/watchlist', {
            method: 'POST',
            body: JSON.stringify(payload)
        });
        if (!ok) {
            if (fbEl) fbEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'Could not save ticker.')}</span>`;
            return;
        }
        if (fbEl) fbEl.innerHTML = `<span style="color:#34d399;">Saved ${escapeHtml(payload.symbol)} to local watchlist.</span>`;
        ['stage2WlSymbol', 'stage2WlPeers', 'stage2WlEarnings', 'stage2WlNotes'].forEach((id) => {
            const el = document.getElementById(id);
            if (el) el.value = '';
        });
        await refreshWatchlistPanel();
    }

    async function removeWatchlistTicker(symbol) {
        if (!symbol) return;
        const fbEl = document.getElementById('stage2WatchlistFeedback');
        const { ok, data } = await callApi(`/api/markets/watchlist/${encodeURIComponent(symbol)}`, { method: 'DELETE' });
        if (!ok) {
            if (fbEl) fbEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'Could not remove ticker.')}</span>`;
            return;
        }
        if (fbEl) fbEl.innerHTML = `<span style="color:#34d399;">Removed ${escapeHtml(symbol)} from watchlist.</span>`;
        await refreshWatchlistPanel();
    }

    async function runMarketsScanNow() {
        const fbEl = document.getElementById('stage2WatchlistFeedback');
        if (fbEl) fbEl.innerHTML = '<span style="color:#38bdf8;"><i class="fa-solid fa-spinner fa-spin"></i> Running Markets scan ($0.00)...</span>';
        const { ok, data } = await callApi('/api/markets/run', {
            method: 'POST',
            body: JSON.stringify({ job: 'intraday_scan', force: true })
        });
        if (!ok) {
            if (fbEl) fbEl.innerHTML = `<span style="color:#f87171;">${escapeHtml(data.error || 'Scan did not run (check MARKETS_ENABLED=true in .env).')}</span>`;
            return;
        }
        if (fbEl) fbEl.innerHTML = `<span style="color:#34d399;">${escapeHtml(data.summary || 'Scan complete.')}</span>`;
        await refreshWatchlistPanel();
    }

    let activeChartSymbol = '';
    let activeChartInstance = null;
    let lwChartsPromise = null;

    function ensureLightweightCharts() {
        if (window.LightweightCharts && typeof window.LightweightCharts.createChart === 'function') {
            return Promise.resolve(true);
        }
        if (lwChartsPromise) return lwChartsPromise;
        lwChartsPromise = new Promise((resolve) => {
            const script = document.createElement('script');
            script.src = 'https://cdn.jsdelivr.net/npm/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js';
            script.async = true;
            const timer = setTimeout(() => resolve(false), 6000);
            script.onload = () => {
                clearTimeout(timer);
                resolve(Boolean(window.LightweightCharts && typeof window.LightweightCharts.createChart === 'function'));
            };
            script.onerror = () => {
                clearTimeout(timer);
                resolve(false);
            };
            document.head.appendChild(script);
        });
        return lwChartsPromise;
    }

    function renderFallbackCanvasChart(container, data) {
        const bars = Array.isArray(data.bars) ? data.bars : [];
        if (!bars.length) {
            container.innerHTML = '<div style="padding:24px;text-align:center;color:#94a3b8;font-size:0.82rem;">No price history returned for this symbol.</div>';
            return;
        }
        container.innerHTML = '';
        const canvas = document.createElement('canvas');
        const w = Math.max(320, container.clientWidth || 640);
        const h = 250;
        canvas.width = w;
        canvas.height = h;
        canvas.style.width = '100%';
        canvas.style.height = `${h}px`;
        container.appendChild(canvas);
        const ctx = canvas.getContext('2d');
        if (!ctx) return;

        const closes = bars.map((b) => Number(b.close)).filter((v) => Number.isFinite(v));
        const ov = data.overlays || {};
        const vals = closes.concat(
            (ov.bb_upper || []).map((p) => Number(p.value)),
            (ov.bb_lower || []).map((p) => Number(p.value))
        ).filter((v) => Number.isFinite(v));
        const minV = Math.min(...vals);
        const maxV = Math.max(...vals);
        const span = Math.max(0.01, maxV - minV);
        const padL = 52;
        const padR = 14;
        const padT = 14;
        const padB = 22;
        const plotW = Math.max(10, w - padL - padR);
        const plotH = Math.max(10, h - padT - padB);
        const idxByDate = {};
        bars.forEach((b, i) => { idxByDate[String(b.date || '').slice(0, 10)] = i; });
        const xAt = (i) => padL + (bars.length <= 1 ? 0 : (i / (bars.length - 1)) * plotW);
        const yAt = (v) => padT + (1 - (v - minV) / span) * plotH;

        ctx.fillStyle = '#0f172a';
        ctx.fillRect(0, 0, w, h);
        ctx.strokeStyle = 'rgba(148,163,184,0.18)';
        ctx.lineWidth = 1;
        for (let g = 0; g <= 3; g++) {
            const yy = padT + (g / 3) * plotH;
            ctx.beginPath();
            ctx.moveTo(padL, yy);
            ctx.lineTo(w - padR, yy);
            ctx.stroke();
            const labelV = maxV - (g / 3) * span;
            ctx.fillStyle = '#94a3b8';
            ctx.font = '11px sans-serif';
            ctx.fillText(`$${labelV.toFixed(0)}`, 4, yy + 4);
        }

        function drawSeries(pts, color, dash = []) {
            if (!Array.isArray(pts) || pts.length < 2) return;
            ctx.save();
            ctx.strokeStyle = color;
            ctx.lineWidth = 1.4;
            ctx.setLineDash(dash);
            ctx.beginPath();
            let started = false;
            pts.forEach((pt) => {
                const i = idxByDate[String(pt.time || '').slice(0, 10)];
                if (i === undefined || !Number.isFinite(Number(pt.value))) return;
                const x = xAt(i);
                const y = yAt(Number(pt.value));
                if (!started) { ctx.moveTo(x, y); started = true; } else { ctx.lineTo(x, y); }
            });
            ctx.stroke();
            ctx.restore();
        }

        drawSeries(ov.bb_upper, 'rgba(148,163,184,0.45)', [3, 3]);
        drawSeries(ov.bb_lower, 'rgba(148,163,184,0.45)', [3, 3]);
        drawSeries(ov.sma200, '#fbbf24');
        drawSeries(ov.sma50, '#38bdf8');
        drawSeries(bars.map((b) => ({ time: b.date, value: b.close })), '#e2e8f0');

        (data.markers || []).forEach((m) => {
            const i = idxByDate[String(m.time || '').slice(0, 10)];
            if (i === undefined) return;
            const px = Number(m.price_at_event || bars[i].close);
            ctx.beginPath();
            ctx.arc(xAt(i), yAt(px), 4.5, 0, Math.PI * 2);
            ctx.fillStyle = m.ollama_verdict === 'veto' ? '#f87171' : '#34d399';
            ctx.fill();
        });
        ctx.fillStyle = '#94a3b8';
        ctx.font = '10px sans-serif';
        ctx.fillText(String(bars[0].date || '').slice(0, 10), padL, h - 5);
        ctx.fillText(String(bars[bars.length - 1].date || '').slice(0, 10), Math.max(padL + 60, w - padR - 64), h - 5);
    }

    async function openMarketChart(symbol, rangeStr = '1y') {
        const sym = (symbol || activeChartSymbol || '').trim().toUpperCase();
        if (!sym) return;
        activeChartSymbol = sym;
        const box = document.getElementById('stage2MarketsChartBox');
        const titleEl = document.getElementById('stage2MarketsChartTitle');
        const statusEl = document.getElementById('stage2MarketsChartStatus');
        const canvasEl = document.getElementById('stage2MarketsChartCanvas');
        if (box) box.style.display = 'block';
        if (titleEl) titleEl.textContent = `${sym} (${rangeStr.toUpperCase()})`;
        if (statusEl) statusEl.textContent = 'Loading EoD bars & overlays ($0.00)...';
        document.querySelectorAll('.stage2-chart-range').forEach((b) => {
            b.style.borderColor = (b.getAttribute('data-range') === rangeStr) ? '#38bdf8' : '';
        });

        const [chartRes, hasLw] = await Promise.all([
            callApi(`/api/markets/chart?symbol=${encodeURIComponent(sym)}&range=${encodeURIComponent(rangeStr)}`),
            ensureLightweightCharts()
        ]);
        if (!chartRes.ok || !canvasEl) {
            if (statusEl) statusEl.innerHTML = `<span style="color:#f87171;">${escapeHtml((chartRes.data && chartRes.data.error) || 'Failed to load chart.')}</span>`;
            return;
        }
        const payload = chartRes.data;
        const meta = payload.price_meta || {};
        if (statusEl) {
            const px = meta.latest_close !== null && meta.latest_close !== undefined ? `$${Number(meta.latest_close).toFixed(2)}` : 'N/A';
            statusEl.textContent = `Latest: ${px} (${meta.price_source || 'EoD'}, as of ${meta.price_timestamp || 'N/A'}, bars: ${Number(meta.bar_count || 0)})`;
        }
        if (activeChartInstance && typeof activeChartInstance.remove === 'function') {
            try { activeChartInstance.remove(); } catch (_) {}
            activeChartInstance = null;
        }
        const bars = Array.isArray(payload.bars) ? payload.bars : [];
        if (!hasLw || !bars.length || !window.LightweightCharts) {
            renderFallbackCanvasChart(canvasEl, payload);
            return;
        }
        canvasEl.innerHTML = '';
        const chart = window.LightweightCharts.createChart(canvasEl, {
            width: Math.max(300, canvasEl.clientWidth || 640),
            height: 256,
            layout: { background: { color: '#0f172a' }, textColor: '#cbd5e1' },
            grid: { vertLines: { color: 'rgba(148,163,184,0.12)' }, horzLines: { color: 'rgba(148,163,184,0.12)' } },
            timeScale: { borderColor: 'rgba(148,163,184,0.2)' },
            rightPriceScale: { borderColor: 'rgba(148,163,184,0.2)' }
        });
        activeChartInstance = chart;
        const candles = chart.addCandlestickSeries({
            upColor: '#34d399',
            downColor: '#f87171',
            borderVisible: false,
            wickUpColor: '#34d399',
            wickDownColor: '#f87171'
        });
        candles.setData(bars.map((b) => ({
            time: String(b.date || '').slice(0, 10),
            open: Number(b.open),
            high: Number(b.high),
            low: Number(b.low),
            close: Number(b.close)
        })));
        const ov = payload.overlays || {};
        if (Array.isArray(ov.sma50) && ov.sma50.length) {
            chart.addLineSeries({ color: '#38bdf8', lineWidth: 1.5, priceLineVisible: false }).setData(ov.sma50);
        }
        if (Array.isArray(ov.sma200) && ov.sma200.length) {
            chart.addLineSeries({ color: '#fbbf24', lineWidth: 1.5, priceLineVisible: false }).setData(ov.sma200);
        }
        if (Array.isArray(ov.bb_upper) && ov.bb_upper.length) {
            chart.addLineSeries({ color: 'rgba(148,163,184,0.5)', lineWidth: 1, lineStyle: 2, priceLineVisible: false }).setData(ov.bb_upper);
            chart.addLineSeries({ color: 'rgba(148,163,184,0.5)', lineWidth: 1, lineStyle: 2, priceLineVisible: false }).setData(ov.bb_lower || []);
        }
        if (Array.isArray(payload.markers) && payload.markers.length && typeof candles.setMarkers === 'function') {
            candles.setMarkers(payload.markers.map((m) => ({
                time: String(m.time || '').slice(0, 10),
                position: m.ollama_verdict === 'veto' ? 'aboveBar' : 'belowBar',
                color: m.ollama_verdict === 'veto' ? '#f87171' : '#34d399',
                shape: 'circle',
                text: String(m.rule_name || 'sig').slice(0, 12)
            })));
        }
        chart.timeScale().fitContent();
    }

    function closeMarketChart() {
        const box = document.getElementById('stage2MarketsChartBox');
        if (box) box.style.display = 'none';
        if (activeChartInstance && typeof activeChartInstance.remove === 'function') {
            try { activeChartInstance.remove(); } catch (_) {}
            activeChartInstance = null;
        }
    }

    window.CortexStage2UI = {
        switchTab,
        refreshVaultStatus,
        reindexVault,
        queryVault,
        refreshAdvisorPanel,
        addHolding,
        deleteHolding,
        fetchMarketNews,
        runAdvisor,
        refreshWatchlistPanel,
        addWatchlistTicker,
        removeWatchlistTicker,
        runMarketsScanNow,
        submitSignalFeedback,
        openMarketChart,
        closeMarketChart,
        refreshScorecardPanel,
        recordScorecardCall,
        open: openPrivateStage2Modal,
        close: closePrivateStage2Modal
    };
    window.openPrivateStage2Modal = openPrivateStage2Modal;
    window.closePrivateStage2Modal = closePrivateStage2Modal;
})();
