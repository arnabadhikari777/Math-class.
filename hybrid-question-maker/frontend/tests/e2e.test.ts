/**
 * End-to-end: the real API client against a RUNNING Go orchestrator with real engines.
 * Skipped unless HQM_E2E_API_URL and HQM_E2E_KEY (+ HQM_E2E_OTHER_KEY for isolation) are set.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { ApiClient, ApiError } from "../src/api/client";
import type { Job } from "../src/api/types";

const URL_ = process.env.HQM_E2E_API_URL;
const KEY = process.env.HQM_E2E_KEY ?? "";
const OTHER = process.env.HQM_E2E_OTHER_KEY ?? "";
const FIX = join(__dirname, "../../shared/fixtures");
const fileOf = (name: string, type: string) => new File([readFileSync(join(FIX, name))], name, { type });

async function finish(api: ApiClient, id: string): Promise<Job> {
  for (let i = 0; i < 600; i++) {
    const j = await api.getJob(id);
    if (["succeeded", "failed", "cancelled"].includes(j.status)) return j;
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error("job did not finish");
}

describe.skipIf(!URL_)("frontend client against the live Go API", () => {
  const api = new ApiClient({ apiBaseUrl: URL_ ?? "http://x", getKey: () => KEY });

  it("health and engine status", async () => {
    expect((await api.health()).status).toBe("ok");
    const e = await api.engines(true);
    expect(e.engines.map((x) => x.name).sort()).toEqual(["ai-engine", "image-processing", "mcq-engine", "ocr-engine", "pdf-extraction"]);
    expect(e.engines.every((x) => x.status === "ok")).toBe(true);
  });

  it("wrong or missing key gives a clean ApiError", async () => {
    const bad = new ApiClient({ apiBaseUrl: URL_ ?? "", getKey: () => "nope-nope-nope-nope-nope" });
    await expect(bad.listJobs()).rejects.toMatchObject({ code: "unauthorized", status: 401 });
    const unreachable = new ApiClient({ apiBaseUrl: "http://127.0.0.1:9", getKey: () => KEY });
    await expect(unreachable.health()).rejects.toMatchObject({ code: "network_error" });
  });

  it("uploads a Bengali+English scan, tracks it, previews text and downloads the file", async () => {
    const job = await api.createJob([fileOf("bn_en_line.png", "image/png")], { pipeline: "image", languages: "ben+eng" });
    expect(job.status).toBe("queued");
    const done = await finish(api, job.job_id);
    expect(done.status).toBe("succeeded");
    expect(done.progress?.percent).toBe(100);
    const content = await api.getResult(job.job_id);
    const page = content.pages[0]!;
    expect(page.text).toContain("Mathematics Class Test Paper");
    expect(page.text).toContain("প্রশ্ন");
    expect(page.lines?.[0]?.words?.length).toBeGreaterThan(0);
    const ref = done.output_refs?.find((r) => r.kind === "image");
    expect(ref).toBeDefined();
    const blob = await api.fileBlob(ref!.url);
    expect(blob.size).toBeGreaterThan(100);
    expect((await api.listJobs()).jobs.some((j) => j.job_id === job.job_id)).toBe(true);
  });

  it("server-side upload validation surfaces as ApiError", async () => {
    await expect(api.createJob([new File(["just text"], "x.pdf")], { pipeline: "auto" })).rejects.toMatchObject({ code: "unsupported_file_type", status: 415 });
    await expect(api.createJob([fileOf("text_en.pdf", "application/pdf")], { pipeline: "image" })).rejects.toMatchObject({ code: "invalid_options" });
  });

  it("scanned PDF, page selection, AI step, failed job retry", async () => {
    const job = await api.createJob([fileOf("scanned_mixed.pdf", "application/pdf")], { pipeline: "auto", languages: "eng", pages: [2] });
    const done = await finish(api, job.job_id);
    expect(done.status).toBe("succeeded");
    const c = await api.getResult(job.job_id);
    expect(c.pages.map((p) => p.page_number)).toEqual([2]);
    expect(c.pages[0]?.text_source).toBe("ocr");
    const ai = await api.createAiJob({ content_job_id: job.job_id, pages: [2], ai: { operation: "understand_question" } });
    const aiDone = await finish(api, ai.job_id);
    expect(aiDone.status).toBe("succeeded");
    expect((await api.getResult(ai.job_id)).ai?.validated).toBe(true);
    const bad = await api.createJob([new File([readFileSync(join(FIX, "text_en.pdf"))], "p.pdf")], { pipeline: "normal_pdf", pages: [1], ai: { operation: "reason_math", params: { provider: "openai" } } });
    const failed = await finish(api, bad.job_id);
    expect(failed.status).toBe("failed");
    expect(failed.error?.code).toBe("ai_provider_failed");
    const retried = await api.retry(bad.job_id);
    expect(retried.retry_of).toBe(bad.job_id);
    expect((await finish(api, retried.job_id)).status).toBe("failed");
  });

  it.skipIf(!OTHER)("another user cannot see or touch the job", async () => {
    const mine = await api.createJob([fileOf("en_math.png", "image/png")], { pipeline: "image" });
    const other = new ApiClient({ apiBaseUrl: URL_ ?? "", getKey: () => OTHER });
    await expect(other.getJob(mine.job_id)).rejects.toBeInstanceOf(ApiError);
    await expect(other.getJob(mine.job_id)).rejects.toMatchObject({ status: 404 });
    await expect(other.cancel(mine.job_id)).rejects.toMatchObject({ status: 404 });
    await finish(api, mine.job_id);
  });
});
