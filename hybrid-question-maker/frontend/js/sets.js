// Question Sets: list, open (teacher view with answer key and review), and test mode (preview / test-taking).

import { h, select, statusPill, pill, DIFFICULTY_NAMES, providerLabel } from "./ui.js";
import { createPicker } from "./picker.js";
import { formatIST } from "./time.js";

const LETTERS = ["A", "B", "C", "D"];
const PAGE = 10;

export function createSetsView(ctx) {
  const { client } = ctx;
  const confirmFn = ctx.env?.confirm ?? ((m) => globalThis.confirm(m));
  const st = { mode: "list", list: null, skip: 0, loading: false, error: "", difficulty: "", saved: false, from: "", to: "", detail: null, showKey: true, tab: "questions", attempt: null, current: 0, attempts: [], busy: false, editTitle: false };
  const picker = createPicker(client, { filterMode: true, onChange: () => { st.skip = 0; loadList(); } });
  const el = h("main", { class: "page", "data-role": "sets" });

  async function loadList() {
    st.loading = true; st.error = ""; draw();
    try {
      st.list = await client.qsets({ ...picker.params, difficulty: st.difficulty, saved: st.saved ? "true" : "", created_from: st.from, created_to: st.to, limit: PAGE, skip: st.skip || "" });
    } catch (e) { st.error = e.message; st.list = null; }
    st.loading = false; draw();
  }

  async function open(id) {
    st.mode = "detail"; st.tab = "questions"; st.error = ""; st.detail = null; st.attempt = null; st.attempts = []; draw();
    try { st.detail = await client.qset(id); st.attempts = (await client.attempts(id)).attempts; } catch (e) { st.error = e.message; }
    draw();
  }

  const refreshDetail = async () => { st.detail = await client.qset(st.detail.id); draw(); };
  const back = () => { st.mode = "list"; st.detail = null; st.attempt = null; loadList(); };

  async function act(fn) { st.busy = true; st.error = ""; draw(); try { await fn(); } catch (e) { st.error = e.message || "Something went wrong."; } st.busy = false; draw(); }

  // ---- list ---------------------------------------------------------------------------------------------------
  function filters() {
    return h("section", { class: "card" }, h("h2", {}, "My question sets"), picker.el,
      h("div", { class: "row wrap" },
        h("div", { class: "field" }, h("label", { for: "f-diff" }, "Difficulty"), select(DIFFICULTY_NAMES.map((n, i) => ({ value: String(i + 1), label: `${i + 1} · ${n}` })), st.difficulty, (v) => { st.difficulty = v; st.skip = 0; loadList(); }, { placeholder: "Any", id: "f-diff", label: "Difficulty" })),
        h("div", { class: "field" }, h("label", { for: "f-from" }, "Created from (IST date)"), h("input", { class: "input", type: "date", id: "f-from", value: st.from, onchange: (e) => { st.from = e.target.value; st.skip = 0; loadList(); } })),
        h("div", { class: "field" }, h("label", { for: "f-to" }, "to (IST date)"), h("input", { class: "input", type: "date", id: "f-to", value: st.to, onchange: (e) => { st.to = e.target.value; st.skip = 0; loadList(); } })),
        h("label", { class: "check" }, h("input", { type: "checkbox", checked: st.saved, onchange: (e) => { st.saved = e.target.checked; st.skip = 0; loadList(); } }), " Saved sets only")));
  }

  function listView() {
    const l = st.list;
    let body;
    if (st.loading && !l) body = h("p", { class: "muted", "data-role": "loading" }, "Loading…");
    else if (!l || l.sets.length === 0) body = h("p", { class: "empty", "data-role": "empty" }, st.error ? "" : "No question sets match. Create questions on the “Create questions” page, or change the filters.");
    else body = h("div", { class: "table-wrap" }, h("table", { "data-role": "set-table" }, h("thead", {}, h("tr", {}, ["Set", "Category", "Level", "Questions", "Status", "Created", ""].map((c) => h("th", { scope: "col" }, c)))),
      h("tbody", {}, l.sets.map((s) => h("tr", { "data-set": s.id },
        h("th", { scope: "row" }, s.saved ? "★ " : "", s.title),
        h("td", {}, s.category.path), h("td", {}, `${s.difficulty} · ${DIFFICULTY_NAMES[s.difficulty - 1]}`),
        h("td", {}, `${s.counts.total}${s.requested_count !== s.counts.total ? ` of ${s.requested_count}` : ""}`),
        h("td", {}, h("span", { class: "sub block" }, `${s.counts.verified} verified`), s.counts.needs_review ? h("span", { class: "sub block" }, `${s.counts.needs_review} to review`) : null),
        h("td", {}, formatIST(s.created_at)), h("td", {}, h("button", { class: "btn small", type: "button", "data-role": "open", onclick: () => open(s.id) }, "Open")))))));
    const pager = l && l.total > PAGE ? h("div", { class: "row pager", "data-role": "pager" },
      h("button", { class: "btn small", type: "button", disabled: st.skip === 0, onclick: () => { st.skip = Math.max(0, st.skip - PAGE); loadList(); } }, "Previous"),
      h("span", { class: "muted" }, `${st.skip + 1}-${Math.min(st.skip + PAGE, l.total)} of ${l.total}`),
      h("button", { class: "btn small", type: "button", disabled: st.skip + PAGE >= l.total, onclick: () => { st.skip += PAGE; loadList(); } }, "Next")) : null;
    return [filters(), h("section", { class: "card" }, st.error ? h("p", { class: "banner bad", role: "alert" }, st.error) : null, body, pager)];
  }

  // ---- detail -------------------------------------------------------------------------------------------------
  function verificationDetails(q) {
    const v = q.verification_details || {};
    const eng = (name, e) => e ? h("li", {}, h("strong", {}, `${name}: `), ({ confirmed: "confirmed the answer", contradicted: "found a problem", not_checkable: "could not check this kind of question", error: "was unavailable" })[e.verdict] ?? e.verdict,
      e.matching_options?.length ? ` (matching option: ${e.matching_options.join(", ")})` : "", e.computed ? ` · computed ${e.computed}` : "",
      (e.evidence || []).length ? h("div", { class: "sub" }, e.evidence.slice(0, 6).join(" · ")) : null, e.error ? h("div", { class: "sub" }, e.error) : null) : null;
    return h("details", { class: "vdetails" }, h("summary", {}, "Verification details"),
      h("p", {}, v.reason), h("ul", {}, eng("Verification engine 1", v.rust), eng("Verification engine 2", v.cpp)),
      q.generation_provider || q.generation_model ? h("p", { class: "muted", "data-role": "written-by" }, `Written by ${q.generation_provider ? providerLabel(q.generation_provider) : "AI"}${q.generation_model ? ` · ${q.generation_model}` : ""}`) : null,
      h("p", { class: "muted" }, `Answer proposed by the AI: ${q.proposed_correct_answer}${q.final_verified_answer ? ` · Final answer: ${q.final_verified_answer}` : " · No final answer established yet"} · Checked ${formatIST(v.checked_at)}`),
      (q.answer_history || []).length ? h("ul", { class: "muted" }, q.answer_history.map((c) => h("li", {}, `${formatIST(c.at)} · ${c.by === "teacher" ? "Teacher" : "System"}: ${c.from || "none"} → ${c.to} (${c.reason})`))) : null);
  }

  function questionCard(q) {
    const key = q.answer_key;
    return h("article", { class: `qcard${q.teacher_review_status === "rejected" ? " rejected" : ""}`, "data-question": q.id },
      h("div", { class: "qhead" }, h("strong", { class: "qnum" }, `Q${q.number}.`), statusPill(q.verification_status),
        q.teacher_review_status !== "pending" ? pill(q.teacher_review_status === "approved" ? "Teacher approved" : "Left out of tests", q.teacher_review_status === "approved" ? "ok" : "muted") : null),
      h("p", { class: "qtext" }, q.question_text),
      h("ul", { class: "options" }, LETTERS.map((l) => h("li", { class: st.showKey && l === key ? "correct" : "", "data-option": l }, h("span", { class: "letter" }, `${l}.`), " ", q.options[l], st.showKey && l === key ? h("span", { class: "tick" }, " ✓ correct answer") : null))),
      st.showKey && q.explanation ? h("p", { class: "muted" }, `Explanation: ${q.explanation}`) : null,
      st.showKey ? verificationDetails(q) : null,
      st.showKey ? h("div", { class: "row wrap review", "data-role": "review" },
        h("span", { class: "muted" }, "Answer key:"),
        LETTERS.map((l) => h("button", { class: `btn small${l === key ? " primary" : ""}`, type: "button", "data-role": `set-${l}`, disabled: st.busy, title: `Make ${l} the correct answer`, onclick: () => review(q, "set_answer", l) }, l)),
        q.teacher_review_status !== "approved" ? h("button", { class: "btn small", type: "button", "data-role": "approve", disabled: st.busy, onclick: () => review(q, "approve") }, "Approve answer") : null,
        q.teacher_review_status !== "rejected" ? h("button", { class: "btn small", type: "button", "data-role": "reject", disabled: st.busy, onclick: () => review(q, "reject") }, "Leave out of tests") : h("button", { class: "btn small", type: "button", disabled: st.busy, onclick: () => review(q, "reset") }, "Put back")) : null);
  }

  const review = (q, action, answer) => act(async () => { await client.reviewQuestion(q.id, { action, answer }); st.detail = await client.qset(st.detail.id); });

  function keyTable() {
    return h("div", { class: "table-wrap" }, h("table", { "data-role": "answer-key" }, h("thead", {}, h("tr", {}, ["No.", "Answer", "Based on", "Status"].map((c) => h("th", { scope: "col" }, c)))),
      h("tbody", {}, st.detail.questions.map((q) => h("tr", {}, h("th", { scope: "row" }, String(q.number)), h("td", {}, q.answer_key),
        h("td", {}, { verified: "Checked by both engines", teacher_confirmed: "Teacher decision", proposed_by_ai: "Proposed by the AI (not confirmed)" }[q.answer_key_basis]), h("td", {}, statusPill(q.verification_status), q.teacher_review_status === "rejected" ? " (left out of tests)" : ""))))));
  }

  function detailView() {
    const d = st.detail;
    if (!d) return [h("p", { class: "muted", "data-role": "loading" }, st.error || "Loading…")];
    const c = d.counts;
    return [h("section", { class: "card", "data-role": "set-header" },
      h("div", { class: "row between" }, h("button", { class: "btn small", type: "button", "data-role": "back", onclick: back }, "← All sets"),
        h("div", { class: "row" },
          h("button", { class: "btn small", type: "button", "data-role": "toggle-saved", disabled: st.busy, "aria-pressed": String(d.saved), onclick: () => act(async () => { await client.updateQSet(d.id, { saved: !d.saved }); await refreshDetail(); }) }, d.saved ? "★ Saved" : "☆ Save for later"),
          h("button", { class: "btn small", type: "button", "data-role": "delete", onclick: () => { if (confirmFn(`Delete this set and its ${c.total} questions? This cannot be undone.`)) act(async () => { await client.deleteQSet(d.id); back(); }); } }, "Delete"))),
      st.editTitle ? titleForm(d) : h("h2", { "data-role": "set-title" }, d.title, " ", h("button", { class: "btn small", type: "button", "data-role": "rename", onclick: () => { st.editTitle = true; draw(); } }, "Rename")),
      h("p", { class: "muted" }, `${d.category.path} · Level ${d.difficulty} ${DIFFICULTY_NAMES[d.difficulty - 1]}`),
      h("p", { class: "muted", "data-role": "set-created" }, `Created ${formatIST(d.created_at)} · ${c.total} questions${d.status === "partial" ? ` (${d.requested_count} were requested)` : ""}`),
      h("ul", { class: "chips" }, [["Verified", c.verified, "ok"], ["Needs review", c.needs_review, "warn"], ["Not verified", c.unverified, "muted"], ["Verification error", c.verification_error, "bad"], ["Left out of tests", c.rejected, "muted"]].filter(([, n]) => n).map(([l, n, t]) => h("li", { class: `pill ${t}` }, `${l}: ${n}`))),
      h("div", { class: "actions" },
        h("button", { class: "btn primary", type: "button", "data-role": "start-test", disabled: st.busy, onclick: startTest }, "Take a test"),
        h("button", { class: `btn${st.tab === "questions" ? " on" : ""}`, type: "button", "data-role": "tab-questions", onclick: () => { st.tab = "questions"; draw(); } }, "Questions"),
        h("button", { class: `btn${st.tab === "key" ? " on" : ""}`, type: "button", "data-role": "tab-key", onclick: () => { st.tab = "key"; draw(); } }, "Answer key"),
        st.tab === "questions" ? h("label", { class: "check" }, h("input", { type: "checkbox", checked: st.showKey, "data-role": "show-key", onchange: (e) => { st.showKey = e.target.checked; draw(); } }), " Show answers") : null),
      st.error ? h("p", { class: "banner bad", role: "alert", "data-role": "error" }, st.error) : null),
    st.tab === "key" ? h("section", { class: "card" }, h("h2", {}, "Answer key (teacher only)"), keyTable())
      : h("section", { class: "stack", "data-role": "questions" }, d.questions.map(questionCard)),
    st.attempts.length ? h("section", { class: "card", "data-role": "attempts" }, h("h2", {}, "Earlier tests"),
      h("ul", {}, st.attempts.map((a) => h("li", {}, a.status === "submitted" ? `${formatIST(a.submitted_at)} · score ${a.correct}/${a.total}` : `${formatIST(a.started_at)} · not submitted`)))) : null];
  }

  function titleForm(d) {
    const input = h("input", { class: "input", type: "text", value: d.title, maxlength: "200", "aria-label": "Set title", "data-role": "title-input" });
    return h("div", { class: "row" }, input,
      h("button", { class: "btn small primary", type: "button", "data-role": "save-title", onclick: () => act(async () => { await client.updateQSet(d.id, { title: input.value }); st.editTitle = false; await refreshDetail(); }) }, "Save"),
      h("button", { class: "btn small", type: "button", onclick: () => { st.editTitle = false; draw(); } }, "Cancel"));
  }

  // ---- test mode ----------------------------------------------------------------------------------------------
  const startTest = () => act(async () => { st.attempt = await client.startTest(st.detail.id); st.current = 0; st.mode = "test"; });

  const choose = (qid, opt) => act(async () => {
    const same = st.attempt.answers[qid] === opt;
    st.attempt = await client.saveAnswer(st.attempt.id, qid, same ? "" : opt);
  });

  function testView() {
    const a = st.attempt;
    if (a.status === "submitted") return resultView();
    const q = a.questions[st.current];
    const answered = (qq) => Boolean(a.answers[qq.id]);
    const unanswered = a.questions.filter((x) => !answered(x)).map((x) => x.number);
    return [h("section", { class: "card", "data-role": "test" },
      h("div", { class: "row between" }, h("h2", {}, a.set_title), h("span", { class: "muted", "data-role": "test-progress" }, `${a.questions.length - unanswered.length} of ${a.questions.length} answered`)),
      h("div", { class: "navgrid", role: "navigation", "aria-label": "Questions" }, a.questions.map((x, i) => h("button", { class: `nav${i === st.current ? " cur" : ""}${answered(x) ? " done" : ""}`, type: "button", "data-nav": String(x.number), "aria-current": i === st.current ? "true" : null, "aria-label": `Question ${x.number}${answered(x) ? ", answered" : ", not answered"}`, onclick: () => { st.current = i; draw(); } }, String(x.number)))),
      h("article", { class: "qcard", "data-role": "test-question" }, h("p", { class: "qtext" }, h("strong", {}, `Q${q.number}. `), q.question_text),
        h("div", { class: "choices", role: "radiogroup", "aria-label": `Question ${q.number}` }, LETTERS.map((l) => h("button", { class: `choice${a.answers[q.id] === l ? " picked" : ""}`, type: "button", role: "radio", "aria-checked": String(a.answers[q.id] === l), "data-choice": l, disabled: st.busy, onclick: () => choose(q.id, l) }, h("span", { class: "letter" }, `${l}.`), " ", q.options[l])))),
      h("div", { class: "row between" },
        h("button", { class: "btn", type: "button", "data-role": "prev", disabled: st.current === 0, onclick: () => { st.current--; draw(); } }, "Previous"),
        h("button", { class: "btn", type: "button", "data-role": "next", disabled: st.current === a.questions.length - 1, onclick: () => { st.current++; draw(); } }, "Next")),
      unanswered.length ? h("p", { class: "hint", "data-role": "unanswered" }, `Not answered yet: ${unanswered.join(", ")}`) : h("p", { class: "hint ok", "data-role": "unanswered" }, "Every question has an answer."),
      st.error ? h("p", { class: "banner bad", role: "alert" }, st.error) : null,
      h("div", { class: "actions" },
        h("button", { class: "btn primary", type: "button", "data-role": "submit", disabled: st.busy, onclick: () => { if (unanswered.length && !confirmFn(`${unanswered.length} question(s) have no answer. Submit anyway?`)) return; act(async () => { st.attempt = await client.submitTest(a.id); }); } }, "Submit test"),
        h("button", { class: "btn", type: "button", "data-role": "leave", onclick: () => { st.mode = "detail"; st.attempt = null; open(st.detail.id); } }, "Leave the test")))];
  }

  function resultView() {
    const a = st.attempt, r = a.result;
    return [h("section", { class: "card", "data-role": "result" }, h("h2", {}, "Test result"),
      h("p", { class: "score", "data-role": "score" }, `${r.correct} / ${r.total}`, h("span", { class: "muted" }, `  (${r.percent}%)`)),
      h("p", { class: "muted" }, `Correct ${r.correct} · Wrong ${r.wrong} · Not answered ${r.unanswered} · Submitted ${formatIST(a.submitted_at)}`),
      h("div", { class: "stack" }, r.lines.map((l) => { const q = a.questions.find((x) => x.id === l.question_id); return h("article", { class: `qcard ${l.is_correct ? "right" : "wrong"}`, "data-line": String(l.number) },
        h("p", { class: "qtext" }, h("strong", {}, `Q${l.number}. `), q?.question_text ?? ""),
        h("p", {}, l.is_correct ? pill("Correct", "ok") : pill(l.chosen ? "Wrong" : "Not answered", "bad"), ` Your answer: ${l.chosen || "-"} · Correct answer: ${l.correct}`),
        l.explanation ? h("p", { class: "muted" }, l.explanation) : null); })),
      h("div", { class: "actions" }, h("button", { class: "btn primary", type: "button", "data-role": "done", onclick: () => { st.mode = "detail"; st.attempt = null; open(st.detail.id); } }, "Back to the set")))];
  }

  function draw() {
    const parts = st.mode === "list" ? listView() : st.mode === "test" && st.attempt ? testView() : detailView();
    el.replaceChildren(...parts.filter(Boolean));
  }

  draw();
  picker.ready.then(loadList);
  return { el, state: st, open, refresh() { return st.mode === "list" ? picker.reload().then(loadList) : null; }, destroy() {} };
}
