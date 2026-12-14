// DOM test of the chat screen (static/js/chat.js) against the real rendered chat.html, with a fake in-memory API.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");

const html = fs.readFileSync(process.argv[2], "utf8");
const dom = new JSDOM(html, { runScripts: "outside-only", pretendToBeVisual: true, url: "http://localhost/chat/1" });
const w = dom.window;
const log = [];                                    // every API call: {url, method, body}
let nextId = 100;
const store = {
    messages: [
        { id: 1, mine: false, kind: "text", body: "What is 2+2?", deleted: false, edited: false, reply: null, attachment: null, status: "delivered", created_at: "2026-01-01T10:00:00Z" },
        { id: 2, mine: true, kind: "text", body: "four", deleted: false, edited: false, reply: null, attachment: null, status: "seen", created_at: "2026-01-01T10:01:00Z" },
    ],
};
function reply(data, status = 200) { return Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(data) }); }
w.fetch = (url, init = {}) => {
    const body = init.body && typeof init.body === "string" ? JSON.parse(init.body) : init.body;
    log.push({ url, method: init.method || "GET", body });
    if (url.startsWith("/api/chat/summary")) return reply({ ok: true, data: { messages: 0, requests: 0 } });
    if (url.startsWith("/api/chat/chats")) return reply({ ok: true, data: { chats: [{ id: 1, peer: { id: 9, name: "Noah", avatar: "https://res.cloudinary.com/demo/a.png" }, unread: 0, last_at: "2026-01-01T10:01:00Z", last_text: "four", last_mine: true, last_status: "seen", online: true }], privacy_public: true, requests: [] } });
    if (/\/api\/chat\/c\/1\/messages\?|\/api\/chat\/c\/1\/messages$/.test(url) && !init.method)
        return reply({ ok: true, data: { messages: store.messages.slice(), has_more: false, server_time: "2026-01-01T10:05:00Z", peer: { id: 9, name: "Noah", avatar: "https://res.cloudinary.com/demo/a.png", online: true, last_seen: null, typing: false } } });
    if (url.startsWith("/api/chat/c/1/poll")) return reply({ ok: true, data: { messages: [], updates: store.updates || [], server_time: "2026-01-01T10:06:00Z", peer: { online: true, last_seen: null, typing: false } } });
    if (url.endsWith("/seen") || url.endsWith("/typing")) return reply({ ok: true, data: {} });
    if (url === "/api/chat/c/1/messages" && init.method === "POST") {
        const m = { id: ++nextId, mine: true, kind: "text", body: body.body, deleted: false, edited: false, reply: body.reply_to ? { id: body.reply_to, mine: false, text: "What is 2+2?", deleted: false } : null, attachment: null, status: "sent", created_at: new Date().toISOString() };
        return reply({ ok: true, data: { message: m, created: true } }, 201);
    }
    if (url === "/api/chat/c/1/attachments") {
        const f = body.get("file");
        const m = { id: ++nextId, mine: true, kind: /image/.test(f.type) ? "image" : "file", body: body.get("body") || "", deleted: false, edited: false, reply: null,
            attachment: /image/.test(f.type) ? { kind: "image", url: "https://res.cloudinary.com/demo/x.png", full: "https://res.cloudinary.com/demo/x.png", name: f.name } : { kind: "file", url: "/api/chat/messages/" + nextId + "/file", name: f.name, size: f.size },
            status: "sent", created_at: new Date().toISOString() };
        return reply({ ok: true, data: { message: m, created: true } }, 201);
    }
    let mm;
    if ((mm = /\/api\/chat\/messages\/(\d+)\/edit/.exec(url))) {
        const m = Object.assign({}, store.messages.find(x => x.id == mm[1]), { body: body.body, edited: true });
        return reply({ ok: true, data: { message: m } });
    }
    if (/\/hide$/.test(url) || /\/delete$/.test(url)) return reply({ ok: true, data: {} });
    return reply({ ok: false, error: { message: "unexpected " + url } }, 404);
};
w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} });
w.URL.createObjectURL = () => "blob:fake"; w.URL.revokeObjectURL = () => {};
w.HTMLElement.prototype.scrollIntoView = function () { this.scrolled = true; };
w.AMC = { toast() {}, confirm: () => Promise.resolve(true) };
w.eval(fs.readFileSync(path.join(__dirname, "..", "..", "static", "js", "chat.js"), "utf8"));

const doc = w.document;
const wait = (ms = 60) => new Promise(r => setTimeout(r, ms));
async function until(cond, timeout = 8000) {          // poll instead of guessing a delay: robust on a slow / busy machine
    const end = Date.now() + timeout;
    while (Date.now() < end) { if (cond()) return true; await wait(50); }
    return false;
}
const $ = s => doc.querySelector(s);
const click = el => el.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
const menuBtn = label => [...doc.querySelectorAll(".msg-menu button")].find(b => b.textContent.trim() === label);
let n = 0;
async function t(name, fn) { await fn(); n++; }

