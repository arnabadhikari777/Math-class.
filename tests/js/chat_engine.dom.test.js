// DOM tests of the Chat Status Engine client inside static/js/chat.js (real rendered chat.html + a fake Math Class API + a fake engine).
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const html = fs.readFileSync(process.argv[2], "utf8");
const SRC = fs.readFileSync(path.join(__dirname, "..", "..", "static", "js", "chat.js"), "utf8");
const ENGINE = "https://engine.test";
const wait = (ms = 60) => new Promise(r => setTimeout(r, ms));
async function until(cond, timeout = 6000) { const end = Date.now() + timeout; while (Date.now() < end) { if (cond()) return true; await wait(40); } return false; }
function reply(data, status = 200) { return Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(data) }); }

// opts: engine (bool), readonly, shared, flaskOnline, enginePresence, engineReceipts, sqliteMine, down, expireFirst
function boot(opts) {
    const o = Object.assign({ engine: true, readonly: false, shared: true, flaskOnline: false, enginePresence: null, engineReceipts: [], sqliteMine: "sent", down: false, expireFirst: false }, opts);
    const dom = new JSDOM(html, { runScripts: "outside-only", pretendToBeVisual: true, url: "http://localhost/chat/1" });
    const w = dom.window, calls = [], tokens = [];
    let tokenNo = 0, expiredOnce = false;
    const messages = [
        { id: 1, mine: false, kind: "text", body: "What is 2+2?", deleted: false, edited: false, reply: null, attachment: null, status: "delivered", created_at: "2026-01-01T10:00:00Z" },
        { id: 2, mine: true, kind: "text", body: "four", deleted: false, edited: false, reply: null, attachment: null, status: o.sqliteMine, created_at: "2026-01-01T10:01:00Z" },
    ];
    const peer = () => ({ id: 9, name: "Noah", online: o.flaskOnline, last_seen: null, typing: false, shared: o.shared });
    w.fetch = (url, init = {}) => {
        const body = init.body && typeof init.body === "string" ? JSON.parse(init.body) : init.body;
        const rec = { url, method: init.method || "GET", body, headers: init.headers || {}, credentials: init.credentials, mode: init.mode };
        calls.push(rec);
        if (url.startsWith(ENGINE)) {
            if (o.down) return Promise.reject(new TypeError("network down"));
            const p = url.slice(ENGINE.length), auth = rec.headers.Authorization || "";
            if (o.expireFirst && !expiredOnce && auth === "Bearer TOK1") { expiredOnce = true; rec.expired = true; return reply({ ok: false, error: "token_expired" }, 401); }
            if (p === "/api/presence/heartbeat") return reply({ ok: true, data: { connection_id: body.connection_id } });
            if (p === "/api/presence/disconnect") return reply({ ok: true, data: { disconnected: true } });
            if (p === "/api/presence/batch") return reply({ ok: true, data: { presence: o.enginePresence || [{ student_id: 9, visible: false, online: false }] } });
            if (p === "/api/receipts/batch") return reply({ ok: true, data: { receipts: o.engineReceipts } });
            if (p === "/api/receipts/events") return reply({ ok: true, data: { results: body.events.map(t => ({ ok: true, applied: true, receipt: { message_id: Number(String(t).split(":")[1]), status: String(t).split(":")[0] } })) } });
            if (p === "/api/notifications/enqueue" || p === "/api/notifications/subscription") return reply({ ok: true, data: {} });
            return reply({ ok: false, error: "not_found" }, 404);
        }
        if (url.startsWith("/api/chat/status-token")) {
            if (!o.engine) return reply({ ok: true, data: { enabled: false } });
            tokenNo++; tokens.push("TOK" + tokenNo);
            return reply({ ok: true, data: { enabled: true, api_url: ENGINE, token: "TOK" + tokenNo, expires_in: 300, readonly: o.readonly, heartbeat_seconds: 20, receipt_poll_seconds: 6, rust_push: false } });
        }
        if (url.startsWith("/api/chat/summary")) return reply({ ok: true, data: { messages: 0, requests: 0 } });
        if (url.startsWith("/api/chat/chats")) return reply({ ok: true, data: { chats: [{ id: 1, peer: { id: 9, name: "Noah" }, unread: 0, last_at: "2026-01-01T10:01:00Z", last_text: "four", last_mine: true, last_status: "seen", online: false }], privacy_public: true, requests: [], readonly: o.readonly } });
        if (/\/api\/chat\/c\/1\/messages(\?|$)/.test(url) && !init.method) return reply({ ok: true, data: { messages: messages.map(m => Object.assign({}, m)), has_more: false, server_time: "2026-01-01T10:05:00Z", peer: peer() } });
        if (url.startsWith("/api/chat/c/1/poll")) return reply({ ok: true, data: { messages: [], updates: [], server_time: "2026-01-01T10:06:00Z", peer: peer() } });
        if (url.endsWith("/seen") || url.endsWith("/typing")) return reply({ ok: true, data: {} });
        if (url.endsWith("/receipt-events")) {
            const ids = (body.ids || []).filter(i => i === 1 || i === 2 || i > 100);
            return reply({ ok: true, data: { events: ids.map(i => ({ id: i, token: body.action + ":" + i })) } });
        }
        if (url === "/api/chat/c/1/messages" && init.method === "POST")
            return reply({ ok: true, data: { created: true, message: { id: 101, mine: true, kind: "text", body: body.body, deleted: false, edited: false, reply: null, attachment: null, status: "sent", created_at: new Date().toISOString(), engine: { sent: "sent:101" } } } }, 201);
        return reply({ ok: false, error: { message: "unexpected " + url } }, 404);
    };
    w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
    w.URL.createObjectURL = () => "blob:x"; w.URL.revokeObjectURL = () => {};
    w.HTMLElement.prototype.scrollIntoView = function () {};
    w.AMC = { toast() {}, confirm: () => Promise.resolve(true) };
    const errors = [];
    w.addEventListener("error", e => errors.push(e.message));
    w.eval(SRC);
    const doc = w.document;
    if (o.readonly) doc.getElementById("chatApp").setAttribute("data-readonly", "1");
    return { w, doc, calls, tokens, errors, $: s => doc.querySelector(s), engineCalls: () => calls.filter(c => c.url.startsWith(ENGINE)), path: c => c.url.slice(ENGINE.length) };
}

