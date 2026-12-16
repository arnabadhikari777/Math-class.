import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { browser, fakeFetch, okBody, errBody, sampleStatus, sampleAiStatus, until } from "./helpers.mjs";
import { ApiClient } from "../js/api.js";
import { mount } from "../js/app.js";
import { createGenerateView } from "../js/generate.js";
import { createSetsView } from "../js/sets.js";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const sel = (root, q) => root.querySelector(q);
const CFG = { apiBaseUrl: "https://api.example.com", mathClassUrl: "https://math.example.com" };
const sessionBody = () => okBody({ session_token: "sess", expires_at: new Date(Date.now() + 3.6e6).toISOString(), teacher: { id: "t1", name: "Teacher One" } });

// ---- the AI providers card ------------------------------------------------------------------------------------------------------
function startApp(b, status) {
  const fetchFn = fakeFetch({ "POST /api/v1/auth/sso/exchange": { body: sessionBody() }, "GET /api/v1/system/status": { body: okBody(status) } });
  const ctl = mount(b.root, CFG, { fetchFn, location: b.location, history: b.history, storage: b.storage, pollMs: 60000, timeoutMs: 500 });
  return { ctl, fetchFn };
}
async function openSystem(b) {
  await until(() => b.root.querySelector('[data-view="system"]'));
  b.root.querySelector('[data-view="system"]').click();
  return until(() => sel(b.root, '[data-role="dashboard"]'));
}

test("System overview lists every AI provider with its own state, model, keys and last success (IST), and never a key", async () => {
  const b = browser("https://hqm.test/#launch=aaaa.bbbb.cccc");
  const { ctl } = startApp(b, sampleAiStatus());
  assert.ok(await openSystem(b));
  ctl.stop();
  const card = sel(b.root, '[data-role="ai-providers"]');
  assert.ok(card, "the AI providers card replaces the Gemini-only card");
  const row = (p) => sel(card, `tr[data-provider="${p}"]`).textContent;
  assert.match(row("gemini"), /Google Gemini.*default.*Rate-limited.*retry in about 42 s.*0 of 2 usable.*gemini-test.*10 Dec 2026, 11:59 PM IST.*Rate limit reached/);
  assert.match(row("openai"), /OpenAI.*Ready.*1 of 1 usable.*gpt-4\.1-mini.*11 Dec 2026, 04:30 PM IST/);
  assert.match(row("groq"), /Groq.*Not configured.*0 of 0 usable.*llama-3\.3-70b-versatile/);
  assert.match(card.textContent, /Default provider.*Google Gemini/);
  assert.match(card.textContent, /Switch to: OpenAI/, "the fallback order is spelled out (only providers that have a key)");
  assert.match(card.textContent, /never shown/);
  assert.ok(!/AIza|sk-|gsk_|API_KEY/.test(b.root.textContent), "no key-like text");
});

test("A provider state of 'Key rejected' and 'Unavailable' is shown as a problem, fallback off is stated", async () => {
  const s = sampleAiStatus();
  s.ai.fallback_enabled = false;
  s.ai.runtime.providers[0] = { ...s.ai.runtime.providers[0], state: "auth_failure", rate_limited_for_s: 0, last_error_category: "auth_invalid" };
  s.ai.runtime.providers[1] = { ...s.ai.runtime.providers[1], state: "unavailable", last_error_category: "server_error" };
  const b = browser("https://hqm.test/#launch=aaaa.bbbb.cccc");
  const { ctl } = startApp(b, s);
  await openSystem(b);
  ctl.stop();
  const card = sel(b.root, '[data-role="ai-providers"]');
  assert.match(sel(card, 'tr[data-provider="gemini"]').textContent, /Key rejected.*API key rejected/);
  assert.match(sel(card, 'tr[data-provider="openai"]').textContent, /Unavailable.*Provider error/);
  assert.equal(sel(card, 'tr[data-provider="gemini"] .pill').className.includes("bad"), true);
  assert.match(card.textContent, /Never switch provider \(fallback is off\)/);
});

