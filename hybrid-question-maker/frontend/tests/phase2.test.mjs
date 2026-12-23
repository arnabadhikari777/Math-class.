import { createPicker } from "../js/picker.js";
import { mathText } from "../js/ui.js";
import test from "node:test";
import assert from "node:assert/strict";
import { browser, okBody, errBody, until } from "./helpers.mjs";
import { ApiClient } from "../js/api.js";
import { formatIST, istDate } from "../js/time.js";
import { createGenerateView } from "../js/generate.js";
import { createSetsView } from "../js/sets.js";
import { createSearchView } from "../js/search.js";
import { createCategoriesView } from "../js/categories.js";

// A fetch double that sees the whole URL (query string included) and the JSON body.
function api(handler) {
  const calls = [];
  const fn = async (url, init = {}) => {
    const u = new URL(url);
    const body = init.body ? JSON.parse(init.body) : undefined;
    const call = { method: init.method || "GET", path: u.pathname.replace("/api/v1", ""), params: Object.fromEntries(u.searchParams), body };
    calls.push(call);
    const r = (await handler(call)) ?? { status: 404, body: errBody("not_found", "Not Found") };
    return { ok: (r.status ?? 200) < 300, status: r.status ?? 200, json: async () => r.body };
  };
  fn.calls = calls;
  return fn;
}
const mkClient = (f) => new ApiClient("https://api.test", { fetchFn: f, getToken: () => "t" });
const cat = (id, kind, name, parent, extra = {}) => ({ id, kind, name, parent_id: parent, class_id: "c5", subject_id: "", chapter_id: "", status: "active", order: 1, description: "", question_count: 0, child_count: 0, version: 1, path: name, ...extra });
const CLASSES = [4, 5, 6].map((n) => cat(`c${n}`, "class", `Class ${n}`, "", { class_number: n + 5 }));
const TREE = {
  subject: { c5: [cat("s-math", "subject", "Mathematics", "c5"), cat("s-geo", "subject", "Geography", "c5")] },
  chapter: { "s-math": [cat("ch-frac", "chapter", "Fractions", "s-math")], "s-geo": [cat("ch-riv", "chapter", "Rivers", "s-geo")] },
  topic: { "ch-frac": [cat("t-prop", "topic", "Proper fractions", "ch-frac")] },
};
function catHandler(c) {
  if (c.method === "GET" && c.path === "/categories") {
    const { kind, parent_id } = c.params;
    if (kind === "class") return { body: okBody({ categories: CLASSES, total: 3 }) };
    return { body: okBody({ categories: TREE[kind]?.[parent_id] ?? [], total: 0 }) };
  }
  if (c.method === "GET" && c.path === "/meta/difficulty") return { body: okBody({ levels: Array.from({ length: 10 }, (_, i) => ({ level: i + 1, name: String(i + 1), summary: `summary ${i + 1}` })) }) };
  return null;
}
const pick = (root, kind, value) => { const s = root.querySelector(`[data-field="${kind}"] select`); s.value = value; s.dispatchEvent(new window.Event("change", { bubbles: true })); };
const sel = (root, q) => root.querySelector(q);

test("Indian Standard Time formatting, including the midnight boundary", () => {
  assert.equal(formatIST("2026-12-11T11:00:00Z"), "11 Dec 2026, 04:30 PM IST");
  assert.equal(formatIST("2026-12-10T18:29:59Z"), "10 Dec 2026, 11:59 PM IST");
  assert.equal(formatIST("2026-12-10T18:30:00Z"), "11 Dec 2026, 12:00 AM IST");
  assert.equal(formatIST("2026-06-01T00:00:00+05:30"), "01 Jun 2026, 12:00 AM IST");
  assert.equal(formatIST(new Date(Date.UTC(2026, 11, 11, 11, 0))), "11 Dec 2026, 04:30 PM IST");
  assert.equal(formatIST(""), ""); assert.equal(formatIST("not a date"), ""); assert.equal(formatIST(null), "");
  assert.equal(istDate("2026-12-10T18:29:59Z"), "2026-12-10");
  assert.equal(istDate("2026-12-10T18:30:00Z"), "2026-12-11");
  // formatting an already-formatted instant in a different zone never shifts it twice
  assert.equal(formatIST("2026-12-11T16:30:00+05:30"), formatIST("2026-12-11T11:00:00Z"));
});

