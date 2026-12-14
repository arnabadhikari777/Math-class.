const assert = require("assert");
const L = require("../../static/js/mathlib.js");
let n = 0;
function t(name, fn) { fn(); n++; }

t("fraction", () => {
    assert.strictEqual(L.fraction("a+1", "b"), "\\frac{a+1}{b}");
    assert.strictEqual(L.fraction("", ""), "\\frac{\\ }{\\ }");
});
t("matrix", () => {
    assert.strictEqual(L.matrix(2, 2, "p", [["1", "2"], ["3", "4"]]), "\\begin{pmatrix} 1 & 2 \\\\ 3 & 4 \\end{pmatrix}");
    assert.ok(L.matrix(3, 3, "v").startsWith("\\begin{vmatrix}"));
    assert.ok(L.matrix(99, 99, "p", [["1"]]).split("\\\\").length === 6);     // clamped to 6 rows
    assert.strictEqual(L.validate(L.matrix(3, 3, "b", [["1","2","3"],["4","5","6"],["7","8","9"]])), "");
});
t("applyTemplate with caret, selection and none", () => {
    let r = L.applyTemplate("2+", 2, 2, "\\frac{|}{}");
    assert.strictEqual(r.text, "2+\\frac{}{}");
    assert.strictEqual(r.caret, "2+\\frac{".length);
    r = L.applyTemplate("x+1", 0, 3, "\\sqrt{|}");
    assert.strictEqual(r.text, "\\sqrt{x+1}");
    r = L.applyTemplate("ab", 1, 1, "\\pi ");
    assert.strictEqual(r.text, "a\\pi b");
    assert.strictEqual(r.caret, 5);
    r = L.applyTemplate("", 0, 0, "\\left( | \\right)");
    assert.strictEqual(r.text, "\\left(  \\right)");
});
t("wrapEquation", () => {
    assert.strictEqual(L.wrapEquation("x^2", false), "$x^2$");
    assert.strictEqual(L.wrapEquation("x^2", true), "$$x^2$$");
    assert.strictEqual(L.wrapEquation("$x^2$", true), "$$x^2$$");       // no double wrapping
    assert.strictEqual(L.wrapEquation("   ", false), "");
});
t("findEquationAt", () => {
    const s = "Solve $x^2-5x+6=0$ and then $$\\int_0^1 x\\,dx$$ ok";
    let e = L.findEquationAt(s, 10);
    assert.deepStrictEqual([e.tex, e.display], ["x^2-5x+6=0", false]);
    assert.strictEqual(s.slice(e.start, e.end), "$x^2-5x+6=0$");
    e = L.findEquationAt(s, s.indexOf("int") + 1);
    assert.deepStrictEqual([e.tex, e.display], ["\\int_0^1 x\\,dx", true]);
    assert.strictEqual(L.findEquationAt(s, 2), null);                   // plain text
    assert.strictEqual(L.findEquationAt("costs \\$5 and \\$6", 8), null); // escaped dollars are not maths
    e = L.findEquationAt("a \\(y=mx+c\\) b", 6);
    assert.strictEqual(e.tex, "y=mx+c");
    assert.strictEqual(L.findEquationAt("price $5", 7), null);           // lone dollar
});
t("validate", () => {
    assert.ok(L.validate("") !== "");
    assert.strictEqual(L.validate("\\frac{1}{2}"), "");
    assert.ok(L.validate("\\frac{1}{2").includes("not closed"));
    assert.ok(L.validate("}{").includes("without"));
    assert.ok(L.validate("\\left( x").includes("\\right"));
    assert.ok(L.validate("\\begin{pmatrix} 1").includes("\\end"));
    assert.ok(L.validate("\\href{http://x}{y}").includes("not allowed"));
    assert.ok(L.validate("\\def\\a{b}").includes("not allowed"));
    assert.ok(L.validate("x".repeat(1001)).includes("too long"));
    assert.strictEqual(L.validate("\\{ x \\}"), "");                    // escaped braces are fine
});
t("library covers every required symbol", () => {
    const all = [].concat(...L.GROUPS.map(g => g.items.map(i => i[1]))).join(" ");
    for (const needle of ["\\frac", "^{", "\\sqrt{", "\\sqrt[3]", "\\int", "\\sum", "\\lim", "\\alpha", "\\pi", "\\theta",
        "\\infty", "pmatrix", "\\left(", "\\leq", "\\geq", "^\\circ", "\\log", "\\sin", "\\cos", "\\tan", "_{"]) {
        assert.ok(all.includes(needle), "missing " + needle);
    }
    for (const g of L.GROUPS) for (const it of g.items) {
        assert.strictEqual(it.length, 3);
        const probe = it[1].replace("|", "");
        assert.strictEqual(L.validate(probe.trim() ? probe : "x"), "", "template does not parse: " + it[1]);
    }
});
console.log("OK " + n);
