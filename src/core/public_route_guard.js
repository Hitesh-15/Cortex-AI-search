/**
 * Keeps /health and /scorecard links working on the private laptop/Tailscale server
 * while keeping public static pages (ai.ambulkar.com) pointed at the labeled sample showcase.
 */
(function (global) {
    "use strict";

    function isPrivateLaptopHost(hostname) {
        const host = String(hostname || "").trim().toLowerCase().replace(/^\[|\]$/g, "");
        if (!host) return false;
        if (host === "localhost" || host === "127.0.0.1" || host === "::1") return true;
        if (host.endsWith(".ts.net")) return true;
        const m = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/.exec(host);
        if (m) {
            const a = Number(m[1]);
            const b = Number(m[2]);
            if (a === 100 && b >= 64 && b <= 127) return true;
        }
        return false;
    }

    function applyPrivateRouteLinks(doc, hostname) {
        const targetDoc = doc || (typeof document !== "undefined" ? document : null);
        if (!targetDoc || typeof targetDoc.querySelectorAll !== "function") return 0;
        const currentHost = hostname !== undefined
            ? hostname
            : (global.location && global.location.hostname ? global.location.hostname : "");
        if (!isPrivateLaptopHost(currentHost)) return 0;

        let updated = 0;
        const links = targetDoc.querySelectorAll("a[data-private-route]");
        for (const el of links) {
            const route = el.getAttribute("data-private-route");
            if (route && route.startsWith("/") && !route.startsWith("//")) {
                el.setAttribute("href", route);
                const label = el.getAttribute("data-private-label");
                if (label) {
                    el.textContent = label;
                }
                updated += 1;
            }
        }
        return updated;
    }

    global.CortexRouteGuard = Object.freeze({
        isPrivateLaptopHost,
        applyPrivateRouteLinks,
    });

    if (typeof document !== "undefined") {
        if (document.readyState === "loading") {
            document.addEventListener("DOMContentLoaded", () => applyPrivateRouteLinks(document));
        } else {
            applyPrivateRouteLinks(document);
        }
    }
})(typeof window !== "undefined" ? window : globalThis);
