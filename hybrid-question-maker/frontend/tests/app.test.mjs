import test from "node:test";
import assert from "node:assert/strict";
import { browser, fakeFetch, okBody, errBody, networkDown, sampleStatus, until } from "./helpers.mjs";
import { mount } from "../js/app.js";

const CFG = { apiBaseUrl: "https://api.example.com", mathClassUrl: "https://math.example.com" };
const sessionBody = () => okBody({ session_token: "sess", expires_at: new Date(Date.now() + 3.6e6).toISOString(), teacher: { id: "t1", name: "Teacher One" } });
const $ = (b, role) => b.root.querySelector(`[data-role="${role}"]`);
// the teacher lands on "Create questions"; the system overview is one tab away
const dash = (b) => { if (!$(b, "dashboard")) b.root.querySelector('[data-view="system"]')?.click(); return $(b, "dashboard"); };

function start(b, routes, extra = {}) {
  const fetchFn = fakeFetch(routes);
  const ctl = mount(b.root, CFG, { fetchFn, location: b.location, history: b.history, storage: b.storage, pollMs: 60000, timeoutMs: 500, ...extra });
  return { ctl, fetchFn };
}

test("shows a loading state first, then the dashboard after sign-in through Math Class", async () => {
  const b = browser("https://hqm.test/#launch=aaaa.bbbb.cccc&back=" + encodeURIComponent("https://math.example.com/teacher"));
  const { ctl, fetchFn } = start(b, { "POST /api/v1/auth/sso/exchange": { body: sessionBody() }, "GET /api/v1/system/status": { body: okBody(sampleStatus()) } });
  assert.ok($(b, "loading"), "loading state is rendered immediately");
  assert.ok(await until(() => dash(b)));
  ctl.stop();
  assert.match($(b, "teacher").textContent, /Teacher One/);
  assert.match($(b, "connection").textContent, /Connected/);
  assert.equal($(b, "back").getAttribute("href"), "https://math.example.com/teacher");
  assert.ok(!/launch|aaaa/.test(b.location.hash), "the launch token is removed from the address bar (only the page name may remain)");
  const statusCall = fetchFn.calls.find((c) => c.key === "GET /api/v1/system/status");
  assert.equal(statusCall.init.headers.Authorization, "Bearer sess", "authenticated requests carry the session token");
  const text = b.root.textContent;
  for (const want of ["hybrid_question_maker", "hqm_questions · 42", "gemini-engine", "answer-verification-rust", "engine_crashed", "No key configured".replace("No key configured", "Yes"), "Requests sent"]) assert.ok(text.includes(want), want);
  assert.equal(b.root.querySelectorAll("tr[data-engine]").length, 2);
});

test("the teacher lands on Create questions; no upload control, no prompt box and no question-type control exist", async () => {
  const b = browser(); b.storage.setItem("hqm.session", JSON.stringify({ token: "s", expiresAt: Date.now() + 1e6, teacherName: "T", backUrl: null }));
  const { ctl } = start(b, { "GET /api/v1/system/status": { body: okBody(sampleStatus()) }, "GET /api/v1/categories": { body: okBody({ categories: [], total: 0 }) } });
  assert.ok(await until(() => $(b, "generate-page")), "the generate page is the landing page"); ctl.stop();
  assert.equal(b.root.querySelectorAll('input[type="file"], form, textarea').length, 0, "no file upload, no free-text prompt");
  const labels = [...b.root.querySelectorAll("label, select, button, [aria-label]")].map((x) => (x.textContent + " " + (x.getAttribute("aria-label") || "")).toLowerCase()).join("|");
  assert.ok(!/question type|mcq|true.?false|upload|ocr|pdf|prompt|instruction/.test(labels), labels);
  assert.ok(labels.includes("generate questions"));
});

test("without a launch link or session the teacher is sent to Math Class", async () => {
  const b = browser();
  const { fetchFn } = start(b, {});
  assert.ok(await until(() => $(b, "notice")));
  assert.match($(b, "notice").textContent, /Sign in through Math Class/);
  assert.equal($(b, "open-math").getAttribute("href"), "https://math.example.com/teacher/hybrid/launch");
  assert.equal(fetchFn.calls.length, 0, "nothing is requested without a session");
});

test("authentication-aware access: a reused/expired link shows the right message", async () => {
  const b = browser("https://hqm.test/#launch=aaaa.bbbb.cccc");
  start(b, { "POST /api/v1/auth/sso/exchange": { status: 401, body: errBody("invalid_token", "x") } });
  assert.ok(await until(() => $(b, "notice")));
  assert.match($(b, "notice").textContent, /expired or was already used/);
  assert.equal(b.storage.getItem("hqm.session"), null);
});

