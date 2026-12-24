/* Result PDF button: shows that the PDF is being made, then saves it, or says why it failed.
   Without JavaScript (or an old browser) the link still downloads normally. */
(function () {
    "use strict";
    if (!window.fetch || !window.URL || !window.URL.createObjectURL) return;
    var LIMIT_MS = 180000;
    var box = null, label = null, timer = null, cancel = null, savedUrl = null;

    function close() {
        if (cancel) cancel();
        if (box) { box.remove(); box = null; label = null; }
        if (savedUrl) { URL.revokeObjectURL(savedUrl); savedUrl = null; }
    }

    function button(text, css) {
        var b = document.createElement("button");
        b.type = "button";
        b.textContent = text;
        b.style.cssText = "border:0;cursor:pointer;color:#fff;font:inherit;" + css;
        b.onclick = close;
        return b;
    }

    function show(text, link, name) {
        if (!box) {
            box = document.createElement("div");
            box.setAttribute("role", "status");
            box.style.cssText = "position:fixed;left:12px;right:12px;bottom:90px;z-index:9999;max-width:440px;margin:auto;" +
                "padding:18px 44px;border-radius:12px;background:#1e293b;color:#fff;font-weight:600;" +
                "text-align:center;box-shadow:0 6px 24px rgba(0,0,0,.35)";
            var x = button("\u00d7", "position:absolute;top:6px;right:6px;width:34px;height:34px;" +
                "border-radius:50%;background:#334155;font-size:22px;line-height:1;padding:0");
            x.setAttribute("aria-label", "বন্ধ করুন");
            box.appendChild(x);
            label = document.createElement("div");
            box.appendChild(label);
            document.body.appendChild(box);
        }
        label.textContent = text;
        if (link) {
            var a = document.createElement("a");
            a.href = link;
            a.download = name;
            a.textContent = "আবার সেভ করুন";
            a.style.cssText = "display:block;margin-top:8px;color:#93c5fd;text-decoration:underline";
            label.appendChild(a);
        }
        if (timer) {
            label.appendChild(button("ক্যানসেল করুন",
                "margin-top:10px;padding:8px 18px;border-radius:8px;background:#dc2626"));
        }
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
        close();                                             // clear an old message

        var start = Date.now(), cancelled = false;
        var ctrl = window.AbortController ? new AbortController() : null;
        function message() {
            return "⏳ PDF তৈরি হচ্ছে… " + Math.round((Date.now() - start) / 1000) + " সেকেন্ড";
        }
        timer = setInterval(function () {                    // only the text changes, the buttons stay
            if (label && label.firstChild) label.firstChild.nodeValue = message();
        }, 1000);
        var stop = setTimeout(function () { if (ctrl) ctrl.abort(); }, LIMIT_MS);
        function done() { clearInterval(timer); clearTimeout(stop); timer = null; cancel = null; }
        cancel = function () { cancelled = true; done(); if (ctrl) ctrl.abort(); };
        show(message());

        fetch(link.href, { credentials: "same-origin", signal: ctrl ? ctrl.signal : undefined })
            .then(function (res) {
                if (cancelled) return;
                var type = res.headers.get("Content-Type") || "";
                if (res.ok && type.indexOf("application/pdf") === 0) {
                    var m = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "");
                    return res.blob().then(function (blob) {
                        if (cancelled) return;
                        done();
                        var url = URL.createObjectURL(blob), name = m ? m[1] : "result.pdf";
                        var a = document.createElement("a");
                        a.href = url;
                        a.download = name;
                        document.body.appendChild(a);
                        a.click();
                        a.remove();
                        savedUrl = url;
                        show("✅ PDF তৈরি হয়েছে। Downloads ফোল্ডারে দেখুন।", url, name);
                    });
                }
                return res.text().then(function (html) {
                    if (cancelled) return;
                    done();
                    show("❌ PDF তৈরি হয়নি। " + (serverMessage(html) ||
                        (res.ok ? "পেজটি রিলোড করে আবার লগইন করুন।" : "সার্ভার error " + res.status)));
                });
            })
            .catch(function () {
                if (cancelled) return;
                done();
                show("❌ PDF আনা যায়নি। ইন্টারনেট দেখে আবার চেষ্টা করুন।");
            });
    });
})();
