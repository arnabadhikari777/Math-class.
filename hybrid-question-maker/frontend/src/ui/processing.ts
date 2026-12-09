import type { Job, McqSummary } from "../api/types";

/** Plain-language view of one processing job. The raw cause is NOT thrown away: it moves to technicalDetails(). */
export interface JobSummary {
  state: "working" | "done" | "partial" | "failed" | "cancelled";
  headline: string;
  counts: { found: number; ready: number; review: number; image: number; failed: number } | null;
  messages: { kind: "info" | "warn" | "bad"; text: string }[];
  /** exactly one suggested next step */
  next: { id: "review" | "continue" | "retry" | "wait" | "none"; label: string };
}

export const mcqOf = (j: Job): McqSummary | undefined => (j.result as { mcq?: McqSummary } | undefined)?.mcq;

/** What each notice code means to a teacher (no engine names, no provider jargon). */
export function noticeText(n: { code: string; count?: number; done?: number; total?: number }): { kind: "info" | "warn"; text: string } | null {
  switch (n.code) {
    case "basic_reading_used": return { kind: "warn", text: "Basic text recognition was used. Some questions may need review because advanced AI processing was unavailable." };
    case "fallback_used": return { kind: "info", text: "The first AI service was not available, so another one finished the work." };
    case "partial_processing": return { kind: "warn", text: `Only part of the document has been processed (${n.done ?? 0} of ${n.total ?? 0} parts). The questions found so far are saved.` };
    case "options_detected_incorrectly": return { kind: "warn", text: `${n.count ?? "Some"} question(s) could not be processed correctly because their answer options were detected incorrectly. Please check or retry those questions.` };
    case "questions_without_options_skipped": return { kind: "warn", text: `${n.count ?? "Some"} question(s) have no answer options. They need the full AI service to become multiple-choice questions, so they were not added.` };
    case "answer_key_conflicts": return { kind: "warn", text: `The answer key lists two different answers for ${n.count ?? "some"} question(s). Those answers were not used.` };
    default: return null;
  }
}

/** Short, kind wording for the most common failures (the exact code stays in Technical details). */
export function friendlyCause(code: string | undefined): string {
  switch (code) {
    case "partial_processing": return "Only part of the document could be processed.";
    case "ai_provider_failed": case "provider_keys_exhausted": case "provider_rate_limited": return "The AI service is busy or its free allowance is used up for now. Please try again later.";
    case "provider_output_truncated": return "The AI ran out of room before it could finish this part. Try again; the part will be split.";
    case "provider_blocked_safety": case "provider_blocked_prompt": case "provider_blocked_recitation": case "provider_blocked_other": return "The AI service declined to process this part of the document.";
    case "provider_misconfigured": case "provider_auth_failed": return "The AI service is not set up correctly. Please tell the administrator.";
    case "invalid_ai_response": return "The AI answer could not be read. Please try again.";
    default: return "";
  }
}

export function summarizeJob(j: Job): JobSummary {
  const m = mcqOf(j);
  const active = j.status === "queued" || j.status === "running" || j.status === "retrying";
  const counts = m?.counts ? { found: m.counts.total ?? 0, ready: m.counts.ready ?? m.counts.valid ?? 0, review: m.counts.needs_review ?? 0, image: m.counts.requires_image ?? 0, failed: (m.counts.failed ?? 0) + (m.counts.invalid ?? 0) } : null;
  const messages: JobSummary["messages"] = [];
  for (const n of m?.notices ?? []) { const t = noticeText(n); if (t) messages.push(t); }
  const partial = j.error?.code === "partial_processing" || m?.status === "partial";
  if (active) return { state: "working", headline: "Working on your file…", counts, messages, next: { id: "wait", label: "You can leave this page open." } };
  if (j.status === "cancelled") return { state: "cancelled", headline: "Cancelled", counts, messages, next: { id: "retry", label: "Start again" } };
  if (j.status === "succeeded" && m?.set_id) {
    return { state: "done", headline: counts && counts.found > 0 ? `${counts.found} question${counts.found === 1 ? "" : "s"} found` : "No questions were found in this file", counts, messages,
      next: counts && counts.found > 0 ? { id: "review", label: counts.review + counts.image > 0 ? "Review the questions" : "Open the questions" } : { id: "none", label: "" } };
  }
  if (partial && m?.set_id) {
    return { state: "partial", headline: `Partly done: ${counts?.found ?? 0} question${counts?.found === 1 ? "" : "s"} saved so far`, counts, messages: [...messages.filter((x) => !x.text.startsWith("Only part")),
      { kind: "warn", text: `Only part of the document has been processed${m.pending_pages ? ` (pages still waiting: ${m.pending_pages})` : ""}. Tap Continue to process the rest.` }], next: { id: "continue", label: "Continue processing" } };
  }
  const cause = friendlyCause(j.error?.details?.["provider_code"] as string | undefined) || friendlyCause(j.error?.code) || "This file could not be processed.";
  return { state: "failed", headline: "This file could not be processed", counts, messages: [{ kind: "bad", text: cause }, ...messages], next: { id: "retry", label: "Try again" } };
}

/** Everything technical, for the expandable "Technical details" box. Never contains keys, headers or document text. */
export function technicalDetails(j: Job): [string, string][] {
  const m = mcqOf(j);
  const rows: [string, string][] = [["Job", j.job_id], ["Status", j.status]];
  const ai = m?.ai;
  if (m?.providers_used?.length) rows.push(["AI provider used", m.providers_used.join(", ")]);
  if (ai?.model) rows.push(["Model used", String(ai.model)]);
  if (ai?.kind) rows.push(["Processing type", ai.kind === "local_heuristic" ? "Basic text recognition (rule-based)" : "AI model"]);
  if (ai?.fallback_used) rows.push(["Fallback", `used (first choice ${ai.original_provider ?? "?"}: ${ai.fallback_reason?.code ?? "failed"})`]);
  const d = ai?.diagnostics ?? {};
  if (d["finish_reason"]) rows.push(["Finish reason", String(d["finish_reason"])]);
  if (d["http_status"]) rows.push(["Request status (HTTP)", String(d["http_status"])]);
  if (ai?.elapsed_ms !== undefined) rows.push(["Processing time", `${Math.round(ai.elapsed_ms)} ms (last part)`]);
  if (m?.api_calls !== undefined) rows.push(["AI requests", String(m.api_calls)]);
  const u = m?.usage;
  rows.push(["Tokens reported by the provider", u && u.available ? `input ${u.input_tokens ?? "n/a"}, output ${u.output_tokens ?? "n/a"}${u.thinking_tokens != null ? `, thinking ${u.thinking_tokens}` : ""}` : "unavailable (the provider reported none)"]);
  if (m?.estimated_input_tokens) rows.push(["Estimated input tokens (not from the provider)", String(m.estimated_input_tokens)]);
  if (m?.chunks_total !== undefined) rows.push(["Parts processed", `${m.chunks_done ?? 0} of ${m.chunks_total}`]);
  for (const f of m?.failed_chunks ?? []) rows.push([`Part ${(f.index ?? 0) + 1} failed`, `${f.error?.code ?? "?"}${f.error?.provider_code ? ` / ${f.error.provider_code}` : ""}: ${f.error?.message ?? ""} (pages ${(f.page_numbers ?? []).join(", ")})`]);
  if (j.error) rows.push(["Error", `${j.error.code}: ${j.error.message}`]);
  for (const w of j.warnings ?? []) rows.push(["Warning", w]);
  return rows;
}
