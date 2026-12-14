/* Equation editor: symbol toolbar, fraction + matrix builders, live KaTeX preview, insert / edit.
   Works on phones (bottom sheet, big tap targets, horizontal tab strip) and with a physical keyboard
   (Alt+M opens it from a text box; Ctrl+Enter inserts; Esc closes; Alt+Left/Right switch tabs).
   Equations are saved in the message as plain LaTeX: $...$ inline or $$...$$ display. */
(function () {
    "use strict";
    var L = window.AMCMathLib;
    if (!L) return;
    var BASE = "https://cdnjs.cloudflare.com/ajax/libs/KaTeX/0.16.9/";
    var katexP = null;

    function ensureKatex() {
        if (window.katex) return Promise.resolve(window.katex);
        if (katexP) return katexP;
        katexP = new Promise(function (resolve, reject) {
            if (!document.querySelector('link[href*="katex"]')) {
                var l = document.createElement("link");
                l.rel = "stylesheet";
                l.href = BASE + "katex.min.css";
                document.head.appendChild(l);
            }
            var s = document.createElement("script");
            s.src = BASE + "katex.min.js";
            s.async = true;
            s.onload = function () { window.katex ? resolve(window.katex) : reject(new Error("katex")); };
            s.onerror = function () { reject(new Error("katex load failed")); };
            document.head.appendChild(s);
        });
        katexP.catch(function () { katexP = null; });
        return katexP;
    }
    function el(tag, cls, text) {
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text != null) n.textContent = text;
        return n;
    }
    function renderInto(node, tex, display, strict) {
        return ensureKatex().then(function (k) {
            node.textContent = "";
            k.render(tex, node, { displayMode: !!display, throwOnError: !!strict, strict: "ignore", trust: false });
            return "";
        }).catch(function (e) {
            if (strict && e && e.name === "ParseError") return String(e.message || "Check the equation.").replace(/^KaTeX parse error:\s*/, "");
            node.textContent = tex;           // offline: show the raw LaTeX
            return "";
        });
    }

    var openState = null;

    function close() {
        if (!openState) return;
        var s = openState;
        openState = null;
        document.removeEventListener("keydown", s.onKey, true);
        s.root.parentNode && s.root.parentNode.removeChild(s.root);
        document.documentElement.classList.remove("amc-mp-lock");
        if (s.returnFocus && s.returnFocus.focus) { try { s.returnFocus.focus(); } catch (e) {} }
    }

    /* open({tex, display, onInsert(tex, display), title, insertLabel}) */
    function open(opts) {
        close();
        opts = opts || {};
        var returnFocus = document.activeElement;
        var root = el("div", "amc-mp");
        var back = el("div", "amc-mp-back");
        var sheet = el("div", "amc-mp-sheet");
        sheet.setAttribute("role", "dialog");
        sheet.setAttribute("aria-modal", "true");
        sheet.setAttribute("aria-label", "Equation editor");
        root.appendChild(back);
        root.appendChild(sheet);

        var head = el("div", "amc-mp-head");
        head.appendChild(el("strong", null, opts.title || "Equation editor"));
        var x = el("button", "amc-mp-x", "\u00d7");
        x.type = "button";
        x.setAttribute("aria-label", "Close equation editor");
        head.appendChild(x);

        var preview = el("div", "amc-mp-preview");
        preview.setAttribute("aria-live", "polite");
        var err = el("div", "amc-mp-err");
        err.setAttribute("role", "alert");

        var field = el("textarea", "amc-mp-tex");
        field.rows = 2;
        field.setAttribute("aria-label", "LaTeX of the equation");
        field.setAttribute("autocapitalize", "off");
        field.setAttribute("autocomplete", "off");
        field.setAttribute("autocorrect", "off");
        field.setAttribute("spellcheck", "false");
        field.placeholder = "Build with the buttons below, or type LaTeX like \\frac{1}{2}";
        field.maxLength = L.MAX_TEX + 50;
        field.value = opts.tex || "";

        var tabs = el("div", "amc-mp-tabs");
        tabs.setAttribute("role", "tablist");
        var panel = el("div", "amc-mp-panel");
        panel.setAttribute("role", "tabpanel");

        var foot = el("div", "amc-mp-foot");
        var dispLbl = el("label", "amc-mp-disp");
        var disp = el("input");
        disp.type = "checkbox";
        disp.checked = !!opts.display;
        dispLbl.appendChild(disp);
        dispLbl.appendChild(document.createTextNode(" Show on its own line"));
        var cancel = el("button", "amc-mp-btn", "Cancel");
        cancel.type = "button";
        var ok = el("button", "amc-mp-btn amc-mp-primary", opts.insertLabel || "Insert");
        ok.type = "button";
        foot.appendChild(dispLbl);
        foot.appendChild(cancel);
        foot.appendChild(ok);

        sheet.appendChild(head);
        sheet.appendChild(preview);
        sheet.appendChild(err);
        sheet.appendChild(field);
        sheet.appendChild(tabs);
        sheet.appendChild(panel);
        sheet.appendChild(foot);
        document.body.appendChild(root);
        document.documentElement.classList.add("amc-mp-lock");

        var tabEls = [], active = 0, previewTimer = null, lastErr = "";

        function updatePreview() {
            var tex = field.value;
            var msg = L.validate(tex);
            if (msg) {
                err.textContent = tex.trim() ? msg : "";
                preview.textContent = "";
                preview.classList.add("empty");
                lastErr = msg;
                ok.disabled = true;
                return;
            }
            preview.classList.remove("empty");
            renderInto(preview, tex, disp.checked, true).then(function (perr) {
                if (field.value !== tex) return;      // an older render finished late
                err.textContent = perr;
                lastErr = perr;
                ok.disabled = !!perr;
            });
        }
        function schedulePreview() {
            clearTimeout(previewTimer);
            previewTimer = setTimeout(updatePreview, 120);
        }
        function put(template) {
            var r = L.applyTemplate(field.value, field.selectionStart, field.selectionEnd, template);
            field.value = r.text;
            field.focus();
            field.setSelectionRange(r.caret, r.caret);
            schedulePreview();
        }

        function symbolButton(item) {
            var b = el("button", "amc-mp-sym");
            b.type = "button";
            b.title = item[2];
            b.setAttribute("aria-label", item[2]);
            b.addEventListener("mousedown", function (e) { e.preventDefault(); });   // keep the text box focused
            b.addEventListener("click", function () { put(item[1]); });
            ensureKatex().then(function (k) {
                try { k.render(item[0], b, { throwOnError: false, strict: "ignore", trust: false }); }
                catch (e) { b.textContent = item[2]; }
            }).catch(function () { b.textContent = item[2].length > 6 ? item[2].slice(0, 6) : item[2]; });
            return b;
        }
        function numberField(label, value, min, max) {
            var w = el("label", "amc-mp-f", label);
            var i = el("input");
            i.type = "number";
            i.min = min; i.max = max; i.value = value;
            i.inputMode = "numeric";
            w.appendChild(i);
            return { wrap: w, input: i };
        }

        function buildFractionPanel() {
            var p = el("div", "amc-mp-build");
            p.appendChild(el("p", "amc-mp-hint", "Fraction builder"));
            var n = el("input"); n.type = "text"; n.placeholder = "Top (numerator)"; n.setAttribute("aria-label", "Numerator");
            var d = el("input"); d.type = "text"; d.placeholder = "Bottom (denominator)"; d.setAttribute("aria-label", "Denominator");
            [n, d].forEach(function (i) { i.setAttribute("autocapitalize", "off"); i.setAttribute("autocomplete", "off"); i.setAttribute("spellcheck", "false"); });
            var go = el("button", "amc-mp-btn amc-mp-primary", "Add fraction");
            go.type = "button";
            go.addEventListener("click", function () {
                put(L.fraction(n.value, d.value));
                n.value = ""; d.value = "";
            });
            [n, d].forEach(function (i) {
                i.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); go.click(); } });
            });
            p.appendChild(n); p.appendChild(el("div", "amc-mp-bar")); p.appendChild(d); p.appendChild(go);
            return p;
        }
        function buildMatrixPanel() {
            var p = el("div", "amc-mp-build");
            p.appendChild(el("p", "amc-mp-hint", "Matrix builder"));
            var r = numberField("Rows", 2, 1, 6), c = numberField("Columns", 2, 1, 6);
            var kind = el("select");
            [["p", "( ) matrix"], ["b", "[ ] matrix"], ["v", "| | determinant"]].forEach(function (o) {
                var op = el("option", null, o[1]); op.value = o[0]; kind.appendChild(op);
            });
            kind.setAttribute("aria-label", "Matrix style");
            var grid = el("div", "amc-mp-grid");
            function draw() {
                var rows = Math.max(1, Math.min(6, parseInt(r.input.value, 10) || 1));
                var cols = Math.max(1, Math.min(6, parseInt(c.input.value, 10) || 1));
                var keep = [];
                Array.prototype.forEach.call(grid.querySelectorAll("input"), function (i) { keep.push(i.value); });
                grid.textContent = "";
                grid.style.gridTemplateColumns = "repeat(" + cols + ", minmax(0, 1fr))";
                for (var i = 0; i < rows * cols; i++) {
                    var cell = el("input");
                    cell.type = "text";
                    cell.setAttribute("aria-label", "Row " + (Math.floor(i / cols) + 1) + ", column " + ((i % cols) + 1));
                    cell.setAttribute("autocapitalize", "off"); cell.setAttribute("autocomplete", "off");
                    cell.value = keep[i] || "";
                    grid.appendChild(cell);
                }
            }
            r.input.addEventListener("input", draw);
            c.input.addEventListener("input", draw);
            var go = el("button", "amc-mp-btn amc-mp-primary", "Add matrix");
            go.type = "button";
            go.addEventListener("click", function () {
                var rows = Math.max(1, Math.min(6, parseInt(r.input.value, 10) || 1));
                var cols = Math.max(1, Math.min(6, parseInt(c.input.value, 10) || 1));
                var cells = [], inputs = grid.querySelectorAll("input");
                for (var i = 0; i < rows; i++) {
                    cells.push([]);
                    for (var j = 0; j < cols; j++) cells[i].push(inputs[i * cols + j] ? inputs[i * cols + j].value : "");
                }
                put(L.matrix(rows, cols, kind.value, cells));
            });
            var line = el("div", "amc-mp-row");
            line.appendChild(r.wrap); line.appendChild(c.wrap); line.appendChild(kind);
            p.appendChild(line); p.appendChild(grid); p.appendChild(go);
            draw();
            return p;
        }

        var tabDefs = L.GROUPS.map(function (g) { return { id: g.id, label: g.label, group: g }; });
        tabDefs.splice(1, 0, { id: "frac", label: "Fraction", build: buildFractionPanel });
        tabDefs.push({ id: "matrixb", label: "Matrix builder", build: buildMatrixPanel });

        function show(i) {
            active = (i + tabDefs.length) % tabDefs.length;
            tabEls.forEach(function (t, k) {
                t.classList.toggle("on", k === active);
                t.setAttribute("aria-selected", k === active ? "true" : "false");
                t.tabIndex = k === active ? 0 : -1;
            });
            panel.textContent = "";
            var def = tabDefs[active];
            if (def.build) panel.appendChild(def.build());
            else {
                var grid = el("div", "amc-mp-syms");
                def.group.items.forEach(function (it) { grid.appendChild(symbolButton(it)); });
                panel.appendChild(grid);
            }
        }
        tabDefs.forEach(function (d, i) {
            var t = el("button", "amc-mp-tab", d.label);
            t.type = "button";
            t.setAttribute("role", "tab");
            t.addEventListener("mousedown", function (e) { e.preventDefault(); });
            t.addEventListener("click", function () { show(i); });
            tabs.appendChild(t);
            tabEls.push(t);
        });
        show(0);

        function insert() {
            var msg = L.validate(field.value);
            if (msg) { err.textContent = msg; field.focus(); return; }
            if (lastErr) { field.focus(); return; }
            var tex = L.stripDelimiters(field.value).tex || field.value.trim();
            var display = disp.checked;
            close();
            if (typeof opts.onInsert === "function") opts.onInsert(tex, display);
        }
        function onKey(e) {
            if (!openState || openState.root !== root) return;
            if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); return; }
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); insert(); return; }
            if (e.altKey && (e.key === "ArrowRight" || e.key === "ArrowLeft")) {
                e.preventDefault();
                show(active + (e.key === "ArrowRight" ? 1 : -1));
                return;
            }
            if (e.key === "Tab") {                                   // keep focus inside the dialog
                var f = sheet.querySelectorAll("button:not([disabled]):not([tabindex='-1']), input, textarea, select");
                if (!f.length) return;
                var first = f[0], last = f[f.length - 1];
                if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
                else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
            }
        }
        tabs.addEventListener("keydown", function (e) {
            if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
                e.preventDefault();
                show(active + (e.key === "ArrowRight" ? 1 : -1));
                tabEls[active].focus();
            }
        });
        field.addEventListener("input", schedulePreview);
        disp.addEventListener("change", updatePreview);
        x.addEventListener("click", close);
        cancel.addEventListener("click", close);
        back.addEventListener("click", close);
        ok.addEventListener("click", insert);
        document.addEventListener("keydown", onKey, true);

        openState = { root: root, onKey: onKey, returnFocus: returnFocus };
        updatePreview();
        setTimeout(function () { field.focus(); }, 30);
    }

    /* openFor(textarea): edit the equation under the caret, or insert a new one at the caret / over the selection. */
    function openFor(box, afterInsert) {
        var value = box.value, a = box.selectionStart, b = box.selectionEnd;
        var found = L.findEquationAt(value, a);
        var start, end, tex = "", display = false, editing = false;
        if (found && a === b) {
            start = found.start; end = found.end; tex = found.tex; display = found.display; editing = true;
        } else {
            start = a; end = b;
            tex = value.slice(a, b);                     // a selected "x^2+1" becomes the starting point
            var s = L.stripDelimiters(tex);
            tex = s.tex; display = s.display;
        }
        open({
            tex: tex, display: display,
            title: editing ? "Edit equation" : "Equation editor",
            insertLabel: editing ? "Update" : "Insert",
            onInsert: function (t, disp) {
                var wrapped = L.wrapEquation(t, disp);
                var room = (box.maxLength > 0 ? box.maxLength : 1e9) - (value.length - (end - start));
                if (wrapped.length > room) {
                    if (window.AMCUI && window.AMCUI.toast) window.AMCUI.toast("error", "The message would be too long.");
                    return;
                }
                box.value = value.slice(0, start) + wrapped + value.slice(end);
                var caret = start + wrapped.length;
                box.focus();
                box.setSelectionRange(caret, caret);
                box.dispatchEvent(new Event("input", { bubbles: true }));
                if (afterInsert) afterInsert(wrapped);
            }
        });
    }

    /* attach(textarea, {button: existing button | undefined}): adds the Σ button (if none given) and Alt+M. */
    function attach(box, o) {
        if (!box || box.getAttribute("data-mathpad")) return null;
        box.setAttribute("data-mathpad", "1");
        o = o || {};
        var btn = o.button;
        if (!btn) {
            btn = el("button", "amc-mp-open", "\u03a3 Maths");
            btn.type = "button";
            btn.setAttribute("aria-label", "Open the equation editor");
            box.parentNode.insertBefore(btn, box.nextSibling);
        }
        btn.addEventListener("mousedown", function (e) { e.preventDefault(); });
        btn.addEventListener("click", function () { openFor(box); });
        box.addEventListener("keydown", function (e) {
            if (e.altKey && !e.ctrlKey && (e.key === "m" || e.key === "M" || e.code === "KeyM")) { e.preventDefault(); openFor(box); }
        });
        return btn;
    }

    window.AMCMath = { open: open, openFor: openFor, attach: attach, close: close, renderInto: renderInto };

    function autoAttach() {
        Array.prototype.forEach.call(document.querySelectorAll("textarea[data-mathpad-auto]"), function (t) { attach(t); });
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", autoAttach);
    else autoAttach();
})();
