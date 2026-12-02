/**
 * Device-local provider key gate.
 * A browser is "Pro unlocked" only when this device has stored a real key.
 * Nothing in the shipped bundle counts as a key.
 */
(function () {
    function looksLikeProviderKey(value) {
        const key = String(value == null ? '' : value).trim();
        if (key.length < 20 || key.length > 400) return false;
        return /^sk-[A-Za-z0-9._\-]{16,}$/.test(key);
    }

    function readConfiguredDeviceKey(sources) {
        const list = Array.isArray(sources) ? sources : [];
        for (let i = 0; i < list.length; i++) {
            if (looksLikeProviderKey(list[i])) return String(list[i]).trim();
        }
        return '';
    }

    window.CortexDeviceKey = {
        looksLikeProviderKey: looksLikeProviderKey,
        readConfiguredDeviceKey: readConfiguredDeviceKey
    };
})();
