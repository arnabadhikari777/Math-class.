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
  it("selects questions and hands them to Math Class with ONE primary button", async () => {
    const { box, review, hooks } = setup([q({ id: "a" }), q({ id: "b", question_text: "Second" })]);
    const assign = vi.fn();
    Object.defineProperty(window, "location", { value: { assign }, configurable: true });
    await review.show("set-1");
    expect(box.querySelectorAll("button.primary")).toHaveLength(1);                 // one primary action on the screen
    (box.querySelector("#select-all") as HTMLInputElement).click();
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Use 2 selected in Math Class")!.click();
    expect(hooks.bankUrl).toHaveBeenCalledWith("set-1", ["a", "b"]);
    expect(assign).toHaveBeenCalledWith("https://math.test/teacher/hybrid/bank?set=set-1&select=a,b");
    (box.querySelector("#select-all") as HTMLInputElement).click();                  // deselect everything
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Use all in Math Class")!.click();
    expect(assign).toHaveBeenLastCalledWith("https://math.test/teacher/hybrid/bank?set=set-1&select=all");
  });
  it("shows bulk actions only after something is selected", async () => {
    const { client, box, review } = setup([q({ id: "a", version: 2 }), q({ id: "b", version: 4 }), q({ id: "c", validation_status: "valid" })]);
    await review.show("set-1");
    const labels = () => [...box.querySelectorAll("button")].map((b) => b.textContent);
    expect(box.querySelector('[data-testid="bulk-bar"]')).toBeNull();
    expect(labels()).not.toContain("Approve selected");
    expect(labels()).not.toContain("Delete selected");
    (box.querySelector("#select-all") as HTMLInputElement).click();
    expect(box.querySelector('[data-testid="bulk-bar"]')).not.toBeNull();
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Approve selected")!.click();
    await new Promise((r) => setTimeout(r, 0));
    const calls = (client.patchQuestion as unknown as ReturnType<typeof vi.fn>).mock.calls;
    expect(calls).toEqual([["a", { teacher_reviewed: true, version: 2 }], ["b", { teacher_reviewed: true, version: 4 }]]);   // only the ones that wait for review
  });
  it("keeps Edit visible and moves the other actions into one menu", async () => {
    const { box, review } = setup([q()]);
    await review.show("set-1");
    const card = box.querySelector("article.qcard") as HTMLElement;
    const visible = [...card.querySelectorAll(":scope > .row > button")].map((b) => b.textContent);
    expect(visible).toEqual(["Edit"]);
    const menu = [...card.querySelectorAll("details.menu .menu-item")].map((b) => b.textContent);
    expect(menu).toEqual(["Approve", "Attach image in Math Class", "Save for later", "Delete"]);
  });
  it("searches question text and options", async () => {
    const { box, review } = setup([q({ id: "a", question_text: "Capital of France?" }), q({ id: "b", question_text: "2 + 2?", options: { A: "3", B: "4", C: "5", D: "six" } })]);
    await review.show("set-1");
    const input = box.querySelector("#search") as HTMLInputElement;
    input.value = "france"; input.dispatchEvent(new Event("input"));
    expect([...box.querySelectorAll("article")].map((a) => a.getAttribute("data-id"))).toEqual(["a"]);
    input.value = "six"; input.dispatchEvent(new Event("input"));
    expect([...box.querySelectorAll("article")].map((a) => a.getAttribute("data-id"))).toEqual(["b"]);
  });
  it("edits all fields and sends them with the version for the optimistic lock (metadata untouched = not sent)", async () => {
    const { client, box, review } = setup([q({ version: 2, subject: "Mathematics", topic: "Arithmetic", difficulty: "easy" })]);
    await review.show("set-1");
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Edit")!.click();
    (box.querySelector('textarea[aria-label="Question"]') as HTMLTextAreaElement).value = "Changed?";
    (box.querySelector('input[aria-label="Option D"]') as HTMLInputElement).value = "9";
    (box.querySelector('select[aria-label="Correct answer"]') as HTMLSelectElement).value = "D";
    (box.querySelector("#also-approve") as HTMLInputElement).checked = true;
    expect(box.querySelectorAll("article.editing button.primary")).toHaveLength(1);   // one primary action in the form
    (box.querySelector("#save") as HTMLButtonElement).click();
    await Promise.resolve();
    const body = (client.patchQuestion as unknown as ReturnType<typeof vi.fn>).mock.calls[0]![1];
    expect(body).toMatchObject({ question_text: "Changed?", correct_option: "D", version: 2, teacher_reviewed: true });
    expect(body.options).toEqual({ A: "3", B: "4", C: "5", D: "9" });
    expect(body).not.toHaveProperty("subject");                                       // the AI-detected values are never turned into a manual override by saving
    expect(body).not.toHaveProperty("topic");
    expect(body).not.toHaveProperty("difficulty");
  });
  it("shows the detected subject, topic and difficulty automatically and sends them only when changed", async () => {
    const { client, box, review } = setup([q({ version: 1, subject: "Mathematics", topic: "Linear equations", difficulty: "easy" }), q({ id: "u", subject: null, topic: null, difficulty: "unknown" })]);
    await review.show("set-1");
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Edit")!.click();
    expect(box.querySelector('[data-testid="detected"]')?.textContent).toBe("Detected: Mathematics · Linear equations · easy");
    const topic = box.querySelector('input[aria-label="Topic"]') as HTMLInputElement;
    expect(topic.value).toBe("Linear equations");                                      // pre-filled: the teacher types nothing
    topic.value = "Algebra";
    (box.querySelector("#save") as HTMLButtonElement).click();
    await Promise.resolve();
    const body = (client.patchQuestion as unknown as ReturnType<typeof vi.fn>).mock.calls[0]![1];
    expect(body.topic).toBe("Algebra");
    expect(body).not.toHaveProperty("subject");
  });
  it("shows Unknown when the AI could not decide", async () => {
    const { box, review } = setup([q({ subject: null, topic: null, difficulty: "unknown" })]);
    await review.show("set-1");
    [...box.querySelectorAll("button")].find((b) => b.textContent === "Edit")!.click();
    expect(box.querySelector('[data-testid="detected"]')?.textContent).toBe("Detected: Unknown · Unknown · Unknown");
  });
  it("adds a new question to the open set", async () => {
    const { client, box, review } = setup([q()]);
    await review.show("set-1");
    [...box.querySelectorAll("button")].find((b) => b.textContent === "+ Add question")!.click();
    (box.querySelector('textarea[aria-label="Question"]') as HTMLTextAreaElement).value = "New one?";
    (box.querySelector("#save") as HTMLButtonElement).click();
    await Promise.resolve();
    expect(client.createQuestion).toHaveBeenCalledWith(expect.objectContaining({ question_text: "New one?", set_id: "set-1" }));
  });
});
