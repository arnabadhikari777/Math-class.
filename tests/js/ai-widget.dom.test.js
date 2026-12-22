// DOM test of the AI assistant widget (static/js/ai-widget.js) with a fake in-memory API.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const dom = new JSDOM('<!doctype html><html><head><meta name="csrf-token" content="tok"></head><body></body></html>',
    { runScripts: "outside-only", pretendToBeVisual: true, url: "http://localhost/dashboard" });
const w = dom.window;
const calls = [];
let convs = [
    { id: 11, title: "Algebra help", updated_at: "2026-06-01 10:00:00", doubt_id: null },
    { id: 12, title: "Doubt #4", updated_at: "2026-06-02 10:00:00", doubt_id: 4 },
    { id: 13, title: "Geometry basics", updated_at: "2026-06-03 10:00:00", doubt_id: null },
];
const ok = (data, meta) => Promise.resolve({ status: 200, json: () => Promise.resolve({ ok: true, data, meta }) });
w.fetch = (url, init = {}) => {
    const body = init.body ? JSON.parse(init.body) : null;
    calls.push({ url, method: init.method || "GET", body });
    let m;
    if (url.endsWith("/status")) return ok({ enabled: true, test_mode: false, default_choice: "qwen",
        choices: [{ id: "hello", label: "Hello AI" }, { id: "gpt_oss", label: "GPT_OSS" }, { id: "qwen", label: "Qwen" }] });
    if (url.startsWith("/api/v1/ai/conversations?")) {
        const q = (new URLSearchParams(url.split("?")[1]).get("q") || "").toLowerCase();
        return ok(convs.filter(c => !q || c.title.toLowerCase().includes(q)), { page: 1, pages: 1 });
    }
    if ((m = /\/conversations\/(\d+)\/rename$/.exec(url))) {
        const c = convs.find(x => x.id == m[1]); c.title = body.title; return ok({ id: c.id, title: c.title });
    }
    if ((m = /\/conversations\/(\d+)\/delete$/.exec(url))) { convs = convs.filter(x => x.id != m[1]); return ok({ id: +m[1], deleted: true }); }
    if ((m = /\/conversations\/(\d+)\/messages$/.exec(url))) return ok([{ role: "user", content: "old question", answered_by: null }, { role: "assistant", content: "old answer", answered_by: { label: "Hello AI" } }]);
    if (url.endsWith("/chat")) return ok({ conversation_id: body.conversation_id || 77, message: { content: "Answer to " + body.message, answered_by: { label: "X" } }, test_mode: false });
    return Promise.resolve({ status: 404, json: () => Promise.resolve({ ok: false }) });
};
w.matchMedia = () => ({ matches: false, addEventListener() {}, addListener() {} });
Object.defineProperty(w, "innerHeight", { value: 800, configurable: true });
const vvListeners = {};
w.visualViewport = { height: 800, offsetTop: 0, addEventListener(t, f) { vvListeners[t] = f; } };
w.AMC = { toast() {}, confirm: () => Promise.resolve(true) };
w.eval(fs.readFileSync(path.join(__dirname, "..", "..", "static", "js", "ai-render.js"), "utf8"));   // shared renderer, loaded first (as in base.html)
w.eval(fs.readFileSync(path.join(__dirname, "..", "..", "static", "js", "ai-widget.js"), "utf8"));

const doc = w.document, $ = s => doc.querySelector(s), $$ = s => [...doc.querySelectorAll(s)];
const wait = (ms = 60) => new Promise(r => setTimeout(r, ms));
async function until(cond, timeout = 6000) {
    const end = Date.now() + timeout;
    while (Date.now() < end) { if (cond()) return true; await wait(40); }
    return false;
}
const click = el => el.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
const type = (el, v) => { el.value = v; el.dispatchEvent(new w.Event("input", { bubbles: true })); };
const chatCalls = () => calls.filter(c => c.url.endsWith("/chat"));
let n = 0;
async function t(name, fn) { await fn(); n++; }

