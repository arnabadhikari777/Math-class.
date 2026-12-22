/* Shared renderer for AI messages - used by the STUDENT AI widget and the TEACHER "Student AI Chats" page, so both
   always show the same thing.

   Safety: the message text is never put into the page as HTML. Everything is built with createElement /
   textContent / createElementNS, so a script, <img onerror> or SVG sent by the AI is shown as plain text.
   Stored messages are never changed; this file only decides how they are DISPLAYED.

   Understands:  **bold**  `code`  # headings  - / 1. lists  | tables |  ```code```  and LaTeX written as
   $..$  $$..$$  \(..\)  \[..\]  or a bare \begin{align}..\end{align}.
   Maths:   KaTeX (fast, loaded from cdnjs only when a message really contains maths). If KaTeX cannot parse an
            equation, MathJax is loaded once as a fallback for that equation. If both fail, only that equation is
            shown as plain LaTeX text - the rest of the message is not affected.
   Visuals: a fenced block  ```graph  or  ```diagram  holding JSON is drawn as an SVG by the small plotter in
            this file (no library needed, works offline, scales to any phone width). The JSON is validated and
            limited; expressions are parsed by our own parser (no eval).
*/
(function (root, factory) {
    var lib = factory();
    if (typeof module === "object" && module.exports) module.exports = lib;
    root.AIRender = lib;
})(typeof self !== "undefined" ? self : this, function () {
    "use strict";

    var KATEX_BASE = "https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.16.9/";
    var MATHJAX_URL = "https://cdnjs.cloudflare.com/ajax/libs/mathjax/3.2.2/es5/tex-svg.min.js";
    var MAX_TEX = 3000;
    var FORBIDDEN_TEX = /\\(?:href|url|includegraphics|input|include|write|read|def|gdef|edef|xdef|let|newcommand|renewcommand|providecommand|require|unicode|style|class|cssId|html[a-zA-Z]*|catcode|csname|immediate|openout|openin)(?![a-zA-Z])/;
    var SVGNS = "http://www.w3.org/2000/svg";

    function el(tag, cls, text) {
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text != null) n.textContent = text;
        return n;
    }
    function sv(tag, attrs, text) {
        var n = document.createElementNS(SVGNS, tag);
        if (attrs) for (var k in attrs) n.setAttribute(k, String(attrs[k]));
        if (text != null) n.textContent = text;
        return n;
    }
    function fx(n) { return (Math.round(n * 100) / 100).toString(); }

    /* ------------------------------------------------------------------ text -> blocks */
    var INLINE_SRC = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$(?!\s)([^$\n]*?[^\s$])\$(?!\d)|\*\*(?=\S)([\s\S]+?)\*\*|`([^`\n]+)`/.source;
    var ENV_START = /^\\begin\{(align\*?|aligned|alignat\*?|gather\*?|gathered|equation\*?|eqnarray\*?|multline\*?|split|cases|array|matrix|pmatrix|bmatrix|Bmatrix|vmatrix|Vmatrix|smallmatrix)\}/;
    var LIST_ITEM = /^(\s*)([-*\u2022]|\d{1,3}[.)])\s+(.*)$/;

    function mathSpan(tex, display) {
        var s = el("span", "aiw-math" + (display ? " aiw-math-d" : ""), tex);
        s.setAttribute("data-tex", tex);
        return s;
    }

    function fillInline(node, text) {
        var re = new RegExp(INLINE_SRC, "g");
        var last = 0, m;
        while ((m = re.exec(text))) {
            if (m.index > last) node.appendChild(document.createTextNode(text.slice(last, m.index)));
            if (m[1] != null) node.appendChild(mathSpan(m[1].trim(), true));
            else if (m[2] != null) node.appendChild(mathSpan(m[2].trim(), true));
            else if (m[3] != null) node.appendChild(mathSpan(m[3].trim(), false));
            else if (m[4] != null) node.appendChild(mathSpan(m[4].trim(), false));
            else if (m[5] != null) {
                var b = el("strong");
                fillInline(b, m[5]);
                node.appendChild(b);
            } else if (m[6] != null) node.appendChild(el("code", null, m[6]));
            last = re.lastIndex;
        }
        if (last < text.length) node.appendChild(document.createTextNode(text.slice(last)));
    }

    function isSep(line) {
        return line.indexOf("|") !== -1 && /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(line);
    }
    // split a table row on "|" but never inside math / code
    function splitRow(line) {
        var keep = [];
        var s = line.trim().replace(
            /\$\$[\s\S]+?\$\$|\\\([\s\S]+?\\\)|\$(?!\s)[^$\n]*?[^\s$]\$(?!\d)|`[^`\n]+`|\\\|/g,
            function (m) { keep.push(m); return "\u0001" + (keep.length - 1) + "\u0001"; });
        if (s.charAt(0) === "|") s = s.slice(1);
        if (s.charAt(s.length - 1) === "|") s = s.slice(0, -1);
        return s.split("|").map(function (c) {
            return c.replace(/\u0001(\d+)\u0001/g, function (_, n) { return keep[+n] === "\\|" ? "|" : keep[+n]; }).trim();
        });
    }

    function parseBlocks(text) {
        var lines = String(text == null ? "" : text).replace(/\r\n?/g, "\n").split("\n");
        var blocks = [], para = [], i = 0;
        function flush() {
            if (para.length) { blocks.push({ t: "p", lines: para }); para = []; }
        }
        while (i < lines.length) {
            var line = lines[i], tr = line.trim(), mm;
            if (!tr) { flush(); i++; continue; }

            // fenced code / graph / diagram:  ```lang ... ```
            if ((mm = /^(`{3,})\s*([A-Za-z0-9_+-]*)\s*$/.exec(tr))) {
                var fence = mm[1], buf = [], j = i + 1, closed = false;
                while (j < lines.length) {
                    if (lines[j].trim() === fence || /^`{3,}\s*$/.test(lines[j].trim())) { closed = true; break; }
                    buf.push(lines[j]);
                    j++;
                }
                if (closed) {
                    flush();
                    blocks.push({ t: "code", lang: mm[2].toLowerCase(), text: buf.join("\n") });
                    i = j + 1;
                    continue;
                }
            }
            // display math block: $$ ... $$  or  \[ ... \]  (one or many lines)
            var om = tr.match(/^(\$\$|\\\[)/);
            if (om) {
                var close = om[1] === "$$" ? "$$" : "\\]";
                var rest = tr.slice(om[1].length), at = rest.indexOf(close);
                if (at !== -1) {
                    if (!rest.slice(at + close.length).trim()) {
                        flush();
                        blocks.push({ t: "math", tex: rest.slice(0, at).trim() });
                        i++;
                        continue;
                    }
                } else {
                    var mb = [rest], k2 = i + 1, found = false;
                    while (k2 < lines.length) {
                        var kk = lines[k2].indexOf(close);
                        if (kk !== -1) { mb.push(lines[k2].slice(0, kk)); found = true; break; }
                        mb.push(lines[k2]);
                        k2++;
                    }
                    if (found) {
                        flush();
                        blocks.push({ t: "math", tex: mb.join("\n").trim() });
                        i = k2 + 1;
                        continue;
                    }
                }
            }
            // a bare \begin{align} ... \end{align} (models often forget the $$)
            if ((mm = ENV_START.exec(tr))) {
                var env = mm[1], endTag = "\\end{" + env + "}", eb = [], e2 = i, ef = false;
                while (e2 < lines.length) {
                    eb.push(lines[e2]);
                    if (lines[e2].indexOf(endTag) !== -1) { ef = true; break; }
                    e2++;
                }
                if (ef) {
                    flush();
                    blocks.push({ t: "math", tex: eb.join("\n").trim() });
                    i = e2 + 1;
                    continue;
                }
            }
            // heading
            if ((mm = /^#{1,6}\s+(.+?)\s*#*$/.exec(tr))) {
                flush();
                blocks.push({ t: "h", text: mm[1] });
                i++;
                continue;
            }
            // table: header row + |---|---| separator row
            if (tr.indexOf("|") !== -1 && i + 1 < lines.length && isSep(lines[i + 1])) {
                flush();
                var head = splitRow(line);
                var align = splitRow(lines[i + 1]).map(function (c) {
                    var l = c.charAt(0) === ":", r = c.charAt(c.length - 1) === ":";
                    return l && r ? "center" : r ? "right" : l ? "left" : "";
                });
                var rows = [];
                i += 2;
                while (i < lines.length && lines[i].trim() && lines[i].indexOf("|") !== -1) {
                    rows.push(splitRow(lines[i]));
                    i++;
                }
                blocks.push({ t: "table", head: head, align: align, rows: rows });
                continue;
            }
            // list: consecutive "- item" / "1. item" lines (an indented line continues the previous item)
            if ((mm = LIST_ITEM.exec(line)) && !/^\*\*/.test(tr) && !/^\d{1,3}[.)]\d/.test(tr)) {
                flush();
                var ordered = /\d/.test(mm[2].charAt(0)), items = [], start = ordered ? parseInt(mm[2], 10) : 1;
                while (i < lines.length) {
                    var lm = LIST_ITEM.exec(lines[i]);
                    if (lm && /\d/.test(lm[2].charAt(0)) === ordered && !/^\*\*/.test(lines[i].trim())) {
                        items.push([lm[3]]);
                        i++;
                    } else if (items.length && lines[i].trim() && /^\s{2,}\S/.test(lines[i]) && !/^\s*(\$\$|\\\[)/.test(lines[i])) {
                        items[items.length - 1].push(lines[i].trim());
                        i++;
                    } else break;
                }
                blocks.push({ t: "list", ordered: ordered, start: start, items: items });
                continue;
            }
            para.push(line);
            i++;
        }
        flush();
        return blocks;
    }

    function buildTable(b) {
        var wrap = el("div", "aiw-tablewrap aiw-tw");
        var table = document.createElement("table");
        var thead = document.createElement("thead");
        var htr = document.createElement("tr");
        b.head.forEach(function (c, i) {
            var th = el("th");
            if (b.align[i]) th.style.textAlign = b.align[i];
            fillInline(th, c);
            htr.appendChild(th);
        });
        thead.appendChild(htr);
        table.appendChild(thead);
        var tbody = document.createElement("tbody");
        b.rows.forEach(function (r) {
            var row = document.createElement("tr");
            for (var i = 0; i < b.head.length; i++) {
                var td = el("td");
                if (b.align[i]) td.style.textAlign = b.align[i];
                fillInline(td, r[i] || "");
                row.appendChild(td);
            }
            tbody.appendChild(row);
        });
        table.appendChild(tbody);
        wrap.appendChild(table);
        return wrap;
    }

    function buildList(b) {
        var list = document.createElement(b.ordered ? "ol" : "ul");
        list.className = "aiw-list";
        if (b.ordered && b.start > 1) list.setAttribute("start", String(b.start));
        b.items.forEach(function (lines) {
            var li = document.createElement("li");
            lines.forEach(function (ln, i) {
                if (i) li.appendChild(document.createElement("br"));
                fillInline(li, ln);
            });
            list.appendChild(li);
        });
        return list;
    }

    function fillRich(node, text) {
        parseBlocks(text).forEach(function (b) {
            if (b.t === "math") {
                var w = el("div", "aiw-mathblock aiw-tw");
                w.appendChild(mathSpan(b.tex, true));
                node.appendChild(w);
            } else if (b.t === "table") {
                node.appendChild(buildTable(b));
            } else if (b.t === "list") {
                node.appendChild(buildList(b));
            } else if (b.t === "h") {
                var h = el("p", "aiw-h");
                var st = el("strong");
                fillInline(st, b.text);
                h.appendChild(st);
                node.appendChild(h);
            } else if (b.t === "code") {
                if (b.lang === "graph" || b.lang === "diagram") node.appendChild(buildFigure(b.lang, b.text));
                else {
                    var pre = el("pre", "aiw-pre aiw-tw");
                    pre.appendChild(el("code", null, b.text));
                    node.appendChild(pre);
                }
            } else {
                var p = el("p");
                b.lines.forEach(function (line, i) {
                    if (i) p.appendChild(document.createElement("br"));
                    fillInline(p, line);
                });
                node.appendChild(p);
            }
        });
    }

    /* ------------------------------------------------------------------ maths engines (lazy) */
    var katexP = null, mathjaxP = null, mhchemP = null;

    function loadScript(src) {
        return new Promise(function (resolve, reject) {
            var s = document.createElement("script");
            s.src = src;
            s.async = true;
            s.onload = function () { resolve(); };
            s.onerror = function () { reject(new Error("load failed: " + src)); };
            document.head.appendChild(s);
        });
    }
    function loadCss(href) {
        return new Promise(function (resolve) {
            if (document.querySelector('link[href*="katex"]')) { resolve(); return; }
            var l = document.createElement("link");
            l.rel = "stylesheet";
            l.href = href;
            l.onload = resolve;
            l.onerror = resolve;
            document.head.appendChild(l);
        });
    }
    function ensureKatex() {
        if (window.katex) return Promise.resolve(window.katex);
        if (katexP) return katexP;
        katexP = Promise.all([loadCss(KATEX_BASE + "katex.min.css"), loadScript(KATEX_BASE + "katex.min.js")])
            .then(function () {
                if (!window.katex) throw new Error("katex missing");
                return window.katex;
            });
        katexP.catch(function () { katexP = null; });
        return katexP;
    }
    function ensureMhchem() {          // \ce{H2O} chemistry notation; only fetched when a message uses it
        if (mhchemP) return mhchemP;
        mhchemP = ensureKatex().then(function () { return loadScript(KATEX_BASE + "contrib/mhchem.min.js"); });
        mhchemP.catch(function () { mhchemP = null; });
        return mhchemP;
    }
    function ensureMathJax() {
        if (window.MathJax && window.MathJax.tex2svgPromise) return Promise.resolve(window.MathJax);
        if (mathjaxP) return mathjaxP;
        // configured BEFORE the script loads: no \require / autoload (those could pull in extra code such as \href)
        window.MathJax = {
            startup: { typeset: false },
            tex: {
                packages: { "[-]": ["require", "autoload"] },
                formatError: function (jax, err) { throw new Error(err.message); }
            },
            svg: { fontCache: "none" }
        };
        mathjaxP = loadScript(MATHJAX_URL).then(function () {
            var mj = window.MathJax;
            var ready = mj && mj.startup && mj.startup.promise ? mj.startup.promise : Promise.resolve();
            return ready.then(function () {
                if (!mj || !mj.tex2svgPromise) throw new Error("mathjax missing");
                return mj;
            });
        });
        mathjaxP.catch(function () { mathjaxP = null; });
        return mathjaxP;
    }

    function showRaw(span, tex) {
        span.textContent = tex;
        span.classList.add("aiw-math-raw");
        span.setAttribute("data-r", "1");
    }

    /* One equation: KaTeX first, MathJax second, plain LaTeX text last. Never throws. */
    function renderOne(span, katex) {
        var tex = span.getAttribute("data-tex") || "";
        var display = span.classList.contains("aiw-math-d");
        if (!tex.trim() || tex.length > MAX_TEX || FORBIDDEN_TEX.test(tex)) {
            showRaw(span, tex);
            return Promise.resolve();
        }
        try {
            span.textContent = "";
            katex.render(tex, span, {
                displayMode: display, throwOnError: true, strict: "ignore", trust: false, maxExpand: 1000, maxSize: 50
            });
            span.setAttribute("data-r", "1");
            span.setAttribute("data-engine", "katex");
            return Promise.resolve();
        } catch (e) {
            return ensureMathJax().then(function (mj) {
                return mj.tex2svgPromise(tex, { display: display }).then(function (node) {
                    span.textContent = "";
                    span.appendChild(node);
                    span.setAttribute("data-r", "1");
                    span.setAttribute("data-engine", "mathjax");
                });
            }).catch(function () {
                showRaw(span, tex);
            });
        }
    }

    function renderMath(node) {
        var list = node.querySelectorAll(".aiw-math:not([data-r])");
        if (!list.length) return Promise.resolve();
        var needsChem = false;
        Array.prototype.forEach.call(list, function (s) {
            if ((s.getAttribute("data-tex") || "").indexOf("\\ce{") !== -1) needsChem = true;
        });
        return ensureKatex()
            .then(function (k) {
                return (needsChem ? ensureMhchem().catch(function () {}) : Promise.resolve()).then(function () {
                    var jobs = [];
                    Array.prototype.forEach.call(list, function (s) { jobs.push(renderOne(s, k)); });
                    return Promise.all(jobs);
                });
            })
            .catch(function () {
                // KaTeX itself could not load (offline): keep the raw LaTeX text, styled as code
                Array.prototype.forEach.call(list, function (s) {
                    s.classList.add("aiw-math-raw");
                    s.setAttribute("data-r", "1");
                });
            });
    }

    function render(node, text) {
        fillRich(node, text);
        return renderMath(node);
    }

    /* ------------------------------------------------------------------ safe expression parser (no eval) */
    var FUNCS = {
        sin: Math.sin, cos: Math.cos, tan: Math.tan, asin: Math.asin, acos: Math.acos, atan: Math.atan,
        sqrt: Math.sqrt, abs: Math.abs, ln: Math.log, log: function (v) { return Math.log(v) / Math.LN10; },
        exp: Math.exp, floor: Math.floor, ceil: Math.ceil, sinh: Math.sinh, cosh: Math.cosh, tanh: Math.tanh
    };
    var CONSTS = { pi: Math.PI, e: Math.E };

    function tokenize(src) {
        var s = String(src).replace(/\u2212/g, "-").replace(/[\u00d7\u00b7]/g, "*").replace(/\u00f7/g, "/")
            .replace(/\*\*/g, "^").replace(/\u03c0/g, "pi").replace(/\s+/g, "");
        var out = [], i = 0, m;
        while (i < s.length) {
            var rest = s.slice(i);
            if ((m = /^(\d+\.?\d*|\.\d+)/.exec(rest))) { out.push({ t: "n", v: parseFloat(m[1]) }); i += m[1].length; }
            else if ((m = /^[A-Za-z]+/.exec(rest))) { out.push({ t: "id", v: m[0].toLowerCase() }); i += m[0].length; }
            else if (/^[-+*\/^(),]/.test(rest)) { out.push({ t: rest.charAt(0) }); i++; }
            else return null;
            if (out.length > 160) return null;
        }
        // implicit multiplication: 2x  3(x+1)  x(x-1)  (x+1)(x-1)  2sin(x)  x sin(x)
        var res = [];
        for (var k = 0; k < out.length; k++) {
            var a = out[k - 1], b = out[k];
            if (a) {
                var aVal = a.t === "n" || a.t === ")" || (a.t === "id" && !FUNCS[a.v]);
                var bStart = b.t === "(" || (b.t === "id") || (b.t === "n" && a.t === ")");
                if (aVal && bStart) res.push({ t: "*" });
            }
            res.push(b);
        }
        return res;
    }

    function compile(src) {
        if (typeof src !== "string" || !src.trim() || src.length > 200) return null;
        var toks = tokenize(src.replace(/^\s*y\s*=/i, "").replace(/^\s*f\(x\)\s*=/i, ""));
        if (!toks || !toks.length) return null;
        var pos = 0, depth = 0, bad = false;
        function peek() { return toks[pos]; }
        function eat(t) { if (peek() && peek().t === t) { pos++; return true; } return false; }
        function expr() {
            var l = term();
            while (peek() && (peek().t === "+" || peek().t === "-")) {
                var op = toks[pos++].t, r = term();
                l = (function (a, b, o) { return o === "+" ? function (x) { return a(x) + b(x); } : function (x) { return a(x) - b(x); }; })(l, r, op);
            }
            return l;
        }
        function term() {
            var l = unary();
            while (peek() && (peek().t === "*" || peek().t === "/")) {
                var op = toks[pos++].t, r = unary();
                l = (function (a, b, o) { return o === "*" ? function (x) { return a(x) * b(x); } : function (x) { return a(x) / b(x); }; })(l, r, op);
            }
            return l;
        }
        function unary() {
            if (peek() && peek().t === "-") { pos++; var u = unary(); return function (x) { return -u(x); }; }
            if (peek() && peek().t === "+") { pos++; return unary(); }
            return power();
        }
        function power() {
            var base = atom();
            if (peek() && peek().t === "^") {
                pos++;
                var ex = unary();                         // right associative, allows x^-2
                return function (x) { return Math.pow(base(x), ex(x)); };
            }
            return base;
        }
        function atom() {
            if (++depth > 40) { bad = true; depth--; return function () { return NaN; }; }
            var tk = toks[pos++], f;
            if (!tk) { bad = true; depth--; return function () { return NaN; }; }
            if (tk.t === "n") { var v = tk.v; f = function () { return v; }; }
            else if (tk.t === "(") { f = expr(); if (!eat(")")) bad = true; }
            else if (tk.t === "id") {
                if (tk.v === "x") f = function (x) { return x; };
                else if (CONSTS.hasOwnProperty(tk.v)) { var c = CONSTS[tk.v]; f = function () { return c; }; }
                else if (FUNCS.hasOwnProperty(tk.v)) {
                    var fn = FUNCS[tk.v];
                    if (!eat("(")) { bad = true; f = function () { return NaN; }; }
                    else { var arg = expr(); if (!eat(")")) bad = true; f = function (x) { return fn(arg(x)); }; }
                } else { bad = true; f = function () { return NaN; }; }
            } else { bad = true; f = function () { return NaN; }; }
            depth--;
            return f;
        }
        var fnc = expr();
        if (bad || pos !== toks.length) return null;
        return fnc;
    }

    /* ------------------------------------------------------------------ graph / diagram figures */
    var COLORS = ["#2563eb", "#dc2626", "#16a34a", "#9333ea"];
    var GREEK = { theta: "\u03b8", alpha: "\u03b1", beta: "\u03b2", gamma: "\u03b3", delta: "\u03b4", phi: "\u03c6", pi: "\u03c0",
        omega: "\u03c9", lambda: "\u03bb", mu: "\u03bc", sigma: "\u03c3", Delta: "\u0394", circ: "\u00b0" };

    function plain(label) {
        return String(label == null ? "" : label).replace(/\$/g, "").replace(/\\text\{([^}]*)\}/g, "$1")
            .replace(/\^\s*\{?\\circ\}?/g, "\u00b0").replace(/\\([A-Za-z]+)/g, function (_, w) { return GREEK[w] || w; })
            .replace(/[{}]/g, "").slice(0, 40);
    }
    function num(v, dflt) { return typeof v === "number" && isFinite(v) ? v : dflt; }
    function pair(v) { return Array.isArray(v) && v.length === 2 && isFinite(v[0]) && isFinite(v[1]) && typeof v[0] === "number" && typeof v[1] === "number" ? [v[0], v[1]] : null; }

    function niceStep(span, target) {
        var raw = span / target, p = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10)), f = raw / p;
        return (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * p;
    }
    function tickLabel(v) {
        if (Math.abs(v) < 1e-9) return "0";
        var s = Math.abs(v) >= 10000 || Math.abs(v) < 0.001 ? v.toExponential(1) : String(Math.round(v * 10000) / 10000);
        return s;
    }

    function figureShell(kind, title) {
        var fig = el("figure", "aiw-fig aiw-tw aiw-fig-" + kind);
        if (title) fig.appendChild(el("figcaption", "aiw-fig-title", plain(title)));
        return fig;
    }
    function figureNote(kind) {
        var n = el("div", "aiw-fig-note aiw-tw", "The " + (kind === "graph" ? "graph" : "figure") + " could not be displayed.");
        return n;
    }

    function buildFigure(kind, raw) {
        var spec = null;
        try {
            if (String(raw).length <= 8000) spec = JSON.parse(raw);
        } catch (e) { spec = null; }
        if (!spec || typeof spec !== "object" || Array.isArray(spec)) return figureNote(kind);
        var fig = null;
        try { fig = kind === "graph" ? drawGraph(spec) : drawDiagram(spec); } catch (e) { fig = null; }
        return fig || figureNote(kind);
    }

    var GW = 360, GH = 270;

    function drawGraph(spec) {
        var xr = Array.isArray(spec.x) && spec.x.length === 2 ? [num(spec.x[0], NaN), num(spec.x[1], NaN)] : [-10, 10];
        if (!(xr[0] < xr[1]) || xr[1] - xr[0] > 1e6) return null;
        var funcs = [], list = Array.isArray(spec.functions) ? spec.functions.slice(0, 4) : [];
        for (var i = 0; i < list.length; i++) {
            var f = compile(list[i] && list[i].expr);
            if (!f) return null;
            funcs.push({ f: f, label: plain(list[i].label || ("y = " + list[i].expr)), color: COLORS[i % COLORS.length] });
        }
        var points = (Array.isArray(spec.points) ? spec.points : []).slice(0, 30).map(function (p) {
            return p && isFinite(p.x) && isFinite(p.y) ? { x: +p.x, y: +p.y, label: plain(p.label) } : null;
        }).filter(Boolean);
        var lines = (Array.isArray(spec.lines) ? spec.lines : []).slice(0, 20).map(function (l) {
            var a = l && pair(l.from), b = l && pair(l.to);
            return a && b ? { a: a, b: b, label: plain(l.label), dashed: !!l.dashed } : null;
        }).filter(Boolean);
        var circles = (Array.isArray(spec.circles) ? spec.circles : []).slice(0, 6).map(function (c) {
            var ce = c && pair(c.center);
            return ce && isFinite(c.r) && c.r > 0 ? { c: ce, r: +c.r, label: plain(c.label) } : null;
        }).filter(Boolean);
        if (!funcs.length && !points.length && !lines.length && !circles.length) return null;

        var M = { l: 34, r: 12, t: 10, b: 24 };
        var pw = GW - M.l - M.r, ph = GH - M.t - M.b;
        var xmin = xr[0], xmax = xr[1], N = 320, samples = [];
        var ys = [];
        funcs.forEach(function (fn) {
            var arr = [];
            for (var k = 0; k <= N; k++) {
                var x = xmin + (xmax - xmin) * k / N, y = fn.f(x);
                arr.push({ x: x, y: isFinite(y) ? y : NaN });
                if (isFinite(y) && Math.abs(y) < 1e9) ys.push(y);
            }
            samples.push(arr);
        });
        var ymin, ymax;
        var yr = Array.isArray(spec.y) && spec.y.length === 2 ? [num(spec.y[0], NaN), num(spec.y[1], NaN)] : null;
        if (yr && yr[0] < yr[1]) { ymin = yr[0]; ymax = yr[1]; }
        else {
            var all = ys.slice();
            points.forEach(function (p) { all.push(p.y); });
            lines.forEach(function (l) { all.push(l.a[1], l.b[1]); });
            circles.forEach(function (c) { all.push(c.c[1] - c.r, c.c[1] + c.r); });
            if (!all.length) { ymin = -10; ymax = 10; }
            else {
                all.sort(function (a, b) { return a - b; });
                var lo = all[Math.floor(all.length * 0.02)], hi = all[Math.ceil(all.length * 0.98) - 1];
                if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
                var pad = (hi - lo) * 0.12;
                ymin = lo - pad; ymax = hi + pad;
            }
        }
        if (circles.length) {                      // circles must look round: equal scale on both axes
            var needY = (xmax - xmin) * ph / pw, midY = (ymin + ymax) / 2;
            if (ymax - ymin < needY) { ymin = midY - needY / 2; ymax = midY + needY / 2; }
            else {
                var needX = (ymax - ymin) * pw / ph, midX = (xmin + xmax) / 2;
                xmin = midX - needX / 2; xmax = midX + needX / 2;
            }
        }
        var xs = pw / (xmax - xmin), ysc = ph / (ymax - ymin);
        function X(v) { return M.l + (v - xmin) * xs; }
        function Y(v) { return M.t + (ymax - v) * ysc; }
        function inside(v, a, b) { return v >= a && v <= b; }

        var fig = figureShell("graph", spec.title);
        var svg = sv("svg", { viewBox: "0 0 " + GW + " " + GH, class: "aiw-svg", role: "img", preserveAspectRatio: "xMidYMid meet" });
        svg.setAttribute("aria-label", plain(spec.title) || "Graph");
        var clipId = "c" + Math.floor(Math.random() * 1e9);
        var defs = sv("defs");
        var clip = sv("clipPath", { id: clipId });
        clip.appendChild(sv("rect", { x: M.l, y: M.t, width: pw, height: ph }));
        defs.appendChild(clip);
        svg.appendChild(defs);
        svg.appendChild(sv("rect", { x: M.l, y: M.t, width: pw, height: ph, class: "aiw-plot-bg" }));

        var sx = niceStep(xmax - xmin, 6), sy = niceStep(ymax - ymin, 5), t;
        for (t = Math.ceil(xmin / sx) * sx; t <= xmax + sx * 1e-6; t += sx) {
            svg.appendChild(sv("line", { x1: fx(X(t)), x2: fx(X(t)), y1: M.t, y2: M.t + ph, class: "aiw-grid" }));
        }
        for (t = Math.ceil(ymin / sy) * sy; t <= ymax + sy * 1e-6; t += sy) {
            svg.appendChild(sv("line", { x1: M.l, x2: M.l + pw, y1: fx(Y(t)), y2: fx(Y(t)), class: "aiw-grid" }));
        }
        var ax = inside(0, xmin, xmax) ? X(0) : M.l, ay = inside(0, ymin, ymax) ? Y(0) : M.t + ph;
        svg.appendChild(sv("line", { x1: M.l, x2: M.l + pw, y1: fx(ay), y2: fx(ay), class: "aiw-axis" }));
        svg.appendChild(sv("line", { x1: fx(ax), x2: fx(ax), y1: M.t, y2: M.t + ph, class: "aiw-axis" }));
        for (t = Math.ceil(xmin / sx) * sx; t <= xmax + sx * 1e-6; t += sx) {
            if (Math.abs(t) < sx * 1e-6 && inside(0, ymin, ymax)) continue;
            svg.appendChild(sv("text", { x: fx(X(t)), y: fx(Math.min(M.t + ph + 11, ay + 11)), "text-anchor": "middle", class: "aiw-tick" }, tickLabel(t)));
        }
        for (t = Math.ceil(ymin / sy) * sy; t <= ymax + sy * 1e-6; t += sy) {
            if (Math.abs(t) < sy * 1e-6 && inside(0, xmin, xmax)) continue;
            svg.appendChild(sv("text", { x: fx(Math.max(M.l - 3, ax - 3)), y: fx(Y(t) + 3), "text-anchor": "end", class: "aiw-tick" }, tickLabel(t)));
        }
        svg.appendChild(sv("text", { x: M.l + pw - 2, y: fx(ay - 4), "text-anchor": "end", class: "aiw-axname" }, "x"));
        svg.appendChild(sv("text", { x: fx(ax + 4), y: M.t + 9, class: "aiw-axname" }, "y"));

        var g = sv("g", { "clip-path": "url(#" + clipId + ")" });
        var span = ymax - ymin, big = span * 6;
        samples.forEach(function (arr, idx) {
            var d = "", pen = false, prev = null;
            for (var k = 0; k < arr.length; k++) {
                var p = arr[k];
                if (!isFinite(p.y)) { pen = false; prev = null; continue; }
                var yy = Math.max(ymin - big, Math.min(ymax + big, p.y));
                if (prev && pen) {
                    var opposite = (prev.y > ymax && p.y < ymin) || (prev.y < ymin && p.y > ymax);
                    if (opposite) {
                        var mid = funcs[idx].f((prev.x + p.x) / 2);
                        var lo2 = Math.min(prev.y, p.y), hi2 = Math.max(prev.y, p.y);
                        if (!(isFinite(mid) && mid >= lo2 && mid <= hi2)) pen = false;   // an asymptote, not a steep line
                    }
                }
                d += (pen ? "L" : "M") + fx(X(p.x)) + " " + fx(Y(yy)) + " ";
                pen = true;
                prev = p;
            }
            if (d) g.appendChild(sv("path", { d: d.trim(), fill: "none", stroke: funcs[idx].color, "stroke-width": 2, "stroke-linejoin": "round" }));
        });
        circles.forEach(function (c) {
            g.appendChild(sv("ellipse", { cx: fx(X(c.c[0])), cy: fx(Y(c.c[1])), rx: fx(c.r * xs), ry: fx(c.r * ysc), class: "aiw-shape" }));
        });
        lines.forEach(function (l) {
            var a = { class: "aiw-seg", x1: fx(X(l.a[0])), y1: fx(Y(l.a[1])), x2: fx(X(l.b[0])), y2: fx(Y(l.b[1])) };
            if (l.dashed) a["stroke-dasharray"] = "5 4";
            g.appendChild(sv("line", a));
        });
        svg.appendChild(g);
        lines.forEach(function (l) {
            if (l.label) svg.appendChild(sv("text", { x: fx(X((l.a[0] + l.b[0]) / 2) + 3), y: fx(Y((l.a[1] + l.b[1]) / 2) - 4), class: "aiw-flabel" }, l.label));
        });
        points.forEach(function (p) {
            if (!inside(p.x, xmin, xmax) || !inside(p.y, ymin, ymax)) return;
            svg.appendChild(sv("circle", { cx: fx(X(p.x)), cy: fx(Y(p.y)), r: 3.4, class: "aiw-dot" }));
            if (p.label) {
                var right = X(p.x) > GW - 70;
                svg.appendChild(sv("text", { x: fx(X(p.x) + (right ? -6 : 6)), y: fx(Y(p.y) - 6), "text-anchor": right ? "end" : "start", class: "aiw-flabel" }, p.label));
            }
        });
        fig.appendChild(svg);
        var legend = el("div", "aiw-fig-legend");
        funcs.forEach(function (fn) {
            var item = el("span", "aiw-fig-key");
            var sw = el("i", "aiw-fig-sw");
            sw.style.background = fn.color;
            item.appendChild(sw);
            item.appendChild(document.createTextNode(fn.label));
            legend.appendChild(item);
        });
        circles.forEach(function (c) {
            if (c.label) legend.appendChild(el("span", "aiw-fig-key", c.label));
        });
        if (legend.childNodes.length) fig.appendChild(legend);
        return fig;
    }

    function drawDiagram(spec) {
        var P = {}, names = [];
        var src = spec.points && typeof spec.points === "object" && !Array.isArray(spec.points) ? spec.points : null;
        if (!src) return null;
        Object.keys(src).slice(0, 20).forEach(function (k) {
            var p = pair(src[k]);
            if (p && /^[A-Za-z][A-Za-z0-9_']{0,5}$/.test(k)) { P[k] = p; names.push(k); }
        });
        if (names.length < 1) return null;
        function pt(ref) {
            if (typeof ref === "string") return P.hasOwnProperty(ref) ? P[ref] : null;
            return pair(ref);
        }
        var segs = (Array.isArray(spec.segments) ? spec.segments : []).slice(0, 30).map(function (s) {
            var a = Array.isArray(s) && pt(s[0]), b = Array.isArray(s) && pt(s[1]);
            return a && b ? [a, b] : null;
        }).filter(Boolean);
        var polys = (Array.isArray(spec.polygons) ? spec.polygons : []).slice(0, 6).map(function (poly) {
            if (!Array.isArray(poly) || poly.length < 3 || poly.length > 12) return null;
            var pts = poly.map(pt);
            return pts.every(Boolean) ? pts : null;
        }).filter(Boolean);
        var circs = (Array.isArray(spec.circles) ? spec.circles : []).slice(0, 5).map(function (c) {
            var ce = c && pt(c.center);
            return ce && isFinite(c.r) && c.r > 0 ? { c: ce, r: +c.r, label: plain(c.label) } : null;
        }).filter(Boolean);
        var rights = (Array.isArray(spec.right_angles) ? spec.right_angles : []).slice(0, 6).map(function (r) {
            if (!Array.isArray(r) || r.length !== 3) return null;
            var a = pt(r[0]), v = pt(r[1]), b = pt(r[2]);
            return a && v && b ? [a, v, b] : null;
        }).filter(Boolean);
        var angs = (Array.isArray(spec.angles) ? spec.angles : []).slice(0, 6).map(function (an) {
            var a = an && pt(an.from), v = an && pt(an.at), b = an && pt(an.to);
            return a && v && b ? { a: a, v: v, b: b, label: plain(an.label) } : null;
        }).filter(Boolean);
        var texts = (Array.isArray(spec.labels) ? spec.labels : []).slice(0, 12).map(function (l) {
            var at = l && pair(l.at);
            return at && l.text ? { at: at, text: plain(l.text) } : null;
        }).filter(Boolean);

        var minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
        function grow(x, y) { minX = Math.min(minX, x); maxX = Math.max(maxX, x); minY = Math.min(minY, y); maxY = Math.max(maxY, y); }
        names.forEach(function (n) { grow(P[n][0], P[n][1]); });
        circs.forEach(function (c) { grow(c.c[0] - c.r, c.c[1] - c.r); grow(c.c[0] + c.r, c.c[1] + c.r); });
        texts.forEach(function (t) { grow(t.at[0], t.at[1]); });
        var w = Math.max(maxX - minX, 1e-6), h = Math.max(maxY - minY, 1e-6);
        var W = 360, H = 270, pad = 34;
        var sc = Math.min((W - 2 * pad) / w, (H - 2 * pad) / h);
        var offX = (W - w * sc) / 2, offY = (H - h * sc) / 2;
        function X(v) { return offX + (v - minX) * sc; }
        function Y(v) { return H - (offY + (v - minY) * sc); }
        var cxs = 0, cys = 0;
        names.forEach(function (n) { cxs += X(P[n][0]); cys += Y(P[n][1]); });
        cxs /= names.length; cys /= names.length;

        var fig = figureShell("diagram", spec.title);
        var svg = sv("svg", { viewBox: "0 0 " + W + " " + H, class: "aiw-svg", role: "img", preserveAspectRatio: "xMidYMid meet" });
        svg.setAttribute("aria-label", plain(spec.title) || "Diagram");
        polys.forEach(function (pts) {
            svg.appendChild(sv("polygon", { points: pts.map(function (p) { return fx(X(p[0])) + "," + fx(Y(p[1])); }).join(" "), class: "aiw-poly" }));
        });
        circs.forEach(function (c) {
            svg.appendChild(sv("circle", { cx: fx(X(c.c[0])), cy: fx(Y(c.c[1])), r: fx(c.r * sc), class: "aiw-shape" }));
            if (c.label) svg.appendChild(sv("text", { x: fx(X(c.c[0])), y: fx(Y(c.c[1]) - c.r * sc - 5), "text-anchor": "middle", class: "aiw-flabel" }, c.label));
        });
        segs.forEach(function (s) {
            svg.appendChild(sv("line", { x1: fx(X(s[0][0])), y1: fx(Y(s[0][1])), x2: fx(X(s[1][0])), y2: fx(Y(s[1][1])), class: "aiw-seg" }));
        });
        function unit(from, to) {
            var dx = X(to[0]) - X(from[0]), dy = Y(to[1]) - Y(from[1]), d = Math.sqrt(dx * dx + dy * dy) || 1;
            return [dx / d, dy / d];
        }
        rights.forEach(function (r) {
            var u = unit(r[1], r[0]), v = unit(r[1], r[2]), s = 11, x0 = X(r[1][0]), y0 = Y(r[1][1]);
            var d = "M" + fx(x0 + u[0] * s) + " " + fx(y0 + u[1] * s) + " L" + fx(x0 + (u[0] + v[0]) * s) + " " + fx(y0 + (u[1] + v[1]) * s) +
                " L" + fx(x0 + v[0] * s) + " " + fx(y0 + v[1] * s);
            svg.appendChild(sv("path", { d: d, fill: "none", class: "aiw-mark" }));
        });
        angs.forEach(function (an) {
            var u = unit(an.v, an.a), v = unit(an.v, an.b), rr = 20, x0 = X(an.v[0]), y0 = Y(an.v[1]);
            var a1 = Math.atan2(u[1], u[0]), a2 = Math.atan2(v[1], v[0]);
            var diff = a2 - a1;
            while (diff > Math.PI) diff -= 2 * Math.PI;
            while (diff < -Math.PI) diff += 2 * Math.PI;
            var sweep = diff > 0 ? 1 : 0;
            var d = "M" + fx(x0 + u[0] * rr) + " " + fx(y0 + u[1] * rr) + " A" + rr + " " + rr + " 0 0 " + sweep + " " +
                fx(x0 + v[0] * rr) + " " + fx(y0 + v[1] * rr);
            svg.appendChild(sv("path", { d: d, fill: "none", class: "aiw-mark" }));
            if (an.label) {
                var am = a1 + diff / 2;
                svg.appendChild(sv("text", { x: fx(x0 + Math.cos(am) * (rr + 11)), y: fx(y0 + Math.sin(am) * (rr + 11) + 4), "text-anchor": "middle", class: "aiw-flabel" }, an.label));
            }
        });
        names.forEach(function (n) {
            var x = X(P[n][0]), y = Y(P[n][1]);
            svg.appendChild(sv("circle", { cx: fx(x), cy: fx(y), r: 3, class: "aiw-dot" }));
            var dx = x - cxs, dy = y - cys, d = Math.sqrt(dx * dx + dy * dy) || 1;
            svg.appendChild(sv("text", { x: fx(x + dx / d * 12), y: fx(y + dy / d * 12 + 4), "text-anchor": "middle", class: "aiw-plabel" }, n));
        });
        texts.forEach(function (t) {
            svg.appendChild(sv("text", { x: fx(X(t.at[0])), y: fx(Y(t.at[1]) + 4), "text-anchor": "middle", class: "aiw-flabel" }, t.text));
        });
        fig.appendChild(svg);
        return fig;
    }

    return {
        fillRich: fillRich, renderMath: renderMath, render: render, parseBlocks: parseBlocks,
        compile: compile, buildFigure: buildFigure, plain: plain, FORBIDDEN_TEX: FORBIDDEN_TEX
    };
});
