// Frontend <-> REAL Go backend (compiled binary, four real engines, tokens minted by Math Class's own Python signer).
// Needs HQM_ORCHESTRATOR_BIN. With HQM_REQUIRE_INTEGRATION=1 a missing prerequisite is a failure, not a skip.
import test from "node:test";
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { createServer } from "node:net";
import { existsSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { browser, until } from "./helpers.mjs";
import { ApiClient, ApiError } from "../js/api.js";
import { signIn } from "../js/auth.js";
import { mount } from "../js/app.js";

const here = dirname(fileURLToPath(import.meta.url));
const hqm = join(here, "..", "..");
const bin = process.env.HQM_ORCHESTRATOR_BIN;
const required = process.env.HQM_REQUIRE_INTEGRATION === "1";
const SSO = "integration-sso-secret-0123456789-abcdef";

const freePort = () => new Promise((res) => { const s = createServer(); s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); }); });
const mint = (n = 1) => execFileSync("python3", [join(hqm, "tests", "mathclass_launch_token.py"), String(n)], {
  encoding: "utf8", env: { ...process.env, HYBRID_SSO_SECRET: SSO, HYBRID_TEACHER_ID: "teacher-fe", HYBRID_TEACHER_NAME: "Frontend Teacher" } }).trim().split("\n");

let proc, base, stderr = "";
async function boot() {
  const port = await freePort();
  base = `http://127.0.0.1:${port}`;
  proc = spawn(bin, ["serve"], { cwd: join(hqm, "backend", "go-orchestrator"), stdio: ["ignore", "ignore", "pipe"], env: {
    PATH: process.env.PATH, HOME: process.env.HOME, HYBRID_ENV: "testing", HYBRID_STORE: "memory", PORT: String(port), HYBRID_BIND: "127.0.0.1",
    HYBRID_SECRET_KEY: "a".repeat(40), INTERNAL_API_SECRET: "b".repeat(40), HYBRID_SSO_SECRET: SSO, HYBRID_ENGINES_DIR: join(hqm, "engines"),
    HYBRID_ALLOWED_ORIGINS: "https://hqm-web.test", GEMINI_API_KEY_1: "AIzaFAKE-KEY-FOR-TESTING-0123456789abcdef", HYBRID_RATE_LIMIT_PER_MIN: "600" } });
  proc.stderr.on("data", (d) => { stderr += d; });
  const ok = await until(() => false, 0) || await (async () => {
    for (let i = 0; i < 200; i++) {
      try { const r = await fetch(`${base}/api/v1/health/ready`); if (r.status === 200) return true; } catch { /* not up yet */ }
      await new Promise((r) => setTimeout(r, 100));
    }
    return false;
  })();
  assert.ok(ok, `backend did not become ready. stderr: ${stderr}`);
}

