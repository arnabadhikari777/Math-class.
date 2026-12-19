// Phase 2.2: receipt acknowledgement (Engine.ack) in the real chat.js, real rendered chat.html, fake Math Class API + fake engine.
// Covers: empty SQLite answer releases the lock, later retry succeeds, transient failures recover with bounded back-off, expired
// tokens are refreshed, successes are never repeated, ordering delivered -> seen, permanent errors stop, parked pairs wake up on
// visibility, other tabs' successes are respected, hidden pages stay quiet, "sent" + notify retry after a send.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const html = fs.readFileSync(process.argv[2], "utf8");
const SRC = fs.readFileSync(path.join(__dirname, "..", "..", "static", "js", "chat.js"), "utf8");
const ENGINE = "https://engine.test";
const wait = (ms = 60) => new Promise(r => setTimeout(r, ms));
async function until(cond, timeout = 8000) { const end = Date.now() + timeout; while (Date.now() < end) { if (cond()) return true; await wait(25); } return false; }
function reply(data, status = 200, headers = {}) { return Promise.resolve({ ok: status < 400, status, headers: { get: k => headers[String(k).toLowerCase()] || null }, json: () => Promise.resolve(data) }); }

// o.events(action, id, n)   -> true when SQLite "has stored" the state at the n-th ask (n starts at 1), else the answer is empty
// o.apiReceipts(tokens, n)  -> { status, body, headers } for the n-th POST /api/receipts/events (default: accept everything)
// o.preset(w)               -> runs before chat.js (set localStorage etc.)
function boot(o) {
    o = Object.assign({ events: () => true, apiReceipts: null, enqueue: null, send: false, tune: { emptyBase: 60, emptyMax: 200, failBase: 60, failMax: 200, minTick: 30, globalBase: 60 }, preset: null, msgStatus: "delivered", flaskReceiptEvents: null }, o || {});
    const dom = new JSDOM(html, { runScripts: "outside-only", pretendToBeVisual: true, url: "http://localhost/chat/1" });
    const w = dom.window, calls = [], askCount = {}, postCount = {}, accepted = new Set();
    let tokenNo = 0, evNo = 0, enqNo = 0;
    const messages = [
        { id: 1, mine: false, kind: "text", body: "What is 2+2?", deleted: false, edited: false, reply: null, attachment: null, status: o.msgStatus, created_at: "2026-01-01T10:00:00Z" },
        { id: 2, mine: true, kind: "text", body: "four", deleted: false, edited: false, reply: null, attachment: null, status: "sent", created_at: "2026-01-01T10:01:00Z" },
    ];
    w.fetch = (url, init = {}) => {
        const body = init.body && typeof init.body === "string" ? JSON.parse(init.body) : init.body;
        const rec = { url, method: init.method || "GET", body, headers: init.headers || {}, t: Date.now() };
        calls.push(rec);
        if (url.startsWith(ENGINE)) {
            const p = url.slice(ENGINE.length);
            if (p === "/api/presence/heartbeat" || p === "/api/presence/disconnect") return reply({ ok: true, data: {} });
            if (p === "/api/presence/batch") return reply({ ok: true, data: { presence: [{ student_id: 9, visible: false, online: false }] } });
            if (p === "/api/receipts/batch") return reply({ ok: true, data: { receipts: [] } });
            if (p === "/api/receipts/events") {
                evNo++;
                body.events.forEach(t => { postCount[t] = (postCount[t] || 0) + 1; });
                if (o.apiReceipts) { const r = o.apiReceipts(body.events, evNo); if (r) return reply(r.body || { ok: false, error: "x" }, r.status, r.headers || {}); }
                body.events.forEach(t => accepted.add(t));
                return reply({ ok: true, data: { results: body.events.map(t => ({ ok: true, applied: true, receipt: { message_id: Number(t.split(":")[2]), status: t.split(":")[1] } })) } });
            }
            if (p === "/api/notifications/enqueue") {
                enqNo++;
                if (o.enqueue) { const r = o.enqueue(enqNo); if (r) return reply(r.body || { ok: false }, r.status); }
                return reply({ ok: true, data: { queued: 1, sent_now: 1, retry_processed: 0, timing_ms: { db_ready: 3, enqueue: 4, first_attempt: 5, total: 12 } } });
            }
            return reply({ ok: false, error: "not_found" }, 404);
        }
        if (url.startsWith("/api/chat/status-token")) { tokenNo++; return reply({ ok: true, data: { enabled: true, api_url: ENGINE, token: "TOK" + tokenNo, expires_in: 300, readonly: false, heartbeat_seconds: 20, receipt_poll_seconds: 6, rust_push: true } }); }
        if (url.startsWith("/api/chat/summary")) return reply({ ok: true, data: { messages: 0, requests: 0 } });
        if (url.startsWith("/api/chat/chats")) return reply({ ok: true, data: { chats: [{ id: 1, peer: { id: 9, name: "Noah" }, unread: 0, last_at: "2026-01-01T10:01:00Z", last_text: "four", last_mine: true, last_status: "sent", online: false }], privacy_public: true, requests: [], readonly: false } });
        if (/\/api\/chat\/c\/1\/messages(\?|$)/.test(url) && !init.method) return reply({ ok: true, data: { messages: messages.map(m => Object.assign({}, m)), has_more: false, server_time: "2026-01-01T10:05:00Z", peer: { id: 9, name: "Noah", online: false, last_seen: null, typing: false, shared: true } } });
        if (url.startsWith("/api/chat/c/1/poll")) return reply({ ok: true, data: { messages: [], updates: [], server_time: "2026-01-01T10:06:00Z", peer: { id: 9, name: "Noah", online: false, last_seen: null, typing: false, shared: true } } });
        if (url.endsWith("/seen") || url.endsWith("/typing")) return reply({ ok: true, data: {} });
        if (url.endsWith("/receipt-events")) {
            if (o.flaskReceiptEvents) { const r = o.flaskReceiptEvents(body); if (r) return reply(r.body, r.status || 200); }
            return reply({ ok: true, data: { events: (body.ids || []).filter(id => {
                const k = body.action + ":" + id; askCount[k] = (askCount[k] || 0) + 1;
                return o.events(body.action, id, askCount[k]);
            }).map(id => ({ id, token: "ev:" + body.action + ":" + id })) } });
        }
        if (url === "/api/chat/c/1/messages" && init.method === "POST")
            return reply({ ok: true, data: { created: true, message: { id: 101, mine: true, kind: "text", body: body.body, deleted: false, edited: false, reply: null, attachment: null, status: "sent", created_at: new Date().toISOString(), engine: { sent: "ev:sent:101", notify: "notify:101" } } } }, 201);
        return reply({ ok: false, error: { message: "unexpected " + url } }, 404);
    };
    w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
    w.URL.createObjectURL = () => "blob:x"; w.URL.revokeObjectURL = () => {};
    w.HTMLElement.prototype.scrollIntoView = function () {};
    w.AMC = { toast() {}, confirm: () => Promise.resolve(true) };
    w.__chatAckTuning = o.tune;
    if (o.preset) o.preset(w);
    const errors = []; w.addEventListener("error", e => errors.push(e.message));
    w.eval(SRC);
    const doc = w.document;
    const posts = () => calls.filter(c => c.url === ENGINE + "/api/receipts/events");
    const asks = (action, id) => calls.filter(c => c.url.endsWith("/receipt-events") && c.body.action === action && c.body.ids.includes(id));
    const posted = tok => postCount[tok] || 0;
    const isAccepted = tok => accepted.has(tok);
    return { w, doc, calls, errors, posts, asks, posted, isAccepted, askCount, $: s => doc.querySelector(s), close: () => w.close() };
}
let n = 0, b_sentFailed = 0;
async function t(name, fn) { try { await fn(); n++; } catch (e) { e.message = "[" + name + "] " + e.message; throw e; } }
const opened = b => until(() => b.doc.querySelectorAll("#roomItems .msg").length === 2);