test("Create questions: selections only, validation first, then one request with exactly the selections", async () => {
  const b = browser();
  let job = { id: "job-1", status: "running", requested: 3, generated: 1, counts: { verified: 1 }, errors: [], duplicates_skipped: 0, set_id: "" };
  const f = api((c) => {
    const x = catHandler(c); if (x) return x;
    if (c.method === "GET" && c.path === "/generation/jobs") return { body: okBody({ jobs: [] }) };
    if (c.method === "POST" && c.path === "/generation/jobs") return { status: 202, body: okBody({ job, already_started: false }) };
    if (c.method === "GET" && c.path === "/generation/jobs/job-1") return { body: okBody(job) };
    if (c.method === "GET" && c.path === "/qsets/qs-1") return { body: okBody({ id: "qs-1", title: "Class 5 · Mathematics · Fractions · Level 7 Hard", category: { path: "Class 5 › Mathematics › Fractions" }, difficulty: 7, created_at: "2026-12-11T11:00:00Z" }) };
  });
  const v = createGenerateView({ client: mkClient(f), env: { jobPollMs: 20 }, openSet: () => {} });
  b.root.append(v.el);
  await v.picker.ready; await until(() => sel(b.root, '[data-field="class"] option[value="c5"]'));
  // nothing chosen: pressing the button explains what is missing and sends nothing
  sel(b.root, '[data-role="generate"]').click();
  assert.match(sel(b.root, '[data-role="problems"]').textContent, /Choose a class/);
  assert.ok(!f.calls.some((c) => c.method === "POST"));
  assert.equal(b.root.querySelectorAll('[data-level]').length, 10, "ten difficulty levels");
  assert.ok(!/question type|mcq/i.test(b.root.textContent), "no question-type control");
  assert.equal(b.root.querySelectorAll("textarea, input[type=file]").length, 0, "no prompt box, no upload");
  // no subject control: the subject is always Mathematics; the chapter list is the class's book plus saved chapters
  assert.equal(sel(b.root, '[data-field="subject"]'), null);
  assert.equal(sel(b.root, '[data-field="chapter"] select').disabled, true);
  pick(b.root, "class", "c5"); await until(() => sel(b.root, '[data-field="chapter"] option[value="ch-frac"]'));
  const names = [...b.root.querySelectorAll('[data-field="chapter"] option')].map((o) => o.textContent);
  assert.ok(names.includes("1. একচলবিশিষ্ট দ্বিঘাত সমীকরণ") && names.includes("Fractions") && !names.includes("Rivers"));
  pick(b.root, "chapter", "ch-frac"); await until(() => sel(b.root, '[data-field="topic"] option[value="t-prop"]'));
  sel(b.root, '[data-level="7"]').click();
  assert.match(sel(b.root, '[data-role="difficulty-info"]').textContent, /Level 7/);
  const count = sel(b.root, "#count"); count.value = "3"; count.dispatchEvent(new window.Event("change"));
  sel(b.root, '[data-role="generate"]').click();
  await until(() => f.calls.some((c) => c.method === "POST"));
  const post = f.calls.find((c) => c.method === "POST");
  assert.deepEqual(Object.keys(post.body).sort(), ["chapter_id", "class_id", "count", "difficulty", "request_id", "subject_id"], "the request carries selections only (no topic chosen, no prompt, no type)");
  assert.deepEqual([post.body.class_id, post.body.subject_id, post.body.chapter_id, post.body.difficulty, post.body.count], ["c5", "s-math", "ch-frac", 7, 3]);
  assert.match(post.body.request_id, /^[A-Za-z0-9_-]{8,64}$/);
  await until(() => sel(b.root, '[data-role="progress"]'));
  assert.match(sel(b.root, '[data-role="progress-text"]').textContent, /1 of 3 questions created/);
  assert.equal(sel(b.root, '[data-role="generate"]').disabled, true, "no second click while a job runs");
  job = { ...job, status: "completed", generated: 3, set_id: "qs-1", message: "All 3 questions were created.", counts: { verified: 2, needs_review: 1 } };
  await until(() => sel(b.root, '[data-role="set-created"]'));
  assert.match(sel(b.root, '[data-role="set-created"]').textContent, /Question set created 11 Dec 2026, 04:30 PM IST/);
  assert.match(sel(b.root, '[data-role="job-message"]').textContent, /All 3 questions/);
  assert.ok(sel(b.root, '[data-role="open-set"]'));
  v.destroy();
});

