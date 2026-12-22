// Tests of the shared AI message renderer (static/js/ai-render.js) with the REAL KaTeX 0.16.9 and MathJax 3.2.2
// engines running in Node (the CDN downloads are replaced by the local copies; the loading code path is the same).
// Run:  NODE_PATH=<folder with node_modules: jsdom katex mathjax-full> node tests/js/ai-render.dom.test.js
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { JSDOM } = require("jsdom");
const katex = require("katex");

const ROOT = path.join(__dirname, "..", "..");
const dom = new JSDOM("<!doctype html><html><head></head><body></body></html>", { runScripts: "outside-only", pretendToBeVisual: true });
const w = dom.window;
global.document = w.document;      // KaTeX (running in Node here) builds its nodes with the global document
const loads = [];

// --- real engines behind the CDN urls -------------------------------------------------------------------------------
let mathjaxEngine = null;
function mathjaxFor() {
    if (mathjaxEngine) return mathjaxEngine;
    const { mathjax } = require("mathjax-full/js/mathjax.js");
    const { TeX } = require("mathjax-full/js/input/tex.js");
    const { SVG } = require("mathjax-full/js/output/svg.js");
    const { liteAdaptor } = require("mathjax-full/js/adaptors/liteAdaptor.js");
    const { RegisterHTMLHandler } = require("mathjax-full/js/handlers/html.js");
    const { AllPackages } = require("mathjax-full/js/input/tex/AllPackages.js");
    const adaptor = liteAdaptor();
    RegisterHTMLHandler(adaptor);
    // same safety settings that ai-render.js puts in window.MathJax before loading the CDN bundle
    const packages = AllPackages.filter((p) => p !== "require" && p !== "autoload");
    const cfg = w.MathJax && w.MathJax.tex ? w.MathJax.tex : {};
    const tex = new TeX({ packages, formatError: cfg.formatError });
    const doc = mathjax.document("", { InputJax: tex, OutputJax: new SVG({ fontCache: "none" }) });
    mathjaxEngine = { doc, adaptor };
    return mathjaxEngine;
}
const realAppend = w.document.head.appendChild.bind(w.document.head);
w.document.head.appendChild = function (node) {
    const src = node.src || node.href || "";
    loads.push(src);
    const done = () => node.onload && node.onload();
    if (node.tagName === "LINK") { setTimeout(done, 0); return node; }
    if (src.endsWith("katex.min.js")) { w.katex = katex; setTimeout(done, 0); return node; }
    if (src.endsWith("mhchem.min.js")) { require("katex/contrib/mhchem"); setTimeout(done, 0); return node; }
    if (src.includes("mathjax")) {
        const e = mathjaxFor();
        w.MathJax.tex2svgPromise = (texSrc, opts) => new Promise((resolve, reject) => {
            try {
                const n = e.doc.convert(texSrc, { display: !!(opts && opts.display) });
                const holder = w.document.createElement("div");
                holder.innerHTML = e.adaptor.outerHTML(n);   // test-only bridge from MathJax's lite DOM into jsdom
                resolve(holder.firstChild);
            } catch (err) { reject(err); }
        });
        setTimeout(done, 0);
        return node;
    }
    return realAppend(node);
};
w.eval(fs.readFileSync(path.join(ROOT, "static", "js", "ai-render.js"), "utf8"));
const R = w.AIRender;
const D = w.document;

function box(text) {
    const b = D.createElement("div");
    D.body.appendChild(b);
    R.fillRich(b, text);
    return b;
}
async function full(text) {
    const b = box(text);
    await R.renderMath(b);
    return b;
}
let n = 0;
async function t(name, fn) {
    try { await fn(); n++; console.log("ok   " + name); }
    catch (e) { console.log("FAIL " + name + "\n" + (e && e.stack || e)); process.exitCode = 1; }
}

