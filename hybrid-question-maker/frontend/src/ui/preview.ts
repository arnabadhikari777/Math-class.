import type { ApiClient } from "../api/client";
import type { ContentPage, Job, OcrLine, StructuredContent } from "../api/types";
import { badge, clear, h } from "./dom";

export interface PreviewHooks {
  /** run an AI operation on the selected pages of this job's content */
  runAi: (jobId: string, pages: number[], operation: string, params: Record<string, unknown>) => void;
  notify: (message: string, kind: "info" | "error") => void;
}

const REASONS: Record<string, string> = {
  low_ocr_confidence: "OCR confidence is low",
  many_uncertain_words: "many words are uncertain",
  no_text_recognised: "no text was recognised",
  math_unverified: "contains maths that is not verified",
  garbled_text_layer: "the PDF text layer is garbled",
  needs_ocr_not_run: "OCR was not run for this scanned page",
  preprocessing_failed: "image clean-up failed; OCR used the original image",
};
export const reasonText = (r: string): string => REASONS[r] ?? r;

/** Text of an OCR page with uncertain words highlighted (confidence shown on hover). */
export function renderOcrText(lines: OcrLine[] | undefined, fallback: string): HTMLElement {
  const box = h("div", { class: "ocr-text", lang: "bn" });
  if (!lines || lines.length === 0) {
    box.append(h("pre", {}, fallback));
    return box;
  }
  for (const line of lines) {
    const row = h("div", { class: "ocr-line" + (line.uncertain ? " uncertain-line" : ""), title: `line confidence ${line.confidence}%` });
    if (line.words && line.words.length) {
      line.words.forEach((w, i) => {
        if (i) row.append(" ");
        row.append(w.uncertain ? h("mark", { title: `confidence ${w.confidence}%` }, w.text) : document.createTextNode(w.text));
      });
    } else row.append(line.text);
    box.append(row);
  }
  return box;
}

export class Preview {
  private selected = new Set<number>();
  private current = 0;
  private urls: string[] = [];
  private job: Job | null = null;
  private content: StructuredContent | null = null;

  constructor(private readonly root: HTMLElement, private readonly api: ApiClient, private readonly hooks: PreviewHooks) {}

  private revoke(): void {
    this.urls.forEach((u) => URL.revokeObjectURL(u));
    this.urls = [];
  }

  async show(job: Job): Promise<void> {
    if (this.job?.job_id === job.job_id && this.content && this.job.status === job.status) return;
    this.job = job;
    this.content = null;
    this.selected.clear();
    this.current = 0;
    clear(this.root);
    this.revoke();
    if (!job.result_available || !["succeeded", "failed"].includes(job.status)) {
      this.root.append(h("p", { class: "muted" }, job.status === "succeeded" || job.status === "failed" ? "This job has no extracted content." : "The preview appears when the job finishes."));
      return;
    }
    try {
      this.content = await this.api.getResult(job.job_id);
    } catch (e) {
      this.root.append(h("p", { class: "error-text" }, `Could not load the result: ${(e as Error).message}`));
      return;
    }
    this.render();
  }

  private render(): void {
    const c = this.content;
    if (!c || !this.job) return;
    clear(this.root);
    const pages = c.pages;
    const stats = c.stats;
    this.root.append(h("div", { class: "stats" },
      badge(`${stats.pages ?? pages.length} page(s)`, "info"), badge(`${stats.pdf_text_pages ?? 0} PDF text`, "ok"), badge(`${stats.ocr_pages ?? 0} OCR`, "ok"),
      badge(`${stats.needs_review_pages ?? 0} need review`, (stats.needs_review_pages ?? 0) > 0 ? "warn" : "ok"),
      badge(`${stats.failed_pages ?? 0} failed`, (stats.failed_pages ?? 0) > 0 ? "bad" : "ok")));
    for (const w of c.warnings.slice(0, 10)) this.root.append(h("p", { class: "warning-text" }, w));
    if (pages.length === 0) {
      this.root.append(h("p", { class: "muted" }, "No pages were extracted."));
    } else {
      const nav = h("div", { class: "page-nav", role: "listbox", "aria-label": "Pages" });
      pages.forEach((p, i) => {
        const cb = h("input", { type: "checkbox", "aria-label": `Select page ${p.page_number} of ${p.file_name}`, onChange: (e: Event) => {
          const on = (e.target as HTMLInputElement).checked;
          if (on) this.selected.add(i); else this.selected.delete(i);
          this.renderActions();
        } });
        cb.checked = this.selected.has(i);
        const btn = h("button", { type: "button", class: "page-btn" + (i === this.current ? " active" : ""), role: "option", "aria-selected": i === this.current, onClick: () => { this.current = i; this.render(); } },
          `${pages.length > 1 && c.files.length > 1 ? p.file_name + " " : ""}p${p.page_number}`, p.error ? " ⚠" : p.needs_review ? " •" : "");
        nav.append(h("label", { class: "page-item" }, cb, btn));
      });
      this.root.append(nav, h("div", { class: "actions", id: "preview-actions" }));
      this.renderActions();
      const page = pages[this.current];
      if (page) this.root.append(this.renderPage(page));
    }
    if (c.ai) this.root.append(this.renderAi(c.ai));
  }

