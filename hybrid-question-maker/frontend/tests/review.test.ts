// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import type { ApiClient } from "../src/api/client";
import type { Question, QuestionSet } from "../src/api/types";
import { IMAGE_REQUIRED, Review, needsImage } from "../src/ui/review";

function q(over: Partial<Question> = {}): Question {
  return {
    id: "q-1", set_id: "set-1", job_id: "job-1", question_text: "What is 2 + 2?", options: { A: "3", B: "4", C: "5", D: "6" }, correct_option: "B", explanation: "",
    subject: null, topic: null, difficulty: "unknown", language: "en", requires_image: false, image_requirement_note: null, teacher_image: null, source_figure_refs: [],
    source: { file_name: "paper.pdf", page_number: 2 }, confidence: 0.5, flags: [], answer_verified: false, validation_status: "needs_review",
    validation_issues: [{ severity: "warning", code: "low_confidence", message: "Confidence is low" }, { severity: "info", code: "answer_not_verified", message: "not verified" }],
    origin: "generated", teacher_reviewed: false, saved: false, teacher_edited: false, version: 1, created_at: "", updated_at: "", ...over,
  };
}
const SET: QuestionSet = { id: "set-1", job_id: "job-1", name: "Paper", source_files: ["paper.pdf"], counts: { total: 2, valid: 0, needs_review: 2, invalid: 0, requires_image: 1, duplicates_skipped: 0 }, status: "complete", history: [], created_at: "", updated_at: "" };

function setup(items: Question[]) {
  const client = {
    getSet: vi.fn().mockResolvedValue(SET), listQuestions: vi.fn().mockResolvedValue({ questions: items, total: items.length }),
    patchQuestion: vi.fn().mockResolvedValue(items[0]), deleteQuestion: vi.fn().mockResolvedValue({ deleted: 1 }), deleteQuestions: vi.fn().mockResolvedValue({ deleted: 1 }), createQuestion: vi.fn().mockResolvedValue(items[0]),
  } as unknown as ApiClient & Record<string, ReturnType<typeof vi.fn>>;
  const box = document.createElement("div");
  document.body.append(box); // change events only fire on elements that are in the document
  const hooks = { notify: vi.fn(), bankUrl: vi.fn((id: string, sel?: string[] | "all") => `https://math.test/teacher/hybrid/bank?set=${id}${sel ? `&select=${sel === "all" ? "all" : sel.join(",")}` : ""}`) };
  const review = new Review(box, client, hooks);
  return { client, box, hooks, review };
}

