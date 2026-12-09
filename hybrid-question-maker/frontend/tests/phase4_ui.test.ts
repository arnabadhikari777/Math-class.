// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../src/api/client";
import type { Job, Question, QuestionSet } from "../src/api/types";
import { noticeText, summarizeJob, technicalDetails } from "../src/ui/processing";
import { ANSWER_TEXT, Review, statusOf } from "../src/ui/review";

function q(over: Partial<Question> = {}): Question {
  return { id: "q-1", set_id: "set-1", job_id: "job-1", question_text: "2 + 2?", options: { A: "3", B: "4", C: "5", D: "6" }, correct_option: "B", explanation: "", subject: "Mathematics", topic: "Arithmetic",
    difficulty: "easy", language: "en", requires_image: false, image_requirement_note: null, teacher_image: null, source_figure_refs: [], source: { file_name: "p.pdf", page_number: 1 }, confidence: 0.9, flags: [],
    answer_verified: false, validation_status: "valid", validation_issues: [], origin: "extracted", teacher_reviewed: false, saved: false, teacher_edited: false, version: 1, created_at: "", updated_at: "", ...over };
}
const SET: QuestionSet = { id: "set-1", job_id: "job-1", name: "P", source_files: ["p.pdf"], counts: { total: 1, valid: 1, needs_review: 0, invalid: 0, requires_image: 0, duplicates_skipped: 0 }, status: "complete", history: [], created_at: "", updated_at: "" };
async function render(items: Question[]) {
  const client = { getSet: vi.fn().mockResolvedValue(SET), listQuestions: vi.fn().mockResolvedValue({ questions: items, total: items.length }) } as unknown as ApiClient;
  const box = document.createElement("div"); document.body.append(box);
  const review = new Review(box, client, { notify: vi.fn(), bankUrl: () => "https://m/x" });
  await review.show("set-1");
  return box;
}
const job = (over: Partial<Job> & Record<string, unknown> = {}): Job => ({ job_id: "job-1", engine: "orchestrator", operation: "pipeline", status: "succeeded", result_available: true, ...over } as unknown as Job);

describe("answer badges (no blanket 'Answer not verified')", () => {
  it("never shows 'Answer not verified' and distinguishes source answers from independent verification", async () => {
    const box = await render([
      q({ id: "a", answer_status: "source_matched", answer_source: "source_key" }), q({ id: "b", answer_status: "independently_verified", answer_verified: true }),
      q({ id: "c", answer_status: "answer_mismatch" }), q({ id: "d", answer_status: "verification_uncertain", answer_source: "ai", validation_status: "needs_review" }),
      q({ id: "e", origin: "generated", answer_verified: false }), // legacy record with no answer_status: no badge, and certainly no "not verified"
    ]);
    expect(box.textContent).not.toContain("not verified");
    const txt = (id: string) => box.querySelector(`article[data-id="${id}"] .badges`)!.textContent!;
    expect(txt("a")).toContain("Answer from source");
    expect(txt("b")).toContain("Answer checked");
    expect(txt("c")).toContain("Answer differs from check");
    expect(txt("d")).toContain("Check the answer");
    expect(txt("e")).not.toMatch(/Answer/);
    expect(ANSWER_TEXT.source_matched?.[0]).toBe("Answer from source");
  });
});

describe("status badges follow the derived processing status", () => {
  it("a missing image is never shown as Ready", () => {
    expect(statusOf(q({ processing_status: "waiting_for_image", validation_status: "valid" }))[0]).toBe("Waiting for image");
    expect(statusOf(q({ processing_status: "ready" }))).toEqual(["Ready", "ok"]);
    expect(statusOf(q({ validation_status: "needs_review" }))[0]).toBe("Needs review");   // older server without processing_status
    expect(statusOf(q({ processing_status: "invalid", validation_status: "invalid" }))[1]).toBe("bad");
  });
  it("shows the origin honestly and where else the question was found", async () => {
    const box = await render([q({ origin: "converted", also_found_in: [{ file_name: "b.pdf", page_number: 3, job_id: "j2" }] })]);
    expect(box.textContent).toContain("also found in b.pdf p.3");
  });
});

