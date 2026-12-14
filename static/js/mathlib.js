/* Math symbol library + pure helpers for the equation editor (no DOM here, so it can be unit-tested with Node).
   Equations are stored in messages as plain LaTeX between $...$ (inline) or $$...$$ (display). The same text is
   rendered by KaTeX whenever an old message / doubt is opened, so nothing else has to be saved. */
(function (root, factory) {
    var lib = factory();
    if (typeof module === "object" && module.exports) module.exports = lib;
    else root.AMCMathLib = lib;
})(typeof self !== "undefined" ? self : this, function () {
    "use strict";
    var MAX_TEX = 1000;
    var CARET = "|"; // marks where the caret goes after a template is inserted

    // [what the button shows (LaTeX), what is inserted, tooltip]
    var GROUPS = [
        { id: "basic", label: "Basic", items: [
            ["\\frac{a}{b}", "\\frac{|}{}", "Fraction"],
            ["x^{n}", "^{|}", "Power / exponent"],
            ["x_{n}", "_{|}", "Subscript"],
            ["x^{2}", "^{2}", "Square"],
            ["\\sqrt{x}", "\\sqrt{|}", "Square root"],
            ["\\sqrt[3]{x}", "\\sqrt[3]{|}", "Cube root"],
            ["\\sqrt[n]{x}", "\\sqrt[|]{}", "n-th root"],
            ["\\pm", "\\pm ", "Plus or minus"],
            ["\\times", "\\times ", "Multiply"],
            ["\\div", "\\div ", "Divide"],
            ["\\cdot", "\\cdot ", "Dot"],
            ["\\%", "\\%", "Percent"],
            ["|x|", "\\left| | \\right|", "Absolute value"],
            ["x!", "!", "Factorial"],
            ["\\binom{n}{r}", "\\binom{|}{}", "Combination"],
            ["\\overline{AB}", "\\overline{|}", "Bar"],
            ["\\vec{v}", "\\vec{|}", "Vector"],
            ["\\hat{x}", "\\hat{|}", "Hat"]
        ] },
        { id: "calc", label: "Calculus", items: [
            ["\\int", "\\int | \\, dx", "Integral"],
            ["\\int_a^b", "\\int_{|}^{} \\, dx", "Definite integral"],
            ["\\iint", "\\iint | \\, dA", "Double integral"],
            ["\\oint", "\\oint | \\, ds", "Closed integral"],
            ["\\sum", "\\sum_{i=1}^{n} |", "Summation"],
            ["\\prod", "\\prod_{i=1}^{n} |", "Product"],
            ["\\lim", "\\lim_{x \\to |} ", "Limit"],
            ["\\frac{dy}{dx}", "\\frac{d|}{dx}", "Derivative"],
            ["\\frac{\\partial f}{\\partial x}", "\\frac{\\partial |}{\\partial x}", "Partial derivative"],
            ["\\infty", "\\infty ", "Infinity"],
            ["\\nabla", "\\nabla ", "Nabla"],
            ["\\to", "\\to ", "Tends to"],
            ["f'(x)", "f'(|)", "Prime"],
            ["\\Delta x", "\\Delta x", "Delta x"]
        ] },
        { id: "trig", label: "Trig & Log", items: [
            ["\\sin", "\\sin |", "sin"], ["\\cos", "\\cos |", "cos"], ["\\tan", "\\tan |", "tan"],
            ["\\cot", "\\cot |", "cot"], ["\\sec", "\\sec |", "sec"], ["\\csc", "\\csc |", "cosec"],
            ["\\sin^{-1}", "\\sin^{-1} |", "sin inverse"], ["\\cos^{-1}", "\\cos^{-1} |", "cos inverse"],
            ["\\tan^{-1}", "\\tan^{-1} |", "tan inverse"],
            ["\\sin^{2}\\theta", "\\sin^{2}|", "sin squared"],
            ["30^\\circ", "^\\circ", "Degree"],
            ["\\log", "\\log |", "log"], ["\\log_{a}", "\\log_{|} ", "log base a"], ["\\ln", "\\ln |", "ln"],
            ["e^{x}", "e^{|}", "e to the power"],
            ["\\angle", "\\angle ", "Angle"], ["\\triangle", "\\triangle ", "Triangle"],
            ["\\perp", "\\perp ", "Perpendicular"], ["\\parallel", "\\parallel ", "Parallel"],
            ["\\cong", "\\cong ", "Congruent"], ["\\sim", "\\sim ", "Similar"]
        ] },
        { id: "greek", label: "Greek", items: [
            ["\\alpha", "\\alpha ", "alpha"], ["\\beta", "\\beta ", "beta"], ["\\gamma", "\\gamma ", "gamma"],
            ["\\delta", "\\delta ", "delta"], ["\\epsilon", "\\epsilon ", "epsilon"], ["\\theta", "\\theta ", "theta"],
            ["\\lambda", "\\lambda ", "lambda"], ["\\mu", "\\mu ", "mu"], ["\\pi", "\\pi ", "pi"],
            ["\\rho", "\\rho ", "rho"], ["\\sigma", "\\sigma ", "sigma"], ["\\tau", "\\tau ", "tau"],
            ["\\phi", "\\phi ", "phi"], ["\\omega", "\\omega ", "omega"],
            ["\\Delta", "\\Delta ", "Delta"], ["\\Sigma", "\\Sigma ", "Sigma"], ["\\Omega", "\\Omega ", "Omega"],
            ["\\Theta", "\\Theta ", "Theta"], ["\\Pi", "\\Pi ", "Pi"], ["\\Phi", "\\Phi ", "Phi"],
            ["\\Lambda", "\\Lambda ", "Lambda"], ["\\Gamma", "\\Gamma ", "Gamma"]
        ] },
        { id: "rel", label: "Signs", items: [
            ["<", "< ", "Less than"], [">", "> ", "Greater than"],
            ["\\leq", "\\leq ", "Less than or equal"], ["\\geq", "\\geq ", "Greater than or equal"],
            ["\\neq", "\\neq ", "Not equal"], ["\\approx", "\\approx ", "Approximately"],
            ["\\equiv", "\\equiv ", "Identical"], ["\\propto", "\\propto ", "Proportional"],
            ["\\in", "\\in ", "Belongs to"], ["\\notin", "\\notin ", "Does not belong"],
            ["\\subset", "\\subset ", "Subset"], ["\\subseteq", "\\subseteq ", "Subset or equal"],
            ["\\cup", "\\cup ", "Union"], ["\\cap", "\\cap ", "Intersection"],
            ["\\emptyset", "\\emptyset ", "Empty set"], ["\\mathbb{R}", "\\mathbb{R}", "Real numbers"],
            ["\\mathbb{N}", "\\mathbb{N}", "Natural numbers"], ["\\mathbb{Z}", "\\mathbb{Z}", "Integers"],
            ["\\forall", "\\forall ", "For all"], ["\\exists", "\\exists ", "There exists"],
            ["\\therefore", "\\therefore ", "Therefore"], ["\\because", "\\because ", "Because"],
            ["\\Rightarrow", "\\Rightarrow ", "Implies"], ["\\Leftrightarrow", "\\Leftrightarrow ", "If and only if"]
        ] },
        { id: "brackets", label: "Brackets", items: [
            ["(\\ )", "\\left( | \\right)", "Round brackets"],
            ["[\\ ]", "\\left[ | \\right]", "Square brackets"],
            ["\\{\\ \\}", "\\left\\{ | \\right\\}", "Curly brackets"],
            ["\\lfloor\\ \\rfloor", "\\lfloor | \\rfloor", "Floor"],
            ["\\lceil\\ \\rceil", "\\lceil | \\rceil", "Ceiling"],
            ["\\langle\\ \\rangle", "\\langle | \\rangle", "Angle brackets"],
            ["\\begin{cases}", "\\begin{cases} | & \\\\ & \\end{cases}", "Cases"],
            ["\\underbrace{}", "\\underbrace{|}_{}", "Underbrace"]
        ] },
        { id: "matrix", label: "Matrix", items: [
            ["2{\\times}2", matrix(2, 2, "p"), "2 by 2 matrix"],
            ["3{\\times}3", matrix(3, 3, "p"), "3 by 3 matrix"],
            ["|A|_{2}", matrix(2, 2, "v"), "2 by 2 determinant"],
            ["|A|_{3}", matrix(3, 3, "v"), "3 by 3 determinant"],
            ["\\vdots", "\\vdots ", "Vertical dots"], ["\\cdots", "\\cdots ", "Dots"], ["\\ddots", "\\ddots ", "Diagonal dots"]
        ] }
    ];

    function clampInt(n, lo, hi, dflt) {
        n = parseInt(n, 10);
        if (isNaN(n)) return dflt;
        return Math.max(lo, Math.min(hi, n));
    }

    /* matrix(rows, cols, kind[, cells]) kind: p ( ) | b [ ] | v | | (determinant). cells: 2-D array of strings. */
    function matrix(rows, cols, kind, cells) {
        rows = clampInt(rows, 1, 6, 2);
        cols = clampInt(cols, 1, 6, 2);
        var env = { p: "pmatrix", b: "bmatrix", v: "vmatrix", B: "Bmatrix" }[kind] || "pmatrix";
        var lines = [];
        for (var r = 0; r < rows; r++) {
            var row = [];
            for (var c = 0; c < cols; c++) {
                var v = cells && cells[r] && cells[r][c] != null ? String(cells[r][c]).trim() : "";
                row.push(v === "" ? (cells ? "\\ " : (r === 0 && c === 0 ? CARET : "")) : v);
            }
            lines.push(row.join(" & "));
        }
        return "\\begin{" + env + "} " + lines.join(" \\\\ ") + " \\end{" + env + "}";
    }

    /* fraction(num, den): a clean \frac; empty parts become a visible gap so the result still parses. */
    function fraction(num, den) {
        num = String(num == null ? "" : num).trim();
        den = String(den == null ? "" : den).trim();
        return "\\frac{" + (num || "\\ ") + "}{" + (den || "\\ ") + "}";
    }

    /* applyTemplate(text, start, end, template): put the template in place of the selection.
       The "|" caret marker is replaced by the selected text (so selecting x+1 then pressing sqrt gives \sqrt{x+1});
       with no selection the caret lands where the marker was. Returns {text, caret}. */
    function applyTemplate(text, start, end, template) {
        text = String(text || "");
        start = clampInt(start, 0, text.length, text.length);
        end = clampInt(end, start, text.length, start);
        var selected = text.slice(start, end);
        var idx = template.indexOf(CARET);
        var before = text.slice(0, start), after = text.slice(end);
        if (idx === -1) return { text: before + template + after, caret: (before + template).length };
        var head = template.slice(0, idx), tail = template.slice(idx + 1);
        var out = before + head + selected + tail + after;
        return { text: out, caret: (before + head + selected).length };
    }

    function wrapEquation(tex, display) {
        tex = String(tex || "").replace(/\r\n?/g, "\n").trim();
        tex = stripDelimiters(tex).tex;
        if (!tex) return "";
        return display ? "$$" + tex + "$$" : "$" + tex + "$";
    }

    function stripDelimiters(s) {
        s = String(s || "").trim();
        var m;
        if ((m = /^\$\$([\s\S]*)\$\$$/.exec(s))) return { tex: m[1].trim(), display: true };
        if ((m = /^\\\[([\s\S]*)\\\]$/.exec(s))) return { tex: m[1].trim(), display: true };
        if ((m = /^\\\(([\s\S]*)\\\)$/.exec(s))) return { tex: m[1].trim(), display: false };
        if ((m = /^\$([^$]*)\$$/.exec(s))) return { tex: m[1].trim(), display: false };
        return { tex: s, display: false };
    }

    /* findEquationAt(text, pos): the equation that contains (or touches) caret position pos, or null.
       Understands $$..$$, \[..\], \(..\) and $..$ (an escaped \$ is a dollar sign, not a delimiter). */
    function findEquationAt(text, pos) {
        text = String(text || "");
        var re = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<!\\)\$([^$\n]+?)(?<!\\)\$/g;
        var m;
        while ((m = re.exec(text))) {
            var start = m.index, end = m.index + m[0].length;
            if (pos >= start && pos <= end) {
                var display = m[1] != null || m[2] != null;
                var tex = (m[1] != null ? m[1] : m[2] != null ? m[2] : m[3] != null ? m[3] : m[4]).trim();
                return { start: start, end: end, tex: tex, display: display };
            }
            if (start > pos) break;
        }
        return null;
    }

    /* Quick, dependency-free sanity check (KaTeX gives the real error in the preview). Returns "" when fine. */
    function validate(tex) {
        tex = String(tex || "");
        if (!tex.trim()) return "Type or build an equation first.";
        if (tex.length > MAX_TEX) return "This equation is too long (maximum " + MAX_TEX + " characters).";
        var depth = 0, i, ch;
        for (i = 0; i < tex.length; i++) {
            ch = tex[i];
            if (ch === "\\") { i++; continue; }
            if (ch === "{") depth++;
            else if (ch === "}") { depth--; if (depth < 0) return "There is a } without a matching {."; }
        }
        if (depth > 0) return "A { is not closed.";
        var left = (tex.match(/\\left(?![a-zA-Z])/g) || []).length;
        var right = (tex.match(/\\right(?![a-zA-Z])/g) || []).length;
        if (left !== right) return "Each \\left needs a matching \\right.";
        var begins = (tex.match(/\\begin\{/g) || []).length, ends = (tex.match(/\\end\{/g) || []).length;
        if (begins !== ends) return "Each \\begin needs a matching \\end.";
        if (/\\(?:href|url|includegraphics|input|include|write|def|newcommand|renewcommand|html[a-zA-Z]*)\b/.test(tex))
            return "This command is not allowed.";
        return "";
    }

    return {
        GROUPS: GROUPS, MAX_TEX: MAX_TEX, CARET: CARET,
        matrix: matrix, fraction: fraction, applyTemplate: applyTemplate, wrapEquation: wrapEquation,
        stripDelimiters: stripDelimiters, findEquationAt: findEquationAt, validate: validate
    };
});