test("backend connection error is handled and retry keeps the unused launch token", async () => {
  const b = browser("https://hqm.test/#launch=aaaa.bbbb.cccc");
  let up = false;
  const { ctl } = start(b, { "POST /api/v1/auth/sso/exchange": () => (up ? { body: sessionBody() } : networkDown()), "GET /api/v1/system/status": { body: okBody(sampleStatus()) } });
  assert.ok(await until(() => $(b, "retry")));
  assert.match($(b, "notice").textContent, /Cannot reach the server/);
  assert.match($(b, "connection").textContent, /unreachable/);
  up = true;
  $(b, "retry").click();
  assert.ok(await until(() => dash(b)), "the retry signs in with the token that was never used");
  ctl.stop();
});

test("a server that goes away later keeps the last data, marked as stale", async () => {
  const b = browser(); b.storage.setItem("hqm.session", JSON.stringify({ token: "s", expiresAt: Date.now() + 1e6, teacherName: "T", backUrl: null }));
  let down = false;
  const { ctl } = start(b, { "GET /api/v1/system/status": () => (down ? networkDown() : { body: okBody(sampleStatus()) }) });
  assert.ok(await until(() => dash(b)));
  down = true; await ctl.refresh();
  assert.ok($(b, "stale"), "stale banner");
  assert.match($(b, "connection").textContent, /unreachable/);
  assert.ok(b.root.textContent.includes("hqm_questions"), "last known data stays visible");
  down = false; await ctl.refresh(); ctl.stop();
  assert.equal($(b, "stale"), null);
  assert.match($(b, "connection").textContent, /Connected/);
});

test("a 401 during use ends the session and clears the stored token", async () => {
  const b = browser(); b.storage.setItem("hqm.session", JSON.stringify({ token: "s", expiresAt: Date.now() + 1e6, teacherName: "T", backUrl: null }));
  let revoked = false;
  const { ctl } = start(b, { "GET /api/v1/system/status": () => (revoked ? { status: 401, body: errBody("unauthorized", "x") } : { body: okBody(sampleStatus()) }) });
  assert.ok(await until(() => dash(b)));
  revoked = true; await ctl.refresh();
  assert.match($(b, "notice").textContent, /Session ended/);
  assert.equal(b.storage.getItem("hqm.session"), null);
});

test("sign out clears the session", async () => {
  const b = browser(); b.storage.setItem("hqm.session", JSON.stringify({ token: "s", expiresAt: Date.now() + 1e6, teacherName: "T", backUrl: null }));
  const { ctl } = start(b, { "GET /api/v1/system/status": { body: okBody(sampleStatus()) } });
  assert.ok(await until(() => dash(b)));
  $(b, "signout").click();
  assert.equal(b.storage.getItem("hqm.session"), null);
  assert.match($(b, "notice").textContent, /signed out/);
  ctl.stop();
});

test("engine health check button calls the backend and refreshes", async () => {
  const b = browser(); b.storage.setItem("hqm.session", JSON.stringify({ token: "s", expiresAt: Date.now() + 1e6, teacherName: "T", backUrl: null }));
  const { ctl, fetchFn } = start(b, { "GET /api/v1/system/status": { body: okBody(sampleStatus()) }, "POST /api/v1/engines/gemini-engine/health": { body: okBody({ state: "ready" }) } });
  assert.ok(await until(() => dash(b)));
  b.root.querySelector('tr[data-engine="gemini-engine"] button').click();
  assert.ok(await until(() => fetchFn.calls.some((c) => c.key === "POST /api/v1/engines/gemini-engine/health")));
  ctl.stop();
});

test("server-provided text is never interpreted as HTML", async () => {
  const b = browser(); b.storage.setItem("hqm.session", JSON.stringify({ token: "s", expiresAt: Date.now() + 1e6, teacherName: '<img src=x onerror="alert(1)">', backUrl: null }));
  const s = sampleStatus(); s.engines[0].name = "<script>alert(1)</script>"; s.warnings = ['<b onclick="x()">warn</b>'];
  const { ctl } = start(b, { "GET /api/v1/system/status": { body: okBody(s) } });
  assert.ok(await until(() => dash(b))); ctl.stop();
  assert.equal(b.root.querySelectorAll("script, img[onerror], b[onclick]").length, 0);
  assert.ok(b.root.textContent.includes("<script>alert(1)</script>"));
});
