// Standalone (no jsdom) test of the Chat Status Engine client's timeout / fallback behaviour.
// It cuts the Engine block out of static/js/chat.js and runs it in a vm with tiny stubs. It proves the browser logic only:
// a real Vercel cold start or a real phone is NOT simulated here.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const src = fs.readFileSync(path.join(__dirname, "..", "..", "static", "js", "chat.js"), "utf8");
const a = src.indexOf("var Engine = (function () {");
const b = src.indexOf("Engine.start();", a);
assert(a > 0 && b > a, "Engine block not found in chat.js");
const block = src.slice(a, b);                       // "var Engine = (function () {...})();"

function sandbox(cfg, fetchImpl) {
    const timers = [];
    const listeners = {};
    const win = {
        sessionStorage: { getItem: () => null, setItem: () => {} },
        addEventListener: (n, f) => { (listeners[n] = listeners[n] || []).push(f); },
        navigator: {}, Notification: undefined,
    };
    const doc = { addEventListener: () => {}, visibilityState: "visible", hidden: false };
    const ctx = {
        window: win, document: doc, console,
        fetch: fetchImpl, AbortController, Promise, JSON, Math, Date, Error, Array, Object, Number, String, RegExp, parseInt,
        setTimeout: (f, ms) => { const t = { f, ms, cleared: false }; timers.push(t); return t; },
        clearTimeout: (t) => { if (t) t.cleared = true; },
        setInterval: () => ({}), clearInterval: () => {},
        api: (url) => Promise.resolve({ ok: true, data: Object.assign({ enabled: true, token: "TOK", expires_in: 300, api_url: "https://engine.test",
                                                                          heartbeat_seconds: 20, receipt_poll_seconds: 6 }, cfg) }),
        visible: () => true, registerPush: () => {}, syncReceipts: () => {},
    };
    vm.createContext(ctx);
    vm.runInContext(block + "\nthis.Engine = Engine;", ctx);
    return { Engine: ctx.Engine, timers, ctx };
}

(async () => {
    let n = 0; const ok = (c, m) => { assert(c, m); n++; console.log("ok - " + m); };

    // 1. a call that never answers is aborted after the configured timeout, never rejects, and the chat carries on
    let aborted = false;
    const hang = (url, init) => new Promise((res, rej) => { init.signal.addEventListener("abort", () => { aborted = true; rej(new Error("aborted")); }); });
    let s = sandbox({ request_timeout_seconds: 3 }, hang);
    s.Engine.set("watchIds", () => [9]);
    s.Engine.refreshPresence();
    await new Promise(r => setTimeout(r, 30));
    const t = s.timers.find(x => x.ms === 3000);
    ok(!!t, "the abort timer uses request_timeout_seconds from the server (3 s)");
    t.f();
    await new Promise(r => setTimeout(r, 30));
    ok(aborted, "a stalled engine call is aborted when the timer fires");

    // 2. default 8 s when the server sends nothing, and the value is clamped to 2..30 s
    s = sandbox({}, hang); s.Engine.set("watchIds", () => [9]); s.Engine.refreshPresence(); await new Promise(r => setTimeout(r, 30));
    ok(s.timers.some(x => x.ms === 8000), "default timeout is 8 s");
    s = sandbox({ request_timeout_seconds: 9999 }, hang); s.Engine.set("watchIds", () => [9]); s.Engine.refreshPresence(); await new Promise(r => setTimeout(r, 30));
    ok(s.timers.some(x => x.ms === 30000), "an absurd value is clamped to 30 s");

    // 3. a fast, healthy answer clears the timer
    const fast = () => Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ ok: true, data: { presence: [] } }) });
    s = sandbox({ request_timeout_seconds: 5 }, fast); s.Engine.set("watchIds", () => [9]); s.Engine.refreshPresence(); await new Promise(r => setTimeout(r, 30));
    ok(s.timers.filter(x => x.ms === 5000).every(x => x.cleared), "the timer is cleared after a normal answer");

    // 4. after a failure the client backs off instead of hammering the engine
    let calls = 0;
    const down = () => { calls++; return Promise.reject(new TypeError("network down")); };
    s = sandbox({}, down); s.Engine.set("watchIds", () => [9]);
    s.Engine.refreshPresence(); await new Promise(r => setTimeout(r, 30));
    s.Engine.refreshPresence(); s.Engine.refreshPresence(); await new Promise(r => setTimeout(r, 30));
    ok(calls === 1, "after one failure further calls wait for the back-off (1 request, not 3)");

    console.log("\n" + n + " engine-timeout checks passed (simulation, not a real Vercel)");
})().catch((e) => { console.error("FAIL", e); process.exit(1); });