test("frontend talks to the real Go backend", async (t) => {
  if (!bin || !existsSync(bin)) {
    if (required) assert.fail("HQM_ORCHESTRATOR_BIN is not set or the binary does not exist");
    return t.skip("HQM_ORCHESTRATOR_BIN not set");
  }
  await boot();
  t.after(() => proc.kill("SIGKILL"));

  await t.test("liveness and CORS preflight", async () => {
    const live = await (await fetch(`${base}/api/v1/health`)).json();
    assert.equal(live.ok, true); assert.equal(live.data.phase, 2);
    const pre = await fetch(`${base}/api/v1/system/status`, { method: "OPTIONS", headers: { Origin: "https://hqm-web.test", "Access-Control-Request-Method": "GET" } });
    assert.equal(pre.status, 204);
    assert.equal(pre.headers.get("access-control-allow-origin"), "https://hqm-web.test");
  });

  await t.test("unauthenticated requests are refused with the API error envelope", async () => {
    const c = new ApiClient(base);
    await assert.rejects(c.systemStatus(), (e) => e instanceof ApiError && e.status === 401 && e.code === "unauthorized");
  });

  const [token1, token2] = mint(2);
  let session;
  await t.test("a token from Math Class's real signer signs the teacher in through the frontend code", async () => {
    const b = browser(`https://hqm.test/#launch=${token1}&back=${encodeURIComponent("https://mathclass.test/teacher")}`);
    const r = await signIn(new ApiClient(base), b.location, b.history, b.storage);
    assert.ok(r.ok, JSON.stringify(r));
    assert.equal(r.session.teacherName, "Frontend Teacher");
    assert.equal(b.location.hash, "");
    session = r.session;
    // the same link a second time is refused (single use)
    const b2 = browser(`https://hqm.test/#launch=${token1}`);
    const again = await signIn(new ApiClient(base), b2.location, b2.history, b2.storage);
    assert.equal(again.ok, false); assert.equal(again.reason, "expired_link");
  });

  await t.test("system status shows four ready engines, Gemini settings loaded with zero requests, no secrets", async () => {
    const c = new ApiClient(base, { getToken: () => session.token });
    const s = await c.systemStatus();
    assert.deepEqual(s.engines.map((e) => e.name).sort(), ["answer-verification-cpp", "answer-verification-rust", "gemini-engine", "question-export"]);
    for (const e of s.engines) assert.equal(e.state, "ready", e.name);
    assert.deepEqual(s.engines.map((e) => e.language).sort(), ["cpp", "java", "python", "rust"]);
    assert.equal(s.gemini.configured, true); assert.equal(s.gemini.key_count, 1); assert.equal(s.gemini.requests_made, 0);
    assert.equal(s.database.mode, "memory"); assert.equal(s.phase, 2);
    assert.ok(!JSON.stringify(s).includes("AIzaFAKE") && !JSON.stringify(s).includes(SSO));
    const h = await c.checkEngine("question-export");
    assert.equal(h.state, "ready");
    await assert.rejects(c.checkEngine("nope"), (e) => e.status === 404);
  });

  await t.test("categories and question sets through the real backend (IST time endpoint, auto classes, hierarchy rules)", async () => {
    const c = new ApiClient(base, { getToken: () => session.token });
    const { categories } = await c.categories({ kind: "class" });
    assert.equal(categories.length, 12);
    const class5 = categories.find((x) => x.class_number === 5);
    const subject = await c.createCategory({ kind: "subject", parent_id: class5.id, name: "Mathematics" });
    const chapter = await c.createCategory({ kind: "chapter", parent_id: subject.id, name: "Fractions" });
    await assert.rejects(c.createCategory({ kind: "chapter", parent_id: class5.id, name: "Wrong parent" }), (e) => e.status === 422);
    await assert.rejects(c.createCategory({ kind: "subject", parent_id: class5.id, name: " mathematics " }), (e) => e.code === "duplicate_category");
    const renamed = await c.updateCategory(chapter.id, { name: "Fractions and Decimals" });
    assert.equal(renamed.name, "Fractions and Decimals");
    const sets = await c.qsets({ chapter_id: chapter.id });
    assert.equal(sets.total, 0);
    const found = await c.searchQuestions({ class_id: class5.id, subject_id: subject.id, chapter_id: chapter.id });
    assert.deepEqual([found.total, found.questions.length], [0, 0]);
    const time = await (await fetch(`${base}/api/v1/meta/time`)).json();
    assert.equal(time.data.timezone, "Asia/Kolkata"); assert.equal(time.data.utc_offset, "+05:30");
    assert.ok(time.data.ist.endsWith("+05:30"));
    // a generation request with an invalid selection is refused before anything runs
    await assert.rejects(c.startGeneration({ request_id: "req-int-0001", class_id: class5.id, subject_id: subject.id, chapter_id: chapter.id, difficulty: 11, count: 3 }), (e) => e.status === 422 && e.code === "invalid_selection");
  });

  await t.test("the real UI renders the real backend's status", async () => {
    const b = browser();
    b.storage.setItem("hqm.session", JSON.stringify({ ...session, backUrl: null }));
    const ctl = mount(b.root, { apiBaseUrl: base, mathClassUrl: null }, { location: b.location, history: b.history, storage: b.storage, pollMs: 60000 });
    assert.ok(await until(() => b.root.querySelector('[data-role="generate-page"]'), 5000), "the teacher lands on Create questions");
    assert.ok(await until(() => b.root.querySelectorAll('[data-field="class"] option').length === 13, 5000), "the 12 classes were created automatically by the backend");
    b.root.querySelector('[data-view="system"]').click();
    assert.ok(await until(() => b.root.querySelector('[data-role="dashboard"]'), 5000));
    assert.equal(b.root.querySelectorAll("tr[data-engine]").length, 4);
    assert.match(b.root.querySelector('[data-role="connection"]').textContent, /Connected/);

    // a genuine connection failure: the backend goes away
    proc.kill("SIGKILL");
    await new Promise((r) => proc.once("exit", r));
    await ctl.refresh();
    ctl.stop();
    assert.match(b.root.querySelector('[data-role="connection"]').textContent, /unreachable/);
    assert.ok(b.root.querySelector('[data-role="stale"]'), "stale-data banner after the backend died");
  });
  void token2;
});
