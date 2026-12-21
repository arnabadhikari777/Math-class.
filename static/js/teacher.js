/* Unpredictable Class - Teacher UI behaviours (Tests & Questions).
   Everything is progressive enhancement: each page still works as plain HTML forms and links when this file
   does not run. No inline handlers (the CSP forbids them) - only delegated / data-attribute driven listeners. */
(function () {
  "use strict";
  var doc = document;
  function $(sel, root) { return (root || doc).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || doc).querySelectorAll(sel)); }
  function norm(s) { return (s || "").toLowerCase().replace(/\s+/g, " ").trim(); }

  /* ───────────── "More" menus (details.tq-menu) ───────────── */
  function closeMenus(except) {
    $$("details.tq-menu[open]").forEach(function (d) { if (d !== except) d.removeAttribute("open"); });
    if (!$("details.tq-menu[open]")) doc.body.classList.remove("tq-sheet-open");
  }
  doc.addEventListener("toggle", function (e) {
    var d = e.target;
    if (!d || !d.classList || !d.classList.contains("tq-menu")) return;
    if (d.open) {
      closeMenus(d);
      if (window.matchMedia("(max-width: 719px)").matches) doc.body.classList.add("tq-sheet-open");
    } else if (!$("details.tq-menu[open]")) {
      doc.body.classList.remove("tq-sheet-open");
    }
  }, true);
  doc.addEventListener("click", function (e) {
    var open = $$("details.tq-menu[open]");
    if (!open.length) return;
    var inside = e.target.closest && e.target.closest("details.tq-menu");
    if (e.target.closest && e.target.closest(".tq-menu-back")) { closeMenus(null); return; }
    if (!inside) closeMenus(null);
    // choosing a plain link inside a menu closes it (forms submit and reload the page anyway)
    else if (e.target.closest("a[href]")) setTimeout(function () { closeMenus(null); }, 0);
  });
  doc.addEventListener("keydown", function (e) {
    if (e.key === "Escape") {
      var o = $("details.tq-menu[open]");
      if (o) { o.removeAttribute("open"); var s = $("summary", o); if (s) s.focus(); }
    }
  });

  /* ───────────── Tests dashboard: search + status filter ───────────── */
  (function tests() {
    var list = $("#tqTests");
    if (!list) return;
    var cards = $$(".tq-test", list), search = $("#tqSearch"), none = $("#tqNoMatch");
    var filter = "all";
    function apply() {
      var q = norm(search && search.value), shown = 0;
      cards.forEach(function (c) {
        var st = c.getAttribute("data-status");
        var okStatus = filter === "all" || (" " + st + " ").indexOf(" " + filter + " ") !== -1;   // status holds tokens: "published paused"
        var okText = !q || norm(c.getAttribute("data-title")).indexOf(q) !== -1;
        var show = okStatus && okText;
        c.hidden = !show;
        if (show) shown++;
      });
      if (none) none.hidden = shown !== 0;
    }
    $$("[data-tq-filter]").forEach(function (b) {
      b.addEventListener("click", function () {
        filter = b.getAttribute("data-tq-filter");
        $$("[data-tq-filter]").forEach(function (x) {
          var on = x === b; x.classList.toggle("on", on); x.setAttribute("aria-pressed", on ? "true" : "false");
        });
        apply();
      });
    });
    if (search) search.addEventListener("input", apply);
  })();

  /* ───────────── Test Workspace: Questions / Add question tabs ───────────── */
  (function tabs() {
    var panels = $$(".tq-panel[data-panel]");
    if (!panels.length) return;
    doc.documentElement.classList.add("ws-js");
    var buttons = $$("[data-tq-tab]");
    var names = panels.map(function (p) { return p.getAttribute("data-panel"); });
    function show(name) {
      if (names.indexOf(name) < 0) name = "questions";   // e.g. a published test has no "add" / "hybrid" / "settings" section
      panels.forEach(function (p) { p.hidden = p.getAttribute("data-panel") !== name; });
      buttons.forEach(function (b) {
        var on = b.getAttribute("data-tq-tab") === name;
        b.classList.toggle("on", on); b.setAttribute("aria-selected", on ? "true" : "false");
        if (on && b.closest(".ws-tabs") && b.scrollIntoView) { try { b.scrollIntoView({ inline: "center", block: "nearest" }); } catch (e) { /* old browser */ } }
      });
      doc.dispatchEvent(new CustomEvent("tq:panel", { detail: name }));
    }
    function fromHash() {
      var h = (location.hash || "").replace("#", "");
      if (!h) {   // no hash: the page says which panel is the obvious next step (an empty draft test opens "Add Questions")
        var holder = $("#wsPanels"), want = holder && holder.getAttribute("data-default");
        var ok = panels.some(function (p) { return p.getAttribute("data-panel") === want; });
        show(ok ? want : panels[0].getAttribute("data-panel")); return;
      }
      if (h === "blocks" || h === "add") show("add");
      else if (names.indexOf(h) >= 0) show(h);
      else show("questions");
      var t = doc.getElementById(h);
      if (t) setTimeout(function () { t.scrollIntoView({ block: "start" }); }, 30);
    }
    buttons.forEach(function (b) {
      b.addEventListener("click", function () {
        var name = b.getAttribute("data-tq-tab");
        show(name);
        try { history.replaceState(null, "", "#" + name); } catch (e) { /* ignore */ }
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    });
    window.addEventListener("hashchange", fromHash);
    fromHash();
    var pv = $("[data-tq-preview]"), qlist = $("#tqQuestions");
    if (pv && qlist) {
      pv.addEventListener("click", function () {
        var on = qlist.classList.toggle("is-preview");
        pv.setAttribute("aria-pressed", on ? "true" : "false");
        pv.classList.toggle("btn-primary", on); pv.classList.toggle("btn-outline", !on);
        pv.innerHTML = on ? '<i class="fa-solid fa-pen" aria-hidden="true"></i> Back to editing' : '<i class="fa-solid fa-eye" aria-hidden="true"></i> Preview (as students see it)';
      });
    }
  })();

  /* ───────────── My Questions / import: selection bar ───────────── */
  (function selection() {
    var bar = $("#tqSelBar");
    if (!bar) return;
    var boxes = $$(".pickq"), all = $("#selAll"), count = $("#tqSelCount"), form = $("#tqSelForm");
    var testSel = $("#tqSelTest"), submit = $("#tqSelGo"), tpl = form ? form.getAttribute("data-action-template") : "";
    function update() {
      var n = boxes.filter(function (b) { return b.checked && !b.disabled; }).length;
      boxes.forEach(function (b) { var c = b.closest(".tq-bq"); if (c) c.classList.toggle("is-selected", b.checked && !b.disabled); });
      if (count) count.textContent = n + (n === 1 ? " question selected" : " questions selected");
      bar.classList.toggle("on", n > 0);
      if (all) { var usable = boxes.filter(function (b) { return !b.disabled; }); all.checked = usable.length > 0 && n === usable.length; }
      if (submit) submit.disabled = n === 0 || (testSel && !testSel.value);
    }
    if (testSel && form && tpl) {
      testSel.addEventListener("change", function () { form.action = testSel.value ? tpl.replace("/0", "/" + testSel.value) : ""; update(); });
    }
    boxes.forEach(function (b) { b.addEventListener("change", update); });
    if (all) all.addEventListener("change", function () { boxes.forEach(function (b) { if (!b.disabled) b.checked = all.checked; }); update(); });
    var clr = $("#tqSelClear");
    if (clr) clr.addEventListener("click", function () { boxes.forEach(function (b) { b.checked = false; }); update(); });
    update();
  })();

  /* ───────────── Auto-submit filter selects / checkboxes ───────────── */
  $$("[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () { if (el.form) el.form.submit(); });
  });

  /* ───────────── Image Library ───────────── */
  (function library() {
    var grid = $("#tqImages");
    if (grid) {
      var s = $("#tqImgSearch"), cards = $$(".tq-img", grid), none = $("#tqImgNone");
      if (s) s.addEventListener("input", function () {
        var q = norm(s.value), shown = 0;
        cards.forEach(function (c) { var ok = !q || norm(c.getAttribute("data-name")).indexOf(q) !== -1; c.hidden = !ok; if (ok) shown++; });
        if (none) none.hidden = shown !== 0 || !cards.length;
      });
      var dlg = $("#tqLightbox");
      grid.addEventListener("click", function (e) {
        var b = e.target.closest("[data-lightbox]");
        if (!b || !dlg || typeof dlg.showModal !== "function") return;     // no <dialog>: the link opens the picture
        e.preventDefault();
        var d = b.dataset;
        $("#lbImg", dlg).src = d.full || ""; $("#lbImg", dlg).alt = d.name || "";
        $("#lbName", dlg).textContent = d.name || "Image";
        $("#lbCat", dlg).textContent = d.category || "-"; $("#lbSize", dlg).textContent = d.size || "-";
        $("#lbDim", dlg).textContent = d.dim || "-"; $("#lbDate", dlg).textContent = d.date || "-";
        $("#lbUse", dlg).textContent = d.usage || "-";
        var open = $("#lbOpen", dlg); open.href = d.full || "#";
        dlg.showModal();
      });
      if (dlg) {
        dlg.addEventListener("click", function (e) { if (e.target === dlg) dlg.close(); });
        var x = $("#lbClose", dlg); if (x) x.addEventListener("click", function () { dlg.close(); });
      }
    }
    var up = $("#tqUpload");
    if (up) {
      var maxFiles = parseInt(up.getAttribute("data-max-files"), 10) || 10, maxMb = parseFloat(up.getAttribute("data-max-mb")) || 5;
      var list = $("#tqFileList"), go = $("#tqUploadGo"), drop = $("#tqDrop");
      function show() {
        var files = Array.prototype.slice.call(up.files || []), bad = false;
        if (list) list.innerHTML = "";
        if (files.length > maxFiles) bad = true;
        files.forEach(function (f) {
          var li = doc.createElement("li"), big = f.size > maxMb * 1048576;
          if (big) { li.className = "bad"; bad = true; }
          var a = doc.createElement("span"); a.textContent = f.name;
          var b = doc.createElement("span"); b.textContent = big ? "too large" : Math.max(1, Math.round(f.size / 1024)) + " KB";
          li.appendChild(a); li.appendChild(b); if (list) list.appendChild(li);
        });
        if (files.length > maxFiles && list) {
          var w = doc.createElement("li"); w.className = "bad"; w.textContent = "Choose at most " + maxFiles + " images at a time."; list.appendChild(w);
        }
        if (go) go.disabled = bad || !files.length;
      }
      up.addEventListener("change", show);
      if (drop) {
        ["dragenter", "dragover"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.add("over"); }); });
        ["dragleave", "drop"].forEach(function (n) { drop.addEventListener(n, function (e) { e.preventDefault(); drop.classList.remove("over"); }); });
        drop.addEventListener("drop", function (e) {
          if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) { try { up.files = e.dataTransfer.files; show(); } catch (err) { /* ignore */ } }
        });
      }
      show();
    }
  })();
})();