test("Before the first engine health check the configuration is shown without live status", async () => {
  const s = sampleAiStatus();
  delete s.ai.runtime; s.ai.runtime_available = false;
  const b = browser("https://hqm.test/#launch=aaaa.bbbb.cccc");
  const { ctl } = startApp(b, s);
  await openSystem(b);
  ctl.stop();
  const card = sel(b.root, '[data-role="ai-providers"]');
  assert.match(sel(card, 'tr[data-provider="gemini"]').textContent, /Configured.*2.*gemini-test/);
  assert.match(sel(card, 'tr[data-provider="groq"]').textContent, /Not configured/);
  assert.match(card.textContent, /Live status appears after the first engine health check/);
});

test("An older backend without the ai block still gets the Gemini card (no regression)", async () => {
  const b = browser("https://hqm.test/#launch=aaaa.bbbb.cccc");
  const { ctl } = startApp(b, sampleStatus());
  await openSystem(b);
  ctl.stop();
  assert.equal(sel(b.root, '[data-role="ai-providers"]'), null);
  assert.match(b.root.textContent, /Settings loaded/);
});

// ---- Create questions: resume ---------------------------------------------------------------------------------------------------
function api(handler) {
  const calls = [];
  const fn = async (url, init = {}) => {
    const u = new URL(url);
    const call = { method: init.method || "GET", path: u.pathname.replace("/api/v1", ""), body: init.body ? JSON.parse(init.body) : undefined };
    calls.push(call);
    const r = (await handler(call)) ?? { status: 404, body: errBody("not_found", "Not Found") };
    return { ok: (r.status ?? 200) < 300, status: r.status ?? 200, json: async () => r.body };
  };
  fn.calls = calls;
  return fn;
}
const mkClient = (f) => new ApiClient("https://api.test", { fetchFn: f, getToken: () => "t" });
const baseCats = (c) => {
  if (c.method === "GET" && c.path === "/categories") return { body: okBody({ categories: [], total: 0 }) };
  if (c.method === "GET" && c.path === "/meta/difficulty") return { body: okBody({ levels: Array.from({ length: 10 }, (_, i) => ({ level: i + 1, name: String(i + 1), summary: "s" })) }) };
  return null;
};
const SETDOC = { id: "qs-7", title: "Set", category: { path: "Class 5 › Mathematics" }, difficulty: 3, created_at: "2026-12-10T18:30:00Z" };
const PARTIAL = { id: "job-7", status: "partial", requested: 5, generated: 2, resumes: 0, counts: { verified: 2 }, errors: [], set_id: "qs-7",
  message: "2 of 5 questions were created. Every configured AI provider has reached its quota or rate limit (gemini: rate_limited, openai: quota_exhausted). Try again in about 40 seconds." };

// the generate view picks up an active job through listJobs(); monitor() then shows the finished job's result - the same path a page reload takes
function generateWith(getJob, extra = () => null) {
  const f = api((c) => {
    const x = baseCats(c) ?? extra(c); if (x) return x;
    if (c.method === "GET" && c.path === "/generation/jobs") return { body: okBody({ jobs: [{ ...getJob(), status: "running" }] }) };
    if (c.method === "GET" && c.path === `/generation/jobs/${getJob().id}`) return { body: okBody(getJob()) };
    if (c.method === "GET" && c.path === "/qsets/qs-7") return { body: okBody(SETDOC) };
  });
  return f;
}

