// "Create questions": the teacher only SELECTS (class, subject, chapter, optional topic, difficulty, number). There is no prompt box,
// no question-type control (every question is a multiple-choice question) and no technical wording. The server builds every AI
// instruction itself.

import { h, select, statusPill, DIFFICULTY_NAMES } from "./ui.js";
import { createPicker } from "./picker.js";
import { formatIST } from "./time.js";

const COUNTS = Array.from({ length: 30 }, (_, i) => i + 1);

const newRequestId = () => (globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`).replace(/[^A-Za-z0-9_-]/g, "").slice(0, 64).padEnd(8, "x");

export function createGenerateView(ctx) {
  const { client } = ctx;
  const pollMs = ctx.env?.jobPollMs ?? 1500;
  const st = { difficulty: 0, count: 10, requestId: newRequestId(), levels: [], job: null, set: null, busy: false, error: "", touched: false, timer: null };
  const picker = createPicker(client, { allowAdd: true, onChange: () => { st.touched = false; st.error = ""; draw(); } });
  const el = h("main", { class: "page", "data-role": "generate-page" });

  client.difficultyLevels().then((d) => { st.levels = d.levels; draw(); }).catch(() => {});
  client.listJobs().then((d) => { const act = (d.jobs || []).find((j) => j.status === "queued" || j.status === "running"); if (act) monitor(act.id); }).catch(() => {});

  const missing = () => {
    const v = picker.value; const m = [];
    if (!v.class_id) m.push("Choose a class."); else if (!v.subject_id) m.push("Choose a subject."); else if (!v.chapter_id) m.push("Choose a chapter.");
    if (!st.difficulty) m.push("Choose a difficulty level (1 to 10).");
    return m;
  };
  const running = () => st.job && (st.job.status === "queued" || st.job.status === "running");

  async function submit() {
    st.touched = true; st.error = "";
    if (missing().length) return draw();
    st.busy = true; draw();
    const v = picker.value;
    const body = { request_id: st.requestId, class_id: v.class_id, subject_id: v.subject_id, chapter_id: v.chapter_id, difficulty: st.difficulty, count: st.count };
    if (v.topic_id) body.topic_id = v.topic_id;
    try {
      const r = await client.startGeneration(body);
      st.set = null;
      await monitor(r.job.id, r.job);
    } catch (e) {
      if (e.code === "generation_in_progress") {
        try { const d = await client.listJobs(); const act = (d.jobs || []).find((j) => j.status === "queued" || j.status === "running"); if (act) { st.busy = false; return monitor(act.id); } } catch { /* fall through */ }
      }
      st.error = e.message || "Something went wrong. Please try again.";
    } finally { st.busy = false; draw(); }
  }

  async function monitor(jobId, first) {
    clearTimeout(st.timer);
    try {
      st.job = first ?? await client.job(jobId);
      draw();
      if (running()) { st.timer = setTimeout(() => monitor(jobId), pollMs); return; }
      st.requestId = newRequestId(); // the next click is a NEW request (a resume is not: it continues this job)
      if (st.job.set_id) { try { st.set = await client.qset(st.job.set_id); } catch { /* the summary still works without it */ } }
    } catch (e) { st.error = e.message || "The progress could not be read."; if (e.status === 401) return; st.timer = setTimeout(() => monitor(jobId), pollMs * 3); }
    draw();
  }

  async function stop() { try { await client.cancelJob(st.job.id); } catch (e) { st.error = e.message; } draw(); }

  // A job that stopped early (an AI provider ran out of quota, the server restarted, the teacher pressed Stop) keeps every question it created.
  // "Create the rest" continues the SAME job and question set for ONLY the missing questions - nothing is created twice.
  const canResume = (j) => !!j && !!j.set_id && j.generated > 0 && j.generated < j.requested && ["partial", "cancelled", "failed"].includes(j.status);
  async function resume() {
    st.error = ""; st.busy = true; draw();
    try {
      const r = await client.resumeJob(st.job.id);
      st.set = null;
      await monitor(r.job.id, r.job);
    } catch (e) { st.error = e.message || "The remaining questions could not be started. Please try again."; }
    finally { st.busy = false; draw(); }
  }

  function difficultyButtons() {
    const info = st.levels[st.difficulty - 1];
    return h("div", { class: "field" },
      h("span", { class: "label", id: "diff-label" }, "Difficulty (relative to the chosen class)"),
      h("div", { class: "segments", role: "group", "aria-labelledby": "diff-label", "data-role": "difficulty" },
        DIFFICULTY_NAMES.map((name, i) => h("button", { class: `seg${st.difficulty === i + 1 ? " on" : ""}`, type: "button", "aria-pressed": String(st.difficulty === i + 1), title: name, "data-level": String(i + 1),
          disabled: running(), onclick: () => { st.difficulty = i + 1; draw(); } }, String(i + 1)))),
      h("p", { class: "hint", "data-role": "difficulty-info" }, st.difficulty ? `Level ${st.difficulty} · ${DIFFICULTY_NAMES[st.difficulty - 1]}${info ? ` - ${info.summary}` : ""}` : "Level 1 is very easy, level 10 is extremely challenging for the class you chose."));
  }

  function form() {
    const problems = st.touched ? missing() : [];
    return h("section", { class: "card" }, h("h2", {}, "Create questions"),
      h("p", { class: "muted" }, "Choose what you need. All questions are multiple-choice with four options."),
      picker.el, difficultyButtons(),
      h("div", { class: "field" }, h("label", { for: "count" }, "Number of questions"),
        select(COUNTS.map((n) => ({ value: String(n), label: String(n) })), String(st.count), (v) => { st.count = Number(v) || 10; draw(); }, { placeholder: "10", id: "count", label: "Number of questions", disabled: running() })),
      problems.length ? h("ul", { class: "problems", role: "alert", "data-role": "problems" }, problems.map((p) => h("li", {}, p))) : null,
      st.error ? h("p", { class: "banner bad", role: "alert", "data-role": "error" }, st.error) : null,
      h("div", { class: "actions" }, h("button", { class: "btn primary", type: "button", "data-role": "generate", disabled: st.busy || running(), onclick: submit }, st.busy || running() ? "Creating questions…" : "Generate Questions")));
  }

  function progress() {
    const j = st.job;
    if (!j) return null;
    const done = !running();
    const pct = j.requested ? Math.round((j.generated / j.requested) * 100) : 0;
    const c = j.counts || {};
    return h("section", { class: "card", "data-role": "progress", "aria-live": "polite" }, h("h2", {}, done ? "Result" : "Creating your questions"),
      h("progress", { max: String(j.requested), value: String(j.generated), "aria-label": "Questions created" }),
      h("p", { "data-role": "progress-text" }, `${j.generated} of ${j.requested} questions created${running() ? ` (${pct}%)` : ""}`),
      h("ul", { class: "chips" }, [["Verified", c.verified, "ok"], ["Needs review", c.needs_review, "warn"], ["Not verified", c.unverified, "muted"], ["Verification error", c.verification_error, "bad"]]
        .filter(([, n]) => n).map(([label, n, tone]) => h("li", { class: `pill ${tone}` }, `${label}: ${n}`))),
      done ? h("p", { class: j.status === "completed" ? "banner ok" : "banner bad", "data-role": "job-message" }, j.message) : null,
      j.duplicates_skipped ? h("p", { class: "muted" }, `${j.duplicates_skipped} repeated question(s) were skipped instead of being saved twice.`) : null,
      (j.errors || []).length ? h("details", { "data-role": "job-errors", open: done && j.status !== "completed" }, h("summary", {}, `Problems (${j.errors.length})`),
        h("ul", {}, j.errors.map((e) => h("li", {}, `${e.question_number ? `Question ${e.question_number}: ` : ""}${e.message}`)))) : null,
      st.set ? h("div", { "data-role": "set-summary" }, h("p", {}, h("strong", {}, st.set.title)), h("p", { class: "muted" }, `${st.set.category?.path ?? ""} · Level ${st.set.difficulty} ${DIFFICULTY_NAMES[st.set.difficulty - 1]}`),
        h("p", { class: "muted", "data-role": "set-created" }, `Question set created ${formatIST(st.set.created_at)}`)) : null,
      h("div", { class: "actions" },
        running() ? h("button", { class: "btn", type: "button", "data-role": "stop", onclick: stop }, "Stop") : null,
        done && j.set_id ? h("button", { class: "btn primary", type: "button", "data-role": "open-set", onclick: () => ctx.openSet(j.set_id) }, "Open question set") : null,
        done && canResume(j) ? h("button", { class: "btn primary", type: "button", "data-role": "resume", disabled: st.busy, onclick: resume }, `Create the remaining ${j.requested - j.generated} question${j.requested - j.generated === 1 ? "" : "s"}`) : null,
        done ? h("button", { class: "btn", type: "button", "data-role": "again", onclick: () => { st.job = null; st.set = null; draw(); } }, "Create more") : null));
  }

  function draw() { el.replaceChildren(h("div", { class: "two-col" }, form(), progress())); }
  draw();
  return { el, picker, state: st, submit, destroy() { clearTimeout(st.timer); }, refresh() { return picker.reload(); } };
}
