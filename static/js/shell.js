/* Unpredictable Class - app shell behaviour (loaded on every page).

   1. Scroll lock       one shared lock used by the teacher drawer and the notification panel
   2. Teacher drawer    ONE drawer, opened by the top-left menu button AND the bottom "More" button
   3. Student nav       bottom navigation hides when scrolling down, returns when scrolling up
   4. Notification bell panel (students): list, bell = mark all read, All Clean, push on/off

   No libraries, no polling. Everything is a small, passive listener. */
(function () {
    "use strict";

    var doc = document;
    var root = doc.documentElement;
    var body = doc.body;
    function $(id) { return doc.getElementById(id); }
    function mq(q) { return window.matchMedia ? window.matchMedia(q) : { matches: false, addEventListener: function () {}, addListener: function () {} }; }
    function onMq(m, fn) { if (m.addEventListener) m.addEventListener("change", fn); else if (m.addListener) m.addListener(fn); }
    var reduceMotion = mq("(prefers-reduced-motion: reduce)");
    var CSRF = (doc.querySelector('meta[name="csrf-token"]') || {}).content || "";

    function toast(type, msg) { if (window.AMC && window.AMC.toast) window.AMC.toast(type, msg); }
    function postJSON(url, data) {
        return fetch(url, {
            method: "POST",
            credentials: "same-origin",
            keepalive: true,
            headers: { "Content-Type": "application/json", "X-CSRFToken": CSRF },
            body: JSON.stringify(data || {})
        }).then(function (r) {
            return r.json().catch(function () { return {}; }).then(function (j) {
                if (!r.ok || j.ok === false) throw new Error(j.error || "Request failed");
                return j;
            });
        });
    }

    /* ───────────── 1. shared scroll lock ───────────── */
    // overflow:hidden on <html>/<body> (see .amc-scroll-lock in app.css) keeps the page exactly where it is, so the
    // sticky top bar does not jump. The touchmove guard covers browsers that ignore overflow:hidden on touch.
    var locks = 0;
    var lockY = 0;
    function guardTouch(e) {
        var t = e.target;
        if (t && t.closest && t.closest("[data-scroll-ok]")) return; // the drawer / notification list may scroll
        if (e.cancelable) e.preventDefault();
    }
    function lockScroll() {
        if (locks++ > 0) return;
        lockY = window.pageYOffset || root.scrollTop || 0;
        root.classList.add("amc-scroll-lock");
        doc.addEventListener("touchmove", guardTouch, { passive: false });
    }
    function unlockScroll() {
        if (locks === 0 || --locks > 0) return;
        doc.removeEventListener("touchmove", guardTouch, { passive: false });
        root.classList.remove("amc-scroll-lock");
        if (Math.abs((window.pageYOffset || 0) - lockY) > 1) { // put the page back exactly where it was
            var prev = root.style.scrollBehavior;
            root.style.scrollBehavior = "auto";
            window.scrollTo(0, lockY);
            root.style.scrollBehavior = prev;
        }
    }

    /* ───────────── 1b. action menus (<details class="act-menu">): one open at a time, close on outside tap / Escape ───────────── */
    doc.addEventListener("click", function (e) {
        var inside = e.target.closest ? e.target.closest(".act-menu") : null;
        doc.querySelectorAll("details.act-menu[open]").forEach(function (d) { if (d !== inside) d.removeAttribute("open"); });
        if (inside && e.target.closest(".act-pop a, .act-pop button")) inside.removeAttribute("open");
    });
    doc.addEventListener("keydown", function (e) {
        if (e.key !== "Escape") return;
        doc.querySelectorAll("details.act-menu[open]").forEach(function (d) { d.removeAttribute("open"); var s = d.querySelector("summary"); if (s) s.focus(); });
    });

    /* ───────────── 2. teacher drawer (one implementation, two buttons) ───────────── */
    (function drawer() {
        var side = $("sidebar");
        var scrim = $("scrim");
        if (!side) return;
        var buttons = [$("menuBtn"), $("moreBtn")].filter(Boolean);
        var narrow = mq("(max-width: 960px)");
        var behind = ["header.topbar", ".main", ".bottom-nav"]
            .map(function (s) { return doc.querySelector(s); })
            .filter(Boolean);
        var lastTrigger = null;

        function isOpen() { return body.classList.contains("drawer-open"); }
        function setState(open) {
            body.classList.toggle("drawer-open", open);
            buttons.forEach(function (b) { b.setAttribute("aria-expanded", open ? "true" : "false"); });
            side.setAttribute("aria-hidden", narrow.matches && !open ? "true" : "false");
            behind.forEach(function (el) {
                if (open) el.setAttribute("inert", ""); else el.removeAttribute("inert");
            });
        }
        function open(from) {
            if (isOpen() || !narrow.matches) return;
            lastTrigger = from || doc.activeElement;
            setState(true);
            lockScroll();
            side.scrollTop = 0;
            setTimeout(function () { try { side.focus({ preventScroll: true }); } catch (e) { /* old browser */ } }, reduceMotion.matches ? 0 : 60);
        }
        function close(restoreFocus) {
            if (!isOpen()) return;
            setState(false);
            unlockScroll();
            if (restoreFocus !== false && lastTrigger && lastTrigger.focus) {
                try { lastTrigger.focus({ preventScroll: true }); } catch (e) { /* old browser */ }
            }
            lastTrigger = null;
        }
        side.setAttribute("tabindex", "-1");
        side.setAttribute("data-scroll-ok", "");
        buttons.forEach(function (b) {
            b.setAttribute("aria-controls", "sidebar");
            b.addEventListener("click", function () { if (isOpen()) close(); else open(b); });
        });
        if (scrim) scrim.addEventListener("click", function () { close(); });
        var x = $("drawerClose");
        if (x) x.addEventListener("click", function () { close(); });
        side.addEventListener("click", function (e) {
            var a = e.target.closest ? e.target.closest("a[href]") : null;
            if (a) close(false); // navigating away: no need to move focus
        });
        doc.addEventListener("keydown", function (e) {
            if (e.key === "Escape" && isOpen()) { e.preventDefault(); close(); }
        });
        onMq(narrow, function () { if (!narrow.matches) close(false); setState(isOpen()); });
        window.addEventListener("pageshow", function (e) { if (e.persisted && isOpen()) close(false); }); // back button / bfcache only
        setState(false);
    })();

    /* ───────────── 3. student bottom navigation: hide on scroll down, show on scroll up ───────────── */
    (function smartNav() {
        if (!body.classList.contains("student-shell") && !body.classList.contains("teacher-shell")) return; // student + teacher bottom bars
        var nav = doc.querySelector(".bottom-nav");
        if (!nav) return;
        var phone = mq("(max-width: 960px)");
        var THRESHOLD = 10;     // ignore tiny movements (prevents flicker)
        var HIDE_AFTER = 72;    // never hide while this close to the top
        var lastY = window.pageYOffset || 0;
        var ticking = false;
        var hidden = false;

        function set(hide) {
            if (hide === hidden) return;
            hidden = hide;
            body.classList.toggle("nav-hidden", hide);
        }
        function busy() { // typing, an open dialog, or the exam screen: leave the bar alone
            if (body.classList.contains("exam-page")) return true;
            var a = doc.activeElement;
            if (a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName)) return true;
            return !!doc.querySelector(".amc-modal, .amc-pop, [role='dialog']:not([hidden])") || body.classList.contains("amc-lock") || root.classList.contains("amc-scroll-lock");
        }
        function update() {
            ticking = false;
            if (!phone.matches) { set(false); return; }
            var y = Math.max(0, window.pageYOffset || 0);
            var max = Math.max(0, root.scrollHeight - window.innerHeight);
            if (y <= HIDE_AFTER) { set(false); lastY = y; return; }
            if (busy()) { set(false); lastY = y; return; }
            var dy = y - lastY;
            if (Math.abs(dy) < THRESHOLD) return;       // small movement: keep the current state
            if (max < window.innerHeight * 0.6) { set(false); lastY = y; return; } // short page: nothing to gain by hiding
            if (y >= max - 2) { set(false); lastY = y; return; }    // end of page: bar is back (last items reachable)
            set(dy > 0);
            lastY = y;
        }
        window.addEventListener("scroll", function () {
            if (ticking) return;
            ticking = true;
            window.requestAnimationFrame(update);
        }, { passive: true });
        // keyboard users tabbing into the bar, or any focus inside a field, must always see the bar
        nav.addEventListener("focusin", function () { set(false); });
        doc.addEventListener("focusin", function (e) {
            if (e.target && /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) set(false);
        });
        onMq(phone, update);
        window.addEventListener("pageshow", function (e) { if (e.persisted) { set(false); lastY = window.pageYOffset || 0; } });

        // "Tests" shares a page with "Home": highlight the right one from the URL hash.
        var home = nav.querySelector("a[data-nav='home']");
        var tests = nav.querySelector("a[data-nav='tests']");
        var onDashboard = !!(home && home.classList.contains("active"));
        function mark(link, on) {
            link.classList.toggle("active", on);
            if (on) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
        }
        function syncHash() {
            if (!home || !tests || !onDashboard) return;
            var t = location.hash === "#tests";
            mark(home, !t);
            mark(tests, t);
        }
        window.addEventListener("hashchange", syncHash);
        syncHash();
    })();

    /* ───────────── 4. student notification bell ───────────── */
    (function bell() {
        var btn = $("notifBtn");
        var panel = $("notifPanel");
        if (!btn || !panel) return;
        var backdrop = $("notifBackdrop");
        var list = $("notifList");
        var clearBtn = $("clearNotifBtn");
        var phone = mq("(max-width: 640px)");
        var boot = {};
        try { boot = JSON.parse(($("amcNotifData") || {}).textContent || "{}") || {}; } catch (e) { boot = {}; }
        var readOnly = !!boot.impersonating; // a teacher "viewing as" a student must not change anything
        var isOpen = false;
        var loaded = false;
        var loading = false;
        var markInFlight = false;
        var clearing = false;

        function h(tag, cls, text) {
            var el = doc.createElement(tag);
            if (cls) el.className = cls;
            if (text != null) el.textContent = text;
            return el;
        }
        function icon(name) {
            var i = h("i", "fa-solid " + name);
            i.setAttribute("aria-hidden", "true");
            return i;
        }

        /* badge */
        function badgeCount() {
            var b = $("notifBadge");
            return b ? parseInt(b.textContent, 10) || 0 : 0;
        }
        function setBadge(n) {
            var b = $("notifBadge");
            if (n > 0) {
                if (!b) {
                    b = h("span", "notif-badge");
                    b.id = "notifBadge";
                    btn.appendChild(b);
                }
                b.textContent = n > 99 ? "99+" : String(n);
            } else if (b) {
                b.parentNode.removeChild(b);
            }
            btn.setAttribute("aria-label", n > 0 ? "Notifications, " + n + " unread" : "Notifications");
        }

        /* list */
        var ICONS = { test: "fa-file-pen", notice: "fa-bullhorn", note: "fa-book-open", chat: "fa-comments", info: "fa-circle-info", result: "fa-chart-simple" };
        function formatNotifTime(iso) {
            if (!iso) return "";
            var d = new Date(String(iso).replace(" ", "T"));
            if (isNaN(d.getTime())) return String(iso).slice(0, 16).replace("T", " ");
            var now = new Date();
            var diffMs = now - d;
            var mins = Math.floor(diffMs / 60000);
            if (mins < 1) return "Just now";
            if (mins < 60) return mins + " min ago";
            var hours = Math.floor(mins / 60);
            if (hours < 24) return hours + " hr" + (hours > 1 ? "s" : "") + " ago";
            var days = Math.floor(hours / 24);
            if (days < 7) return days + " day" + (days > 1 ? "s" : "") + " ago";
            return d.toLocaleString("en-GB", {
                day: "numeric",
                month: "short",
                hour: "numeric",
                minute: "2-digit",
                hour12: true
            });
        }
        function stateBox(ic, text, retry) {
            var box = h("div", "notif-empty");
            box.appendChild(icon(ic));
            box.appendChild(doc.createTextNode(text));
            if (retry) {
                var b = h("button", "btn btn-sm btn-outline", "Try again");
                b.type = "button";
                b.addEventListener("click", function () { load(false); });
                box.appendChild(b);
            }
            return box;
        }
        function render(items) {
            list.textContent = "";
            if (!items.length) {
                list.appendChild(stateBox("fa-bell-slash", "You have no notifications"));
            } else {
                items.forEach(function (n) {
                    var type = ICONS[n.type] ? n.type : "info";
                    var a = h("a", "notif-item" + (n.is_read ? "" : " is-new"));
                    a.href = n.link || "/dashboard";
                    a.setAttribute("data-id", String(n.id));
                    a.setAttribute("title", n.is_read ? "Read" : "Unread");
                    var ic = h("span", "notif-item-ic " + type);
                    ic.appendChild(icon(ICONS[type] || "fa-circle-info"));
                    var bodyEl = h("span", "notif-item-body");
                    bodyEl.appendChild(h("span", "notif-item-title", n.title));
                    bodyEl.appendChild(h("span", "notif-item-msg", n.message));
                    bodyEl.appendChild(h("span", "notif-item-time", formatNotifTime(n.created_at)));
                    a.appendChild(ic);
                    a.appendChild(bodyEl);
                    list.appendChild(a);
                });
            }
            if (clearBtn) clearBtn.disabled = !items.length || readOnly;
        }
        function load(markAfter) {
            if (loading) return;
            loading = true;
            list.setAttribute("aria-busy", "true");
            if (!loaded) { list.textContent = ""; list.appendChild(stateBox("fa-spinner fa-spin", "Loading…")); }
            fetch("/api/notifications", { credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" } })
                .then(function (r) { if (!r.ok) throw new Error("load failed"); return r.json(); })
                .then(function (data) {
                    loaded = true;
                    render(data.notifications || []);
                    place();
                    if (markAfter && (data.unread_count || 0) > 0) markAllRead(data.unread_count);
                    else if (!(data.unread_count || 0)) setBadge(0);
                })
                .catch(function () {
                    list.textContent = "";
                    list.appendChild(stateBox("fa-triangle-exclamation", "Could not load notifications.", true));
                })
                .then(function () { loading = false; list.removeAttribute("aria-busy"); });
        }

        /* bell click = mark everything read (one request per opening, never repeated while in flight) */
        function markAllRead(before) {
            if (readOnly || markInFlight) return;
            markInFlight = true;
            var prev = before != null ? before : badgeCount();
            setBadge(0); // instant feedback
            postJSON("/api/notifications/mark-read", {})
                .catch(function () {
                    setBadge(prev);
                    toast("error", "Could not update notifications. Please try again.");
                })
                .then(function () { markInFlight = false; });
        }

        /* All Clean */
        function clearAll() {
            if (readOnly || clearing) return;
            var ask = window.AMC && window.AMC.confirm
                ? window.AMC.confirm({
                    title: "Clear all notifications?",
                    message: "Your notification history will be cleared. Notices posted by your teacher stay on your dashboard, and other students are not affected.",
                    confirmText: "Clear all",
                    cancelText: "Cancel",
                    danger: true
                })
                : Promise.resolve(window.confirm("Clear all your notifications?"));
            ask.then(function (ok) {
                if (!ok) return;
                clearing = true;
                clearBtn.disabled = true;
                postJSON("/api/notifications/clear", {})
                    .then(function () {
                        render([]);
                        setBadge(0);
                        toast("success", "Notifications cleared.");
                    })
                    .catch(function () {
                        clearBtn.disabled = false;
                        toast("error", "Could not clear notifications. Please try again.");
                    })
                    .then(function () { clearing = false; });
            });
        }

        /* placement: always inside the viewport, list scrolls on its own */
        function place() {
            if (!isOpen) return;
            if (phone.matches) { // phones: full width sheet below the top bar (see .notif-panel in app.css)
                panel.style.left = panel.style.right = panel.style.top = panel.style.width = panel.style.maxHeight = "";
                return;
            }
            var vw = root.clientWidth;
            var vh = (window.visualViewport && window.visualViewport.height) || window.innerHeight;
            var r = btn.getBoundingClientRect();
            var width = Math.min(380, vw - 16);
            var right = Math.max(8, vw - r.right);
            if (vw - right - width < 8) right = Math.max(8, vw - 8 - width);
            var top = Math.max(8, r.bottom + 8);
            panel.style.left = "auto";
            panel.style.right = right + "px";
            panel.style.top = top + "px";
            panel.style.width = width + "px";
            panel.style.maxHeight = Math.max(180, vh - top - 12) + "px";
        }

        function setOpen(open) {
            if (open === isOpen) return;
            isOpen = open;
            if (open) {
                panel.removeAttribute("hidden");
                if (backdrop) backdrop.removeAttribute("hidden");
            } else {
                panel.setAttribute("hidden", "");
                if (backdrop) backdrop.setAttribute("hidden", "");
            }
            btn.setAttribute("aria-expanded", open ? "true" : "false");
            if (phone.matches) { if (open) lockScroll(); else unlockScroll(); }
            if (open) {
                place();
                load(!readOnly);
                try { panel.focus({ preventScroll: true }); } catch (e) { /* old browser */ }
                if (window.AMC && window.AMC.push && window.AMC.push.refresh) window.AMC.push.refresh();
            }
        }
        panel.setAttribute("tabindex", "-1");
        list.setAttribute("data-scroll-ok", "");
        btn.addEventListener("click", function (e) { e.stopPropagation(); setOpen(!isOpen); });
        if (backdrop) backdrop.addEventListener("click", function () { setOpen(false); });
        doc.addEventListener("click", function (e) {
            if (isOpen && !panel.contains(e.target) && !btn.contains(e.target)) setOpen(false);
        });
        doc.addEventListener("keydown", function (e) {
            if (e.key === "Escape" && isOpen) { setOpen(false); btn.focus(); }
        });
        list.addEventListener("click", function (e) {
            if (e.target.closest && e.target.closest("a.notif-item")) setOpen(false);
        });
        if (clearBtn) clearBtn.addEventListener("click", function (e) { e.preventDefault(); clearAll(); });
        window.addEventListener("resize", place);
        if (window.visualViewport) window.visualViewport.addEventListener("resize", place);
        onMq(phone, function () {
            if (isOpen) { // switching between phone and desktop layout while open: re-balance the scroll lock
                if (phone.matches) lockScroll(); else unlockScroll();
                place();
            }
        });
        window.addEventListener("pageshow", function (e) { if (e.persisted && isOpen) setOpen(false); });

        // used by notify-center.js when a pop-up is acknowledged
        window.AMC = window.AMC || {};
        window.AMC.bell = {
            acknowledged: function (ids) {
                (ids || []).forEach(function (id) {
                    var el = list.querySelector('.notif-item[data-id="' + id + '"]');
                    if (el) el.classList.remove("is-new");
                });
                setBadge(Math.max(0, badgeCount() - (ids || []).length));
            }
        };
    })();

    /* ───────────── 5. phone / browser alerts (Web Push) on this device ───────────── */
    // Two places show the same state: the bell panel (#pushBox) and Settings > Notifications (#pushBoxS).
    // The state always comes from the browser (permission + this device's subscription) AND the server
    // (is this device saved for this student, is the preference on). Nothing is guessed.
    (function push() {
        function ui(suffix) {
            var box = $("pushBox" + suffix);
            return box ? { box: box, status: $("pushStatus" + suffix), help: $("pushHelp" + suffix),
                           enable: $("pushEnableBtn" + suffix), disable: $("pushDisableBtn" + suffix),
                           inSettings: suffix === "S" } : null;
        }
        var views = [ui(""), ui("S")].filter(Boolean);
        if (!views.length) return; // push not configured on the server, or a teacher is viewing as a student
        var PENDING = "amc-push-unsub";
        var supported = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
        var busy = false;
        var BLOCKED_STEPS = "To allow them again: in Chrome tap the lock (or tune) icon next to the address, open Permissions, " +
            "set Notifications to Allow, then reload. For the installed app: long-press its icon, App info, Notifications, Allow.";

        function b64ToBytes(s) {
            var pad = "=".repeat((4 - (s.length % 4)) % 4);
            var raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
            var out = new Uint8Array(raw.length);
            for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
            return out;
        }
        function sameKey(buf, bytes) {
            if (!buf) return true; // old browsers do not expose it: keep the subscription
            var a = new Uint8Array(buf);
            if (a.length !== bytes.length) return false;
            for (var i = 0; i < a.length; i++) if (a[i] !== bytes[i]) return false;
            return true;
        }
        function permLabel() {
            if (!supported) return "not supported";
            return { granted: "Allowed", denied: "Blocked", "default": "Not asked yet" }[Notification.permission] || Notification.permission;
        }
        function view(text, helpText, canEnable, canDisable, enableLabel) {
            views.forEach(function (v) {
                v.box.removeAttribute("hidden");
                v.status.textContent = text;
                var h = "Browser permission: " + permLabel() + ". " + (helpText || "");
                v.help.textContent = h.trim();
                v.help.removeAttribute("hidden");
                v.enable.hidden = !canEnable;
                v.disable.hidden = !canDisable;
                v.enable.disabled = busy;
                v.disable.disabled = busy;
                if (enableLabel) v.enable.lastChild.textContent = " " + enableLabel;
            });
        }
        // wait for the worker, but never hang forever if it failed to install
        function registration() {
            return Promise.race([
                navigator.serviceWorker.ready,
                new Promise(function (_, reject) { setTimeout(function () { reject(new Error("sw-timeout")); }, 8000); })
            ]);
        }
        function currentSub() { return registration().then(function (reg) { return reg.pushManager.getSubscription(); }); }

        function refresh() {
            if (!supported) {
                view("This browser cannot show phone/browser pop-ups.",
                    "On iPhone/iPad, pop-ups only work after you add the app to the Home Screen (iOS 16.4 or newer).", false, false);
                return Promise.resolve();
            }
            if (Notification.permission === "denied") {
                view("Blocked in this browser.", BLOCKED_STEPS, false, false);
                return Promise.resolve();
            }
            return currentSub().then(function (sub) {
                return postJSON("/api/push/status", { endpoint: sub ? sub.endpoint : "" }).then(function (st) {
                    if (!st.server_ready) {
                        view("Not available yet.", "The server is not set up for phone notifications (its VAPID keys are missing).", false, false);
                    } else if (Notification.permission === "granted" && sub && st.this_device_saved && st.preference_on) {
                        view("ON for this device.", "", false, true);
                    } else if (Notification.permission === "granted" && sub && st.this_device_saved) {
                        view("Allowed, but pop-ups are switched off in your settings.",
                            "Turn on \u201cPhone / browser pop-ups\u201d in Settings > Notifications and press Save.", false, true);
                    } else if (Notification.permission === "granted" && sub) {
                        view("This device is not saved yet.", "Tap the button to finish turning notifications on.", true, true, "Save this device");
                    } else if (Notification.permission === "granted") {
                        view("OFF for this device.", "The browser allows notifications; tap the button to turn them on.", true, false, "Enable Notifications");
                    } else {
                        view("OFF for this device.", "Tap the button and choose Allow when the browser asks.", true, false, "Enable Notifications");
                    }
                });
            }).catch(function (e) {
                if (e && e.message === "sw-timeout") view("Background service is not ready.", "Reload the page and try again.", false, false);
                else view("Could not check notification status.", "Check your connection and reload.", false, false);
            });
        }

        function subscribeThisDevice() {
            return Promise.all([registration(), fetch("/api/push/public-key", { credentials: "same-origin" }).then(function (r) { return r.json(); })])
                .then(function (pair) {
                    var reg = pair[0], key = pair[1].publicKey;
                    if (!key) throw new Error("no-key");
                    var keyBytes = b64ToBytes(key);
                    return reg.pushManager.getSubscription().then(function (sub) {
                        // a subscription made with an older/different VAPID key can never receive our pushes: replace it
                        if (sub && !sameKey(sub.options && sub.options.applicationServerKey, keyBytes)) {
                            return sub.unsubscribe().then(function () { return null; });
                        }
                        return sub;
                    }).then(function (sub) {
                        return sub || reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes });
                    });
                }).then(function (sub) { return postJSON("/api/push/subscribe", sub.toJSON()); });
        }

        function failMessage(err) {
            var m = err && err.message, n = err && err.name;
            if (m === "sw-timeout") return "The background service is not ready. Reload the page and try again.";
            if (m === "no-key") return "The server is not set up for phone notifications yet. Tell your teacher.";
            if (n === "NotAllowedError") return "The browser refused to create the subscription. Check the notification permission for this site.";
            if (n === "AbortError" || n === "InvalidStateError") return "The browser's push service could not be reached. Check your internet connection and try again.";
            return "Could not turn on notifications. Please try again.";
        }

        function enable() {
            if (busy || !supported) return;
            if (Notification.permission === "denied") { toast("warning", "Notifications are blocked. " + BLOCKED_STEPS); refresh(); return; }
            busy = true;
            var asked = Date.now();
            var needPrompt = Notification.permission !== "granted"; // only ever asked from this tap
            (needPrompt ? Notification.requestPermission() : Promise.resolve("granted")).then(function (perm) {
                if (perm === "denied") { var d = new Error("blocked"); throw d; }
                if (perm !== "granted") {
                    // "default": the box was closed without a choice, or the browser did not show it at all
                    var quick = Date.now() - asked < 700;
                    throw new Error(quick ? "suppressed" : "dismissed");
                }
                return subscribeThisDevice();
            }).then(function () {
                try { localStorage.removeItem(PENDING); } catch (e) { /* private mode */ }
                toast("success", "Notifications are on for this device.");
            }).catch(function (err) {
                var m = err && err.message;
                if (m === "dismissed") toast("info", "You closed the permission box, so nothing changed. Tap Enable Notifications again when you are ready.");
                else if (m === "suppressed") toast("warning", "Your browser did not show the permission box (it may be holding back repeated requests). " + BLOCKED_STEPS);
                else if (m === "blocked") toast("warning", "Notifications are blocked. " + BLOCKED_STEPS);
                else toast("error", failMessage(err));
            }).then(function () { busy = false; refresh(); });
            refresh();
        }

        function tellServer(endpoint) {
            return postJSON("/api/push/unsubscribe", { endpoint: endpoint }).then(function () {
                try { localStorage.removeItem(PENDING); } catch (e) { /* private mode */ }
            });
        }
        function disable() {
            if (busy || !supported) return;
            busy = true;
            var endpoint = "";
            currentSub().then(function (sub) {
                if (!sub) return null;
                endpoint = sub.endpoint;
                return sub.unsubscribe();
            }).then(function () {
                if (!endpoint) return null;
                try { localStorage.setItem(PENDING, endpoint); } catch (e) { /* private mode */ }
                return tellServer(endpoint); // removes ONLY this device's row
            }).then(function () {
                toast("success", "Notifications are off for this device.");
            }).catch(function () {
                toast("error", "Could not turn off notifications. Please try again.");
            }).then(function () { busy = false; refresh(); });
            refresh();
        }

        views.forEach(function (v) {
            v.enable.addEventListener("click", function (e) { e.preventDefault(); e.stopPropagation(); enable(); });
            v.disable.addEventListener("click", function (e) { e.preventDefault(); e.stopPropagation(); disable(); });
        });

        // Logging out: stop THIS device receiving the previous student's alerts. The browser keeps its subscription,
        // so the next person who signs in here (or the same student again) is re-attached on that page load.
        Array.prototype.slice.call(doc.querySelectorAll('form[action$="/logout"]')).forEach(function (form) {
            if (!supported || !$("pushBox")) return;
            form.addEventListener("submit", function (e) {
                if (Notification.permission !== "granted" || form.getAttribute("data-push-detached")) return;
                e.preventDefault();
                var done = false;
                function go() { if (done) return; done = true; form.setAttribute("data-push-detached", "1"); form.submit(); }
                setTimeout(go, 1500); // never trap the person on this page
                navigator.serviceWorker.getRegistration().then(function (reg) { return reg && reg.pushManager.getSubscription(); })
                    .then(function (sub) { return sub ? tellServer(sub.endpoint) : null; })
                    .catch(function () { /* the next sign-in re-checks everything */ }).then(go);
            });
        });

        // on every page load: finish an interrupted "turn off", or quietly keep an existing subscription saved
        if (supported) {
            var pending = null;
            try { pending = localStorage.getItem(PENDING); } catch (e) { pending = null; }
            var start = pending ? tellServer(pending).catch(function () { /* try again next visit */ }) : Promise.resolve();
            start.then(function () {
                if (Notification.permission !== "granted") return null;
                return currentSub().then(function (sub) {
                    if (sub) return postJSON("/api/push/subscribe", sub.toJSON()).catch(function () { /* next visit */ });
                    return null;
                });
            }).catch(function () { /* refresh() below reports the state */ }).then(refresh);
        } else {
            refresh();
        }
        window.AMC = window.AMC || {};
        window.AMC.push = { refresh: refresh };
    })();
    /* ───────────── 5. popover menus: account menu + public "More" (data-menu) ───────────── */
    (function menus() {
        var menus = Array.prototype.slice.call(doc.querySelectorAll("[data-menu]"));
        if (!menus.length) return;
        function parts(m) { return { t: m.querySelector("[data-menu-trigger]"), p: m.querySelector("[data-menu-panel]") }; }
        function isOpen(m) { var x = parts(m); return !!x.p && !x.p.hidden; }
        function setOpen(m, v, focusBack) {
            var x = parts(m);
            if (!x.t || !x.p) return;
            x.p.hidden = !v;
            x.t.setAttribute("aria-expanded", v ? "true" : "false");
            body.classList.toggle("menu-open", menus.some(isOpen));
            if (v) { var first = x.p.querySelector("a, button"); if (first && !x.t.matches(":hover")) { /* keep focus on trigger for touch */ } }
            if (!v && focusBack) { try { x.t.focus({ preventScroll: true }); } catch (e) { /* old browser */ } }
        }
        function closeAll(except, focusBack) { menus.forEach(function (m) { if (m !== except && isOpen(m)) setOpen(m, false, focusBack); }); }
        menus.forEach(function (m) {
            var x = parts(m);
            if (!x.t || !x.p) return;
            x.t.addEventListener("click", function (e) {
                e.stopPropagation();
                var v = !isOpen(m);
                closeAll(m, false);
                setOpen(m, v, false);
                if (v) { var np = $("notifPanel"); if (np && !np.hidden && $("notifBtn")) $("notifBtn").click(); }
            });
            x.p.addEventListener("keydown", function (e) {
                var items = Array.prototype.slice.call(x.p.querySelectorAll("a[href], button"));
                var i = items.indexOf(doc.activeElement);
                if (e.key === "ArrowDown") { e.preventDefault(); (items[i + 1] || items[0]).focus(); }
                else if (e.key === "ArrowUp") { e.preventDefault(); (items[i - 1] || items[items.length - 1]).focus(); }
            });
            x.t.addEventListener("keydown", function (e) {
                if (e.key === "ArrowDown") { e.preventDefault(); closeAll(m, false); setOpen(m, true, false); var f = x.p.querySelector("a, button"); if (f) f.focus(); }
            });
        });
        // outside tap/click closes (pointerdown also works on iOS for non-interactive areas)
        doc.addEventListener("pointerdown", function (e) {
            menus.forEach(function (m) { if (isOpen(m) && !m.contains(e.target)) setOpen(m, false, false); });
        });
        doc.addEventListener("keydown", function (e) {
            if (e.key !== "Escape") return;
            menus.forEach(function (m) { if (isOpen(m)) { e.preventDefault(); setOpen(m, false, true); } });
        });
        // other floating controls close an open menu
        ["notifBtn"].forEach(function (id) {
            var b = $(id);
            if (b) b.addEventListener("click", function () { closeAll(null, false); }, true);
        });
        window.addEventListener("pageshow", function (e) { if (e.persisted) closeAll(null, false); });
    })();

    /* ───────────── 6. virtual keyboard: body.kb-open hides bottom bar + floating buttons ───────────── */
    (function keyboard() {
        var vv = window.visualViewport;
        if (!vv) return;
        var base = Math.max(window.innerHeight, vv.height);
        function field() { var a = doc.activeElement; return !!a && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) && !/^(checkbox|radio|button|submit|file)$/.test(a.type || ""); }
        function check() {
            if (!field()) { base = Math.max(window.innerHeight, vv.height); body.classList.remove("kb-open"); return; }
            body.classList.toggle("kb-open", vv.height < base - 120);
        }
        vv.addEventListener("resize", check);
        doc.addEventListener("focusin", function () { setTimeout(check, 250); });
        doc.addEventListener("focusout", function () { setTimeout(check, 100); });
        window.addEventListener("orientationchange", function () { setTimeout(function () { base = Math.max(window.innerHeight, vv.height); check(); }, 400); });
    })();
})();
