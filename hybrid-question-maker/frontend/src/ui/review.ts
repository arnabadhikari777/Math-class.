import type { ApiClient } from "../api/client";
import { ApiError } from "../api/client";
import type { AnswerStatus, OptionKey, Origin, Question, QuestionPatch, QuestionSet } from "../api/types";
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
/** One status per question, taken from the server's derived processing_status (older servers: from validation_status). */
export const PROCESSING_TEXT: Record<string, [string, string]> = { ready: ["Ready", "ok"], needs_review: ["Needs review", "warn"], invalid: ["Has errors", "bad"], waiting_for_image: ["Waiting for image", "warn"] };
export const statusOf = (q: Question): [string, string] => PROCESSING_TEXT[q.processing_status ?? ""] ?? STATUS_TEXT[q.validation_status] ?? ["?", "muted"];

/** The answer badge: says WHERE the answer comes from and whether anything independent agrees. Nothing is "unverified" by default. */
export const ANSWER_TEXT: Partial<Record<AnswerStatus, [string, string]>> = {
  independently_verified: ["Answer checked", "ok"], source_matched: ["Answer from source", "info"], answer_mismatch: ["Answer differs from check", "bad"],
  verification_uncertain: ["Check the answer", "warn"], source_not_matched: ["Answer not matched", "warn"], teacher_confirmed: ["Answer confirmed by you", "ok"],
};
export const ORIGIN_TEXT: Record<Origin, string> = { extracted: "Taken from the document", converted: "Converted to multiple choice by AI", generated: "Written by AI", manual: "Added by you" };