(async () => {
    // ---------------------------------------------------------------- plain text & structure
    await t("plain old message still shows (paragraphs + line breaks)", () => {
        const b = box("First line\nsecond line\n\nNew paragraph");
        assert.strictEqual(b.querySelectorAll("p").length, 2);
        assert.strictEqual(b.querySelectorAll("br").length, 1);
        assert.ok(b.textContent.includes("second line"));
    });
    await t("Bengali text with English technical terms and an English student name is untouched", () => {
        const s = "Arnab, এবার আমরা Quadratic Equation-টি solve করব। Discriminant বের করি।";
        const b = box(s);
        assert.strictEqual(b.textContent, s);
    });
    await t("lists, headings, bold, code, tables", () => {
        const b = box("## Steps\n1. First\n2. Second\n- a\n- b\n\n**Answer:** `x=2`\n\n| a | b |\n|---|---|\n| 1 | 2 |");
        assert.strictEqual(b.querySelectorAll("ol li").length, 2);
        assert.strictEqual(b.querySelectorAll("ul li").length, 2);
        assert.ok(b.querySelector(".aiw-h strong"));
        assert.ok(b.querySelector("strong") && b.querySelector("code"));
        assert.strictEqual(b.querySelectorAll("table td").length, 2);
    });
    await t("a numbered list split by a display equation keeps its numbers", () => {
        const b = box("1. Write it\n$$x^2=4$$\n2. Solve");
        const ols = b.querySelectorAll("ol");
        assert.strictEqual(ols.length, 2);
        assert.strictEqual(ols[1].getAttribute("start"), "2");
    });
    await t("prices like $5 and $10 are not treated as maths", () => {
        const b = box("It costs $5 and then $10 more.");
        assert.strictEqual(b.querySelectorAll(".aiw-math").length, 0);
    });

    // ---------------------------------------------------------------- security
    await t("script / img / svg / iframe sent by the AI are shown as text, never become elements", async () => {
        const evil = '<script>window.hacked=1</script><img src=x onerror="window.hacked=2"><svg onload="window.hacked=3"></svg><iframe src="//x"></iframe>';
        const b = await full(evil + "\n\n$$\\text{<img src=x onerror=window.hacked=4>}$$\n\n```graph\n" +
            JSON.stringify({ title: "<img src=x onerror=window.hacked=5>", x: [-3, 3], functions: [{ expr: "x", label: "<script>1</script>" }] }) + "\n```");
        assert.strictEqual(b.querySelectorAll("script, img, iframe, object, embed, foreignObject, a").length, 0);
        assert.strictEqual(b.querySelectorAll("svg[onload], [onerror], [onclick]").length, 0);
        assert.ok(b.textContent.includes("<script>window.hacked=1</script>"));
        assert.strictEqual(w.hacked, undefined);
    });
    await t("dangerous LaTeX commands are refused (shown as plain text, no link created)", async () => {
        for (const bad of ["\\href{javascript:alert(1)}{x}", "\\url{http://x}", "\\includegraphics{a}", "\\newcommand{\\a}{b}", "\\require{html}", "\\unicode{x41}"]) {
            const b = await full("$" + bad + "$");
            const s = b.querySelector(".aiw-math");
            assert.ok(s.classList.contains("aiw-math-raw"), bad);
            assert.strictEqual(b.querySelectorAll("a, .katex, mjx-container").length, 0, bad);
        }
    });

    // ---------------------------------------------------------------- maths with the real KaTeX
    const cases = {
        inline: "Solve $x^2-5x+6=0$ now",
        fraction: "$$\\frac{a+b}{c-d}$$",
        exponent_subscript: "$a_n^{2}+x_{i+1}$",
        sqrt: "$\\sqrt{b^2-4ac}$ and $\\sqrt[3]{x}$",
        integral: "$$\\int_0^{\\pi} \\sin x \\, dx = 2$$",
        sum: "$$\\sum_{k=1}^{n} k = \\frac{n(n+1)}{2}$$",
        limit: "$$\\lim_{x \\to 0} \\frac{\\sin x}{x} = 1$$",
        matrix: "$$\\begin{pmatrix} 1 & 2 \\\\ 3 & 4 \\end{pmatrix}$$",
        determinant: "$$\\begin{vmatrix} a & b \\\\ c & d \\end{vmatrix} = ad-bc$$",
        greek: "$\\alpha+\\beta=\\gamma, \\theta=\\pi/2, \\Delta, \\Omega, \\mu, \\sigma$",
        operators: "$a\\pm b, a\\times b, a\\div b, a\\leq b, a\\neq b, a\\approx b, \\therefore, \\infty, \\nabla$",
        piecewise: "$$f(x)=\\begin{cases} x^2 & x\\ge 0 \\\\ -x & x<0 \\end{cases}$$",
        aligned: "$$\\begin{aligned} 2x+3 &= 11 \\\\ 2x &= 8 \\\\ x &= 4 \\end{aligned}$$",
        bare_align: "\\begin{align}\n a &= b+c \\\\\n  &= d\n\\end{align}",
        multiline_block: "$$\nx^2 + 5x + 6 = 0 \\\\\n(x+2)(x+3) = 0\n$$",
        paren_delims: "\\(\\frac12\\) and \\[x^2\\]",
        complex: "$$x=\\frac{-b\\pm\\sqrt{b^{2}-4ac}}{2a}, \\quad \\int_{-\\infty}^{\\infty} e^{-x^2}\\,dx=\\sqrt{\\pi}$$"
    };
    for (const [name, src] of Object.entries(cases)) {
        await t("KaTeX renders: " + name, async () => {
            const b = await full(src);
            const spans = b.querySelectorAll(".aiw-math");
            assert.ok(spans.length >= 1, "no math found");
            spans.forEach((s) => {
                assert.ok(s.querySelector(".katex"), "not rendered: " + s.getAttribute("data-tex"));
                assert.strictEqual(s.getAttribute("data-engine"), "katex");
                assert.ok(!s.classList.contains("aiw-math-raw"));
            });
        });
    }
    await t("display equations are display-mode, inline equations are not", async () => {
        const b = await full("A $x$ and\n\n$$y$$");
        const [a, c] = b.querySelectorAll(".aiw-math");
        assert.ok(!a.querySelector(".katex-display"));
        assert.ok(c.querySelector(".katex-display"));
    });
    await t("chemistry \\ce{} loads mhchem only when needed", async () => {
        loads.length = 0;
        await full("$x$");
        assert.ok(!loads.some((l) => l.includes("mhchem")));
        const b = await full("$\\ce{2H2 + O2 -> 2H2O}$");
        assert.ok(loads.some((l) => l.includes("mhchem")));
        assert.ok(b.querySelector(".katex"));
    });

    // ---------------------------------------------------------------- invalid LaTeX is contained
    await t("invalid LaTeX: only that equation falls back to text, the rest of the message is fine", async () => {
        const b = await full("Good $x^2$ then bad $\\frac{1}{$ and good again $$\\sqrt{2}$$ plus text.");
        const spans = [...b.querySelectorAll(".aiw-math")];
        assert.strictEqual(spans.length, 3);
        assert.ok(spans[0].querySelector(".katex"));
        assert.ok(spans[1].classList.contains("aiw-math-raw"));
        assert.strictEqual(spans[1].textContent, "\\frac{1}{");
        assert.ok(spans[2].querySelector(".katex"));
        assert.ok(b.textContent.includes("plus text."));
    });
    await t("too long equation is not rendered", async () => {
        const b = await full("$$" + "x+".repeat(2000) + "1$$");
        assert.ok(b.querySelector(".aiw-math-raw"));
    });

    // ---------------------------------------------------------------- MathJax fallback
    await t("KaTeX cannot do \\begin{multline}: MathJax renders it (loaded lazily, once)", async () => {
        const src = "$$\\begin{multline} a + b \\\\ + c \\end{multline}$$";
        assert.throws(() => katex.renderToString("\\begin{multline} a \\\\ b \\end{multline}", { throwOnError: true, strict: "ignore" }));
        const b = await full(src);
        const s = b.querySelector(".aiw-math");
        assert.strictEqual(s.getAttribute("data-engine"), "mathjax");
        assert.ok(s.querySelector("svg"), "no svg from MathJax");
        assert.strictEqual(loads.filter((l) => l.includes("mathjax")).length, 1);   // once in the whole run (also used by the "invalid LaTeX" test)
        await full("$$\\begin{multline} q \\\\ r \\end{multline}$$");
        assert.strictEqual(loads.filter((l) => l.includes("mathjax")).length, 1);     // not loaded a second time
    });
    await t("MathJax is configured without \\require/autoload", () => {
        assert.strictEqual(JSON.stringify(w.MathJax.tex.packages["[-]"]), JSON.stringify(["require", "autoload"]));
        assert.strictEqual(typeof w.MathJax.tex.formatError, "function");
    });
    await t("MathJax is NOT loaded when KaTeX can render everything", async () => {
        loads.length = 0;
        await full("$x^2+y^2=z^2$");
        assert.ok(!loads.some((l) => l.includes("mathjax")));
    });
    await t("an equation that BOTH engines reject is shown as plain LaTeX", async () => {
        const b = await full("$$\\begin{multline} a \\\\ \\frac{ \\end{multline}$$");
        assert.ok(b.querySelector(".aiw-math-raw"));
    });

    // ---------------------------------------------------------------- expression parser
    const f = (e) => R.compile(e);
    await t("expression parser: values", () => {
        assert.strictEqual(f("x^2-4x+3")(1), 0);
        assert.strictEqual(f("x^2-4*x+3")(5), 8);
        assert.strictEqual(f("2x")(3), 6);
        assert.strictEqual(f("3(x+1)")(1), 6);
        assert.strictEqual(f("(x+1)(x-1)")(3), 8);
        assert.strictEqual(f("-x^2")(3), -9);
        assert.strictEqual(f("2^-1")(0), 0.5);
        assert.strictEqual(f("x**2")(4), 16);
        assert.ok(Math.abs(f("sin(pi/2)")(0) - 1) < 1e-12);
        assert.ok(Math.abs(f("2sin(x)")(Math.PI / 2) - 2) < 1e-12);
        assert.strictEqual(f("sqrt(x)")(9), 3);
        assert.ok(isNaN(f("sqrt(x)")(-1)));
        assert.ok(Math.abs(f("log(x)")(1000) - 3) < 1e-12);
        assert.ok(Math.abs(f("ln(e)")(0) - 1) < 1e-12);
        assert.strictEqual(f("y = 2x+1")(2), 5);
        assert.strictEqual(f("abs(x)")(-4), 4);
        assert.strictEqual(f("1/x")(4), 0.25);
    });
    await t("expression parser: anything that is not maths is rejected (no eval)", () => {
        for (const bad of ["alert(1)", "constructor", "__proto__", "x;y", "window.hacked=1", "x=", "((x)", "x)", "", "sin", "fetch('x')", "x".repeat(300), "1+".repeat(100) + "1",
            "this", "Function('return 1')()", "xy", "x y z"]) {
            assert.strictEqual(f(bad), null, JSON.stringify(bad).slice(0, 40));
        }
        assert.strictEqual(w.hacked, undefined);
    });

    // ---------------------------------------------------------------- graphs
    const fence = (lang, obj) => "```" + lang + "\n" + (typeof obj === "string" ? obj : JSON.stringify(obj)) + "\n```";
    await t("a function graph is drawn as SVG with curve, axes, labelled point and legend", async () => {
        const b = await full("Look:\n" + fence("graph", { title: "y = x^2 - 4x + 3", x: [-1, 5], y: [-2, 6],
            functions: [{ expr: "x^2-4*x+3", label: "y = x^2 - 4x + 3" }], points: [{ x: 1, y: 0, label: "(1, 0)" }, { x: 3, y: 0, label: "(3, 0)" }] }) + "\nDone.");
        const svg = b.querySelector("figure.aiw-fig-graph svg");
        assert.ok(svg);
        assert.strictEqual(svg.getAttribute("viewBox"), "0 0 360 270");
        const path = svg.querySelector("path");
        assert.ok(path && path.getAttribute("d").startsWith("M"));
        assert.ok(svg.querySelectorAll("line.aiw-axis").length === 2);
        assert.strictEqual(svg.querySelectorAll("circle.aiw-dot").length, 2);
        assert.ok([...svg.querySelectorAll("text")].some((x) => x.textContent === "(1, 0)"));
        assert.ok(b.querySelector(".aiw-fig-legend").textContent.includes("x^2 - 4x + 3"));
        assert.ok(b.textContent.includes("Done."));
        assert.ok(!b.textContent.includes('"functions"'), "raw JSON must not be shown");
    });
    await t("the curve passes through the right pixels (parabola vertex is the lowest point)", async () => {
        const b = await full(fence("graph", { x: [-2, 6], y: [-2, 10], functions: [{ expr: "(x-2)^2" }] }));
        const d = b.querySelector("path").getAttribute("d").trim().split(/[ML]/).filter(Boolean).map((s) => s.trim().split(" ").map(Number));
        const lowest = d.reduce((m, p) => (p[1] > m[1] ? p : m));      // SVG y grows downwards
        const x2 = 34 + (2 - -2) * ((360 - 34 - 12) / 8);
        assert.ok(Math.abs(lowest[0] - x2) < 4, "vertex x " + lowest[0] + " vs " + x2);
    });
    await t("tan(x) breaks at its asymptotes instead of drawing vertical lines", async () => {
        const b = await full(fence("graph", { x: [-6, 6], y: [-4, 4], functions: [{ expr: "tan(x)" }] }));
        const d = b.querySelector("path").getAttribute("d");
        assert.ok((d.match(/M/g) || []).length >= 3, "expected several separate branches, got " + (d.match(/M/g) || []).length);
    });
    await t("a steep straight line is NOT cut like an asymptote", async () => {
        const b = await full(fence("graph", { x: [-5, 5], y: [-1, 1], functions: [{ expr: "100x" }] }));
        assert.strictEqual((b.querySelector("path").getAttribute("d").match(/M/g) || []).length, 1);
    });
    await t("coordinate geometry: circle + line + points, equal scale so the circle is round", async () => {
        const b = await full(fence("graph", { title: "Circle", x: [-4, 4], circles: [{ center: [0, 0], r: 2, label: "x^2+y^2=4" }],
            lines: [{ from: [-4, 0], to: [4, 0], label: "x-axis" }, { from: [0, 2], to: [3, 2], dashed: true }] }));
        const e = b.querySelector("ellipse");
        assert.ok(e);
        assert.ok(Math.abs(+e.getAttribute("rx") - +e.getAttribute("ry")) < 0.05, "circle must be round");
        assert.ok(b.querySelector("line[stroke-dasharray]"));
    });
    await t("y range is chosen automatically when the AI gives none", async () => {
        const b = await full(fence("graph", { x: [-3, 3], functions: [{ expr: "x^2" }] }));
        assert.ok(b.querySelector("path"));
    });
    await t("trigonometric graph with pi", async () => {
        const b = await full(fence("graph", { x: [-6.3, 6.3], y: [-1.5, 1.5], functions: [{ expr: "sin(x)", label: "sin x" }, { expr: "cos(x)", label: "cos x" }] }));
        assert.strictEqual(b.querySelectorAll("path").length, 2);
    });
    await t("limits: at most 4 functions drawn, bad JSON / bad expression / empty spec / huge spec give a quiet note", async () => {
        const many = { x: [-1, 1], functions: [1, 2, 3, 4, 5, 6].map((i) => ({ expr: "x+" + i })) };
        assert.strictEqual((await full(fence("graph", many))).querySelectorAll("path").length, 4);
        for (const bad of ["{not json", JSON.stringify({ x: [0, 1], functions: [{ expr: "alert(1)" }] }), "{}", JSON.stringify({ x: [5, 1], functions: [{ expr: "x" }] }),
            "[1,2]", JSON.stringify({ x: [0, 1], functions: [{ expr: "x" }], pad: "x".repeat(9000) })]) {
            const b = await full("Before\n" + fence("graph", bad) + "\nAfter");
            assert.strictEqual(b.querySelectorAll("svg").length, 0, bad.slice(0, 30));
            assert.ok(b.querySelector(".aiw-fig-note"), bad.slice(0, 30));
            assert.ok(b.textContent.includes("Before") && b.textContent.includes("After"));
        }
    });
    await t("an ordinary ``` code block is shown as code, not as a figure", async () => {
        const b = await full(fence("python", "print(1)"));
        assert.ok(b.querySelector("pre code"));
        assert.strictEqual(b.querySelectorAll("svg, figure").length, 0);
    });
    await t("most answers have no visual at all", async () => {
        const b = await full("১২ + ৮ = ২০। সহজ যোগ।\n\n$12+8=20$");
        assert.strictEqual(b.querySelectorAll("svg, figure").length, 0);
    });

    // ---------------------------------------------------------------- geometry diagrams
    const tri = { title: "Right triangle ABC", points: { A: [0, 0], B: [4, 0], C: [0, 3] }, segments: [["A", "B"], ["B", "C"], ["C", "A"]],
        right_angles: [["B", "A", "C"]], angles: [{ from: "A", at: "B", to: "C", label: "\\theta" }], labels: [{ at: [2, -0.4], text: "4 cm" }, { at: [-0.5, 1.5], text: "3 cm" }] };
    await t("geometry diagram: points, sides, right angle mark, angle arc and length labels", async () => {
        const b = await full("Triangle:\n" + fence("diagram", tri));
        const svg = b.querySelector("figure.aiw-fig-diagram svg");
        assert.ok(svg);
        assert.strictEqual(svg.querySelectorAll("line.aiw-seg").length, 3);
        assert.strictEqual(svg.querySelectorAll("path.aiw-mark").length, 2);
        const texts = [...svg.querySelectorAll("text")].map((x) => x.textContent);
        ["A", "B", "C", "4 cm", "3 cm", "\u03b8"].forEach((s) => assert.ok(texts.includes(s), "missing label " + s));
    });
    await t("diagram: polygon + circle, unknown point names are ignored, bad data gives a note", async () => {
        const ok = await full(fence("diagram", { points: { P: [0, 0], Q: [4, 0], R: [2, 3] }, polygons: [["P", "Q", "R"]], circles: [{ center: "P", r: 2 }], segments: [["P", "ZZ"]] }));
        assert.ok(ok.querySelector("polygon") && ok.querySelector("circle.aiw-shape"));
        assert.strictEqual(ok.querySelectorAll("line.aiw-seg").length, 0);
        const bad = await full(fence("diagram", { points: "nope" }));
        assert.ok(bad.querySelector(".aiw-fig-note"));
    });
    await t("diagram scales to the figure so it fits a 320px phone (viewBox, no fixed width/height)", async () => {
        const b = await full(fence("diagram", tri));
        const svg = b.querySelector("svg");
        assert.ok(!svg.hasAttribute("width") && !svg.hasAttribute("height"));
    });

    // ---------------------------------------------------------------- teacher page uses the same renderer
    await t("teacher AI Chats page: stored messages (maths, graph, plain, Bengali, English name) render via AIRender", async () => {
        const html = fs.readFileSync(path.join(ROOT, "templates", "teacher", "teacher_ai_chats.html"), "utf8");
        const code = /<script nonce="\{\{ csp_nonce\(\) \}\}">([\s\S]*?)<\/script>/.exec(html)[1];
        const body = html.slice(html.indexOf("<h2>"), html.indexOf("<script nonce"));
        const d2 = new JSDOM("<!doctype html><html><head><meta name='csrf-token' content='t'></head><body>" + body + "</body></html>",
            { runScripts: "outside-only", pretendToBeVisual: true });
        const w2 = d2.window;
        const head2 = w2.document.head;
        const orig = head2.appendChild.bind(head2);
        head2.appendChild = (node) => {
            const src = node.src || node.href || "";
            if (node.tagName === "LINK") { setTimeout(() => node.onload && node.onload(), 0); return node; }
            if (src.endsWith("katex.min.js")) { w2.katex = katex; setTimeout(() => node.onload && node.onload(), 0); return node; }
            return orig(node);
        };
        w2.eval(fs.readFileSync(path.join(ROOT, "static", "js", "ai-render.js"), "utf8"));
        const stored = [
            { id: 1, role: "user", content: "Arnab: $x^2-5x+6=0$ solve koro", provider: null, created_at: "2026-12-01 10:00" },
            { id: 2, role: "assistant", provider: "gemini", provider_label: "Gemini", created_at: "2026-12-01 10:00",
              content: "Arnab, এবার আমরা Quadratic Equation-টি solve করব।\n\n$$x=\\frac{5\\pm\\sqrt{25-24}}{2}$$\n\n" + fence("graph", { x: [0, 5], functions: [{ expr: "x^2-5x+6" }] }) + "\n**Answer:** $x=2,3$" },
            { id: 3, role: "assistant", provider: "qwen", provider_label: "Qwen", created_at: "x", content: "old plain text answer\nsecond line" }
        ];
        w2.fetch = (url) => {
            let data;
            if (url.includes("/messages")) data = { conversation: { id: 9 }, student: { id: 1, name: "Arnab", class_name: "10", roll: "1" }, test: null, messages: stored };
            else if (url.includes("/config")) data = { providers: [], max_keys: 5 };
            else if (url.includes("/students")) data = [];
            else data = [];
            return Promise.resolve({ json: () => Promise.resolve({ ok: true, data, meta: { page: 1, pages: 1 } }) });
        };
        w2.eval(code);
        await new Promise((r) => setTimeout(r, 30));
        // open a conversation through the search-result path is complicated; call the page's own loader via a click on a fake item
        // (the page exposes nothing global), so drive it with the search box instead:
        w2.fetch = ((orig2) => (url) => {
            if (url.includes("/search")) return Promise.resolve({ json: () => Promise.resolve({ ok: true, data: [{ conversation_id: 9, snippet: "s", student: { id: 1, name: "Arnab", class_name: "10", roll: "1" } }] }) });
            return orig2(url);
        })(w2.fetch);
        const inp = w2.document.getElementById("aicS");
        inp.value = "solve";
        inp.dispatchEvent(new w2.Event("input"));
        await new Promise((r) => setTimeout(r, 500));
        w2.document.querySelector("#aicSearch button").click();
        await new Promise((r) => setTimeout(r, 150));
        const box2 = w2.document.getElementById("aicMsgs");
        const msgs = box2.querySelectorAll(".aic-msg");
        assert.strictEqual(msgs.length, 3);
        assert.ok(msgs[0].querySelector(".aic-rich .katex"), "student's equation rendered");
        assert.ok(msgs[1].querySelector(".aic-rich .katex-display"), "display equation rendered");
        assert.ok(msgs[1].querySelector("figure.aiw-fig-graph svg path"), "graph rendered on the teacher side");
        assert.ok(msgs[1].textContent.includes("Arnab, এবার আমরা Quadratic Equation-টি solve করব।"));
        assert.ok(msgs[1].querySelector(".aic-meta").textContent.includes("(Gemini)"), "provider info kept");
        assert.ok(msgs[0].querySelector(".aic-meta").textContent.startsWith("Arnab"), "student name unchanged");
        assert.ok(msgs[2].textContent.includes("old plain text answer"));
        assert.strictEqual(msgs[2].querySelectorAll("br").length, 1);
    });

    console.log("\n" + n + " checks passed" + (process.exitCode ? " (with FAILURES above)" : ""));
})();