test("A stopped job offers to create ONLY the remaining questions and continues the SAME job", async () => {
  const b = browser();
  let job = PARTIAL;
  const f = generateWith(() => job, (c) => {
    if (c.method === "POST" && c.path === "/generation/jobs/job-7/resume") { job = { ...PARTIAL, status: "running", resumes: 1 }; return { status: 202, body: okBody({ job, already_running: false }) }; }
  });
  const v = createGenerateView({ client: mkClient(f), env: { jobPollMs: 15 }, openSet: () => {} });
  b.root.append(v.el);
  await until(() => sel(b.root, '[data-role="resume"]'));
  assert.equal(sel(b.root, '[data-role="resume"]').textContent, "Create the remaining 3 questions");
  assert.match(sel(b.root, '[data-role="job-message"]').textContent, /gemini: rate_limited, openai: quota_exhausted/, "the message says what happened, per provider");
  assert.ok(sel(b.root, '[data-role="open-set"]'), "what was created can be opened meanwhile");
  sel(b.root, '[data-role="resume"]').click();
  await until(() => f.calls.some((c) => c.method === "POST" && c.path === "/generation/jobs/job-7/resume"));
  assert.ok(!f.calls.some((c) => c.method === "POST" && c.path === "/generation/jobs"), "no new generation job (and no new request id) is started");
  await until(() => !sel(b.root, '[data-role="resume"]') && sel(b.root, '[data-role="stop"]'));
  job = { ...PARTIAL, status: "completed", generated: 5, resumes: 1, counts: { verified: 5 }, message: "All 5 questions were created." };
  await until(() => sel(b.root, '[data-role="job-message"]') && /All 5/.test(sel(b.root, '[data-role="job-message"]').textContent));
  assert.match(sel(b.root, '[data-role="progress-text"]').textContent, /5 of 5 questions created/);
  assert.equal(sel(b.root, '[data-role="resume"]'), null, "nothing is left to resume");
  v.destroy();
});

test("A cancelled job and a restart-interrupted job (failed after saving questions) can also be resumed; one question left reads in the singular", async () => {
  for (const [status, generated, requested, label] of [["cancelled", 1, 4, "Create the remaining 3 questions"], ["failed", 4, 5, "Create the remaining 1 question"]]) {
    const b = browser();
    const j = { ...PARTIAL, status, generated, requested };
    const v = createGenerateView({ client: mkClient(generateWith(() => j)), env: { jobPollMs: 15 }, openSet: () => {} });
    b.root.append(v.el);
    await until(() => sel(b.root, '[data-role="resume"]'));
    assert.equal(sel(b.root, '[data-role="resume"]').textContent, label);
    v.destroy();
  }
});

test("No resume button when nothing was saved, nothing is missing, or the job finished", async () => {
  for (const j of [{ ...PARTIAL, status: "failed", generated: 0, set_id: "" }, { ...PARTIAL, status: "completed", generated: 5 }, { ...PARTIAL, status: "partial", generated: 5 }]) {
    const b = browser();
    const v = createGenerateView({ client: mkClient(generateWith(() => j)), env: { jobPollMs: 15 }, openSet: () => {} });
    b.root.append(v.el);
    await until(() => sel(b.root, '[data-role="job-message"]'));
    assert.equal(sel(b.root, '[data-role="resume"]'), null, JSON.stringify({ s: j.status, g: j.generated }));
    v.destroy();
  }
});

test("When the server refuses to resume, its message is shown and the teacher can try again", async () => {
  const b = browser();
  const f = generateWith(() => PARTIAL, (c) => {
    if (c.method === "POST" && c.path === "/generation/jobs/job-7/resume") return { status: 409, body: errBody("generation_in_progress", "Another generation is still running. Wait for it to finish.") };
  });
  const v = createGenerateView({ client: mkClient(f), env: { jobPollMs: 15 }, openSet: () => {} });
  b.root.append(v.el);
  await until(() => sel(b.root, '[data-role="resume"]'));
  sel(b.root, '[data-role="resume"]').click();
  await until(() => sel(b.root, '[data-role="error"]'));
  assert.match(sel(b.root, '[data-role="error"]').textContent, /Another generation is still running/);
  assert.equal(sel(b.root, '[data-role="resume"]').disabled, false, "the button works again");
  v.destroy();
});

test("The teacher never chooses or even sees an AI provider while creating questions", async () => {
  const b = browser();
  const v = createGenerateView({ client: mkClient(api((c) => baseCats(c) ?? (c.method === "GET" && c.path === "/generation/jobs" ? { body: okBody({ jobs: [] }) } : null))), env: {}, openSet: () => {} });
  b.root.append(v.el);
  await until(() => sel(b.root, '[data-role="difficulty"]'));
  assert.ok(!/gemini|openai|groq|provider|model|api key/i.test(b.root.textContent), "no provider wording on the form");
  assert.equal(b.root.querySelectorAll("select, input, textarea").length > 0, true);
  for (const control of b.root.querySelectorAll("select, input, textarea")) {
    assert.ok(!/provider|model|gemini|openai|groq/i.test([control.id, control.name, control.getAttribute("aria-label") || ""].join(" ")), "no provider control");
  }
  v.destroy();
});