export const unknownIfEmpty = (v: string | null | undefined): string => (v && v.trim() && v.trim().toLowerCase() !== "unknown" ? v.trim() : "Unknown");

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
  private search = "";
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
    let list: Question[];
    switch (this.filter) {
      case "valid": case "needs_review": case "invalid": list = this.items.filter((q) => q.validation_status === this.filter); break;
      case "image": list = this.items.filter(needsImage); break;
      case "saved": list = this.items.filter((q) => q.saved); break;
      default: list = this.items;
    }
    const needle = this.search.trim().toLowerCase();
    return needle ? list.filter((q) => [q.question_text, ...KEYS.map((k) => q.options[k] ?? ""), q.topic ?? "", q.subject ?? ""].join(" ").toLowerCase().includes(needle)) : list;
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
      ...([["", "All questions"], ["needs_review", "Needs review"], ["image", "Waiting for image"], ["valid", "Ready"], ["invalid", "Has errors"], ["saved", "Saved for later"]] as [string, string][]).map(([v, t]) => h("option", { value: v }, t)));
    filter.value = this.filter;
    filter.addEventListener("change", () => { this.filter = filter.value; this.render(); });
    const find = h("input", { type: "search", id: "search", placeholder: "Search questions", "aria-label": "Search questions", value: this.search });
    find.addEventListener("input", () => { this.search = find.value; this.renderList(); });
    const bank = (sel?: string[] | "all"): string | null => this.hooks.bankUrl(set.id, sel);
    const n = this.selected.size;
    // ONE primary action: use what is selected, or everything when nothing is selected
    const use = h("button", { type: "button", class: "primary", id: "use", onClick: () => {
      const url = bank(n > 0 ? [...this.selected] : "all");
      if (!url) { this.hooks.notify("The link back to Math Class is missing. Open Hybrid Question Maker from Math Class again.", "error"); return; }
      window.location.assign(url);
    } }, n > 0 ? `Use ${n} selected in Math Class` : "Use all in Math Class");
    const allBox = h("input", { type: "checkbox", id: "select-all", "aria-label": "Select all shown" });
    const shownNow = this.visible();
    allBox.checked = shownNow.length > 0 && shownNow.every((x) => this.selected.has(x.id));   // reflects the real selection after every redraw
    allBox.addEventListener("change", () => { for (const q of this.visible()) (allBox.checked ? this.selected.add(q.id) : this.selected.delete(q.id)); this.render(); });
    this.box.append(h("div", { class: "toolbar" }, find, filter, h("label", { class: "inline" }, allBox, "Select all"), use,
      h("button", { type: "button", onClick: () => { this.editing = "new"; this.render(); } }, "+ Add question")));
    // bulk actions exist only while something is selected
    if (n > 0) {
      this.box.append(h("div", { class: "toolbar bulk", "data-testid": "bulk-bar" }, h("span", { class: "muted" }, `${n} selected`),
        h("button", { type: "button", onClick: () => this.approveSelected() }, "Approve selected"),
        h("button", { type: "button", class: "danger", onClick: () => this.deleteSelected() }, "Delete selected"),
        h("button", { type: "button", onClick: () => { this.selected.clear(); this.render(); } }, "Clear selection")));
    }
    if (this.editing === "new") this.box.append(this.editor(null));
    this.list = h("div", { class: "qlist" });
    this.box.append(this.list);
    this.renderList();
  }

  private list: HTMLElement | null = null;
  private renderList(): void {
    const set = this.set;
    if (!this.list || !set) return;
    clear(this.list);
    const bank = (sel?: string[] | "all"): string | null => this.hooks.bankUrl(set.id, sel);
    const shown = this.visible();
    if (shown.length === 0) this.list.append(h("p", { class: "muted" }, "No questions to show here."));
    for (const q of shown) this.list.append(this.editing === q.id ? this.editor(q) : this.card(q, bank));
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
    const [stText, stKind] = statusOf(q);
    const check = h("input", { type: "checkbox", "aria-label": "Select question" });
    check.checked = this.selected.has(q.id);
    check.addEventListener("change", () => { if (check.checked) this.selected.add(q.id); else this.selected.delete(q.id); this.render(); });
    const badges = h("div", { class: "badges" }, badge(stText, stKind));
    if (needsImage(q)) badges.append(h("span", { class: "badge badge-image", "data-testid": "image-required" }, IMAGE_REQUIRED));
    if (q.teacher_image) badges.append(badge("Image attached", "ok"));
    const ans = q.answer_status ? ANSWER_TEXT[q.answer_status as AnswerStatus] : undefined;
    if (!q.correct_option) badges.append(badge("No answer chosen", "warn"));
    else if (ans) badges.append(badge(ans[0], ans[1]));
    if (q.ai_level === "basic") badges.append(badge("Basic reading", "muted"));
    if (q.saved) badges.append(badge("Saved for later", "info"));
    const opts = h("ul", { class: "opts" }, ...KEYS.map((k) => h("li", { class: q.correct_option === k ? "correct" : "" }, `${k}) ${q.options[k] || "—"}${q.correct_option === k ? "  ✓" : ""}`)));
    const issues = describeIssues(q);
    const where = q.source.file_name || q.source.page_number ? `Source: ${q.source.file_name ?? "file"}${q.source.page_number ? `, page ${q.source.page_number}` : ""}` : "";
    const more = (q.also_found_in?.length ?? 0) > 0 ? ` · also found in ${q.also_found_in?.map((s) => `${s.file_name ?? "file"}${s.page_number ? ` p.${s.page_number}` : ""}`).join(", ")}` : "";
    const src = where || more ? h("div", { class: "muted small" }, `${where}${more}`) : null;
    const item = (label: string, fn: () => void, cls = ""): HTMLElement => h("button", { type: "button", class: `menu-item ${cls}`.trim(), role: "menuitem", onClick: fn }, label);
    const imageUrl = (): void => { const u = bank([q.id]); if (u) window.location.assign(u); else this.hooks.notify("The link back to Math Class is missing.", "error"); };
    // secondary actions share ONE menu; Edit stays visible because it is the action used most
    const menu = h("details", { class: "menu" }, h("summary", { "aria-label": "More actions" }, "More"),
      h("div", { class: "menu-list", role: "menu" },
        q.validation_status === "needs_review" ? item("Approve", () => void this.mutate(() => this.client.patchQuestion(q.id, { teacher_reviewed: true, version: q.version }), "Approved.")) : null,
        item(needsImage(q) ? "Add image in Math Class" : q.teacher_image ? "Change image in Math Class" : "Attach image in Math Class", imageUrl),
        item(q.saved ? "Unsave" : "Save for later", () => void this.mutate(() => this.client.patchQuestion(q.id, { saved: !q.saved, version: q.version }))),
        item("Delete", () => { if (window.confirm("Delete this question?")) void this.mutate(() => this.client.deleteQuestion(q.id), "Deleted."); }, "danger")));
    const actions = h("div", { class: "row" }, h("button", { type: "button", onClick: () => { this.editing = q.id; this.render(); } }, "Edit"), menu);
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
    const needsImg = h("input", { type: "checkbox" }); needsImg.checked = q?.requires_image ?? false;
    // Subject / topic / difficulty are detected by the AI: shown compactly, editable only on request, and sent ONLY when the teacher changed them
    const subject = h("input", { type: "text", maxlength: 120, "aria-label": "Subject" }); subject.value = q?.subject ?? "";
    const topic = h("input", { type: "text", maxlength: 120, "aria-label": "Topic" }); topic.value = q?.topic ?? "";
    const difficulty = h("select", { "aria-label": "Difficulty" }, ...(["unknown", "easy", "medium", "hard"] as const).map((d) => h("option", { value: d }, d === "unknown" ? "Unknown" : d[0]!.toUpperCase() + d.slice(1))));
    difficulty.value = (q?.difficulty ?? "unknown") || "unknown";
    const detected = `${unknownIfEmpty(q?.subject)} · ${unknownIfEmpty(q?.topic)} · ${unknownIfEmpty(q?.difficulty === "unknown" ? null : q?.difficulty)}`;
    const meta = h("details", { class: "meta" }, h("summary", { "data-testid": "detected" }, q ? `Detected: ${detected}` : "Subject, topic, difficulty (optional)"),
      h("div", { class: "grid" }, h("label", {}, "Subject", subject), h("label", {}, "Topic", topic), h("label", {}, "Difficulty", difficulty)),
      h("p", { class: "muted small" }, q ? "These were worked out automatically. Change them only if they are wrong." : "Leave empty to keep them as Unknown."));
    const approve = h("input", { type: "checkbox", id: "also-approve" });
    const err = h("div", { class: "error-text", role: "alert" });
    const collect = (): QuestionPatch => {
      const p: QuestionPatch = { question_text: text.value, options: { A: optIn[0]?.value ?? "", B: optIn[1]?.value ?? "", C: optIn[2]?.value ?? "", D: optIn[3]?.value ?? "" }, correct_option: correct.value as OptionKey | "", explanation: expl.value, requires_image: needsImg.checked };
      // an untouched field is NOT sent, so a value the AI detected is never turned into a "manual override" by merely saving
      if (!q || subject.value !== (q.subject ?? "")) p.subject = subject.value;
      if (!q || topic.value !== (q.topic ?? "")) p.topic = topic.value;
      if (!q || difficulty.value !== ((q.difficulty ?? "unknown") || "unknown")) p.difficulty = difficulty.value;
      return p;
    };
    const save = async (): Promise<void> => {
      try {
        const markChecked = approve.checked && q?.validation_status === "needs_review";
        if (q) await this.client.patchQuestion(q.id, { ...collect(), version: q.version, ...(markChecked ? { teacher_reviewed: true } : {}) });
        else await this.client.createQuestion({ ...collect(), set_id: this.set?.id });
        this.editing = null;
        if (this.set) await this.show(this.set.id);
        this.hooks.onChange?.();
      } catch (e) { err.textContent = e instanceof ApiError ? e.message : "Could not save."; }
    };
    return h("article", { class: "qcard editing" },
      h("h3", {}, q ? "Edit question" : "Add a question"), h("label", {}, "Question", text),
      h("div", { class: "grid" }, ...KEYS.map((k, i) => h("label", {}, `Option ${k}`, optIn[i]))),
      h("label", {}, "Correct answer", correct), h("label", {}, "Explanation / solution", expl),
      h("label", { class: "inline" }, needsImg, `This question needs an image (${IMAGE_REQUIRED})`), meta,
      q?.validation_status === "needs_review" ? h("label", { class: "inline" }, approve, "Also mark as checked") : null, err,
      h("div", { class: "row" }, h("button", { type: "button", class: "primary", id: "save", onClick: () => void save() }, "Save"),
        h("button", { type: "button", onClick: () => { this.editing = null; this.render(); } }, "Cancel")));
  }
}