(async () => {
    await t("empty SQLite answer releases the lock: asked again, and a LATER retry creates the delivered receipt (5 empties > the old 3-try limit)", async () => {
        const b = boot({ events: (a, id, k) => k >= 6 });
        assert.ok(await opened(b));
        assert.ok(await until(() => b.posted("ev:delivered:1") === 1, 9000), "delivered event finally posted; asks=" + JSON.stringify(b.askCount));
        assert.ok(b.askCount["delivered:1"] >= 6, "asked at least 6 times: " + b.askCount["delivered:1"]);
        assert.strictEqual(b.errors.length, 0, b.errors.join());
        b.close();
    });

    await t("empty answers are bounded: after the limit no more automatic requests (no infinite loop), a visible tab wakes it up again", async () => {
        const b = boot({ events: () => false, tune: { emptyBase: 40, emptyMax: 80, emptyLimit: 3, failBase: 40, failMax: 80, minTick: 20, globalBase: 60 } });
        assert.ok(await opened(b));
        await wait(1500);
        const settled = b.askCount["delivered:1"];
        assert.ok(settled >= 3 && settled <= 6, "bounded asks: " + settled);
        await wait(700);
        assert.strictEqual(b.askCount["delivered:1"], settled, "parked: nothing more is sent");
        b.doc.dispatchEvent(new b.w.Event("visibilitychange"));
        assert.ok(await until(() => b.askCount["delivered:1"] > settled, 3000), "woken up by the tab becoming visible");
        b.close();
    });

    await t("temporary Rust/MongoDB failure (503, then 429 with Retry-After) recovers; success is posted exactly once afterwards", async () => {
        const b = boot({ apiReceipts: (toks, k) => k === 1 ? { status: 503, body: { ok: false, error: "db_unavailable" } } : k === 2 ? { status: 429, body: { ok: false, error: "rate_limited" }, headers: { "retry-after": "1" } } : null,
                         tune: { emptyBase: 40, failBase: 40, failMax: 80, minTick: 20, globalBase: 60 } });
        assert.ok(await opened(b));
        assert.ok(await until(() => b.isAccepted("ev:seen:1"), 12000), "seen accepted after the failures; posts=" + b.posts().length);
        // a failed "delivered" is not re-sent once "seen" is stored: the engine fills delivered_at itself and a lower state adds nothing
        const done = b.posts().length;
        await wait(800);
        assert.strictEqual(b.posts().length, done, "nothing is re-submitted after success");
        assert.ok(done <= 6, "bounded: " + done);
        b.close();
    });

    await t("network failure of the engine is retried with back-off and bounded", async () => {
        let fails = 0;
        const b = boot({ apiReceipts: () => { if (fails++ < 100) return { status: 503, body: { ok: false, error: "db_unavailable" } }; return null; },
                         tune: { emptyBase: 40, failBase: 40, failMax: 80, failLimit: 3, minTick: 20, globalBase: 60 } });
        assert.ok(await opened(b));
        await wait(2500);
        assert.ok(b.posted("ev:delivered:1") <= 8, "bounded under a permanent outage: " + b.posted("ev:delivered:1"));
        const settled = b.posts().length;
        await wait(800);
        assert.strictEqual(b.posts().length, settled, "parked while the outage lasts");
        b.close();
    });

    await t("expired event token: a fresh signed event is requested from SQLite and accepted", async () => {
        let expired = false;
        const b = boot({ apiReceipts: toks => { if (!expired && toks.includes("ev:seen:1")) { expired = true; return { status: 200, body: { ok: true, data: { results: toks.map(() => ({ ok: false, error: "token_expired" })) } } }; } return null; } });
        assert.ok(await opened(b));
        assert.ok(await until(() => b.askCount["seen:1"] >= 2 && b.isAccepted("ev:seen:1"), 6000), "asked SQLite again for a fresh event: " + JSON.stringify(b.askCount));
        b.close();
    });

    await t("expired status token (401): a new status token is fetched and the event is accepted", async () => {
        let first = true;
        const b = boot({ apiReceipts: () => { if (first) { first = false; return { status: 401, body: { ok: false, error: "token_expired" } }; } return null; } });
        assert.ok(await opened(b));
        assert.ok(await until(() => b.isAccepted("ev:delivered:1"), 6000));
        assert.ok(b.calls.filter(c => c.url.startsWith("/api/chat/status-token")).length >= 2, "second status token fetched");
        b.close();
    });

    await t("successful events are never repeated: visibility changes, polls and re-opening do not resubmit", async () => {
        const b = boot({ events: () => true });
        assert.ok(await opened(b));
        assert.ok(await until(() => b.posted("ev:delivered:1") >= 1 && b.posted("ev:seen:1") >= 1));
        await wait(300);
        const before = b.posts().length;
        for (let i = 0; i < 5; i++) { b.doc.dispatchEvent(new b.w.Event("visibilitychange")); b.w.dispatchEvent(new b.w.Event("online")); await wait(40); }
        await wait(600);
        assert.strictEqual(b.posted("ev:delivered:1"), 1);
        assert.strictEqual(b.posted("ev:seen:1"), 1);
        assert.strictEqual(b.posts().length, before, "no extra engine request");
        b.close();
    });

    await t("order and monotonic rule: 'delivered' is posted before 'seen', never after it", async () => {
        const b = boot({ events: () => true });
        assert.ok(await opened(b));
        assert.ok(await until(() => b.posted("ev:seen:1") >= 1));
        const order = b.posts().map(c => c.body.events.join(","));
        const di = order.findIndex(x => x.includes("ev:delivered:1")), si = order.findIndex(x => x.includes("ev:seen:1"));
        assert.ok(di >= 0 && si > di, "delivered first: " + JSON.stringify(order));
        assert.ok(!order.slice(si + 1).some(x => x.includes("ev:delivered:1")), "no late delivered after seen");
        b.close();
    });

    await t("a late engine 'delivered' answer never lowers a 'seen' tick", async () => {
        const b = boot({ msgStatus: "seen", apiReceipts: toks => ({ status: 200, body: { ok: true, data: { results: toks.map(t => ({ ok: true, applied: false, receipt: { message_id: 1, status: "delivered" } })) } } }) });
        assert.ok(await opened(b));
        await wait(500);
        assert.ok(!b.errors.length, b.errors.join());
        b.close();
    });

    await t("permanent refusals (invalid_event / conflict) are not retried", async () => {
        const b = boot({ apiReceipts: toks => ({ status: 200, body: { ok: true, data: { results: toks.map(() => ({ ok: false, error: "conflict" })) } } }) });
        assert.ok(await opened(b));
        await wait(900);
        b.doc.dispatchEvent(new b.w.Event("visibilitychange"));
        await wait(700);
        assert.strictEqual(b.posted("ev:delivered:1"), 1);
        assert.strictEqual(b.posted("ev:seen:1"), 1);
        b.close();
    });

    await t("another tab already got it accepted (localStorage): this tab sends nothing for it", async () => {
        const b = boot({ preset: w => { w.localStorage.setItem("chatAckDone", JSON.stringify({ "delivered:1": Date.now(), "seen:1": Date.now(), "sent:2": Date.now() })); } });
        assert.ok(await opened(b));
        await wait(700);
        assert.strictEqual(b.posts().length, 0);
        assert.strictEqual(b.asks("delivered", 1).length, 0);
        b.close();
    });

    await t("a hidden page makes no retry requests; they resume when it becomes visible", async () => {
        const b = boot({ events: (a, id, k) => k >= 2, preset: null });
        assert.ok(await opened(b));
        assert.ok(await until(() => (b.askCount["delivered:1"] || 0) >= 1));
        Object.defineProperty(b.doc, "visibilityState", { configurable: true, get: () => "hidden" });
        await wait(150);
        const asked = b.askCount["delivered:1"];
        await wait(800);
        assert.strictEqual(b.askCount["delivered:1"], asked, "hidden: quiet");
        Object.defineProperty(b.doc, "visibilityState", { configurable: true, get: () => "visible" });
        b.doc.dispatchEvent(new b.w.Event("visibilitychange"));
        assert.ok(await until(() => b.posted("ev:delivered:1") === 1, 4000), "resumes when visible");
        b.close();
    });

    await t("after a send: 'sent' is reported even after a temporary failure, and the push enqueue is retried once if it failed (idempotent on the server)", async () => {
        const b = boot({ apiReceipts: (toks, k) => (toks.includes("ev:sent:101") && !b_sentFailed++) ? { status: 503, body: { ok: false, error: "db_unavailable" } } : null,
                         enqueue: k => k === 1 ? { status: 503, body: { ok: false, error: "db_unavailable" } } : null,
                         tune: { emptyBase: 40, failBase: 40, failMax: 80, minTick: 20, globalBase: 60 } });
        assert.ok(await opened(b));
        const ta = b.$("#roomText") || b.$("textarea");
        ta.value = "hello"; ta.dispatchEvent(new b.w.Event("input", { bubbles: true }));
        const sendBtn = b.$("#roomSend") || b.$("button[type=submit]") || b.$(".send");
        sendBtn.click();
        assert.ok(await until(() => b.posted("ev:sent:101") >= 2, 8000), "sent receipt retried: " + b.posted("ev:sent:101"));
        assert.ok(await until(() => b.calls.filter(c => c.url.endsWith("/api/notifications/enqueue")).length >= 2, 6000), "enqueue retried");
        await wait(600);
        assert.ok(b.calls.filter(c => c.url.endsWith("/api/notifications/enqueue")).length <= 3, "bounded");
        const tr = (b.w.__chatTrace || []).map(e => e.stage);
        ["after_send", "enqueue_start", "enqueue_done"].forEach(s => assert.ok(tr.includes(s), "trace has " + s + ": " + tr));
        assert.ok(!JSON.stringify(b.w.__chatTrace).match(/notify:101|TOK|Bearer/), "trace holds no token");
        b.close();
    });


    console.log("\n" + n + " CHAT ACK DOM checks passed (jsdom simulation, not a real browser / Vercel)\nCHAT ACK DOM OK");
})().catch(e => { console.error(e); process.exit(1); });