(async () => {
    await wait(200);
    await t("room opens, messages and the peer picture render", async () => {
        assert.strictEqual(doc.querySelectorAll("#roomItems .msg").length, 2);
        assert.ok($("#roomAvatar img"), "peer picture shown");
        assert.ok($(".msg.mine .tick.seen"), "blue double tick comes from status 'seen'");
        assert.ok($(".msg.theirs .meta .tick") === null);
    });
    await t("tapping a message shows Reply / Copy / Edit(own) / Delete for me / Delete for everyone(own)", async () => {
        click($('.msg[data-id="2"]'));
        const labels = [...doc.querySelectorAll(".msg-menu button")].map(b => b.textContent.trim());
        assert.deepStrictEqual(labels, ["Reply", "Copy", "Edit", "Delete for me", "Delete for everyone"]);
        click($('.msg[data-id="1"]'));
        assert.deepStrictEqual([...doc.querySelectorAll(".msg-menu button")].map(b => b.textContent.trim()), ["Reply", "Copy", "Delete for me"]);
    });
    await t("reply: bar appears, the sent message carries reply_to and shows the quote", async () => {
        click(menuBtn("Reply"));
        assert.ok(!$("#roomBar").hidden);
        assert.ok($("#barTitle").textContent.includes("Replying to Noah"));
        const ta = $("#roomText"); ta.value = "It is 4"; ta.dispatchEvent(new w.Event("input"));
        $("#roomForm").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true }));
        await until(() => log.some(l => l.url === "/api/chat/c/1/messages" && l.method === "POST") && $(".msg.mine .quote"));
        const post = log.filter(l => l.url === "/api/chat/c/1/messages" && l.method === "POST").pop();
        assert.strictEqual(post.body.reply_to, 1);
        assert.ok($("#roomBar").hidden);
        assert.ok($(".msg.mine .quote span").textContent.includes("What is 2+2?"));
    });
    await t("edit: text goes back into the box, saving calls the edit endpoint and shows 'edited'", async () => {
        click($('.msg[data-id="2"]'));
        click(menuBtn("Edit"));
        assert.strictEqual($("#roomText").value, "four");
        assert.ok($("#barTitle").textContent === "Editing message");
        assert.ok($("#roomAttachBtn").disabled);
        $("#roomText").value = "FOUR"; $("#roomText").dispatchEvent(new w.Event("input"));
        $("#roomForm").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true }));
        await until(() => $('.msg[data-id="2"] .edited'));
        const e = log.filter(l => /\/messages\/2\/edit/.test(l.url)).pop();
        assert.strictEqual(e.body.body, "FOUR");
        assert.ok($('.msg[data-id="2"] .edited'));
        assert.strictEqual($("#roomText").value, "");
        assert.ok($("#roomBar").hidden);
    });
    await t("cancelling an edit restores an empty composer", async () => {
        click($('.msg[data-id="2"]')); click(menuBtn("Edit"));
        click($("#barCancel"));
        assert.strictEqual($("#roomText").value, "");
        assert.ok($("#roomBar").hidden);
    });
    await t("attach a picture: preview chip, upload as multipart, image bubble appears", async () => {
        const f = new w.File([new Uint8Array(10)], "photo.png", { type: "image/png" });
        const input = $("#roomFile");
        Object.defineProperty(input, "files", { value: [f], configurable: true });
        input.dispatchEvent(new w.Event("change"));
        assert.ok(!$("#roomAttach").hidden);
        assert.strictEqual($("#attachName").textContent, "photo.png");
        assert.ok(!$("#roomSend").disabled, "send enabled with only a file");
        $("#roomForm").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true }));
        await until(() => $(".msg .att-img img") && !$(".msg.pending"));
        const up = log.filter(l => l.url === "/api/chat/c/1/attachments").pop();
        assert.ok(up.body instanceof w.FormData);
        assert.strictEqual(up.body.get("file").name, "photo.png");
        assert.ok($(".msg .att-img img"));
        assert.ok($("#roomAttach").hidden);
    });
    await t("attach a document: file card; files over 10 MB are refused before upload", async () => {
        const f = new w.File([new Uint8Array(10)], "notes.pdf", { type: "application/pdf" });
        const input = $("#roomFile");
        Object.defineProperty(input, "files", { value: [f], configurable: true });
        input.dispatchEvent(new w.Event("change"));
        $("#roomForm").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true }));
        await until(() => $(".msg .att-file strong"));
        assert.ok($(".msg .att-file strong").textContent === "notes.pdf");
        const before = log.length;
        const big = { name: "big.pdf", type: "application/pdf", size: 11 * 1024 * 1024 };
        Object.defineProperty(input, "files", { value: [big], configurable: true });
        input.dispatchEvent(new w.Event("change"));
        assert.ok($("#roomAttach").hidden, "not accepted");
        assert.strictEqual(log.slice(before).filter(l => /attachments/.test(l.url)).length, 0);
    });
    await t("delete for me removes the bubble; delete for everyone shows the deleted label", async () => {
        click($('.msg[data-id="1"]')); click(menuBtn("Delete for me"));
        assert.ok(await until(() => !$('.msg[data-id="1"]')));
        click($('.msg[data-id="2"]')); click(menuBtn("Delete for everyone"));
        assert.ok(await until(() => $('.msg[data-id="2"]') && $('.msg[data-id="2"]').textContent.includes("This message was deleted")));
        assert.ok(!$('.msg[data-id="2"] .msg-menu'));
    });
    await t("a hidden-update from another device removes the message", async () => {
        store.updates = [{ id: 2, hidden: true }];
        assert.ok(await until(() => !$('.msg[data-id="2"]')), "the next poll removes the hidden message");
    });
    console.log("CHAT DOM OK " + n);
    process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
