// DOM test of the equation editor using jsdom (skipped by the Python runner when jsdom is not installed).
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");
const root = path.join(__dirname, "..", "..", "static", "js");

function boot() {
    const dom = new JSDOM('<!doctype html><body><textarea id="t" maxlength="2000"></textarea></body>', { runScripts: "outside-only", pretendToBeVisual: true });
    const w = dom.window;
    // fake KaTeX: renders the TeX as text; throws a ParseError for "BAD"
    w.katex = { render(tex, node) {
        if (tex.includes("BAD")) { const e = new Error("KaTeX parse error: Undefined control sequence: \\BAD"); e.name = "ParseError"; throw e; }
        node.textContent = "[" + tex + "]";
    } };
    w.eval(fs.readFileSync(path.join(root, "mathlib.js"), "utf8"));
    w.eval(fs.readFileSync(path.join(root, "mathpad.js"), "utf8"));
    return w;
}
const tick = (w, ms = 250) => new Promise(r => w.setTimeout(r, ms));
let n = 0;
async function t(name, fn) { await fn(); n++; }

(async () => {
    await t("insert a new equation at the caret", async () => {
        const w = boot(), box = w.document.getElementById("t");
        box.value = "Solve  now"; box.setSelectionRange(6, 6);
        w.AMCMath.openFor(box);
        const field = w.document.querySelector(".amc-mp-tex");
        assert.ok(w.document.querySelector('[role="dialog"]'));
        field.value = "x^2-5x+6=0"; field.dispatchEvent(new w.Event("input"));
        await tick(w);
        assert.strictEqual(w.document.querySelector(".amc-mp-preview").textContent, "[x^2-5x+6=0]");
        w.document.querySelector(".amc-mp-primary").click();
        assert.strictEqual(box.value, "Solve $x^2-5x+6=0$ now");
        assert.strictEqual(w.document.querySelector(".amc-mp"), null);          // closed
    });
    await t("symbol buttons and the fraction builder write LaTeX", async () => {
        const w = boot(), box = w.document.getElementById("t");
        w.AMCMath.openFor(box);
        const field = w.document.querySelector(".amc-mp-tex");
        const tabs = w.document.querySelectorAll(".amc-mp-tab");
        const sym = w.document.querySelector('.amc-mp-sym[title="Square root"]');
        sym.click();
        assert.strictEqual(field.value, "\\sqrt{}");
        field.value = ""; 
        [...tabs].find(b => b.textContent === "Fraction").click();
        const ins = w.document.querySelectorAll(".amc-mp-build input");
        ins[0].value = "a+1"; ins[1].value = "b";
        w.document.querySelector(".amc-mp-build .amc-mp-primary").click();
        assert.strictEqual(field.value, "\\frac{a+1}{b}");
    });
    await t("matrix builder", async () => {
        const w = boot(), box = w.document.getElementById("t");
        w.AMCMath.openFor(box);
        [...w.document.querySelectorAll(".amc-mp-tab")].find(b => b.textContent === "Matrix builder").click();
        const cells = w.document.querySelectorAll(".amc-mp-grid input");
        assert.strictEqual(cells.length, 4);
        ["1", "2", "3", "4"].forEach((v, i) => cells[i].value = v);
        w.document.querySelector(".amc-mp-build .amc-mp-primary").click();
        assert.strictEqual(w.document.querySelector(".amc-mp-tex").value, "\\begin{pmatrix} 1 & 2 \\\\ 3 & 4 \\end{pmatrix}");
    });
    await t("editing an existing equation replaces only that equation", async () => {
        const w = boot(), box = w.document.getElementById("t");
        box.value = "A $x+1$ and $$y$$ end"; box.setSelectionRange(5, 5);
        w.AMCMath.openFor(box);
        const field = w.document.querySelector(".amc-mp-tex");
        assert.strictEqual(field.value, "x+1");
        assert.strictEqual(w.document.querySelector(".amc-mp-primary").textContent, "Update");
        field.value = "x+2"; field.dispatchEvent(new w.Event("input")); await tick(w);
        w.document.querySelector(".amc-mp-primary").click();
        assert.strictEqual(box.value, "A $x+2$ and $$y$$ end");
    });
    await t("display style wraps with $$", async () => {
        const w = boot(), box = w.document.getElementById("t");
        w.AMCMath.openFor(box);
        const field = w.document.querySelector(".amc-mp-tex");
        field.value = "\\int_0^1 x\\,dx"; field.dispatchEvent(new w.Event("input"));
        const cb = w.document.querySelector(".amc-mp-disp input"); cb.checked = true; cb.dispatchEvent(new w.Event("change"));
        await tick(w);
        w.document.querySelector(".amc-mp-primary").click();
        assert.strictEqual(box.value, "$$\\int_0^1 x\\,dx$$");
    });
    await t("invalid equations cannot be inserted", async () => {
        const w = boot(), box = w.document.getElementById("t");
        w.AMCMath.openFor(box);
        const field = w.document.querySelector(".amc-mp-tex"), ok = w.document.querySelector(".amc-mp-primary");
        field.value = "\\frac{1}{2"; field.dispatchEvent(new w.Event("input")); await tick(w);
        assert.ok(ok.disabled); ok.click(); assert.strictEqual(box.value, "");
        field.value = "\\BAD x"; field.dispatchEvent(new w.Event("input")); await tick(w);
        assert.ok(ok.disabled);
        assert.ok(w.document.querySelector(".amc-mp-err").textContent.includes("Undefined control sequence"));
    });
    await t("keyboard: Alt+M opens, Ctrl+Enter inserts, Escape closes, Alt+Arrow switches tabs", async () => {
        const w = boot(), box = w.document.getElementById("t");
        w.AMCMath.attach(box);
        box.dispatchEvent(new w.KeyboardEvent("keydown", { key: "m", altKey: true, bubbles: true }));
        assert.ok(w.document.querySelector(".amc-mp"));
        const first = w.document.querySelector(".amc-mp-tab.on").textContent;
        w.document.dispatchEvent(new w.KeyboardEvent("keydown", { key: "ArrowRight", altKey: true, bubbles: true }));
        assert.notStrictEqual(w.document.querySelector(".amc-mp-tab.on").textContent, first);
        const field = w.document.querySelector(".amc-mp-tex");
        field.value = "\\pi r^2"; field.dispatchEvent(new w.Event("input")); await tick(w);
        w.document.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Enter", ctrlKey: true, bubbles: true }));
        assert.strictEqual(box.value, "$\\pi r^2$");
        box.dispatchEvent(new w.KeyboardEvent("keydown", { key: "m", altKey: true, bubbles: true }));
        assert.strictEqual(w.document.querySelector(".amc-mp-tex").value, "\\pi r^2");   // reopened on the same equation
        w.document.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
        assert.strictEqual(w.document.querySelector(".amc-mp"), null);
    });
    await t("selected text is wrapped by a template", async () => {
        const w = boot(), box = w.document.getElementById("t");
        w.AMCMath.openFor(box);
        const field = w.document.querySelector(".amc-mp-tex");
        field.value = "x+1"; field.setSelectionRange(0, 3);
        w.document.querySelector('.amc-mp-sym[title="Square root"]').click();
        assert.strictEqual(field.value, "\\sqrt{x+1}");
    });
    await t("equation text is never injected as HTML", async () => {
        const w = boot(), box = w.document.getElementById("t");
        w.AMCMath.openFor(box);
        const field = w.document.querySelector(".amc-mp-tex");
        field.value = "<img src=x onerror=alert(1)>"; field.dispatchEvent(new w.Event("input")); await tick(w);
        assert.strictEqual(w.document.querySelectorAll(".amc-mp img").length, 0);
    });
    console.log("DOM OK " + n);
    process.exit(0);
})().catch(e => { console.error(e); process.exit(1); });
