import { ApiClient, ApiError } from "./api/client";
import type { EngineInfo, Job, JobOptions, QuestionSet } from "./api/types";
import { loadSession, saveSession, signIn, type Session } from "./auth";
import { badge, clear, h, progressBar } from "./ui/dom";
import { Preview } from "./ui/preview";
import { Review } from "./ui/review";
import { ACTIVE, formatBytes, formatDuration, validateFiles, type Kind } from "./validation";

export interface AppConfig {
  apiBaseUrl: string;
  /** Address of the Math Class site (public). Optional: the "back" link of the sign-in is used when this is empty. */
  mathClassUrl?: string;
}

const STATUS_KIND: Record<string, string> = { queued: "muted", running: "info", retrying: "warn", succeeded: "ok", failed: "bad", cancelled: "muted" };
const STAGE_TEXT: Record<string, string> = { queued: "Waiting to start", running: "Working", succeeded: "Succeeded", failed: "Failed", cancelled: "Cancelled" };
const REFRESH_BEFORE_MS = 10 * 60 * 1000;

/** Plain-language text for what the teacher sees; the raw engine/error code stays in a small grey line. */
export function friendlyError(e: unknown): string {
  if (!(e instanceof ApiError)) return "Something went wrong.";
  if (e.code === "unauthorized" || e.code === "invalid_token" || e.code === "session_expired") return "Your session ended. Open Hybrid Question Maker again from Math Class.";
  if (e.code === "network_error") return "Could not reach the server. It may be waking up (free hosting can take about a minute). Please try again.";
  return e.message;
}

export function mathClassBase(config: AppConfig, session: Session | null): string | null {
  const pick = config.mathClassUrl || session?.backUrl || "";
  try { return new URL(pick).origin; } catch { return null; }
}

