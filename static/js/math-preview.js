/* Live KaTeX preview + "Σ Maths" button for question / option boxes marked data-math-live.
   Also covers boxes added later ("Add Another Question"). The stored text stays plain LaTeX ($...$). */
(function () {
    "use strict";
    var HAS_MATH = /\$\$|\\\(|\\\[|\$[^$\n]+\$/;

    function bind(box) {
        if (box.getAttribute("data-math-bound")) return;
        box.setAttribute("data-math-bound", "1");
        var out = document.createElement("div");
        out.className = "math-live";
        out.setAttribute("aria-live", "polite");
        out.hidden = true;
        box.parentNode.insertBefore(out, box.nextSibling);
        if (window.AMCMath) window.AMCMath.attach(box);   // puts the button between the box and the preview

        var timer = null;
        function draw() {
            var value = box.value;
            out.textContent = "";
            out.hidden = !HAS_MATH.test(value);
            if (out.hidden) return;
            var span = document.createElement("span");
            span.className = "math-render";
            span.textContent = value;                       // textContent: never treated as HTML
            out.appendChild(span);
            if (window.renderMathIn) window.renderMathIn(out);
        }
        box.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(draw, 200); });
        draw();
    }

    function scan() {
        Array.prototype.forEach.call(document.querySelectorAll("[data-math-live]"), bind);
    }
    function start() {
        scan();
        var blocks = document.getElementById("blocks");
        if (blocks && window.MutationObserver) new MutationObserver(scan).observe(blocks, { childList: true });
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
    else start();
})();
