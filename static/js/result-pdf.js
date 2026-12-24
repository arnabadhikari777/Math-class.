/* Shows the student's result PDF inside the page (PDF.js, served from our own /static) and saves it.
   Phones cannot show a PDF in a frame, so every page is drawn on a canvas, only when it comes near the screen.
   If anything fails, the normal screen view below is opened and the Download link still works. */
(function () {
    "use strict";
    var root = document.getElementById("rp");
    if (!root) return;
    var state = root.querySelector(".rp-state"), box = root.querySelector(".rp-pages");
    var save = document.getElementById("rpSave"), more = document.getElementById("rpMore");
    var zooms = root.querySelectorAll("[data-zoom]");
    var doc = null, pages = [], zoom = 1, watcher = null, blobUrl = null, fileName = "result.pdf";

    function fail(message) {
        state.hidden = false;
        state.textContent = message;
        if (more) more.open = true;
    }

    function draw(holder) {
        var item = pages[holder.dataset.n], scale = holder.clientWidth / item.width;
        var ratio = Math.min(window.devicePixelRatio || 1, 2);
        if (holder.dataset.done || !scale) return;
        holder.dataset.done = "1";
        var view = item.page.getViewport({ scale: scale * ratio });
        var canvas = document.createElement("canvas");
        canvas.width = view.width;
        canvas.height = view.height;
        holder.textContent = "";
        holder.appendChild(canvas);
        item.page.render({ canvasContext: canvas.getContext("2d"), viewport: view }).promise
            .catch(function () { fail("This page could not be drawn. Use Download PDF."); });
    }

    function layout() {
        if (watcher) watcher.disconnect();
        var base = box.clientWidth;
        watcher = window.IntersectionObserver ? new IntersectionObserver(function (entries) {
            entries.forEach(function (e) {
                if (e.isIntersecting) draw(e.target);
                else if (e.target.dataset.done) { e.target.textContent = ""; delete e.target.dataset.done; }
            });
        }, { rootMargin: "600px 0px" }) : null;
        Array.prototype.forEach.call(box.children, function (holder) {
            var item = pages[holder.dataset.n], width = Math.min(base, 820) * zoom;
            holder.style.width = width + "px";
            holder.style.height = width * item.height / item.width + "px";
            holder.textContent = "";
            delete holder.dataset.done;
            if (watcher) watcher.observe(holder); else draw(holder);
        });
        zooms[0].disabled = zoom <= 1;
        zooms[1].disabled = zoom >= 2.5;
    }

    Array.prototype.forEach.call(zooms, function (b) {
        b.addEventListener("click", function () {
            zoom = Math.min(2.5, Math.max(1, zoom + 0.5 * Number(b.dataset.zoom)));
            layout();
        });
    });

    var lastWidth = window.innerWidth;
    window.addEventListener("resize", function () {          // rotation; not the address bar hiding
        if (doc && window.innerWidth !== lastWidth) { lastWidth = window.innerWidth; layout(); }
    });

    if (save) save.addEventListener("click", function (event) {
        if (!blobUrl) return;                                 // not ready yet: the normal link downloads it
        event.preventDefault();
        var a = document.createElement("a");
        a.href = blobUrl;
        a.download = fileName;
        document.body.appendChild(a);
        a.click();
        a.remove();
    });

    fetch(root.dataset.src, { credentials: "same-origin" })
        .then(function (res) {
            if (!res.ok || (res.headers.get("Content-Type") || "").indexOf("application/pdf") !== 0) throw new Error("no pdf");
            var m = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "");
            if (m) fileName = m[1];
            return res.arrayBuffer();
        })
        .then(function (bytes) {
            blobUrl = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
            return import(root.dataset.lib).then(function (lib) {
                lib.GlobalWorkerOptions.workerSrc = root.dataset.worker;
                return lib.getDocument({ data: bytes, standardFontDataUrl: root.dataset.fonts, isEvalSupported: false }).promise;
            });
        })
        .then(function (loaded) {
            doc = loaded;
            var jobs = [];
            for (var i = 1; i <= doc.numPages; i++) jobs.push(doc.getPage(i));
            return Promise.all(jobs);
        })
        .then(function (list) {
            list.forEach(function (page, n) {
                var v = page.getViewport({ scale: 1 });
                pages.push({ page: page, width: v.width, height: v.height });
                var holder = document.createElement("div");
                holder.className = "rp-page";
                holder.dataset.n = n;
                holder.setAttribute("role", "img");
                holder.setAttribute("aria-label", "Result sheet, page " + (n + 1) + " of " + list.length);
                box.appendChild(holder);
            });
            state.hidden = true;
            layout();
        })
        .catch(function () { fail("The PDF preview could not load. Your result is shown below."); });
})();
