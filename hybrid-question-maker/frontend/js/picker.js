// Class -> Subject -> Chapter -> Topic selector. Every level lists ONLY the children of the level above it (the server enforces the
// same rule), so unrelated subjects/chapters can never be combined. Used by Generate, Question Sets, Search and Categories.

import { h, select } from "./ui.js";

const LEVELS = [
  { kind: "class", id: "classId", label: "Class", all: "All classes", ask: "Choose a class" },
  { kind: "subject", id: "subjectId", label: "Subject", all: "All subjects", ask: "Choose a subject", parent: "classId" },
  { kind: "chapter", id: "chapterId", label: "Chapter", all: "All chapters", ask: "Choose a chapter", parent: "subjectId" },
  { kind: "topic", id: "topicId", label: "Topic (optional)", all: "All topics of the chapter", ask: "Any topic", parent: "chapterId" },
];

/**
 * @param {import("./api.js").ApiClient} client
 * @param {{allowAdd?: boolean, filterMode?: boolean, onChange?: () => void}} opts
 *   filterMode: placeholders say "All ..." (for searching); otherwise they say "Choose ..." (for generating)
 */
export function createPicker(client, opts = {}) {
  const st = { lists: { class: [], subject: [], chapter: [], topic: [] }, classId: "", subjectId: "", chapterId: "", topicId: "", adding: null, message: "", loading: new Set() };
  const el = h("div", { class: "picker", "data-role": "picker" });

  const level = (kind) => LEVELS.find((l) => l.kind === kind);
  const below = (kind) => LEVELS.slice(LEVELS.findIndex((l) => l.kind === kind) + 1);

  async function load(kind) {
    const lv = level(kind);
    const parent = lv.parent ? st[lv.parent] : "";
    if (lv.parent && !parent) { st.lists[kind] = []; return; }
    st.loading.add(kind); draw();
    try {
      const params = lv.parent ? { kind, parent_id: parent, counts: "false" } : { kind, counts: "false" };
      st.lists[kind] = (await client.categories(params)).categories;
    } catch (e) {
      st.lists[kind] = [];
      st.message = e.message || "The list could not be loaded.";
    } finally { st.loading.delete(kind); draw(); }
  }

  async function choose(kind, id) {
    const lv = level(kind);
    st[lv.id] = id;
    for (const b of below(kind)) { st[b.id] = ""; st.lists[b.kind] = []; }
    st.adding = null; st.message = "";
    draw(); opts.onChange?.();
    const next = below(kind)[0];
    if (id && next) await load(next.kind);
  }

  async function add(kind, name) {
    const lv = level(kind);
    name = name.trim();
    if (!name) { st.message = "Type a name first."; return draw(); }
    try {
      const c = await client.createCategory({ kind, parent_id: st[lv.parent], name });
      st.adding = null; st.message = "";
      await load(kind);
      await choose(kind, c.id);
    } catch (e) {
      st.message = e.code === "duplicate_category" ? `“${name}” already exists here - choose it from the list.` : (e.message || "Could not add it.");
      draw();
    }
  }

  function field(lv) {
    const parentOk = !lv.parent || st[lv.parent];
    const list = st.lists[lv.kind];
    const noun = lv.kind;
    const control = select(list.map((c) => ({ value: c.id, label: c.name })), st[lv.id], (v) => choose(lv.kind, v),
      { placeholder: opts.filterMode ? lv.all : lv.ask, disabled: !parentOk || st.loading.has(lv.kind), label: lv.label, id: `pick-${lv.kind}` });
    const canAdd = opts.allowAdd && lv.kind !== "class" && parentOk;
    const adding = st.adding === lv.kind;
    return h("div", { class: "field", "data-field": lv.kind },
      h("label", { for: `pick-${lv.kind}` }, lv.label),
      h("div", { class: "row" }, control,
        canAdd && !adding ? h("button", { class: "btn small", type: "button", "data-role": `add-${noun}`, onclick: () => { st.adding = lv.kind; st.message = ""; draw(); } }, `+ New ${noun}`) : null),
      parentOk && !st.loading.has(lv.kind) && list.length === 0 && lv.parent
        ? h("p", { class: "hint", "data-role": `empty-${noun}` }, `No ${noun}s here yet.${opts.allowAdd ? ` Use “New ${noun}” to add one.` : ""}`) : null,
      adding ? addForm(lv) : null);
  }

  function addForm(lv) {
    const input = h("input", { class: "input", type: "text", maxlength: "120", placeholder: `Name of the new ${lv.kind}`, "aria-label": `New ${lv.kind} name`, "data-role": `new-${lv.kind}-name` });
    queueMicrotask(() => input.focus?.());
    return h("div", { class: "row add-form" }, input,
      h("button", { class: "btn small primary", type: "button", "data-role": `save-${lv.kind}`, onclick: () => add(lv.kind, input.value) }, "Add"),
      h("button", { class: "btn small", type: "button", onclick: () => { st.adding = null; draw(); } }, "Cancel"));
  }

  function draw() {
    el.replaceChildren(...LEVELS.filter((l) => opts.topic !== false || l.kind !== "topic").map(field),
      st.message ? h("p", { class: "banner bad", role: "alert", "data-role": "picker-message" }, st.message) : null);
  }

  draw();
  const ready = load("class");
  return {
    el, ready, state: st,
    get value() { return { class_id: st.classId, subject_id: st.subjectId, chapter_id: st.chapterId, topic_id: st.topicId }; },
    /** the selected category ids as query parameters (only the chosen levels) */
    get params() { const v = this.value; return Object.fromEntries(Object.entries(v).filter(([, x]) => x)); },
    async setValues(v) { // used when a saved set is opened for a new selection
      await choose("class", v.class_id || ""); if (v.subject_id) await choose("subject", v.subject_id);
      if (v.chapter_id) await choose("chapter", v.chapter_id); if (v.topic_id) await choose("topic", v.topic_id);
    },
    async reload() { await load("class"); for (const l of LEVELS.slice(1)) if (st[l.parent]) await load(l.kind); },
    reset() { return choose("class", ""); },
    choose,
  };
}
