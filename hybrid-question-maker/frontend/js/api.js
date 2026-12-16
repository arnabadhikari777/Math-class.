// The only place that talks to the Go backend. Every response is the API envelope {ok, data | error}.

export class ApiError extends Error {
  /** @param {number} status 0 = the server could not be reached */
  constructor(status, code, message, requestId = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
  }
  get unreachable() { return this.status === 0; }
}

export class ApiClient {
  /**
   * @param {string} baseUrl  origin of the Go backend, from config.js
   * @param {{getToken?: () => string|null, fetchFn?: typeof fetch, timeoutMs?: number}} opts
   */
  constructor(baseUrl, opts = {}) {
    this.base = baseUrl.replace(/\/+$/, "");
    this.getToken = opts.getToken ?? (() => null);
    this.fetchFn = opts.fetchFn ?? globalThis.fetch.bind(globalThis);
    this.timeoutMs = opts.timeoutMs ?? 12000;
  }

  async request(method, path, body) {
    const headers = { Accept: "application/json" };
    const token = this.getToken();
    if (token) headers.Authorization = `Bearer ${token}`;
    const init = { method, headers, cache: "no-store" };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), this.timeoutMs);
    init.signal = ctl.signal;
    let res;
    try {
      res = await this.fetchFn(`${this.base}/api/v1${path}`, init);
    } catch (e) {
      throw new ApiError(0, e?.name === "AbortError" ? "timeout" : "unreachable",
        e?.name === "AbortError" ? "The server did not answer in time." : "The server cannot be reached. Check your connection and try again.");
    } finally {
      clearTimeout(timer);
    }
    let payload = null;
    try { payload = await res.json(); } catch { /* not JSON */ }
    if (payload && payload.ok === true) return payload.data;
    const err = payload && payload.error;
    if (err && typeof err.code === "string") throw new ApiError(res.status, err.code, String(err.message || "Request failed"), err.request_id ?? null);
    throw new ApiError(res.status, "bad_response", res.ok ? "The server sent an unexpected answer." : `The server answered with status ${res.status}.`);
  }

  health()                  { return this.request("GET", "/health"); }
  exchangeLaunchToken(token){ return this.request("POST", "/auth/sso/exchange", { token }); }
  refreshSession()          { return this.request("POST", "/auth/session/refresh"); }
  me()                      { return this.request("GET", "/auth/me"); }
  systemStatus()            { return this.request("GET", "/system/status"); }
  checkEngine(name)         { return this.request("POST", `/engines/${encodeURIComponent(name)}/health`); }

  // ---- Phase 2 ---------------------------------------------------------------------------------------------------
  difficultyLevels()        { return this.request("GET", "/meta/difficulty"); }
  categories(params = {})   { return this.request("GET", `/categories${qs(params)}`); }
  createCategory(body)      { return this.request("POST", "/categories", body); }
  updateCategory(id, body)  { return this.request("PATCH", `/categories/${encodeURIComponent(id)}`, body); }
  archiveCategory(id)       { return this.request("POST", `/categories/${encodeURIComponent(id)}/archive`); }
  restoreCategory(id)       { return this.request("POST", `/categories/${encodeURIComponent(id)}/restore`); }
  deleteCategory(id)        { return this.request("DELETE", `/categories/${encodeURIComponent(id)}?confirm=true`); }
  importCurriculum(doc)     { return this.request("POST", "/curriculum/import", doc); }

  startGeneration(body)     { return this.request("POST", "/generation/jobs", body); }
  listJobs()                { return this.request("GET", "/generation/jobs"); }
  job(id)                   { return this.request("GET", `/generation/jobs/${encodeURIComponent(id)}`); }
  cancelJob(id)             { return this.request("POST", `/generation/jobs/${encodeURIComponent(id)}/cancel`); }
  resumeJob(id)             { return this.request("POST", `/generation/jobs/${encodeURIComponent(id)}/resume`); }   // creates ONLY the missing questions of a stopped job

  qsets(params = {})        { return this.request("GET", `/qsets${qs(params)}`); }
  qset(id)                  { return this.request("GET", `/qsets/${encodeURIComponent(id)}`); }
  updateQSet(id, body)      { return this.request("PATCH", `/qsets/${encodeURIComponent(id)}`, body); }
  deleteQSet(id)            { return this.request("DELETE", `/qsets/${encodeURIComponent(id)}?confirm=true`); }
  searchQuestions(params)   { return this.request("GET", `/generated-questions${qs(params)}`); }
  reviewQuestion(id, body)  { return this.request("PATCH", `/generated-questions/${encodeURIComponent(id)}/review`, body); }

  startTest(setId)          { return this.request("POST", `/qsets/${encodeURIComponent(setId)}/tests`); }
  attempts(setId)           { return this.request("GET", `/qsets/${encodeURIComponent(setId)}/attempts`); }
  test(id)                  { return this.request("GET", `/tests/${encodeURIComponent(id)}`); }
  saveAnswer(id, questionId, option) { return this.request("PUT", `/tests/${encodeURIComponent(id)}/answers`, { question_id: questionId, option }); }
  submitTest(id)            { return this.request("POST", `/tests/${encodeURIComponent(id)}/submit`); }
}

/** Query string from an object; empty values are left out. */
export function qs(params) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params || {})) if (v !== "" && v != null && v !== false) p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}
