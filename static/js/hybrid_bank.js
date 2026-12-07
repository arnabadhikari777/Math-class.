/* Hybrid Question Bank (teacher only). The browser talks to the Hybrid API with a short-lived session obtained through Math Class:
   Math Class signs a 60-second single-use launch token -> Hybrid exchanges it for a session token (kept in memory only).
   Every piece of text from the API is inserted with textContent, never as HTML. */
(function () {
  "use strict";
  var root = document.getElementById("hqb");
  if (!root) return;
  var API = root.dataset.apiUrl, CSRF = root.dataset.csrf;
  var $ = function (id) { return document.getElementById(id); };
  var state = { token: null, sets: [], items: [], total: 0, skip: 0, selected: {}, editing: null, imgFor: null, setId: "", currentSet: null };
  var PAGE = 30;

  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") n.textContent = attrs[k]; else if (k === "class") n.className = attrs[k]; else n.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) n.appendChild(c); });
    return n;
  }
  function say(text, kind) { var m = $("hqb-msg"); m.textContent = text || ""; m.className = "hqb-msg " + (kind || ""); }

  /* ---------- sign-in + API ---------- */
  function signIn() {
    return fetch(root.dataset.launchTokenUrl, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": CSRF, "Content-Type": "application/json" }, body: "{}" })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw new Error(j.error || "Could not start sign-in."); return j; }); })
      .then(function (j) {
        return fetch(API + "/api/v1/auth/sso/exchange", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: j.token }) });
      })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw new Error((j.error && j.error.message) || "Hybrid sign-in failed."); state.token = j.data.session_token; }); });
  }
  function api(method, path, body, retried) {
    var go = function () {
      var h = { Authorization: "Bearer " + state.token };
      if (body !== undefined) h["Content-Type"] = "application/json";
      return fetch(API + "/api/v1" + path, { method: method, headers: h, body: body === undefined ? undefined : JSON.stringify(body) });
    };
    var first = state.token ? go() : signIn().then(go);
    return first.then(function (r) {
      if (r.status === 401 && !retried) { state.token = null; return api(method, path, body, true); }
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok || j.ok === false) { var e = new Error((j.error && j.error.message) || "Request failed (" + r.status + ")"); e.status = r.status; e.code = j.error && j.error.code; throw e; }
        return j.data;
      });
    });
  }
  function mc(method, url, body, isForm) {
    var h = { "X-CSRFToken": CSRF };
    if (!isForm && body !== undefined) h["Content-Type"] = "application/json";
    return fetch(url, { method: method, credentials: "same-origin", headers: h, body: isForm ? body : (body === undefined ? undefined : JSON.stringify(body)) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok || j.ok === false) throw new Error(j.error || "Request failed (" + r.status + ")"); return j; }); });
  }

  /* ---------- listing ---------- */
  function filters() {
    var q = new URLSearchParams();
    var v = function (id) { return $(id).value.trim(); };
    if (v("hqb-q")) q.set("q", v("hqb-q"));
    if (v("hqb-set")) q.set("set_id", v("hqb-set"));
    if (v("hqb-status")) q.set("status", v("hqb-status"));
    var im = v("hqb-image");
    if (im === "need") { q.set("requires_image", "true"); q.set("has_image", "false"); } else if (im === "has") q.set("has_image", "true");
    q.set("limit", PAGE);
    return q;
  }
  function loadSets() {
    return api("GET", "/question-sets").then(function (d) {
      state.sets = d.sets || [];
      var sel = $("hqb-set"), keep = sel.value;
      while (sel.options.length > 1) sel.remove(1);
      state.sets.forEach(function (s) { sel.appendChild(el("option", { value: s.id, text: s.name + " (" + s.counts.total + ")" })); });
      sel.value = keep;
    });
  }
  function load(append) {
    if (!append) { state.skip = 0; state.items = []; }
    var q = filters(); q.set("skip", state.skip);
    say("Loading…");
    return api("GET", "/questions?" + q.toString()).then(function (d) {
      state.items = state.items.concat(d.questions); state.total = d.total; state.skip += d.questions.length;
      say(d.total + " question(s)" + (d.total ? "" : " — nothing here yet. Use Hybrid Question Maker to create some."));
      render(); setBar();
    }).catch(fail);
  }
  function fail(e) { say(e.message || "Something went wrong.", "bad"); }
  function setBar() {
    var id = $("hqb-set").value, s = state.sets.filter(function (x) { return x.id === id; })[0];
    state.currentSet = s || null;
    $("hqb-setbar").hidden = !s;
    if (s) {
      var c = s.counts;
      $("hqb-setinfo").textContent = s.name + " — " + c.total + " questions: " + c.valid + " ready, " + c.needs_review + " to review, " + c.invalid + " with errors, " + c.requires_image + " waiting for an image" + (s.status === "partial" ? " (partly processed)" : "");
    }
  }

  /* ---------- cards ---------- */
  function badge(text, cls) { return el("span", { class: "hqb-badge " + cls, text: text }); }
  function card(q) {
    var sel = !!state.selected[q.id];
    var head = el("div", { class: "hqb-head" }, [
      (function () { var c = el("input", { type: "checkbox", "aria-label": "Select question" }); c.checked = sel; c.addEventListener("change", function () { if (c.checked) state.selected[q.id] = true; else delete state.selected[q.id]; count(); c.closest(".hqb-card").classList.toggle("sel", c.checked); }); return c; })(),
      el("div", { class: "hqb-text", text: q.question_text })]);
    var opts = el("div", { class: "hqb-opts" }, ["A", "B", "C", "D"].map(function (k) {
      return el("div", { class: "hqb-opt" + (q.correct_option === k ? " correct" : ""), text: k + ") " + (q.options[k] || "—") + (q.correct_option === k ? "  ✓" : "") });
    }));
    var badges = el("div", { class: "hqb-badges" });
    var st = q.validation_status;
    badges.appendChild(badge(st === "valid" ? "Ready" : st === "needs_review" ? "Needs review" : "Has errors", st === "valid" ? "ok" : st === "needs_review" ? "warn" : "bad"));
    if (q.requires_image && !q.teacher_image) badges.appendChild(badge("Image Required", "img"));
    if (q.teacher_image) badges.appendChild(badge("Image attached", "ok"));
    if (!q.correct_option) badges.appendChild(badge("No answer chosen", "warn"));
    if (!q.answer_verified && q.origin === "generated") badges.appendChild(badge("Answer not verified", "warn"));
    if (q.teacher_edited) badges.appendChild(badge("Edited", "ok"));
    var issues = (q.validation_issues || []).filter(function (i) { return i.severity !== "info"; });
    var ul = issues.length ? el("ul", { class: "hqb-issues" }, issues.map(function (i) { return el("li", { text: i.message }); })) : null;
    var src = q.source && (q.source.file_name || q.source.page_number) ? el("div", { class: "hqb-src", text: "Source: " + (q.source.file_name || "file") + (q.source.page_number ? ", page " + q.source.page_number : "") }) : null;
    var thumb = q.teacher_image ? (function () { var i = el("img", { class: "hqb-thumb", alt: "Attached image", loading: "lazy" }); i.src = q.teacher_image.url; return i; })() : null;
    var btns = el("div", { class: "hqb-btns" });
    var b = function (t, cls, fn) { var x = el("button", { class: "btn btn-sm " + cls, type: "button", text: t }); x.addEventListener("click", fn); btns.appendChild(x); };
    b("Edit", "btn-outline", function () { openEdit(q); });
    if (st === "needs_review") b("Approve", "btn-outline", function () { patch(q, { teacher_reviewed: true }); });
    if (q.requires_image || q.teacher_image) b(q.teacher_image ? "Change image" : "Attach image", "btn-outline", function () { openImages(q); });
    if (q.teacher_image) b("Remove image", "btn-outline", function () { api("DELETE", "/questions/" + q.id + "/image").then(function (n) { replace(n); }).catch(fail); });
    b("Delete", "btn-danger", function () { if (window.confirm("Delete this question from the Hybrid Question Bank?")) api("DELETE", "/questions/" + q.id).then(function () { delete state.selected[q.id]; load(false); loadSets().then(setBar); }).catch(fail); });
    var c = el("div", { class: "hqb-card" + (sel ? " sel" : ""), "data-id": q.id }, [head, opts, badges, ul, src, thumb, btns]);
    return c;
  }
  function render() {
    var list = $("hqb-list"); while (list.firstChild) list.removeChild(list.firstChild);
    state.items.forEach(function (q) { list.appendChild(card(q)); });
    $("hqb-more").hidden = state.items.length >= state.total;
    count();
  }
  function count() { $("hqb-count").textContent = Object.keys(state.selected).length + " selected"; }
  function replace(n) { state.items = state.items.map(function (x) { return x.id === n.id ? n : x; }); render(); loadSets().then(setBar); }
  function patch(q, body) { body.version = q.version; return api("PATCH", "/questions/" + q.id, body).then(function (n) { replace(n); say("Saved.", "ok"); return n; }); }

  /* ---------- edit dialog ---------- */
  function openEdit(q) {
    state.editing = q || null;
    $("hqb-edit-title").textContent = q ? "Edit question" : "Add a question";
    var v = q || { question_text: "", options: { A: "", B: "", C: "", D: "" }, correct_option: "", difficulty: "unknown", subject: "", topic: "", explanation: "", requires_image: false };
    $("e-text").value = v.question_text; $("e-a").value = v.options.A; $("e-b").value = v.options.B; $("e-c").value = v.options.C; $("e-d").value = v.options.D;
    $("e-correct").value = v.correct_option || ""; $("e-diff").value = v.difficulty || "unknown"; $("e-subject").value = v.subject || ""; $("e-topic").value = v.topic || "";
    $("e-expl").value = v.explanation || ""; $("e-reqimg").checked = !!v.requires_image; $("e-err").textContent = "";
    $("e-approve").hidden = !q; $("hqb-edit").showModal();
  }
  function saveEdit(approve) {
    var body = { question_text: $("e-text").value, options: { A: $("e-a").value, B: $("e-b").value, C: $("e-c").value, D: $("e-d").value },
      correct_option: $("e-correct").value, explanation: $("e-expl").value, subject: $("e-subject").value, topic: $("e-topic").value,
      difficulty: $("e-diff").value, requires_image: $("e-reqimg").checked };
    var q = state.editing, p;
    if (q) { if (approve) body.teacher_reviewed = true; p = patch(q, body); }
    else { if (state.setId) body.set_id = state.setId; p = api("POST", "/questions", body).then(function () { load(false); loadSets().then(setBar); }); }
    p.then(function () { $("hqb-edit").close(); }).catch(function (e) { $("e-err").textContent = e.message; });
  }

  /* ---------- image attach (Math Class Image Library) ---------- */
  function openImages(q) { state.imgFor = q; $("i-err").textContent = ""; loadImages(); $("hqb-img").showModal(); }
  function loadImages() {
    var cat = $("i-cat").value, url = root.dataset.imagesUrl + (cat ? "?category=" + encodeURIComponent(cat) : "");
    return mc("GET", url).then(function (j) {
      var g = $("i-grid"); while (g.firstChild) g.removeChild(g.firstChild);
      if (!j.images.length) g.appendChild(el("p", { class: "helper-text", text: "No images here yet." }));
      j.images.forEach(function (im) {
        var b = el("button", { type: "button", title: im.category }); var i = el("img", { alt: "Library image", loading: "lazy" }); i.src = im.thumb; b.appendChild(i);
        b.addEventListener("click", function () { attach(im); }); g.appendChild(b);
      });
    }).catch(function (e) { $("i-err").textContent = e.message; });
  }
  function attach(im) {
    api("PUT", "/questions/" + state.imgFor.id + "/image", { image_id: im.id, url: im.url, name: "" })
      .then(function (n) { $("hqb-img").close(); replace(n); say("Image attached.", "ok"); }).catch(function (e) { $("i-err").textContent = e.message; });
  }
  function upload() {
    var f = $("i-file").files[0]; if (!f) { $("i-err").textContent = "Choose an image file first."; return; }
    var fd = new FormData(); fd.append("image", f); fd.append("category_id", $("i-cat").value); fd.append("category_name", $("i-newcat").value);
    $("i-err").textContent = "Uploading…";
    mc("POST", root.dataset.uploadUrl, fd, true).then(function (j) { $("i-err").textContent = ""; attach(j.image); }).catch(function (e) { $("i-err").textContent = e.message; });
  }

  /* ---------- add to a test ---------- */
  function addToTest() {
    var ids = Object.keys(state.selected), test = $("hqb-test").value;
    if (!ids.length) return say("Select at least one question first.", "bad");
    if (!test) return say("Choose the draft test first.", "bad");
    say("Preparing…");
    api("POST", "/questions/export", { ids: ids.slice(0, 200) }).then(function (ex) {
      var notes = ex.blocked.map(function (b) { return "• " + (b.question_text ? b.question_text.slice(0, 60) + "… — " : "") + b.reason; });
      if (!ex.questions.length) { say("None of the selected questions can be added yet:\n" + notes.join("\n"), "bad"); return; }
      return mc("POST", root.dataset.importUrl.replace(/0$/, test), { questions: ex.questions, marks: parseInt($("hqb-marks").value, 10) || 1 }).then(function (r) {
        var msg = r.added + " question(s) added to \"" + r.test.title + "\".";
        if (r.skipped) msg += " " + r.skipped + " already there (duplicate).";
        if (r.rejected) msg += " " + r.rejected + " rejected: " + r.results.filter(function (x) { return x.status === "rejected"; }).map(function (x) { return x.reason; }).join(" ");
        if (notes.length) msg += "\nNot added yet:\n" + notes.join("\n");
        say(msg, r.added ? "ok" : "bad"); $("hqb-msg").style.whiteSpace = "pre-line";
        if (r.added) { state.selected = {}; render(); }
      });
    }).catch(fail);
  }

  /* ---------- sets ---------- */
  function info(title, lines) { $("info-title").textContent = title; var b = $("info-body"); while (b.firstChild) b.removeChild(b.firstChild); lines.forEach(function (l) { b.appendChild(el("p", { text: l })); }); $("hqb-info").showModal(); }
  function history() {
    var s = state.currentSet; if (!s) return;
    api("GET", "/question-sets/" + s.id).then(function (d) {
      var lines = ["Created " + new Date(d.created_at).toLocaleString() + " from: " + (d.source_files.join(", ") || "manual entry"), "Processing job: " + (d.job_id || "—"), "Status: " + d.status];
      (d.history || []).forEach(function (h) { lines.push(new Date(h.at).toLocaleString() + " — " + h.message); });
      info("History: " + d.name, lines);
    }).catch(fail);
  }

  /* ---------- wiring ---------- */
  $("hqb-search").addEventListener("click", function () { state.setId = $("hqb-set").value; load(false).then(setBar); });
  $("hqb-q").addEventListener("keydown", function (e) { if (e.key === "Enter") $("hqb-search").click(); });
  ["hqb-set", "hqb-status", "hqb-image"].forEach(function (id) { $(id).addEventListener("change", function () { $("hqb-search").click(); }); });
  $("hqb-more").addEventListener("click", function () { load(true); });
  $("hqb-all").addEventListener("change", function (e) { state.items.forEach(function (q) { if (e.target.checked) state.selected[q.id] = true; else delete state.selected[q.id]; }); render(); });
  $("hqb-new").addEventListener("click", function () { openEdit(null); });
  $("e-cancel").addEventListener("click", function () { $("hqb-edit").close(); });
  $("e-save").addEventListener("click", function () { saveEdit(false); });
  $("e-approve").addEventListener("click", function () { saveEdit(true); });
  $("i-close").addEventListener("click", function () { $("hqb-img").close(); });
  $("i-cat").addEventListener("change", loadImages);
  var up = $("i-upload"); if (up) up.addEventListener("click", upload);
  $("info-close").addEventListener("click", function () { $("hqb-info").close(); });
  $("hqb-add").addEventListener("click", addToTest);
  $("hqb-history").addEventListener("click", history);
  $("hqb-rename").addEventListener("click", function () {
    var s = state.currentSet; if (!s) return; var n = window.prompt("New name for this question set:", s.name);
    if (n && n.trim()) api("PATCH", "/question-sets/" + s.id, { name: n.trim() }).then(function () { return loadSets(); }).then(setBar).catch(fail);
  });
  $("hqb-delset").addEventListener("click", function () {
    var s = state.currentSet; if (!s || !window.confirm("Delete the whole set \"" + s.name + "\" and all its questions?")) return;
    api("DELETE", "/question-sets/" + s.id).then(function () { $("hqb-set").value = ""; return loadSets(); }).then(function () { return load(false); }).then(setBar).catch(fail);
  });
  $("hqb-bulkdel").addEventListener("click", function () {
    var ids = Object.keys(state.selected); if (!ids.length) return say("Select at least one question first.", "bad");
    if (!window.confirm("Delete " + ids.length + " selected question(s)?")) return;
    api("POST", "/questions/bulk-delete", { ids: ids.slice(0, 200) }).then(function () { state.selected = {}; return loadSets(); }).then(function () { return load(false); }).then(setBar).catch(fail);
  });

  // Hybrid Question Maker links here as ?set=<id>&select=<id,id,...|all> ("Use selected" / "Use all" / "Add image").
  var params = new URLSearchParams(location.search), wanted = params.get("set"), preselect = params.get("select");
  function applyPreselect() {
    if (!preselect) return Promise.resolve();
    if (preselect === "all") {
      var more = function () { state.items.forEach(function (q) { state.selected[q.id] = true; }); if (state.items.length < state.total) return load(true).then(more); render(); return Promise.resolve(); };
      return more();
    }
    preselect.split(",").slice(0, 200).forEach(function (id) { if (/^q-[A-Za-z0-9_-]{4,64}$/.test(id)) state.selected[id] = true; });
    render(); return Promise.resolve();
  }
  loadSets().then(function () { if (wanted) $("hqb-set").value = wanted; state.setId = $("hqb-set").value; return load(false); }).then(setBar).then(applyPreselect).catch(fail);
})();