  private renderActions(): void {
    const box = this.root.querySelector("#preview-actions");
    if (!box || !this.content) return;
    clear(box);
    const n = this.selected.size;
    const pagesNums = [...this.selected].sort((a, b) => a - b).map((i) => this.content!.pages[i]?.page_number).filter((x): x is number => x !== undefined);
    box.append(
      h("span", { class: "muted" }, n ? `${n} page(s) selected` : "Tick pages to work with them"),
      h("button", { type: "button", disabled: n === 0, onClick: () => {
        const text = [...this.selected].sort((a, b) => a - b).map((i) => this.content!.pages[i]?.text ?? "").join("\n\n");
        void navigator.clipboard?.writeText(text).then(() => this.hooks.notify("Copied the selected text", "info"), () => this.hooks.notify("Copy was blocked by the browser", "error"));
      } }, "Copy text"),
      h("button", { type: "button", disabled: n === 0, onClick: () => this.hooks.runAi(this.job!.job_id, pagesNums, "understand_question", {}) }, "Understand with AI"),
      h("button", { type: "button", disabled: n === 0, onClick: () => this.hooks.runAi(this.job!.job_id, pagesNums, "reason_math", {}) }, "Solve with AI"),
    );
  }

  private renderPage(p: ContentPage): HTMLElement {
    const box = h("section", { class: "page-view", "aria-label": `Page ${p.page_number}` });
    const head = h("div", { class: "page-head" }, h("strong", {}, `${p.file_name} — page ${p.page_number}`), badge(p.text_source === "ocr" ? "OCR" : p.text_source === "pdf_text" ? "PDF text" : p.text_source, "info"));
    if (p.confidence !== undefined) head.append(badge(`confidence ${p.confidence.toFixed(0)}%`, p.confidence >= 80 ? "ok" : p.confidence >= 60 ? "warn" : "bad"));
    if (p.language) head.append(badge(p.language, "muted"));
    box.append(head);
    if (p.error) box.append(h("p", { class: "error-text" }, `${p.error.step} failed: ${p.error.message} (${p.error.code})`));
    if (p.needs_review) box.append(h("p", { class: "warning-text" }, "Needs review: " + (p.review_reasons ?? []).map(reasonText).join("; ")));
    const cols = h("div", { class: "page-cols" });
    const img = h("div", { class: "page-image" });
    if (p.image_ref && this.job) {
      const url = `/api/v1/jobs/${this.job.job_id}/files/${p.image_ref}`;
      img.append(h("p", { class: "muted" }, "Loading page image…"));
      this.api.fileBlob(url).then((blob) => {
        const u = URL.createObjectURL(blob);
        this.urls.push(u);
        clear(img);
        img.append(h("img", { src: u, alt: `Scan of page ${p.page_number}`, loading: "lazy" }));
      }, () => { clear(img); img.append(h("p", { class: "muted" }, "Page image not available.")); });
    } else img.append(h("p", { class: "muted" }, "No page image (text came from the PDF)."));
    cols.append(img, p.text_source === "ocr" ? renderOcrText(p.lines, p.text) : h("div", { class: "ocr-text", lang: "bn" }, h("pre", {}, p.text || "(no text)")));
    box.append(cols);
    if (p.math && p.math.length) {
      const list = h("ul", { class: "math-list" });
      for (const m of p.math) {
        list.append(h("li", {}, badge(m.status, m.status === "approximate" ? "warn" : "bad"), h("code", {}, ` ${m.text} `), h("span", { class: "muted" }, `${m.reason} — not verified, needs review`)));
      }
      box.append(h("h4", {}, "Mathematics (approximate — never verified)"), list);
    }
    if (p.figure_crops && p.figure_crops.length) box.append(h("p", { class: "muted" }, `${p.figure_crops.length} figure/diagram region(s) were cropped for later use.`));
    return box;
  }

  private renderAi(ai: NonNullable<StructuredContent["ai"]>): HTMLElement {
    const box = h("section", { class: "ai-view" }, h("h4", {}, "AI result"));
    box.append(badge(ai.validated ? "validated" : "not validated", ai.validated ? "ok" : "bad"));
    if (ai.error) box.append(h("p", { class: "error-text" }, `${ai.error.step}: ${ai.error.message} (${ai.error.code})`));
    if (ai.understanding) box.append(h("h5", {}, "Understanding"), h("pre", { class: "json" }, JSON.stringify(ai.understanding, null, 2)));
    if (ai.result && ai.operation !== "understand_question") box.append(h("h5", {}, ai.operation ?? "result"), h("pre", { class: "json" }, JSON.stringify(ai.result, null, 2)));
    return box;
  }
}
