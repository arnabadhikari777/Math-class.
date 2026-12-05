import { ApiClient, ApiError } from "./api/client";
import type { EngineInfo, Job, JobOptions, PipelineName } from "./api/types";
import { badge, clear, h, progressBar } from "./ui/dom";
import { Preview } from "./ui/preview";
import { ACTIVE, formatBytes, formatDuration, parsePageSpec, validateFiles, type Kind } from "./validation";

export interface AppConfig {
  apiBaseUrl: string;
}

const KEY_STORAGE = "hqm.accessKey"; // sessionStorage: cleared when the tab closes; never sent anywhere but the API

const STATUS_KIND: Record<string, string> = { queued: "muted", running: "info", retrying: "warn", succeeded: "ok", failed: "bad", cancelled: "muted" };

export function mount(root: HTMLElement, config: AppConfig): { client: ApiClient; destroy: () => void } {
  let accessKey = "";
  try {
    accessKey = sessionStorage.getItem(KEY_STORAGE) ?? "";
  } catch {
    /* storage unavailable: keep in memory only */
  }
  const client = new ApiClient({ apiBaseUrl: config.apiBaseUrl, getKey: () => accessKey });
  const files: { file: File; kind: Kind }[] = [];
  let jobs: Job[] = [];
  let selected: Job | null = null;
  const timers: number[] = [];
  let busy = false;

  // ---------- layout ----------
  const toast = h("div", { class: "toast", role: "status", "aria-live": "polite" });
  const apiChip = h("span", { class: "badge badge-muted" }, "API: checking…");
  const keyInput = h("input", { type: "password", id: "key", autocomplete: "off", placeholder: "Access key", "aria-label": "Access key" });
  keyInput.value = accessKey;
  const uploadBox = h("section", { class: "card", "aria-labelledby": "t-upload" });
  const jobsBox = h("section", { class: "card", "aria-labelledby": "t-jobs" });
  const detailBox = h("section", { class: "card", "aria-labelledby": "t-detail" });
  const previewBox = h("div", {});
  const enginesBox = h("section", { class: "card", "aria-labelledby": "t-engines" });

  root.append(
    h("header", {}, h("h1", {}, "Hybrid Question Maker"), apiChip,
      h("label", { class: "key" }, "Access key ", keyInput,
        h("button", { type: "button", onClick: () => { accessKey = keyInput.value.trim(); try { sessionStorage.setItem(KEY_STORAGE, accessKey); } catch { /* ignore */ } void refreshAll(); notify("Access key saved for this tab", "info"); } }, "Use"))),
    toast,
    h("main", {}, h("div", { class: "col" }, uploadBox, enginesBox), h("div", { class: "col" }, jobsBox, detailBox, h("section", { class: "card", "aria-labelledby": "t-preview" }, h("h2", { id: "t-preview" }, "Extracted content"), previewBox))),
  );

  function notify(message: string, kind: "info" | "error"): void {
    toast.textContent = message;
    toast.className = `toast toast-${kind} show`;
    window.setTimeout(() => toast.classList.remove("show"), 5000);
  }
  const errText = (e: unknown): string => (e instanceof ApiError ? (e.code === "unauthorized" ? "Access key missing or wrong — enter it above." : e.message) : "Something went wrong.");

  const preview = new Preview(previewBox, client, {
    notify,
    runAi: async (jobId, pages, operation, params) => {
      try {
        const job = await client.createAiJob({ content_job_id: jobId, pages, ai: { operation, params } });
        notify(`AI job started for page(s) ${pages.join(", ")}`, "info");
        await refreshJobs();
        select(job);
      } catch (e) { notify(errText(e), "error"); }
    },
  });

  // ---------- upload ----------
  const dropzone = h("div", { class: "dropzone", tabindex: 0, role: "button", "aria-label": "Choose or drop PDF and image files" }, "Drop PDFs or images here, or click to choose");
  const picker = h("input", { type: "file", multiple: true, accept: ".pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp,application/pdf,image/*", hidden: true, "aria-hidden": "true" });
  const fileList = h("ul", { class: "files" });
  const rejectedBox = h("div", { class: "error-text", role: "alert" });
  const pipeline = h("select", { id: "pipeline" },
    ...([["auto", "Automatic (recommended)"], ["normal_pdf", "A · Normal PDF, no OCR"], ["scanned_pdf", "B · Scanned PDF, OCR every page"], ["image", "C · Image(s)"]] as [string, string][]).map(([v, t]) => h("option", { value: v }, t)));
  const languages = h("select", { id: "languages" }, h("option", { value: "ben+eng" }, "Bengali + English"), h("option", { value: "ben" }, "Bengali"), h("option", { value: "eng" }, "English"));
  const pagesInput = h("input", { id: "pages", type: "text", placeholder: "all pages, or e.g. 1,3-5", inputmode: "numeric" });
  const mathBox = h("input", { id: "math", type: "checkbox" });
  const aiBox = h("input", { id: "ai", type: "checkbox" });
  const aiOp = h("select", { id: "aiop", disabled: true }, ...["understand_question", "reason_math", "generate_questions", "verify_answer"].map((o) => h("option", { value: o }, o.replace("_", " "))));
  const aiAnswer = h("input", { id: "aianswer", type: "text", placeholder: "Proposed answer (for verify)", hidden: true });
  const submit = h("button", { type: "button", id: "submit", class: "primary", disabled: true }, "Start processing");
  const upBar = h("div", { class: "upload-progress", hidden: true });
  aiBox.addEventListener("change", () => { aiOp.disabled = !aiBox.checked; });
  aiOp.addEventListener("change", () => { aiAnswer.hidden = aiOp.value !== "verify_answer"; });

  uploadBox.append(h("h2", { id: "t-upload" }, "Upload"), dropzone, picker, rejectedBox, fileList,
    h("div", { class: "form" },
      h("label", {}, "Pipeline", pipeline), h("label", {}, "Language", languages), h("label", {}, "Pages", pagesInput),
      h("label", { class: "inline" }, mathBox, "Recognise maths (approximate)"),
      h("label", { class: "inline" }, aiBox, "Then run AI", aiOp), aiAnswer),
    submit, upBar);

  async function addFiles(list: File[]): Promise<void> {
    const res = await validateFiles(files, list);
    files.push(...res.accepted);
    rejectedBox.textContent = res.rejected.map((r) => `${r.name}: ${r.reason}`).join(" · ");
    renderFiles();
  }
  function renderFiles(): void {
    clear(fileList);
    files.forEach((f, i) => fileList.append(h("li", {}, `${f.file.name} `, badge(f.kind, "info"), ` ${formatBytes(f.file.size)} `, h("button", { type: "button", "aria-label": `Remove ${f.file.name}`, onClick: () => { files.splice(i, 1); renderFiles(); } }, "✕"))));
    submit.disabled = files.length === 0 || busy;
  }
  dropzone.addEventListener("click", () => picker.click());
  dropzone.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter" || (e as KeyboardEvent).key === " ") { e.preventDefault(); picker.click(); } });
  picker.addEventListener("change", () => { void addFiles([...(picker.files ?? [])]); picker.value = ""; });
  for (const ev of ["dragenter", "dragover"]) dropzone.addEventListener(ev, (e) => { e.preventDefault(); dropzone.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) dropzone.addEventListener(ev, (e) => { e.preventDefault(); dropzone.classList.remove("over"); });
  dropzone.addEventListener("drop", (e) => { void addFiles([...((e as DragEvent).dataTransfer?.files ?? [])]); });

  submit.addEventListener("click", async () => {
    const spec = parsePageSpec(pagesInput.value);
    if ("error" in spec) { notify(spec.error, "error"); return; }
    const kinds = new Set(files.map((f) => f.kind));
    let p = pipeline.value as PipelineName;
    if (p === "normal_pdf" || p === "scanned_pdf") if (kinds.has("image")) { notify("This pipeline accepts PDF files only.", "error"); return; }
    if (p === "image" && kinds.has("pdf")) { notify("The image pipeline accepts images only.", "error"); return; }
    if (p === "auto" && kinds.size === 1 && kinds.has("image")) p = "image";
    const options: JobOptions = { pipeline: p, languages: languages.value, math: mathBox.checked };
    if (spec.pages.length) options.pages = spec.pages;
    if (aiBox.checked) {
      const params: Record<string, unknown> = {};
      if (aiOp.value === "verify_answer") {
        if (!aiAnswer.value.trim()) { notify("Enter the proposed answer to verify.", "error"); return; }
        params.answer = aiAnswer.value.trim();
      }
      options.ai = { operation: aiOp.value, params };
    }
    busy = true; submit.disabled = true; upBar.hidden = false; clear(upBar); upBar.append(progressBar(0, "upload"));
    try {
      const job = await client.createJob(files.map((f) => f.file), options, (loaded, total) => { clear(upBar); upBar.append(progressBar((loaded / total) * 100, "upload")); });
      files.length = 0; renderFiles();
      notify("Uploaded. Processing started.", "info");
      await refreshJobs(); select(job);
    } catch (e) { notify(errText(e), "error"); }
    finally { busy = false; upBar.hidden = true; renderFiles(); }
  });

  // ---------- jobs ----------
  function select(job: Job): void { selected = job; renderJobs(); renderDetail(); void preview.show(job); }

  function renderJobs(): void {
    clear(jobsBox);
    jobsBox.append(h("h2", { id: "t-jobs" }, "Jobs"), h("button", { type: "button", onClick: () => void refreshJobs() }, "Refresh"));
    if (jobs.length === 0) { jobsBox.append(h("p", { class: "muted" }, "No jobs yet.")); return; }
    const ul = h("ul", { class: "jobs" });
    for (const j of jobs) {
      const label = j.files?.map((f) => f.name).join(", ") || `${j.engine}.${j.operation}`;
      ul.append(h("li", {}, h("button", { type: "button", class: "job-btn" + (selected?.job_id === j.job_id ? " active" : ""), onClick: () => select(j) },
        h("span", { class: "job-name" }, label), badge(j.status, STATUS_KIND[j.status] ?? "muted"), ACTIVE.has(j.status) ? progressBar(j.progress?.percent ?? 0, "job progress") : null)));
    }
    jobsBox.append(ul);
  }

  function renderDetail(): void {
    clear(detailBox);
    detailBox.append(h("h2", { id: "t-detail" }, "Job status"));
    const j = selected;
    if (!j) { detailBox.append(h("p", { class: "muted" }, "Select a job to see its progress.")); return; }
    detailBox.append(h("div", { class: "job-head" }, h("code", {}, j.job_id), badge(j.status, STATUS_KIND[j.status] ?? "muted"), badge(j.pipeline ?? `${j.engine}.${j.operation}`, "info")),
      progressBar(j.status === "succeeded" ? 100 : j.progress?.percent ?? 0, "job progress"), h("p", { class: "muted" }, `Stage: ${j.progress?.stage ?? "–"}`));
    if (ACTIVE.has(j.status)) detailBox.append(h("button", { type: "button", id: "cancel", onClick: async () => { try { await client.cancel(j.job_id); notify("Cancelling…", "info"); void refreshJobs(); } catch (e) { notify(errText(e), "error"); } } }, "Cancel"));
    if (j.error) {
      const box = h("div", { class: "error-box", role: "alert" }, h("strong", {}, "Processing error: "), `${j.error.message} `, h("code", {}, j.error.code));
      const step = j.error.details?.["step"];
      if (typeof step === "string") box.append(h("div", { class: "muted" }, `Failed at: ${step}`));
      if (j.status === "failed" || j.status === "cancelled") box.append(h("div", {}, h("button", { type: "button", id: "retry", class: "primary", onClick: async () => {
        try { const n = await client.retry(j.job_id); notify("Retry started as a new job.", "info"); await refreshJobs(); select(n); } catch (e) { notify(errText(e), "error"); }
      } }, "Retry")));
      detailBox.append(box);
    } else if (j.status === "cancelled") {
      detailBox.append(h("div", { class: "error-box" }, "The job was cancelled.", h("div", {}, h("button", { type: "button", id: "retry", onClick: async () => { try { const n = await client.retry(j.job_id); await refreshJobs(); select(n); } catch (e) { notify(errText(e), "error"); } } }, "Retry"))));
    }
    for (const w of (j.warnings ?? []).slice(0, 8)) detailBox.append(h("p", { class: "warning-text" }, w));
    const steps = j.progress?.steps ?? [];
    if (steps.length) {
      const table = h("table", { class: "steps" }, h("thead", {}, h("tr", {}, ...["Step", "Engine", "Status", "Tries", "Time"].map((t) => h("th", {}, t)))));
      const body = h("tbody", {});
      for (const s of steps.slice(-60)) {
        const prog = s.total ? ` ${s.done ?? 0}/${s.total}` : "";
        body.append(h("tr", {}, h("td", {}, s.name + prog), h("td", {}, s.engine ?? ""), h("td", {}, badge(s.status, s.status === "succeeded" ? "ok" : s.status === "failed" ? "bad" : s.status === "running" ? "info" : "muted")), h("td", {}, String(s.attempts ?? "")), h("td", {}, formatDuration(s.duration_ms))));
        if (s.error) body.append(h("tr", {}, h("td", { colspan: 5, class: "error-text" }, `${s.error.code}: ${s.error.message}`)));
      }
      table.append(body);
      detailBox.append(table);
    }
    if (j.status === "succeeded" && j.result && !j.pipeline) detailBox.append(h("pre", { class: "json" }, JSON.stringify(j.result, null, 2).slice(0, 4000)));
  }

  async function refreshJobs(): Promise<void> {
    try {
      jobs = (await client.listJobs()).jobs;
      if (selected) {
        const fresh = await client.getJob(selected.job_id).catch(() => null);
        if (fresh) { selected = fresh; renderDetail(); void preview.show(fresh); }
      }
      renderJobs();
    } catch (e) { if (!(e instanceof ApiError && e.code === "unauthorized")) notify(errText(e), "error"); else { jobs = []; renderJobs(); } }
  }

  // ---------- engines ----------
  async function refreshEngines(): Promise<void> {
    clear(enginesBox);
    enginesBox.append(h("h2", { id: "t-engines" }, "Engines"), h("button", { type: "button", onClick: () => void refreshEngines() }, "Check now"));
    try {
      const data = await client.engines(true);
      const ul = h("ul", { class: "engines" });
      for (const e of data.engines as EngineInfo[]) {
        ul.append(h("li", {}, h("span", { class: `dot dot-${e.status}`, "aria-label": e.status }), h("strong", {}, ` ${e.name} `), h("span", { class: "muted" }, `v${e.version} · ${e.language} · ${e.status}${e.latency_ms ? ` · ${e.latency_ms.toFixed(0)} ms` : ""}${e.error_code ? ` · ${e.error_code}` : ""}`),
          h("div", { class: "muted small" }, e.operations.filter((o) => o !== "ping" && o !== "describe").join(", "))));
      }
      enginesBox.append(ul);
    } catch (e) { enginesBox.append(h("p", { class: "muted" }, errText(e))); }
  }

  async function refreshHealth(): Promise<void> {
    try { const d = await client.health(); apiChip.textContent = `API: ${d.status} (v${d.version})`; apiChip.className = "badge badge-ok"; }
    catch { apiChip.textContent = "API: unreachable"; apiChip.className = "badge badge-bad"; }
  }
  async function refreshAll(): Promise<void> { await Promise.all([refreshHealth(), refreshJobs(), refreshEngines()]); }

  renderFiles(); renderJobs(); renderDetail();
  void refreshAll();
  timers.push(window.setInterval(() => { if (jobs.some((j) => ACTIVE.has(j.status)) || (selected && ACTIVE.has(selected.status))) void refreshJobs(); }, 1500));
  timers.push(window.setInterval(() => void refreshHealth(), 30000));
  return { client, destroy: () => timers.forEach((t) => window.clearInterval(t)) };
}