export function mount(root: HTMLElement, config: AppConfig): { client: ApiClient; destroy: () => void; ready: Promise<void> } {
  let session: Session | null = loadSession();
  const client = new ApiClient({ apiBaseUrl: config.apiBaseUrl, getKey: () => session?.token ?? "" });
  const files: { file: File; kind: Kind }[] = [];
  let jobs: Job[] = [];
  let sets: QuestionSet[] = [];
  let selected: Job | null = null;
  const timers: number[] = [];
  let busy = false;
  const opened = new Set<string>(); // jobs whose question set was already opened for review

  // ---------- layout ----------
  const toast = h("div", { class: "toast", role: "status", "aria-live": "polite" });
  const who = h("span", { class: "muted" });
  const backLink = h("a", { class: "backlink", href: "#", hidden: true }, "← Back to Math Class");
  const gate = h("section", { class: "card", hidden: true, "aria-live": "polite" });
  const uploadBox = h("section", { class: "card", "aria-labelledby": "t-upload" });
  const jobsBox = h("section", { class: "card", "aria-labelledby": "t-jobs" });
  const detailBox = h("section", { class: "card", "aria-labelledby": "t-detail" });
  const setsBox = h("section", { class: "card", "aria-labelledby": "t-sets" });
  const reviewBox = h("section", { class: "card", "aria-labelledby": "t-review" });
  const previewBox = h("div", {});
  const enginesBox = h("div", {});
  const advanced = h("details", { class: "card" }, h("summary", {}, "Details for advanced users"),
    h("h3", {}, "Extracted content"), previewBox, h("h3", {}, "Engines"), enginesBox);
  const app = h("div", { class: "app" }, uploadBox, jobsBox, detailBox, setsBox, reviewBox, advanced);

  root.append(h("header", {}, h("h1", {}, "Hybrid Question Maker"), who, backLink), toast, gate, app);

  function notify(message: string, kind: "info" | "error"): void {
    toast.textContent = message;
    toast.className = `toast toast-${kind} show`;
    window.setTimeout(() => toast.classList.remove("show"), 6000);
  }
  const bankUrl = (setId: string, select?: string[] | "all"): string | null => {
    const base = mathClassBase(config, session);
    if (!base) return null;
    const q = new URLSearchParams({ set: setId });
    if (select === "all") q.set("select", "all");
    else if (select?.length) q.set("select", select.slice(0, 200).join(","));
    return `${base}/teacher/hybrid/bank?${q.toString()}`;
  };

  const review = new Review(reviewBox, client, { notify, bankUrl, onChange: () => void refreshSets() });
  const preview = new Preview(previewBox, client, {
    notify,
    runAi: async (jobId, pages, operation, params) => {
      try {
        const job = await client.createAiJob({ content_job_id: jobId, pages, ai: { operation, params } });
        notify(`AI job started for page(s) ${pages.join(", ")}`, "info");
        await refreshJobs();
        select(job);
      } catch (e) { notify(friendlyError(e), "error"); }
    },
  });

  // ---------- upload (everything automatic; the instruction box is optional) ----------
  const dropzone = h("div", { class: "dropzone", tabindex: 0, role: "button", "aria-label": "Choose or drop PDF and image files" }, "Drop PDFs or images here, or tap to choose");
  const picker = h("input", { type: "file", multiple: true, accept: ".pdf,.png,.jpg,.jpeg,.webp,application/pdf,image/png,image/jpeg,image/webp", hidden: true, "aria-hidden": "true" });
  const fileList = h("ul", { class: "files" });
  const rejectedBox = h("div", { class: "error-text", role: "alert" });
  const instructions = h("textarea", { id: "instructions", rows: 3, maxlength: 1500, placeholder: "Optional — e.g. “Class 10, make the questions easier”. Leave empty and everything runs automatically.", "aria-label": "Additional instructions (optional)" });
  const submit = h("button", { type: "button", id: "submit", class: "primary", disabled: true }, "Start processing");
  const upBar = h("div", { class: "upload-progress", hidden: true });
  uploadBox.append(h("h2", { id: "t-upload" }, "1. Upload"),
    h("p", { class: "muted" }, "Upload photos or PDFs of questions (JPG, PNG, WEBP or PDF). The system reads them, makes multiple-choice questions and checks them for you."),
    dropzone, picker, rejectedBox, fileList,
    h("label", {}, "Additional instructions (optional)", instructions), submit, upBar);

  async function addFiles(list: File[]): Promise<void> {
    const res = await validateFiles(files, list);
    files.push(...res.accepted);
    rejectedBox.textContent = res.rejected.map((r) => `${r.name}: ${r.reason}`).join(" · ");
    renderFiles();
  }
  function renderFiles(): void {
    clear(fileList);
    files.forEach((f, i) => fileList.append(h("li", {}, `${f.file.name} `, badge(f.kind, "info"), ` ${formatBytes(f.file.size)} `, h("button", { type: "button", "aria-label": `Remove ${f.file.name}`, onClick: () => { files.splice(i, 1); renderFiles(); } }, "✕"))));
    submit.disabled = files.length === 0 || busy || !session;
  }
  dropzone.addEventListener("click", () => picker.click());
  dropzone.addEventListener("keydown", (e) => { if ((e as KeyboardEvent).key === "Enter" || (e as KeyboardEvent).key === " ") { e.preventDefault(); picker.click(); } });
  picker.addEventListener("change", () => { void addFiles([...(picker.files ?? [])]); picker.value = ""; });
  for (const ev of ["dragenter", "dragover"]) dropzone.addEventListener(ev, (e) => { e.preventDefault(); dropzone.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) dropzone.addEventListener(ev, (e) => { e.preventDefault(); dropzone.classList.remove("over"); });
  dropzone.addEventListener("drop", (e) => { void addFiles([...((e as DragEvent).dataTransfer?.files ?? [])]); });

  submit.addEventListener("click", async () => {
    const kinds = new Set(files.map((f) => f.kind));
    const options: JobOptions = { pipeline: kinds.size === 1 && kinds.has("image") ? "image" : "auto", languages: "ben+eng", math: true, mcq: {} };
    const extra = instructions.value.trim();
    if (extra) options.mcq = { instructions: extra };
    busy = true; submit.disabled = true; upBar.hidden = false; clear(upBar); upBar.append(progressBar(0, "upload"));
    try {
      const job = await client.createJob(files.map((f) => f.file), options, (loaded, total) => { clear(upBar); upBar.append(progressBar((loaded / total) * 100, "upload")); });
      files.length = 0; renderFiles();
      notify("Uploaded. Processing started — you can leave this page open.", "info");
      await refreshJobs(); select(job);
    } catch (e) { notify(friendlyError(e), "error"); }
    finally { busy = false; upBar.hidden = true; renderFiles(); }
  });

  // ---------- jobs ----------
  function select(job: Job): void { selected = job; renderJobs(); renderDetail(); void preview.show(job); void maybeOpenReview(job); }

  function renderJobs(): void {
    clear(jobsBox);
    jobsBox.append(h("h2", { id: "t-jobs" }, "2. Progress"), h("button", { type: "button", onClick: () => void refreshJobs() }, "Refresh"));
    if (jobs.length === 0) { jobsBox.append(h("p", { class: "muted" }, "Nothing has been uploaded yet.")); return; }
    const ul = h("ul", { class: "jobs" });
    for (const j of jobs) {
      const label = j.files?.map((f) => f.name).join(", ") || `${j.engine}.${j.operation}`;
      ul.append(h("li", {}, h("button", { type: "button", class: "job-btn" + (selected?.job_id === j.job_id ? " active" : ""), onClick: () => select(j) },
        h("span", { class: "job-name" }, label), badge(j.status, STATUS_KIND[j.status] ?? "muted"), ACTIVE.has(j.status) ? progressBar(j.progress?.percent ?? 0, "job progress") : null)));
    }
    jobsBox.append(ul);
  }

  const mcqOf = (j: Job): { set_id?: string; counts?: Record<string, number> } | undefined => (j.result as { mcq?: { set_id?: string; counts?: Record<string, number> } } | undefined)?.mcq;

  async function maybeOpenReview(j: Job): Promise<void> {
    const m = mcqOf(j);
    if (j.status === "succeeded" && m?.set_id && !opened.has(j.job_id)) { opened.add(j.job_id); await review.show(m.set_id); await refreshSets(); }
  }

  function renderDetail(): void {
    clear(detailBox);
    detailBox.append(h("h2", { id: "t-detail" }, "Status"));
    const j = selected;
    if (!j) { detailBox.append(h("p", { class: "muted" }, "Select an upload to see what is happening.")); return; }
    detailBox.append(h("div", { class: "job-head" }, badge(STAGE_TEXT[j.status] ?? j.status, STATUS_KIND[j.status] ?? "muted"), h("span", { class: "muted small" }, j.job_id)),
      progressBar(j.status === "succeeded" ? 100 : (j.status === "failed" || j.status === "cancelled" ? Math.min(j.progress?.percent ?? 0, 99) : j.progress?.percent ?? 0), "job progress"),
      h("p", { class: "muted" }, `Stage: ${j.progress?.stage ?? "–"}`));
    if (ACTIVE.has(j.status)) detailBox.append(h("button", { type: "button", id: "cancel", onClick: async () => { try { await client.cancel(j.job_id); notify("Cancelling…", "info"); void refreshJobs(); } catch (e) { notify(friendlyError(e), "error"); } } }, "Cancel"));
    const m = mcqOf(j);
    if (j.status === "succeeded" && m?.counts) {
      const c = m.counts;
      detailBox.append(h("p", {}, `${c.total ?? 0} question(s) saved: ${c.valid ?? 0} ready, ${c.needs_review ?? 0} to review, ${c.invalid ?? 0} with errors, ${c.requires_image ?? 0} need an image.` + ((c.duplicates_skipped ?? 0) ? ` ${c.duplicates_skipped} duplicate(s) were skipped.` : "")));
      if (m.set_id) detailBox.append(h("button", { type: "button", class: "primary", onClick: () => { opened.add(j.job_id); void review.show(m.set_id as string); reviewBox.scrollIntoView?.({ behavior: "smooth" }); } }, "Review these questions"));
    }
    if (j.error) {
      const box = h("div", { class: "error-box", role: "alert" }, h("strong", {}, "This upload could not be processed. "), `${j.error.message} `, h("span", { class: "muted small" }, j.error.code));
      const step = j.error.details?.["step"];
      if (typeof step === "string") box.append(h("div", { class: "muted small" }, `Stopped at: ${step}`));
      if (j.status === "failed" || j.status === "cancelled") box.append(h("div", {}, h("button", { type: "button", id: "retry", class: "primary", onClick: async () => {
        try { const n = await client.retry(j.job_id); notify("Trying again as a new upload.", "info"); await refreshJobs(); select(n); } catch (e) { notify(friendlyError(e), "error"); }
      } }, "Try again")));
      detailBox.append(box);
    }
    for (const w of (j.warnings ?? []).slice(0, 8)) detailBox.append(h("p", { class: "warning-text" }, w));
    const steps = j.progress?.steps ?? [];
    if (steps.length) {
      const table = h("table", { class: "steps" }, h("thead", {}, h("tr", {}, ...["Step", "Status", "Time"].map((t) => h("th", {}, t)))));
      const body = h("tbody", {});
      for (const s of steps.slice(-40)) {
        const prog = s.total ? ` ${s.done ?? 0}/${s.total}` : "";
        body.append(h("tr", {}, h("td", {}, s.name + prog), h("td", {}, badge(s.status, s.status === "succeeded" ? "ok" : s.status === "failed" ? "bad" : s.status === "running" ? "info" : "muted")), h("td", {}, formatDuration(s.duration_ms))));
        if (s.error) body.append(h("tr", {}, h("td", { colspan: 3, class: "error-text" }, `${s.error.code}: ${s.error.message}`)));
      }
      table.append(body);
      detailBox.append(table);
    }
  }

  async function refreshJobs(): Promise<void> {
    if (!session) return;
    try {
      jobs = (await client.listJobs()).jobs;
      if (selected) {
        const fresh = await client.getJob(selected.job_id).catch(() => null);
        if (fresh) { selected = fresh; renderDetail(); void preview.show(fresh); void maybeOpenReview(fresh); }
      }
      renderJobs();
    } catch (e) { if (e instanceof ApiError && e.status === 401) endSession(); else notify(friendlyError(e), "error"); }
  }

  // ---------- question sets ----------
  async function refreshSets(): Promise<void> {
    if (!session) return;
    try { sets = (await client.listSets()).sets; renderSets(); } catch (e) { if (e instanceof ApiError && e.status === 401) endSession(); }
  }
  function renderSets(): void {
    clear(setsBox);
    setsBox.append(h("h2", { id: "t-sets" }, "Saved question sets"));
    if (!sets.length) { setsBox.append(h("p", { class: "muted" }, "Questions you make will be kept here.")); return; }
    const ul = h("ul", { class: "jobs" });
    for (const s of sets) {
      ul.append(h("li", {}, h("button", { type: "button", class: "job-btn", onClick: () => void review.show(s.id) },
        h("span", { class: "job-name" }, s.name), badge(`${s.counts.total} questions`, "info"), s.counts.needs_review ? badge(`${s.counts.needs_review} to review`, "warn") : null,
        s.counts.requires_image ? h("span", { class: "badge badge-image" }, `${s.counts.requires_image} · Image Required`) : null)));
    }
    setsBox.append(ul);
  }

  // ---------- engines (advanced) ----------
  async function refreshEngines(): Promise<void> {
    clear(enginesBox);
    enginesBox.append(h("button", { type: "button", onClick: () => void refreshEngines() }, "Check now"));
    try {
      const data = await client.engines(true);
      const ul = h("ul", { class: "engines" });
      const seen = new Set<string>();
      for (const e of data.engines as EngineInfo[]) {
        if (!e?.name || seen.has(e.name)) continue;
        seen.add(e.name);
        ul.append(h("li", {}, h("span", { class: `dot dot-${e.status}`, "aria-label": e.status }), h("strong", {}, ` ${e.name} `), h("span", { class: "muted" }, `v${e.version} · ${e.language} · ${e.status}`)));
      }
      enginesBox.append(ul);
    } catch (e) { enginesBox.append(h("p", { class: "muted" }, friendlyError(e))); }
  }

  // ---------- session ----------
  function showGate(message: string): void {
    clear(gate);
    gate.hidden = false; app.hidden = true;
    const base = mathClassBase(config, session);
    gate.append(h("h2", {}, "Sign in through Math Class"), h("p", {}, message),
      base ? h("a", { class: "button primary", href: `${base}/teacher/hybrid/launch` }, "Open from Math Class") : h("p", { class: "muted" }, "Open Math Class, then choose “Hybrid Question Maker” on the Teacher Dashboard."));
  }
  function endSession(): void {
    session = null; saveSession(null);
    showGate("Your session ended. Open Hybrid Question Maker again from Math Class.");
  }
  function applySession(s: Session): void {
    session = s; gate.hidden = true; app.hidden = false;
    who.textContent = s.teacherName ? `Signed in as ${s.teacherName}` : "";
    const base = mathClassBase(config, s);
    const back = s.backUrl ?? (base ? `${base}/teacher/dashboard` : null);
    backLink.hidden = !back;
    if (back) backLink.setAttribute("href", back);
    renderFiles();
  }
  async function keepAlive(): Promise<void> {
    if (!session || session.expiresAt - Date.now() > REFRESH_BEFORE_MS) return;
    try {
      const r = await client.refreshSession();
      session = { ...session, token: r.session_token, expiresAt: Date.parse(r.expires_at) };
      saveSession(session);
    } catch (e) { if (e instanceof ApiError && (e.status === 401 || e.code === "not_a_session")) endSession(); }
  }

  renderFiles(); renderJobs(); renderDetail(); renderSets();
  app.hidden = true;
  const ready = (async () => {
    const result = await signIn(client, window.location, window.history);
    if (!result.ok) { showGate(result.message); return; }
    applySession(result.session);
    await Promise.all([refreshJobs(), refreshSets(), refreshEngines()]);
  })();
  timers.push(window.setInterval(() => { if (jobs.some((j) => ACTIVE.has(j.status)) || (selected && ACTIVE.has(selected.status))) void refreshJobs(); }, 1500));
  timers.push(window.setInterval(() => void keepAlive(), 60000));
  return { client, destroy: () => timers.forEach((t) => window.clearInterval(t)), ready };
}
