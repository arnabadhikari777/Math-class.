// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { mount } from "../src/app";
import { saveSession } from "../src/auth";
import type { Job } from "../src/api/types";

function api(jobs: Job[], extra: Record<string, unknown> = {}) {
  const calls: string[] = [];
  const handler = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input);
    const path = new URL(url, "https://api.test/").pathname;
    calls.push(`${init?.method ?? "GET"} ${path}`);
    const ok = (data: unknown) => new Response(JSON.stringify({ ok: true, data, request_id: "r" }), { status: 200, headers: { "Content-Type": "application/json" } });
    if (path.endsWith("/jobs") && (init?.method ?? "GET") === "GET") return ok({ jobs, count: jobs.length });
    const one = jobs.find((j) => path.endsWith(`/jobs/${j.job_id}`));
    if (one) return ok(one);
    if (path.endsWith("/result")) return ok({ schema_version: 1, job_id: "job-1", pipeline: "auto", files: [], pages: [], warnings: [], stats: {} });
    if (path.endsWith("/retry")) return ok({ ...jobs[0], job_id: "job-new", status: "queued" });
    if (path.endsWith("/question-sets")) return ok({ sets: [] });
    if (path.includes("/question-sets/")) return ok({ id: "set-1", name: "P", counts: { total: 0, valid: 0, needs_review: 0, invalid: 0, requires_image: 0, duplicates_skipped: 0 }, status: "partial", source_files: [], history: [] });
    if (path.includes("/questions")) return ok({ questions: [], total: 0 });
    if (path.endsWith("/engines")) return ok({ engines: [], pipelines: [] });
    return ok(extra);
  };
  vi.stubGlobal("fetch", vi.fn(handler));
  return calls;
}
const job = (over: Record<string, unknown>): Job => ({ job_id: "job-1", engine: "orchestrator", operation: "pipeline", status: "succeeded", result_available: true, files: [{ name: "p.pdf" }], ...over } as unknown as Job);
async function open(jobs: Job[]) {
  saveSession({ token: "t", expiresAt: Date.now() + 3_600_000, teacherName: "T", backUrl: null });
  const calls = api(jobs);
  const root = document.createElement("div"); document.body.append(root);
  const app = mount(root, { apiBaseUrl: "https://api.test" });
  await app.ready;
  (root.querySelector(".job-btn") as HTMLButtonElement).click();
  await new Promise((r) => setTimeout(r, 20));
  return { root, app, calls };
}
afterEach(() => { vi.unstubAllGlobals(); document.body.innerHTML = ""; sessionStorage.clear(); });

describe("processing page", () => {
  it("leads with counts and one next action; technical details are collapsed and hold the real cause", async () => {
    const { root, app } = await open([job({ result: { mcq: { set_id: "set-1", status: "complete", counts: { total: 10, valid: 6, ready: 6, needs_review: 3, invalid: 1, requires_image: 2 }, providers_used: ["local"],
      notices: [{ code: "basic_reading_used" }], ai: { provider: "local", model: "local-sympy-v1", kind: "local_heuristic" } } }, warnings: ["local rule-based provider used: limited capability, results are heuristic"] })]);
    const status = root.querySelector('section[aria-labelledby="t-detail"]') as HTMLElement;
    expect(status.querySelector("strong")?.textContent).toContain("10 questions found");
    expect(status.querySelector('[data-testid="job-counts"]')?.textContent).toMatch(/10 found.*6 ready.*3 need review.*2 need an image.*1 failed/);
    expect(status.textContent).toContain("Basic text recognition was used. Some questions may need review because advanced AI processing was unavailable.");
    const tech = status.querySelector("details.tech") as HTMLDetailsElement;
    expect(tech.open).toBe(false);                                                    // not shown by default
    expect(tech.textContent).toContain("local rule-based provider used");              // the raw text is still there for debugging
    expect(tech.textContent).toContain("AI provider used");
    const visibleText = [...status.childNodes].filter((n) => n !== tech).map((n) => n.textContent).join(" ");
    expect(visibleText).not.toContain("local rule-based provider");                    // ...but not in the main view
    expect(status.querySelectorAll("button.primary")).toHaveLength(1);                 // exactly one next action
    tech.open = true; expect(tech.open).toBe(true);
    app.destroy();
  });
  it("a partly processed job is shown as partial with Continue, never as success or plain failure", async () => {
    const { root, calls, app } = await open([job({ status: "failed", error: { code: "partial_processing", message: "Only part of the document was processed (1 of 3 parts)", retryable: true },
      result: { mcq: { set_id: "set-1", status: "partial", pending_pages: "2, 3", counts: { total: 1, valid: 0, ready: 0, needs_review: 1, invalid: 0, requires_image: 0 } } } })]);
    const status = root.querySelector('section[aria-labelledby="t-detail"]') as HTMLElement;
    expect(status.textContent).toContain("Partly done");
    expect(status.textContent).toContain("pages still waiting: 2, 3");
    expect(status.textContent).not.toContain("Succeeded");
    expect(status.textContent).not.toContain("could not be processed");
    const cont = status.querySelector("#retry") as HTMLButtonElement;
    expect(cont.textContent).toBe("Continue processing");
    cont.click();
    await new Promise((r) => setTimeout(r, 20));
    expect(calls).toContain("POST /api/v1/jobs/job-1/retry");
    app.destroy();
  });
  it("a failure says what to do in plain words and keeps the exact error under Technical details", async () => {
    const { root, app } = await open([job({ status: "failed", error: { code: "ai_provider_failed", message: "gemini rejected the credentials (HTTP 400)", retryable: false, details: { provider_code: "provider_misconfigured" } } })]);
    const status = root.querySelector('section[aria-labelledby="t-detail"]') as HTMLElement;
    expect(status.querySelector(".error-text")?.textContent).toContain("not set up correctly");
    expect(status.querySelector("details.tech")?.textContent).toContain("gemini rejected the credentials (HTTP 400)");
    app.destroy();
  });
});
