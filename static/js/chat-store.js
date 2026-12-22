/* Per-student chat cache in IndexedDB. A CONVENIENCE COPY, never the only copy: every call resolves quietly when the
   browser has no IndexedDB, is in private mode or the quota is full. One database per student on this device. */
window.ChatStore = function (me) {
    "use strict";
    var dbp = null;
    function open() {
        if (dbp) return dbp;
        dbp = new Promise(function (resolve) {
            if (!me || !window.indexedDB) { resolve(null); return; }
            try {
                var req = window.indexedDB.open("uc-chat-" + me, 1);
                req.onupgradeneeded = function () {
                    req.result.createObjectStore("messages");     // key [cid, id]
                    req.result.createObjectStore("blobs");        // key [cid, id]
                    req.result.createObjectStore("meta");         // key cid -> {epoch, peer}
                };
                req.onsuccess = function () { resolve(req.result); };
                req.onerror = function () { resolve(null); };
            } catch (e) { resolve(null); }
        });
        return dbp;
    }
    function run(names, mode, work) {
        return open().then(function (db) {
            if (!db) return null;
            return new Promise(function (resolve) {
                try {
                    var tx = db.transaction(names, mode), req = work(tx);
                    tx.oncomplete = function () { resolve(req ? req.result : null); };
                    tx.onerror = tx.onabort = function () { resolve(null); };
                } catch (e) { resolve(null); }
            });
        });
    }
    function range(cid) { return window.IDBKeyRange.bound([cid, 0], [cid, Number.MAX_SAFE_INTEGER]); }
    return {
        put: function (cid, msgs) {
            if (!msgs.length) return Promise.resolve();
            return run(["messages"], "readwrite", function (tx) {
                msgs.forEach(function (m) {
                    if (typeof m.id !== "number") return;
                    var copy = JSON.parse(JSON.stringify(m));
                    delete copy.engine;
                    if (copy.attachment) delete copy.attachment.localUrl;
                    tx.objectStore("messages").put(copy, [cid, m.id]);
                    if (m.deleted) tx.objectStore("blobs").delete([cid, m.id]);
                });
            });
        },
        all: function (cid) {
            return run(["messages"], "readonly", function (tx) { return tx.objectStore("messages").getAll(range(cid)); })
                .then(function (r) { return r || []; });
        },
        remove: function (cid, ids) {
            if (!ids.length) return Promise.resolve();
            return run(["messages", "blobs"], "readwrite", function (tx) {
                ids.forEach(function (id) { tx.objectStore("messages").delete([cid, id]); tx.objectStore("blobs").delete([cid, id]); });
            });
        },
        wipe: function (cid) {
            return run(["messages", "blobs", "meta"], "readwrite", function (tx) {
                tx.objectStore("messages").delete(range(cid));
                tx.objectStore("blobs").delete(range(cid));
                tx.objectStore("meta").delete(cid);
            });
        },
        meta: function (cid) { return run(["meta"], "readonly", function (tx) { return tx.objectStore("meta").get(cid); }); },
        setMeta: function (cid, value) { return run(["meta"], "readwrite", function (tx) { tx.objectStore("meta").put(value, cid); }); },
        blob: function (cid, id) { return run(["blobs"], "readonly", function (tx) { return tx.objectStore("blobs").get([cid, id]); }); },
        setBlob: function (cid, id, blob) { return run(["blobs"], "readwrite", function (tx) { tx.objectStore("blobs").put(blob, [cid, id]); }); }
    };
};