describe("question review", () => {
  it("shows the English text 'Image Required' next to a question that still needs its image", async () => {
    const { box, review } = setup([q({ id: "a", requires_image: true, image_requirement_note: IMAGE_REQUIRED }), q({ id: "b", question_text: "No figure", requires_image: false })]);
    await review.show("set-1");
    const tags = box.querySelectorAll('[data-testid="image-required"]');
    expect(tags).toHaveLength(1);
    expect(tags[0]?.textContent).toBe("Image Required");
    expect(tags[0]?.closest("article")?.getAttribute("data-id")).toBe("a");
    expect(box.textContent).toContain("Add image in Math Class");
  });
  it("stops asking once the image is attached", async () => {
    const attached = q({ requires_image: true, teacher_image: { id: 5, url: "https://x/y.png", attached_at: "" } });
    expect(needsImage(attached)).toBe(false);
    const { box, review } = setup([attached]);
    await review.show("set-1");
    expect(box.querySelector('[data-testid="image-required"]')).toBeNull();
    expect(box.textContent).toContain("Image attached");
  });
  it("shows warnings, the correct answer and the source, never raw HTML", async () => {
    const evil = q({ question_text: "<img src=x onerror=alert(1)> 2+2", options: { A: "<b>3</b>", B: "4", C: "5", D: "6" } });
    const { box, review } = setup([evil]);
    await review.show("set-1");
    expect(box.querySelector("img")).toBeNull();
    expect(box.querySelector("b")).toBeNull();
    expect(box.textContent).toContain("<img src=x onerror=alert(1)>");
    expect(box.querySelector(".opts .correct")?.textContent).toContain("B) 4");
    expect(box.textContent).toContain("Confidence is low");
    expect(box.textContent).not.toContain("not verified\n");   // info-level notes are not shown as warnings
    expect(box.textContent).toContain("Source: paper.pdf, page 2");
  });
  it("approves, saves for later and deletes through the API with the version the teacher saw", async () => {
    const { client, box, review } = setup([q({ version: 3 })]);
    vi.spyOn(window, "confirm").mockReturnValue(true);
    await review.show("set-1");
    const click = (label: string) => [...box.querySelectorAll("button")].find((b) => b.textContent === label)!.click();
    click("Approve");
    expect(client.patchQuestion).toHaveBeenCalledWith("q-1", { teacher_reviewed: true, version: 3 });
    click("Save for later");
    expect(client.patchQuestion).toHaveBeenCalledWith("q-1", { saved: true, version: 3 });
    click("Delete");
    expect(client.deleteQuestion).toHaveBeenCalledWith("q-1");
  });
  it("selects questions and hands them to Math Class", async () => {
    const { box, review, hooks } = setup([q({ id: "a" }), q({ id: "b", question_text: "Second" })]);
    const assign = vi.fn();
    Object.defineProperty(window, "location", { value: { assign }, configurable: true });
    await review.show("set-1");
    (box.querySelector("#select-all") as HTMLInputElement).click();
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Use selected in Math Class")!.click();
    expect(hooks.bankUrl).toHaveBeenCalledWith("set-1", ["a", "b"]);
    expect(assign).toHaveBeenCalledWith("https://math.test/teacher/hybrid/bank?set=set-1&select=a,b");
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Use all in Math Class")!.click();
    expect(assign).toHaveBeenLastCalledWith("https://math.test/teacher/hybrid/bank?set=set-1&select=all");
  });
  it("approves all selected questions that wait for review, with their versions", async () => {
    const { client, box, review, hooks } = setup([q({ id: "a", version: 2 }), q({ id: "b", version: 4 }), q({ id: "c", validation_status: "valid" })]);
    await review.show("set-1");
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Approve selected")!.click();
    expect(hooks.notify).toHaveBeenCalledWith("Select questions that need review first.", "error");
    (box.querySelector("#select-all") as HTMLInputElement).click();
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Approve selected")!.click();
    await new Promise((r) => setTimeout(r, 0));
    const calls = (client.patchQuestion as unknown as ReturnType<typeof vi.fn>).mock.calls;
    expect(calls).toEqual([["a", { teacher_reviewed: true, version: 2 }], ["b", { teacher_reviewed: true, version: 4 }]]);
  });
  it("refuses 'use selected' with nothing selected", async () => {
    const { box, review, hooks } = setup([q()]);
    await review.show("set-1");
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Use selected in Math Class")!.click();
    expect(hooks.notify).toHaveBeenCalledWith("Select at least one question first.", "error");
  });
  it("edits all fields and sends them with the version for the optimistic lock", async () => {
    const { client, box, review } = setup([q({ version: 2 })]);
    await review.show("set-1");
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Edit")!.click();
    (box.querySelector('textarea[aria-label="Question"]') as HTMLTextAreaElement).value = "Changed?";
    (box.querySelector('input[aria-label="Option D"]') as HTMLInputElement).value = "9";
    (box.querySelector('select[aria-label="Correct answer"]') as HTMLSelectElement).value = "D";
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Save & approve")!.click();
    await Promise.resolve();
    const body = (client.patchQuestion as unknown as ReturnType<typeof vi.fn>).mock.calls[0]![1];
    expect(body).toMatchObject({ question_text: "Changed?", correct_option: "D", version: 2, teacher_reviewed: true });
    expect(body.options).toEqual({ A: "3", B: "4", C: "5", D: "9" });
  });
  it("adds a new question to the open set", async () => {
    const { client, box, review } = setup([q()]);
    await review.show("set-1");
    [...box.querySelectorAll("button")].find((b) => b.textContent === "+ Add question")!.click();
    (box.querySelector('textarea[aria-label="Question"]') as HTMLTextAreaElement).value = "New one?";
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Save")!.click();
    await Promise.resolve();
    expect(client.createQuestion).toHaveBeenCalledWith(expect.objectContaining({ question_text: "New one?", set_id: "set-1" }));
  });
});