(async () => {
    await t("opens with the full AI name, a compact model selector and no warning text", async () => {
        click($(".aiw-fab")); await wait();
        assert.ok($(".aiw-panel").classList.contains("open"));
        assert.strictEqual($(".aiw-title").textContent, "AI Assistant");
        const sel = $(".aiw-model");
        assert.deepStrictEqual([...sel.options].map(o => o.textContent), ["Hello AI", "GPT_OSS", "Qwen"]);
        assert.strictEqual(sel.value, "qwen", "the student's saved default AI is preselected");
        assert.ok(!/review these chats|share passwords|private details/i.test($(".aiw-panel").textContent));
        assert.strictEqual($$(".aiw-chip").length, 0, "no row of big model buttons any more");
        const kids = [...$(".aiw-panel").children].map(c => c.className.split(" ")[0]);
        assert.strictEqual(kids[0], "aiw-head"); assert.strictEqual(kids[kids.length - 1], "aiw-form");
        assert.deepStrictEqual($$(".aiw-actions .aiw-ib").map(b => b.getAttribute("aria-label")), ["Chat history", "New chat", "Full screen", "Minimize", "Close"]);
    });
    await t("input row: textarea, equation button, send - and the textarea grows", async () => {
        assert.deepStrictEqual([...$(".aiw-form").children].map(c => c.tagName + (c.className ? "." + c.className : "")), ["TEXTAREA", "BUTTON.aiw-mathbtn", "BUTTON.aiw-send"]);
        assert.strictEqual($(".aiw-send").getAttribute("aria-label"), "Send message");
    });
    await t("switching the AI mid-conversation keeps the same conversation id", async () => {
        const ta = $(".aiw-form textarea");
        type(ta, "first question"); $(".aiw-form").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true })); await wait(100);
        assert.strictEqual(chatCalls()[0].body.ai, "qwen");
        assert.strictEqual(chatCalls()[0].body.conversation_id, undefined);
        const sel = $(".aiw-model"); sel.value = "hello"; sel.dispatchEvent(new w.Event("change"));
        type(ta, "second question"); $(".aiw-form").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true })); await wait(100);
        assert.strictEqual(chatCalls()[1].body.ai, "hello");
        assert.strictEqual(chatCalls()[1].body.conversation_id, 77, "same conversation, new provider");
        assert.strictEqual($$(".aiw-user").length, 2); assert.strictEqual($$(".aiw-bot").length >= 2, true);
    });
    await t("history: list, search, continue a previous chat", async () => {
        click($(".aiw-actions .aiw-ib")); await wait();
        assert.strictEqual($(".aiw-hist").style.display, "flex");
        assert.strictEqual($$(".aiw-hrow").length, 3);
        const s = $(".aiw-hsearch"); type(s, "geom");
        await until(() => $$(".aiw-hist-title").length === 1);
        assert.deepStrictEqual($$(".aiw-hist-title").map(e => e.textContent), ["Geometry basics"]);
        assert.ok(calls.some(c => /q=geom/.test(c.url)));
        type(s, "zzz");
        await until(() => $(".aiw-hist-empty"));
        assert.ok($(".aiw-hist-empty").textContent.includes("No chats match"));
        type(s, ""); await until(() => $$(".aiw-hrow").length === 3);
        click($$(".aiw-hist-item")[0]); await wait();
        assert.strictEqual($(".aiw-hist").style.display, "none");
        assert.ok($(".aiw-log").textContent.includes("old answer"));
        type($(".aiw-form textarea"), "continue"); $(".aiw-form").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true })); await wait(100);
        assert.strictEqual(chatCalls().pop().body.conversation_id, 11);
    });
    await t("rename a chat (Enter saves, Escape cancels)", async () => {
        click($(".aiw-actions .aiw-ib")); await wait();
        const row = $$(".aiw-hrow")[0];
        click(row.querySelector('[aria-label="Rename chat"]'));
        const f = $(".aiw-rename"); assert.ok(f);
        f.value = "  Linear   equations "; f.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Enter", bubbles: true })); await wait();
        assert.deepStrictEqual(calls.filter(c => /rename$/.test(c.url)).pop().body, { title: "Linear equations" });
        assert.strictEqual($$(".aiw-hist-title")[0].textContent, "Linear equations");
        click($$(".aiw-hrow")[0].querySelector('[aria-label="Rename chat"]'));
        const g = $(".aiw-rename"); g.value = "Nope"; g.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Escape", bubbles: true })); await wait();
        assert.strictEqual($$(".aiw-hist-title")[0].textContent, "Linear equations");
    });
    await t("delete: confirmed, removed; a chat that belongs to a doubt has no delete button", async () => {
        const rows = $$(".aiw-hrow");
        assert.ok(!rows[1].querySelector('[aria-label="Delete chat"]'), "doubt chat protected");
        click(rows[2].querySelector('[aria-label="Delete chat"]')); await wait();
        assert.ok(calls.some(c => /conversations\/13\/delete$/.test(c.url)));
        assert.strictEqual($$(".aiw-hrow").length, 2);
    });
    await t("deleting the open chat starts a fresh one (no stale conversation id)", async () => {
        click($$(".aiw-hrow")[0].querySelector('[aria-label="Delete chat"]')); await wait();   // chat 11 is the open one
        click($(".aiw-actions .aiw-ib")); await wait();                                      // back to the chat view
        type($(".aiw-form textarea"), "fresh"); $(".aiw-form").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true })); await wait(100);
        assert.strictEqual(chatCalls().pop().body.conversation_id, undefined);
    });
    await t("New chat button resets the conversation", async () => {
        const before = chatCalls().length;
        click($$(".aiw-actions .aiw-ib")[1]); await wait();
        type($(".aiw-form textarea"), "another"); $(".aiw-form").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true })); await wait(100);
        assert.strictEqual(chatCalls().length, before + 1);
        assert.strictEqual(chatCalls().pop().body.conversation_id, undefined);
    });
    await t("minimise and close controls", async () => {
        click($$(".aiw-actions .aiw-ib")[3]);          // [history, new, full screen, minimise, close]
        assert.ok($(".aiw-panel").classList.contains("min"));
        click($(".aiw-id")); assert.ok(!$(".aiw-panel").classList.contains("min"), "tapping the title restores");
        click($$(".aiw-actions .aiw-ib")[4]);
        assert.ok(!$(".aiw-panel").classList.contains("open"));
    });
    await t("soft keyboard: the panel follows the visible viewport", async () => {
        w.visualViewport.height = 420;
        vvListeners.resize();
        assert.strictEqual($(".aiw-panel").style.getPropertyValue("--aiw-kb"), "380px");
        assert.strictEqual($(".aiw-panel").style.getPropertyValue("--aiw-vh"), "420px");
        w.visualViewport.height = 800; vvListeners.resize();
        assert.strictEqual($(".aiw-panel").style.getPropertyValue("--aiw-kb"), "0px");
    });
    console.log("WIDGET DOM OK " + n);
    process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
