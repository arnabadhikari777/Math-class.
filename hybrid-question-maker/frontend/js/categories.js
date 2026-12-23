// Category management (Teacher): Class -> Subject -> Chapter -> Topic. Names can be changed without losing any question (questions
// store ids). Categories with questions are archived, never silently deleted.

import { h, select, pill } from "./ui.js";

const CHILD = { class: "subject", subject: "chapter", chapter: "topic" };
const PARENT_KIND = { subject: "class", chapter: "subject", topic: "chapter" };
const KIND_LABEL = { class: "Class", subject: "Subject", chapter: "Chapter", topic: "Topic" };

const SAMPLE = `{
  "format": "hqm-curriculum/1",
  "source": "Where this list comes from (your own note)",
  "classes": [
    { "class": 5, "subjects": [
      { "name": "Mathematics", "chapters": [
        { "name": "Your chapter name", "topics": ["First topic", "Second topic"] }
      ] }
    ] }
  ]
}`;

export function createCategoriesView(ctx) {
  const { client } = ctx;
  const confirmFn = ctx.env?.confirm ?? ((m) => globalThis.confirm(m));
  const st = { classes: [], classId: "", items: [], q: "", archived: false, loading: false, error: "", notice: "", editing: null, adding: null, importOpen: false, importText: "", importReport: null, busy: false, parents: [], timer: null };
  const el = h("main", { class: "page", "data-role": "categories" });

  async function loadClasses() {
    try { st.classes = (await client.categories({ kind: "class", counts: "true" })).categories.filter((c) => !c.class_number || c.class_number >= 6); if (!st.classId && st.classes.length) st.classId = (st.classes.find((c) => c.class_number === 10) ?? st.classes[0]).id; } catch (e) { st.error = e.message; }
    await loadItems();
  }

  async function loadItems() {
    if (!st.classId) return draw();
    st.loading = true; draw();
    try { st.items = (await client.categories({ class_id: st.classId, q: st.q.trim(), include_archived: st.archived ? "true" : "", counts: "true" })).categories.filter((c) => c.kind !== "class"); st.error = ""; }
    catch (e) { st.error = e.message; st.items = []; }
    st.loading = false; draw();
  }

  async function act(fn, done) {
    st.busy = true; st.error = ""; st.notice = ""; draw();
    try { await fn(); if (done) st.notice = done; st.editing = null; st.adding = null; await loadItems(); await refreshCounts(); }
    catch (e) {
      st.error = e.code === "category_in_use" ? `${e.message} Archive it instead - archived categories are hidden but keep their questions.` : e.message;
    }
    st.busy = false; draw();
  }
  async function refreshCounts() { try { st.classes = (await client.categories({ kind: "class", counts: "true" })).categories.filter((c) => !c.class_number || c.class_number >= 6); } catch { /* the list is still usable */ } }

  const cls = () => st.classes.find((c) => c.id === st.classId);

  // ---- rows ---------------------------------------------------------------------------------------------------
  function tree(parentId, depth) {
    return st.items.filter((c) => c.parent_id === parentId).flatMap((c) => [row(c, depth), ...tree(c.id, depth + 1)]);
  }

  function row(c, depth) {
    const archived = c.status === "archived";
    return h("li", { class: `crow d${Math.min(depth, 3)}${archived ? " archived" : ""}`, "data-category": c.id, "data-kind": c.kind },
      h("div", { class: "crow-main" }, h("span", { class: "ckind" }, KIND_LABEL[c.kind]), h("strong", { class: "cname" }, c.name), archived ? pill("Archived", "muted") : null,
        h("span", { class: "muted" }, `${c.question_count} question${c.question_count === 1 ? "" : "s"}${c.child_count ? ` · ${c.child_count} inside` : ""}`)),
      c.description ? h("p", { class: "muted cdesc" }, c.description) : null,
      h("div", { class: "row wrap" },
        h("button", { class: "btn small", type: "button", "data-role": "edit", disabled: st.busy, onclick: () => startEdit(c) }, "Edit"),
        CHILD[c.kind] && !archived ? h("button", { class: "btn small", type: "button", "data-role": "add-child", disabled: st.busy, onclick: () => { st.adding = { parent: c.id, kind: CHILD[c.kind] }; st.editing = null; draw(); } }, `+ ${KIND_LABEL[CHILD[c.kind]]}`) : null,
        archived ? h("button", { class: "btn small", type: "button", "data-role": "restore", disabled: st.busy, onclick: () => act(() => client.restoreCategory(c.id), "Restored.") }, "Restore")
          : h("button", { class: "btn small", type: "button", "data-role": "archive", disabled: st.busy, onclick: () => { if (confirmFn(`Archive “${c.name}”${c.child_count ? " and everything inside it" : ""}? It will be hidden from lists; its questions are kept.`)) act(() => client.archiveCategory(c.id), "Archived."); } }, "Archive"),
        h("button", { class: "btn small", type: "button", "data-role": "delete", disabled: st.busy, onclick: () => { if (confirmFn(`Delete “${c.name}” permanently? This only works when it contains nothing.`)) act(() => client.deleteCategory(c.id), "Deleted."); } }, "Delete")),
      st.editing?.id === c.id ? editForm(c) : null,
      st.adding?.parent === c.id ? addForm(c.id, st.adding.kind) : null);
  }

  async function startEdit(c) {
    st.editing = { id: c.id, parent: c.parent_id }; st.adding = null; st.parents = [];
    draw();
    if (PARENT_KIND[c.kind]) {
      try { st.parents = (await client.categories({ kind: PARENT_KIND[c.kind], counts: "false", ...(PARENT_KIND[c.kind] === "class" ? {} : {}) })).categories; } catch { /* moving is optional */ }
      draw();
    }
  }

  function editForm(c) {
    const name = h("input", { class: "input", type: "text", value: c.name, maxlength: "120", "aria-label": "Name", "data-role": "edit-name" });
    const desc = h("textarea", { class: "input", rows: "2", maxlength: "1000", "aria-label": "Description", "data-role": "edit-desc" }, c.description || "");
    const order = h("input", { class: "input", type: "number", value: String(c.order), min: "0", max: "100000", "aria-label": "Display order", "data-role": "edit-order" });
    let parent = c.parent_id;
    const move = PARENT_KIND[c.kind] && st.parents.length ? h("div", { class: "field" }, h("label", {}, `Belongs to (${KIND_LABEL[PARENT_KIND[c.kind]]})`),
      select(st.parents.map((p) => ({ value: p.id, label: p.path || p.name })), parent, (v) => { parent = v; }, { placeholder: "Keep as is", label: "Move to", id: "edit-parent" })) : null;
    return h("div", { class: "editbox", "data-role": "edit-form" },
      c.kind !== "class" ? h("div", { class: "field" }, h("label", {}, "Name"), name) : null,
      h("div", { class: "field" }, h("label", {}, "Description"), desc), h("div", { class: "field" }, h("label", {}, "Display order"), order), move,
      h("div", { class: "actions" },
        h("button", { class: "btn primary small", type: "button", "data-role": "save", disabled: st.busy, onclick: () => {
          const body = { description: desc.value, order: Number(order.value), version: c.version };
          if (c.kind !== "class") body.name = name.value;
          if (parent && parent !== c.parent_id) body.parent_id = parent;
          act(() => client.updateCategory(c.id, body), "Saved.");
        } }, "Save"), h("button", { class: "btn small", type: "button", onclick: () => { st.editing = null; draw(); } }, "Cancel")));
  }

  function addForm(parentId, kind) {
    const name = h("input", { class: "input", type: "text", maxlength: "120", placeholder: `Name of the new ${kind}`, "aria-label": `New ${kind} name`, "data-role": "add-name" });
    return h("div", { class: "editbox", "data-role": "add-form" }, name,
      h("button", { class: "btn primary small", type: "button", "data-role": "add-save", disabled: st.busy, onclick: () => act(() => client.createCategory({ kind, parent_id: parentId, name: name.value }), `${KIND_LABEL[kind]} added.`) }, "Add"),
      h("button", { class: "btn small", type: "button", onclick: () => { st.adding = null; draw(); } }, "Cancel"));
  }

  // ---- import -------------------------------------------------------------------------------------------------
  function importCard() {
    const ta = h("textarea", { class: "input mono", rows: "10", "aria-label": "Curriculum file contents", "data-role": "import-text", placeholder: SAMPLE }, st.importText);
    ta.addEventListener("input", () => { st.importText = ta.value; });
    return h("section", { class: "card" }, h("h2", {}, "Import a curriculum list"),
      h("p", { class: "muted" }, "Paste your own list of subjects, chapters and topics in the format shown. Nothing is guessed or invented: only what you paste is added, and importing the same list twice changes nothing."),
      h("button", { class: "btn small", type: "button", "data-role": "toggle-import", onclick: () => { st.importOpen = !st.importOpen; draw(); } }, st.importOpen ? "Hide" : "Show import box"),
      st.importOpen ? h("div", {}, ta, h("div", { class: "actions" }, h("button", { class: "btn primary", type: "button", "data-role": "run-import", disabled: st.busy, onclick: runImport }, "Import"))) : null,
      st.importReport ? h("div", { "data-role": "import-report" }, h("p", { class: "banner ok" }, `Added ${st.importReport.created.subject} subject(s), ${st.importReport.created.chapter} chapter(s), ${st.importReport.created.topic} topic(s). ${st.importReport.already_existed} already existed.`),
        st.importReport.errors.length ? h("ul", { class: "warnings" }, st.importReport.errors.map((e) => h("li", {}, e))) : null) : null);
  }

  async function runImport() {
    let doc;
    try { doc = JSON.parse(st.importText); } catch { st.error = "That is not a valid list: check the brackets and quotes against the example."; return draw(); }
    st.busy = true; st.error = ""; draw();
    try { st.importReport = await client.importCurriculum(doc); await refreshCounts(); await loadItems(); } catch (e) { st.error = e.message; st.importReport = null; }
    st.busy = false; draw();
  }

  // ---- page ---------------------------------------------------------------------------------------------------
  function draw() {
    const c = cls();
    const list = st.q.trim() ? h("ul", { class: "ctree" }, st.items.map((x) => h("li", { class: "crow", "data-category": x.id }, h("span", { class: "ckind" }, KIND_LABEL[x.kind]), " ", h("strong", {}, x.name), h("span", { class: "muted" }, `  ${x.path}`))))
      : h("ul", { class: "ctree", "data-role": "tree" }, tree(st.classId, 0));
    el.replaceChildren(
      h("section", { class: "card" }, h("h2", {}, "Categories"),
        h("p", { class: "muted" }, "Class → Subject → Chapter → Topic. Renaming never affects existing questions."),
        h("div", { class: "row wrap" },
          h("div", { class: "field" }, h("label", { for: "cat-class" }, "Class"), select(st.classes.map((x) => ({ value: x.id, label: `${x.name}${x.question_count ? ` (${x.question_count} questions)` : ""}` })), st.classId, (v) => { st.classId = v; st.editing = st.adding = null; loadItems(); }, { placeholder: "Choose a class", id: "cat-class", label: "Class" })),
          h("div", { class: "field" }, h("label", { for: "cat-q" }, "Search names"), h("input", { class: "input", type: "search", id: "cat-q", value: st.q, maxlength: "100", oninput: (e) => { st.q = e.target.value; clearTimeout(st.timer); st.timer = setTimeout(loadItems, 300); } })),
          h("label", { class: "check" }, h("input", { type: "checkbox", checked: st.archived, "data-role": "show-archived", onchange: (e) => { st.archived = e.target.checked; loadItems(); } }), " Show archived")),
        c ? h("div", { class: "actions" }, h("button", { class: "btn primary", type: "button", "data-role": "add-subject", disabled: st.busy || c.status !== "active", onclick: () => { st.adding = { parent: c.id, kind: "subject" }; st.editing = null; draw(); } }, "+ Add subject")) : null,
        st.adding?.parent === st.classId ? addForm(st.classId, "subject") : null,
        st.notice ? h("p", { class: "banner ok", role: "status", "data-role": "notice" }, st.notice) : null,
        st.error ? h("p", { class: "banner bad", role: "alert", "data-role": "error" }, st.error) : null,
        st.loading ? h("p", { class: "muted", "data-role": "loading" }, "Loading…")
          : st.items.length === 0 ? h("p", { class: "empty", "data-role": "empty" }, st.q.trim() ? "No category matches your search." : `No subjects yet for ${c?.name ?? "this class"}. Add a subject above, or import a list below.`) : list),
      importCard());
  }

  draw();
  loadClasses();
  return { el, state: st, refresh: loadClasses, destroy() { clearTimeout(st.timer); } };
}
