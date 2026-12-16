import test from "node:test";
import assert from "node:assert/strict";
import { browser, fakeFetch, okBody, errBody, networkDown } from "./helpers.mjs";
import { loadConfig, DEFAULT_API } from "../js/config.js";
import { ApiClient, ApiError } from "../js/api.js";
import { parseLaunchHash, safeBackUrl, loadSession, saveSession, signIn } from "../js/auth.js";
import { formatDuration, formatKB, engineTone } from "../js/ui.js";

const JWT = "aaaa.bbbb.cccc";

test("config: runtime config.json wins, bad values fall back to the development default", async () => {
  const good = fakeFetch({ "GET /config.json": { body: { apiBaseUrl: "https://api.example.com/", mathClassUrl: "https://math.example.com" } } });
  assert.deepEqual(await loadConfig(good, "https://hqm.test"), { apiBaseUrl: "https://api.example.com", mathClassUrl: "https://math.example.com", source: "config.json" });
  for (const body of [{ apiBaseUrl: "javascript:alert(1)" }, { apiBaseUrl: "" }, {}, { apiBaseUrl: 5 }]) {
    assert.equal((await loadConfig(fakeFetch({ "GET /config.json": { body } }), "https://hqm.test")).apiBaseUrl, DEFAULT_API);
  }
  assert.equal((await loadConfig(async () => { throw networkDown(); })).source, "default");
});

test("auth: launch hash parsing accepts only a well-formed token", () => {
  assert.deepEqual(parseLaunchHash(`#launch=${JWT}&back=${encodeURIComponent("https://math.example.com/teacher")}`), { token: JWT, back: "https://math.example.com/teacher" });
  for (const bad of ["", "#", "#launch=", "#launch=notatoken", `#launch=${"a".repeat(5000)}.b.c`, "#launch=a.b", "#launch=a b.c.d", "#other=1"]) assert.equal(parseLaunchHash(bad), null, bad);
});

test("auth: the back link can never be a script, data or credentialed URL", () => {
  assert.equal(safeBackUrl("https://math.example.com/x"), "https://math.example.com/x");
  assert.equal(safeBackUrl("http://localhost:5000/x"), "http://localhost:5000/x");
  for (const bad of ["javascript:alert(1)", "data:text/html,x", "http://evil.example.com", "https://user:pw@evil.example.com", "//evil.example.com", "not a url", null, "x".repeat(600)]) assert.equal(safeBackUrl(bad), null, String(bad));
});

test("auth: sessions live in the tab storage and expire", () => {
  const { storage } = browser();
  saveSession({ token: "t", expiresAt: Date.now() + 60000, teacherName: "Teacher", backUrl: "https://math.example.com/" }, storage);
  assert.equal(loadSession(storage).teacherName, "Teacher");
  saveSession({ token: "t", expiresAt: Date.now() - 1, teacherName: "x", backUrl: null }, storage);
  assert.equal(loadSession(storage), null);
  storage.setItem("hqm.session", "{broken");
  assert.equal(loadSession(storage), null);
  saveSession(null, storage);
  assert.equal(storage.getItem("hqm.session"), null);
});

test("api: success, error envelope, unreachable and timeout are told apart", async () => {
  const f = fakeFetch({ "GET /api/v1/ok": { body: okBody({ a: 1 }) }, "GET /api/v1/denied": { status: 401, body: errBody("unauthorized", "Missing or invalid credentials") },
    "GET /api/v1/html": { status: 502, body: undefined }, "GET /api/v1/down": networkDown() });
  const c = new ApiClient("https://api.example.com/", { fetchFn: f, getToken: () => "tok" });
  assert.deepEqual(await c.request("GET", "/ok"), { a: 1 });
  assert.equal(f.calls[0].init.headers.Authorization, "Bearer tok");
  assert.equal(f.calls[0].url, "https://api.example.com/api/v1/ok");
  await assert.rejects(c.request("GET", "/denied"), (e) => e instanceof ApiError && e.status === 401 && e.code === "unauthorized" && e.requestId === "req-test0001");
  await assert.rejects(c.request("GET", "/html"), (e) => e.code === "bad_response" && e.status === 502);
  await assert.rejects(c.request("GET", "/down"), (e) => e.unreachable && e.code === "unreachable" && /cannot be reached/.test(e.message));
  const slow = new ApiClient("https://api.example.com", { timeoutMs: 20, fetchFn: (u, init) => new Promise((_, rej) => init.signal.addEventListener("abort", () => rej(Object.assign(new Error("aborted"), { name: "AbortError" })))) });
  await assert.rejects(slow.request("GET", "/x"), (e) => e.code === "timeout" && e.unreachable);
});

