/**
 * Cortex UI Delegated Event Router (CSP script-src 'self' compliant — zero inline scripts/eval)
 * Routes click, change, submit, keydown, mousedown, and drag/drop events via data-* attributes.
 */
(function (root) {
    "use strict";
    if (!root || !root.document || root.__cortexUiDelegationInitialized) return;
    root.__cortexUiDelegationInitialized = true;

    const doc = root.document;

    function callGlobal(name) {
        const fn = root[name];
        if (typeof fn === "function") {
            return fn.apply(root, Array.prototype.slice.call(arguments, 1));
        }
        return undefined;
    }

    function callPath(objName, methodName) {
        const obj = root[objName];
        if (obj && typeof obj[methodName] === "function") {
            return obj[methodName].apply(obj, Array.prototype.slice.call(arguments, 2));
        }
        return undefined;
    }

    const CLICK_ACTIONS = {
        "new-search": () => callGlobal("resetToNewSearch"),
        "select-desk": (el) => callGlobal("selectResearchDesk", el.dataset.desk || "web"),
        "open-stage2": () => callGlobal("openPrivateStage2Modal"),
        "close-stage2": () => callGlobal("closePrivateStage2Modal"),
        "open-stage2-auth": () => {
            callGlobal("closePrivateStage2Modal");
            callGlobal("openAuthModal");
        },
        "stage2-switch-tab": (el) => callPath("CortexStage2UI", "switchTab", el.dataset.tab || "vault"),
        "stage2-reindex-vault": () => callPath("CortexStage2UI", "reindexVault"),
        "stage2-query-vault": () => callPath("CortexStage2UI", "queryVault"),
        "stage2-add-holding": () => callPath("CortexStage2UI", "addHolding"),
        "stage2-delete-holding": (el) => callPath("CortexStage2UI", "deleteHolding", el.dataset.holdingId || ""),
        "stage2-fetch-market-news": () => callPath("CortexStage2UI", "fetchMarketNews"),
        "stage2-run-advisor": () => callPath("CortexStage2UI", "runAdvisor"),
        "stage2-run-markets-scan": () => callPath("CortexStage2UI", "runMarketsScanNow"),
        "stage2-add-watchlist": () => callPath("CortexStage2UI", "addWatchlistTicker"),
        "stage2-remove-watchlist": (el) => callPath("CortexStage2UI", "removeWatchlistTicker", el.dataset.symbol || ""),
        "stage2-open-chart": (el) => callPath("CortexStage2UI", "openMarketChart", el.dataset.symbol || null, el.dataset.range || "1y"),
        "stage2-close-chart": () => callPath("CortexStage2UI", "closeMarketChart"),
        "stage2-signal-feedback": (el) => callPath(
            "CortexStage2UI",
            "submitSignalFeedback",
            el.dataset.eventId || "",
            el.dataset.humanAction || "monitoring",
            el.dataset.usefulFlag === "true"
        ),
        "stage2-record-scorecard": () => callPath("CortexStage2UI", "recordScorecardCall"),

        "open-bot": () => callGlobal("openAutonomousBotModal"),
        "close-bot": () => callGlobal("closeAutonomousBotModal"),
        "bot-switch-tab": (el) => callGlobal("switchBotTab", el.dataset.tab || "watchlist"),
        "bot-toggle-status": () => callGlobal("toggleAutonomousBotStatus"),
        "run-bot-cycle": (el) => {
            const tid = el.dataset.topicId || "";
            if (tid) callGlobal("runBotImmediateCycle", tid);
            else callGlobal("runBotImmediateCycle");
        },
        "bot-digest": () => {
            callGlobal("closeAutonomousBotModal");
            callGlobal("generateExecutiveMorningDigest");
        },
        "test-bot-discord": () => callGlobal("testBotDiscordWebhook"),
        "add-bot-topic": () => callGlobal("addCustomBotTopic"),
        "remove-bot-topic": (el) => callGlobal("removeBotTopic", el.dataset.topicId || ""),
        "export-bot-briefs": () => callGlobal("exportAllBotBriefsJSON"),
        "clear-bot-briefs": () => callGlobal("clearAllBotBriefs"),
        "copy-bot-brief": (el) => callGlobal("copyBotBriefMarkdown", el.dataset.briefId || "", el),
        "download-bot-brief": (el) => callGlobal("downloadBotBriefMarkdown", el.dataset.briefId || ""),
        "open-bot-brief": (el) => callGlobal("sendBotBriefToWorkspace", el.dataset.briefId || ""),
        "delete-bot-brief": (el) => callGlobal("deleteBotBrief", el.dataset.briefId || ""),
        "run-smart-money-radar": () => callGlobal("runLiveSmartMoneyRadarUI"),
        "lookup-sec-edgar": () => callGlobal("lookupSecEdgarFilingsUI"),
        "quick-edgar-lookup": (el) => callGlobal("quickEdgarLookup", el.dataset.ticker || ""),
        "filter-smart-money": (el) => callGlobal("filterSmartMoneyDirectory", el.dataset.category || "all", el),
        "monitor-smart-money": (el) => callGlobal("monitorSmartMoneySite", Number(el.dataset.siteId)),
        "research-smart-money": (el) => callGlobal("researchSmartMoneySite", Number(el.dataset.siteId)),
        "clear-smart-money-output": () => {
            const out = doc.getElementById("smartMoneyDynamicOutput");
            if (out) out.innerHTML = "";
        },
        "clear-bot-logs": () => callGlobal("clearBotLogs"),

        "daily-digest": () => callGlobal("generateExecutiveMorningDigest"),
        "open-library": () => callGlobal("openLibraryModal"),
        "close-library": () => callGlobal("closeLibraryModal"),
        "export-workspace-json": () => callGlobal("exportWorkspaceJSON"),
        "filter-library": (el) => callGlobal("filterLibraryMemos", el.dataset.tag || "all", el),
        "clear-library-memos": () => callGlobal("clearAllSavedLibraryMemos"),
        "open-saved-memo": (el) => callGlobal("executeSearch", el.dataset.query || ""),
        "delete-saved-memo": (el) => callGlobal("deleteSavedMemo", el.dataset.memoId || ""),

        "open-settings": () => callGlobal("openSettingsModal"),
        "close-settings": () => callGlobal("closeSettingsModal"),
        "settings-open-auth": () => {
            callGlobal("closeSettingsModal");
            callGlobal("openAuthModal");
        },
        "save-owner-backend": () => callGlobal("saveOwnerBackendUrlFromSettings"),
        "clear-owner-backend": () => callGlobal("clearOwnerBackendUrlFromSettings"),
        "export-local-threads": () => callGlobal("exportLocalThreads"),
        "test-discord-webhook": () => callGlobal("testDiscordWebhook"),
        "test-local-gateway": () => callGlobal("testLocalAiGatewayNow"),

        "clear-workspace-history": () => callGlobal("clearWorkspaceHistory"),
        "dashboard-view": () => callGlobal("switchToDashboardView"),
        "sync-telemetry-clock": () => callGlobal("syncLiveTelemetryClock"),
        "open-release-notes": () => callGlobal("openReleaseNotesModal"),
        "close-release-notes": () => callGlobal("closeReleaseNotesModal"),

        "open-auth": () => callGlobal("openAuthModal"),
        "close-auth": () => callGlobal("closeAuthModal"),
        "switch-auth-tab": (el) => callGlobal("switchAuthTab", el.dataset.tab || "unlock"),
        "toggle-auth-password": (el) => callGlobal("toggleAuthPasswordVisibility", el.dataset.inputId || "authUnlockPassword", el.dataset.iconId || "authUnlockEyeIcon"),
        "copy-vault-sync-link": () => callGlobal("copyVaultSyncLink"),
        "firebase-signin-google": () => callPath("CortexFirebaseSync", "signInWithGoogle"),
        "firebase-signin-email": (el) => callPath("CortexFirebaseSync", "signInWithEmail", el.dataset.createAccount === "true"),
        "firebase-sync-now": () => callPath("CortexFirebaseSync", "syncAllNow"),
        "private-export-data": () => callPath("CortexPrivateAssistant", "exportMyData"),
        "private-delete-data": () => callPath("CortexPrivateAssistant", "deleteAllMyData"),
        "firebase-signout": (el) => callPath("CortexFirebaseSync", "signOut", el.dataset.unlink === "true"),
        "firebase-save-config": () => callPath("CortexFirebaseSync", "saveConfigFromInput"),
        "firebase-toggle-qr": () => callPath("CortexFirebaseSync", "togglePhoneQr"),
        "firebase-copy-phone-link": () => callPath("CortexFirebaseSync", "copyPhoneSetupLink"),
        "firebase-clear-config": () => callPath("CortexFirebaseSync", "clearSavedConfig"),
        "auth-logout": () => callGlobal("handleAuthLogout"),

        "private-close-onboarding": () => callPath("CortexPrivateAssistant", "closeOnboarding"),
        "private-connect-gmail": () => callPath("CortexPrivateAssistant", "connectGmailReadonly"),
        "private-test-discord": () => callPath("CortexPrivateAssistant", "testDiscordAlert"),
        "private-complete-onboarding": () => callPath("CortexPrivateAssistant", "completeOnboarding"),

        "open-at-picker": () => callGlobal("openAtMentionPicker"),
        "sync-models": () => callGlobal("fetchLatestModelsAuto", true),
        "select-frontier-model": (el) => callGlobal("selectFrontierModelPill", el.dataset.modelId || ""),
        "choose-at": (el) => callGlobal("applyChosenMentionTag", el.dataset.tag || ""),
        "choose-slash": (el) => callGlobal("applyChosenSlashCommand", el.dataset.cmd || ""),
        "refresh-trending": () => callGlobal("refreshLiveTrendingCards", true),
        "search-query": (el) => callGlobal("executeSearch", el.dataset.query || ""),
        "search-card": (el) => {
            const promptEl = el.querySelector(".card-prompt");
            const query = el.dataset.query || (promptEl ? promptEl.textContent : "");
            if (query) callGlobal("executeSearch", query);
        },
        "followup-search": (el) => callGlobal("executeSearch", el.dataset.followupQuery || "", true),
        "desk-search": (el) => {
            callGlobal("selectResearchDesk", el.dataset.desk || "web");
            callGlobal("executeSearch", el.dataset.query || "");
        },
        "open-smart-money-digest": () => {
            callGlobal("openAutonomousBotModal");
            callGlobal("switchBotTab", "smartmoney");
            callGlobal("runLiveSmartMoneyRadarUI");
        },
        "trigger-doc-upload": () => {
            const inp = doc.getElementById("docFileInput");
            if (inp) inp.click();
        },
        "remove-attached-file": (el) => callGlobal("removeAttachedFile", Number(el.dataset.fileIdx)),
        "execute-comparison": () => callGlobal("executeComparisonSearch"),
        "cancel-comparison": () => callGlobal("toggleComparisonMode", false),
        "open-cookie-settings": () => callGlobal("openCookieSettings"),
        "cookie-consent": (el) => callGlobal("handleCookieConsent", el.dataset.consent || "all"),
        "focus-search": () => callGlobal("focusSearchInput"),

        "toggle-sources": (el) => callGlobal("toggleSourcesDrawer", el.dataset.stepId || ""),
        "toggle-workflow": (el) => callGlobal("toggleWorkflowDetails", el.dataset.stepId || ""),
        "switch-compare-tab": (el) => callGlobal("switchCompareTab", el.dataset.stepId || "", el.dataset.tab || "both"),
        "switch-parallel-tab": (el) => callGlobal("switchParallelTab", el.dataset.stepId || "", el.dataset.tab || "split"),
        "stop-thread-watchdog": (el) => callGlobal("stopThreadWatchdog", el.dataset.threadId || ""),
        "copy-memo": (el) => callGlobal("copyMemoContent", el),
        "save-memo": (el) => callGlobal("saveCurrentMemoToLibrary", el),
        "toggle-audio": (el) => callGlobal("toggleAudioBriefing", el),
        "toggle-export-menu": (el, e) => callGlobal("toggleMemoExportMenu", el, e),
        "export-slides": (el) => {
            callGlobal("closeAllMemoExportMenus");
            callGlobal("generateSlideDeckFromMemo", el);
        },
        "export-docx": (el) => {
            callGlobal("closeAllMemoExportMenus");
            callGlobal("generateDocumentFromMemo", el);
        },
        "export-md": (el) => {
            callGlobal("closeAllMemoExportMenus");
            callGlobal("exportMemoMarkdown", el);
        },
        "export-print": (el) => {
            callGlobal("closeAllMemoExportMenus");
            callGlobal("printExecutiveMemo", el);
        },

        "compute-switch-tab": (el) => callPath("CortexComputeStudio", "switchTab", el.dataset.stepId || "", el.dataset.tab || "report"),
        "compute-download-pptx": (el) => callPath("CortexComputeStudio", "downloadPptx", el.dataset.deckId || ""),
        "compute-download-docx": (el) => callPath("CortexComputeStudio", "downloadDocx", el.dataset.stepId || ""),
        "compute-toggle-fullscreen": (el) => callPath("CortexComputeStudio", "toggleFullscreen", el.dataset.deckId || ""),
        "compute-nav-slide": (el) => callPath("CortexComputeStudio", "navSlide", el.dataset.deckId || "", Number(el.dataset.slideDelta || 0)),
        "compute-go-slide": (el) => callPath("CortexComputeStudio", "goToSlide", el.dataset.deckId || "", Number(el.dataset.slideIdx || 0)),

        "digest-accordion": (el) => callGlobal("toggleDigestAccordion", el.dataset.targetId || "", el),

        "delete-thread": (el, e) => {
            if (e && typeof e.stopPropagation === "function") e.stopPropagation();
            callGlobal("deleteThread", el.dataset.threadId || "");
        },
        "switch-thread": (el) => callGlobal("switchThread", el.dataset.threadId || ""),

        "audio-pause-toggle": (el) => callGlobal("toggleAudioPlaybackPause", el),
        "audio-speed": (el) => callGlobal("setAudioPlaybackSpeed", el, Number(el.dataset.speed || 1)),
        "audio-stop": () => callGlobal("stopAudioPlayback"),
    };

    const BACKDROP_CLOSE = {
        "auth": () => callGlobal("closeAuthModal"),
        "settings": () => callGlobal("closeSettingsModal"),
        "library": () => callGlobal("closeLibraryModal"),
        "bot": () => callGlobal("closeAutonomousBotModal"),
        "release-notes": () => callGlobal("closeReleaseNotesModal"),
        "private-onboarding": () => callPath("CortexPrivateAssistant", "closeOnboarding"),
        "private-stage2": () => callGlobal("closePrivateStage2Modal"),
    };

    doc.addEventListener("click", (e) => {
        const target = e && e.target;
        if (!target || typeof target.closest !== "function") return;
        const actionEl = target.closest("[data-action]");
        if (actionEl) {
            const actionName = actionEl.getAttribute("data-action");
            const handler = CLICK_ACTIONS[actionName];
            if (handler) {
                handler(actionEl, e);
            }
            return;
        }
        const backdropName = target.getAttribute && target.getAttribute("data-backdrop-close");
        if (backdropName && BACKDROP_CLOSE[backdropName]) {
            BACKDROP_CLOSE[backdropName]();
        }
    });

    doc.addEventListener("change", (e) => {
        const target = e && e.target;
        if (!target || typeof target.closest !== "function") return;
        const el = target.closest("[data-change-action]");
        if (!el) return;
        const action = el.getAttribute("data-change-action");
        if (action === "upload-doc-file") callGlobal("handleDocFileUpload", e);
        else if (action === "import-workspace-json") callGlobal("importWorkspaceJSON", e);
        else if (action === "bot-interval") callGlobal("changeBotInterval", el.value);
        else if (action === "bot-discord-webhook") callGlobal("saveBotDiscordWebhook", el.value);
        else if (action === "bot-dedupe-toggle") callGlobal("toggleBotDedupeMemory", Boolean(el.checked));
        else if (action === "bot-monitor-type") callGlobal("handleBotMonitorTypeChange", el.value);
        else if (action === "toggle-bot-topic") callGlobal("toggleBotTopicEnabled", el.dataset.topicId || "", Boolean(el.checked));
    });

    doc.addEventListener("submit", (e) => {
        const target = e && e.target;
        if (!target || typeof target.closest !== "function") return;
        const el = target.closest("[data-submit-action]");
        if (!el) return;
        const action = el.getAttribute("data-submit-action");
        if (action === "auth-unlock") callGlobal("handleAuthUnlockSubmit", e);
        else if (action === "auth-setup") callGlobal("handleAuthSetupSubmit", e);
    });

    doc.addEventListener("keydown", (e) => {
        const target = e && e.target;
        if (!target || typeof target.closest !== "function") return;
        const el = target.closest("[data-keydown-action]");
        if (!el) return;
        const action = el.getAttribute("data-keydown-action");
        if (action === "sync-clock-key" && (e.key === "Enter" || e.key === " ")) {
            e.preventDefault();
            callGlobal("syncLiveTelemetryClock");
        } else if (action === "stage2-query-vault-enter" && e.key === "Enter") {
            callPath("CortexStage2UI", "queryVault");
        }
    });

    doc.addEventListener("mousedown", (e) => {
        const target = e && e.target;
        if (!target || typeof target.closest !== "function") return;
        const el = target.closest("[data-mousedown-action]");
        if (!el) return;
        const action = el.getAttribute("data-mousedown-action");
        if (action === "choose-at") {
            e.preventDefault();
            callGlobal("applyChosenMentionTag", el.dataset.tag || "");
        } else if (action === "choose-slash") {
            e.preventDefault();
            callGlobal("applyChosenSlashCommand", el.dataset.cmd || "");
        }
    });

    doc.addEventListener("dragover", (e) => {
        const el = e && e.target && typeof e.target.closest === "function" && e.target.closest("[data-drag-action='search-dropzone']");
        if (el) callGlobal("handleSearchDragOver", e);
    });
    doc.addEventListener("dragleave", (e) => {
        const el = e && e.target && typeof e.target.closest === "function" && e.target.closest("[data-drag-action='search-dropzone']");
        if (el) callGlobal("handleSearchDragLeave", e);
    });
    doc.addEventListener("drop", (e) => {
        const el = e && e.target && typeof e.target.closest === "function" && e.target.closest("[data-drag-action='search-dropzone']");
        if (el) callGlobal("handleSearchDrop", e);
    });
})(typeof window !== "undefined" ? window : globalThis);
