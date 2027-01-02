/* Hybrid Question Bank - "AI generated" tab (teacher only).
   Shows the questions made by Hybrid Question Maker's generator, grouped by Category (Subject > Chapter > Topic) and then by Test Name,
   Class, Difficulty or Date (IST), and adds the chosen ones to a DRAFT test through the same server route as the image/PDF questions.
   Only questions whose answer is machine-verified or teacher-approved can be added. All API text is inserted with textContent. */
(function () {
  "use strict";
  var root = document.getElementById("hqg");
  if (!root) return;
  var API = root.dataset.apiUrl, CSRF = root.dataset.csrf, IST = "Asia/Kolkata", PAGE = 100;
  var $ = function (id) { return document.getElementById(id); };
  var state = { token: null, items: [], total: 0, skip: 0, selected: {}, sets: {}, classes: [], subjects: [], chapters: [], added: {} };

  /* ---------- pure helpers (also used by the tests) ---------- */
  function istDay(iso) {
    if (!iso) return "";
    var d = new Date(iso); if (isNaN(d.getTime())) return "";
    var p = {}; new Intl.DateTimeFormat("en-CA", { timeZone: IST, year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(d).forEach(function (x) { p[x.type] = x.value; });
    return p.year + "-" + p.month + "-" + p.day;
  }
  function istTime(iso) {
    if (!iso) return "";
    var d = new Date(iso); if (isNaN(d.getTime())) return "";
    return new Intl.DateTimeFormat("en-GB", { timeZone: IST, day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: true }).format(d).replace(/\s(am|pm)$/i, function (m) { return m.toUpperCase(); }) + " IST";
  }
  function categoryOf(q) {
    var c = q.category || {}, parts = [c.subject, c.chapter, c.topic].filter(Boolean);
    return parts.length ? parts.join(" \u203A ") : "Uncategorised";
  }
  function importable(q) {
    return q.teacher_review_status !== "rejected" && /^[ABCD]$/.test(q.answer_key || "");
  }
  function secondKey(q, by, sets) {
    if (by === "set") return (sets[q.set_id] && sets[q.set_id].title) || "Question set";
    if (by === "class") return (q.category && q.category.class) || "No class";
    if (by === "difficulty") return "Difficulty " + q.difficulty;
    return istDay(q.created_at) || "No date";
  }
  /* Category -> (test name | class | difficulty | date) -> questions. Groups keep a stable order; Category and second level never mix. */
  function group(items, by, sets) {
    var cats = [], idx = {};
    items.forEach(function (q) {
      var c = categoryOf(q);
      if (!idx[c]) { idx[c] = { name: c, subs: [], sidx: {}, count: 0 }; cats.push(idx[c]); }
      var g = idx[c], k = secondKey(q, by, sets);
      if (!g.sidx[k]) { g.sidx[k] = { name: k, items: [] }; g.subs.push(g.sidx[k]); }
      g.sidx[k].items.push(q); g.count += 1;
    });
    cats.sort(function (a, b) { return a.name.localeCompare(b.name); });
    cats.forEach(function (c) {
      c.subs.sort(function (a, b) { return by === "date" ? (a.name < b.name ? 1 : -1) : by === "difficulty" ? parseInt(a.name.slice(11), 10) - parseInt(b.name.slice(11), 10) : a.name.localeCompare(b.name); });
    });
    return cats;
  }
  window.HQG = { istDay: istDay, istTime: istTime, categoryOf: categoryOf, importable: importable, group: group };
  if (!API) return;

  /* ---------- DOM + API ---------- */
  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) { if (k === "text") n.textContent = attrs[k]; else if (k === "class") n.className = attrs[k]; else n.setAttribute(k, attrs[k]); });
    (kids || []).forEach(function (c) { if (c) n.appendChild(c); });
    return n;
  }
  function say(t, kind) { var m = $("hqg-msg"); m.textContent = t || ""; m.className = "hqb-msg " + (kind || ""); }
  function signIn() {
    return fetch(root.dataset.launchTokenUrl, { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": CSRF, "Content-Type": "application/json" }, body: "{}" })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw new Error(j.error || "Could not start sign-in."); return j; }); })
      .then(function (j) { return fetch(API + "/api/v1/auth/sso/exchange", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: j.token }) }); })
      .then(function (r) { return r.json().then(function (j) { if (!r.ok || !j.ok) throw new Error((j.error && j.error.message) || "Hybrid sign-in failed."); state.token = j.data.session_token; }); });
  }
  function api(path, retried) {
    var go = function () { return fetch(API + "/api/v1" + path, { headers: { Authorization: "Bearer " + state.token } }); };
    return (state.token ? go() : signIn().then(go)).then(function (r) {
      if (r.status === 401 && !retried) { state.token = null; return api(path, true); }
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (!r.ok || j.ok === false) throw new Error((j.error && j.error.message) || "Request failed (" + r.status + ")");
        return j.data;
      });
    });
  }
  function qs(o) { var p = new URLSearchParams(); Object.keys(o).forEach(function (k) { if (o[k] !== "" && o[k] != null) p.set(k, o[k]); }); var s = p.toString(); return s ? "?" + s : ""; }
  function fill(sel, rows, first) {
    var keep = sel.value; while (sel.firstChild) sel.removeChild(sel.firstChild);
    sel.appendChild(el("option", { value: "", text: first }));
    rows.forEach(function (r) { sel.appendChild(el("option", { value: r.id, text: r.name })); });
    sel.value = rows.some(function (r) { return r.id === keep; }) ? keep : "";
  }
  function loadCategories() {
    return api("/categories" + qs({ counts: "false" })).then(function (d) {
      var all = d.categories || [];
      state.classes = all.filter(function (c) { return c.kind === "class" && !(c.class_number < 6); });
      state.subjects = all.filter(function (c) { return c.kind === "subject"; });
      state.chapters = all.filter(function (c) { return c.kind === "chapter"; });
      fill($("hqg-class"), state.classes, "All classes"); cascade();
    });
  }
  function cascade() {
    var cl = $("hqg-class").value, sb = $("hqg-subject").value;
    fill($("hqg-subject"), state.subjects.filter(function (s) { return !cl || s.class_id === cl; }), "All subjects");
    sb = $("hqg-subject").value;
    fill($("hqg-chapter"), state.chapters.filter(function (c) { return (!cl || c.class_id === cl) && (!sb || c.subject_id === sb); }), "All chapters");
  }
  function loadSets() {
    return api("/qsets" + qs({ limit: 100 })).then(function (d) {
      var rows = (d.sets || []).map(function (s) { state.sets[s.id] = s; return { id: s.id, name: s.title }; });
      fill($("hqg-set"), rows, "All test names");
    });
  }
  function query(skip) {
    var v = function (id) { return $(id).value.trim(); }, st = v("hqg-status");
    var f = { limit: PAGE, skip: skip, q: v("hqg-q"), set_id: v("hqg-set"), class_id: v("hqg-class"), subject_id: v("hqg-subject"), chapter_id: v("hqg-chapter"),
              difficulty: v("hqg-diff"), created_from: v("hqg-from"), created_to: v("hqg-to") };
    if (st === "usable") { /* verified OR approved: filtered below, because the API filters one status at a time */ } else if (st) f.status = st;
    return f;
  }
  function load(more) {
    say("Loading\u2026");
    var skip = more ? state.skip : 0;
    return api("/generated-questions" + qs(query(skip))).then(function (d) {
      var rows = d.questions || [];
      if ($("hqg-status").value === "usable") rows = rows.filter(importable);
      state.items = more ? state.items.concat(rows) : rows;
      state.skip = skip + (d.questions || []).length; state.total = d.total || 0;
      $("hqg-more").hidden = state.skip >= state.total;
      say(state.items.length ? "" : "No questions match. Generate some in Hybrid Question Maker, or widen the filters.");
      render();
    }).catch(function (e) { say(e.message, "bad"); });
  }

  /* ---------- render ---------- */
  function badge(text, kind) { return el("span", { class: "hqb-badge " + (kind || ""), text: text }); }
  function count() {
    var n = Object.keys(state.selected).length;
    $("hqg-count").textContent = n + " selected";
    $("hqg-actions").hidden = state.items.length === 0;
  }
  /* Tick / untick the cards that are already on screen. Rebuilding the list here would collapse the page for a moment and
     throw the teacher back to the top, and would also reopen closed categories. */
  function syncSelection() {
    Array.prototype.forEach.call($("hqg-list").querySelectorAll(".hqb-card"), function (c) {
      var cb = c.querySelector('input[type="checkbox"]');
      if (cb.disabled) return;
      cb.checked = !!state.selected[c.getAttribute("data-id")];
      c.classList.toggle("sel", cb.checked);
    });
    count();
  }
  function card(q) {
    var ok = importable(q), done = !!state.added[q.id];
    var cb = el("input", { type: "checkbox", "aria-label": "Select question" });
    cb.disabled = !ok || done; cb.checked = !!state.selected[q.id];
    cb.addEventListener("change", function () { if (cb.checked) state.selected[q.id] = true; else delete state.selected[q.id]; cb.closest(".hqb-card").classList.toggle("sel", cb.checked); count(); });
    var opts = el("div", { class: "hqb-opts" }, ["A", "B", "C", "D"].map(function (k) {
      return el("div", { class: "hqb-opt" + (k === q.answer_key ? " correct" : ""), text: k + ". " + ((q.options || {})[k] || "") });
    }));
    var set = state.sets[q.set_id], c = q.category || {};
    var badges = el("div", { class: "hqb-badges" }, [
      q.teacher_review_status === "approved" ? badge("Teacher approved", "ok") : q.teacher_review_status === "rejected" ? badge("Rejected", "bad") : null,
      badge("Difficulty " + q.difficulty), c.class ? badge(c.class) : null, set ? badge(set.title) : null, done ? badge("Added to test", "ok") : null]);
    var src = el("div", { class: "hqb-src", text: istTime(q.created_at) });
    return el("div", { class: "hqb-card math-render" + (cb.checked ? " sel" : ""), "data-id": q.id }, [
      el("div", { class: "hqb-head" }, [cb, el("div", { class: "hqb-text", text: q.question_text })]), opts, badges, src]);
  }
  function render() {
    var list = $("hqg-list"); while (list.firstChild) list.removeChild(list.firstChild);
    group(state.items, $("hqg-by").value, state.sets).forEach(function (cat) {
      var box = el("details", { class: "hqg-cat", open: "open" }, [el("summary", { class: "hqg-cat-title", text: cat.name + " (" + cat.count + ")" })]);
      cat.subs.forEach(function (sub) {
        var all = el("button", { class: "btn btn-sm btn-outline", type: "button", text: "Select all usable" });
        all.addEventListener("click", function () { sub.items.forEach(function (q) { if (importable(q) && !state.added[q.id]) state.selected[q.id] = true; }); syncSelection(); });
        box.appendChild(el("div", { class: "hqg-sub" }, [el("div", { class: "hqg-sub-head" }, [el("strong", { text: sub.name + " (" + sub.items.length + ")" }), all])]));
        sub.items.forEach(function (q) { box.lastChild.appendChild(card(q)); });
      });
      list.appendChild(box);
    });
    if (window.renderMathIn) window.renderMathIn(list);
    count();
  }

  /* ---------- add to a draft test ---------- */
  function addSelected() {
    var test = $("hqg-test").value, ids = Object.keys(state.selected);
    if (!test) { say("Choose a draft test first.", "bad"); return; }
    if (!ids.length) { say("Select at least one question.", "bad"); return; }
    var picked = state.items.filter(function (q) { return state.selected[q.id] && importable(q); });
    var payload = picked.map(function (q) { return { id: q.id, question_text: q.question_text, options: q.options, correct_option: q.answer_key }; });
    $("hqg-add").disabled = true; say("Adding\u2026");
    fetch(root.dataset.importUrl.replace(/0$/, test), { method: "POST", credentials: "same-origin", headers: { "X-CSRFToken": CSRF, "Content-Type": "application/json" },
          body: JSON.stringify({ questions: payload, marks: parseInt($("hqg-marks").value, 10) || 1 }) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { if (!r.ok || j.ok === false) throw new Error(j.error || "Request failed (" + r.status + ")"); return j; }); })
      .then(function (j) {
        (j.results || []).forEach(function (x) { if (x.status === "added" || x.status === "skipped") { delete state.selected[x.id]; if (x.status === "added") state.added[x.id] = true; } });
        say("Added " + j.added + " to \u201C" + j.test.title + "\u201D. Already there: " + j.skipped + ". Rejected: " + j.rejected + ".", j.rejected ? "bad" : "ok");
        render();
        if (j.added) document.dispatchEvent(new CustomEvent("hybrid:imported", { detail: { added: j.added, test: j.test } }));
      }).catch(function (e) { say(e.message, "bad"); }).then(function () { $("hqg-add").disabled = false; });
  }

  ["hqg-class", "hqg-subject"].forEach(function (id) { $(id).addEventListener("change", function () { cascade(); load(false); }); });
  ["hqg-chapter", "hqg-set", "hqg-diff", "hqg-status", "hqg-from", "hqg-to"].forEach(function (id) { $(id).addEventListener("change", function () { load(false); }); });
  $("hqg-by").addEventListener("change", render);
  var timer; $("hqg-q").addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(function () { load(false); }, 350); });
  $("hqg-more").addEventListener("click", function () { load(true); });
  $("hqg-add").addEventListener("click", addSelected);
  $("hqg-clear").addEventListener("click", function () { state.selected = {}; syncSelection(); });
  loadCategories().then(loadSets).then(function () { return load(false); }).catch(function (e) { say(e.message, "bad"); });
})();