test("auth: signIn removes the token from the address bar before anything else and keeps it out of storage", async () => {
  const b = browser(`https://hqm.test/#launch=${JWT}&back=${encodeURIComponent("https://math.example.com/teacher")}`);
  let seenHashDuringRequest = "unset";
  const f = fakeFetch({ "POST /api/v1/auth/sso/exchange": () => { seenHashDuringRequest = b.location.hash; return { body: okBody({ session_token: "sess", expires_at: new Date(Date.now() + 3.6e6).toISOString(), teacher: { id: "t1", name: "Teacher One" } }) }; } });
  const r = await signIn(new ApiClient("https://api.example.com", { fetchFn: f }), b.location, b.history, b.storage);
  assert.equal(seenHashDuringRequest, "", "the launch token must already be gone from the address bar when the request is sent");
  assert.ok(r.ok && r.session.teacherName === "Teacher One" && r.session.backUrl === "https://math.example.com/teacher");
  assert.ok(!b.storage.getItem("hqm.session").includes(JWT), "the launch token itself is never stored");
  assert.equal(JSON.parse(f.calls[0].init.body).token, JWT);
});

test("auth: signIn outcomes (no session, reused link, network down keeps the token for a retry)", async () => {
  let b = browser("https://hqm.test/");
  const c = new ApiClient("https://api.example.com", { fetchFn: fakeFetch({}) });
  assert.deepEqual((await signIn(c, b.location, b.history, b.storage)).reason, "no_session");

  b = browser(`https://hqm.test/#launch=${JWT}`);
  const used = new ApiClient("https://api.example.com", { fetchFn: fakeFetch({ "POST /api/v1/auth/sso/exchange": { status: 401, body: errBody("invalid_token", "x") } }) });
  assert.equal((await signIn(used, b.location, b.history, b.storage)).reason, "expired_link");

  b = browser(`https://hqm.test/#launch=${JWT}`);
  const down = new ApiClient("https://api.example.com", { fetchFn: fakeFetch({ "POST /api/v1/auth/sso/exchange": networkDown() }) });
  const r = await signIn(down, b.location, b.history, b.storage);
  assert.ok(!r.ok && r.unreachable && r.launch.token === JWT, "an unreachable server must not lose the unused launch token");
  const good = new ApiClient("https://api.example.com", { fetchFn: fakeFetch({ "POST /api/v1/auth/sso/exchange": { body: okBody({ session_token: "s", expires_at: new Date(Date.now() + 1e6).toISOString(), teacher: { id: "t", name: "T" } }) } }) });
  assert.ok((await signIn(good, b.location, b.history, b.storage, r.launch)).ok, "retry with the kept token");
});

test("ui helpers", () => {
  assert.equal(formatDuration(5), "5s"); assert.equal(formatDuration(125), "2m 5s"); assert.equal(formatDuration(7260), "2h 1m");
  assert.equal(formatKB(0), "-"); assert.equal(formatKB(512), "512 kB"); assert.equal(formatKB(2048), "2.0 MB");
  assert.equal(engineTone("ready"), "ok"); assert.equal(engineTone("unavailable"), "bad"); assert.equal(engineTone("???"), "muted");
});