// ---- question provenance ---------------------------------------------------------------------------------------------------------
const QSET = { id: "qs-1", title: "Fractions practice", category: { path: "Class 5 › Mathematics" }, difficulty: 3, created_at: "2026-12-10T18:30:00Z", saved: false, status: "complete", requested_count: 2,
  counts: { total: 2, verified: 2, needs_review: 0, unverified: 0, verification_error: 0, rejected: 0 }, questions: [
    { id: "q1", number: 1, question_text: "What is 12 x 7?", options: { A: "74", B: "84", C: "94", D: "82" }, answer_key: "B", answer_key_basis: "verified", proposed_correct_answer: "B", final_verified_answer: "B", explanation: "x", verification_status: "VERIFIED",
      teacher_review_status: "pending", verification_details: { reason: "ok", rust: { verdict: "confirmed" }, cpp: { verdict: "confirmed" }, checked_at: "2026-12-10T18:30:00Z" }, answer_history: [], generation_provider: "openai", generation_model: "gpt-4.1-mini" },
    { id: "q2", number: 2, question_text: "What is 6 x 9?", options: { A: "45", B: "54", C: "56", D: "64" }, answer_key: "B", answer_key_basis: "verified", proposed_correct_answer: "B", final_verified_answer: "B", explanation: "", verification_status: "VERIFIED",
      teacher_review_status: "pending", verification_details: { reason: "ok", rust: { verdict: "confirmed" }, cpp: { verdict: "confirmed" }, checked_at: "2026-12-10T18:30:00Z" }, answer_history: [], generation_model: "gemini-3.5-flash-lite" }] };

test("Each question says which AI wrote it; questions saved before Phase 2.1 (no provider) still show their model", async () => {
  const b = browser();
  const f = api((c) => {
    const x = baseCats(c); if (x) return x;
    if (c.method === "GET" && c.path === "/qsets") return { body: okBody({ sets: [{ ...QSET, questions: undefined }], total: 1, limit: 10, skip: 0 }) };
    if (c.method === "GET" && c.path === "/qsets/qs-1") return { body: okBody(QSET) };
    if (c.method === "GET" && c.path === "/qsets/qs-1/attempts") return { body: okBody({ attempts: [] }) };
  });
  const v = createSetsView({ client: mkClient(f), env: { confirm: () => true } });
  b.root.append(v.el);
  await until(() => sel(b.root, '[data-role="set-table"]'));
  sel(b.root, '[data-role="open"]').click();
  await until(() => sel(b.root, '[data-role="questions"]'));
  const cards = b.root.querySelectorAll("[data-question]");
  assert.match(sel(cards[0], '[data-role="written-by"]').textContent, /^Written by OpenAI · gpt-4\.1-mini$/);
  assert.match(sel(cards[1], '[data-role="written-by"]').textContent, /^Written by AI · gemini-3\.5-flash-lite$/);
});

// ---- nothing secret or provider-specific in what ships to the browser -----------------------------------------------------------------
test("The frontend source contains no API key, no key variable name and no provider endpoint", () => {
  const root = path.join(HERE, "..");
  const files = [];
  const walk = (d) => { for (const e of fs.readdirSync(d, { withFileTypes: true })) { if (["node_modules", "dist", "tests"].includes(e.name)) continue; const p = path.join(d, e.name); e.isDirectory() ? walk(p) : files.push(p); } };
  for (const d of ["js", "css", "scripts"]) walk(path.join(root, d));
  files.push(path.join(root, "index.html"));
  assert.ok(files.length > 10);
  for (const f of files) {
    const text = fs.readFileSync(f, "utf8");
    assert.ok(!/AIza[0-9A-Za-z_-]{16,}|sk-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9]{16,}/.test(text), `${f}: looks like an API key`);
    assert.ok(!/_API_KEY|api\.openai\.com|api\.groq\.com|generativelanguage\.googleapis\.com|x-goog-api-key/i.test(text), `${f}: provider endpoint or key variable in browser code`);
  }
});
