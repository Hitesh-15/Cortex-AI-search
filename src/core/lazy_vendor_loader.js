/**
 * Lazy, SRI-verified loader for heavy third-party browser libraries.
 * Keeps initial page load lean while preserving ordered execution of first-party scripts.
 */
(function (global) {
    "use strict";

    const PPTX_URL = "https://cdn.jsdelivr.net/npm/pptxgenjs@3.12.0/dist/pptxgen.bundle.js";
    const PPTX_SRI = "sha384-Cck14aA9cifjYolcnjebXRfWGkz5ltHMBiG4px/j8GS+xQcb7OhNQWZYyWjQ+UwQ";

    const QRCODE_URL = "https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js";
    const QRCODE_SRI = "sha384-3zSEDfvllQohrq0PHL1fOXJuC/jSOO34H46t6UQfobFOmxE5BpjjaIJY5F2/bMnU";

    const inFlight = Object.create(null);

    function loadScriptOnce(url, integrity) {
        if (!url || !/^https:\/\//i.test(url)) {
            return Promise.reject(new Error("Vendor script URL must use HTTPS."));
        }
        if (inFlight[url]) {
            return inFlight[url];
        }
        const promise = new Promise((resolve, reject) => {
            if (typeof document === "undefined" || !document.head) {
                reject(new Error("Document head unavailable."));
                return;
            }
            const existing = document.querySelector(`script[src="${url}"]`);
            if (existing && existing.dataset && existing.dataset.loaded === "true") {
                resolve();
                return;
            }
            const script = document.createElement("script");
            script.src = url;
            script.async = true;
            if (integrity) {
                script.integrity = integrity;
                script.crossOrigin = "anonymous";
                script.referrerPolicy = "no-referrer";
            }
            script.addEventListener("load", () => {
                script.dataset.loaded = "true";
                resolve();
            });
            script.addEventListener("error", () => {
                delete inFlight[url];
                reject(new Error(`Failed to load vendor script: ${url}`));
            });
            document.head.appendChild(script);
        });
        inFlight[url] = promise;
        return promise;
    }

    function loadPptxGenJS() {
        if (typeof global.PptxGenJS === "function") {
            return Promise.resolve(global.PptxGenJS);
        }
        return loadScriptOnce(PPTX_URL, PPTX_SRI).then(() => {
            if (typeof global.PptxGenJS !== "function") {
                throw new Error("PptxGenJS loaded but global constructor is missing.");
            }
            return global.PptxGenJS;
        });
    }

    function loadQRCode() {
        if (typeof global.QRCode === "function") {
            return Promise.resolve(global.QRCode);
        }
        return loadScriptOnce(QRCODE_URL, QRCODE_SRI).then(() => {
            if (typeof global.QRCode !== "function") {
                throw new Error("QRCode loaded but global constructor is missing.");
            }
            return global.QRCode;
        });
    }

    global.CortexVendorLoader = Object.freeze({
        PPTX_URL,
        PPTX_SRI,
        QRCODE_URL,
        QRCODE_SRI,
        loadScriptOnce,
        loadPptxGenJS,
        loadQRCode,
    });
})(typeof window !== "undefined" ? window : globalThis);
