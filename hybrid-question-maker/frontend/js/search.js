// Category-wise question search: Class -> Subject -> Chapter -> Topic plus difficulty, verification status and creation date (Indian
// calendar days). All filters work together; the server compares stable category ids, never names.

import { h, select, statusPill, DIFFICULTY_NAMES, VERIFICATION_LABEL } from "./ui.js";
import { createPicker } from "./picker.js";
import { formatIST, istDate } from "./time.js";

const PAGE = 10;
const LETTERS = ["A", "B", "C", "D"];
const GROUPS = [["difficulty", "Difficulty"], ["date", "Date (IST)"], ["class", "Class"]];

/** Category (subject > chapter > topic) first, then the chosen second level. Categories never mix; an undated question stays undated. */
export function groupQuestions(questions, by) {
  const cats = new Map();
  for (const q of questions) {
    const c = q.category || {};
    const cat = [c.subject, c.chapter, c.topic].filter(Boolean).join(" › ") || "Uncategorised";
    const sub = by === "date" ? (q.created_at ? istDate(q.created_at) : "No date") : by === "class" ? (c.class || "No class") : `Level ${q.difficulty}`;
    if (!cats.has(cat)) cats.set(cat, new Map());
    const m = cats.get(cat);
    if (!m.has(sub)) m.set(sub, []);
    m.get(sub).push(q);
  }
  return [...cats.entries()].sort((a, b) => a[0].localeCompare(b[0])).map(([name, m]) => ({ name, subs: [...m.entries()].map(([label, items]) => ({ label, items })), count: [...m.values()].reduce((n, x) => n + x.length, 0) }));
}

export function createSearchView(ctx) {
  const { client } = ctx;
  const st = { difficulty: "", status: "", from: "", to: "", text: "", by: "difficulty", skip: 0, result: null, loading: false, error: "", timer: null };
  const picker = createPicker(client, { filterMode: true, onChange: () => { st.skip = 0; run(); } });
  const el = h("main", { class: "page", "data-role": "search" });

  function params() {
    return { ...picker.params, difficulty: st.difficulty, status: st.status, created_from: st.from, created_to: st.to, q: st.text.trim(), limit: PAGE, skip: st.skip || "" };
  }

  async function run() {
    st.loading = true; st.error = ""; draw();
    try { st.result = await client.searchQuestions(params()); } catch (e) { st.error = e.message; st.result = null; }
    st.loading = false; draw();
  }

  function clearAll() { Object.assign(st, { difficulty: "", status: "", from: "", to: "", text: "", skip: 0 }); picker.reset().then(run); }

  function filters() {
    return h("section", { class: "card" }, h("h2", {}, "Find questions"), picker.el,
      h("div", { class: "row wrap" },
        h("div", { class: "field" }, h("label", { for: "s-diff" }, "Difficulty"), select(DIFFICULTY_NAMES.map((n, i) => ({ value: String(i + 1), label: `${i + 1} · ${n}` })), st.difficulty, (v) => { st.difficulty = v; st.skip = 0; run(); }, { placeholder: "Any", id: "s-diff", label: "Difficulty" })),
        h("div", { class: "field" }, h("label", { for: "s-status" }, "Verification"), select(Object.entries(VERIFICATION_LABEL).map(([value, label]) => ({ value, label })), st.status, (v) => { st.status = v; st.skip = 0; run(); }, { placeholder: "Any", id: "s-status", label: "Verification" })),
        h("div", { class: "field" }, h("label", { for: "s-from" }, "Created from (IST date)"), h("input", { class: "input", type: "date", id: "s-from", value: st.from, onchange: (e) => { st.from = e.target.value; st.skip = 0; run(); } })),
        h("div", { class: "field" }, h("label", { for: "s-to" }, "to (IST date)"), h("input", { class: "input", type: "date", id: "s-to", value: st.to, onchange: (e) => { st.to = e.target.value; st.skip = 0; run(); } })),
        h("div", { class: "field" }, h("label", { for: "s-text" }, "Words in the question"), h("input", { class: "input", type: "search", id: "s-text", value: st.text, maxlength: "100", oninput: (e) => { st.text = e.target.value; st.skip = 0; clearTimeout(st.timer); st.timer = setTimeout(run, 350); } }))),
      h("div", { class: "actions" }, h("button", { class: "btn", type: "button", "data-role": "clear", onclick: clearAll }, "Clear filters")));
  }

  const card = (q) => h("article", { class: "qcard", "data-question": q.id },
        h("div", { class: "qhead" }, statusPill(q.verification_status), h("span", { class: "muted" }, `${q.category.path} · Level ${q.difficulty} ${DIFFICULTY_NAMES[q.difficulty - 1]} · ${formatIST(q.created_at)}`)),
        h("p", { class: "qtext" }, q.question_text),
        h("ul", { class: "options" }, LETTERS.map((l) => h("li", { class: l === q.answer_key ? "correct" : "" }, h("span", { class: "letter" }, `${l}.`), " ", q.options[l], l === q.answer_key ? " ✓" : ""))),
        h("div", { class: "actions" }, h("button", { class: "btn small", type: "button", "data-role": "open-set", onclick: () => ctx.openSet(q.set_id) }, "Open its question set")));

  function results() {
    const r = st.result;
    if (st.loading && !r) return h("p", { class: "muted", "data-role": "loading" }, "Searching…");
    if (st.error) return h("p", { class: "banner bad", role: "alert", "data-role": "error" }, st.error);
    if (!r || r.questions.length === 0) return h("p", { class: "empty", "data-role": "empty" }, "No questions match these filters.");
    return h("div", {}, h("p", { class: "muted", "data-role": "count" }, `${r.total} question${r.total === 1 ? "" : "s"} found`),
      h("div", { class: "field" }, h("label", { for: "s-by" }, "Group inside each category by"), select(GROUPS.map(([value, label]) => ({ value, label })), st.by, (v) => { st.by = v; draw(); }, { id: "s-by", label: "Group by" })),
      h("div", { class: "stack" }, groupQuestions(r.questions, st.by).map((g) => h("section", { class: "qgroup", "data-category": g.name },
        h("h3", {}, `${g.name} (${g.count})`),
        ...g.subs.map((sg) => h("div", { class: "qsub" }, h("h4", { class: "muted" }, `${sg.label} (${sg.items.length})`), ...sg.items.map(card)))))),
      r.total > PAGE ? h("div", { class: "row pager", "data-role": "pager" },
        h("button", { class: "btn small", type: "button", disabled: st.skip === 0, onclick: () => { st.skip = Math.max(0, st.skip - PAGE); run(); } }, "Previous"),
        h("span", { class: "muted" }, `${st.skip + 1}-${Math.min(st.skip + PAGE, r.total)} of ${r.total}`),
        h("button", { class: "btn small", type: "button", disabled: st.skip + PAGE >= r.total, onclick: () => { st.skip += PAGE; run(); } }, "Next")) : null);
  }

  function draw() { el.replaceChildren(filters(), h("section", { class: "card" }, results())); }
  draw();
  picker.ready.then(run);
  return { el, state: st, run, picker, refresh: () => picker.reload().then(run), destroy() { clearTimeout(st.timer); } };
}
