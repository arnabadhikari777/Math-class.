// The STUDENT widget shows maths, lists and graphs through the shared renderer, including with the typewriter effect.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");
const katex = require("katex");
const ROOT = path.join(__dirname, "..", "..");

const dom = new JSDOM('<!doctype html><html><head><meta name="csrf-token" content="tok"></head><body></body></html>',
    { runScripts: "outside-only", pretendToBeVisual: true, url: "http://localhost/dashboard" });
const w = dom.window;
global.document = w.document;
const head = w.document.head, orig = head.appendChild.bind(head);
head.appendChild = (n) => {
    const src = n.src || n.href || "";
    if (n.tagName === "LINK") { setTimeout(() => n.onload && n.onload(), 0); return n; }
    if (src.endsWith("katex.min.js")) { w.katex = katex; setTimeout(() => n.onload && n.onload(), 0); return n; }
    return orig(n);
};
const ANSWER = "Arnab, এবার আমরা Quadratic Equation-টি solve করব।\n\n1. Discriminant: $D=b^2-4ac$\n2. তাহলে\n$$x=\\frac{5\\pm 1}{2}$$\n\n```graph\n" +
    JSON.stringify({ title: "y = x^2-5x+6", x: [0, 5], functions: [{ expr: "x^2-5x+6" }], points: [{ x: 2, y: 0, label: "(2, 0)" }] }) + "\n```\n**Answer:** $x=2,3$";
const ok = (data, meta) => Promise.resolve({ status: 200, json: () => Promise.resolve({ ok: true, data, meta }) });
w.fetch = (url, init = {}) => {
    if (url.endsWith("/status")) return ok({ enabled: true, test_mode: false, default_choice: "a", choices: [{ id: "a", label: "Hello AI" }] });
    if (url.startsWith("/api/v1/ai/conversations?")) return ok([], { page: 1, pages: 1 });
    if (url.endsWith("/chat")) return ok({ conversation_id: 5, message: { content: ANSWER, answered_by: { label: "Hello AI" } }, test_mode: false });
    return Promise.resolve({ status: 404, json: () => Promise.resolve({ ok: false }) });
};
let reduced = false;
w.matchMedia = (q) => ({ matches: reduced && /reduced-motion/.test(q), addEventListener() {}, addListener() {} });
Object.defineProperty(w, "innerHeight", { value: 800, configurable: true });
w.visualViewport = { height: 800, offsetTop: 0, addEventListener() {} };
w.AMC = { toast() {}, confirm: () => Promise.resolve(true) };
w.eval(fs.readFileSync(path.join(ROOT, "static", "js", "ai-render.js"), "utf8"));
w.eval(fs.readFileSync(path.join(ROOT, "static", "js", "ai-widget.js"), "utf8"));

const $ = (s) => w.document.querySelector(s), $$ = (s) => [...w.document.querySelectorAll(s)];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(c, ms = 8000) { const e = Date.now() + ms; while (Date.now() < e) { if (c()) return true; await wait(40); } return false; }
async function send(text) {
    const ta = $(".aiw-form textarea");
    ta.value = text; ta.dispatchEvent(new w.Event("input", { bubbles: true }));
    $(".aiw-form").dispatchEvent(new w.Event("submit", { cancelable: true, bubbles: true }));
}
(async () => {
    $(".aiw-fab").dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
    await wait(50);
    for (const typed of [true, false]) {
        reduced = !typed;                                   // reduced-motion = no typewriter
        const before = $$(".aiw-bot").length;
        await send("solve it");
        await until(() => $$(".aiw-bot").length > before);
        const bot = $$(".aiw-bot").pop();
        if (typed) await until(() => !bot.classList.contains("aiw-streaming"), 15000);
        await until(() => bot.querySelectorAll(".aiw-math[data-r]").length === 3);
        const label = typed ? "typewriter on: " : "typewriter off: ";
        assert.strictEqual(bot.querySelectorAll(".aiw-math[data-r] .katex").length, 3, label + "3 equations rendered");
        assert.strictEqual(bot.querySelectorAll("ol li").length >= 1, true, label + "numbered list");
        const svg = bot.querySelector("figure.aiw-fig-graph svg");
        assert.ok(svg && svg.querySelector("path"), label + "graph drawn");
        assert.ok(bot.textContent.includes("Arnab, এবার আমরা Quadratic Equation-টি solve করব।"), label + "Bengali + English text intact");
        assert.ok(bot.textContent.includes("(2, 0)"), label + "figure labels complete (not typed letter by letter, not lost)");
        assert.strictEqual(bot.querySelector("figure").style.display, "", label + "figure visible at the end");
        console.log("ok   " + label + "maths, list and graph");
    }
    console.log("WIDGET MATH OK");
    process.exit(0);
})().catch((e) => { console.error(e); process.exit(1); });
