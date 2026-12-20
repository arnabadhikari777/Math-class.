// Interaction tests for the WhatsApp-style message selection (long press / right click, multi select, top toolbar, bulk delete).
// Runs static/js/chat.js against the real rendered chat.html with a fake in-memory API (same approach as chat.dom.test.js).
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const baseHtml = fs.readFileSync(process.argv[2], "utf8");
const SRC = fs.readFileSync(path.join(__dirname, "..", "..", "static", "js", "chat.js"), "utf8");
const wait = (ms = 60) => new Promise(r => setTimeout(r, ms));

function boot(opts = {}) {
    const html = opts.readonly ? baseHtml.replace('data-readonly="0"', 'data-readonly="1"') : baseHtml;
    const dom = new JSDOM(html, { runScripts: "outside-only", pretendToBeVisual: true, url: "http://localhost/chat/1" });
    const w = dom.window, log = [];
    const mk = (id, mine, body, extra = {}) => Object.assign({ id, mine, kind: "text", body, deleted: false, edited: false, reply: null, attachment: null,
        status: mine ? "seen" : "delivered", created_at: "2026-01-01T10:0" + id + ":00Z" }, extra);
    const store = {
        messages: [mk(1, false, "see https://example.com/page now"), mk(2, true, "two"), mk(3, true, "three"),
                   mk(4, false, "four", { reply: { id: 2, mine: true, text: "two", deleted: false } }), mk(5, true, "five")],
        updates: [], incoming: [], fail: {}, failSend: false, next: 100,
    };
    const reply = (data, status = 200) => Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(data) });
    w.fetch = (url, init = {}) => {
        const body = init.body && typeof init.body === "string" ? JSON.parse(init.body) : init.body;
        log.push({ url, method: init.method || "GET", body });
        if (url.startsWith("/api/chat/summary")) return reply({ ok: true, data: { messages: 0, requests: 0 } });
        if (url.startsWith("/api/chat/chats")) return reply({ ok: true, data: { chats: [{ id: 1, peer: { id: 9, name: "Noah", avatar: null }, unread: 0, last_at: "2026-01-01T10:01:00Z", last_text: "x", last_mine: true, last_status: "seen", online: true }], privacy_public: true, requests: [] } });
        if (/\/api\/chat\/c\/1\/messages(\?|$)/.test(url) && !init.method)
            return reply({ ok: true, data: { messages: store.messages.slice(), has_more: false, server_time: "2026-01-01T10:05:00Z", peer: { id: 9, name: "Noah", avatar: null, online: true, last_seen: null, typing: false } } });
        if (url.startsWith("/api/chat/c/1/poll")) {
            const inc = store.incoming.splice(0), upd = store.updates.splice(0);
            return reply({ ok: true, data: { messages: inc, updates: upd, server_time: "2026-01-01T10:06:00Z", peer: { online: true, last_seen: null, typing: false } } });
        }
        if (url.endsWith("/seen") || url.endsWith("/typing")) return reply({ ok: true, data: {} });
        if (url === "/api/chat/c/1/messages" && init.method === "POST") {
            if (store.failSend) return reply({ ok: false, error: { message: "nope" } }, 400);
            const m = mk(++store.next, true, body.body, { status: "sent", created_at: new Date().toISOString() });
            return reply({ ok: true, data: { message: m, created: true } }, 201);
        }
        let mm;
        if ((mm = /\/api\/chat\/messages\/(\d+)\/(hide|delete)$/.exec(url))) {
            if (store.fail[mm[1]]) return reply({ ok: false, error: { message: "Server said no" } }, 400);
            return reply({ ok: true, data: {} });
        }
        return reply({ ok: false, error: { message: "unexpected " + url } }, 404);
    };
    w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
    w.URL.createObjectURL = () => "blob:fake"; w.URL.revokeObjectURL = () => {};
    w.HTMLElement.prototype.scrollIntoView = function () { this.scrolled = true; };
    const toasts = [];
    w.AMC = { toast(k, m) { toasts.push(k + ":" + m); } };
    const clip = { text: null };
    Object.defineProperty(w.navigator, "clipboard", { value: { writeText: t => { clip.text = t; return Promise.resolve(); } }, configurable: true });
    w.eval(SRC);
    const doc = w.document, $ = s => doc.querySelector(s);
    const click = (el, o = {}) => { const e = new w.MouseEvent("click", Object.assign({ bubbles: true, cancelable: true }, o)); el.dispatchEvent(e); return e; };
    const ptr = (type, el, o = {}) => {
        const e = new w.MouseEvent(type, { bubbles: true, cancelable: true, clientX: o.x || 0, clientY: o.y || 0, button: o.button || 0 });
        Object.defineProperty(e, "pointerType", { value: o.type || "touch" }); Object.defineProperty(e, "isPrimary", { value: true });
        el.dispatchEvent(e); return e;
    };
    const longPress = async (el, ms = 520) => { ptr("pointerdown", el, { x: 10, y: 10 }); await wait(ms); ptr("pointerup", el, { x: 10, y: 10 }); return click(el); };
    const msg = id => $('.msg[data-id="' + id + '"]');
    const sel = () => [...doc.querySelectorAll("#roomItems .msg.sel")].map(n => +n.getAttribute("data-id"));
    const dlgBtn = label => [...doc.querySelectorAll(".sel-dialog button")].find(b => b.textContent.trim() === label);
    const dlgLabels = () => [...doc.querySelectorAll(".sel-dialog button")].map(b => b.textContent.trim());
    async function until(cond, timeout = 6000) { const end = Date.now() + timeout; while (Date.now() < end) { if (cond()) return true; await wait(40); } return false; }
    const calls = re => log.filter(l => re.test(l.url) && l.method === "POST");
    return { w, doc, $, store, log, toasts, clip, click, ptr, longPress, msg, sel, dlgBtn, dlgLabels, until, calls, ready: () => until(() => doc.querySelector('#roomItems .msg[data-id="5"]')) };
}

