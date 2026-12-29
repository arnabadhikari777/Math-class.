/* Unpredictable Class - student chat (v2).
   Loaded on every student page:
     * everywhere   -> a small heartbeat/badge poll (keeps you "online" and marks incoming messages "delivered")
     * on /chat      -> the full chat screen (chat list, people, requests, room with sent/delivered/seen).
   All data comes from /api/chat/*; the server re-checks every request. No inline handlers (CSP). */
(function () {
    "use strict";
    var CSRF = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
    var app = document.getElementById("chatApp");
    var READONLY = !!(app && app.getAttribute("data-readonly") === "1");
    var phone = window.matchMedia("(max-width: 768px)");
    var hoverDevice = window.matchMedia("(hover: hover)");

    /* The teacher pages use this same screen: only the API prefix and the page address differ. */
    var API = (document.querySelector('meta[name="chat-api"]') || {}).content || "/api/chat";
    var TEACHER = API !== "/api/chat";
    var PAGES = TEACHER ? "/teacher/chat" : "/chat";
    var ROOM_PATH = new RegExp("^" + PAGES + "/(\\d+)");
    var PEER_WORD = TEACHER ? "student" : "classmate";
    var PEER_TITLE = TEACHER ? "Student" : "Classmate";
    function apiUrl(url) { return url.replace(/^\/api\/chat(?=\/)/, API); }

    function api(url, opts) {
        opts = opts || {};
        var init = { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } };
        if (opts.body !== undefined) {
            init.method = "POST";
            init.headers["Content-Type"] = "application/json";
            init.headers["X-CSRFToken"] = CSRF;
            init.body = JSON.stringify(opts.body);
        } else if (opts.post) {
            init.method = "POST";
            init.headers["X-CSRFToken"] = CSRF;
        }
        return fetch(apiUrl(url), init)
            .then(function (r) { return r.json().catch(function () { return { ok: false, error: { message: "Server error" } }; }); })
            .catch(function () { return { ok: false, error: { message: "No connection" }, offline: true }; });
    }
    function el(tag, cls, text) {
        var e = document.createElement(tag);
        if (cls) e.className = cls;
        if (text != null) e.textContent = text;
        return e;
    }
    // Icons that carry meaning (message ticks, clock, failed, message actions) are inline SVG, so they still show when
    // the icon font cannot be downloaded (slow / blocked data). Other names fall back to Font Awesome.
    var SVGS = {
        "check": ["M5 13l4 4L19 7"],
        "check-double": ["M1.5 13l4 4L15.5 7", "M9.5 16.5l1.5 1.5L22 7"],
        "clock": ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M12 7v5l3 2"],
        "circle-exclamation": ["M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z", "M12 8v5", "M12 16h.01"],
        "reply": ["M9 14L4 9l5-5", "M4 9h10a6 6 0 0 1 6 6v3"],
        "copy": ["M9 9h11v11H9z", "M5 15V4h11"],
        "pen": ["M4 20h4L19 9l-4-4L4 16v4z"],
        "eye-slash": ["M3 3l18 18", "M10.6 6.1A10 10 0 0 1 12 6c5 0 9 6 9 6a17 17 0 0 1-3.2 3.7", "M6.6 6.6A16.6 16.6 0 0 0 3 12s4 6 9 6a9 9 0 0 0 3.4-.7"],
        "trash": ["M5 7h14", "M10 11v6", "M14 11v6", "M6 7l1 13h10l1-13", "M9 7V4h6v3"],
        "dots": ["M12 5h.01", "M12 12h.01", "M12 19h.01"],
        "close": ["M6 6l12 12", "M18 6L6 18"],
        "image": ["M4 5h16v14H4z", "M8.5 10h.01", "M4 17l5-5 4 4 3-3 4 4"],
        "file-lines": ["M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z", "M14 3v5h5", "M9 13h6", "M9 17h6"]
    };
    function ic(name) {
        var key = String(name).replace(/^fa-/, "");
        var paths = SVGS[key];
        if (!paths) { var i = el("i", "fa-solid " + name); i.setAttribute("aria-hidden", "true"); return i; }
        var NS = "http://www.w3.org/2000/svg";
        var svg = document.createElementNS(NS, "svg");
        svg.setAttribute("viewBox", "0 0 24 24");
        svg.setAttribute("fill", "none");
        svg.setAttribute("stroke", "currentColor");
        svg.setAttribute("stroke-width", "2.2");
        svg.setAttribute("stroke-linecap", "round");
        svg.setAttribute("stroke-linejoin", "round");
        svg.setAttribute("aria-hidden", "true");
        svg.setAttribute("focusable", "false");
        svg.setAttribute("class", "chat-svg chat-svg-" + key);
        paths.forEach(function (d) { var pth = document.createElementNS(NS, "path"); pth.setAttribute("d", d); svg.appendChild(pth); });
        return svg;
    }
    function toast(kind, msg) { if (window.AMC && window.AMC.toast) window.AMC.toast(kind, msg); }
    function visible() { return document.visibilityState !== "hidden"; }
    function errMsg(r, fallback) { return (r && r.error && r.error.message) || fallback; }

    /* ---------- time helpers ---------- */
    function pad(n) { return (n < 10 ? "0" : "") + n; }
    var TZ = "Asia/Kolkata";           /* every chat time is shown in IST, whatever the device zone is */
    function clock(iso) { var d = new Date(iso); return isNaN(d) ? "" : d.toLocaleTimeString("en-GB", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hourCycle: "h23" }); }
    function dayKey(iso) { var d = new Date(iso); return isNaN(d) ? "" : d.toLocaleDateString("en-CA", { timeZone: TZ }); }
    function isToday(iso) { return dayKey(iso) === dayKey(new Date().toISOString()); }
    function isYesterday(iso) { return dayKey(iso) === dayKey(new Date(Date.now() - 864e5).toISOString()); }
    function dayLabel(iso) {
        if (isToday(iso)) return "Today";
        if (isYesterday(iso)) return "Yesterday";
        return new Date(iso).toLocaleDateString(undefined, { timeZone: TZ, day: "numeric", month: "short", year: "numeric" });
    }
    function listTime(iso) {            // chat list: clock today, "Yesterday", else a short date
        if (!iso) return "";
        if (isToday(iso)) return clock(iso);
        if (isYesterday(iso)) return "Yesterday";
        return new Date(iso).toLocaleDateString(undefined, { timeZone: TZ, day: "numeric", month: "short" });
    }
    function ago(iso) {
        var s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
        if (s < 60) return "just now";
        if (s < 3600) return Math.floor(s / 60) + " min ago";
        if (isToday(iso)) return "today at " + clock(iso);
        if (isYesterday(iso)) return "yesterday at " + clock(iso);
        return new Date(iso).toLocaleDateString(undefined, { timeZone: TZ, day: "numeric", month: "short" }) + " at " + clock(iso);
    }
    function initials(name) {
        var p = String(name || "?").trim().split(/\s+/);
        return ((p[0] || "?")[0] + (p.length > 1 ? p[p.length - 1][0] : "")).toUpperCase();
    }
    function hue(name) {                // same name -> same avatar colour
        var h = 0, s = String(name || "");
        for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 360;
        return h;
    }
    function tick(status) {            // sent = one grey tick, delivered = two grey, seen = two RED (colours live in chat.css)
        var s = el("span", "tick " + status);
        s.title = status;
        s.appendChild(ic(status === "sent" ? "fa-check" : "fa-check-double"));
        return s;
    }
    function uuid() {
        if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
        return "m" + Date.now().toString(36) + Math.random().toString(36).slice(2, 12);
    }
    function fillText(node, text) {     // plain text, but http(s) links become safe clickable links
        var re = /https?:\/\/[^\s<]+/gi, last = 0, m;
        while ((m = re.exec(text))) {
            var url = m[0], trail = "";
            var t = /[.,;:!?)\]]+$/.exec(url);
            if (t) { trail = t[0]; url = url.slice(0, -trail.length); }
            try {
                var u = new URL(url);
                if (u.protocol !== "http:" && u.protocol !== "https:") throw new Error("scheme");
            } catch (e) { continue; }
            if (m.index > last) node.appendChild(document.createTextNode(text.slice(last, m.index)));
            var a = el("a", null, url);
            a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer nofollow";
            node.appendChild(a);
            last = m.index + url.length;
            re.lastIndex = last;
        }
        if (last < text.length) node.appendChild(document.createTextNode(text.slice(last)));
    }

    /* ---------- Chat Status Engine client (OPTIONAL: Go presence + Rust receipts on Vercel) ----------
       Everything here is best-effort. If the engine is off, slow, down or blocked, every function quietly does nothing and the
       normal SQLite chat above keeps working exactly as before - a Vercel failure can never stop a message from being sent or
       received. The browser only ever holds a short-lived signed token issued by THIS site (/api/chat/status-token); it is
       renewed automatically before it expires. Receipts shown = the higher of (SQLite status, engine status): both come from
       the same recipient actions, so the two can only agree or one can be behind - never contradict each other. */
    var Engine = (function () {
        var RANK = { sent: 0, delivered: 1, seen: 2 }, NAMES = ["sent", "delivered", "seen"];
        var T = { emptyBase: 2000, emptyMax: 30000, emptyLimit: 8, failBase: 2000, failMax: 60000, failLimit: 6, expiredLimit: 3, budget: 40, minTick: 250, globalBase: 5000 };
        try { var tune = window.__chatAckTuning; if (tune) Object.keys(T).forEach(function (k) { if (typeof tune[k] === "number" && tune[k] >= 0) T[k] = tune[k]; }); } catch (e) { /* defaults */ }   // timing only (used by the tests)
        var S = { cfg: null, token: null, exp: 0, pending: null, off: false, readonly: false, down: 0, retryAt: 0,
                  hb: null, watcher: null, syncer: null, presence: {}, rank: {}, subDone: false,
                  onPresence: null, onReceipts: null, watchIds: null, syncIds: null };

        function now() { return Date.now(); }
        function failed() { S.down = Math.min(S.down + 1, 6); S.retryAt = now() + Math.min(120000, T.globalBase * Math.pow(2, S.down - 1)); }
        function healthy() { S.down = 0; S.retryAt = 0; }
        function connId() {                        // one stable id per browser tab; several tabs/devices = several connections
            var id = null;
            try { id = window.sessionStorage.getItem("chatEngineConn"); } catch (e) { id = null; }
            if (!id || !/^[A-Za-z0-9_-]{8,64}$/.test(id)) {
                id = "c" + now().toString(36) + Math.random().toString(36).slice(2, 12);
                try { window.sessionStorage.setItem("chatEngineConn", id); } catch (e) { /* private mode: a fresh id per page is fine */ }
            }
            return id;
        }
        function token() {
            if (S.off) return Promise.resolve(null);
            if (S.token && now() < S.exp) return Promise.resolve(S.token);
            if (S.pending) return S.pending;
            if (now() < S.retryAt) return Promise.resolve(null);
            S.pending = api("/api/chat/status-token").then(function (r) {
                S.pending = null;
                if (r && r.ok && r.data && r.data.enabled && r.data.token) {
                    S.cfg = r.data; S.token = r.data.token; S.readonly = !!r.data.readonly;
                    S.exp = now() + Math.max(30, (r.data.expires_in || 300) - 45) * 1000;     // renew ~45 s before it expires
                    healthy();
                    return S.token;
                }
                if (r && r.ok) S.off = true;                                                  // the server says: engine is off
                else if (r && r.error && r.error.code === "unauthenticated") S.off = true;
                else failed();                                                                // this site is unreachable: back off
                return null;
            });
            return S.pending;
        }
        // One call to the engine. Resolves with the "data" object, or null on ANY problem (never rejects, never throws).
        function call(path, method, body, opts) {
            opts = opts || {};
            return token().then(function (tok) {
                if (!tok || !S.cfg || now() < S.retryAt) return null;
                var init = { method: method, mode: "cors", credentials: "omit", cache: "no-store",
                             headers: { Accept: "application/json", Authorization: "Bearer " + tok } };
                if (body !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(body); }
                if (opts.keepalive) init.keepalive = true;
                // A stalled call (cold start, dead network) must not hang for ever: give up after the .env timeout, back off and
                // let the ordinary chat carry on.
                var ctl = (typeof AbortController === "function") ? new AbortController() : null, timer = null;
                if (ctl) {
                    init.signal = ctl.signal;
                    timer = setTimeout(function () { try { ctl.abort(); } catch (e) { /* ignore */ } },
                                       Math.max(2, Math.min(30, S.cfg.request_timeout_seconds || 8)) * 1000);
                }
                return fetch(S.cfg.api_url + path, init).then(function (res) {
                    if (timer) clearTimeout(timer);
                    return res.json().catch(function () { return null; }).then(function (j) {
                        if (res.status === 401 && !opts.retried) { S.token = null; opts.retried = true; return call(path, method, body, opts); }   // expired -> new token
                        if (res.status >= 500 || res.status === 429 || res.status === 401) { failed(); return null; }
                        if (res.ok && j && j.ok) { healthy(); return j.data || {}; }
                        if (j && j.error === "disabled") S.off = true;
                        return null;
                    });
                }).catch(function () { if (timer) clearTimeout(timer); failed(); return null; });
            });
        }

        /* --- presence --- */
        function beat() {
            if (S.readonly || !visible()) return;
            call("/api/presence/heartbeat", "POST", { connection_id: connId() });
        }
        function refreshPresence() {
            if (!visible() || !S.watchIds) return;
            var ids = S.watchIds();
            if (!ids || !ids.length) return;
            call("/api/presence/batch", "POST", { student_ids: ids.slice(0, 50) }).then(function (d) {
                if (!d || !d.presence) return;
                d.presence.forEach(function (p) { S.presence[p.student_id] = { visible: !!p.visible, online: !!p.online, last_seen: p.last_seen || null, at: now() }; });
                if (S.onPresence) S.onPresence();
            });
        }
        // Adds engine knowledge to what the Unpredictable Class server already said. It can only ADD: a peer who hides their status
        // (peer.shared === false) is never revealed, and the engine's own "not visible" answer is never turned into data.
        function mergePeer(peerId, p) {
            var e = S.presence[peerId];
            if (!p || !e || !e.visible || p.shared === false || now() - e.at > 60000) return p;
            var out = {};
            Object.keys(p).forEach(function (k) { out[k] = p[k]; });
            out.online = !!(p.online || e.online);
            if (e.last_seen && (!p.last_seen || Date.parse(e.last_seen) > Date.parse(p.last_seen))) out.last_seen = e.last_seen;
            return out;
        }

        /* --- receipts --- */
        function statusOf(m) {
            var base = RANK[m.status];
            if (base === undefined) base = 0;
            var e = S.rank[m.id];
            if (e !== undefined && e > base) base = e;               // monotonic: the higher of the two copies, never lower
            return NAMES[base];
        }
        function noteRank(id, status) {
            var r = RANK[status];
            if (r !== undefined && (S.rank[id] === undefined || r > S.rank[id])) { S.rank[id] = r; return true; }
            return false;
        }
        function postEvents(tokens) { return call("/api/receipts/events", "POST", { events: tokens }); }

        /* --- receipt acknowledgement (Phase 2.2) ---
           The recipient's browser reports "delivered" / "seen" (and the author "sent") ONLY after asking THIS site's SQLite for a
           signed event, and SQLite only signs states it has really stored. Every message/state pair ("seen:42") therefore lives in
           exactly one of these places:
             done    - the engine accepted it. Never submitted again (also remembered across tabs in localStorage).
             flight  - a request is running right now (a second request for the same pair is never started).
             wait    - not finished yet. It carries its own retry clock:
                         empty   = SQLite has not stored that state yet. Retried after a short, growing pause; it does NOT use up the
                                   failure budget (a late state is not an error).
                         fail    = network error, 5xx, 429, temporary MongoDB failure. Bounded exponential back-off with jitter.
                         expired = the signed event token ran out: a fresh one is requested from SQLite (no back-off needed).
                       When a counter passes its limit the pair is "parked" (no more automatic requests). It wakes up again when the tab
                       becomes visible, the network comes back or a new reconnect happens - never in a tight loop.
             dead    - the server said this can never work (forbidden / invalid / conflict): not retried again in this page.
           All requests of one page go through ONE queue (delivered always before seen) and through a request budget, so a late
           request cannot overtake a newer one and the browser can never flood the API. The engine itself is monotonic too
           (a lower state never replaces a higher one), and the browser only ever raises the receipt rank it shows. */
        var SHARED_TTL = 6 * 3600 * 1000;
        S.done = {}; S.dead = {}; S.flight = {}; S.wait = {}; S.timer = null; S.chain = Promise.resolve(); S.calls = []; S.lastRevive = 0;

        function rk(action, id) { return action + ":" + id; }
        // Secret-free trace (message ids and milliseconds only). Always kept in window.__chatTrace; printed to the console only when
        // localStorage.chatTrace === "1". Used to find out WHERE time is spent between "message saved" and "push accepted".
        function trace(stage, mid, extra) {
            var e = { stage: stage, mid: mid, t: now() };
            if (extra) Object.keys(extra).forEach(function (k) { e[k] = extra[k]; });
            try {
                var buf = (window.__chatTrace = window.__chatTrace || []);
                buf.push(e);
                if (buf.length > 200) buf.shift();
                if (window.localStorage && window.localStorage.getItem("chatTrace") === "1" && window.console && console.debug) console.debug("chat_trace", JSON.stringify(e));
            } catch (x) { /* tracing never breaks the chat */ }
        }
        function sharedRead() {
            try { var j = JSON.parse(window.localStorage.getItem("chatAckDone") || "{}"); return (j && typeof j === "object") ? j : {}; } catch (e) { return {}; }
        }
        function sharedMark(k) {                  // other tabs of the same browser skip what this tab already got accepted
            try {
                var j = sharedRead(), keys = Object.keys(j);
                keys.forEach(function (x) { if (now() - j[x] > SHARED_TTL) delete j[x]; });
                keys = Object.keys(j);
                if (keys.length > 300) keys.sort(function (a, b) { return j[a] - j[b]; }).slice(0, keys.length - 300).forEach(function (x) { delete j[x]; });
                j[k] = now();
                window.localStorage.setItem("chatAckDone", JSON.stringify(j));
            } catch (e) { /* private mode: every tab simply asks for itself */ }
        }
        // Is this state already stored by the engine (or can it never be stored)?
        function isDone(action, id) {
            var k = rk(action, id);
            if (S.done[k] || S.dead[k]) return true;
            if (action === "delivered" && S.done[rk("seen", id)]) return true;           // a lower state after a higher one is pointless
            if (S.rank[id] !== undefined && S.rank[id] >= RANK[action]) return true;      // the engine already shows this state or higher
            var t = sharedRead()[k];
            return !!t && now() - t < SHARED_TTL;
        }
        function finish(w) { var k = rk(w.action, w.id); delete S.wait[k]; S.done[k] = 1; sharedMark(k); }
        function drop(w) { delete S.wait[rk(w.action, w.id)]; }                          // engine off / read-only: nothing to retry
        function kill(w) { drop(w); S.dead[rk(w.action, w.id)] = 1; }                    // the server refused for good
        function later(w) { return S.wait[rk(w.action, w.id)] === w; }
        function empty(w) {                                                              // SQLite has not reached that state yet
            w.empty++; w.last = now();
            if (w.empty > T.emptyLimit) { w.parked = true; return; }
            w.due = now() + Math.min(T.emptyMax, T.emptyBase * Math.pow(2, w.empty - 1));
        }
        function fail(w, minDelay) {                                                     // transient problem
            w.fail++; w.last = now();
            if (w.fail > T.failLimit) { w.parked = true; return; }
            var d = Math.max(Math.min(T.failMax, T.failBase * Math.pow(2, w.fail - 1)), minDelay || 0);
            w.due = now() + d + Math.floor(Math.random() * d * 0.2);
        }
        function spend() {                                                               // request budget: at most T.budget per minute
            var t = now();
            S.calls = S.calls.filter(function (x) { return t - x < 60000; });
            if (S.calls.length >= T.budget) return false;
            S.calls.push(t);
            return true;
        }
        // Like call() for /api/receipts/events but it tells WHY it failed, so the right retry rule can be chosen.
        function postDetailed(tokens, retried) {
            return token().then(function (tok) {
                if (!tok || !S.cfg) return { state: S.off ? "off" : "retry", after: Math.max(0, S.retryAt - now()) };
                if (now() < S.retryAt) return { state: "retry", after: S.retryAt - now() };
                var init = { method: "POST", mode: "cors", credentials: "omit", cache: "no-store",
                             headers: { Accept: "application/json", Authorization: "Bearer " + tok, "Content-Type": "application/json" },
                             body: JSON.stringify({ events: tokens }) };
                var ctl = (typeof AbortController === "function") ? new AbortController() : null, timer = null;
                if (ctl) {
                    init.signal = ctl.signal;
                    timer = setTimeout(function () { try { ctl.abort(); } catch (e) { /* ignore */ } }, Math.max(2, Math.min(30, S.cfg.request_timeout_seconds || 8)) * 1000);
                }
                return fetch(S.cfg.api_url + "/api/receipts/events", init).then(function (res) {
                    if (timer) clearTimeout(timer);
                    return res.json().catch(function () { return null; }).then(function (j) {
                        if (res.status === 401 && !retried) { S.token = null; return postDetailed(tokens, true); }      // expired status token -> a fresh one
                        if (res.status === 429) {
                            var ra = parseInt(res.headers && res.headers.get ? res.headers.get("retry-after") : "", 10);
                            failed();
                            return { state: "retry", after: ra > 0 ? Math.min(120, ra) * 1000 : 0 };
                        }
                        if (res.status >= 500 || res.status === 401) { failed(); return { state: "retry", after: 0 }; }      // incl. 503 db_unavailable
                        if (res.ok && j && j.ok && j.data && j.data.results) { healthy(); return { state: "ok", results: j.data.results }; }
                        if (j && j.error === "disabled") { S.off = true; return { state: "off" }; }
                        return { state: "fatal" };
                    });
                }).catch(function () { if (timer) clearTimeout(timer); failed(); return { state: "retry", after: 0 }; });
            });
        }
        function apply(items, res) {                                                       // items[i] <-> res.results[i]
            if (res.state === "off") { items.forEach(drop); return; }
            if (res.state === "fatal") { items.forEach(kill); return; }
            if (res.state === "retry") { items.forEach(function (w) { if (later(w)) fail(w, res.after); }); return; }
            var changed = false;
            items.forEach(function (w, i) {
                var it = res.results[i];
                if (it && it.ok) { if (it.receipt && noteRank(it.receipt.message_id, it.receipt.status)) changed = true; finish(w); }
                else if (it && it.error === "token_expired") {                              // ask SQLite for a fresh signed event
                    w.expired++;
                    if (w.expired > T.expiredLimit) fail(w); else w.due = now() + T.minTick;
                } else if (it && (it.error === "invalid_event" || it.error === "forbidden" || it.error === "conflict")) kill(w);
                else fail(w);
            });
            if (changed && S.onReceipts) S.onReceipts();
        }
        // One round for ONE action: ask SQLite for signed events, then hand them to the engine. Never rejects.
        function run(cid, action, items) {
            return token().then(function (t) {
                if (S.off || S.readonly) { items.forEach(drop); return; }
                if (!t) { items.forEach(function (w) { fail(w, Math.max(0, S.retryAt - now())); }); return; }
                if (!spend()) { items.forEach(function (w) { w.due = now() + 5000; }); return; }
                return api("/api/chat/c/" + cid + "/receipt-events", { body: { action: action, ids: items.map(function (w) { return w.id; }) } }).then(function (r) {
                    if (!r || !r.ok || !r.data || !r.data.events) {
                        var code = r && r.error && r.error.code;
                        if (code === "unauthenticated" || code === "forbidden" || code === "not_found" || code === "bad_request") items.forEach(kill);
                        else items.forEach(function (w) { fail(w); });                      // offline, 429, 5xx ...
                        return;
                    }
                    var byId = {}, have = [], toks = [];
                    r.data.events.forEach(function (e) { byId[e.id] = e.token; });
                    items.forEach(function (w) { if (byId[w.id]) { have.push(w); toks.push(byId[w.id]); } else empty(w); });
                    if (!have.length) return;
                    return postDetailed(toks).then(function (res) { apply(have, res); });
                });
            });
        }
        function queueRun(cid, action, items) {                                            // single queue: delivered always before seen
            items.forEach(function (w) { S.flight[rk(w.action, w.id)] = 1; });
            S.chain = S.chain.then(function () { return run(cid, action, items); }).catch(function () {
                items.forEach(function (w) { if (later(w)) fail(w); });
            }).then(function () {
                items.forEach(function (w) { delete S.flight[rk(w.action, w.id)]; });
                schedule();
            });
            return S.chain;
        }
        function schedule() {                                                              // ONE timer, for the earliest waiting pair
            if (S.timer) { clearTimeout(S.timer); S.timer = null; }
            var next = null;
            Object.keys(S.wait).forEach(function (k) { var w = S.wait[k]; if (!w.parked && !S.flight[k] && (next === null || w.due < next)) next = w.due; });
            if (next !== null) S.timer = setTimeout(flush, Math.max(T.minTick, next - now()));
        }
        function flush() {
            S.timer = null;
            if (!visible() || (typeof navigator !== "undefined" && navigator.onLine === false)) return;   // woken up by visibilitychange / online
            var t = now(), groups = {};
            Object.keys(S.wait).forEach(function (k) {
                var w = S.wait[k];
                if (S.flight[k] || w.parked || w.due > t) return;
                if (isDone(w.action, w.id)) { delete S.wait[k]; return; }                  // got covered meanwhile (higher state, other tab)
                var g = w.action + "|" + w.cid;
                (groups[g] = groups[g] || []).push(w);
            });
            ["sent", "delivered", "seen"].forEach(function (action) {
                Object.keys(groups).forEach(function (g) {
                    if (g.split("|")[0] !== action) return;
                    var arr = groups[g].slice(0, 50);
                    queueRun(arr[0].cid, action, arr);
                });
            });
            schedule();
        }
        // The tab came back, the network came back or the engine token worked again: give parked pairs another go (not more than every 5 s).
        function revive() {
            var t = now();
            if (t - S.lastRevive < 5000) { schedule(); return; }
            S.lastRevive = t;
            Object.keys(S.wait).forEach(function (k) {
                var w = S.wait[k];
                if (S.flight[k]) return;
                if (w.parked) { w.parked = false; w.empty = 0; w.fail = 0; w.expired = 0; }
                w.due = t;
            });
            flush();
        }
        // action: "delivered" | "seen" (the recipient reporting) or "sent" (the author reporting after a reconnect).
        // opts.fresh: the caller just saw SQLite reach this state, so a pair that was waiting for SQLite is asked again soon.
        function ack(cid, action, ids, opts) {
            if (READONLY || !ids || !ids.length) return Promise.resolve();
            opts = opts || {};
            var t = now(), todo = [];
            ids.slice(0, 200).forEach(function (id) {
                var k = rk(action, id);
                if (S.flight[k] || isDone(action, id)) return;
                var w = S.wait[k];
                if (!w) w = S.wait[k] = { cid: cid, action: action, id: id, empty: 0, fail: 0, expired: 0, due: 0, parked: false, last: 0 };
                if (w.parked) return;
                if (opts.fresh && w.empty && !w.fail && t - w.last >= 1000) w.due = Math.min(w.due, t);
                if (w.due <= t && todo.length < 50) todo.push(w);
            });
            if (!todo.length) { schedule(); return Promise.resolve(); }
            return queueRun(cid, action, todo);
        }
        // Right after a send: the response carries signed tokens. Report "sent", and (only when the operator handed chat push to
        // the Vercel sender) ask it to notify the recipient. Failures are harmless: SQLite already has the message.
        function notifyRecipient(ev, mid, attempt) {
            var t1 = now();
            trace("enqueue_start", mid, { attempt: attempt });
            call("/api/notifications/enqueue", "POST", { event: ev }).then(function (d) {
                trace("enqueue_done", mid, { attempt: attempt, ok: !!d, ms: now() - t1, server: (d && d.timing_ms) || null, sent_now: d ? d.sent_now : null });
                // The server side is idempotent (one job per message and device), so a repeat can never notify twice.
                if (!d && attempt < 2 && !S.off) setTimeout(function () { notifyRecipient(ev, mid, attempt + 1); }, attempt === 0 ? 1500 : 5000);
            });
        }
        function afterSend(m, cid) {
            var eng = m && m.engine;
            if (!eng) return;
            delete m.engine;
            if (READONLY) return;
            var saved = Date.parse(m.created_at);
            trace("after_send", m.id, { since_saved_ms: isNaN(saved) ? null : now() - saved });
            if (eng.notify) notifyRecipient(eng.notify, m.id, 0);          // first: the phone push must not wait for the receipt
            if (eng.sent && !isDone("sent", m.id)) {
                var k = rk("sent", m.id), w = S.wait[k] = S.wait[k] || { cid: cid, action: "sent", id: m.id, empty: 0, fail: 0, expired: 0, due: 0, parked: false, last: 0 };
                if (S.flight[k]) return;
                S.flight[k] = 1;
                postDetailed([eng.sent]).then(function (res) {
                    delete S.flight[k];
                    if (res.state === "ok" && res.results[0] && res.results[0].ok) { noteRank(m.id, "sent"); finish(w); }
                    else if (!cid && res.state !== "ok") drop(w);                  // no conversation id to ask SQLite again: nothing to retry with
                    else apply([w], res);
                    schedule();
                });
            }
        }
        function syncReceipts() {
            if (!visible() || !S.syncIds || S.off) return;
            var ids = S.syncIds();
            if (!ids || !ids.length) return;
            call("/api/receipts/batch", "POST", { message_ids: ids.slice(-100) }).then(function (d) {
                if (!d || !d.receipts) return;
                var changed = false;
                d.receipts.forEach(function (r) { if (noteRank(r.message_id, r.status)) changed = true; });
                if (changed && S.onReceipts) S.onReceipts();
            });
        }

        /* --- optional: hand the phone-push subscription to the Vercel sender (only if the operator switched it on) --- */
        function registerPush() {
            if (S.subDone || !S.cfg || !S.cfg.rust_push || S.readonly) return;
            S.subDone = true;
            if (document.querySelector('meta[name="chat-api"]')) return;      // phone push subscriptions belong to students only
            if (!("serviceWorker" in navigator) || !window.Notification || Notification.permission !== "granted") return;
            navigator.serviceWorker.ready.then(function (reg) { return reg.pushManager.getSubscription(); }).then(function (sub) {
                if (!sub) return;
                var j = sub.toJSON();
                if (j && j.endpoint && j.keys) call("/api/notifications/subscription", "POST", { endpoint: j.endpoint, keys: j.keys });
            }).catch(function () { /* push is optional */ });
        }

        function start() {
            token().then(function (t) {
                if (!t) {                                         // not enabled, or this site did not answer: try once more later if it was an outage
                    if (!S.off) setTimeout(start, Math.max(1000, S.retryAt - now()) + 500);
                    return;
                }
                if (!S.readonly) { beat(); S.hb = setInterval(beat, Math.max(5, S.cfg.heartbeat_seconds || 20) * 1000); }
                S.watcher = setInterval(refreshPresence, Math.max(10, S.cfg.heartbeat_seconds || 20) * 1000);
                S.syncer = setInterval(syncReceipts, Math.max(3, S.cfg.receipt_poll_seconds || 6) * 1000);
                registerPush();
                refreshPresence();
            });
            document.addEventListener("visibilitychange", function () {
                if (visible() && S.cfg && !S.off) { beat(); refreshPresence(); syncReceipts(); }
                if (visible()) revive();
            });
            window.addEventListener("online", function () { if (S.cfg && !S.off) { beat(); syncReceipts(); } revive(); });
            window.addEventListener("pagehide", function () {     // best-effort "this tab closed" (the connection also expires on its own)
                if (S.readonly || !S.cfg || !S.token) return;
                try {
                    fetch(S.cfg.api_url + "/api/presence/disconnect", { method: "POST", keepalive: true, mode: "cors", credentials: "omit",
                        headers: { Authorization: "Bearer " + S.token, "Content-Type": "application/json" }, body: JSON.stringify({ connection_id: connId() }) })
                        .catch(function () { /* ignore */ });
                } catch (e) { /* ignore */ }
            });
        }
        return {
            start: start, mergePeer: mergePeer, status: statusOf, ack: ack, afterSend: afterSend, refreshPresence: refreshPresence,
            syncReceipts: syncReceipts, revive: revive, online: function (peerId, fallback) { var e = S.presence[peerId]; return !!(fallback || (e && e.visible && e.online && now() - e.at <= 60000)); },
            set: function (k, fn) { S[k] = fn; }
        };
    })();
    Engine.start();

    /* ---------- nav badge + heartbeat (every student page) ---------- */
    function paintBadges(n) {
        document.querySelectorAll('a[data-chat-link]').forEach(function (a) {
            var b = a.querySelector(".chat-nav-badge");
            if (n > 0) {
                if (!b) { b = el("span", "chat-nav-badge"); a.appendChild(b); }
                b.textContent = n > 99 ? "99+" : String(n);
            } else if (b) { b.remove(); }
        });
    }
    function summaryTick() {
        if (!visible()) return;
        api("/api/chat/summary").then(function (r) {
            if (r && r.ok) paintBadges((r.data.messages || 0) + (r.data.requests || 0));
        });
    }
    if (!app) {
        summaryTick();
        setInterval(summaryTick, 20000);
        document.addEventListener("visibilitychange", function () { if (visible()) summaryTick(); });
        return;
    }

    /* ======================= full chat screen ======================= */
    var list = document.getElementById("chatList"), side = document.getElementById("chatSide");
    var roomBox = document.getElementById("chatRoom"), emptyBox = document.getElementById("chatEmpty");
    var searchBox = document.getElementById("chatSearch"), searchInput = document.getElementById("chatSearchInput");
    var moreBox = document.getElementById("chatMore");
    var state = { tab: app.getAttribute("data-tab") || "chats", page: 1, q: "", conv: null, chats: [], requests: [], req: 0 };
    var listTimer = null;
    if (["chats", "people", "requests"].indexOf(state.tab) < 0) state.tab = "chats";

    /* ---------- phone keyboard: the room always fits the visible area ---------- */
    var root = document.documentElement;
    function syncViewport() {
        var vv = window.visualViewport;
        if (!vv || !phone.matches || !app.classList.contains("room-open")) {
            root.style.removeProperty("--vv-h");
            root.style.removeProperty("--vv-top");
            app.classList.remove("kbd");
            return;
        }
        root.style.setProperty("--vv-h", Math.round(vv.height) + "px");
        root.style.setProperty("--vv-top", Math.round(vv.offsetTop) + "px");
        app.classList.toggle("kbd", window.innerHeight - vv.height > 120);
        if (room && room.stick) toBottom();
    }
    if (window.visualViewport) {
        window.visualViewport.addEventListener("resize", syncViewport);
        window.visualViewport.addEventListener("scroll", syncViewport);
    }
    if (phone.addEventListener) phone.addEventListener("change", syncViewport);

    function setView(roomOpen) {
        app.classList.toggle("room-open", roomOpen);
        roomBox.hidden = !roomOpen;
        emptyBox.hidden = roomOpen;
        syncViewport();
    }
    function setTab(tab) {
        state.tab = tab;
        state.page = 1;
        side.querySelectorAll(".chat-tabs button").forEach(function (b) {
            var on = b.getAttribute("data-tab") === tab;
            b.classList.toggle("on", on);
            b.setAttribute("aria-selected", on ? "true" : "false");
        });
        searchBox.hidden = tab !== "people";
        loadList(true);
    }
    side.querySelectorAll(".chat-tabs button").forEach(function (b) {
        b.addEventListener("click", function () { setTab(b.getAttribute("data-tab")); });
    });
    var qTimer = null;
    searchInput.addEventListener("input", function () {
        clearTimeout(qTimer);
        qTimer = setTimeout(function () { state.q = searchInput.value; state.page = 1; loadList(true); }, 300);
    });

    function badge(id, n) {
        var b = document.getElementById(id);
        if (!b) return;
        b.hidden = !n;
        b.textContent = n > 99 ? "99+" : String(n);
    }
    function emptyNote(icon, text) {
        var d = el("div", "chat-note");
        d.appendChild(ic(icon));
        d.appendChild(el("p", null, text));
        return d;
    }
    function safeUrl(u) { return typeof u === "string" && /^https:\/\//i.test(u) ? u : ""; }
    function avatar(name, online, url) {
        url = safeUrl(url);
        var a = el("div", "avatar", url ? "" : initials(name));
        a.style.setProperty("--h", hue(name));
        if (url) {
            var im = el("img");
            im.src = url; im.alt = ""; im.loading = "lazy"; im.decoding = "async";
            im.addEventListener("error", function () { im.remove(); a.textContent = initials(name); });
            a.appendChild(im);
        }
        if (online) a.appendChild(el("span", "dot"));
        return a;
    }
    /* Verified identity. Only the server sets "verified"; names are always written as text, never as HTML. */
    var FONTS = { classic: 1, elegant: 1, rounded: 1, signature: 1, modern: 1 };
    function verifiedBadge() {
        var NS = "http://www.w3.org/2000/svg", s = document.createElementNS(NS, "svg");
        s.setAttribute("viewBox", "0 0 16 16"); s.setAttribute("class", "vbadge");
        s.setAttribute("role", "img"); s.setAttribute("aria-label", "Verified");
        var c = document.createElementNS(NS, "circle"), t = document.createElementNS(NS, "path");
        c.setAttribute("cx", "8"); c.setAttribute("cy", "8"); c.setAttribute("r", "8");
        t.setAttribute("d", "M4.4 8.3l2.4 2.4 4.8-5");
        s.appendChild(c); s.appendChild(t);
        return s;
    }
    function fontClass(p) { return p && p.verified ? "tid-font-" + (FONTS[p.name_font] ? p.name_font : "classic") : ""; }
    function nameLine(peer) {
        var line = el("span", "who-name");
        line.appendChild(el("strong", fontClass(peer), peer.name));
        if (peer.verified) line.appendChild(verifiedBadge());
        return line;
    }
    function peerAvatar(peer, online) {
        var a = avatar(peer.name, online, peer.avatar);
        if (peer.verified) {
            a.classList.add("av-owner");
            if (!safeUrl(peer.avatar)) a.firstChild.textContent = "\u03c0";      // built-in picture
        }
        return a;
    }
    function showRoomPeer(p) {
        var name = document.getElementById("roomName"), line = name.parentNode, av = document.getElementById("roomAvatar");
        var key = [p.name, p.avatar || "", p.verified ? 1 : 0, p.name_font || ""].join("|");
        room.peerName = p.name; room.peerVerified = !!p.verified; room.peerFont = fontClass(p);
        document.getElementById("chatRoom").classList.toggle("peer-verified", !!p.verified);
        if (name.getAttribute("data-key") === key) return;           // polled every few seconds: redraw only on change
        name.setAttribute("data-key", key);
        name.textContent = p.name; name.className = room.peerFont;
        var old = line.querySelector(".vbadge");
        if (old) old.remove();
        if (p.verified) line.appendChild(verifiedBadge());
        setPeerAvatar(p.name, p.avatar);
        av.classList.toggle("av-owner", !!p.verified);
        if (p.verified && !safeUrl(p.avatar)) av.textContent = "\u03c0";
    }
    function clearRoomPeer() {
        var name = document.getElementById("roomName"), old = name.parentNode.querySelector(".vbadge");
        name.textContent = ""; name.className = ""; name.removeAttribute("data-key");
        if (old) old.remove();
        document.getElementById("roomAvatar").classList.remove("av-owner");
        document.getElementById("chatRoom").classList.remove("peer-verified");
    }
    function skeletonRows(n) {
        list.textContent = "";
        for (var i = 0; i < n; i++) {
            var row = el("div", "chat-row sk");
            row.appendChild(el("div", "sk-av"));
            var mid = el("div", "mid");
            var a = el("div", "sk-l"), b = el("div", "sk-l");
            a.style.width = (45 + (i * 13) % 30) + "%";
            b.style.width = (60 + (i * 17) % 30) + "%";
            mid.appendChild(a); mid.appendChild(b);
            row.appendChild(mid);
            list.appendChild(row);
        }
    }
    function repaintList(fn) {          // redraw but keep the scroll position
        var st = list.scrollTop;
        list.textContent = "";
        fn();
        list.scrollTop = st;
    }

    function renderChats() {
        repaintList(function () {
            if (!state.chats.length) {
                list.appendChild(emptyNote("fa-comments", "No chats yet. Open " + (TEACHER ? "Students" : "People") + " and say hello."));
                return;
            }
            state.chats.forEach(function (c) {
                var row = el("button", "chat-row" + (c.id === state.conv ? " active" : "") + (c.unread ? " unread" : ""));
                row.type = "button";
                row.appendChild(peerAvatar(c.peer, Engine.online(c.peer.id, c.online)));
                var mid = el("div", "mid");
                var top = el("div", "top");
                top.appendChild(nameLine(c.peer));
                top.appendChild(el("span", "when", listTime(c.last_at)));
                mid.appendChild(top);
                var bot = el("div", "bot");
                if (c.last_mine && c.last_status) bot.appendChild(tick(c.last_status));
                bot.appendChild(el("span", "txt", c.last_text || "Say hello"));
                if (c.unread) bot.appendChild(el("span", "cbadge", c.unread > 99 ? "99+" : String(c.unread)));
                mid.appendChild(bot);
                row.appendChild(mid);
                row.addEventListener("click", function () { openRoom(c.id); });
                list.appendChild(row);
            });
        });
    }

    function renderRequests() {
        repaintList(function () {
            if (!state.requests.length) {
                list.appendChild(emptyNote("fa-user-clock", "No chat requests waiting."));
                return;
            }
            state.requests.forEach(function (r) {
                var row = el("div", "chat-row static");
                row.appendChild(avatar(r.name, false));
                var mid = el("div", "mid");
                mid.appendChild(el("strong", null, r.name));
                mid.appendChild(el("div", "bot", "wants to chat with you"));
                row.appendChild(mid);
                var acts = el("div", "acts");
                [["accept", "Accept", "btn btn-sm btn-primary"], ["reject", "Decline", "btn btn-sm btn-outline"]].forEach(function (a) {
                    var b = el("button", a[2], a[1]);
                    b.type = "button";
                    b.disabled = READONLY;
                    b.addEventListener("click", function () {
                        acts.querySelectorAll("button").forEach(function (x) { x.disabled = true; });
                        api("/api/chat/requests/" + r.id + "/" + a[0], { post: true }).then(function (res) {
                            if (res.ok) {
                                if (a[0] === "accept" && res.data.conversation_id) openRoom(res.data.conversation_id);
                                loadList();
                            } else {
                                toast("error", errMsg(res, "Could not answer"));
                                acts.querySelectorAll("button").forEach(function (x) { x.disabled = READONLY; });
                            }
                        });
                    });
                    acts.appendChild(b);
                });
                row.appendChild(acts);
                list.appendChild(row);
            });
        });
    }

    function renderPeople(people, hasNext) {
        if (state.page === 1) list.textContent = "";
        if (!people.length && state.page === 1) {
            list.appendChild(emptyNote("fa-user-group", state.q ? "No student found." : "No other students yet."));
        }
        people.forEach(function (p) {
            var row = el("div", "chat-row static");
            row.appendChild(avatar(p.name, !!p.online, p.avatar));
            var mid = el("div", "mid");
            var top = el("div", "top");
            top.appendChild(el("strong", null, p.name));
            if (!p.is_public) { var lock = ic("fa-lock"); lock.classList.add("lock"); lock.title = "Private account"; top.appendChild(lock); }
            mid.appendChild(top);
            var sub = p.class_name ? "Class " + p.class_name : "";
            if (p.online) sub += " · online";
            else if (p.last_seen) sub += " · last seen " + ago(p.last_seen);
            mid.appendChild(el("div", "bot", sub));
            row.appendChild(mid);
            var b = el("button", "btn btn-sm btn-primary");
            b.type = "button";
            if (p.conversation_id) { b.textContent = "Open"; b.addEventListener("click", function () { openRoom(p.conversation_id); }); }
            else if (p.request_received) { b.textContent = "See request"; b.addEventListener("click", function () { setTab("requests"); }); }
            else if (p.request_sent) { b.textContent = "Requested"; b.disabled = true; b.className = "btn btn-sm btn-outline"; }
            else if (!p.is_public) {
                b.textContent = "Request";
                b.className = "btn btn-sm btn-outline";
                b.disabled = READONLY;
                b.addEventListener("click", function () {
                    b.disabled = true;
                    api("/api/chat/requests", { body: { student_id: p.id } }).then(function (r) {
                        if (r.ok) { b.textContent = "Requested"; toast("success", "Request sent."); }
                        else { b.disabled = false; toast("error", errMsg(r, "Could not send")); }
                    });
                });
            } else {
                b.textContent = "Message";
                b.disabled = READONLY;
                b.addEventListener("click", function () {
                    b.disabled = true;
                    api("/api/chat/start", { body: { student_id: p.id } }).then(function (r) {
                        if (r.ok) openRoom(r.data.conversation_id);
                        else { b.disabled = false; toast("error", errMsg(r, "Could not open")); }
                    });
                });
            }
            row.appendChild(b);
            list.appendChild(row);
        });
        moreBox.hidden = !hasNext;
    }

    function loadList(showSkeleton) {
        moreBox.hidden = true;
        var token = ++state.req, tab = state.tab;
        if (showSkeleton && state.page === 1) skeletonRows(6);
        if (tab === "people") {
            api("/api/chat/people?page=" + state.page + "&q=" + encodeURIComponent(state.q)).then(function (r) {
                if (token !== state.req || state.tab !== "people") return;      // a newer request / tab won
                if (r.ok) renderPeople(r.data.people, r.data.has_next);
                else { list.textContent = ""; list.appendChild(emptyNote("fa-wifi", errMsg(r, "Could not load"))); }
            });
            return;
        }
        api("/api/chat/chats").then(function (r) {
            if (token !== state.req || state.tab !== tab) return;
            if (!r.ok) {
                if (showSkeleton) { list.textContent = ""; list.appendChild(emptyNote("fa-wifi", errMsg(r, "Could not load chats"))); }
                return;
            }
            state.chats = r.data.chats;
            state.requests = r.data.requests;
            badge("tabBadgeChats", state.chats.reduce(function (n, c) { return n + c.unread; }, 0));
            badge("tabBadgeReq", state.requests.length);
            if (state.tab === "requests") renderRequests(); else renderChats();
        });
    }
    document.getElementById("chatMoreBtn").addEventListener("click", function () { state.page += 1; loadList(); });
    function startListTimer() {
        clearInterval(listTimer);
        listTimer = setInterval(function () { if (visible() && state.tab !== "people") loadList(); }, 8000);
    }

    /* ---------- local cache (IndexedDB) + Clear Chat state ---------- */
    var ME = parseInt(app.getAttribute("data-me") || "0", 10);
    var store = (!READONLY && window.ChatStore) ? window.ChatStore(ME) : null;
    var AUTO_CACHE_BYTES = 15 * 1024 * 1024;           // bigger videos / files are not downloaded just to be cached
    var blobChain = Promise.resolve(), localUrls = [];
    function cacheMessages(cid, msgs) {
        if (!store) return;
        var real = msgs.filter(function (m) { return typeof m.id === "number"; });
        store.put(cid, real);
        real.forEach(function (m) {
            var a = m.attachment;
            if (!a || (a.size || 0) > AUTO_CACHE_BYTES || typeof window.indexedDB === "undefined") return;
            var url = a.kind === "image" ? safeUrl(a.url) : a.url;
            if (!url) return;
            blobChain = blobChain.then(function () {
                return store.blob(cid, m.id).then(function (have) {
                    if (have) return null;
                    return fetch(url, a.kind === "image" ? { mode: "cors", credentials: "omit" } : { credentials: "same-origin" })
                        .then(function (r) { return r.ok ? r.blob() : null; })
                        .then(function (b) { return b && b.size <= AUTO_CACHE_BYTES ? store.setBlob(cid, m.id, b) : null; });
                });
            }).catch(function () { /* caching is optional */ });
        });
    }
    // Saved copies of messages the server did not return (or all of them when it cannot be reached).
    function withLocalBlobs(cid, msgs) {
        return Promise.all(msgs.map(function (m) {
            if (!m.attachment) return m;
            return store.blob(cid, m.id).then(function (b) {
                if (b) { m.attachment.localUrl = URL.createObjectURL(b); localUrls.push(m.attachment.localUrl); }
                return m;
            });
        }));
    }
    function savedCopies(cid, d) {
        if (!store) return Promise.resolve([]);
        var have = {}, hidden = {}, first = d.messages.length ? d.messages[0].id : 0;
        d.messages.forEach(function (m) { have[m.id] = true; });
        (d.hidden_ids || []).forEach(function (id) { hidden[id] = true; });
        store.remove(cid, d.hidden_ids || []);
        return store.all(cid).then(function (rows) {
            return withLocalBlobs(cid, rows.filter(function (m) {
                return !have[m.id] && !hidden[m.id] && m.id > (d.cleared_upto || 0) && (!d.has_more || (first && m.id > first));
            }));
        });
    }
    // The server's "epoch" changes when this chat is cleared (any device) or restored: drop the old copy first.
    function syncCache(cid, epoch) {
        if (!store || epoch === undefined) return Promise.resolve();
        return store.meta(cid).then(function (meta) {
            var old = meta ? meta.epoch : null;
            var wipe = old !== null && old !== epoch;
            return (wipe ? store.wipe(cid) : Promise.resolve()).then(function () {
                return store.setMeta(cid, { epoch: epoch });
            });
        });
    }
    // Start this room again. ``drop`` = cleared or restored, so the saved copy is stale. Without it (the server is back after
    // being unreachable) the copy is kept and the normal epoch check decides.
    function reloadRoom(cid, drop) {
        var wipe = (drop && store) ? store.wipe(cid) : Promise.resolve();
        wipe.then(function () {
            if (!room || room.id !== cid) return;
            clearInterval(pollTimer);
            room = null;
            openRoom(cid, false);
            loadList();
        });
    }

    /* ---------- room ---------- */
    var msgsBox = document.getElementById("roomMsgs"), items = document.getElementById("roomItems");
    var form = document.getElementById("roomForm"), text = document.getElementById("roomText");
    var sendBtn = document.getElementById("roomSend"), jump = document.getElementById("roomJump");
    var typingBox = document.getElementById("roomTyping"), older = document.getElementById("roomOlder");
    var room = null, pollTimer = null, typingSent = 0, typingStop = null;

    function resetRoom(cid) {
        localUrls.forEach(function (u) { URL.revokeObjectURL(u); });
        localUrls = [];
        room = { id: cid, epoch: undefined, videos: {}, byId: {}, pending: [], fresh: {}, after: 0, firstId: 0, since: null, peerName: "", hasMore: false,
                 busy: false, seenSent: 0, sel: [], deleting: false, stick: true, unseenBelow: 0, loaded: false, reply: null, editing: null, file: null };
        items.textContent = "";
        clearComposerState();
        typingBox.hidden = true;
        jump.hidden = true;
        older.hidden = true;
        syncSelUI();
    }
    function nearBottom() { return msgsBox.scrollHeight - msgsBox.scrollTop - msgsBox.clientHeight < 120; }
    function toBottom() {
        msgsBox.scrollTop = msgsBox.scrollHeight;
        if (room) { room.stick = true; room.unseenBelow = 0; }
        updateJump();
    }
    function updateJump() {
        if (!room) return;
        var away = !nearBottom();
        jump.hidden = !away;
        var c = document.getElementById("roomJumpCount");
        c.hidden = !(away && room.unseenBelow);
        c.textContent = String(room.unseenBelow);
    }
    msgsBox.addEventListener("scroll", function () {
        if (!room) return;
        room.stick = nearBottom();
        if (room.stick) room.unseenBelow = 0;
        updateJump();
    }, { passive: true });
    jump.addEventListener("click", toBottom);

    function allMessages() {
        var arr = Object.keys(room.byId).map(function (k) { return room.byId[k]; });
        arr.sort(function (a, b) { return a.id - b.id; });
        return arr.concat(room.pending);
    }
    function fmtSize(n) {
        if (!n) return "";
        return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
    }
    function quoteBlock(m) {
        var r = m.reply;
        var q = el("div", "quote" + (r.mine ? " q-mine" : ""));
        var tx = el("div", "q-txt");
        tx.appendChild(r.mine ? el("strong", null, "You")
            : nameLine({ name: room.peerName || PEER_TITLE, verified: room.peerVerified, name_font: (room.peerFont || "").slice(9) }));
        tx.appendChild(el("span", null, r.gone ? "Message no longer available" : r.deleted ? "This message was deleted" : (r.text || "")));
        q.appendChild(tx);
        if (!r.deleted) {                                  // photo -> small picture, document -> file icon
            var th = r.kind === "image" ? (safeUrl(r.thumb) || (/^blob:/.test(r.thumb || "") ? r.thumb : "")) : "";
            if (th) { var im = el("img", "q-thumb"); im.src = th; im.alt = ""; im.loading = "lazy"; im.draggable = false; q.appendChild(im); }
            else if (r.kind === "image" || r.kind === "file") { var qi = el("div", "q-ic"); qi.appendChild(ic(r.kind === "image" ? "fa-image" : "fa-file-lines")); q.appendChild(qi); }
        }
        q.addEventListener("click", function (e) { e.stopPropagation(); jumpTo(r.id); });
        return q;
    }
    function attachmentBlock(m) {
        var a = m.attachment;
        if (!a) return null;
        if (a.kind === "video") {
            var vsrc = a.localUrl || (m.pending ? (a.blob || "") : a.url);
            var v = room.videos[m.id];
            if (!v || v.getAttribute("src") !== vsrc) {          // keep the element so polling never restarts playback
                v = room.videos[m.id] = el("video", "att-video");
                v.controls = true; v.preload = "metadata"; v.setAttribute("playsinline", ""); v.setAttribute("src", vsrc);
                v.setAttribute("aria-label", a.name || "Video");
            }
            return v;
        }
        if (a.kind === "image") {
            var src = a.localUrl || safeUrl(a.url) || (m.pending && /^blob:/.test(a.url || "") ? a.url : "");
            if (!src) return null;
            var link = el("a", "att-img");
            link.href = safeUrl(a.full) || src; link.target = "_blank"; link.rel = "noopener noreferrer";
            var im = el("img");
            im.src = src; im.alt = a.name || "Photo";
            if (a.localUrl) link.href = a.localUrl; im.loading = "lazy"; im.decoding = "async";
            link.appendChild(im);
            return link;
        }
        var f = el("a", "att-file");
        if (!m.pending) { f.href = a.localUrl || a.url; f.setAttribute("download", a.name || "file"); }
        f.appendChild(ic("fa-file-lines"));
        var t = el("span", "att-t");
        t.appendChild(el("strong", null, a.name || "File"));
        t.appendChild(el("small", null, fmtSize(a.size)));
        f.appendChild(t);
        return f;
    }
    function bubble(m, pos) {
        var cls = "msg " + (m.mine ? "mine" : "theirs") + " g-" + pos + (m.deleted ? " deleted" : "");
        if (m.pending) cls += m.failed ? " failed" : " pending";
        if (room.fresh[m.id]) cls += " fresh";
        if (isSel(m.id)) cls += " sel";
        var b = el("div", cls);
        b.setAttribute("data-id", m.id);
        if (m.reply && !m.deleted) b.appendChild(quoteBlock(m));
        var att = m.deleted ? null : attachmentBlock(m);
        if (att) b.appendChild(att);
        if (m.deleted || m.body) {
            var body = el("div", "body");
            if (m.deleted) body.textContent = "This message was deleted"; else fillText(body, m.body);
            b.appendChild(body);
        }
        var meta = el("div", "meta");
        if (m.ai && !m.deleted) meta.appendChild(el("span", "edited", "AI-generated"));
        if (m.edited && !m.deleted) meta.appendChild(el("span", "edited", "edited"));
        meta.appendChild(el("span", null, clock(m.created_at)));
        if (m.pending) {
            var clk = el("span", "tick pending"); clk.appendChild(ic(m.failed ? "fa-circle-exclamation" : "fa-clock")); meta.appendChild(clk);
        } else if (m.mine && !m.deleted) {
            meta.appendChild(tick(Engine.status(m)));
        }
        b.appendChild(meta);
        if (m.pending && !m.failed && m.file) {
            var prog = el("progress", "up-progress");
            prog.max = 100; prog.value = m.progress || 0;
            prog.setAttribute("aria-label", "Uploading");
            b.appendChild(prog);
        }
        if (m.pending && m.failed) {
            var retry = el("button", "btn btn-sm btn-outline retry", "Not sent - tap to retry");
            retry.type = "button";
            retry.addEventListener("click", function (e) { e.stopPropagation(); m.failed = false; render(); attempt(room.id, m, 0); });
            b.appendChild(retry);
        }
        return b;
    }
    function jumpTo(id) {
        var n = items.querySelector('.msg[data-id="' + id + '"]');
        if (!n) { toast("info", "That message is further up. Load older messages first."); return; }
        n.scrollIntoView({ block: "center", behavior: "smooth" });
        n.classList.add("flash");
        setTimeout(function () { n.classList.remove("flash"); }, 1400);
    }
    /* ---------- reply / edit bar and attachment chip ---------- */
    var bar = document.getElementById("roomBar"), barTitle = document.getElementById("barTitle"), barText = document.getElementById("barText");
    var barIcon = document.getElementById("barIcon");
    var attachBox = document.getElementById("roomAttach"), fileInput = document.getElementById("roomFile");
    var attachBtn = document.getElementById("roomAttachBtn");
    function previewOf(m) {
        if (m.deleted) return "";
        if (m.attachment) return m.attachment.kind === "image" ? "Photo" : m.attachment.kind === "video" ? "Video" : (m.attachment.name || "File");
        return (m.body || "").slice(0, 100);
    }
    function showBar(icon, title, txt, thumb) {
        barIcon.textContent = "";
        var tsrc = thumb ? (safeUrl(thumb) || "") : "";
        if (tsrc) { var ti = el("img", "bar-thumb"); ti.src = tsrc; ti.alt = ""; ti.draggable = false; barIcon.appendChild(ti); }
        else barIcon.appendChild(ic(icon));
        barTitle.textContent = title;
        barText.textContent = txt;
        bar.hidden = false;
    }
    function cancelBar() {
        if (room) { if (room.editing) { text.value = ""; grow(); } room.reply = null; room.editing = null; }
        bar.hidden = true;
        syncSend();
        attachBtn.disabled = READONLY;
    }
    function startReply(m) {
        if (room.editing) { text.value = ""; grow(); room.editing = null; }
        room.reply = m;
        showBar("fa-reply", m.mine ? "Replying to yourself" : "Replying to " + (room.peerName || PEER_WORD), previewOf(m),
                m.attachment && m.attachment.kind === "image" ? m.attachment.url : null);
        attachBtn.disabled = READONLY;
        text.focus();
    }
    function startEdit(m) {
        clearFile();
        room.reply = null;
        room.editing = m;
        showBar("fa-pen", "Editing message", m.body.slice(0, 100));
        attachBtn.disabled = true;
        text.value = m.body;
        grow();
        syncSend();
        text.focus();
    }
    function clearFile() {
        if (room && room.file) { if (room.file.url) URL.revokeObjectURL(room.file.url); room.file = null; }
        attachBox.hidden = true;
        fileInput.value = "";
        document.getElementById("attachThumb").hidden = true;
        document.getElementById("attachIcon").hidden = true;
        var av = document.getElementById("attachVideo");
        if (av) { av.hidden = true; av.removeAttribute("src"); }
        [galleryInput, cameraInput].forEach(function (i) { if (i) i.value = ""; });
    }
    function clearComposerState() {
        if (typeof bar === "undefined") return;
        bar.hidden = true;
        attachBox.hidden = true;
        fileInput.value = "";
        text.value = "";
        grow();
        attachBtn.disabled = READONLY;
    }
    var galleryInput = document.getElementById("roomGallery"), cameraInput = document.getElementById("roomCamera");
    var attachMenu = document.getElementById("attachMenu");
    function limitMb(name, fallback) { return parseInt(app.getAttribute(name), 10) || fallback; }
    function pickFile(f) {
        if (!f || !room) return;
        var isImg = /^image\/(jpeg|png|webp|gif)$/.test(f.type);
        var isVid = /\.(mp4|m4v|mov|webm)$/i.test(f.name);
        var mb = isImg ? limitMb("data-max-image", 10) : isVid ? limitMb("data-max-video", 50) : 10;
        function refuse(msg) { toast("error", msg); clearFile(); syncSend(); }
        if (f.size > mb * 1024 * 1024) { refuse((isImg ? "The picture" : isVid ? "The video" : "The file") + " is larger than " + mb + " MB."); return; }
        if (!f.size) { refuse("The file is empty."); return; }
        clearFile();
        room.file = { file: f, isImage: isImg, isVideo: isVid, url: (isImg || isVid) ? URL.createObjectURL(f) : null };
        var th = document.getElementById("attachThumb"), icn = document.getElementById("attachIcon"), av = document.getElementById("attachVideo");
        th.hidden = !isImg; icn.hidden = isImg || isVid;
        if (isImg) th.src = room.file.url;
        if (av) { av.hidden = !isVid; if (isVid) av.src = room.file.url; }
        document.getElementById("attachName").textContent = f.name;
        document.getElementById("attachSize").textContent = fmtSize(f.size);
        attachBox.hidden = false;
        syncSend();
        text.focus();
    }
    function closeAttachMenu() { if (attachMenu) { attachMenu.hidden = true; attachBtn.setAttribute("aria-expanded", "false"); } }
    attachBtn.addEventListener("click", function (e) {
        if (READONLY || !room || room.editing) return;
        e.stopPropagation();
        if (!attachMenu) { fileInput.click(); return; }
        attachMenu.hidden = !attachMenu.hidden;
        attachBtn.setAttribute("aria-expanded", attachMenu.hidden ? "false" : "true");
    });
    if (attachMenu) {
        if (hoverDevice.matches) attachMenu.querySelector('[data-pick="roomCamera"]').hidden = true;     // desktop: no camera capture
        attachMenu.addEventListener("click", function (e) {
            var b = e.target.closest("[data-pick]");
            if (!b) return;
            closeAttachMenu();
            document.getElementById(b.getAttribute("data-pick")).click();
        });
        document.addEventListener("click", function (e) { if (!attachMenu.hidden && !e.target.closest("#attachMenu")) closeAttachMenu(); });
        document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeAttachMenu(); });
    }
    [fileInput, galleryInput, cameraInput].forEach(function (input) {
        if (input) input.addEventListener("change", function () { pickFile(input.files && input.files[0]); });
    });
    document.getElementById("attachRemove").addEventListener("click", function () { clearFile(); syncSend(); });
    document.getElementById("barCancel").addEventListener("click", cancelBar);

    /* ======================= message selection (WhatsApp style) =======================
       Long press (touch / pen) or right click / Ctrl+click (mouse) selects a message. While at least one message is selected a plain
       tap (or click) on any message toggles it, and the selection toolbar replaces the chat header. The selection lives in room.sel
       (message ids in the order they were selected), NOT in the DOM, so polling and re-renders never lose it. Only messages that the
       server knows (numeric id) can be selected: pending / failed ones are skipped, so no backend call can ever use a fake id.
       Everything uses the existing endpoints (/hide, /delete, /edit) and the existing reply / edit composer. */
    var LONG_PRESS_MS = 450, MOVE_LIMIT = 10;              // a finger that moves more than 10 px is a scroll, not a long press
    var selBar = document.getElementById("selBar"), selCount = document.getElementById("selCount");
    var selReply = document.getElementById("selReply"), selEdit = document.getElementById("selEdit"), selDelete = document.getElementById("selDelete");
    var selMore = document.getElementById("selMore"), selMenu = document.getElementById("selMenu"), selCopy = document.getElementById("selCopy");
    var g = null, suppressClick = false, suppressTimer = null, selDialog = null;

    function selectable(m) { return !!m && !READONLY && !m.pending && typeof m.id === "number"; }
    function isSel(id) { return !!room && room.sel.indexOf(id) >= 0; }
    function selMsgs() {                                      // selected messages, in selection order
        if (!room) return [];
        return room.sel.map(function (id) { return room.byId[id]; }).filter(Boolean);
    }
    function paintSel() {                                     // update classes in place (the nodes stay alive during a gesture)
        var on = {};
        if (room) room.sel.forEach(function (id) { on[id] = true; });
        items.querySelectorAll(".msg-row").forEach(function (row) {
            var id = parseInt(row.getAttribute("data-id"), 10), v = !!on[id];
            row.classList.toggle("sel", v);
            var b = row.querySelector(".msg");
            if (b) b.classList.toggle("sel", v);
        });
    }
    function copyTexts(list) {
        var sorted = list.filter(function (m) { return !m.deleted && m.body; }).sort(function (a, b) { return a.id - b.id; });
        if (!sorted.length) return "";
        if (sorted.length === 1) return sorted[0].body;
        return sorted.map(function (m) { return "[" + clock(m.created_at) + "] " + (m.mine ? "You" : (room.peerName || PEER_TITLE)) + ": " + m.body; }).join("\n");
    }
    function closeSelMenu() { selMenu.hidden = true; selMore.setAttribute("aria-expanded", "false"); }
    function syncSelUI() {                                    // toolbar visibility + which buttons are enabled
        var list = selMsgs(), n = list.length, one = n === 1 ? list[0] : null;
        var on = n > 0 && !!room;
        roomBox.classList.toggle("selecting", on);
        selBar.hidden = !on;
        if (!on) { closeSelMenu(); return; }
        selCount.textContent = String(n);
        selBar.setAttribute("aria-label", n + " selected");
        function setOn(btn, enabled) { btn.disabled = !enabled || room.deleting; }
        setOn(selReply, !!one && !one.deleted);
        setOn(selEdit, !!one && one.mine && !one.deleted && (one.kind || "text") === "text");
        setOn(selDelete, n > 0);
        setOn(selMore, true);
        selCopy.hidden = !copyTexts(list);
        if (selCopy.hidden) closeSelMenu();
    }
    function setSel(ids) {
        if (!room) return;
        room.sel = ids;
        paintSel();
        syncSelUI();
    }
    function clearSel() { setSel([]); closeSelDialog(); }
    function toggleSel(id) {
        if (!room || room.deleting) return;
        var i = room.sel.indexOf(id);
        setSel(i >= 0 ? room.sel.filter(function (x) { return x !== id; }) : room.sel.concat([id]));
    }
    function ensureSel(id) {
        if (!room || room.deleting || isSel(id)) return;
        var m = room.byId[id];
        if (!selectable(m)) return;
        if (document.activeElement === text) text.blur();    // WhatsApp hides the keyboard when selecting
        try { var g = window.getSelection && window.getSelection(); if (g && g.removeAllRanges) g.removeAllRanges(); } catch (e) { /* ignore */ }
        setSel(room.sel.concat([id]));
        try { if (navigator.vibrate) navigator.vibrate(12); } catch (e) { /* optional */ }
    }
    function rowOf(target) {
        var row = target && target.closest ? target.closest(".msg-row") : null;
        if (!row || !items.contains(row)) return null;
        var id = parseInt(row.getAttribute("data-id"), 10);
        return isNaN(id) ? null : { row: row, id: id };
    }
    function cancelPress() { endGesture(false); }
    function eatNextClick() {                                  // the click that follows a long press must not open links / images
        suppressClick = true;
        clearTimeout(suppressTimer);
        suppressTimer = setTimeout(function () { suppressClick = false; }, 700);
    }
    /* One touch gesture engine for the whole message list. A finger that stays put for 450 ms = long press (select).
       A finger that moves right, mostly sideways = swipe to reply. A finger that moves up/down is plain scrolling (the rows have
       touch-action: pan-y, so the browser keeps the vertical scroll and we never fight it). Moving left does nothing. While a
       selection is open the swipe is off and a tap toggles instead. */
    var SWIPE_START = 8, SWIPE_TRIGGER = 56, SWIPE_MAX = 72;
    function swipable(m) { return selectable(m) && !m.deleted; }
    function swipeNodes() {                                  // (re)find the bubble + arrow, also after a re-render mid-swipe
        if (!g || g.mode !== "h") return;
        if (!g.bubble || !g.bubble.isConnected) {
            var row = items.querySelector('.msg-row[data-id="' + g.id + '"]');
            g.bubble = row ? row.querySelector(".msg") : null;
            g.arrow = null;
            if (g.bubble) g.bubble.classList.add("swiping");
        }
        if (g.bubble && !g.arrow) {
            var a = el("div", "swipe-ic"); a.appendChild(ic("fa-reply")); a.setAttribute("aria-hidden", "true");
            g.bubble.appendChild(a); g.arrow = a;
        }
    }
    function paintSwipe(dx) {
        swipeNodes();
        if (!g || !g.bubble) return;
        var x = Math.max(0, dx), shown = x <= SWIPE_TRIGGER ? x : Math.min(SWIPE_MAX, SWIPE_TRIGGER + (x - SWIPE_TRIGGER) * 0.35);
        var prog = Math.min(1, x / SWIPE_TRIGGER);
        g.bubble.style.transform = "translateX(" + shown + "px)";
        if (g.arrow) {
            g.arrow.style.opacity = String(prog);
            g.arrow.style.transform = "translateY(-50%) scale(" + (0.55 + 0.45 * prog) + ")";
            var armed = x >= SWIPE_TRIGGER;
            g.arrow.classList.toggle("armed", armed);
            if (armed && !g.armed) { try { if (navigator.vibrate) navigator.vibrate(10); } catch (e) { /* optional */ } }
            g.armed = armed;
        }
    }
    function endGesture(commit) {
        var cur = g;
        if (!cur) return;
        g = null;
        if (cur.timer) clearTimeout(cur.timer);
        window.removeEventListener("pointermove", gMove);
        window.removeEventListener("pointerup", gUp);
        window.removeEventListener("pointercancel", gCancel);
        if (cur.mode === "h") {
            var b = cur.bubble, a = cur.arrow;
            if (b) { b.classList.remove("swiping"); b.style.transform = ""; }
            if (a) { a.style.opacity = "0"; setTimeout(function () { if (a.parentNode) a.remove(); }, 240); }
            if (commit && cur.dx >= SWIPE_TRIGGER && room) {
                var m = room.byId[cur.id];
                if (swipable(m) && !room.sel.length) startReply(m);
            }
        }
    }
    function gMove(e) {
        if (!g || e.pointerId !== g.pid) return;
        var dx = e.clientX - g.x, dy = e.clientY - g.y;
        if (g.mode === "") {
            if (Math.abs(dx) < SWIPE_START && Math.abs(dy) < SWIPE_START) return;       // still a finger resting
            if (g.timer) { clearTimeout(g.timer); g.timer = null; }                      // moved: never a long press
            var m = room && room.byId[g.id];
            if (room && !room.sel.length && swipable(m) && dx > 0 && dx > Math.abs(dy) * 1.5) { g.mode = "h"; g.bubble = null; swipeNodes(); }
            else g.mode = "x";                                                           // scrolling, left swipe, or selection mode: nothing to do
        }
        if (g.mode === "h") { g.dx = dx; paintSwipe(dx); }
    }
    function gUp(e) { if (g && e.pointerId === g.pid) endGesture(true); }
    function gCancel(e) { if (g && e.pointerId === g.pid) endGesture(false); }
    items.addEventListener("pointerdown", function (e) {
        endGesture(false);
        if (READONLY || !room || room.deleting) return;
        if (e.pointerType === "mouse") return;                 // mouse: right click / Ctrl+click instead (below); no swipe on desktop
        if (e.isPrimary === false) return;
        var hit = rowOf(e.target);
        if (!hit || !selectable(room.byId[hit.id]) || e.target.closest("video")) return;
        var p = { id: hit.id, pid: e.pointerId, x: e.clientX, y: e.clientY, mode: "", dx: 0, timer: null, bubble: null, arrow: null, armed: false };
        p.timer = setTimeout(function () {
            if (g !== p) return;
            p.timer = null; p.mode = "x";
            ensureSel(p.id);
            eatNextClick();
        }, LONG_PRESS_MS);
        g = p;
        window.addEventListener("pointermove", gMove);
        window.addEventListener("pointerup", gUp);
        window.addEventListener("pointercancel", gCancel);
    });
    items.addEventListener("contextmenu", function (e) {      // no browser menu on a message; right click / Android long press selects
        var hit = rowOf(e.target);
        if (!hit || READONLY) return;
        e.preventDefault();
        if (room && selectable(room.byId[hit.id])) { cancelPress(); ensureSel(hit.id); eatNextClick(); }
    });
    items.addEventListener("selectstart", function (e) { if ((room && room.sel.length) || g || suppressClick) e.preventDefault(); });
    items.addEventListener("dragstart", function (e) { if (e.target && e.target.closest && e.target.closest(".msg-row")) e.preventDefault(); });
    items.addEventListener("click", function (e) {
        if (suppressClick) { suppressClick = false; e.preventDefault(); e.stopPropagation(); return; }
        if (READONLY || !room) return;
        var hit = rowOf(e.target);
        if (!hit || !selectable(room.byId[hit.id])) return;
        if (e.target.closest("a, button, video, .quote")) return;     // links, attachments, retry and reply quotes keep their normal click
        if (room.sel.length) toggleSel(hit.id);
        else if (e.ctrlKey || e.metaKey) ensureSel(hit.id);   // desktop shortcut for "start selecting"
    }, true);

    /* ---------- toolbar actions ---------- */
    document.getElementById("selClose").addEventListener("click", clearSel);
    selReply.addEventListener("click", function () {
        var l = selMsgs();
        if (l.length !== 1 || l[0].deleted) return;
        var m = l[0];
        clearSel();
        startReply(m);
    });
    selEdit.addEventListener("click", function () {
        var l = selMsgs();
        if (l.length !== 1 || !l[0].mine || l[0].deleted || (l[0].kind || "text") !== "text") return;
        var m = l[0];
        clearSel();
        startEdit(m);
    });
    selMore.addEventListener("click", function (e) {
        e.stopPropagation();
        var open = selMenu.hidden;
        selMenu.hidden = !open;
        selMore.setAttribute("aria-expanded", open ? "true" : "false");
    });
    selCopy.addEventListener("click", function () {
        var t = copyTexts(selMsgs());
        closeSelMenu();
        if (!t) return;
        function ok() { toast("success", "Copied"); clearSel(); }
        function legacy() {
            try {
                var ta = el("textarea"); ta.value = t; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
                document.body.appendChild(ta); ta.select();
                var done = document.execCommand && document.execCommand("copy");
                ta.remove();
                if (done) ok(); else toast("error", "Could not copy");
            } catch (e) { toast("error", "Could not copy"); }
        }
        if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(t).then(ok, legacy); else legacy();
    });
    document.addEventListener("click", function (e) { if (!selMenu.hidden && !(e.target.closest && e.target.closest("#selMenu, #selMore"))) closeSelMenu(); });
    document.addEventListener("keydown", function (e) {
        if (e.key !== "Escape" || !room) return;
        if (selDialog) { closeSelDialog(); return; }
        if (!selMenu.hidden) { closeSelMenu(); return; }
        if (room.sel.length) clearSel();
    });

    /* ---------- delete (one or many) ---------- */
    function closeSelDialog() { if (selDialog) { selDialog.remove(); selDialog = null; } }
    function askDelete(list) {                                // resolves "me", "all" or null (cancel)
        closeSelDialog();
        return new Promise(function (resolve) {
            var everyone = list.every(function (m) { return m.mine && !m.deleted; });    // never offered for someone else's message
            var ov = el("div", "sel-dialog-ov"), card = el("div", "sel-dialog");
            ov.setAttribute("role", "dialog"); ov.setAttribute("aria-modal", "true");
            var title = list.length === 1 ? "Delete message?" : "Delete " + list.length + " messages?";
            var h = el("h3", null, title); h.id = "selDialogTitle"; ov.setAttribute("aria-labelledby", "selDialogTitle");
            card.appendChild(h);
            function finish(v) { closeSelDialog(); resolve(v); }
            function btn(label, cls, v) { var b = el("button", cls, label); b.type = "button"; b.addEventListener("click", function () { finish(v); }); card.appendChild(b); return b; }
            var first = null;
            if (everyone) first = btn("Delete for everyone", "danger", "all");
            var me = btn("Delete for me", everyone ? "" : "danger", "me");
            if (!first) first = me;
            btn("Cancel", "cancel", null);
            ov.appendChild(card);
            ov.addEventListener("click", function (e) { if (e.target === ov) finish(null); });
            document.body.appendChild(ov);
            selDialog = ov;
            try { first.focus(); } catch (e) { /* ignore */ }
        });
    }
    function deleteOne(m, mode) {                             // same endpoints and same local effect as the old single-message menu
        var url = "/api/chat/messages/" + m.id + (mode === "all" ? "/delete" : "/hide");
        return api(url, { post: true }).then(function (r) {
            if (!r.ok) return { ok: false, message: errMsg(r, "Could not delete") };
            if (!room) return { ok: true };
            if (mode === "all") { m.deleted = true; m.body = ""; m.attachment = null; m.reply = null; syncQuotes(m); if (room.editing === m) cancelBar(); }
            else { delete room.byId[m.id]; if (store) store.remove(room.id, [m.id]); }
            if (store && mode === "all") store.put(room.id, [m]);
            return { ok: true };
        });
    }
    selDelete.addEventListener("click", function () {
        var list = selMsgs();
        if (!list.length || !room || room.deleting) return;
        var r0 = room;
        askDelete(list).then(function (mode) {
            if (!mode || room !== r0 || r0.deleting) return;
            var targets = selMsgs().filter(function (m) { return mode === "me" || (m.mine && !m.deleted); });     // re-checked: "everyone" only for own messages
            if (!targets.length) return;
            r0.deleting = true;
            syncSelUI();
            var failed = 0, firstErr = "";
            targets.reduce(function (chain, m) {                // one request at a time, in order
                return chain.then(function () {
                    if (room !== r0) return null;
                    return deleteOne(m, mode).then(function (res) {
                        if (res.ok) r0.sel = r0.sel.filter(function (x) { return x !== m.id; });
                        else { failed++; if (!firstErr) firstErr = res.message; }
                    });
                });
            }, Promise.resolve()).then(function () {
                r0.deleting = false;
                if (room !== r0) return;
                render();
                loadList();
                if (failed) toast("error", failed === targets.length ? firstErr : failed + " of " + targets.length + " messages could not be deleted");
            });
        });
    });

    /* Rebuild the whole message list (grouping + day chips are computed here, so older/new/updated all look right).
       mode: "bottom" = jump to latest, "anchor" = keep what the reader is looking at (older messages loaded above). */
    function render(mode) {
        if (!room) return;
        var stick = mode === "bottom" || room.stick, prevH = msgsBox.scrollHeight, prevTop = msgsBox.scrollTop;
        var msgs = allMessages(), frag = document.createDocumentFragment(), lastDay = "";
        if (room.sel.length) room.sel = room.sel.filter(function (id) { return selectable(room.byId[id]); });   // gone (hidden elsewhere) -> leave selection
        if (!msgs.length && room.loaded) {
            var hi = el("div", "room-hello");
            hi.appendChild(ic("fa-hand"));
            hi.appendChild(el("div", null, "No messages yet. Say hello" + (room.peerName ? " to " + room.peerName : "") + "."));
            frag.appendChild(hi);
        }
        msgs.forEach(function (m, i) {
            var prev = msgs[i - 1], next = msgs[i + 1];
            if (dayKey(m.created_at) !== lastDay) {
                var d = el("div", "day"); d.appendChild(el("span", null, dayLabel(m.created_at)));
                frag.appendChild(d);
                lastDay = dayKey(m.created_at);
                prev = null;
            }
            function joins(a, b) {
                return a && b && a.mine === b.mine && dayKey(a.created_at) === dayKey(b.created_at) &&
                    Math.abs(new Date(b.created_at) - new Date(a.created_at)) < 5 * 60 * 1000;
            }
            var withPrev = joins(prev, m), withNext = joins(m, next);
            var pos = withPrev ? (withNext ? "mid" : "last") : (withNext ? "first" : "single");
            var row = el("div", "msg-row" + (isSel(m.id) ? " sel" : "") + (selectable(m) ? " pick" : ""));
            row.setAttribute("data-id", m.id);
            row.appendChild(bubble(m, pos));
            frag.appendChild(row);
        });
        items.textContent = "";
        items.appendChild(frag);
        room.fresh = {};
        if (mode === "anchor") msgsBox.scrollTop = prevTop + (msgsBox.scrollHeight - prevH);
        else if (stick) toBottom();
        else msgsBox.scrollTop = prevTop;
        updateJump();
        syncSelUI();
    }
    function setPeerAvatar(name, url) {
        var av = document.getElementById("roomAvatar");
        av.textContent = initials(name);
        av.style.setProperty("--h", hue(name));
        url = safeUrl(url);
        if (url) {
            var im = el("img");
            im.src = url; im.alt = ""; im.decoding = "async";
            im.addEventListener("error", function () { im.remove(); av.textContent = initials(name); });
            av.textContent = "";
            av.appendChild(im);
        }
    }
    function renderPeer(p) {
        if (!p || !room) return;
        if (p.id) room.peerId = p.id;
        room.lastPeer = p;
        if (room.peerId) p = Engine.mergePeer(room.peerId, p);          // adds engine presence; never reveals what the peer hides
        var st = document.getElementById("roomStatus");
        if (p.name) showRoomPeer(p);
        var typing = !!p.typing;
        st.classList.toggle("online", !!p.online && !typing);
        st.classList.toggle("typing", typing);
        st.textContent = typing ? "typing…" : (p.online ? "online" : (p.last_seen ? "last seen " + ago(p.last_seen) : "offline"));
        var was = typingBox.hidden;
        typingBox.hidden = !typing;
        if (typing && was && room.stick) toBottom();
    }
    // Tell the status engine what SQLite already stored: incoming messages that are delivered / seen. Silent no-op when the engine is off.
    function ackIncoming(fresh) {
        if (!room || READONLY) return;
        var del = [], seen = [];
        Object.keys(room.byId).forEach(function (k) {
            var m = room.byId[k];
            if (m.mine || typeof m.id !== "number" || m.deleted) return;
            if (m.status === "delivered" || m.status === "seen") del.push(m.id);
            if (m.status === "seen") seen.push(m.id);
        });
        if (del.length) Engine.ack(room.id, "delivered", del.slice(-50), { fresh: !!fresh });
        if (seen.length) Engine.ack(room.id, "seen", seen.slice(-50), { fresh: !!fresh });
    }
    // After a reconnect / page reload the author re-reports "sent" for recent own messages (idempotent on the engine).
    function ackOwnSent() {
        if (!room || READONLY) return;
        var own = [];
        Object.keys(room.byId).forEach(function (k) { var m = room.byId[k]; if (m.mine && typeof m.id === "number" && !m.deleted) own.push(m.id); });
        own.sort(function (a, b) { return a - b; });
        if (own.length) Engine.ack(room.id, "sent", own.slice(-20));
    }
    function markSeenIfNeeded() {
        if (READONLY || !room || !visible()) return;
        var maxIn = 0;
        Object.keys(room.byId).forEach(function (k) {
            var m = room.byId[k];
            if (!m.mine && typeof m.id === "number" && m.status !== "seen" && m.id > maxIn) maxIn = m.id;
        });
        if (maxIn && maxIn > room.seenSent) {
            room.seenSent = maxIn;
            api("/api/chat/c/" + room.id + "/seen", { body: { upto: maxIn } }).then(function (r) {
                if (r.ok && room) {
                    Object.keys(room.byId).forEach(function (k) { var m = room.byId[k]; if (!m.mine && m.id <= maxIn) m.status = "seen"; });
                    ackIncoming(true);                      // SQLite has just stored "seen": ask for the signed event again if it was early
                    loadList();
                }
            });
        }
    }
    function roomSkeleton() {
        items.textContent = "";
        [["theirs", 58], ["theirs", 38], ["mine", 46], ["theirs", 64], ["mine", 34]].forEach(function (s) {
            var d = el("div", "msg " + s[0] + " g-single sk-bubble");
            d.appendChild(el("div", "sk-l")).style.width = s[1] * 2 + "px";
            items.appendChild(d);
        });
    }

    function openRoom(cid, push) {
        if (room && room.id === cid) { setView(true); return; }
        clearInterval(pollTimer);
        resetRoom(cid);
        state.conv = cid;
        setView(true);
        roomSkeleton();
        clearRoomPeer();
        document.getElementById("roomStatus").textContent = "";
        var known = state.chats.filter(function (c) { return c.id === cid; })[0];      // show the name instantly if the list knows it
        if (known) { showRoomPeer(known.peer); room.peerId = known.peer.id; }
        if (push !== false && window.history && history.pushState) history.pushState({ c: cid }, "", PAGES + "/" + cid);
        function show(d, saved) {
            room.loaded = true;
            room.hasMore = d.has_more;
            older.hidden = !d.has_more;
            saved.concat(d.messages).forEach(function (m) {
                room.byId[m.id] = m;
                if (typeof m.id === "number" && m.id > room.after) room.after = m.id;
            });
            room.firstId = d.messages.length ? d.messages[0].id : 0;
            room.since = d.server_time;
            renderPeer(d.peer);
            render("bottom");
            markSeenIfNeeded();
            ackIncoming();
            ackOwnSent();
            Engine.refreshPresence();
            pollTimer = setInterval(pollRoom, 2500);
            if (hoverDevice.matches && !READONLY) text.focus({ preventScroll: true });   // on phones don't pop the keyboard up by itself
        }
        api("/api/chat/c/" + cid + "/messages").then(function (r) {
            if (!room || room.id !== cid) return;
            if (!r.ok) {
                var lost = r.offline || (r.error && (r.error.code === "not_found" || !r.error.code));
                (store && lost ? store.all(cid).then(function (rows) { return withLocalBlobs(cid, rows); }) : Promise.resolve([]))
                    .then(function (rows) {
                        if (!room || room.id !== cid) return;
                        if (!rows.length) { toast("error", errMsg(r, "Could not open chat")); closeRoom(); return; }
                        toast("info", "Showing the copy saved on this device.");
                        show({ messages: rows, has_more: false }, []);
                    });
                return;
            }
            var d = r.data;
            room.epoch = d.epoch;
            if (!store) { show(d, []); return; }
            syncCache(cid, d.epoch).then(function () { return savedCopies(cid, d); }).then(function (saved) {
                if (!room || room.id !== cid) return;
                cacheMessages(cid, d.messages);
                show(d, saved);
            });
        });
        renderChats();
    }
    function closeRoom(skipHistory) {
        clearInterval(pollTimer);
        if (room && room.sel.length) clearSel();
        closeSelDialog();
        cancelPress();
        room = null;
        state.conv = null;
        setView(false);
        if (!skipHistory && window.history && history.pushState && ROOM_PATH.test(location.pathname)) history.pushState({}, "", PAGES);
        if (state.tab === "chats") renderChats();
    }
    document.getElementById("roomBack").addEventListener("click", function () { closeRoom(); loadList(); });
    window.addEventListener("popstate", function () {
        var m = ROOM_PATH.exec(location.pathname);
        if (m) openRoom(parseInt(m[1], 10), false); else closeRoom(true);
    });

    function syncQuotes(orig) {                              // a message was edited / deleted -> every quote of it follows
        var any = false;
        Object.keys(room.byId).forEach(function (k) {
            var m = room.byId[k];
            if (m && m.reply && m.reply.id === orig.id) {
                if (orig.deleted) { m.reply.deleted = true; m.reply.text = ""; m.reply.thumb = null; }
                else if (orig.kind === "text") m.reply.text = (orig.body || "").slice(0, 120);
                any = true;
            }
        });
        return any;
    }
    function pollRoom() {
        if (!room || !room.loaded || !visible() || room.busy) return;
        var cid = room.id;
        room.busy = true;
        api("/api/chat/c/" + cid + "/poll?after=" + room.after + (room.since ? "&since=" + encodeURIComponent(room.since) : "")).then(function (r) {
            if (!room || room.id !== cid) return;
            room.busy = false;
            if (!r.ok) return;
            var d = r.data, changed = false, incoming = 0;
            if (room.epoch !== undefined && d.epoch !== room.epoch) { reloadRoom(cid, true); return; }
            if (room.epoch === undefined && d.epoch !== undefined) { reloadRoom(cid, false); return; }    // was showing the saved copy
            if (store) {
                cacheMessages(cid, d.messages.concat(d.updates.filter(function (m) { return !m.hidden; })));
                store.remove(cid, d.updates.filter(function (m) { return m.hidden; }).map(function (m) { return m.id; }));
            }
            d.messages.forEach(function (m) {
                if (room.byId[m.id]) return;
                room.byId[m.id] = m;
                room.fresh[m.id] = true;
                if (typeof m.id === "number" && m.id > room.after) room.after = m.id;
                changed = true;
                if (!m.mine) incoming++;
            });
            d.updates.forEach(function (m) {
                if (m.hidden) { if (room.byId[m.id]) { delete room.byId[m.id]; changed = true; } return; }
                if (room.byId[m.id]) { room.byId[m.id] = m; changed = true; syncQuotes(m); }
            });
            room.since = d.server_time;
            if (incoming && !room.stick) room.unseenBelow += incoming;
            renderPeer(d.peer);
            if (changed) render();
            markSeenIfNeeded();
            if (changed) ackIncoming(true);
        });
    }
    document.addEventListener("visibilitychange", function () { if (visible()) { pollRoom(); markSeenIfNeeded(); } });

    document.getElementById("roomOlderBtn").addEventListener("click", function () {
        if (!room || !room.firstId) return;
        var cid = room.id, btn = this;
        btn.disabled = true;
        api("/api/chat/c/" + cid + "/messages?before=" + room.firstId).then(function (r) {
            btn.disabled = false;
            if (!r.ok || !room || room.id !== cid) return;
            cacheMessages(cid, r.data.messages);
            r.data.messages.forEach(function (m) { room.byId[m.id] = m; });
            if (r.data.messages.length) room.firstId = r.data.messages[0].id;
            older.hidden = !r.data.has_more;
            render("anchor");
        });
    });

    /* ---------- sending (instant, retry-safe through the uuid) ---------- */
    function done(cid, p, r) {
        var m = r.data.message;
        room.pending = room.pending.filter(function (x) { return x !== p; });
        if (p.attachment && p.attachment.blob) URL.revokeObjectURL(p.attachment.blob);
        Engine.afterSend(m, cid);                     // signed "sent" (+ optional notify) events; strips them from the message
        room.byId[m.id] = m;
        if (typeof m.id === "number" && m.id > room.after) room.after = m.id;
        if (store) {
            if (p.file && p.file.size <= limitMb("data-max-video", 50) * 1024 * 1024) store.setBlob(cid, m.id, p.file);
            cacheMessages(cid, [m]);
        }
        render("bottom");
        loadList();
    }
    function postForm(url, form, onProgress) {          // XHR, because fetch cannot report upload progress
        return new Promise(function (resolve) {
            var x = new window.XMLHttpRequest();
            function lost() { resolve({ ok: false, error: { message: "No connection" }, offline: true }); }
            x.open("POST", apiUrl(url));
            x.setRequestHeader("Accept", "application/json");
            x.setRequestHeader("X-CSRFToken", CSRF);
            if (x.upload) x.upload.onprogress = function (e) { if (e.lengthComputable) onProgress(Math.round(e.loaded * 100 / e.total)); };
            x.onload = function () {
                try { resolve(JSON.parse(x.responseText)); } catch (err) { resolve({ ok: false, error: { message: x.status === 413 ? "The file is too large." : "Server error" } }); }
            };
            x.onerror = x.onabort = x.ontimeout = lost;
            x.send(form);
        });
    }
    function attempt(cid, p, n) {
        var req;
        if (p.file) {
            var fd = new FormData();
            fd.append("file", p.file);
            fd.append("uuid", p.uuid);
            fd.append("body", p.body || "");
            if (p.reply_to) fd.append("reply_to", p.reply_to);
            p.progress = 0;
            req = postForm("/api/chat/c/" + cid + "/attachments", fd, function (pct) {
                p.progress = pct;
                var bar = items.querySelector('.msg[data-id="' + p.id + '"] .up-progress');
                if (bar) bar.value = pct;
            });
        } else {
            req = api("/api/chat/c/" + cid + "/messages", { body: { uuid: p.uuid, body: p.body, reply_to: p.reply_to || null } });
        }
        req.then(function (r) {
            if (!room || room.id !== cid) return;
            if (r.ok) done(cid, p, r);
            else if (r.offline && n < 3) {
                setTimeout(function () { attempt(cid, p, n + 1); }, 1500 * (n + 1));
            } else {
                p.failed = true;
                render();
                if (!r.offline) toast("error", errMsg(r, "Could not send"));
            }
        });
    }
    function send(body, fileObj) {
        var p = { id: "t-" + uuid(), uuid: null, mine: true, body: body, deleted: false, pending: true, failed: false, status: "pending",
                  created_at: new Date().toISOString(), kind: "text", reply_to: null, reply: null, attachment: null, file: null };
        p.uuid = p.id.slice(2);
        if (room.reply) {
            p.reply_to = room.reply.id;
            var rm = room.reply, ra = rm.attachment;
            p.reply = { id: rm.id, mine: rm.mine, kind: ra ? ra.kind : "text", text: previewOf(rm), deleted: false,
                        thumb: ra && ra.kind === "image" ? (safeUrl(ra.url) || null) : null };
        }
        if (fileObj) {
            p.file = fileObj.file;
            p.kind = fileObj.isImage ? "image" : fileObj.isVideo ? "video" : "file";
            p.attachment = { kind: p.kind, url: fileObj.url || "", blob: fileObj.url, name: fileObj.file.name, size: fileObj.file.size };
            fileObj.url = null;                      // the pending bubble owns the preview URL now
        }
        room.reply = null;
        bar.hidden = true;
        room.fresh[p.id] = true;
        room.pending.push(p);
        render("bottom");
        attempt(room.id, p, 0);
    }
    function saveEdit(body) {
        var m = room.editing;
        if (!m) return;
        if (body === m.body) { cancelBar(); return; }
        sendBtn.disabled = true;
        api("/api/chat/messages/" + m.id + "/edit", { body: { body: body } }).then(function (r) {
            if (!room) return;
            if (r.ok) { room.byId[m.id] = r.data.message; cacheMessages(room.id, [r.data.message]); syncQuotes(r.data.message); cancelBar(); render(); loadList(); }
            else { toast("error", errMsg(r, "Could not edit")); syncSend(); }
        });
    }
    function grow() { text.style.height = "auto"; text.style.height = Math.min(text.scrollHeight, 132) + "px"; }
    function syncSend() { sendBtn.disabled = READONLY || !(text.value.trim() || (room && room.file)); }
    text.addEventListener("input", function () {
        grow();
        syncSend();
        if (READONLY || !room) return;
        var t = Date.now();
        if (t - typingSent > 3000) {
            typingSent = t;
            api("/api/chat/c/" + room.id + "/typing", { body: { typing: true } });
        }
        clearTimeout(typingStop);
        typingStop = setTimeout(function () { typingSent = 0; if (room) api("/api/chat/c/" + room.id + "/typing", { body: { typing: false } }); }, 4000);
    });
    text.addEventListener("focus", function () { if (room && room.stick) setTimeout(toBottom, 250); });
    text.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.shiftKey && !e.isComposing && hoverDevice.matches) {
            e.preventDefault();
            form.requestSubmit();
        }
    });
    sendBtn.addEventListener("pointerdown", function (e) { e.preventDefault(); });   // keep the keyboard open when Send is tapped
    form.addEventListener("submit", function (e) {
        e.preventDefault();
        var body = text.value.trim();
        if (!room || (!body && !room.file)) return;
        if (READONLY) { toast("error", "Read-only while viewing as a student."); return; }
        if (room.editing) { saveEdit(body); return; }
        var fileObj = room.file;
        room.file = null;
        attachBox.hidden = true;
        fileInput.value = "";
        text.value = "";
        grow();
        syncSend();
        send(body, fileObj);
        if (!hoverDevice.matches) text.focus({ preventScroll: true });
    });
    if (READONLY) { text.disabled = true; text.placeholder = "Read-only (viewing as a student)"; sendBtn.disabled = true; attachBtn.disabled = true; }
    text.addEventListener("keydown", function (e) { if (e.key === "Escape" && room && (room.reply || room.editing)) { cancelBar(); } });

    /* ---------- header menu (add future chat actions to HEADER_ACTIONS) ---------- */
    var headBtn = document.getElementById("headMore"), headMenu = document.getElementById("headMenu");
    var HEADER_ACTIONS = [{ label: "Clear Chat", icon: "fa-trash", run: clearChat }];
    function closeHeadMenu() { headMenu.hidden = true; headBtn.setAttribute("aria-expanded", "false"); }
    function clearChat() {
        if (!room || READONLY) return;
        var cid = room.id, upto = room.after;
        closeSelDialog();
        var ov = el("div", "sel-dialog-ov"), card = el("div", "sel-dialog");
        ov.setAttribute("role", "dialog"); ov.setAttribute("aria-modal", "true"); ov.setAttribute("aria-label", "Clear this chat?");
        card.appendChild(el("h3", null, "Clear this chat?"));
        card.appendChild(el("p", "dialog-note", "Its messages disappear for you, including the copy saved on this device. Your " + PEER_WORD + " still sees them."));
        var yes = el("button", "danger", "Clear Chat"), no = el("button", "cancel", "Cancel");
        yes.type = no.type = "button";
        no.addEventListener("click", closeSelDialog);
        yes.addEventListener("click", function () {
            yes.disabled = true;
            api("/api/chat/c/" + cid + "/clear", { body: { upto: upto } }).then(function (r) {
                closeSelDialog();
                if (!r.ok) { toast("error", errMsg(r, "Could not clear the chat")); return; }
                toast("success", "Chat cleared for you.");
                reloadRoom(cid, true);
            });
        });
        card.appendChild(yes); card.appendChild(no);
        ov.appendChild(card);
        ov.addEventListener("click", function (e) { if (e.target === ov) closeSelDialog(); });
        document.body.appendChild(ov);
        selDialog = ov;
        no.focus();
    }
    if (headBtn && headMenu) {
        if (READONLY) headBtn.hidden = true;
        HEADER_ACTIONS.forEach(function (a) {
            var b = el("button");
            b.type = "button";
            b.setAttribute("role", "menuitem");
            b.appendChild(ic(a.icon));
            b.appendChild(el("span", null, a.label));
            b.addEventListener("click", function () { closeHeadMenu(); a.run(); });
            headMenu.appendChild(b);
        });
        headBtn.addEventListener("click", function (e) {
            e.stopPropagation();
            headMenu.hidden = !headMenu.hidden;
            headBtn.setAttribute("aria-expanded", headMenu.hidden ? "false" : "true");
        });
        document.addEventListener("click", function (e) { if (!headMenu.hidden && !headMenu.contains(e.target)) closeHeadMenu(); });
        document.addEventListener("keydown", function (e) { if (e.key === "Escape") closeHeadMenu(); });
    }
    // acknowledgements the service worker could not send earlier (offline) are retried now
    if (navigator.serviceWorker && navigator.serviceWorker.ready) {
        navigator.serviceWorker.ready.then(function (reg) { if (reg.active) reg.active.postMessage("flush-acks"); });
    }

    /* ---------- status engine wiring (no-ops while the engine is off) ---------- */
    Engine.set("watchIds", function () {
        var ids = [];
        if (room && room.peerId) ids.push(room.peerId);
        state.chats.slice(0, 40).forEach(function (c) { if (c.peer && c.peer.id && ids.indexOf(c.peer.id) < 0) ids.push(c.peer.id); });
        return ids;
    });
    Engine.set("syncIds", function () {
        if (!room) return [];
        var ids = [];
        Object.keys(room.byId).forEach(function (k) {
            var m = room.byId[k];
            if (m.mine && typeof m.id === "number" && !m.deleted && Engine.status(m) !== "seen") ids.push(m.id);
        });
        return ids.sort(function (a, b) { return a - b; });
    });
    Engine.set("onPresence", function () {
        if (room && room.lastPeer) renderPeer(room.lastPeer);
        if (state.tab === "chats" && !state.conv) renderChats();
    });
    Engine.set("onReceipts", function () { if (room) render(); });

    /* ---------- start ---------- */
    setTab(state.tab);
    startListTimer();
    setInterval(summaryTick, 20000);
    var start = parseInt(app.getAttribute("data-conv") || "0", 10);
    if (start) openRoom(start, false); else setView(false);
})();
