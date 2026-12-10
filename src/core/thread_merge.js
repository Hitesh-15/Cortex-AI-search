/**
 * Cross-device thread merge. Same id: the newer updated time wins the whole thread.
 * A tie keeps the remote copy (the laptop's stored record).
 */
(function (root) {
    function updatedMs(thread) {
        if (!thread || typeof thread !== "object") return 0;
        const direct = Number(thread.updatedAt != null ? thread.updatedAt : thread.updatedAtMs);
        if (Number.isFinite(direct) && direct > 0) return direct;
        const iso = thread.updated_at || thread.updatedAtIso || thread.created_at || "";
        const parsed = Date.parse(String(iso));
        return Number.isFinite(parsed) ? parsed : 0;
    }

    function mergeThreadLists(localThreads, remoteThreads) {
        const local = Array.isArray(localThreads) ? localThreads : [];
        const remote = Array.isArray(remoteThreads) ? remoteThreads : [];
        const byId = new Map();
        remote.forEach((thread) => {
            if (thread && thread.id) byId.set(String(thread.id), thread);
        });
        local.forEach((thread) => {
            if (!thread || !thread.id) return;
            const id = String(thread.id);
            const other = byId.get(id);
            if (!other || updatedMs(thread) > updatedMs(other)) {
                byId.set(id, thread);
            }
        });
        return Array.from(byId.values()).sort((a, b) => updatedMs(b) - updatedMs(a));
    }

    root.CortexThreadMerge = { updatedMs, mergeThreadLists };
})(typeof window !== "undefined" ? window : globalThis);
