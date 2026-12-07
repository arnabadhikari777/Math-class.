import type { ApiClient } from "../api/client";
import { ApiError } from "../api/client";
import type { OptionKey, Question, QuestionPatch, QuestionSet } from "../api/types";
import { badge, clear, h } from "./dom";

export const KEYS: OptionKey[] = ["A", "B", "C", "D"];
export const IMAGE_REQUIRED = "Image Required";

export interface ReviewHooks {
  notify: (message: string, kind: "info" | "error") => void;
  /** Address of the Math Class Hybrid Question Bank for this set (optionally with questions pre-selected), or null if unknown. */
  bankUrl: (setId: string, select?: string[] | "all") => string | null;
  onChange?: () => void;
}

export const STATUS_TEXT: Record<string, [string, string]> = { valid: ["Ready", "ok"], needs_review: ["Needs review", "warn"], invalid: ["Has errors", "bad"] };

/** True while the question still waits for the teacher to upload an image (shown as "Image Required"). */
export const needsImage = (q: Question): boolean => q.requires_image && !q.teacher_image;

export function describeIssues(q: Question): string[] {
  return q.validation_issues.filter((i) => i.severity !== "info").map((i) => i.message);
}

export class Review {
  private set: QuestionSet | null = null;
  private items: Question[] = [];
  private selected = new Set<string>();
  private filter = "";
  private editing: string | null = null; // question id, "new", or null

  constructor(private readonly box: HTMLElement, private readonly client: ApiClient, private readonly hooks: ReviewHooks) {}

  async show(setId: string): Promise<void> {
    try {
      this.set = await this.client.getSet(setId);
      const r = await this.client.listQuestions({ set_id: setId, limit: 200 });
      this.items = r.questions;
      this.selected = new Set([...this.selected].filter((id) => this.items.some((q) => q.id === id)));
      this.editing = null;
      this.render();
    } catch (e) {
      this.hooks.notify(e instanceof ApiError ? e.message : "Could not load the questions.", "error");
    }
  }

  private async mutate(work: () => Promise<unknown>, done?: string): Promise<void> {
    try {
      await work();
      if (this.set) await this.show(this.set.id);
      if (done) this.hooks.notify(done, "info");
      this.hooks.onChange?.();
    } catch (e) {
      this.hooks.notify(e instanceof ApiError ? e.message : "Something went wrong.", "error");
    }
  }

  private visible(): Question[] {
    switch (this.filter) {
      case "valid": case "needs_review": case "invalid": return this.items.filter((q) => q.validation_status === this.filter);
      case "image": return this.items.filter(needsImage);
      case "saved": return this.items.filter((q) => q.saved);
      default: return this.items;
    }
  }

