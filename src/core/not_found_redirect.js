/**
 * Externalized GitHub Pages deep-link redirect handler for 404.html (strict script-src 'self').
 */
(function () {
    "use strict";
    var path = window.location.pathname || "";
    var segments = path.split("/").filter(Boolean);
    var lastSegment = segments[segments.length - 1];

    if (path.indexOf("/status/") !== -1 && lastSegment) {
        window.location.replace("./?status=" + encodeURIComponent(lastSegment));
    } else if (path.indexOf("/thread/") !== -1 && lastSegment) {
        window.location.replace("./?thread=" + encodeURIComponent(lastSegment));
    }
})();
