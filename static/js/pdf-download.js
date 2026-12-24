/* Result PDF button: shows that the PDF is being made, then saves it, or says why it failed.
   Without JavaScript (or an old browser) the link still downloads normally. */
(function () {
    "use strict";
    if (!window.fetch || !window.URL || !window.URL.createObjectURL) return;
    var LIMIT_MS = 180000;
    var box = null, timer = null;

    function show(text, link, name) {
        if (!box) {
            box = document.createElement("div");
            box.setAttribute("role", "status");
            box.style.cssText = "position:fixed;left:12px;right:12px;bottom:90px;z-index:9999;max-width:440px;margin:auto;" +
                "padding:14px 16px;border-radius:12px;background:#1e293b;color:#fff;font-weight:600;" +
                "text-align:center;box-shadow:0 6px 24px rgba(0,0,0,.35)";
            document.body.appendChild(box);
        }
        box.textContent = text;
        if (link) {
            var a = document.createElement("a");
            a.href = link;
            a.download = name;
            a.textContent = "আবার সেভ করুন";
            a.style.cssText = "display:block;margin-top:8px;color:#93c5fd;text-decoration:underline";
            box.appendChild(a);
        }
        box.onclick = function (e) { if (e.target === box && !timer) { box.remove(); box = null; } };
    }

    /* The server answers with a page (not a PDF) on errors: read its message. */
    function serverMessage(html) {
        try {
            var node = new DOMParser().parseFromString(html, "text/html").getElementById("amcFlash");
            var items = JSON.parse(node.textContent);
            return items.map(function (m) { return m[1]; }).join(" ");
        } catch (e) { return ""; }
    }

    document.addEventListener("click", function (event) {
        var link = event.target.closest && event.target.closest("a[data-pdf-download]");
        if (!link) return;
        event.preventDefault();
        if (timer) return;                                   // one PDF at a time

        var start = Date.now();
        var ctrl = window.AbortController ? new AbortController() : null;
        function tick() {
            show("⏳ PDF তৈরি হচ্ছে… " + Math.round((Date.now() - start) / 1000) + " সেকেন্ড");
        }
        tick();
        timer = setInterval(tick, 1000);
        var stop = setTimeout(function () { if (ctrl) ctrl.abort(); }, LIMIT_MS);
        function done() { clearInterval(timer); clearTimeout(stop); timer = null; }

        fetch(link.href, { credentials: "same-origin", signal: ctrl ? ctrl.signal : undefined })
            .then(function (res) {
                var type = res.headers.get("Content-Type") || "";
                if (res.ok && type.indexOf("application/pdf") === 0) {
                    var m = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "");
                    return res.blob().then(function (blob) {
                        done();
                        var url = URL.createObjectURL(blob), name = m ? m[1] : "result.pdf";
                        var a = document.createElement("a");
                        a.href = url;
                        a.download = name;
                        document.body.appendChild(a);
                        a.click();
                        a.remove();
                        show("✅ PDF তৈরি হয়েছে। Downloads ফোল্ডারে দেখুন।", url, name);
                    });
                }
                return res.text().then(function (html) {
                    done();
                    show("❌ PDF তৈরি হয়নি। " + (serverMessage(html) ||
                        (res.ok ? "পেজটি রিলোড করে আবার লগইন করুন।" : "সার্ভার error " + res.status)));
                });
            })
            .catch(function () {
                done();
                show("❌ PDF আনা যায়নি। ইন্টারনেট দেখে আবার চেষ্টা করুন।");
            });
    });
})();