test("Create questions: a partial result and its errors are shown plainly (and a running job is picked up after a reload)", async () => {
  const b = browser();
  const partial = { id: "job-9", status: "running", requested: 5, generated: 2, counts: { verified: 1, unverified: 1 }, errors: [], duplicates_skipped: 1, message: "", set_id: "" };
  let job = partial;
  const f = api((c) => {
    const x = catHandler(c); if (x) return x;
    if (c.method === "GET" && c.path === "/generation/jobs") return { body: okBody({ jobs: [partial] }) };
    if (c.method === "GET" && c.path === "/generation/jobs/job-9") return { body: okBody(job) };
  });
  const v = createGenerateView({ client: mkClient(f), env: { jobPollMs: 20 }, openSet: () => {} });
  b.root.append(v.el);
  await until(() => sel(b.root, '[data-role="progress"]'));
  assert.match(sel(b.root, '[data-role="progress-text"]').textContent, /2 of 5 questions created/, "an unfinished job is shown again after the page is reloaded");
  job = { ...partial, status: "partial", message: "2 of 5 questions were created. Every Gemini API key has reached its quota or rate limit.", errors: [{ question_number: 3, message: "Every Gemini API key has reached its quota or rate limit." }] };
  await until(() => sel(b.root, '[data-role="job-message"]'));
  assert.match(sel(b.root, '[data-role="job-errors"]').textContent, /Question 3: Every Gemini API key/);
  assert.match(sel(b.root, '[data-role="job-message"]').textContent, /2 of 5/);
  assert.match(b.root.textContent, /1 repeated question\(s\) were skipped/);
  assert.equal(sel(b.root, '[data-role="open-set"]'), null, "no set was kept, so there is nothing to open");
  v.destroy();
});

const SET = { id: "qs-1", title: "Fractions practice", category: { path: "Class 5 › Mathematics › Fractions" }, difficulty: 7, created_at: "2026-12-10T18:30:00Z", saved: false, status: "complete", requested_count: 2,
  counts: { total: 2, verified: 1, needs_review: 1, unverified: 0, verification_error: 0, rejected: 0 }, questions: [
    { id: "q1", number: 1, question_text: "What is 12 x 7?", options: { A: "74", B: "84", C: "94", D: "82" }, answer_key: "B", answer_key_basis: "verified", proposed_correct_answer: "B", final_verified_answer: "B", explanation: "12x7=84", verification_status: "VERIFIED", teacher_review_status: "pending", verification_details: { reason: "ok", checked_at: "2026-12-10T18:30:00Z", rust: { verdict: "confirmed", evidence: ["12*7 = 84"] }, cpp: { verdict: "confirmed", evidence: [] } }, answer_history: [] },
    { id: "q2", number: 2, question_text: "What is 15 + 27?", options: { A: "41", B: "42", C: "43", D: "52" }, answer_key: "A", answer_key_basis: "proposed_by_ai", proposed_correct_answer: "A", final_verified_answer: "", explanation: "", verification_status: "NEEDS_REVIEW", teacher_review_status: "pending", verification_details: { reason: "engines found a problem", checked_at: "2026-12-10T18:30:00Z" }, answer_history: [] }] };

