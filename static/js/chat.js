/* Arnab Math Class - student chat (v2).
   Loaded on every student page:
     * everywhere   -> a small heartbeat/badge poll (keeps you "online" and marks incoming messages "delivered")
     * on /chat      -> the full chat screen (chat list, people, requests, room with sent/delivered/seen).
   All data comes from /api/chat/*; the server re-checks every request. No inline handlers (CSP). */
(function () {
    "use strict";
    var CSRF = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";
    var app = document.getElementById("chatApp");
    var READONLY = app && app.getAttribute("data-readonly") === "1";
    var phone = window.matchMedia("(max-width: 768px)");
    var hoverDevice = window.matchMedia("(hover: hover)");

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
        return fetch(url, init)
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
    function clock(iso) { var d = new Date(iso); return isNaN(d) ? "" : pad(d.getHours()) + ":" + pad(d.getMinutes()); }
    function dayKey(iso) { var d = new Date(iso); return d.getFullYear() + "-" + d.getMonth() + "-" + d.getDate(); }
    function isToday(iso) { return dayKey(iso) === dayKey(new Date().toISOString()); }
    function isYesterday(iso) { return dayKey(iso) === dayKey(new Date(Date.now() - 864e5).toISOString()); }
    function dayLabel(iso) {
        if (isToday(iso)) return "Today";
        if (isYesterday(iso)) return "Yesterday";
        return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
    }
    function listTime(iso) {            // chat list: clock today, "Yesterday", else a short date
        if (!iso) return "";
        if (isToday(iso)) return clock(iso);
        if (isYesterday(iso)) return "Yesterday";
        return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
    }
    function ago(iso) {
        var s = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
        if (s < 60) return "just now";
        if (s < 3600) return Math.floor(s / 60) + " min ago";
        if (isToday(iso)) return "today at " + clock(iso);
        if (isYesterday(iso)) return "yesterday at " + clock(iso);
        return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" }) + " at " + clock(iso);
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
    function tick(status) {            // sent = one grey tick, delivered = two grey, seen = two blue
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
                list.appendChild(emptyNote("fa-comments", "No chats yet. Open People and say hello."));
                return;
            }
            state.chats.forEach(function (c) {
                var row = el("button", "chat-row" + (c.id === state.conv ? " active" : "") + (c.unread ? " unread" : ""));
                row.type = "button";
                row.appendChild(avatar(c.peer.name, c.online, c.peer.avatar));
                var mid = el("div", "mid");
                var top = el("div", "top");
                top.appendChild(el("strong", null, c.peer.name));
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
            row.appendChild(avatar(p.name, false));
            var mid = el("div", "mid");
            var top = el("div", "top");
            top.appendChild(el("strong", null, p.name));
            if (!p.is_public) { var lock = ic("fa-lock"); lock.classList.add("lock"); lock.title = "Private account"; top.appendChild(lock); }
            mid.appendChild(top);
            mid.appendChild(el("div", "bot", p.class_name ? "Class " + p.class_name : ""));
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

    /* ---------- room ---------- */
    var msgsBox = document.getElementById("roomMsgs"), items = document.getElementById("roomItems");
    var form = document.getElementById("roomForm"), text = document.getElementById("roomText");
    var sendBtn = document.getElementById("roomSend"), jump = document.getElementById("roomJump");
    var typingBox = document.getElementById("roomTyping"), older = document.getElementById("roomOlder");
    var room = null, pollTimer = null, typingSent = 0, typingStop = null;

    function resetRoom(cid) {
        room = { id: cid, byId: {}, pending: [], fresh: {}, after: 0, firstId: 0, since: null, peerName: "", hasMore: false,
                 busy: false, seenSent: 0, selId: null, stick: true, unseenBelow: 0, loaded: false, reply: null, editing: null, file: null };
        items.textContent = "";
        clearComposerState();
        typingBox.hidden = true;
        jump.hidden = true;
        older.hidden = true;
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
        q.appendChild(el("strong", null, r.mine ? "You" : (room.peerName || "Classmate")));
        q.appendChild(el("span", null, r.deleted ? "This message was deleted" : (r.text || "")));
        q.addEventListener("click", function (e) { e.stopPropagation(); jumpTo(r.id); });
        return q;
    }
    function attachmentBlock(m) {
        var a = m.attachment;
        if (!a) return null;
        if (a.kind === "image") {
            var src = safeUrl(a.url) || (m.pending && /^blob:/.test(a.url || "") ? a.url : "");
            if (!src) return null;
            var link = el("a", "att-img");
            link.href = safeUrl(a.full) || src; link.target = "_blank"; link.rel = "noopener noreferrer";
            var im = el("img");
            im.src = src; im.alt = a.name || "Photo"; im.loading = "lazy"; im.decoding = "async";
            link.appendChild(im);
            return link;
        }
        var f = el("a", "att-file");
        if (!m.pending) { f.href = a.url; f.setAttribute("download", a.name || "file"); }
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
        if (room.selId === m.id) cls += " sel";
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
        if (m.edited && !m.deleted) meta.appendChild(el("span", "edited", "edited"));
        meta.appendChild(el("span", null, clock(m.created_at)));
        if (m.pending) {
            var clk = el("span", "tick pending"); clk.appendChild(ic(m.failed ? "fa-circle-exclamation" : "fa-clock")); meta.appendChild(clk);
        } else if (m.mine && !m.deleted) {
            meta.appendChild(tick(m.status));
        }
        b.appendChild(meta);
        if (m.pending && m.failed) {
            var retry = el("button", "btn btn-sm btn-outline retry", "Not sent - tap to retry");
            retry.type = "button";
            retry.addEventListener("click", function (e) { e.stopPropagation(); m.failed = false; render(); attempt(room.id, m, 0); });
            b.appendChild(retry);
        }
        if (!READONLY && !m.pending && typeof m.id === "number") {
            if (room.selId === m.id) b.appendChild(actionMenu(m));
            b.addEventListener("click", function (e) {         // tap any message to show its actions
                if (e.target.closest("a, button")) return;
                room.selId = room.selId === m.id ? null : m.id;
                render();
            });
        }
        return b;
    }
    function actionMenu(m) {
        var menu = el("div", "msg-menu");
        function add(icon, label, fn, danger) {
            var bt = el("button", danger ? "danger" : "", "");
            bt.type = "button";
            bt.appendChild(ic(icon));
            bt.appendChild(document.createTextNode(" " + label));
            bt.addEventListener("click", function (e) { e.stopPropagation(); room.selId = null; fn(); render(); });
            menu.appendChild(bt);
        }
        if (!m.deleted) add("fa-reply", "Reply", function () { startReply(m); });
        if (!m.deleted && m.body) add("fa-copy", "Copy", function () {
            if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(m.body).then(function () { toast("success", "Copied"); }, function () {});
        });
        if (m.mine && !m.deleted && (m.kind || "text") === "text") add("fa-pen", "Edit", function () { startEdit(m); });
        add("fa-eye-slash", "Delete for me", function () { confirmHide(m); });
        if (m.mine && !m.deleted) add("fa-trash", "Delete for everyone", function () { confirmDelete(m); }, true);
        return menu;
    }
    function jumpTo(id) {
        var n = items.querySelector('.msg[data-id="' + id + '"]');
        if (!n) { toast("info", "That message is further up. Load older messages first."); return; }
        n.scrollIntoView({ block: "center", behavior: "smooth" });
        n.classList.add("flash");
        setTimeout(function () { n.classList.remove("flash"); }, 1400);
    }
    function confirmHide(m) {
        api("/api/chat/messages/" + m.id + "/hide", { post: true }).then(function (r) {
            if (r.ok && room) { delete room.byId[m.id]; render(); loadList(); }
            else toast("error", errMsg(r, "Could not delete"));
        });
    }
    function confirmDelete(m) {
        var ask = window.AMC && window.AMC.confirm
            ? window.AMC.confirm({ title: "Delete message?", message: "It will be deleted for everyone in this chat.", confirmText: "Delete", danger: true })
            : Promise.resolve(window.confirm("Delete this message for everyone?"));
        ask.then(function (yes) {
            if (!yes || !room) return;
            api("/api/chat/messages/" + m.id + "/delete", { post: true }).then(function (r) {
                if (r.ok) { m.deleted = true; m.body = ""; m.attachment = null; m.reply = null; if (room.editing === m) cancelBar(); room.selId = null; render(); loadList(); }
                else toast("error", errMsg(r, "Could not delete"));
            });
        });
    }
    /* ---------- reply / edit bar and attachment chip ---------- */
    var bar = document.getElementById("roomBar"), barTitle = document.getElementById("barTitle"), barText = document.getElementById("barText");
    var barIcon = document.getElementById("barIcon");
    var attachBox = document.getElementById("roomAttach"), fileInput = document.getElementById("roomFile");
    var attachBtn = document.getElementById("roomAttachBtn");
    function previewOf(m) {
        if (m.deleted) return "";
        if (m.attachment) return m.attachment.kind === "image" ? "Photo" : (m.attachment.name || "File");
        return (m.body || "").slice(0, 100);
    }
    function showBar(icon, title, txt) {
        barIcon.textContent = "";
        barIcon.appendChild(ic(icon));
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
        showBar("fa-reply", m.mine ? "Replying to yourself" : "Replying to " + (room.peerName || "classmate"), previewOf(m));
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
    function pickFile(f) {
        if (!f || !room) return;
        if (f.size > 10 * 1024 * 1024) { toast("error", "The file is larger than 10 MB."); fileInput.value = ""; return; }
        if (!f.size) { toast("error", "The file is empty."); fileInput.value = ""; return; }
        clearFile();
        var isImg = /^image\/(jpeg|png|webp|gif)$/.test(f.type);
        room.file = { file: f, isImage: isImg, url: isImg ? URL.createObjectURL(f) : null };
        var th = document.getElementById("attachThumb"), icn = document.getElementById("attachIcon");
        if (isImg) { th.src = room.file.url; th.hidden = false; icn.hidden = true; } else { th.hidden = true; icn.hidden = false; }
        document.getElementById("attachName").textContent = f.name;
        document.getElementById("attachSize").textContent = fmtSize(f.size);
        attachBox.hidden = false;
        syncSend();
        text.focus();
    }
    attachBtn.addEventListener("click", function () { if (!READONLY && room && !room.editing) fileInput.click(); });
    fileInput.addEventListener("change", function () { pickFile(fileInput.files && fileInput.files[0]); });
    document.getElementById("attachRemove").addEventListener("click", function () { clearFile(); syncSend(); });
    document.getElementById("barCancel").addEventListener("click", cancelBar);
    /* Rebuild the whole message list (grouping + day chips are computed here, so older/new/updated all look right).
       mode: "bottom" = jump to latest, "anchor" = keep what the reader is looking at (older messages loaded above). */
    function render(mode) {
        if (!room) return;
        var stick = mode === "bottom" || room.stick, prevH = msgsBox.scrollHeight, prevTop = msgsBox.scrollTop;
        var msgs = allMessages(), frag = document.createDocumentFragment(), lastDay = "";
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
            frag.appendChild(bubble(m, pos));
        });
        items.textContent = "";
        items.appendChild(frag);
        room.fresh = {};
        if (mode === "anchor") msgsBox.scrollTop = prevTop + (msgsBox.scrollHeight - prevH);
        else if (stick) toBottom();
        else msgsBox.scrollTop = prevTop;
        updateJump();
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
        var st = document.getElementById("roomStatus");
        if (p.name) {
            document.getElementById("roomName").textContent = p.name;
            room.peerName = p.name;
            setPeerAvatar(p.name, p.avatar);
        }
        var typing = !!p.typing;
        st.classList.toggle("online", !!p.online && !typing);
        st.classList.toggle("typing", typing);
        st.textContent = typing ? "typing…" : (p.online ? "online" : (p.last_seen ? "last seen " + ago(p.last_seen) : "offline"));
        var was = typingBox.hidden;
        typingBox.hidden = !typing;
        if (typing && was && room.stick) toBottom();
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
        document.getElementById("roomName").textContent = "";
        document.getElementById("roomStatus").textContent = "";
        var known = state.chats.filter(function (c) { return c.id === cid; })[0];      // show the name instantly if the list knows it
        if (known) { document.getElementById("roomName").textContent = known.peer.name; setPeerAvatar(known.peer.name, known.peer.avatar); room.peerName = known.peer.name; }
        if (push !== false && window.history && history.pushState) history.pushState({ c: cid }, "", "/chat/" + cid);
        api("/api/chat/c/" + cid + "/messages").then(function (r) {
            if (!room || room.id !== cid) return;
            if (!r.ok) { toast("error", errMsg(r, "Could not open chat")); closeRoom(); return; }
            var d = r.data;
            room.loaded = true;
            room.hasMore = d.has_more;
            older.hidden = !d.has_more;
            d.messages.forEach(function (m) {
                room.byId[m.id] = m;
                if (typeof m.id === "number" && m.id > room.after) room.after = m.id;
            });
            room.firstId = d.messages.length ? d.messages[0].id : 0;
            room.since = d.server_time;
            renderPeer(d.peer);
            render("bottom");
            markSeenIfNeeded();
            pollTimer = setInterval(pollRoom, 2500);
            if (hoverDevice.matches && !READONLY) text.focus({ preventScroll: true });   // on phones don't pop the keyboard up by itself
        });
        renderChats();
    }
    function closeRoom(skipHistory) {
        clearInterval(pollTimer);
        room = null;
        state.conv = null;
        setView(false);
        if (!skipHistory && window.history && history.pushState && /^\/chat\/\d+/.test(location.pathname)) history.pushState({}, "", "/chat");
        if (state.tab === "chats") renderChats();
    }
    document.getElementById("roomBack").addEventListener("click", function () { closeRoom(); loadList(); });
    window.addEventListener("popstate", function () {
        var m = /^\/chat\/(\d+)/.exec(location.pathname);
        if (m) openRoom(parseInt(m[1], 10), false); else closeRoom(true);
    });

    function pollRoom() {
        if (!room || !room.loaded || !visible() || room.busy) return;
        var cid = room.id;
        room.busy = true;
        api("/api/chat/c/" + cid + "/poll?after=" + room.after + (room.since ? "&since=" + encodeURIComponent(room.since) : "")).then(function (r) {
            if (!room || room.id !== cid) return;
            room.busy = false;
            if (!r.ok) return;
            var d = r.data, changed = false, incoming = 0;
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
                if (room.byId[m.id]) { room.byId[m.id] = m; changed = true; }
            });
            room.since = d.server_time;
            if (incoming && !room.stick) room.unseenBelow += incoming;
            renderPeer(d.peer);
            if (changed) render();
            markSeenIfNeeded();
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
        room.byId[m.id] = m;
        if (typeof m.id === "number" && m.id > room.after) room.after = m.id;
        render("bottom");
        loadList();
    }
    function postForm(url, form) {
        return fetch(url, { method: "POST", credentials: "same-origin", cache: "no-store",
            headers: { Accept: "application/json", "X-CSRFToken": CSRF }, body: form })
            .then(function (r) { return r.json().catch(function () { return { ok: false, error: { message: "Server error" } }; }); })
            .catch(function () { return { ok: false, error: { message: "No connection" }, offline: true }; });
    }
    function attempt(cid, p, n) {
        var req;
        if (p.file) {
            var fd = new FormData();
            fd.append("file", p.file);
            fd.append("uuid", p.uuid);
            fd.append("body", p.body || "");
            if (p.reply_to) fd.append("reply_to", p.reply_to);
            req = postForm("/api/chat/c/" + cid + "/attachments", fd);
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
            p.reply = { id: room.reply.id, mine: room.reply.mine, text: previewOf(room.reply), deleted: false };
        }
        if (fileObj) {
            p.file = fileObj.file;
            p.kind = fileObj.isImage ? "image" : "file";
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
            if (r.ok) { room.byId[m.id] = r.data.message; cancelBar(); render(); loadList(); }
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

    /* ---------- start ---------- */
    setTab(state.tab);
    startListTimer();
    setInterval(summaryTick, 20000);
    var start = parseInt(app.getAttribute("data-conv") || "0", 10);
    if (start) openRoom(start, false); else setView(false);
})();
