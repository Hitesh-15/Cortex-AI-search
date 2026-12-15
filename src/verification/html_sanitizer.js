/**
 * Cortex Local Whitelist HTML Sanitizer (Zero-CDN, Zero-Dependency)
 * Runs deterministically in both Browser and Node VM contexts.
 */
(function (root, factory) {
    const api = factory();
    if (typeof module === "object" && module.exports) {
        module.exports = api;
    }
    if (root) {
        root.CortexSanitizer = api;
    }
})(typeof window !== "undefined" ? window : (typeof globalThis !== "undefined" ? globalThis : this), function () {
    "use strict";

    const ALLOWED_TAGS = new Set([
        "p", "br", "strong", "b", "em", "i", "u", "s", "code", "pre",
        "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6",
        "blockquote", "hr", "table", "thead", "tbody", "tfoot", "tr", "th", "td",
        "span", "div", "a", "button", "sup", "sub", "small", "mark", "details", "summary",
        "svg", "defs", "lineargradient", "stop", "path", "line", "rect", "circle", "polyline", "polygon", "g", "text"
    ]);

    const SVG_TAG_CASE = {
        lineargradient: "linearGradient"
    };

    const SVG_ONLY_TAGS = new Set([
        "svg", "defs", "lineargradient", "stop", "path", "line", "rect", "circle", "polyline", "polygon", "g", "text"
    ]);

    const DROP_WITH_CONTENT_TAGS = new Set([
        "script", "style", "iframe", "frame", "frameset", "object", "embed",
        "applet", "foreignobject", "noscript", "template", "meta", "link",
        "base", "form", "input", "textarea", "select", "option"
    ]);

    const DROP_SELF_TAGS = new Set([
        "img", "video", "audio", "source", "track", "picture", "canvas", "math", "area", "map"
    ]);

    const VOID_TAGS = new Set(["br", "hr"]);

    const GLOBAL_ALLOWED_ATTRS = new Set([
        "class", "title", "role", "tabindex", "aria-label", "aria-hidden",
        "data-source-num", "data-followup-query", "data-code-action",
        "data-code-id", "data-code-lang", "data-thread-id",
        "data-status-mode", "data-footer",
        "data-action", "data-step-id", "data-deck-id", "data-tab",
        "data-slide-idx", "data-slide-delta", "data-target-id",
        "data-query", "data-desk"
    ]);

    const SVG_ALLOWED_ATTRS = new Set([
        "viewbox", "width", "height", "x", "y", "x1", "y1", "x2", "y2",
        "cx", "cy", "r", "d", "fill", "stroke", "stroke-width", "stroke-dasharray",
        "stroke-linecap", "stroke-linejoin", "points", "transform", "text-anchor",
        "font-size", "font-weight", "font-family", "offset", "stop-color", "stop-opacity", "xmlns"
    ]);

    const SAFE_STYLE_PROPS = new Set([
        "background", "background-color", "border", "border-radius",
        "padding", "margin", "margin-top", "margin-bottom", "margin-left", "margin-right",
        "color", "font-size", "font-weight", "font-family", "width", "max-width",
        "display", "align-items", "gap"
    ]);

    const SAFE_ID_RE = /^(?!document$|window$|location$|top$|parent$|self$)[A-Za-z_][A-Za-z0-9_-]{0,63}$/;

    function escapeHTML(value) {
        return String(value == null ? "" : value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function decodeBasicEntities(value) {
        return String(value || "")
            .replace(/&#(\d+);?/g, (_, dec) => {
                const code = parseInt(dec, 10);
                return Number.isFinite(code) && code > 0 ? String.fromCodePoint(Math.min(code, 0x10FFFF)) : "";
            })
            .replace(/&#x([0-9a-f]+);?/gi, (_, hex) => {
                const code = parseInt(hex, 16);
                return Number.isFinite(code) && code > 0 ? String.fromCodePoint(Math.min(code, 0x10FFFF)) : "";
            })
            .replace(/&colon;/gi, ":")
            .replace(/&newline;/gi, "\n")
            .replace(/&tab;/gi, "\t");
    }

    function isSafeUrl(rawUrl) {
        const trimmed = String(rawUrl == null ? "" : rawUrl).trim();
        if (!trimmed) return false;
        const decoded = decodeBasicEntities(trimmed);
        const normalized = decoded.replace(/[\u0000-\u0020\u007f]+/g, "");
        if (!normalized) return false;
        const lower = normalized.toLowerCase();
        if (lower.startsWith("https://") || lower.startsWith("http://") || lower.startsWith("mailto:")) {
            return true;
        }
        if (normalized.startsWith("#")) {
            return true;
        }
        if (normalized.startsWith("/") && !normalized.startsWith("//")) {
            return true;
        }
        return false;
    }

    function sanitizeInlineStyle(rawStyle) {
        const text = String(rawStyle || "").trim();
        if (!text) return "";
        if (/(?:url\s*\(|expression\s*\(|javascript:|vbscript:|behavior\s*:|-moz-binding|@import)/i.test(text)) {
            return "";
        }
        const safeParts = [];
        for (const decl of text.split(";")) {
            const colon = decl.indexOf(":");
            if (colon <= 0) continue;
            const prop = decl.slice(0, colon).trim().toLowerCase();
            const val = decl.slice(colon + 1).trim();
            if (!SAFE_STYLE_PROPS.has(prop) || !val) continue;
            if (/[<>`"'\\]/.test(val)) continue;
            if (/(?:fixed|absolute|sticky)/i.test(val)) continue;
            safeParts.push(`${prop}: ${val}`);
        }
        return safeParts.join("; ");
    }

    function parseAttributes(rawAttrs) {
        const attrs = [];
        const s = String(rawAttrs || "");
        let i = 0;
        const len = s.length;
        while (i < len) {
            while (i < len && /[\s/]/.test(s[i])) i++;
            if (i >= len) break;
            const nameStart = i;
            while (i < len && !/[\s=/>]/.test(s[i])) i++;
            const rawName = s.slice(nameStart, i).toLowerCase();
            if (!rawName) {
                i++;
                continue;
            }
            while (i < len && /\s/.test(s[i])) i++;
            let val = "";
            if (i < len && s[i] === "=") {
                i++;
                while (i < len && /\s/.test(s[i])) i++;
                if (i < len && (s[i] === '"' || s[i] === "'")) {
                    const quote = s[i++];
                    const valStart = i;
                    while (i < len && s[i] !== quote) i++;
                    val = s.slice(valStart, i);
                    if (i < len && s[i] === quote) i++;
                } else {
                    const valStart = i;
                    while (i < len && !/[\s>]/.test(s[i])) i++;
                    val = s.slice(valStart, i);
                }
            }
            attrs.push([rawName, val]);
        }
        return attrs;
    }

    function filterAttributes(tagLower, rawAttrs) {
        const parsed = parseAttributes(rawAttrs);
        const kept = [];
        const isSvg = SVG_ONLY_TAGS.has(tagLower);
        let hasBlankTarget = false;
        let hasRel = false;

        for (const [name, rawVal] of parsed) {
            if (!name || name.startsWith("on")) continue;
            if (name === "src" || name === "srcdoc" || name === "formaction" || name === "xlink:href") continue;

            const decodedVal = decodeBasicEntities(rawVal);

            if (name === "href") {
                if (tagLower === "a" && isSafeUrl(decodedVal)) {
                    kept.push(["href", rawVal.replace(/[\u0000-\u001f\u007f]/g, "").trim()]);
                }
                continue;
            }

            if (name === "id") {
                if (SAFE_ID_RE.test(rawVal)) {
                    kept.push(["id", rawVal]);
                }
                continue;
            }

            if (name === "style") {
                const safeCss = sanitizeInlineStyle(decodedVal);
                if (safeCss) {
                    kept.push(["style", safeCss]);
                }
                continue;
            }

            if (name === "target" && tagLower === "a") {
                const cleanTarget = rawVal.trim();
                if (cleanTarget === "_blank" || cleanTarget === "_self") {
                    kept.push(["target", cleanTarget]);
                    if (cleanTarget === "_blank") hasBlankTarget = true;
                }
                continue;
            }

            if (name === "rel" && tagLower === "a") {
                hasRel = true;
                kept.push(["rel", "noopener noreferrer"]);
                continue;
            }

            if (name === "type" && tagLower === "button") {
                const btnType = rawVal.trim().toLowerCase();
                if (btnType === "button" || btnType === "submit" || btnType === "reset") {
                    kept.push(["type", btnType]);
                }
                continue;
            }

            if (name === "disabled" && tagLower === "button") {
                kept.push(["disabled", "disabled"]);
                continue;
            }

            if ((name === "colspan" || name === "rowspan") && (tagLower === "td" || tagLower === "th")) {
                if (/^\d{1,3}$/.test(rawVal.trim())) {
                    kept.push([name, rawVal.trim()]);
                }
                continue;
            }

            if (GLOBAL_ALLOWED_ATTRS.has(name)) {
                kept.push([name, rawVal]);
                continue;
            }

            if (isSvg && SVG_ALLOWED_ATTRS.has(name)) {
                const cleanSvgVal = rawVal.replace(/[\u0000-\u001f\u007f]/g, "");
                if (!/javascript:|vbscript:|expression\s*\(/i.test(decodeBasicEntities(cleanSvgVal))) {
                    const outName = name === "viewbox" ? "viewBox" : name;
                    kept.push([outName, cleanSvgVal]);
                }
            }
        }

        if (hasBlankTarget && !hasRel) {
            kept.push(["rel", "noopener noreferrer"]);
        }

        return kept;
    }

    function findTagClose(html, startIdx) {
        let i = startIdx;
        let quote = "";
        while (i < html.length) {
            const ch = html[i];
            if (quote) {
                if (ch === quote) quote = "";
            } else {
                if (ch === '"' || ch === "'") {
                    quote = ch;
                } else if (ch === "<") {
                    return -2;
                } else if (ch === ">") {
                    return i;
                }
            }
            i++;
        }
        return -1;
    }

    function sanitizeHTML(rawHtml) {
        const input = String(rawHtml == null ? "" : rawHtml);
        if (!input) return "";

        const out = [];
        const dropStack = [];
        let i = 0;
        const len = input.length;

        while (i < len) {
            const lt = input.indexOf("<", i);
            if (lt === -1) {
                if (dropStack.length === 0) {
                    out.push(input.slice(i));
                }
                break;
            }

            if (lt > i && dropStack.length === 0) {
                out.push(input.slice(i, lt));
            }

            // Strip HTML comments safely
            if (input.startsWith("<!--", lt)) {
                const commentEnd = input.indexOf("-->", lt + 4);
                i = commentEnd === -1 ? len : commentEnd + 3;
                continue;
            }

            // Strip <!DOCTYPE ...> or <?...?> declarations (guard -2 to never loop)
            if (input[lt + 1] === "!" || input[lt + 1] === "?") {
                const endDecl = findTagClose(input, lt + 2);
                if (endDecl === -2) {
                    if (dropStack.length === 0) {
                        out.push("&lt;");
                    }
                    i = lt + 1;
                    continue;
                }
                i = endDecl === -1 ? len : endDecl + 1;
                continue;
            }

            const tagClose = findTagClose(input, lt + 1);
            if (tagClose === -2) {
                if (dropStack.length === 0) {
                    out.push("&lt;");
                }
                i = lt + 1;
                continue;
            }
            if (tagClose === -1) {
                if (dropStack.length === 0) {
                    out.push("&lt;" + escapeHTML(input.slice(lt + 1)));
                }
                break;
            }

            const rawTagBody = input.slice(lt + 1, tagClose);
            const tagMatch = /^(\/)?\s*([A-Za-z][A-Za-z0-9:-]*)\b([\s\S]*)$/.exec(rawTagBody);
            if (!tagMatch) {
                if (dropStack.length === 0) {
                    out.push("&lt;");
                }
                i = lt + 1;
                continue;
            }

            const isClosing = Boolean(tagMatch[1]);
            const tagLower = tagMatch[2].toLowerCase();
            let restAttrs = tagMatch[3] || "";
            const isSelfClosing = !isClosing && /\/\s*$/.test(restAttrs);
            if (isSelfClosing) {
                restAttrs = restAttrs.replace(/\/\s*$/, "");
            }

            i = tagClose + 1;

            if (DROP_WITH_CONTENT_TAGS.has(tagLower)) {
                if (!isClosing && !isSelfClosing) {
                    dropStack.push(tagLower);
                } else if (isClosing) {
                    const matchIdx = dropStack.lastIndexOf(tagLower);
                    if (matchIdx !== -1) {
                        dropStack.length = matchIdx;
                    }
                }
                continue;
            }

            if (dropStack.length > 0) {
                continue;
            }

            if (DROP_SELF_TAGS.has(tagLower) || !ALLOWED_TAGS.has(tagLower)) {
                continue;
            }

            const emitTag = SVG_TAG_CASE[tagLower] || tagLower;
            if (isClosing) {
                if (!VOID_TAGS.has(tagLower)) {
                    out.push(`</${emitTag}>`);
                }
                continue;
            }

            const safeAttrs = filterAttributes(tagLower, restAttrs);
            const attrString = safeAttrs.length > 0
                ? " " + safeAttrs.map(([k, v]) => {
                    const unescaped = String(v == null ? "" : v)
                        .replace(/&quot;/g, '"')
                        .replace(/&#0?39;/g, "'")
                        .replace(/&lt;/g, "<")
                        .replace(/&gt;/g, ">")
                        .replace(/&amp;/g, "&");
                    return `${k}="${escapeHTML(unescaped)}"`;
                }).join(" ")
                : "";
            if (VOID_TAGS.has(tagLower)) {
                out.push(`<${emitTag}${attrString}>`);
            } else if (isSelfClosing && SVG_ONLY_TAGS.has(tagLower)) {
                out.push(`<${emitTag}${attrString} />`);
            } else {
                out.push(`<${emitTag}${attrString}>`);
            }
        }

        return out.join("");
    }

    return {
        escapeHTML,
        isSafeUrl,
        sanitizeHTML
    };
});