function setsApi(extra = () => null) {
  let attempt = null;
  return api((c) => {
    const x = catHandler(c) ?? extra(c); if (x) return x;
    if (c.method === "GET" && c.path === "/qsets") return { body: okBody({ sets: [{ ...SET, questions: undefined }], total: 1, limit: 10, skip: 0 }) };
    if (c.method === "GET" && c.path === "/qsets/qs-1") return { body: okBody(SET) };
    if (c.method === "GET" && c.path === "/qsets/qs-1/attempts") return { body: okBody({ attempts: [] }) };
    if (c.method === "POST" && c.path === "/qsets/qs-1/tests") { attempt = { id: "at-1", set_id: "qs-1", set_title: SET.title, status: "in_progress", total: 2, answers: {}, unanswered_numbers: [1, 2], questions: SET.questions.map((q) => ({ id: q.id, number: q.number, question_text: q.question_text, options: q.options })) }; return { status: 201, body: okBody(attempt) }; }
    if (c.method === "PUT" && c.path === "/tests/at-1/answers") { if (c.body.option) attempt.answers[c.body.question_id] = c.body.option; else delete attempt.answers[c.body.question_id]; return { body: okBody(attempt) }; }
    if (c.method === "POST" && c.path === "/tests/at-1/submit") { attempt = { ...attempt, status: "submitted", submitted_at: "2026-12-11T11:00:00Z", result: { total: 2, correct: 1, wrong: 0, unanswered: 1, percent: 50, lines: [
      { question_id: "q1", number: 1, chosen: "B", correct: "B", is_correct: true, explanation: "12x7=84" }, { question_id: "q2", number: 2, chosen: "", correct: "A", is_correct: false, explanation: "" }] } }; return { body: okBody(attempt) }; }
  });
}

test("Question sets: list, open (teacher answer key), IST creation time", async () => {
  const b = browser();
  const f = setsApi();
  const v = createSetsView({ client: mkClient(f), env: { confirm: () => true } });
  b.root.append(v.el);
  await until(() => sel(b.root, '[data-role="set-table"]'));
  assert.match(b.root.textContent, /11 Dec 2026, 12:00 AM IST/, "created 18:30 UTC is midnight in India");
  sel(b.root, '[data-role="open"]').click();
  await until(() => sel(b.root, '[data-role="questions"]'));
  const cards = b.root.querySelectorAll("[data-question]");
  assert.equal(cards.length, 2);
  assert.match(cards[0].textContent, /Q1\./); assert.match(cards[0].textContent, /✓ correct answer/);
  assert.equal(cards[0].querySelectorAll("[data-option]").length, 4);
  assert.ok(!/verif|Needs review/i.test(cards[0].textContent + cards[1].textContent), "no verification wording");
  assert.match(sel(b.root, '[data-role="set-created"]').textContent, /Created 11 Dec 2026, 12:00 AM IST · 2 questions/);
  sel(b.root, '[data-role="tab-key"]').click();
  assert.equal(b.root.querySelectorAll('[data-role="answer-key"] tbody tr').length, 2);
});

test("Test mode: no answers shown before submission, navigation, unanswered list, score after submit", async () => {
  const b = browser();
  const f = setsApi();
  const asked = [];
  const v = createSetsView({ client: mkClient(f), env: { confirm: (m) => { asked.push(m); return true; } } });
  b.root.append(v.el);
  await until(() => sel(b.root, '[data-role="set-table"]'));
  sel(b.root, '[data-role="open"]').click(); await until(() => sel(b.root, '[data-role="start-test"]'));
  sel(b.root, '[data-role="start-test"]').click(); await until(() => sel(b.root, '[data-role="test"]'));
  const text = () => b.root.textContent;
  assert.ok(!/correct answer|Explanation|12x7=84|verified|proposed/i.test(text()), "nothing about the answers is on screen");
  assert.match(sel(b.root, '[data-role="test-question"]').textContent, /What is 12 x 7\?/);
  assert.equal(b.root.querySelectorAll("[data-choice]").length, 4);
  assert.match(sel(b.root, '[data-role="unanswered"]').textContent, /1, 2/);
  sel(b.root, '[data-choice="B"]').click(); await until(() => sel(b.root, '[data-choice="B"].picked'));
  assert.match(sel(b.root, '[data-role="unanswered"]').textContent, /Not answered yet: 2/);
  assert.equal(sel(b.root, '[data-role="prev"]').disabled, true);
  sel(b.root, '[data-role="next"]').click();
  assert.match(sel(b.root, '[data-role="test-question"]').textContent, /15 \+ 27/);
  assert.equal(sel(b.root, '[data-nav="1"]').className.includes("done"), true);
  assert.equal(sel(b.root, '[data-nav="2"]').className.includes("done"), false);
  sel(b.root, '[data-role="submit"]').click();
  await until(() => sel(b.root, '[data-role="result"]'));
  assert.match(asked[0], /1 question\(s\) have no answer/, "the teacher is warned about unanswered questions");
  assert.match(sel(b.root, '[data-role="score"]').textContent, /1 \/ 2/);
  assert.match(sel(b.root, '[data-role="result"]').textContent, /Submitted 11 Dec 2026, 04:30 PM IST/);
  assert.match(sel(b.root, '[data-line="2"]').textContent, /Not answered.*Correct answer: A/);
  assert.equal(f.calls.filter((c) => c.method === "PUT").length, 1);
});