let n = 0;
async function t(name, fn) { try { await fn(); n++; } catch (e) { e.message = "[" + name + "] " + e.message; throw e; } }

(async () => {
    await t("engine OFF: chat works, no engine call is ever made, single grey tick for 'sent'", async () => {
        const b = boot({ engine: false });
        assert.ok(await until(() => b.doc.querySelectorAll("#roomItems .msg").length === 2));
        await wait(300);
        assert.strictEqual(b.engineCalls().length, 0);
        assert.ok(b.$(".msg.mine .tick.sent"), "status sent -> tick.sent");
        assert.ok(!b.$(".msg.mine .tick.seen"));
        assert.strictEqual(b.errors.length, 0, b.errors.join());
    });

    await t("engine ON: heartbeat uses a Bearer header, a connection id, no cookies and never a token in the URL", async () => {
        const b = boot({});
        assert.ok(await until(() => b.engineCalls().some(c => b.path(c) === "/api/presence/heartbeat")));
        const hb = b.engineCalls().find(c => b.path(c) === "/api/presence/heartbeat");
        assert.strictEqual(hb.method, "POST");
        assert.strictEqual(hb.headers.Authorization, "Bearer TOK1");
        assert.strictEqual(hb.credentials, "omit");
        assert.strictEqual(hb.mode, "cors");
        assert.ok(/^[A-Za-z0-9_-]{8,64}$/.test(hb.body.connection_id), hb.body.connection_id);
        assert.ok(b.engineCalls().every(c => !/token=|jwt=|access_token/i.test(c.url)));
    });

    await t("presence: engine 'online' is shown when the server says offline; Last Seen is merged", async () => {
        const b = boot({ enginePresence: [{ student_id: 9, visible: true, online: true, last_seen: "2026-01-01T10:05:30Z" }] });
        assert.ok(await until(() => b.$("#roomStatus") && b.$("#roomStatus").textContent === "online"), "status: " + (b.$("#roomStatus") || {}).textContent);
    });

    await t("privacy: a peer who hides their status (shared=false) is NEVER shown online, whatever the engine says", async () => {
        const b = boot({ shared: false, enginePresence: [{ student_id: 9, visible: true, online: true, last_seen: "2026-01-01T10:05:30Z" }] });
        assert.ok(await until(() => b.engineCalls().some(c => b.path(c) === "/api/presence/batch")));
        await wait(200);
        assert.notStrictEqual(b.$("#roomStatus").textContent, "online");
        assert.ok(!/last seen/.test(b.$("#roomStatus").textContent));
    });

    await t("engine says 'not visible' -> the server's own answer stays (no invented data)", async () => {
        const b = boot({ flaskOnline: true, enginePresence: [{ student_id: 9, visible: false, online: false }] });
        assert.ok(await until(() => b.$("#roomStatus") && b.$("#roomStatus").textContent === "online"));
    });

    await t("receipts: engine 'seen' turns a SQLite 'sent' tick into the red double tick", async () => {
        const b = boot({ sqliteMine: "sent", engineReceipts: [{ message_id: 2, status: "seen" }] });
        assert.ok(await until(() => b.doc.querySelectorAll("#roomItems .msg").length === 2));
        b.doc.dispatchEvent(new b.w.Event("visibilitychange"));
        assert.ok(await until(() => b.$(".msg.mine .tick.seen")), "red 'seen' tick expected");
        assert.ok(!b.$(".msg.mine .tick.sent"));
        assert.strictEqual(b.$(".msg.mine .tick.seen svg").getAttribute("viewBox"), "0 0 24 24");
        assert.strictEqual(b.$(".msg.mine .tick.seen svg").querySelectorAll("path").length, 2, "double tick");
    });

    await t("receipts never go backwards: SQLite 'seen' + engine 'delivered' stays seen", async () => {
        const b = boot({ sqliteMine: "seen", engineReceipts: [{ message_id: 2, status: "delivered" }] });
        assert.ok(await until(() => b.$(".msg.mine .tick.seen")));
        b.doc.dispatchEvent(new b.w.Event("visibilitychange"));
        await wait(300);
        assert.ok(b.$(".msg.mine .tick.seen") && !b.$(".msg.mine .tick.delivered"));
    });

    await t("delivered ticks are double and grey; 'sent' is a single path", async () => {
        const b = boot({ sqliteMine: "delivered" });
        assert.ok(await until(() => b.$(".msg.mine .tick.delivered")));
        assert.strictEqual(b.$(".msg.mine .tick.delivered svg").querySelectorAll("path").length, 2);
        const c = boot({ sqliteMine: "sent" });
        assert.ok(await until(() => c.$(".msg.mine .tick.sent")));
        assert.strictEqual(c.$(".msg.mine .tick.sent svg").querySelectorAll("path").length, 1);
    });

    await t("recipient app reports delivered then seen: Math Class signs the events, the engine receives only those tokens", async () => {
        const b = boot({});
        assert.ok(await until(() => b.engineCalls().some(c => b.path(c) === "/api/receipts/events" && c.body.events.includes("delivered:1"))));
        assert.ok(await until(() => b.engineCalls().some(c => b.path(c) === "/api/receipts/events" && c.body.events.includes("seen:1"))));
        const flask = b.calls.filter(c => /receipt-events$/.test(c.url)).map(c => c.body.action);
        assert.ok(flask.includes("delivered") && flask.includes("seen"));
        // the browser never chose sender/recipient/conversation: it only sent opaque tokens
        b.engineCalls().filter(c => b.path(c) === "/api/receipts/events").forEach(c => assert.deepStrictEqual(Object.keys(c.body), ["events"]));
        // the same message is not reported twice
        await wait(400);
        const dup = b.engineCalls().filter(c => b.path(c) === "/api/receipts/events" && c.body.events.includes("seen:1"));
        assert.strictEqual(dup.length, 1);
    });

    await t("sending: the signed 'sent' token goes to the engine and never stays on the message", async () => {
        const b = boot({});
        assert.ok(await until(() => b.doc.querySelectorAll("#roomItems .msg").length === 2));
        b.$("#roomText").value = "hello"; b.$("#roomText").dispatchEvent(new b.w.Event("input"));
        b.$("#roomForm").dispatchEvent(new b.w.Event("submit", { cancelable: true, bubbles: true }));
        assert.ok(await until(() => b.doc.querySelectorAll("#roomItems .msg").length === 3 && !b.$(".msg.pending")));
        assert.ok(await until(() => b.engineCalls().some(c => b.path(c) === "/api/receipts/events" && c.body.events.includes("sent:101"))));
    });

    await t("token expiry: a 401 token_expired triggers ONE renewal and the call is retried with the new token", async () => {
        const b = boot({ expireFirst: true });
        assert.ok(await until(() => b.engineCalls().some(c => c.expired)), "a call was rejected as expired");
        const rejected = b.engineCalls().find(c => c.expired);
        assert.ok(await until(() => b.engineCalls().some(c => c !== rejected && b.path(c) === b.path(rejected) && c.headers.Authorization === "Bearer TOK2"
            && JSON.stringify(c.body) === JSON.stringify(rejected.body))), "the rejected call is repeated with TOK2");
        assert.deepStrictEqual(b.tokens.slice(0, 2), ["TOK1", "TOK2"]);
        assert.strictEqual(b.engineCalls().filter(c => c.expired).length, 1, "only one expiry, no renewal loop");
        assert.ok(b.calls.filter(c => c.url.startsWith("/api/chat/status-token")).length >= 2);
    });

    await t("engine DOWN (network errors): chat still opens, sending still works, no error, no request storm", async () => {
        const b = boot({ down: true });
        assert.ok(await until(() => b.doc.querySelectorAll("#roomItems .msg").length === 2));
        b.$("#roomText").value = "still works"; b.$("#roomText").dispatchEvent(new b.w.Event("input"));
        b.$("#roomForm").dispatchEvent(new b.w.Event("submit", { cancelable: true, bubbles: true }));
        assert.ok(await until(() => b.doc.querySelectorAll("#roomItems .msg").length === 3 && !b.$(".msg.pending")));
        assert.ok(b.$(".msg.mine .tick.sent"));
        await wait(600);
        assert.ok(b.engineCalls().length <= 6, "backoff expected, got " + b.engineCalls().length + " engine calls");
        assert.strictEqual(b.errors.length, 0, b.errors.join());
    });

    await t("read-only (view-as): token fetched for reading, but NO heartbeat and NO receipt events", async () => {
        const b = boot({ readonly: true });
        assert.ok(await until(() => b.calls.some(c => c.url.startsWith("/api/chat/status-token"))));
        await wait(500);
        assert.ok(!b.engineCalls().some(c => b.path(c) === "/api/presence/heartbeat"));
        assert.ok(!b.engineCalls().some(c => b.path(c) === "/api/receipts/events"));
        assert.ok(!b.calls.some(c => /receipt-events$/.test(c.url)));
    });

    await t("tab close: a keepalive disconnect for THIS connection is sent (best effort)", async () => {
        const b = boot({});
        assert.ok(await until(() => b.engineCalls().some(c => b.path(c) === "/api/presence/heartbeat")));
        b.w.dispatchEvent(new b.w.Event("pagehide"));
        const d = b.engineCalls().find(c => b.path(c) === "/api/presence/disconnect");
        assert.ok(d, "disconnect call");
        const hb = b.engineCalls().find(c => b.path(c) === "/api/presence/heartbeat");
        assert.strictEqual(d.body.connection_id, hb.body.connection_id);
    });

    console.log("CHAT ENGINE DOM OK (" + n + " checks)");
    process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