describe("processing summary for teachers", () => {
  const mcq = (over: Record<string, unknown> = {}) => ({ set_id: "set-1", status: "complete", counts: { total: 10, valid: 6, ready: 6, needs_review: 3, invalid: 1, requires_image: 2, failed: 0 }, ...over });
  it("shows found / ready / review / image / failed and ONE next action", () => {
    const s = summarizeJob(job({ result: { mcq: mcq() } }));
    expect(s.headline).toBe("10 questions found");
    expect(s.counts).toEqual({ found: 10, ready: 6, review: 3, image: 2, failed: 1 });
    expect(s.next).toEqual({ id: "review", label: "Review the questions" });
  });
  it("turns the provider's technical messages into plain sentences", () => {
    expect(noticeText({ code: "basic_reading_used" })!.text).toBe("Basic text recognition was used. Some questions may need review because advanced AI processing was unavailable.");
    expect(noticeText({ code: "options_detected_incorrectly", count: 3 })!.text).toContain("answer options were detected incorrectly");
    for (const raw of ["local rule-based provider", "understand_question", "$.options", "internal_error", "provider_"]) {
      const all = ["basic_reading_used", "fallback_used", "partial_processing", "options_detected_incorrectly", "questions_without_options_skipped", "answer_key_conflicts"].map((c) => noticeText({ code: c })!.text).join(" ");
      expect(all).not.toContain(raw);
    }
  });
  it("never calls a partly processed job a success and offers Continue", () => {
    const s = summarizeJob(job({ status: "failed", error: { code: "partial_processing", message: "Only part", retryable: true }, result: { mcq: mcq({ status: "partial", pending_pages: "4, 5", counts: { total: 3, valid: 0, ready: 0, needs_review: 3, invalid: 0, requires_image: 0 } }) } }));
    expect(s.state).toBe("partial");
    expect(s.headline).toContain("Partly done");
    expect(s.messages.map((m) => m.text).join(" ")).toContain("pages still waiting: 4, 5");
    expect(s.next.id).toBe("continue");
  });
  it("explains a failure kindly and keeps the exact cause for the technical box", () => {
    const j = job({ status: "failed", error: { code: "ai_provider_failed", message: "gemini ran out of output tokens", retryable: true, details: { provider_code: "provider_output_truncated" } } });
    const s = summarizeJob(j);
    expect(s.state).toBe("failed");
    expect(s.messages[0]!.text).toContain("ran out of room");
    expect(s.messages[0]!.text).not.toContain("provider_output_truncated");
    expect(technicalDetails(j).some(([k, v]) => k === "Error" && v.includes("ai_provider_failed: gemini ran out of output tokens"))).toBe(true);
  });
  it("technical details show provider, model, finish reason, status, tokens, fallback and timing; unavailable tokens are not zero", () => {
    const rows = technicalDetails(job({ result: { mcq: { providers_used: ["gemini"], api_calls: 2, usage: { available: true, input_tokens: 7000, output_tokens: 180 },
      ai: { provider: "gemini", model: "gemini-3.5-flash-lite", kind: "llm", elapsed_ms: 812.4, fallback_used: false, diagnostics: { finish_reason: "STOP", http_status: 200 } } } } }));
    const m = new Map(rows);
    expect(m.get("AI provider used")).toBe("gemini");
    expect(m.get("Model used")).toBe("gemini-3.5-flash-lite");
    expect(m.get("Finish reason")).toBe("STOP");
    expect(m.get("Request status (HTTP)")).toBe("200");
    expect(m.get("Tokens reported by the provider")).toBe("input 7000, output 180");
    expect(m.get("Processing time")).toContain("812");
    const none = new Map(technicalDetails(job({ result: { mcq: { usage: { available: false } } } })));
    expect(none.get("Tokens reported by the provider")).toContain("unavailable");
    const fb = new Map(technicalDetails(job({ result: { mcq: { providers_used: ["local"], ai: { kind: "local_heuristic", fallback_used: true, original_provider: "gemini", fallback_reason: { code: "provider_blocked_safety" } } } } })));
    expect(fb.get("Fallback")).toContain("gemini: provider_blocked_safety");
    expect(fb.get("Processing type")).toContain("Basic text recognition");
  });
});