  render(): void {
    clear(this.box);
    const set = this.set;
    if (!set) { this.box.append(h("p", { class: "muted" }, "Choose a question set to review.")); return; }
    const c = set.counts;
    this.box.append(
      h("h2", { id: "t-review" }, set.name),
      h("p", { class: "muted" }, `${this.items.length} question(s) · ${c.valid} ready · ${c.needs_review} to review · ${c.invalid} with errors · ${c.requires_image} waiting for an image` + (set.status === "partial" ? " · only partly processed" : "")),
    );
    const filter = h("select", { id: "filter", "aria-label": "Show" },
      ...([["", "All questions"], ["needs_review", "Needs review"], ["invalid", "Has errors"], ["valid", "Ready"], ["image", `${IMAGE_REQUIRED} (missing)`], ["saved", "Saved for later"]] as [string, string][]).map(([v, t]) => h("option", { value: v }, t)));
    filter.value = this.filter;
    filter.addEventListener("change", () => { this.filter = filter.value; this.render(); });
    const bank = (sel?: string[] | "all"): string | null => this.hooks.bankUrl(set.id, sel);
    const useBtn = (label: string, sel: () => string[] | "all"): HTMLElement => h("button", { type: "button", class: "primary", onClick: () => {
      const s = sel();
      if (Array.isArray(s) && s.length === 0) { this.hooks.notify("Select at least one question first.", "error"); return; }
      const url = bank(s);
      if (!url) { this.hooks.notify("The link back to Math Class is missing. Open Hybrid Question Maker from Math Class again.", "error"); return; }
      window.location.assign(url);
    } }, label);
    const allBox = h("input", { type: "checkbox", id: "select-all", "aria-label": "Select all shown" });
    allBox.addEventListener("change", () => { for (const q of this.visible()) (allBox.checked ? this.selected.add(q.id) : this.selected.delete(q.id)); this.render(); });
    this.box.append(h("div", { class: "toolbar" },
      filter, h("label", { class: "inline" }, allBox, "Select all"), h("span", { class: "muted" }, `${this.selected.size} selected`),
      useBtn("Use selected in Math Class", () => [...this.selected]), useBtn("Use all in Math Class", () => "all"),
      h("button", { type: "button", onClick: () => this.approveSelected() }, "Approve selected"),
      h("button", { type: "button", onClick: () => { this.editing = "new"; this.render(); } }, "+ Add question"),
      h("button", { type: "button", class: "danger", onClick: () => this.deleteSelected() }, "Delete selected")));
    if (this.editing === "new") this.box.append(this.editor(null));
    const list = h("div", { class: "qlist" });
    const shown = this.visible();
    if (shown.length === 0) list.append(h("p", { class: "muted" }, "No questions to show here."));
    for (const q of shown) list.append(this.editing === q.id ? this.editor(q) : this.card(q, bank));
    this.box.append(list);
  }

  /** Approves the selected questions that wait for review. Errors and a missing answer are never waived by the server. */
  private approveSelected(): void {
    const todo = this.items.filter((q) => this.selected.has(q.id) && q.validation_status === "needs_review");
    if (!todo.length) { this.hooks.notify("Select questions that need review first.", "error"); return; }
    void this.mutate(async () => { for (const q of todo) await this.client.patchQuestion(q.id, { teacher_reviewed: true, version: q.version }); }, `Approved ${todo.length} question(s). Any that still lack an answer need your attention.`);
  }

  private deleteSelected(): void {
    const ids = [...this.selected];
    if (!ids.length) { this.hooks.notify("Select at least one question first.", "error"); return; }
    if (!window.confirm(`Delete ${ids.length} selected question(s)?`)) return;
    this.selected.clear();
    void this.mutate(() => this.client.deleteQuestions(ids), "Deleted.");
  }

  card(q: Question, bank: (sel?: string[] | "all") => string | null): HTMLElement {
    const [stText, stKind] = STATUS_TEXT[q.validation_status] ?? ["?", "muted"];
    const check = h("input", { type: "checkbox", "aria-label": "Select question" });
    check.checked = this.selected.has(q.id);
    check.addEventListener("change", () => { if (check.checked) this.selected.add(q.id); else this.selected.delete(q.id); this.render(); });
    const badges = h("div", { class: "badges" }, badge(stText, stKind));
    if (needsImage(q)) badges.append(h("span", { class: "badge badge-image", "data-testid": "image-required" }, IMAGE_REQUIRED));
    if (q.teacher_image) badges.append(badge("Image attached", "ok"));
    if (!q.correct_option) badges.append(badge("No answer chosen", "warn"));
    if (q.origin === "generated" && !q.answer_verified) badges.append(badge("Answer not verified", "warn"));
    if (q.saved) badges.append(badge("Saved for later", "info"));
    if (q.teacher_edited) badges.append(badge("Edited", "muted"));
    const opts = h("ul", { class: "opts" }, ...KEYS.map((k) => h("li", { class: q.correct_option === k ? "correct" : "" }, `${k}) ${q.options[k] || "—"}${q.correct_option === k ? "  ✓" : ""}`)));
    const issues = describeIssues(q);
    const src = q.source.file_name || q.source.page_number ? h("div", { class: "muted small" }, `Source: ${q.source.file_name ?? "file"}${q.source.page_number ? `, page ${q.source.page_number}` : ""}`) : null;
    const actions = h("div", { class: "row" },
      h("button", { type: "button", onClick: () => { this.editing = q.id; this.render(); } }, "Edit"),
      q.validation_status === "needs_review" ? h("button", { type: "button", onClick: () => void this.mutate(() => this.client.patchQuestion(q.id, { teacher_reviewed: true, version: q.version }), "Approved.") }, "Approve") : null,
      needsImage(q) ? h("button", { type: "button", onClick: () => { const u = bank([q.id]); if (u) window.location.assign(u); else this.hooks.notify("The link back to Math Class is missing.", "error"); } }, "Add image in Math Class") : null,
      h("button", { type: "button", onClick: () => void this.mutate(() => this.client.patchQuestion(q.id, { saved: !q.saved, version: q.version })) }, q.saved ? "Unsave" : "Save for later"),
      h("button", { type: "button", class: "danger", onClick: () => { if (window.confirm("Delete this question?")) void this.mutate(() => this.client.deleteQuestion(q.id), "Deleted."); } }, "Delete"));
    return h("article", { class: "qcard" + (this.selected.has(q.id) ? " selected" : ""), "data-id": q.id },
      h("div", { class: "qhead" }, check, h("div", { class: "qtext" }, q.question_text)), opts, badges,
      issues.length ? h("ul", { class: "issues" }, ...issues.map((m) => h("li", {}, m))) : null, src, actions);
  }