test("Search: every filter is sent together and empty results are explained", async () => {
  const b = browser();
  let empty = false;
  const f = api((c) => {
    const x = catHandler(c); if (x) return x;
    if (c.method === "GET" && c.path === "/generated-questions") return { body: okBody(empty ? { questions: [], total: 0, limit: 10, skip: 0 } : { questions: SET.questions.map((q) => ({ ...q, set_id: "qs-1", difficulty: 7, created_at: "2026-12-10T18:30:00Z", category: { path: "Class 5 › Mathematics › Fractions" } })), total: 12, limit: 10, skip: 0 }) };
  });
  const v = createSearchView({ client: mkClient(f), env: {}, openSet: () => {} });
  b.root.append(v.el);
  await until(() => sel(b.root, '[data-role="count"]'));
  assert.match(sel(b.root, '[data-role="count"]').textContent, /12 questions found/);
  pick(b.root, "class", "c5"); await until(() => sel(b.root, '[data-field="chapter"] option[value="ch-frac"]'));
  pick(b.root, "chapter", "ch-frac"); await until(() => sel(b.root, '[data-field="topic"] option[value="t-prop"]'));
  pick(b.root, "topic", "t-prop");
  const diff = sel(b.root, "#s-diff"); diff.value = "7"; diff.dispatchEvent(new window.Event("change"));
  const from = sel(b.root, "#s-from"); from.value = "2026-12-11"; from.dispatchEvent(new window.Event("change"));
  await new Promise((r) => setTimeout(r, 30));
  const last = f.calls.filter((c) => c.path === "/generated-questions").at(-1).params;
  assert.deepEqual(last, { class_id: "c5", subject_id: "s-math", chapter_id: "ch-frac", topic_id: "t-prop", difficulty: "7", created_from: "2026-12-11", limit: "10" }, "all filters go together, and only the chosen ones");
  sel(b.root, '[data-role="pager"] button:last-child').click();
  await new Promise((r) => setTimeout(r, 30));
  assert.equal(f.calls.filter((c) => c.path === "/generated-questions").at(-1).params.skip, "10");
  empty = true; sel(b.root, '[data-role="clear"]').click();
  await until(() => sel(b.root, '[data-role="empty"]'));
  assert.match(sel(b.root, '[data-role="empty"]').textContent, /No questions match/);
  const cleared = f.calls.filter((c) => c.path === "/generated-questions").at(-1).params;
  assert.deepEqual(cleared, { limit: "10" }, "clearing removes every filter");
});

