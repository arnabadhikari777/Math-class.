/* Student AI assistant widget. Identity comes from the server session; this file
   never sends a student id, name, email or result - only the message text, the
   conversation id it got back from the server and (optionally) a test id hint. */
(function () {
    "use strict";
    if (window.__aiWidgetLoaded) return;
    window.__aiWidgetLoaded = true;

    var API = "/api/v1/ai";
    var STORE_KEY = "aiw_conv";
    var conversationId = null;
    var activeDoubt = null; // the saved doubt this chat is about (null = normal chat)
    var lastText = "";
    var busy = false;
    var AI_KEY = "aiw_ai";
    var FS = !!window.AIW_FULLSCREEN; // true on /ai/fullscreen: the same widget, filling the whole screen
    var choices = [];
    var chosen = null;

    function csrf() {
        var m = document.querySelector('meta[name="csrf-token"]');
        return m ? m.getAttribute("content") : "";
    }
    function storeGet() {
        try {
            return sessionStorage.getItem(STORE_KEY);
        } catch (e) {
            return null;
        }
    }
    function storeSet(v) {
        try {
            if (v == null) sessionStorage.removeItem(STORE_KEY);
            else sessionStorage.setItem(STORE_KEY, String(v));
        } catch (e) {}
    }

    // The widget's own buttons use inline SVG, so they still show when the icon font could not be downloaded
    // (slow or blocked mobile data). Anything not listed here falls back to the Font Awesome class.
    var SVG_NS = "http://www.w3.org/2000/svg";
    var SVG = {
        robot: ["M7 8h10a3 3 0 0 1 3 3v6a3 3 0 0 1-3 3H7a3 3 0 0 1-3-3v-6a3 3 0 0 1 3-3z", "M12 8V5", "M2 13v3", "M22 13v3"],
        "clock-rotate-left": ["M3 12a9 9 0 1 0 3-6.7", "M3 4v5h5", "M12 7v5l3 2"],
        plus: ["M12 5v14", "M5 12h14"],
        minus: ["M5 12h14"],
        xmark: ["M6 6l12 12", "M18 6L6 18"],
        "arrow-left": ["M19 12H5", "M11 6l-6 6 6 6"],
        "chevron-up": ["M6 15l6-6 6 6"],
        pen: ["M4 20h4L19 9l-4-4L4 16v4z"],
        trash: ["M5 7h14", "M10 11v6", "M14 11v6", "M6 7l1 13h10l1-13", "M9 7V4h6v3"],
        "paper-plane": ["M22 2L11 13", "M22 2l-7 20-4-9-9-4 20-7z"],
        expand: ["M4 9V4h5", "M20 9V4h-5", "M4 15v5h5", "M20 15v5h-5"],
        compress: ["M9 4v5H4", "M15 4v5h5", "M9 20v-5H4", "M15 20v-5h5"],
        "comment-dots": ["M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z", "M8.5 12h.01", "M12 12h.01", "M15.5 12h.01"]
    };
    function icon(name) {
        var paths = SVG[name];
        if (!paths) {
            var i = document.createElement("i");
            i.className = "fa-solid fa-" + name;
            i.setAttribute("aria-hidden", "true");
            return i;
        }
        var svg = document.createElementNS(SVG_NS, "svg");
        svg.setAttribute("viewBox", "0 0 24 24");
        svg.setAttribute("width", "20");
        svg.setAttribute("height", "20");
        svg.setAttribute("fill", "none");
        svg.setAttribute("stroke", "currentColor");
        svg.setAttribute("stroke-width", name === "comment-dots" ? "2.4" : "2");
        svg.setAttribute("stroke-linecap", "round");
        svg.setAttribute("stroke-linejoin", "round");
        svg.setAttribute("aria-hidden", "true");
        svg.setAttribute("focusable", "false");
        svg.setAttribute("class", "aiw-svg");
        paths.forEach(function (d) {
            var path = document.createElementNS(SVG_NS, "path");
            path.setAttribute("d", d);
            svg.appendChild(path);
        });
        return svg;
    }
    function setIcon(btn, name) {
        while (btn.firstChild) btn.removeChild(btn.firstChild);
        btn.appendChild(icon(name));
    }

    function el(tag, cls, text) {
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text != null) n.textContent = text;
        return n;
    }

    // Safe mini-formatter: only textContent / createElement (no innerHTML => no XSS).
    // Supports: **bold**, `code`, LaTeX ($..$, $$..$$, \(..\), \[..\]) and | tables |.
    var INLINE_SRC = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|\$(?!\s)([^$\n]*?[^\s$])\$(?!\d)|\*\*(?=\S)([\s\S]+?)\*\*|`([^`\n]+)`/
        .source;

    function mathSpan(tex, display) {
        var s = el("span", "aiw-math" + (display ? " aiw-math-d" : ""), tex);
        s.setAttribute("data-tex", tex);
        return s;
    }

    function fillInline(node, text) {
        var re = new RegExp(INLINE_SRC, "g");
        var last = 0,
            m;
        while ((m = re.exec(text))) {
            if (m.index > last)
                node.appendChild(
                    document.createTextNode(text.slice(last, m.index))
                );
            if (m[1] != null) node.appendChild(mathSpan(m[1].trim(), true));
            else if (m[2] != null)
                node.appendChild(mathSpan(m[2].trim(), true));
            else if (m[3] != null)
                node.appendChild(mathSpan(m[3].trim(), false));
            else if (m[4] != null)
                node.appendChild(mathSpan(m[4].trim(), false));
            else if (m[5] != null) {
                var b = el("strong");
                fillInline(b, m[5]);
                node.appendChild(b);
            } else if (m[6] != null) node.appendChild(el("code", null, m[6]));
            last = re.lastIndex;
        }
        if (last < text.length)
            node.appendChild(document.createTextNode(text.slice(last)));
    }

    function isSep(line) {
        return (
            line.indexOf("|") !== -1 &&
            /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(line)
        );
    }
    // split a table row on "|" but never inside math / code
    function splitRow(line) {
        var keep = [];
        var s = line
            .trim()
            .replace(
                /\$\$[\s\S]+?\$\$|\\\([\s\S]+?\\\)|\$(?!\s)[^$\n]*?[^\s$]\$(?!\d)|`[^`\n]+`|\\\|/g,
                function (m) {
                    keep.push(m);
                    return "\u0001" + (keep.length - 1) + "\u0001";
                }
            );
        if (s.charAt(0) === "|") s = s.slice(1);
        if (s.charAt(s.length - 1) === "|") s = s.slice(0, -1);
        return s.split("|").map(function (c) {
            return c
                .replace(/\u0001(\d+)\u0001/g, function (_, n) {
                    return keep[+n] === "\\|" ? "|" : keep[+n];
                })
                .trim();
        });
    }

    function parseBlocks(text) {
        var lines = String(text).replace(/\r\n?/g, "\n").split("\n");
        var blocks = [],
            para = [],
            i = 0;
        function flush() {
            if (para.length) {
                blocks.push({ t: "p", lines: para });
                para = [];
            }
        }
        while (i < lines.length) {
            var line = lines[i],
                tr = line.trim();
            if (!tr) {
                flush();
                i++;
                continue;
            }
            // display math block: $$ ... $$  or  \[ ... \]  (one or many lines)
            var om = tr.match(/^(\$\$|\\\[)/);
            if (om) {
                var close = om[1] === "$$" ? "$$" : "\\]";
                var rest = tr.slice(om[1].length),
                    at = rest.indexOf(close);
                if (at !== -1) {
                    if (!rest.slice(at + close.length).trim()) {
                        flush();
                        blocks.push({
                            t: "math",
                            tex: rest.slice(0, at).trim()
                        });
                        i++;
                        continue;
                    }
                } else {
                    var buf = [rest],
                        j = i + 1,
                        found = false;
                    while (j < lines.length) {
                        var k = lines[j].indexOf(close);
                        if (k !== -1) {
                            buf.push(lines[j].slice(0, k));
                            found = true;
                            break;
                        }
                        buf.push(lines[j]);
                        j++;
                    }
                    if (found) {
                        flush();
                        blocks.push({
                            t: "math",
                            tex: buf.join("\n").trim()
                        });
                        i = j + 1;
                        continue;
                    }
                }
            }
            // table: header row + |---|---| separator row
            if (
                tr.indexOf("|") !== -1 &&
                i + 1 < lines.length &&
                isSep(lines[i + 1])
            ) {
                flush();
                var head = splitRow(line);
                var align = splitRow(lines[i + 1]).map(function (c) {
                    var l = c.charAt(0) === ":",
                        r = c.charAt(c.length - 1) === ":";
                    return l && r ? "center" : r ? "right" : l ? "left" : "";
                });
                var rows = [];
                i += 2;
                while (
                    i < lines.length &&
                    lines[i].trim() &&
                    lines[i].indexOf("|") !== -1
                ) {
                    rows.push(splitRow(lines[i]));
                    i++;
                }
                blocks.push({ t: "table", head: head, align: align, rows: rows });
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

    function fillRich(node, text) {
        parseBlocks(text).forEach(function (b) {
            if (b.t === "math") {
                var w = el("div", "aiw-mathblock aiw-tw");
                w.appendChild(mathSpan(b.tex, true));
                node.appendChild(w);
            } else if (b.t === "table") {
                node.appendChild(buildTable(b));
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

    // ---- KaTeX: loaded lazily (only when a message really contains math) ----
    var KATEX_BASE = "https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.16.9/";
    var katexP = null;
    function loadCss(href) {
        return new Promise(function (resolve) {
            if (document.querySelector('link[href*="katex"]')) {
                resolve();
                return;
            }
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
        katexP = Promise.all([
            loadCss(KATEX_BASE + "katex.min.css"),
            new Promise(function (resolve, reject) {
                var s = document.createElement("script");
                s.src = KATEX_BASE + "katex.min.js";
                s.async = true;
                s.onload = function () {
                    window.katex
                        ? resolve(window.katex)
                        : reject(new Error("katex missing"));
                };
                s.onerror = function () {
                    reject(new Error("katex load failed"));
                };
                document.head.appendChild(s);
            })
        ]).then(function (r) {
            return r[1];
        });
        katexP.catch(function () {
            katexP = null;
        });
        return katexP;
    }
    function renderMath(node) {
        var list = node.querySelectorAll(".aiw-math:not([data-r])");
        if (!list.length) return Promise.resolve();
        return ensureKatex()
            .then(function (k) {
                Array.prototype.forEach.call(list, function (s) {
                    var tex = s.getAttribute("data-tex") || "";
                    try {
                        s.textContent = "";
                        k.render(tex, s, {
                            displayMode: s.classList.contains("aiw-math-d"),
                            throwOnError: false,
                            strict: "ignore",
                            trust: false
                        });
                    } catch (e) {
                        s.textContent = tex;
                        s.classList.add("aiw-math-raw");
                    }
                    s.setAttribute("data-r", "1");
                });
            })
            .catch(function () {
                // offline / blocked: keep the raw LaTeX text, styled as code
                Array.prototype.forEach.call(list, function (s) {
                    s.classList.add("aiw-math-raw");
                    s.setAttribute("data-r", "1");
                });
            });
    }

    var fab = el("button", "aiw-fab");
    fab.appendChild(icon("comment-dots"));
    fab.type = "button";
    fab.setAttribute("aria-label", "Open AI assistant");
    fab.setAttribute("aria-expanded", "false");

    var panel = el("div", "aiw-panel");
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", "AI assistant");
    var head = el("div", "aiw-head");
    var ident = el("div", "aiw-id");
    var avatar = el("span", "aiw-avatar");
    avatar.appendChild(icon("robot"));
    var titles = el("div", "aiw-titles");
    var titleEl = el("strong", "aiw-title", "AI Assistant");
    var modelSel = el("select", "aiw-model");
    modelSel.setAttribute("aria-label", "Choose which AI answers");
    var subtitle = el("span", "aiw-sub", "Maths helper");
    titles.appendChild(titleEl);
    titles.appendChild(modelSel);
    titles.appendChild(subtitle);
    ident.appendChild(avatar);
    ident.appendChild(titles);
    var actions = el("div", "aiw-actions");
    function ibtn(name, label) {
        var b = el("button", "aiw-ib");
        b.type = "button";
        b.title = label;
        b.setAttribute("aria-label", label);
        b.appendChild(icon(name));
        return b;
    }
    var histBtn = ibtn("clock-rotate-left", "Chat history");
    var newBtn = ibtn("plus", "New chat");
    var minBtn = ibtn("minus", "Minimize");
    var closeBtn = ibtn("xmark", "Close");
    var fsBtn = ibtn(FS ? "compress" : "expand", FS ? "Exit full screen" : "Full screen");
    actions.appendChild(histBtn);
    actions.appendChild(newBtn);
    actions.appendChild(fsBtn);
    if (!FS) actions.appendChild(minBtn);
    if (!FS) actions.appendChild(closeBtn);
    head.appendChild(ident);
    head.appendChild(actions);
    var testBar = el(
        "div",
        "aiw-test",
        "A test is open: I can explain concepts but I won\u2019t solve its questions."
    );
    var doubtBar = el("div", "aiw-doubt");
    var doubtLbl = el("span", "aiw-doubt-l", "");
    var doubtBtn = el("button", null, "Choose a doubt");
    doubtBtn.type = "button";
    doubtBar.appendChild(doubtLbl);
    doubtBar.appendChild(doubtBtn);
    var offBar = el(
        "div",
        "aiw-test",
        "AI assistant is not set up yet. Please tell your teacher."
    );
    var log = el("div", "aiw-log");
    log.setAttribute("aria-live", "polite");
    var hist = el("div", "aiw-hist");
    hist.style.display = "none";
    var histSearch = el("input", "aiw-hsearch");
    histSearch.type = "search";
    histSearch.placeholder = "Search my chats";
    histSearch.maxLength = 80;
    histSearch.setAttribute("aria-label", "Search my chats");
    var histList = el("div", "aiw-hlist");
    var histSeq = 0;
    hist.appendChild(histSearch);
    hist.appendChild(histList);
    var form = el("form", "aiw-form");
    var input = el("textarea");
    input.rows = 1;
    input.maxLength = 2000;
    input.placeholder = "Ask a question…";
    input.setAttribute("aria-label", "Message");
    input.setAttribute("enterkeyhint", "send");
    var send = el("button", "aiw-send");
    send.type = "submit";
    send.setAttribute("aria-label", "Send message");
    send.appendChild(icon("paper-plane"));
    var mathBtn = el("button", "aiw-mathbtn", "\u03a3");
    mathBtn.type = "button";
    mathBtn.title = "Maths symbols and equations (Alt+M)";
    mathBtn.setAttribute("aria-label", "Open the equation editor");
    form.appendChild(input);
    form.appendChild(mathBtn);
    form.appendChild(send);
    mathBtn.addEventListener("mousedown", function (e) {
        e.preventDefault();
    });
    mathBtn.addEventListener("click", function () {
        if (window.AMCMath) window.AMCMath.openFor(input);
    });
    input.addEventListener("keydown", function (e) {
        if (e.altKey && !e.ctrlKey && (e.key === "m" || e.key === "M" || e.code === "KeyM")) {
            e.preventDefault();
            if (window.AMCMath) window.AMCMath.openFor(input);
        }
    });
    panel.appendChild(head);
    panel.appendChild(doubtBar);
    panel.appendChild(testBar);
    panel.appendChild(offBar);
    panel.appendChild(log);
    panel.appendChild(hist);
    panel.appendChild(form);
    document.body.appendChild(panel);
    document.body.appendChild(fab);

    function scrollDown() {
        log.scrollTop = log.scrollHeight;
    }
    function growInput() {
        input.style.height = "auto";
        input.style.height = Math.min(input.scrollHeight, 112) + "px";
    }
    input.addEventListener("input", growInput);
    // tap any equation in the conversation to edit it and add the result to your message
    log.addEventListener("click", function (e) {
        var m = e.target.closest ? e.target.closest(".aiw-math") : null;
        if (!m || !window.AMCMath || !window.AMCMathLib) return;
        var tex = m.getAttribute("data-tex");
        if (!tex) return;
        window.AMCMath.open({
            tex: tex,
            display: m.classList.contains("aiw-math-d"),
            title: "Use this equation",
            insertLabel: "Add to message",
            onInsert: function (t, d) {
                var w = window.AMCMathLib.wrapEquation(t, d);
                var pos = input.selectionStart == null ? input.value.length : input.selectionStart;
                input.value = (input.value.slice(0, pos) + w + input.value.slice(input.selectionEnd || pos)).slice(0, input.maxLength);
                input.focus();
                input.dispatchEvent(new Event("input", { bubbles: true }));
            }
        });
    });
    // ---- typewriter: reveals an already-rendered message grapheme by grapheme ----
    var activeTw = null;
    function finishTyping() {
        if (activeTw) activeTw.finish();
    }
    function typewrite(root, msgEl) {
        finishTyping();
        if (
            window.matchMedia &&
            window.matchMedia("(prefers-reduced-motion: reduce)").matches
        )
            return null;
        var seg = null;
        try {
            if (window.Intl && Intl.Segmenter)
                seg = new Intl.Segmenter(undefined, { granularity: "grapheme" });
        } catch (e) {}
        function pieces(str) {
            // grapheme-safe split, so Bengali conjuncts never appear half-drawn
            if (seg)
                return Array.from(seg.segment(str), function (x) {
                    return x.segment;
                });
            return Array.from(str);
        }
        function chainOf(n) {
            var c = [];
            for (var p = n.parentNode; p && p !== root; p = p.parentNode) {
                if (
                    p.tagName === "P" ||
                    p.tagName === "TR" ||
                    p.tagName === "TABLE" ||
                    (p.classList && p.classList.contains("aiw-tw"))
                )
                    c.push(p);
            }
            return c;
        }
        var steps = [],
            total = 0;
        (function walk(n) {
            Array.prototype.forEach.call(n.childNodes, function (c) {
                if (c.nodeType === 3) {
                    if (!c.nodeValue) return;
                    var g = pieces(c.nodeValue);
                    steps.push({ n: c, g: g, p: 0, ch: chainOf(c) });
                    total += g.length;
                } else if (c.nodeType === 1) {
                    if (c.classList.contains("aiw-math") || c.tagName === "BR") {
                        var w = c.tagName === "BR" ? 1 : 4;
                        steps.push({ u: c, w: w, ch: chainOf(c) });
                        total += w;
                    } else walk(c);
                }
            });
        })(root);
        if (!steps.length) return null;

        // hide everything, then uncover it as the "typing" reaches it
        var hideSel = "p, tr, table, .aiw-tw";
        Array.prototype.forEach.call(root.querySelectorAll(hideSel), function (e) {
            e.style.display = "none";
        });
        steps.forEach(function (s) {
            if (s.u) s.u.style.display = "none";
            else s.n.nodeValue = "";
        });

        var caret = el("span", "aiw-caret");
        var cps = Math.max(80, Math.min(420, total / 3.2));
        var idx = 0,
            consumed = 0,
            t0 = null,
            raf = 0,
            finished = false,
            lastStep = null;
        var api = { finish: finish };

        function uncover(s) {
            for (var i = s.ch.length - 1; i >= 0; i--) {
                if (s.ch[i].style.display === "none") {
                    s.ch[i].style.display = "";
                    s.ch[i].classList.add("aiw-in");
                }
            }
        }
        function finish() {
            if (finished) return;
            finished = true;
            cancelAnimationFrame(raf);
            steps.forEach(function (s) {
                if (s.u) s.u.style.display = "";
                else s.n.nodeValue = s.g.join("");
            });
            Array.prototype.forEach.call(
                root.querySelectorAll(hideSel),
                function (e) {
                    e.style.display = "";
                }
            );
            if (caret.parentNode) caret.parentNode.removeChild(caret);
            if (msgEl) msgEl.classList.remove("aiw-streaming");
            if (activeTw === api) activeTw = null;
            scrollDown();
        }
        function frame(ts) {
            if (finished) return;
            if (t0 === null) t0 = ts;
            var stick = log.scrollHeight - log.scrollTop - log.clientHeight < 70;
            var target = Math.floor(((ts - t0) / 1000) * cps) + 1;
            while (consumed < target && idx < steps.length) {
                var s = steps[idx];
                uncover(s);
                if (s.u) {
                    s.u.style.display = "";
                    if (s.u.classList.contains("aiw-math"))
                        s.u.classList.add("aiw-pop");
                    consumed += s.w;
                    idx++;
                } else {
                    var take = Math.min(target - consumed, s.g.length - s.p);
                    s.n.nodeValue += s.g.slice(s.p, s.p + take).join("");
                    s.p += take;
                    consumed += take;
                    if (s.p >= s.g.length) idx++;
                }
                lastStep = s;
            }
            var ref = lastStep && (lastStep.u || lastStep.n);
            if (ref && ref.parentNode)
                ref.parentNode.insertBefore(caret, ref.nextSibling);
            if (stick) scrollDown();
            if (idx >= steps.length) {
                finish();
                return;
            }
            raf = requestAnimationFrame(frame);
        }
        activeTw = api;
        raf = requestAnimationFrame(frame);
        return api;
    }

    function addMsg(role, text, by, note, animate) {
        var isUser = role === "user";
        var m = el("div", "aiw-msg " + (isUser ? "aiw-user" : "aiw-bot"));
        var body = el("div", "aiw-body");
        fillRich(body, text);
        m.appendChild(body);
        if (!isUser && by && by.label)
            m.appendChild(el("div", "aiw-by", by.label));
        if (note) m.appendChild(el("div", "aiw-by", note));
        var typed = !!animate && !isUser;
        if (typed) m.classList.add("aiw-pending");
        log.appendChild(m);
        scrollDown();
        renderMath(body).then(function () {
            if (typed) {
                m.classList.remove("aiw-pending");
                if (m.parentNode) {
                    m.classList.add("aiw-streaming");
                    var tw = typewrite(body, m);
                    if (tw) m.addEventListener("click", tw.finish);
                    else m.classList.remove("aiw-streaming");
                }
            }
            scrollDown();
        });
        return m;
    }
    function labelOf(id) {
        for (var i = 0; i < choices.length; i++)
            if (choices[i].id === id) return choices[i].label;
        return "";
    }
    function renderPicker() {
        modelSel.textContent = "";
        if (choices.length < 2) {
            modelSel.style.display = "none";
            subtitle.style.display = "";
            subtitle.textContent = choices.length ? choices[0].label : "Maths helper";
            return;
        }
        subtitle.style.display = "none";
        modelSel.style.display = "";
        choices.forEach(function (c) {
            var o = el("option", null, c.label);
            o.value = c.id;
            modelSel.appendChild(o);
        });
        modelSel.value = chosen;
    }
    modelSel.addEventListener("change", function () {
        chosen = modelSel.value;
        try {
            sessionStorage.setItem(AI_KEY, chosen);
        } catch (e) {}
    });
    var defaultChoice = null;
    function setChoices(list) {
        choices = list || [];
        var saved = null;
        try {
            saved = sessionStorage.getItem(AI_KEY);
        } catch (e) {}
        var ids = choices.map(function (c) {
            return c.id;
        });
        chosen =
            ids.indexOf(chosen) !== -1
                ? chosen
                : ids.indexOf(saved) !== -1
                  ? saved
                  : ids.indexOf(defaultChoice) !== -1
                    ? defaultChoice
                    : ids[0] || null;
        renderPicker();
    }
    function clearErr() {
        var e = log.querySelector(".aiw-err");
        if (e) e.remove();
    }
    function showErr(text, retry) {
        clearErr();
        var e = el("div", "aiw-msg aiw-err", text);
        if (retry) {
            var b = el("button", null, "Retry");
            b.type = "button";
            b.addEventListener("click", function () {
                clearErr();
                submit(lastText, true);
            });
            e.appendChild(b);
        }
        log.appendChild(e);
        scrollDown();
    }
    function setBusy(v) {
        busy = v;
        send.disabled = v || aiOff;
        input.disabled = v || aiOff;
    }

    function api(path, opts) {
        opts = opts || {};
        opts.credentials = "same-origin";
        opts.headers = Object.assign(
            { "Content-Type": "application/json", "X-CSRFToken": csrf() },
            opts.headers || {}
        );
        return fetch(API + path, opts).then(function (r) {
            return r
                .json()
                .catch(function () {
                    return null;
                })
                .then(function (j) {
                    return { status: r.status, body: j };
                });
        });
    }
    function errText(res) {
        var e = res.body && res.body.error;
        return e && e.message
            ? e.message
            : res.status === 400
              ? "Please refresh the page and try again."
              : "Something went wrong. Please try again.";
    }

    function loadHistory() {
        var saved = storeGet();
        if (!saved) {
            greet();
            return;
        }
        api("/conversations/" + encodeURIComponent(saved) + "/messages")
            .then(function (res) {
                if (res.status === 200 && res.body && res.body.ok) {
                    conversationId = parseInt(saved, 10);
                    res.body.data.forEach(function (m) {
                        addMsg(m.role, m.content, m.answered_by);
                    });
                    if (!res.body.data.length) greet();
                } else {
                    storeSet(null);
                    greet();
                }
            })
            .catch(function () {
                greet();
            });
    }
    function greet() {
        addMsg(
            "assistant",
            "Hi! Ask me about any maths concept, a mistake you made, or what to revise.",
            null,
            null,
            true
        );
    }

    var aiOff = false;
    function setOff(v) {
        aiOff = v;
        offBar.classList.toggle("on", v);
        send.disabled = v || busy;
        input.disabled = v || busy;
        input.placeholder = v
            ? "AI is not available right now"
            : "Ask a question…";
    }
    function refreshStatus() {
        api("/status")
            .then(function (res) {
                if (res.status !== 200 || !res.body || !res.body.ok) return;
                testBar.classList.toggle("on", !!res.body.data.test_mode);
                defaultChoice = res.body.data.default_choice || null;
                setChoices(res.body.data.choices);
                setOff(
                    !res.body.data.enabled || !!res.body.data.viewing_as_teacher
                );
            })
            .catch(function () {});
    }

    function testHint() {
        var m = location.pathname.match(/\/test\/(\d+)/);
        return m ? parseInt(m[1], 10) : null;
    }

    // ---- saved doubts: pick one, or let the student choose when the AI cannot tell which ----
    function setDoubt(d) {
        activeDoubt = d && d.id ? d : null;
        doubtLbl.textContent = activeDoubt
            ? "Doubt #" + activeDoubt.id + (activeDoubt.subject ? " \u00b7 " + activeDoubt.subject : "")
            : "No doubt selected";
        doubtBtn.textContent = activeDoubt ? "Change" : "Choose a doubt";
    }
    setDoubt(null);
    function fmtDate(v) {
        var d = new Date(v);
        return isNaN(d) ? "" : d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
    }
    function renderDoubtChoices(list, container, onPick) {
        list.forEach(function (c) {
            var b = el("button", "aiw-dc");
            b.type = "button";
            b.appendChild(el("b", null, c.subject + (c.topic ? " \u00b7 " + c.topic : c.chapter ? " \u00b7 " + c.chapter : "")));
            b.appendChild(el("span", null, c.preview || ""));
            b.appendChild(el("small", null, fmtDate(c.created_at)));
            b.addEventListener("click", function () { onPick(c); });
            container.appendChild(b);
        });
    }
    function loadDoubtHistory(d) {
        // each doubt has its OWN conversation; the server returns only that one
        return api("/doubts/" + encodeURIComponent(d.id) + "/messages").then(function (res) {
            if (!(res.status === 200 && res.body && res.body.ok)) return false;
            finishTyping();
            setDoubt(d);
            conversationId = res.body.data.conversation_id || null;
            storeSet(conversationId);
            log.textContent = "";
            showHistory(false);
            var msgs = res.body.data.messages || [];
            msgs.forEach(function (m) { addMsg(m.role, m.content, m.answered_by); });
            if (!msgs.length) {
                var m = el("div", "aiw-msg aiw-bot");
                var body = el("div", "aiw-body", "Doubt #" + d.id + " is selected. I can solve it step by step.");
                m.appendChild(body);
                var go = el("button", "aiw-dc aiw-go", "Solve this doubt");
                go.type = "button";
                go.addEventListener("click", function () { submit("Please solve this doubt step by step.", false); });
                m.appendChild(go);
                log.appendChild(m);
            }
            scrollDown();
            return true;
        });
    }
    function showDoubtPicker() {
        showHistory(true);
        hist.textContent = "";
        hist.appendChild(el("div", "aiw-hist-t", "Which doubt do you want help with?"));
        api("/doubts").then(function (res) {
            var list = res.status === 200 && res.body && res.body.ok ? res.body.data : [];
            if (!list.length) {
                hist.appendChild(el("div", "aiw-hist-empty", "You have no saved doubts yet. Use \u201cAsk a Doubt\u201d to add one."));
                return;
            }
            renderDoubtChoices(list, hist, function (c) { loadDoubtHistory(c); });
        }).catch(function () {
            hist.appendChild(el("div", "aiw-hist-empty", "No connection. Check your internet."));
        });
    }
    function showChoiceInChat(list, text) {
        var m = el("div", "aiw-msg aiw-bot");
        m.appendChild(el("div", "aiw-body", "Which doubt do you want me to solve?"));
        var wrap = el("div", "aiw-dcs");
        renderDoubtChoices(list, wrap, function (c) {
            m.remove();
            setDoubt(c);
            submit(text, true);
        });
        m.appendChild(wrap);
        log.appendChild(m);
        scrollDown();
    }
    doubtBtn.addEventListener("click", function () {
        if (busy) return;
        histOpen ? showHistory(false) : showDoubtPicker();
    });
    window.AMCAI = {
        openDoubt: function (id) {
            open();
            loadDoubtHistory({ id: id, subject: "" }).then(function (ok) {
                if (!ok) showErr("That doubt could not be opened.", false);
            });
        }
    };

    function submit(text, isRetry) {
        if (busy) return;
        text = (text || "").trim();
        if (!text) return;
        lastText = text;
        finishTyping();
        if (!isRetry) {
            addMsg("user", text);
            input.value = "";
            growInput();
        }
        setBusy(true);
        var typing = el("div", "aiw-typing", "Thinking…");
        log.appendChild(typing);
        scrollDown();
        var payload = { message: text };
        var requested = chosen;
        if (chosen) payload.ai = chosen;
        if (activeDoubt) payload.doubt_id = activeDoubt.id;
        if (conversationId) payload.conversation_id = conversationId;
        else {
            var h = testHint();
            if (h) payload.test_id = h;
        }
        api("/chat", { method: "POST", body: JSON.stringify(payload) })
            .then(function (res) {
                typing.remove();
                setBusy(false);
                if (res.status === 200 && res.body && res.body.ok && res.body.data.needs_choice) {
                    showChoiceInChat(res.body.data.candidates || [], text);
                } else if (res.status === 200 && res.body && res.body.ok) {
                    conversationId = res.body.data.conversation_id;
                    storeSet(conversationId);
                    if (res.body.data.doubt) setDoubt(res.body.data.doubt);
                    testBar.classList.toggle("on", !!res.body.data.test_mode);
                    var note =
                        res.body.data.fallback &&
                        requested &&
                        labelOf(requested)
                            ? labelOf(requested) +
                              " could not answer, so this answer is from " +
                              (res.body.data.message.answered_by
                                  ? res.body.data.message.answered_by.label
                                  : "another AI") +
                              "."
                            : null;
                    addMsg(
                        "assistant",
                        res.body.data.message.content,
                        res.body.data.message.answered_by,
                        note,
                        true
                    );
                    input.focus();
                } else if (res.status === 404 && conversationId) {
                    conversationId = null;
                    storeSet(null);
                    showErr(
                        "That chat is no longer available. Tap Retry to start a new one.",
                        true
                    );
                } else {
                    var code =
                        res.body && res.body.error && res.body.error.code;
                    if (code === "ai_not_configured") setOff(true);
                    var noRetry = [
                        "forbidden",
                        "rate_limited",
                        "too_large",
                        "ai_not_configured",
                        "conversation_full",
                        "invalid_param"
                    ];
                    showErr(errText(res), noRetry.indexOf(code) === -1);
                }
            })
            .catch(function () {
                typing.remove();
                setBusy(false);
                showErr("No connection. Check your internet and retry.", true);
            });
    }

    // ---- My chat history: every past chat of THIS student (server checks ownership) ----
    var histOpen = false;
    function showHistory(v) {
        histOpen = v;
        hist.style.display = v ? "flex" : "none";
        log.style.display = v ? "none" : "";
        form.style.display = v ? "none" : "";
        setIcon(histBtn, v ? "arrow-left" : "clock-rotate-left");
        histBtn.setAttribute("aria-label", v ? "Back to chat" : "Chat history");
        histBtn.title = v ? "Back to chat" : "Chat history";
    }
    function openConversation(id) {
        api("/conversations/" + encodeURIComponent(id) + "/messages")
            .then(function (res) {
                if (res.status === 200 && res.body && res.body.ok) {
                    finishTyping();
                    conversationId = id;
                    storeSet(id);
                    log.textContent = "";
                    res.body.data.forEach(function (m) {
                        addMsg(m.role, m.content, m.answered_by);
                    });
                    showHistory(false);
                    scrollDown();
                } else {
                    histMsg("Could not open that chat. Please try again.");
                }
            })
            .catch(function () {
                histMsg("No connection. Check your internet.");
            });
    }
    function histMsg(text) {
        var n = el("div", "aiw-hist-empty", text);
        histList.appendChild(n);
        return n;
    }
    function askConfirm(opts) {
        return window.AMC && window.AMC.confirm
            ? window.AMC.confirm(opts)
            : Promise.resolve(window.confirm(opts.message));
    }
    function notify(kind, text) {
        if (window.AMC && window.AMC.toast) window.AMC.toast(kind, text);
        else histMsg(text);
    }
    function startNewChat() {
        finishTyping();
        conversationId = null;
        storeSet(null);
        setDoubt(null);
        log.textContent = "";
        greet();
    }
    function renameChat(c, row, titleEl) {
        var field = el("input", "aiw-rename");
        field.type = "text";
        field.maxLength = 80;
        field.value = c.title || "";
        field.setAttribute("aria-label", "Chat name");
        titleEl.replaceWith(field);
        field.focus();
        field.select();
        var done = false;
        function finish(save) {
            if (done) return;
            done = true;
            var name = field.value.replace(/\s+/g, " ").trim();
            if (!save || !name || name === c.title) {
                field.replaceWith(titleEl);
                return;
            }
            api("/conversations/" + c.id + "/rename", { method: "POST", body: JSON.stringify({ title: name }) }).then(function (res) {
                if (res.status === 200 && res.body && res.body.ok) {
                    c.title = res.body.data.title;
                    titleEl.textContent = c.title;
                } else notify("error", errText(res));
                field.replaceWith(titleEl);
            });
        }
        field.addEventListener("keydown", function (e) {
            if (e.key === "Enter") {
                e.preventDefault();
                finish(true);
            } else if (e.key === "Escape") {
                e.stopPropagation();
                finish(false);
            }
        });
        field.addEventListener("blur", function () {
            finish(true);
        });
    }
    function deleteChat(c, row) {
        askConfirm({
            title: "Delete this chat?",
            message: "It will be removed from your history and the AI will no longer use it.",
            confirmText: "Delete",
            danger: true
        }).then(function (yes) {
            if (!yes) return;
            api("/conversations/" + c.id + "/delete", { method: "POST", body: "{}" }).then(function (res) {
                if (res.status === 200 && res.body && res.body.ok) {
                    row.remove();
                    if (c.id === conversationId) startNewChat();
                    if (!histList.querySelector(".aiw-hrow")) histMsg("No chats yet. Ask your first question!");
                } else notify("error", errText(res));
            });
        });
    }
    function histRow(c) {
        var row = el("div", "aiw-hrow" + (c.id === conversationId ? " on" : ""));
        var main = el("button", "aiw-hist-item");
        main.type = "button";
        var title = el("span", "aiw-hist-title", c.title || "(untitled)");
        main.appendChild(title);
        main.appendChild(el("small", null, (c.updated_at || c.created_at || "").slice(0, 16)));
        main.addEventListener("click", function () {
            if (!busy) openConversation(c.id);
        });
        var rn = ibtn("pen", "Rename chat");
        rn.classList.add("aiw-rowbtn");
        rn.addEventListener("click", function () {
            renameChat(c, row, row.querySelector(".aiw-hist-title") || title);
        });
        row.appendChild(main);
        row.appendChild(rn);
        if (!c.doubt_id) {
            var dl = ibtn("trash", "Delete chat");
            dl.classList.add("aiw-rowbtn", "danger");
            dl.addEventListener("click", function () {
                deleteChat(c, row);
            });
            row.appendChild(dl);
        }
        return row;
    }
    function loadHistoryList(page) {
        if (page === 1) histList.textContent = "";
        var old = histList.querySelector(".aiw-hist-more");
        if (old) old.remove();
        var q = histSearch.value.trim();
        var seq = ++histSeq;
        api("/conversations?page=" + page + "&per_page=20" + (q ? "&q=" + encodeURIComponent(q) : ""))
            .then(function (res) {
                if (seq !== histSeq) return;
                if (!(res.status === 200 && res.body && res.body.ok)) {
                    histMsg("Could not load your chats.");
                    return;
                }
                var list = res.body.data || [],
                    meta = res.body.meta || {};
                if (page === 1 && !list.length) {
                    histMsg(q ? "No chats match \u201c" + q + "\u201d." : "No chats yet. Ask your first question!");
                    return;
                }
                list.forEach(function (c) {
                    histList.appendChild(histRow(c));
                });
                if (meta.page && meta.pages && meta.page < meta.pages) {
                    var more = el("button", "aiw-hist-more", "Show older chats");
                    more.type = "button";
                    more.addEventListener("click", function () {
                        loadHistoryList(meta.page + 1);
                    });
                    histList.appendChild(more);
                }
            })
            .catch(function () {
                if (seq === histSeq) histMsg("No connection. Check your internet.");
            });
    }
    var searchTimer = null;
    histSearch.addEventListener("input", function () {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(function () {
            loadHistoryList(1);
        }, 250);
    });
    histBtn.addEventListener("click", function () {
        if (histOpen) {
            showHistory(false);
            return;
        }
        showHistory(true);
        histSearch.value = "";
        loadHistoryList(1);
    });

    var loaded = false;

    // The chat floats above the page: the page keeps scrolling normally (no overflow lock). While the
    // panel is open the body gets extra bottom padding equal to the panel height, so the last part of
    // the dashboard can always be scrolled up above the chat instead of being covered by it.
    function reserveSpace() {
        var open = panel.classList.contains("open");
        document.body.classList.toggle("aiw-open", open);
        if (open) {
            document.body.style.setProperty(
                "--aiw-pad",
                panel.offsetHeight + 24 + "px"
            );
        } else {
            document.body.style.removeProperty("--aiw-pad");
        }
    }
    function setMinimized(on) {
        panel.classList.toggle("min", !!on);
        minBtn.setAttribute("aria-label", on ? "Restore" : "Minimize");
        setIcon(minBtn, on ? "chevron-up" : "minus");
        reserveSpace();
        if (!on) {
            log.scrollTop = log.scrollHeight;
            input.focus();
        }
    }
    function open() {
        syncViewport();
        panel.classList.add("open");
        setMinimized(false);
        fab.setAttribute("aria-expanded", "true");
        if (!loaded) {
            loaded = true;
            loadHistory();
        }
        refreshStatus();
        reserveSpace();
        setTimeout(function () {
            input.focus();
        }, 50);
    }
    function close() {
        finishTyping();
        panel.classList.remove("open");
        panel.classList.remove("min");
        fab.setAttribute("aria-expanded", "false");
        reserveSpace();
        fab.focus();
    }
    minBtn.addEventListener("click", function () {
        setMinimized(!panel.classList.contains("min"));
    });
    head.addEventListener("click", function (e) {
        // tapping the bar of a minimized chat restores it
        if (panel.classList.contains("min") && e.target.closest && e.target.closest(".aiw-id")) {
            setMinimized(false);
        }
    });
    // soft keyboard: keep the whole panel (and the input) inside the part of the screen that is still visible
    function syncViewport() {
        var vv = window.visualViewport;
        if (!vv) return;
        var kb = Math.max(0, window.innerHeight - vv.height - vv.offsetTop);
        panel.style.setProperty("--aiw-kb", Math.round(kb) + "px");
        panel.style.setProperty("--aiw-vh", Math.round(vv.height) + "px");
        if (panel.classList.contains("open") && kb > 0) scrollDown();
    }
    if (window.visualViewport) {
        window.visualViewport.addEventListener("resize", syncViewport);
        window.visualViewport.addEventListener("scroll", syncViewport);
    }
    window.addEventListener("resize", function () {
        syncViewport();
        if (panel.classList.contains("open")) reserveSpace();
    });
    fab.addEventListener("click", function () {
        panel.classList.contains("open") ? close() : open();
    });
    closeBtn.addEventListener("click", close);
    newBtn.addEventListener("click", function () {
        if (busy) return;
        startNewChat();
        showHistory(false);
        input.focus();
    });
    form.addEventListener("submit", function (e) {
        e.preventDefault();
        submit(input.value, false);
    });
    input.addEventListener("keydown", function (e) {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            submit(input.value, false);
        }
        if (e.key !== "Escape") e.stopPropagation(); // keep keystrokes away from the page, but let Esc close the chat
    });
    document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && panel.classList.contains("open")) close();
    });
    // ---- full screen: same conversation, same AI, same history (state lives in sessionStorage + the server) ----
    function backTarget() {
        try {
            var b = new URLSearchParams(window.location.search).get("back");
            if (b && b.charAt(0) === "/" && b.charAt(1) !== "/") return b;
        } catch (e) {}
        return "/dashboard";
    }
    if (FS) {
        panel.classList.add("fs");
        document.documentElement.classList.add("aiw-fs-on");
        fsBtn.addEventListener("click", function () {
            if (busy) return; // never abandon a reply that is still being written
            window.location.href = backTarget();
        });
        open();
    } else {
        fsBtn.addEventListener("click", function () {
            if (busy) return;
            var q = [];
            if (conversationId) q.push("c=" + encodeURIComponent(conversationId));
            if (chosen) q.push("m=" + encodeURIComponent(chosen));
            q.push("back=" + encodeURIComponent(window.location.pathname + window.location.search));
            window.location.href = "/ai/fullscreen?" + q.join("&");
        });
        // during a test the assistant must stay in the exam page: no full-screen button there
        if (typeof testHint === "function" && testHint()) fsBtn.style.display = "none";
    }
})();