  editor(q: Question | null): HTMLElement {
    const text = h("textarea", { rows: 4, maxlength: 4000, "aria-label": "Question" }); text.value = q?.question_text ?? "";
    const optIn = KEYS.map((k) => { const i = h("input", { type: "text", maxlength: 1000, "aria-label": `Option ${k}` }); i.value = q?.options[k] ?? ""; return i; });
    const correct = h("select", { "aria-label": "Correct answer" }, h("option", { value: "" }, "— choose the correct answer —"), ...KEYS.map((k) => h("option", { value: k }, k)));
    correct.value = q?.correct_option ?? "";
    const expl = h("textarea", { rows: 3, maxlength: 4000, "aria-label": "Explanation" }); expl.value = q?.explanation ?? "";
    const topic = h("input", { type: "text", maxlength: 120, "aria-label": "Topic" }); topic.value = q?.topic ?? "";
    const needsImg = h("input", { type: "checkbox" }); needsImg.checked = q?.requires_image ?? false;
    const err = h("div", { class: "error-text", role: "alert" });
    const collect = (): QuestionPatch => ({ question_text: text.value, options: { A: optIn[0]?.value ?? "", B: optIn[1]?.value ?? "", C: optIn[2]?.value ?? "", D: optIn[3]?.value ?? "" }, correct_option: correct.value as OptionKey | "", explanation: expl.value, topic: topic.value, requires_image: needsImg.checked });
    const save = async (approve: boolean): Promise<void> => {
      try {
        if (q) await this.client.patchQuestion(q.id, { ...collect(), version: q.version, ...(approve ? { teacher_reviewed: true } : {}) });
        else await this.client.createQuestion({ ...collect(), set_id: this.set?.id });
        this.editing = null;
        if (this.set) await this.show(this.set.id);
        this.hooks.onChange?.();
      } catch (e) { err.textContent = e instanceof ApiError ? e.message : "Could not save."; }
    };
    return h("article", { class: "qcard editing" },
      h("h3", {}, q ? "Edit question" : "Add a question"), h("label", {}, "Question", text),
      h("div", { class: "grid" }, ...KEYS.map((k, i) => h("label", {}, `Option ${k}`, optIn[i]))),
      h("label", {}, "Correct answer", correct), h("label", {}, "Explanation / solution", expl), h("label", {}, "Topic", topic),
      h("label", { class: "inline" }, needsImg, `This question needs an image (${IMAGE_REQUIRED})`), err,
      h("div", { class: "row" }, h("button", { type: "button", onClick: () => { this.editing = null; this.render(); } }, "Cancel"),
        h("button", { type: "button", onClick: () => void save(false) }, "Save"),
        q ? h("button", { type: "button", class: "primary", onClick: () => void save(true) }, "Save & approve") : null));
  }
}