test("Categories: tree with counts, edit sends the new name, deleting a category with questions is explained", async () => {
  const b = browser();
  const items = [cat("s-math", "subject", "Mathematics", "c5", { question_count: 3, child_count: 1, version: 2 }), cat("ch-frac", "chapter", "Fractions", "s-math", { question_count: 3, version: 4 })];
  const f = api((c) => {
    if (c.method === "GET" && c.path === "/categories") return { body: okBody({ categories: c.params.kind === "class" ? CLASSES : c.params.class_id ? items : [], total: 0 }) };
    if (c.method === "PATCH" && c.path === "/categories/s-math") return { body: okBody({ ...items[0], name: c.body.name }) };
    if (c.method === "DELETE" && c.path === "/categories/s-math") return { status: 409, body: errBody("category_in_use", "This category still contains questions or sub-categories, so it cannot be deleted. Archive it instead.") };
    if (c.method === "POST" && c.path === "/curriculum/import") return { body: okBody({ created: { subject: 1, chapter: 2, topic: 0 }, already_existed: 3, errors: [] }) };
  });
  const v = createCategoriesView({ client: mkClient(f), env: { confirm: () => true } });
  b.root.append(v.el);
  await until(() => sel(b.root, '[data-role="tree"] [data-category="s-math"]'));
  assert.match(sel(b.root, '[data-category="s-math"]').textContent, /3 questions · 1 inside/);
  assert.ok(sel(b.root, '[data-category="ch-frac"]').classList.contains("d1"), "the chapter is nested under its subject");
  assert.equal(b.root.querySelectorAll("[style]").length, 0, "no inline styles (the page's Content-Security-Policy forbids them)");
  sel(b.root, '[data-category="s-math"] [data-role="edit"]').click();
  await until(() => sel(b.root, '[data-role="edit-form"]'));
  const name = sel(b.root, '[data-role="edit-name"]'); name.value = "Maths";
  sel(b.root, '[data-role="save"]').click();
  await until(() => f.calls.some((c) => c.method === "PATCH"));
  const patch = f.calls.find((c) => c.method === "PATCH");
  assert.equal(patch.body.name, "Maths"); assert.equal(patch.body.version, 2, "the version the editor saw is sent");
  await until(() => sel(b.root, '[data-role="notice"]'));
  sel(b.root, '[data-category="s-math"] [data-role="delete"]').click();
  await until(() => sel(b.root, '[data-role="error"]'));
  assert.match(sel(b.root, '[data-role="error"]').textContent, /Archive it instead/);
  // import: invalid text is explained, valid text is reported
  sel(b.root, '[data-role="toggle-import"]').click();
  const ta = sel(b.root, '[data-role="import-text"]'); ta.value = "{not json"; ta.dispatchEvent(new window.Event("input"));
  sel(b.root, '[data-role="run-import"]').click();
  assert.match(sel(b.root, '[data-role="error"]').textContent, /not a valid list/);
  ta.value = '{"format":"hqm-curriculum/1","classes":[]}'; ta.dispatchEvent(new window.Event("input"));
  sel(b.root, '[data-role="run-import"]').click();
  await until(() => sel(b.root, '[data-role="import-report"]'));
  assert.match(sel(b.root, '[data-role="import-report"]').textContent, /Added 1 subject\(s\), 2 chapter\(s\), 0 topic\(s\)\. 3 already existed/);
});

test("Choosing a book chapter that is not saved yet creates Mathematics and the chapter; maths is rendered", async () => {
  const b = browser();
  const made = [];
  const f = api((c) => {
    if (c.method === "POST" && c.path === "/categories") { const x = cat(`new-${c.body.kind}`, c.body.kind, c.body.name, c.body.parent_id); made.push(x); return { status: 201, body: okBody(x) }; }
    if (c.method === "GET" && c.path === "/categories") return { body: okBody({ categories: c.params.kind === "class" ? CLASSES : made.filter((x) => x.kind === c.params.kind && x.parent_id === c.params.parent_id), total: 0 }) };
  });
  const picker = createPicker(mkClient(f), { allowAdd: true });
  b.root.append(picker.el);
  await picker.ready;
  await picker.choose("class", "c5");
  await picker.choose("chapter", "preset:1");
  assert.deepEqual(made.map((x) => x.name), ["Mathematics", "সরল সুদকষা"]);
  assert.deepEqual([picker.value.subject_id, picker.value.chapter_id], ["new-subject", "new-chapter"]);
  globalThis.katex = { render: (tex, el) => { el.textContent = `[${tex}]`; } };
  assert.equal(mathText("x = $\\frac{1}{2}$ হলে").textContent, "x = [\\frac{1}{2}] হলে");
  delete globalThis.katex;
});