let n = 0;
async function t(name, fn) { try { await fn(); n++; } catch (e) { e.message = "[" + name + "] " + e.message; throw e; } }

(async () => {
    /* ---------- 1. gestures ---------- */
    let c = boot(); assert.ok(await c.ready(), "messages rendered");
    await t("normal tap does not select anything and opens no menu", async () => {
        c.click(c.msg(2));
        assert.deepStrictEqual(c.sel(), []); assert.ok(c.$("#selBar").hidden);
        assert.ok(!c.$(".msg-menu"));
    });
    await t("a short touch (released before the delay) is a tap, not a selection", async () => {
        c.ptr("pointerdown", c.msg(2)); await wait(150); c.ptr("pointerup", c.msg(2)); c.click(c.msg(2));
        assert.deepStrictEqual(c.sel(), []);
    });
    await t("scrolling (finger moves more than the threshold) never selects", async () => {
        c.ptr("pointerdown", c.msg(2), { x: 10, y: 10 }); await wait(100);
        c.ptr("pointermove", c.msg(2), { x: 10, y: 60 }); await wait(500);
        c.ptr("pointerup", c.msg(2), { x: 10, y: 60 });
        assert.deepStrictEqual(c.sel(), []);
        c.ptr("pointerdown", c.msg(2)); await wait(100); c.ptr("pointercancel", c.msg(2)); await wait(500);   // the browser took over for scrolling
        assert.deepStrictEqual(c.sel(), []);
    });
    await t("a tiny finger wobble is still a long press", async () => {
        c.ptr("pointerdown", c.msg(2), { x: 10, y: 10 }); c.ptr("pointermove", c.msg(2), { x: 13, y: 12 }); await wait(520);
        c.ptr("pointerup", c.msg(2)); c.click(c.msg(2));
        assert.deepStrictEqual(c.sel(), [2]);
        c.click(c.$("#selClose"));
    });
    await t("long press selects; Selected background + toolbar replace the chat header; close brings the header back", async () => {
        await c.longPress(c.msg(3));
        assert.deepStrictEqual(c.sel(), [3]);
        assert.ok(c.msg(3).closest(".msg-row").classList.contains("sel"), "whole row tinted");
        assert.ok(!c.$("#selBar").hidden && c.$("#selCount").textContent === "1");
        assert.ok(c.$("#chatRoom").classList.contains("selecting"), "CSS hides the normal header while selecting");
        click_ok(c.$("#selClose"));
        assert.ok(c.$("#selBar").hidden && !c.$("#chatRoom").classList.contains("selecting"));
        assert.deepStrictEqual(c.sel(), []);
    });
    function click_ok(el) { el.dispatchEvent(new c.w.MouseEvent("click", { bubbles: true })); }
    await t("the click that follows a long press is swallowed (a link in the message does not open)", async () => {
        const a = c.$('.msg[data-id="1"] a');
        assert.ok(a && a.href.startsWith("https://example.com/page"), "link rendered");
        const e = await c.longPress(a);
        assert.ok(e.defaultPrevented, "link click prevented right after the long press");
        assert.deepStrictEqual(c.sel(), [1]);
        c.click(c.$("#selClose"));
    });
    await t("links keep working with a normal tap, and reply quotes still jump", async () => {
        const e = c.click(c.$('.msg[data-id="1"] a'));
        assert.ok(!e.defaultPrevented, "normal link click untouched"); assert.deepStrictEqual(c.sel(), []);
        c.click(c.$('.msg[data-id="4"] .quote'));
        assert.ok(c.msg(2).scrolled, "tapping a quote still scrolls to the quoted message"); assert.deepStrictEqual(c.sel(), []);
    });
    await t("desktop: right click selects (browser menu blocked), mouse left click alone does not; Ctrl+click also starts selecting", async () => {
        c.ptr("pointerdown", c.msg(2), { type: "mouse" }); await wait(520); c.ptr("pointerup", c.msg(2), { type: "mouse" });
        assert.deepStrictEqual(c.sel(), [], "mouse press-and-hold does not select");
        const ev = new c.w.MouseEvent("contextmenu", { bubbles: true, cancelable: true, button: 2 });
        c.msg(2).dispatchEvent(ev);
        assert.ok(ev.defaultPrevented, "browser context menu prevented");
        assert.deepStrictEqual(c.sel(), [2]);
        c.click(c.msg(2));      // swallowed (comes with the right click) -> still selected
        c.click(c.$("#selClose"));
        c.click(c.msg(3), { ctrlKey: true });
        assert.deepStrictEqual(c.sel(), [3]);
        c.click(c.$("#selClose"));
    });
    await t("dragging an image / selecting text during selection is blocked", async () => {
        await c.longPress(c.msg(2));
        const ss = new c.w.Event("selectstart", { bubbles: true, cancelable: true }); c.msg(2).dispatchEvent(ss);
        assert.ok(ss.defaultPrevented);
        const ds = new c.w.Event("dragstart", { bubbles: true, cancelable: true }); c.msg(2).dispatchEvent(ds);
        assert.ok(ds.defaultPrevented);
        c.click(c.$("#selClose"));
    });

    /* ---------- 2. multi select + toolbar rules ---------- */
    await t("multi select: order and count are kept, tap toggles, last deselect closes the toolbar", async () => {
        await c.longPress(c.msg(3)); c.click(c.msg(5)); c.click(c.msg(2));
        assert.deepStrictEqual(c.sel().sort(), [2, 3, 5]);
        assert.strictEqual(c.$("#selCount").textContent, "3");
        c.click(c.msg(5)); assert.strictEqual(c.$("#selCount").textContent, "2");
        c.click(c.msg(3)); c.click(c.msg(2));
        assert.ok(c.$("#selBar").hidden, "toolbar closes when nothing is selected");
    });
    await t("Reply: enabled for exactly one message, disabled for several", async () => {
        await c.longPress(c.msg(4));
        assert.ok(!c.$("#selReply").disabled);
        c.click(c.msg(5)); assert.ok(c.$("#selReply").disabled);
        c.click(c.msg(5));
        c.click(c.$("#selReply"));
        assert.ok(c.$("#selBar").hidden);
        assert.ok(c.$("#barText").textContent.includes("four"), "composer replies to the selected message");
        c.click(c.$("#barCancel"));
    });
    await t("Edit: only one own text message; disabled for someone else's or several", async () => {
        await c.longPress(c.msg(4)); assert.ok(c.$("#selEdit").disabled);
        c.click(c.$("#selClose"));
        await c.longPress(c.msg(5)); assert.ok(!c.$("#selEdit").disabled);
        c.click(c.msg(3)); assert.ok(c.$("#selEdit").disabled, "two own messages -> disabled");
        c.click(c.msg(3)); c.click(c.$("#selEdit"));
        assert.strictEqual(c.$("#roomText").value, "five"); assert.strictEqual(c.$("#barTitle").textContent, "Editing message");
        assert.ok(c.$("#selBar").hidden);
        c.click(c.$("#barCancel"));
    });
    await t("three-dot menu has Copy only (no Forward); single and multiple copy", async () => {
        await c.longPress(c.msg(2));
        c.click(c.$("#selMore")); assert.ok(!c.$("#selMenu").hidden);
        assert.deepStrictEqual([...c.doc.querySelectorAll("#selMenu button")].map(b => b.textContent.trim()), ["Copy"]);
        c.click(c.$("#selCopy"));
        assert.ok(await c.until(() => c.clip.text === "two"), "single message copies its text");
        assert.ok(c.$("#selBar").hidden);
        await c.longPress(c.msg(5)); c.click(c.msg(3));
        c.click(c.$("#selMore")); c.click(c.$("#selCopy"));
        assert.ok(await c.until(() => /three/.test(c.clip.text || "")));
        assert.ok(/^\[[0-9:]+\] You: three\n\[[0-9:]+\] You: five$/.test(c.clip.text), "chronological, with sender: " + JSON.stringify(c.clip.text));
    });
    await t("Escape closes the menu first, then the selection", async () => {
        await c.longPress(c.msg(2)); c.click(c.$("#selMore"));
        c.doc.dispatchEvent(new c.w.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
        assert.ok(c.$("#selMenu").hidden && !c.$("#selBar").hidden);
        c.doc.dispatchEvent(new c.w.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
        assert.ok(c.$("#selBar").hidden);
    });

    /* ---------- 3. polling / re-render keeps the selection ---------- */
    await t("selection survives polling, new messages, edits by the other side and full re-renders", async () => {
        await c.longPress(c.msg(2)); c.click(c.msg(4));
        c.store.incoming.push({ id: 6, mine: false, kind: "text", body: "new one", deleted: false, edited: false, reply: null, attachment: null, status: "delivered", created_at: "2026-01-01T10:06:30Z" });
        c.store.updates.push({ id: 4, mine: false, kind: "text", body: "four (edited)", deleted: false, edited: true, reply: null, attachment: null, status: "delivered", created_at: "2026-01-01T10:04:00Z" });
        assert.ok(await c.until(() => c.msg(6) && /edited/.test(c.msg(4).textContent)), "poll applied");
        assert.deepStrictEqual(c.sel().sort(), [2, 4], "still selected after the list was rebuilt");
        assert.strictEqual(c.$("#selCount").textContent, "2");
        assert.ok(c.msg(2).closest(".msg-row").classList.contains("sel"));
        c.click(c.$("#selClose"));
    });
    await t("a selected message hidden from another device drops out; an emptied selection closes", async () => {
        await c.longPress(c.msg(3)); c.click(c.msg(2));
        c.store.updates.push({ id: 3, hidden: true });
        assert.ok(await c.until(() => !c.msg(3)));
        assert.deepStrictEqual(c.sel(), [2]); assert.strictEqual(c.$("#selCount").textContent, "1");
        c.store.updates.push({ id: 2, hidden: true });
        assert.ok(await c.until(() => !c.msg(2)));
        assert.ok(c.$("#selBar").hidden);
    });
    await t("a message deleted for everyone by the sender stays selected but Reply/Edit switch off", async () => {
        await c.longPress(c.msg(4));
        c.store.updates.push({ id: 4, mine: false, kind: "text", body: "", deleted: true, edited: false, reply: null, attachment: null, status: "delivered", created_at: "2026-01-01T10:04:00Z" });
        assert.ok(await c.until(() => /was deleted/.test(c.msg(4).textContent)));
        assert.deepStrictEqual(c.sel(), [4]); assert.ok(c.$("#selReply").disabled);
        c.click(c.$("#selClose"));
    });

    /* ---------- 4. delete: confirmation, for me / for everyone, bulk ---------- */
    c = boot(); await c.ready();
    await t("Delete for everyone is never offered when any selected message is someone else's", async () => {
        await c.longPress(c.msg(2)); c.click(c.msg(1)); c.click(c.$("#selDelete"));
        assert.deepStrictEqual(c.dlgLabels(), ["Delete for me", "Cancel"]);
        c.click(c.dlgBtn("Cancel"));
        assert.ok(!c.$(".sel-dialog") && c.calls(/hide|delete/).length === 0, "cancel sends nothing");
        assert.deepStrictEqual(c.sel().sort(), [1, 2], "selection kept after Cancel");
        c.click(c.$("#selClose"));
    });
    await t("bulk Delete for me: one /hide per message, bubbles vanish, selection clears, list refreshed", async () => {
        await c.longPress(c.msg(1)); c.click(c.msg(4)); c.click(c.msg(2));
        c.click(c.$("#selDelete"));
        assert.ok(c.doc.querySelector(".sel-dialog h3").textContent.includes("3 messages"));
        c.click(c.dlgBtn("Delete for me"));
        assert.ok(await c.until(() => !c.msg(1) && !c.msg(4) && !c.msg(2)));
        const hid = c.calls(/\/hide$/).map(l => l.url.match(/messages\/(\d+)\//)[1]);
        assert.deepStrictEqual(hid.sort(), ["1", "2", "4"]);
        assert.ok(c.$("#selBar").hidden && c.sel().length === 0);
        assert.ok(c.msg(3) && c.msg(5), "other messages untouched");
    });
    await t("bulk Delete for everyone (own messages) calls /delete and shows 'This message was deleted'", async () => {
        await c.longPress(c.msg(3)); c.click(c.msg(5)); c.click(c.$("#selDelete"));
        assert.deepStrictEqual(c.dlgLabels(), ["Delete for everyone", "Delete for me", "Cancel"]);
        c.click(c.dlgBtn("Delete for everyone"));
        assert.ok(await c.until(() => /was deleted/.test(c.msg(3).textContent) && /was deleted/.test(c.msg(5).textContent)));
        assert.deepStrictEqual(c.calls(/\/delete$/).map(l => l.url.match(/messages\/(\d+)\//)[1]).sort(), ["3", "5"]);
        assert.ok(c.$("#selBar").hidden);
    });
    c = boot(); await c.ready();
    await t("partial failure: the failed message stays selected and an error is shown", async () => {
        c.store.fail[3] = true;
        await c.longPress(c.msg(2)); c.click(c.msg(3)); c.click(c.$("#selDelete"));
        c.click(c.dlgBtn("Delete for me"));
        assert.ok(await c.until(() => !c.msg(2)));
        await wait(100);
        assert.ok(c.msg(3), "failed one is still there");
        assert.deepStrictEqual(c.sel(), [3]);
        assert.ok(c.toasts.some(x => /error:/.test(x)), "user is told");
        c.click(c.$("#selClose"));
    });

    /* ---------- 5. pending / failed messages ---------- */
    await t("a failed (no server id) message cannot be selected; its retry button still works", async () => {
        c.store.failSend = true;
        const ta = c.$("#roomText"); ta.value = "will fail"; ta.dispatchEvent(new c.w.Event("input"));
        c.$("#roomForm").dispatchEvent(new c.w.Event("submit", { cancelable: true, bubbles: true }));
        assert.ok(await c.until(() => c.$(".msg.failed .retry"), 12000), "message shows as failed");
        const failed = c.$(".msg.failed");
        await c.longPress(failed);
        assert.deepStrictEqual(c.sel(), []); assert.ok(c.$("#selBar").hidden, "no toolbar for a message without a server id");
        const before = c.log.length;
        c.store.failSend = false;
        c.click(c.$(".msg.failed .retry"));
        assert.ok(await c.until(() => !c.$(".msg.failed")), "retry still works");
        assert.ok(c.log.length > before);
    });

    /* ---------- 6. leaving the chat / read-only ---------- */
    await t("going back to the chat list clears the selection and the toolbar", async () => {
        await c.longPress(c.msg(5)); assert.ok(!c.$("#selBar").hidden);
        c.click(c.$("#roomBack"));
        assert.ok(c.$("#selBar").hidden && !c.$("#chatRoom").classList.contains("selecting"));
    });
    await t("read-only mode (teacher viewing as student): nothing can be selected", async () => {
        const r = boot({ readonly: true }); await r.ready();
        await r.longPress(r.msg(2));
        const ev = new r.w.MouseEvent("contextmenu", { bubbles: true, cancelable: true }); r.msg(2).dispatchEvent(ev);
        r.click(r.msg(3), { ctrlKey: true });
        assert.deepStrictEqual(r.sel(), []); assert.ok(r.$("#selBar").hidden);
    });

    console.log("CHAT SELECT OK " + n);
    process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
