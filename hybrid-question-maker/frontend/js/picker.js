// Class -> Subject -> Chapter -> Topic selector. Every level lists ONLY the children of the level above it (the server enforces the
// same rule), so unrelated subjects/chapters can never be combined. Used by Generate, Question Sets, Search and Categories.

import { h, select } from "./ui.js";
import { CHAPTERS } from "./chapters.js";

// Math Class is a Mathematics site: the subject is never asked. These names count as the Mathematics subject.
const MATH_NAMES = ["mathematics", "math", "maths", "গণিত"];
const key = (s) => String(s).trim().toLowerCase().replace(/\s+/g, " ");

const LEVELS = [
  { kind: "class", id: "classId", label: "Class", all: "All classes", ask: "Choose a class" },
  { kind: "chapter", id: "chapterId", label: "Chapter", all: "All chapters", ask: "Choose a chapter", parent: "classId" },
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

  const classNo = () => st.lists.class.find((c) => c.id === st.classId)?.class_number;

  async function mathSubjects() {
    const all = (await client.categories({ kind: "subject", parent_id: st.classId, counts: "false" })).categories;
    return all.filter((c) => MATH_NAMES.includes(key(c.name))).sort((a, b) => MATH_NAMES.indexOf(key(a.name)) - MATH_NAMES.indexOf(key(b.name)));
  }

  async function load(kind) {
    const lv = level(kind);
    const parent = lv.parent ? st[lv.parent] : "";
    if (lv.parent && !parent) { st.lists[kind] = []; return; }
    st.loading.add(kind); draw();
    try {
      if (kind === "class") {
        st.lists.class = (await client.categories({ kind, counts: "false" })).categories.filter((c) => !c.class_number || c.class_number >= 6);
      } else if (kind === "chapter") {
        const found = [];
        for (const s of await mathSubjects()) found.push(...(await client.categories({ kind, parent_id: s.id, counts: "false" })).categories);
        st.lists.chapter = found;
      } else {
        st.lists[kind] = (await client.categories({ kind, parent_id: parent, counts: "false" })).categories;
      }
    } catch (e) {
      st.lists[kind] = [];
      st.message = e.message || "The list could not be loaded.";
    } finally { st.loading.delete(kind); draw(); }
  }

  async function choose(kind, id) {
    if (kind === "chapter" && id.startsWith("preset:")) return add("chapter", CHAPTERS[classNo()][Number(id.slice(7))]);
    const lv = level(kind);
    st[lv.id] = id;
    if (kind === "chapter") st.subjectId = st.lists.chapter.find((c) => c.id === id)?.parent_id ?? "";
    if (kind === "class") st.subjectId = "";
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
      let parent = st[lv.parent];
      if (kind === "chapter") {
        const [subject] = await mathSubjects();
        parent = (subject ?? await client.createCategory({ kind: "subject", parent_id: st.classId, name: "Mathematics" })).id;
      }
      const c = await client.createCategory({ kind, parent_id: parent, name });
      st.adding = null; st.message = "";
      await load(kind);
      await choose(kind, c.id);
    } catch (e) {
      st.message = e.code === "duplicate_category" ? `“${name}” already exists here - choose it from the list.` : (e.message || "Could not add it.");
      draw();
    }
  }

  // The book's chapters in book order (saved ones use their real id), followed by the teacher's own chapters.
  function options(kind) {
    const saved = st.lists[kind].map((c) => ({ value: c.id, label: c.name }));
    const book = kind === "chapter" ? CHAPTERS[classNo()] : null;
    if (!book) return saved;
    const byName = new Map(saved.map((o) => [key(o.label), o]));
    const out = [];
    book.forEach((name, i) => {
      const own = byName.get(key(name));
      if (own) { byName.delete(key(name)); out.push({ value: own.value, label: `${i + 1}. ${own.label}` }); }
      else if (opts.allowAdd) out.push({ value: `preset:${i}`, label: `${i + 1}. ${name}` });
    });
    return [...out, ...byName.values()];
  }

  function field(lv) {
    const parentOk = !lv.parent || st[lv.parent];
    const noun = lv.kind;
    const choices = options(lv.kind);
    const control = select(choices, st[lv.id], (v) => choose(lv.kind, v),
      { placeholder: opts.filterMode ? lv.all : lv.ask, disabled: !parentOk || st.loading.has(lv.kind), label: lv.label, id: `pick-${lv.kind}` });
    const canAdd = opts.allowAdd && lv.kind !== "class" && parentOk;
    const adding = st.adding === lv.kind;
    return h("div", { class: "field", "data-field": lv.kind },
      h("label", { for: `pick-${lv.kind}` }, lv.label),
      h("div", { class: "row" }, control,
        canAdd && !adding ? h("button", { class: "btn small", type: "button", "data-role": `add-${noun}`, onclick: () => { st.adding = lv.kind; st.message = ""; draw(); } }, `+ New ${noun}`) : null),
      parentOk && !st.loading.has(lv.kind) && choices.length === 0 && lv.parent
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
      await choose("class", v.class_id || "");
      if (v.chapter_id) await choose("chapter", v.chapter_id); if (v.topic_id) await choose("topic", v.topic_id);
    },
    async reload() { await load("class"); for (const l of LEVELS.slice(1)) if (st[l.parent]) await load(l.kind); },
    reset() { return choose("class", ""); },
    choose,
  };
}
