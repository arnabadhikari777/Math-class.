import { JSDOM } from "jsdom";

/** Installs a fresh browser-like environment (document, sessionStorage, location ...) and returns it. */
export function browser(url = "https://hqm.test/") {
  const dom = new JSDOM('<!doctype html><html><body><div id="app"></div></body></html>', { url, pretendToBeVisual: true });
  const w = dom.window;
  globalThis.document = w.document;
  globalThis.Node = w.Node;
  globalThis.window = w;
  return { dom, window: w, document: w.document, root: w.document.getElementById("app"), location: w.location, history: w.history, storage: w.sessionStorage };
}

/** Builds a fetch double from {"METHOD /path": response | (init) => response}. Response = {status, body} or throws. */
export function fakeFetch(routes) {
  const calls = [];
  const fn = async (url, init = {}) => {
    const u = new URL(url);
    const key = `${init.method || "GET"} ${u.pathname}`;
    calls.push({ key, init, url: String(url) });
    const route = routes[key];
    if (!route) return jsonResponse(404, { ok: false, error: { code: "not_found", message: "Not Found", request_id: "x" } });
    const r = typeof route === "function" ? await route(init) : route;
    if (r instanceof Error) throw r;
    return jsonResponse(r.status ?? 200, r.body);
  };
  fn.calls = calls;
  return fn;
}

function jsonResponse(status, body) {
  return { ok: status >= 200 && status < 300, status, json: async () => body };
}

export const okBody = (data) => ({ ok: true, data });
export const errBody = (code, message) => ({ ok: false, error: { code, message, request_id: "req-test0001" } });
export const networkDown = () => Object.assign(new TypeError("fetch failed"), { name: "TypeError" });

export const sampleStatus = () => ({
  service: "hybrid-question-maker", version: "1.0.0-phase1", api_version: "v1", phase: 1, environment: "production", uptime_s: 125,
  database: { mode: "mongodb", name: "hybrid_question_maker", init: "ok", inventory: { database: "hybrid_question_maker", collections: [
    { name: "hqm_questions", owned_by_hqm: true, documents: 42, indexes: ["_id_", "owner_content_key"] }, { name: "hqm_jobs", owned_by_hqm: true, documents: 7, indexes: ["_id_"] }] } },
  gemini: { configured: true, key_count: 2, default_model: "gemini-test", requests_made: 0, note: "Kept for older dashboards: see \"ai\" for every provider. API keys stay inside the engine and are never shown." },
  sso: { configured: true, issuer: "math-class", audience: "hybrid-question-maker" },
  engines: [
    { name: "gemini-engine", language: "python", kind: "ai", version: "0.1.0", state: "ready", alive: true, rss_kb: 12000, operations: [], restarts: 0, health: { state: "ready", latency_ms: 0.4 } },
    { name: "answer-verification-rust", language: "rust", kind: "verification", version: "0.1.0", state: "unavailable", alive: false, last_error: "engine_crashed: engine process ended unexpectedly", operations: [], restarts: 1 },
  ],
  engine_problems: [], resources: { goroutines: 20, engines_rss_kb_total: 15000 }, warnings: [],
});

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
export async function until(cond, ms = 3000) {
  const t0 = Date.now();
  while (Date.now() - t0 < ms) { if (cond()) return true; await sleep(10); }
  return cond();
}

/** /system/status of a Phase 2.1 backend: the "ai" block next to the legacy "gemini" one. */
export const sampleAiStatus = () => ({
  ...sampleStatus(),
  ai: {
    default_provider: "gemini", fallback_enabled: true, order: ["gemini", "openai", "groq"], configured_order: ["gemini", "openai"], timeout_s: 60, max_retries: 2, runtime_available: true,
    providers: [
      { provider: "gemini", configured: true, key_count: 2, model: "gemini-test", structured: "", is_default: true },
      { provider: "openai", configured: true, key_count: 1, model: "", structured: "", is_default: false },
      { provider: "groq", configured: false, key_count: 0, model: "", structured: "", is_default: false },
    ],
    runtime: { default_provider: "gemini", fallback_enabled: true, providers: [
      { provider: "gemini", configured: true, usable_key: false, ready: false, state: "rate_limited", model: "gemini-test", rate_limited_for_s: 42, key_slots: { slots: 2, usable: 0 }, last_success_at: "2026-12-10T18:29:59Z", last_error_category: "rate_limited" },
      { provider: "openai", configured: true, usable_key: true, ready: true, state: "ready", model: "gpt-4.1-mini", rate_limited_for_s: 0, key_slots: { slots: 1, usable: 1 }, last_success_at: "2026-12-11T11:00:00Z", last_error_category: null },
      { provider: "groq", configured: false, usable_key: false, ready: false, state: "not_configured", model: "llama-3.3-70b-versatile", rate_limited_for_s: 0, key_slots: { slots: 0, usable: 0 }, last_success_at: null, last_error_category: null },
    ] },
  },
});
